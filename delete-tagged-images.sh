#!/bin/bash
# Deletes old Docker Hub images by tag type. Rules: docs/src/operations/deployment.md, "Docker Hub image retention".

set -euo pipefail

HUB_API="https://hub.docker.com/v2"
REGISTRY_API="https://registry-1.docker.io/v2"
PAGE_SIZE=100
MAX_ATTEMPTS=5
# Docker Hub registry tokens live for 300 seconds.
TOKEN_TTL_SECONDS=240
MAX_CONSECUTIVE_FAILURES=25
MAX_RATE_LIMIT_WAITS=20
MAX_RATE_LIMIT_WAIT_SECONDS=900
DEFAULT_RATE_LIMIT_WAIT_SECONDS=60
MANIFEST_TYPES="application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"

# Release images: x.y.z, x.y.z-batchjob, cypress_x.y.z and backups such as x.y.z-backup. Never deleted.
RELEASE_REGEX='^(cypress_)?[0-9]+\.[0-9]+\.[0-9]+(-.*)?$'
PROTECTED_REGEX='^(pushpin|minio|maintenance|highcharts)-'
PROTECTED_REGEX+='|^(cypress_)?(main|staging|production)(-arm64|-batchjob)?$'
PROTECTED_REGEX+='|^(main|staging|production)-to-(main|staging|production)-auto-merge(-arm64)?$'
PROTECTED_REGEX+='|^(main|staging|production|eketorp|batchjob|e2e)-(.*-)?cache(-arm64)?$'

REPOS=()
DRY_RUN=true
PR_DAYS=14
BRANCH_DAYS=45
OTHER_DAYS=180
RC_MINORS=10
MAX_MINUTES=300
FILTER=""

WORK_DIR=$(mktemp -d)
trap 'rm -rf "$WORK_DIR"' EXIT

GREEN="" YELLOW="" RED="" NC=""
# Colours only where they are rendered, so logs written to a file stay clean.
if [ "${GITHUB_ACTIONS:-}" = true ] || { [ -t 1 ] && [ -t 2 ]; }; then
  GREEN=$'\033[0;32m' YELLOW=$'\033[0;33m' RED=$'\033[0;31m' NC=$'\033[0m'
fi

log() {
  local colour=$GREEN
  case "$1" in WARNING) colour=$YELLOW ;; ERROR) colour=$RED ;; esac
  printf '%s[%s]%s %s\n' "$colour" "$1" "$NC" "$2" >&2
}
die() { log ERROR "$1"; exit 1; }

usage() {
  cat >&2 <<USAGE
Usage: $(basename "$0") --repo NAMESPACE/NAME [OPTIONS]

  --repo NAME        Docker Hub repository, repeatable
  --dry-run          List what would be deleted (default). A read-only token is enough
  --delete           Delete
  --pr-days N        Age limit for PR and merge queue tags (default $PR_DAYS)
  --branch-days N    Age limit for branch tags (default $BRANCH_DAYS)
  --other-days N     Age limit for all other unprotected tags (default $OTHER_DAYS)
  --rc-minors N      Keep rc tags of the last N minor versions (default $RC_MINORS)
  --max-minutes N    Stop deleting after N minutes, the next run continues (default $MAX_MINUTES)
  --filter TEXT      Only delete tags containing TEXT

Needs DH_USERNAME and DH_PASSWORD in the environment.
USAGE
}

require_positive_int() {
  [[ "$2" =~ ^[1-9][0-9]*$ ]] || die "$1 must be a positive integer (got '$2')"
}

parse_args() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --dry-run) DRY_RUN=true; shift; continue ;;
      --delete) DRY_RUN=false; shift; continue ;;
      -h|--help) usage; exit 0 ;;
    esac
    [ $# -ge 2 ] || { usage; die "Unknown option or missing value: $1"; }
    case "$1" in
      --repo) REPOS+=("$2") ;;
      --filter) FILTER=$2 ;;
      --pr-days) require_positive_int "$1" "$2"; PR_DAYS=$2 ;;
      --branch-days) require_positive_int "$1" "$2"; BRANCH_DAYS=$2 ;;
      --other-days) require_positive_int "$1" "$2"; OTHER_DAYS=$2 ;;
      --rc-minors) require_positive_int "$1" "$2"; RC_MINORS=$2 ;;
      --max-minutes) require_positive_int "$1" "$2"; MAX_MINUTES=$2 ;;
      *) usage; die "Unknown option: $1" ;;
    esac
    shift 2
  done
  [ ${#REPOS[@]} -gt 0 ] || { usage; die "No repository given, use --repo"; }
}

out_of_time() { [ "$(date +%s)" -ge "$DEADLINE" ]; }

response_header() {
  awk -v name="$1:" 'tolower($1) == name { gsub("\r", "", $2); value = $2 } END { print value }' "$WORK_DIR/headers"
}

# Sleep until Docker Hub's rate limit resets, but never past the deadline of the run.
wait_for_rate_limit() {
  local now until_reset seconds
  now=$(date +%s)
  until_reset=$(response_header retry-after)
  [ -n "$until_reset" ] || until_reset=$(response_header x-retry-after)
  [ -n "$until_reset" ] || until_reset=$(response_header x-ratelimit-reset)
  [[ "$until_reset" =~ ^[0-9]+$ ]] || until_reset=$DEFAULT_RATE_LIMIT_WAIT_SECONDS
  # Docker Hub sends either seconds to wait or the epoch time of the reset.
  if [ "$until_reset" -gt 1000000000 ]; then seconds=$((until_reset - now)); else seconds=$until_reset; fi
  if [ "$seconds" -gt $MAX_RATE_LIMIT_WAIT_SECONDS ]; then seconds=$MAX_RATE_LIMIT_WAIT_SECONDS; fi
  if [ "$seconds" -gt $((DEADLINE - now)) ]; then seconds=$((DEADLINE - now)); fi
  if [ "$seconds" -lt 1 ]; then seconds=1; fi
  log WARNING "Docker Hub rate limit reached, waiting ${seconds}s"
  sleep "$seconds"
}

# Run curl, wait out rate limits and retry server and network errors. Body goes to $1, HTTP_STATUS is set.
request() {
  local body_file=$1 failures=0 waits=0
  shift
  while :; do
    : >"$WORK_DIR/headers"
    HTTP_STATUS=$(curl -sS --max-time 120 -D "$WORK_DIR/headers" -o "$body_file" -w '%{http_code}' "$@" 2>"$WORK_DIR/curl_error") || HTTP_STATUS=000
    case "$HTTP_STATUS" in
      429)
        waits=$((waits + 1))
        if [ "$waits" -gt $MAX_RATE_LIMIT_WAITS ] || out_of_time; then return 0; fi
        wait_for_rate_limit ;;
      5??|000)
        failures=$((failures + 1))
        if [ "$failures" -ge $MAX_ATTEMPTS ] || out_of_time; then return 0; fi
        sleep $((2 ** failures)) ;;
      *)
        if [ "$(response_header x-ratelimit-remaining)" = 0 ]; then wait_for_rate_limit; fi
        return 0 ;;
    esac
  done
}

hub_login() {
  jq -n --arg username "$DH_USERNAME" --arg password "$DH_PASSWORD" '{$username, $password}' >"$WORK_DIR/login"
  request "$WORK_DIR/body" -H "Content-Type: application/json" --data "@$WORK_DIR/login" "$HUB_API/users/login"
  rm -f "$WORK_DIR/login"
  HUB_JWT=$(jq -r '.token // empty' "$WORK_DIR/body" 2>/dev/null) || HUB_JWT=""
  [ -n "$HUB_JWT" ] || die "Docker Hub login failed (HTTP $HTTP_STATUS)"
}

REGISTRY_TOKEN=""
REGISTRY_TOKEN_ISSUED=0

ensure_registry_token() {
  local repo=$1 now
  now=$(date +%s)
  if [ -n "$REGISTRY_TOKEN" ] && [ $((now - REGISTRY_TOKEN_ISSUED)) -lt $TOKEN_TTL_SECONDS ]; then return; fi
  request "$WORK_DIR/token" -u "$DH_USERNAME:$DH_PASSWORD" \
    "https://auth.docker.io/token?service=registry.docker.io&scope=repository:$repo:pull,push,delete"
  REGISTRY_TOKEN=$(jq -r '.token // empty' "$WORK_DIR/token" 2>/dev/null) || REGISTRY_TOKEN=""
  rm -f "$WORK_DIR/token"
  [ -n "$REGISTRY_TOKEN" ] || die "No delete token for $repo (HTTP $HTTP_STATUS)"
  REGISTRY_TOKEN_ISSUED=$now
}

registry_request() {
  local repo=$1 body_file=$2
  shift 2
  ensure_registry_token "$repo"
  request "$body_file" -H "Authorization: Bearer $REGISTRY_TOKEN" "$@"
  if [ "$HTTP_STATUS" = 401 ]; then
    REGISTRY_TOKEN=""
    ensure_registry_token "$repo"
    request "$body_file" -H "Authorization: Bearer $REGISTRY_TOKEN" "$@"
  fi
}

# Write one JSON line per tag to $2. Stops the run if any page is unusable or the list is short:
# a missing release tag would leave its image unprotected.
list_tags() {
  local repo=$1 tags_file=$2 page="$WORK_DIR/page"
  local url="$HUB_API/repositories/$repo/tags?page_size=$PAGE_SIZE" expected="" count listed
  : >"$tags_file"
  while [ -n "$url" ]; do
    request "$page" -H "Authorization: JWT $HUB_JWT" "$url"
    [ "$HTTP_STATUS" = 200 ] || die "Tag list of $repo failed (HTTP $HTTP_STATUS), nothing deleted"
    jq -e '(.count | type == "number") and (.results | type == "array")' "$page" >/dev/null 2>&1 \
      || die "Tag list of $repo has an unusable page, nothing deleted"
    jq -c '.results[] | {name, digest, pushed: (.tag_last_pushed // .last_updated),
      images: [.images[]? | select(.digest) | {digest, size: (.size // 0)}]}' "$page" >>"$tags_file"
    count=$(jq '.count' "$page")
    # Tags pushed while listing raise the count, so compare with the lowest one seen.
    if [ -z "$expected" ] || [ "$count" -lt "$expected" ]; then expected=$count; fi
    url=$(jq -r '.next // empty' "$page")
  done
  listed=$(jq -r '.name' "$tags_file" | sort -u | wc -l | tr -d ' ')
  [ "$listed" -ge "$expected" ] || die "Tag list of $repo is incomplete ($listed of $expected), nothing deleted"
  log INFO "$repo: $listed tags listed"
}

# Decide per image, not per tag: Docker Hub deletes by digest, so an image is only deletable when all its tags are.
plan_deletions() {
  jq -s --arg release "$RELEASE_REGEX" --arg protected "$PROTECTED_REGEX" --arg filter "$FILTER" --argjson now "$(date +%s)" \
    --argjson pr_days "$PR_DAYS" --argjson branch_days "$BRANCH_DAYS" --argjson other_days "$OTHER_DAYS" \
    --argjson rc_minors "$RC_MINORS" '
    def as_set: reduce .[] as $key ({}; .[$key] = true);
    def minor: [capture("^(cypress_)?(rc-)?(?<major>[0-9]+)\\.(?<minor>[0-9]+)\\.") | .major, .minor | tonumber];

    unique_by(.name) as $tags
    | ([$tags[].name | select(test("^[0-9]+\\.[0-9]+\\.[0-9]+$")) | minor] | unique | .[-$rc_minors:]) as $kept_minors
    | def rule:
        if test($release) then {type: "release (x.y.z)", days: null}
        elif test($protected) then {type: "protected", days: null}
        elif test("^(cypress_)?rc-[0-9]+\\.[0-9]+\\.") then
          minor as $minor | {type: "rc", days: (if any($kept_minors[]; . == $minor) then null else $other_days end)}
        elif test("^(cypress_)?pr-[0-9]+"; "i") then {type: "PR", days: $pr_days}
        elif test("^(cypress_)?(prnj|dev|devops|hotfix|proj)-"; "i") then {type: "branch", days: $branch_days}
        else {type: "other", days: $other_days} end;
    if ($kept_minors | length) == 0 then error("no release tags in the list") else . end
    | [$tags[]
        | (.name | rule) as $rule
        | (try (.pushed | sub("\\.[0-9]+Z$"; "Z") | fromdateiso8601) catch null) as $pushed
        | if $rule.days == null and .digest == null then error("protected tag \(.name) has no digest") else . end
        | . + {type: $rule.type, epoch: $pushed,
            keep: ($rule.days == null or .digest == null or $pushed == null
              or $pushed > $now - $rule.days * 86400 or (.name | contains($filter) | not))}]
    | ([.[] | select(.keep and .digest != null) | .digest] | as_set) as $kept_indexes
    | map(.keep = (.digest == null or $kept_indexes[.digest] == true))
    | ([.[] | select(.keep) | .digest // empty, .images[].digest] | as_set) as $kept_digests
    | (map(select(.keep | not)) | group_by(.digest)
        | map({digest: .[0].digest, tags: map(.name), newest: (map(.epoch) | max), images: (map(.images[]) | unique_by(.digest))})
        | sort_by(.newest)) as $images
    | (reduce ($images | to_entries[]) as $entry ({}; reduce $entry.value.images[].digest as $d (.; .[$d] = $entry.key))) as $last_use
    | {
        kept_minors: ($kept_minors | map(map(tostring) | join("."))),
        types: (group_by(.type) | map({type: .[0].type, kept: (map(select(.keep)) | length), deleted: (map(select(.keep | not)) | length)})),
        bytes: ([$images[].images[] | select($kept_digests[.digest] | not)] | unique_by(.digest) | map(.size) | add // 0),
        kept_digests: ($kept_digests | keys),
        images: [$images | to_entries[] | .key as $position | .value
          | {digest, tags, needed_later: [.images[].digest | select($last_use[.] > $position)]}]
      }' "$1" >"$2"
}

# Delete one manifest and count the outcome.
delete_manifest() {
  local repo=$1 digest=$2 is_child=$3
  registry_request "$repo" /dev/null -X DELETE "$REGISTRY_API/$repo/manifests/$digest"
  case "$HTTP_STATUS" in
    202) DELETED=$((DELETED + 1)) ;;
    404) GONE=$((GONE + 1)) ;;
    403)
      # Docker Hub refuses an image that another image still refers to. For an index it means missing rights.
      if [ "$is_child" = true ]; then REFERENCED=$((REFERENCED + 1)); else fail "$repo@$digest"; return 1; fi ;;
    *)
      if [ "$is_child" = false ] && out_of_time; then LEFT=$((LEFT + 1)); else fail "$repo@$digest"; fi
      return 1 ;;
  esac
  CONSECUTIVE_FAILURES=0
}

fail() {
  FAILED=$((FAILED + 1))
  CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
  log ERROR "Failed: $1 (HTTP $HTTP_STATUS)"
}

# Delete an index and then its child images, because Docker Hub refuses the opposite order.
# Once the index is gone its children are finished even past the deadline: no later run could find them.
delete_image() {
  local repo=$1 digest=$2 needed_later=$3 child children manifest="$WORK_DIR/manifest"
  registry_request "$repo" "$manifest" -H "Accept: $MANIFEST_TYPES" "$REGISTRY_API/$repo/manifests/$digest"
  if out_of_time; then LEFT=$((LEFT + 1)); return; fi
  if [ "$HTTP_STATUS" = 404 ]; then GONE=$((GONE + 1)); return; fi
  if [ "$HTTP_STATUS" != 200 ] || ! children=$(jq -er '[.manifests[]?.digest] | join("\n")' "$manifest" 2>/dev/null); then
    fail "manifest of $repo@$digest"
    return
  fi
  delete_manifest "$repo" "$digest" false || return 0
  for child in $children; do
    case ",$needed_later," in *",$child,"*) continue ;; esac
    # Checked against the registry's own child list: Docker Hub's tag list can leave children out.
    if grep -Fxq "$child" "$WORK_DIR/kept_digests"; then continue; fi
    delete_manifest "$repo" "$child" true || true
  done
}

delete_images() {
  local repo=$1 plan=$2 digest tags needed_later
  jq -r '.kept_digests[]' "$plan" >"$WORK_DIR/kept_digests"
  while IFS=$'\t' read -r digest tags needed_later; do
    if out_of_time; then
      LEFT=$((LEFT + 1))
      continue
    fi
    log INFO "${RED}Deleting${NC} $digest ($tags)"
    delete_image "$repo" "$digest" "$needed_later"
    [ "$CONSECUTIVE_FAILURES" -lt $MAX_CONSECUTIVE_FAILURES ] || { log ERROR "Too many failures in a row, stopping"; return; }
  done < <(jq -r '.images[] | [.digest, (.tags | join(",")), (.needed_later | join(","))] | @tsv' "$plan")
}

report() {
  local repo=$1 plan=$2
  jq -r --arg repo "$repo" --arg mode "$([ "$DRY_RUN" = true ] && echo "Dry run, nothing deleted" || echo "Delete")" '
    "## \($repo): \($mode)", "",
    "| Tag type | Kept | \(if $mode == "Delete" then "To delete" else "Would delete" end) |", "|---|---|---|",
    (.types[] | "| \(.type) | \(.kept) | \(.deleted) |"), "",
    "\(.images | length) images, about \(.bytes / 1e10 | round / 100) TB (shared layers counted more than once).",
    "rc tags kept for: \(.kept_minors | join(", "))"' "$plan"
  if [ "$DRY_RUN" = false ]; then
    printf '\nManifests deleted: %d, already gone: %d, still used by another image: %d, failed: %d. Images left for the next run: %d.\n' \
      "$DELETED" "$GONE" "$REFERENCED" "$FAILED" "$LEFT"
  fi
}

parse_args "$@"
: "${DH_USERNAME:?Missing DH_USERNAME environment variable}" "${DH_PASSWORD:?Missing DH_PASSWORD environment variable}"
DEADLINE=$(($(date +%s) + MAX_MINUTES * 60))
TOTAL_FAILED=0

for repo in "${REPOS[@]}"; do
  DELETED=0 GONE=0 REFERENCED=0 FAILED=0 LEFT=0 CONSECUTIVE_FAILURES=0
  REGISTRY_TOKEN=""
  hub_login
  list_tags "$repo" "$WORK_DIR/tags"
  plan_deletions "$WORK_DIR/tags" "$WORK_DIR/plan" || die "Could not plan deletions for $repo, nothing deleted"
  if [ "$DRY_RUN" = true ]; then
    jq -r --arg colour "$YELLOW" --arg reset "$NC" \
      '.images[] | "\($colour)would delete\($reset) \(.digest) (\(.tags | join(",")))"' "$WORK_DIR/plan"
  else
    delete_images "$repo" "$WORK_DIR/plan"
  fi
  report "$repo" "$WORK_DIR/plan" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
  TOTAL_FAILED=$((TOTAL_FAILED + FAILED))
done

[ "$TOTAL_FAILED" -eq 0 ] || die "$TOTAL_FAILED deletions failed"
