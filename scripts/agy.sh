#!/usr/bin/env bash
# Run the Antigravity CLI (agy, Gemini or Claude models) boxed on a throwaway copy of one linked worktree.
# The box and what comes back: scripts/worker_box.sh. The login copy is agy's OAuth token.
# .agents/hooks.json (when present) is masked read-only with {} inside the box, so the clone's edit
# guard does not deny edits there; git status inside the box shows it modified, the returned patch
# and git diff <base>...HEAD stay clean.
set -euo pipefail

worker_script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${worker_script%/*}/worker_box.sh"

usage() {
    local status=${1:-2}
    if [[ -n "${FLEET_USAGE-}" ]]; then
        printf '%s\n' "$FLEET_USAGE"
        exit "$status"
    fi
    printf '%s\n' 'Usage:
  scripts/agy.sh task <worktree> <brief.md> [--read-only] [--sota]
  scripts/agy.sh review <worktree> [--base <ref>] [--goal <text>] [--sota]
  scripts/agy.sh adversarial <worktree> [--base <ref>] [--goal <text>] [--sota] [--] [focus text]'
    exit "$status"
}

if [[ $# == 1 && ( "$1" == --help || "$1" == -h ) ]]; then
    usage 0
fi
parse_worker_args "$@"

model=${AGY_MODEL:-}
if [[ -z "$model" ]]; then
    if [[ "$mode" == adversarial ]]; then
        model=gemini-4-neon-medium
    else
        model=gemini-4-hydrogen-medium
    fi
fi
case "$model" in
    gemini-4-hydrogen-low)
        model_tier=entry ;;
    gemini-4-hydrogen-medium|gemini-4-hydrogen-high|claude-sonnet-5-5-low|claude-sonnet-5-5-medium|claude-sonnet-5-5-high)
        model_tier=general ;;
    gemini-4-neon-low|gemini-4-neon-medium|gemini-4-neon-high|gemini-pro-orchestrator-neon|claude-opus-5-5-low|claude-opus-5-5-medium|claude-opus-5-5-high)
        model_tier=expert ;;
    gemini-4-carbon-low|gemini-4-carbon-medium|gemini-4-carbon-high|gemini-pro-orchestrator|gemini-pro-orchestrator-argon)
        model_tier=sota ;;
    *)
        fail "Unknown or disallowed AGY_MODEL: $model" ;;
esac
if [[ "$model_tier" == sota ]] && (( ! sota )); then
    fail "Model $model is SOTA; pass --sota to use it"
fi
if [[ "$mode" == adversarial ]]; then
    if [[ "$model_tier" != expert && "$model_tier" != sota ]]; then
        fail "Adversarial mode requires an Expert or SOTA model, got $model ($model_tier)"
    fi
    if [[ "$model" == *-low ]]; then
        fail "Adversarial mode does not allow -low models: $model"
    fi
fi

parse_worker_timeout AGY_TIMEOUT
agy_bin=$(worker_binary agy "${AGY_BIN:-}") ||
    fail "Expected a native agy executable on PATH or at AGY_BIN"
check_worker_quota agy "$agy_bin" "$model"

init_worker_run

login=$HOME/.gemini/antigravity-cli/antigravity-oauth-token
[[ -f "$login" ]] || fail "agy is not logged in: $login is missing"
mkdir -p "$run/gemini/antigravity-cli"
cp -- "$login" "$run/gemini/antigravity-cli/"

copy_worker_tree
build_worker_box

hooks_bind=()
if [[ -L "$work/.agents" ]]; then
    fail "Refusing symlinked .agents directory in worktree copy"
elif [[ -L "$work/.agents/hooks.json" ]]; then
    fail "Refusing symlinked .agents/hooks.json in worktree copy"
elif [[ -f "$work/.agents/hooks.json" ]]; then
    printf '{}\n' >"$run/empty-hooks.json"
    hooks_bind=(--ro-bind "$run/empty-hooks.json" "$worktree/.agents/hooks.json")
fi

box+=(
    "${hooks_bind[@]}"
    --bind "$run/gemini" "$HOME/.gemini"
    --ro-bind "$agy_bin" "$HOME/.local/bin/agy"
    --setenv PATH "$HOME/.local/bin:/usr/bin"
)
if [[ "$mode" == task ]]; then
    prompt=$(<"$brief")
else
    read_review_prompt
fi

# A tool without an allow rule ends a headless run, so allow everything: the box is the limit.
settings='{"permissions":{"allow":["command(*)","read_file(*)","write_file(*)","read_url(*)"]}}'

hard_timeout=$((timeout_secs + 60))s
status=0
run_worker_box "$hard_timeout" "$HOME/.local/bin/agy" -p "$prompt" \
    --model "$model" --mode accept-edits --settings "$settings" \
    --print-timeout "$timeout_spec" --output-format json </dev/null >"$run/result" || status=$?

if (( status == 124 || status == 137 )); then
    worker_message "timed out after $hard_timeout (exit $status)"
fi

# agy exits 0 with status SUCCESS when a denied tool ended the run, so read the result itself.
# One JSON object is the result. Any failure, jq's included, fails the run; the patch still goes
# through the gate.
agy_result() {
    jq -Rsr --argjson status "$status" '
        (try fromjson catch null) as $result
        | if ($result | type) != "object"
          then "agy.sh: agy gave no JSON result (exit \($status))\n" | halt_error(1)
          else $result end
        | (.response | select(type == "string")),
          (if $status != 0 or .status != "SUCCESS"
                or (.denied_actions != null and .denied_actions != [])
                or (.response | type) != "string" or (.response | test("\\S") | not)
           then "agy.sh: run failed: exit \($status), status \(.status | tojson), denied \(.denied_actions | tojson)\n"
                | halt_error(1)
           else empty end)
    ' "$run/result"
}

failed=0
agy_result || failed=1

return_worker_patch
exit "$failed"
