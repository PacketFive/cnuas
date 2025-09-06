#!/usr/bin/env bash
#
# seed_github_project.sh - create/sync the Cnuas roadmap on GitHub Projects.
#
# Reads scripts/roadmap/roadmap.csv (Epic, Task, Status, Milestone, Repo) and:
#   1. Ensures `epic` / `task` / status labels exist on each component repo.
#   2. Creates one issue per Epic (label: epic) and per Task (label: task),
#      titled "[Epic] <name>" / "<task>", with the Status/Milestone in the body.
#   3. Adds every issue to a GitHub Projects (v2) board and sets its Status field.
#   4. With --sync, reconciles the status label and the board Status field of
#      issues that already exist, so a CSV status change reaches the board.
#
# Requires: gh (GitHub CLI) authenticated with `project`, `repo` scopes:
#   gh auth login
#   gh auth refresh -s project,read:project
#
# Usage:
#   scripts/roadmap/seed_github_project.sh --owner PacketFive --title "Cnuas Roadmap"
#   scripts/roadmap/seed_github_project.sh --owner PacketFive --sync   # idempotent re-run
#
# This script is intentionally conservative: it prints what it will do and skips
# issues/labels that already exist so it is safe to re-run (--sync).

set -euo pipefail

OWNER="PacketFive"
PROJECT_TITLE="Cnuas Roadmap"
CSV="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/roadmap.csv"
DRY_RUN=0
SYNC=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --owner) OWNER="$2"; shift 2 ;;
    --title) PROJECT_TITLE="$2"; shift 2 ;;
    --csv) CSV="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --sync) SYNC=1; shift ;;
    -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

command -v gh >/dev/null || { echo "error: gh CLI not found" >&2; exit 1; }
command -v jq >/dev/null || { echo "error: jq not found" >&2; exit 1; }
[[ -f "$CSV" ]] || { echo "error: CSV not found: $CSV" >&2; exit 1; }

run() {
  if [[ "$DRY_RUN" == 1 ]]; then
    echo "DRY-RUN: $*"
  else
    "$@"
  fi
}

echo ">> Ensuring project '$PROJECT_TITLE' under @$OWNER"
PROJECT_NUMBER="$(gh project list --owner "$OWNER" --closed --format json 2>/dev/null \
  | jq -r --arg t "$PROJECT_TITLE" '.projects[] | select(.title==$t) | .number' | head -n1 || true)"

if [[ -z "${PROJECT_NUMBER:-}" ]]; then
  echo ">> Creating project"
  run gh project create --owner "$OWNER" --title "$PROJECT_TITLE"
  if [[ "$DRY_RUN" == 0 ]]; then
    PROJECT_NUMBER="$(gh project list --owner "$OWNER" --closed --format json \
      | jq -r --arg t "$PROJECT_TITLE" '.projects[] | select(.title==$t) | .number' | head -n1)"
  fi
fi
echo ">> Project number: ${PROJECT_NUMBER:-<dry-run>}"

# Resolve the Status single-select field once, so each item can be set to the
# status the CSV records instead of landing in the default column.
STATUS_FIELD_ID=""
PROJECT_ID=""
declare -A STATUS_OPTION_ID=()
if [[ "$DRY_RUN" == 0 && -n "${PROJECT_NUMBER:-}" ]]; then
  PROJECT_ID="$(gh project list --owner "$OWNER" --closed --format json 2>/dev/null \
    | jq -r --arg t "$PROJECT_TITLE" '.projects[] | select(.title==$t) | .id' | head -n1)"
  FIELDS_JSON="$(gh project field-list "$PROJECT_NUMBER" --owner "$OWNER" --format json 2>/dev/null || echo '{}')"
  STATUS_FIELD_ID="$(jq -r '.fields[]? | select(.name=="Status") | .id' <<<"$FIELDS_JSON" | head -n1)"
  while IFS=$'\t' read -r oname oid; do
    [[ -n "$oname" ]] && STATUS_OPTION_ID["$oname"]="$oid"
  done < <(jq -r '.fields[]? | select(.name=="Status") | .options[]? | [.name, .id] | @tsv' <<<"$FIELDS_JSON")
fi

# Map a CSV status to the closest Status option the board actually offers.
project_status_option() {
  local want="$1"
  if [[ -n "${STATUS_OPTION_ID[$want]:-}" ]]; then echo "${STATUS_OPTION_ID[$want]}"; return; fi
  case "$want" in
    Available)     echo "${STATUS_OPTION_ID[Done]:-}" ;;
    "In Progress") echo "${STATUS_OPTION_ID[In Progress]:-}" ;;
    Planned)       echo "${STATUS_OPTION_ID[Todo]:-}" ;;
    Blocked)       echo "${STATUS_OPTION_ID[Todo]:-}" ;;
    *)             echo "" ;;
  esac
}

# Cache each repo's issues once. Resolving a title with one search API call per
# task trips the secondary rate limit on a board this size, and a throttled
# search returns nothing, which reads as "issue absent" and creates a duplicate.
declare -A ISSUE_NUMBER=()
declare -A ISSUE_LABELS=()
declare -A REPO_LISTED=()

cache_repo_issues() {
  local repo="$1"
  [[ -n "${REPO_LISTED[$repo]:-}" ]] && return 0
  REPO_LISTED[$repo]=1
  # Abort rather than degrade. A rate limited or failed listing looks exactly
  # like an empty repository, and the caller would answer that by creating a
  # duplicate of every issue the repository already holds.
  local json
  if ! json="$(gh issue list --repo "$repo" --state all --limit 1000 \
               --json number,title,labels 2>&1)"; then
    echo "error: could not list issues in $repo: $json" >&2
    exit 1
  fi
  if ! jq -e 'type == "array"' >/dev/null 2>&1 <<<"$json"; then
    echo "error: unexpected issue listing for $repo: $json" >&2
    exit 1
  fi
  while IFS=$'\t' read -r num title labels; do
    [[ -z "$title" ]] && continue
    ISSUE_NUMBER["$repo"$'\t'"$title"]="$num"
    ISSUE_LABELS["$repo"$'\t'"$num"]="$labels"
  done < <(jq -r '.[]? | [.number, .title, ([.labels[].name] | join(","))] | @tsv' <<<"$json")
}

issue_number() {
  cache_repo_issues "$1"
  echo "${ISSUE_NUMBER["$1"$'\t'"$2"]:-}"
}

# Cache the board contents once so --sync can resolve an issue to its project
# item without one API listing per task.
BOARD_ITEMS='{"items":[]}'
if [[ "$DRY_RUN" == 0 && -n "${PROJECT_NUMBER:-}" ]]; then
  BOARD_ITEMS="$(gh project item-list "$PROJECT_NUMBER" --owner "$OWNER" \
    --format json --limit 1000 2>/dev/null || echo '{"items":[]}')"
fi

# The board Status option name a CSV status should map onto.
project_status_name() {
  local want="$1"
  if [[ -n "${STATUS_OPTION_ID[$want]:-}" ]]; then echo "$want"; return; fi
  case "$want" in
    Available)     echo "Done" ;;
    "In Progress") echo "In Progress" ;;
    Planned)       echo "Todo" ;;
    Blocked)       echo "Todo" ;;
    *)             echo "" ;;
  esac
}

# One label listing per repository rather than one per CSV row.
declare -A REPO_LABELS=()

ensure_label() {
  local repo="$1" name="$2" color="$3"
  if [[ -z "${REPO_LABELS[$repo]:-}" ]]; then
    REPO_LABELS[$repo]=",$(gh label list --repo "$repo" --limit 200 --json name \
      -q '[.[].name] | join(",")' 2>/dev/null),"
  fi
  if [[ "${REPO_LABELS[$repo]}" != *",$name,"* ]]; then
    run gh label create "$name" --repo "$repo" --color "$color" --force
    REPO_LABELS[$repo]="${REPO_LABELS[$repo]}$name,"
  fi
}

status_label() {
  case "$1" in
    Available)   echo "status:available 2ea043" ;;
    "In Progress") echo "status:in-progress fbca04" ;;
    Planned)     echo "status:planned 0969da" ;;
    Blocked)     echo "status:blocked d1242f" ;;
    *)           echo "status:unknown ededed" ;;
  esac
}

declare -A EPIC_SEEN=()

# Skip CSV header.
tail -n +2 "$CSV" | tr -d '\r' | while IFS=, read -r epic task status milestone repo; do
  [[ -z "$epic" ]] && continue
  sl=($(status_label "$status")); slabel="${sl[0]}"; scolor="${sl[1]}"

  ensure_label "$repo" "epic" "8250df"
  ensure_label "$repo" "task" "1f6feb"
  ensure_label "$repo" "$slabel" "$scolor"

  # Epic issue (once per epic, in its primary repo).
  if [[ -z "${EPIC_SEEN[$epic]:-}" ]]; then
    EPIC_SEEN[$epic]=1
    etitle="[Epic] $epic"
    if [[ -z "$(issue_number "$repo" "$etitle")" ]]; then
      echo ">> Creating epic issue: $etitle ($repo)"
      run gh issue create --repo "$repo" --title "$etitle" \
        --label epic --body "Epic tracking issue for **$epic**. See docs/Cnuas_Roadmap.md."
    fi
  fi

  # Task issue.
  ttitle="$task"
  NUM="$(issue_number "$repo" "$ttitle")"
  BOARD_STATUS=""
  if [[ -z "$NUM" ]]; then
    body="Epic: **$epic**"$'\n'"Status: $status"
    [[ -n "$milestone" ]] && body+=$'\n'"Milestone: $milestone"
    echo ">> Creating task issue: $ttitle ($repo) [$status]"
    if [[ "$DRY_RUN" == 1 ]]; then
      echo "DRY-RUN: gh issue create --repo $repo --title $ttitle --label task --label $slabel"
    else
      if ! URL="$(gh issue create --repo "$repo" --title "$ttitle" \
                  --label task --label "$slabel" --body "$body")"; then
        echo "!! failed to create issue: $ttitle ($repo)" >&2
        continue
      fi
      if [[ -n "${PROJECT_NUMBER:-}" ]]; then
        ITEM_ID="$(gh project item-add "$PROJECT_NUMBER" --owner "$OWNER" --url "$URL" \
                   --format json 2>/dev/null | jq -r '.id // empty')"
        OPT="$(project_status_option "$status")"
        # Rewriting a field that already holds the wanted value spends a GraphQL
        # mutation per task, which is what exhausts the hourly quota on a board
        # this size. Only write when the board disagrees with the CSV.
        WANT_NAME="$(project_status_name "$status")"
        if [[ -n "$ITEM_ID" && -n "$STATUS_FIELD_ID" && -n "$OPT" \
              && "${BOARD_STATUS:-}" != "$WANT_NAME" ]]; then
          echo ">> (sync) board Status ${BOARD_STATUS:-<unset>} -> $WANT_NAME: $ttitle"
          gh project item-edit --id "$ITEM_ID" --project-id "$PROJECT_ID" \
            --field-id "$STATUS_FIELD_ID" --single-select-option-id "$OPT" >/dev/null \
            || echo "!! could not set Status for: $ttitle" >&2
        fi
      fi
    fi
  elif [[ "$SYNC" == 1 ]]; then
    if [[ -n "$NUM" ]]; then
      echo ">> (sync) #$NUM reconciling status: $ttitle [$status]"
      # Only remove labels the issue actually carries. gh fails the whole edit
      # if a --remove-label names a label absent from the repository.
      stale=()
      cur=",${ISSUE_LABELS["$repo"$'\t'"$NUM"]:-},"
      for other in status:available status:in-progress status:planned status:blocked; do
        [[ "$other" == "$slabel" ]] && continue
        [[ "$cur" == *",$other,"* ]] && stale+=(--remove-label "$other")
      done
      if [[ "$cur" != *",$slabel,"* || ${#stale[@]} -gt 0 ]]; then
        run gh issue edit "$NUM" --repo "$repo" --add-label "$slabel" "${stale[@]}" >/dev/null \
          || echo "!! could not label issue #$NUM in $repo" >&2
      fi

      if [[ "$DRY_RUN" == 0 && -n "${PROJECT_NUMBER:-}" ]]; then
        IURL="https://github.com/$repo/issues/$NUM"
        ITEM_ID="$(jq -r --arg u "$IURL" \
          '.items[]? | select(.content.url==$u) | .id' <<<"$BOARD_ITEMS" | head -n1)"
        BOARD_STATUS="$(jq -r --arg u "$IURL" \
          '.items[]? | select(.content.url==$u) | .status // ""' <<<"$BOARD_ITEMS" | head -n1)"
        if [[ -z "$ITEM_ID" ]]; then
          ITEM_ID="$(gh project item-add "$PROJECT_NUMBER" --owner "$OWNER" --url "$IURL" \
                     --format json 2>/dev/null | jq -r '.id // empty')"
        fi
        OPT="$(project_status_option "$status")"
        # Rewriting a field that already holds the wanted value spends a GraphQL
        # mutation per task, which is what exhausts the hourly quota on a board
        # this size. Only write when the board disagrees with the CSV.
        WANT_NAME="$(project_status_name "$status")"
        if [[ -n "$ITEM_ID" && -n "$STATUS_FIELD_ID" && -n "$OPT" \
              && "$BOARD_STATUS" != "$WANT_NAME" ]]; then
          echo ">> (sync) board Status ${BOARD_STATUS:-<unset>} -> $WANT_NAME: $ttitle"
          gh project item-edit --id "$ITEM_ID" --project-id "$PROJECT_ID" \
            --field-id "$STATUS_FIELD_ID" --single-select-option-id "$OPT" >/dev/null \
            || echo "!! could not set Status for: $ttitle" >&2
        fi
      fi
    else
      echo "!! (sync) could not resolve issue number for: $ttitle ($repo)" >&2
    fi
  fi
done

echo ">> Done. Review the board at: https://github.com/orgs/$OWNER/projects"
