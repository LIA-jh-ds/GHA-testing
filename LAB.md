# G2D isolation lab

Proves GitHub Actions secret-isolation behavior with **dummy secrets only** (random values, never printed). Jobs print verdicts: `present` / `absent`, or which copy of `LAB_SHARED` was read (compared by sha256 in the shell).

| # | Question | Where to look |
|---|---|---|
| T1 | Environment branch policy on `pull_request`: head ref or merge ref? | Lab PR probe / `head-probe` (policy `feature-*`) |
| T2 | Can a PR whose head is `staging` enter a `staging`-only env? | Lab PR probe / `sync-probe` on the `staging` PR |
| T3 | Can an open PR enter the `main`-only env? | Lab PR probe / `release-from-pr` (open PR) |
| T4 | Does a merged-PR (`closed`) run enter the `main`-only env? | Lab PR probe / `release-from-pr` (closed, merged) |
| T5 | push / schedule / dispatch from main enter; dispatch from a feature branch does not | Lab trusted / `release-env` |
| T6 | Same secret name at repo and env level: which copy is read? | Lab trusted / `release-env` vs `no-env` |
| T7 | Are repo-level secrets visible to PR runs? | Lab PR probe / `baseline` |
| T8 | Untrusted build hands data to a trusted `workflow_run` that holds a secret; the PR cannot change the trusted definition | Lab untrusted build, then Lab trusted consume (marker `v1 (main)`) |
| T9 | Does the org audit log show who created a secret? | Org settings, audit log (UI) |

Helpers: `source lab.sh`. Every command goes through `lab` / `lab_api`, which refuse to run unless repo, gh login (`~/.config/gh-lab`), origin and directory are all this lab.

## How to start a lab (any project)

| File | Purpose |
|---|---|
| `~/.config/gh-lab/lab.sh` | Entry point: `source` it in every lab terminal |
| `~/.config/gh-lab/lab.env` | Lab identity: repo, dir, origin, forbidden owners, production probe repo |
| `~/.config/gh-lab/lab-lib.sh` | Guard and helpers: `lab_selftest`, `lab_status`, `lab_clean_slate`/`lab_restore` (rulesets, environments, workflows), `lab_isolate` (workflows only), `lab_dispatch`, `lab_run_for_commit`, `lab_waitgate`, `lab_finish`, `lab_verdicts`, `lab_pr_merge`, `lab_tags`, `lab_tags_delete`, `lab_dummy`, `lab_env`, `out` |
| `templates/lab-runbook.md` | Runbook skeleton: results, setup, one section per test, cleanup, troubleshooting |
| `templates/lab-gen.py` + `lab-spec.example.py` | Turns a real workflow into a lab copy (substitutions, stubs, fault steps; fails on leftover `vars.`/`secrets.`) |
| `templates/lab-token.md` | Fine-grained token: scope, permissions, use, delete |
| `templates/examples/prnj-20551-spec.py` | Worked example (promote lab) |

1. Token: follow `templates/lab-token.md`.
2. Create `<project>/snippets/<ticket>/` and `<project>/localfiles/<ticket>/`, then copy `templates/lab-runbook.md` to `<project>/snippets/<ticket>/<ticket>-lab-1.md`, and `templates/lab-spec.example.py` to `<project>/localfiles/<ticket>/<ticket>-lab-spec.py` (both git-excluded in the source repo).
3. Fill in the question and the tests T1..Tn first, then the spec.
4. Run the runbook top to bottom. Step 2 starts from a clean slate (`lab_clean_slate`) and registers new workflows on `main`. Record every run id and verdict in its Results table.
5. Cleanup is not optional: `lab_restore`, delete lab tags/packages/settings and the token.

Rules: the lab uses `GITHUB_TOKEN`, ghcr.io and dummy secrets only. External calls (Slack, webhooks, deploys) become `LAB_` echo stubs. Never copy a production secret or variable value into the lab.
