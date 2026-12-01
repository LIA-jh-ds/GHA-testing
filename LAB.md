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
