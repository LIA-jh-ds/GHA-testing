#!/usr/bin/env bash
# Isolation-lab helpers. Source it: `source lab.sh`. Never run against any repo but the lab.
export GH_CONFIG_DIR="$HOME/.config/gh-lab"
export GH_REPO="LIA-jh-ds/GHA-testing"
LAB_DIR="/Users/jh/projects/GHA-testing"
LAB_ORIGIN="git@github.com:LIA-jh-ds/GHA-testing.git"

# Allowlist: repo, gh login, origin and directory must all be the lab.
lab_guard() {
  [[ "$GH_REPO" == "LIA-jh-ds/GHA-testing" ]] || { echo "lab: refused, GH_REPO=$GH_REPO" >&2; return 1; }
  [[ "$GH_CONFIG_DIR" == "$HOME/.config/gh-lab" ]] || { echo "lab: refused, GH_CONFIG_DIR=$GH_CONFIG_DIR" >&2; return 1; }
  # gh keeps tokens in the keychain per user, not per config dir; without GH_TOKEN it would use the main login.
  [[ "$GH_TOKEN" == github_pat_* ]] || { echo "lab: refused, GH_TOKEN is not a fine-grained lab token" >&2; return 1; }
  [[ "$(git -C "$LAB_DIR" remote get-url origin 2>/dev/null)" == "$LAB_ORIGIN" ]] || { echo "lab: refused, origin is not the lab" >&2; return 1; }
  case "$(git -C "$LAB_DIR" remote get-url --push origin 2>/dev/null)" in
    "$LAB_ORIGIN"|"https://github.com/LIA-jh-ds/GHA-testing.git") ;;
    *) echo "lab: refused, origin push URL is not the lab" >&2; return 1 ;;
  esac
  [[ "$PWD" == "$LAB_DIR" || "$PWD" == "$LAB_DIR"/* ]] || { echo "lab: refused, cwd $PWD is outside $LAB_DIR" >&2; return 1; }
}

# Run any command only after the guard passes.
lab() { lab_guard && "$@"; }

# `gh api` ignores --repo, so API paths must be written as repos/$GH_REPO/...
lab_api() { lab_guard && gh api "$@"; }

# Create a dummy secret from a fresh random value. The value is never printed or stored;
# only its sha256 is echoed, so a job can say which copy it read without revealing it.
#   lab_dummy NAME            -> repo-level secret
#   lab_dummy NAME ENV        -> environment secret
lab_dummy() {
  lab_guard || return 1
  local name="$1" env="${2:-}" value sha
  value=$(openssl rand -hex 24)
  sha=$(printf %s "$value" | shasum -a 256 | cut -d' ' -f1)
  if [[ -n "$env" ]]; then
    printf %s "$value" | gh secret set "$name" --env "$env" --repo "$GH_REPO" >/dev/null || { unset value; return 1; }
  else
    printf %s "$value" | gh secret set "$name" --repo "$GH_REPO" >/dev/null || { unset value; return 1; }
  fi
  unset value
  echo "$sha"
}

# Environment with custom branch policies. Usage: lab_env NAME PATTERN...
lab_env() {
  lab_guard || return 1
  local name="$1"; shift
  gh api -X PUT "repos/$GH_REPO/environments/$name" --input - --jq .name \
    <<<'{"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}}' || return 1
  local pattern
  for pattern in "$@"; do
    gh api -X POST "repos/$GH_REPO/environments/$name/deployment-branch-policies" \
      -f name="$pattern" -f type=branch --jq '"  policy: " + .name' || return 1
  done
}

# Latest runs, newest first. Usage: lab_runs [N]
lab_runs() {
  lab_guard || return 1
  gh run list --repo "$GH_REPO" -L "${1:-10}" --json databaseId,workflowName,event,headBranch,conclusion,createdAt \
    --jq '.[] | [.databaseId, .workflowName, .event, .headBranch, (.conclusion // "running"), .createdAt] | @tsv'
}

# Per job of a run: conclusion, then its verdict lines (output only; the echoed script and
# env block are dropped) or, for a refused job, the refusal annotation. Usage: lab_verdicts RUN_ID
lab_verdicts() {
  lab_guard || return 1
  local run="$1" job name conclusion
  gh api "repos/$GH_REPO/actions/runs/$run/jobs" --jq '.jobs[] | [.id, .name, (.conclusion // "running")] | @tsv' |
    while IFS=$'\t' read -r job name conclusion; do
      echo "-- $name: $conclusion"
      case "$conclusion" in
        success)
          gh api "repos/$GH_REPO/actions/jobs/$job/logs" | cut -d' ' -f2- | grep -v $'\e\\[36;1m' | grep -v '^ ' |
            grep -E '^(event=|LAB_|consume definition|artifact (files|sha256))' | sed 's/^/   /' ;;
        failure)
          gh api "repos/$GH_REPO/check-runs/$job/annotations" --jq '.[].message' | sed 's/^/   /' ;;
      esac
    done
}
