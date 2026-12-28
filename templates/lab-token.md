# Lab token checklist

A fine-grained personal access token that can reach the lab repo and nothing else.

## Create

GitHub > Settings > Developer settings > Fine-grained tokens > **Generate new token**

| Field | Value |
|---|---|
| Name | `gha-lab-<ticket>` |
| Expiration | 7 days |
| Resource owner | `LIA-jh-ds` (the lab owner; never the work organization) |
| Repository access | **Only select repositories** > `GHA-testing` |

Repository permissions. Leave everything else at **No access**.

| Permission | Level | Needed for |
|---|---|---|
| Actions | Read and write | runs, re-runs, enable/disable workflows, dispatch |
| Contents | Read and write | push branches, create and delete tags and refs |
| Workflows | Read and write | push changes under `.github/workflows/` |
| Pull requests | Read and write | create and merge lab PRs |
| Environments | Read and write | `lab_env`, environment secrets and variables |
| Secrets | Read and write | `lab_dummy` |
| Administration | Read and write | `lab_clean_slate` / `lab_restore` (rulesets, environment protection rules and branch policies) |
| Deployments | Read and write | approving environment gates from the CLI (otherwise approve in the UI) |
| Metadata | Read | added automatically |

Use the fewest permissions the lab needs: a lab that only runs workflows needs Actions, Contents, Workflows and Pull requests. Add Administration for the clean slate (step 2a of the runbook).

## Use

- Paste it into the terminal only: `printf "lab token: "; read -rs GH_TOKEN; export GH_TOKEN; echo`
- Never write it to a file, `.env`, the runbook or a log. `lab_dummy` prints only sha256 values.
- `source ~/.config/gh-lab/lab.sh && lab_selftest` must end with `selftest ok`, including the 404 check against the production repo.

## Finish

- Delete the token after Cleanup (token page > **Delete**), even before it expires.
- If it leaked: delete it first, then check the lab repo's audit and settings pages.
