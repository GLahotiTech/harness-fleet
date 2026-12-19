#!/usr/bin/env bash
# Run headless Claude Code (claude -p) boxed on a throwaway copy of one linked worktree.
# The box and what comes back: scripts/worker_box.sh. The login copy is .credentials.json (checked to
# outlast the timeout) or CLAUDE_CODE_OAUTH_TOKEN from a dedicated token file; hooks and MCP are off.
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
  scripts/claude.sh task <worktree> <brief.md> [--read-only] [--sota]
  scripts/claude.sh review <worktree> [--base <ref>] [--goal <text>] [--sota]
  scripts/claude.sh adversarial <worktree> [--base <ref>] [--goal <text>] [--sota] [--] [focus text]'
    exit "$status"
}

if [[ $# == 1 && ( "$1" == --help || "$1" == -h ) ]]; then
    usage 0
fi

# Refuse a login that expires before the run could end, plus 10 minutes. Anything odd is refused.
# jq's own errors are dropped: they can quote the file.
check_claude_login() {
    local need=$((timeout_secs + 600)) verdict
    verdict=$(jq -s -r --argjson need "$need" '
        if length != 1 or (.[0] | type) != "object" then "invalid"
        else
            .[0] as $d
            | (if ($d.claudeAiOauth | type) == "object" then $d.claudeAiOauth.expiresAt else null end) as $nested
            | (if $nested == null then $d.expiresAt else $nested end) as $e
            | if ($d.claudeAiOauth | type) != "object" and $d.claudeAiOauth != null then "badexp"
              elif $e == null then "ok"
              elif ($e | type) != "number" or ($e | isnan or isinfinite) then "badexp"
              else
                  (if $e > 1e12 then $e / 1000 else $e end) - now as $left
                  | if $left < $need then "short \([($left / 60 | floor), 0] | max)" else "ok" end
              end
        end' "$1" 2>/dev/null) || verdict=invalid
    case "$verdict" in
        ok) ;;
        "short "*) fail "OAuth credentials expire in ${verdict#short }m (need $(((need + 59) / 60))m); run 'claude auth login' or set a long-lived token" ;;
        badexp) fail "unexpected expiresAt in $2" ;;
        *) fail "invalid credentials JSON in $2" ;;
    esac
}

# Is $1 exactly one JSON document, and an object?
is_json_object() {
    jq -e -s 'length == 1 and (.[0] | type) == "object"' "$1" >/dev/null 2>&1
}

# Print the response and check the run. Returns 1 for a failed run, whatever fails inside.
check_claude_result() {
    local source=$run/result
    if ((status == 124 || status == 137)); then
        worker_message "timed out after $timeout_spec (exit $status)"
    fi
    if ! is_json_object "$source"; then
        source=$run/last-line
        { LC_ALL=C grep -av '^[[:space:]]*$' "$run/result" || (($? == 1)); } | tail -n 1 >"$source" || return 1
        is_json_object "$source" || {
            worker_message "claude gave no JSON object result (exit $status)"
            return 1
        }
    fi
    jq -r 'if (.result | type) == "string" and .result != "" then .result else empty end' "$source" || return 1
    if ((status == 0)) && jq -e '
        .type == "result" and .subtype == "success" and .is_error == false
        and .api_error_status == null and (.permission_denials == null or .permission_denials == [])
        and (.result | type) == "string" and (.result | test("\\S"))' "$source" >/dev/null 2>&1; then
        return 0
    fi
    jq -r --argjson status "$status" --arg name "$worker_name" '
        "\($name): run failed: exit=\($status), subtype=\(.subtype | tojson), is_error=\(.is_error | tojson), "
        + "api_error_status=\(.api_error_status | tojson), terminal_reason=\(.terminal_reason | tojson), "
        + "permission_denials=\(.permission_denials | tojson)"' "$source" >&2 || true
    return 1
}

parse_worker_args "$@"

model=${CLAUDE_MODEL:-}
if [[ -z "$model" ]]; then
    if [[ "$mode" == adversarial ]]; then
        model=opus
    else
        model=sonnet
    fi
fi
case "$model" in
    haiku) model_tier=entry ;;
    sonnet) model_tier=general ;;
    opus) model_tier=expert ;;
    fable) model_tier=sota ;;
    *) fail "Unknown or disallowed CLAUDE_MODEL: $model" ;;
esac
if [[ "$model_tier" == sota ]] && (( ! sota )); then
    fail "Model $model is SOTA; pass --sota to use it"
fi
if [[ "$mode" == adversarial && "$model_tier" != expert && "$model_tier" != sota ]]; then
    fail "Adversarial mode requires an Expert or SOTA model, got $model ($model_tier)"
fi

effort=${CLAUDE_EFFORT:-}
if [[ -z "$effort" ]]; then
    if [[ "$mode" != adversarial && "$model_tier" == entry ]]; then
        effort=low
    else
        effort=medium
    fi
fi
case "$effort" in
    low|medium|high) ;;
    *) fail "Invalid CLAUDE_EFFORT: $effort (must be low, medium, or high)" ;;
esac
if [[ "$mode" == adversarial && "$effort" == low ]]; then
    fail "Adversarial mode does not allow CLAUDE_EFFORT=low"
fi

parse_worker_timeout CLAUDE_TIMEOUT

claude_bin=$(worker_binary claude "${CLAUDE_BIN:-}") ||
    fail "Expected a native claude executable on PATH or at CLAUDE_BIN"

token_file=
oauth_token=
creds=
if [[ -n "${CLAUDE_TOKEN_FILE+x}" ]]; then
    [[ -f "$CLAUDE_TOKEN_FILE" ]] || fail "CLAUDE_TOKEN_FILE does not exist: $CLAUDE_TOKEN_FILE"
    token_file=$CLAUDE_TOKEN_FILE
elif [[ -f "$HOME/.claude/worker-oauth-token" ]]; then
    token_file=$HOME/.claude/worker-oauth-token
fi

if [[ -n "$token_file" ]]; then
    oauth_token=$(<"$token_file")
    oauth_token=${oauth_token%"${oauth_token##*[![:space:]]}"}
    [[ -n "$oauth_token" ]] || fail "Token file is empty: $token_file"
else
    creds=$HOME/.claude/.credentials.json
    [[ -f "$creds" ]] || fail "claude is not logged in: $creds is missing"
fi

init_worker_run
mkdir -p "$run/claude"
chmod 700 "$run/claude"
if [[ -n "$creds" ]]; then
    # Check the copy: the file that was checked is the file the box gets.
    cp -- "$creds" "$run/claude/.credentials.json"
    check_claude_login "$run/claude/.credentials.json" "$creds"
else
    (umask 077; printf '%s' "$oauth_token" >"$run/claude/worker-oauth-token")
fi

if [[ -n "$oauth_token" ]]; then
    CLAUDE_CODE_OAUTH_TOKEN=$oauth_token check_worker_quota claude "$claude_bin" "$model"
else
    check_worker_quota claude "$claude_bin" "$model"
fi

copy_worker_tree
build_worker_box

box+=(
    --bind "$run/claude" "$HOME/.claude"
    --ro-bind "$claude_bin" "$HOME/.local/bin/claude"
    --setenv PATH "$HOME/.local/bin:/usr/bin"
)
if [[ "$mode" == task ]]; then
    prompt=$(<"$brief")
else
    read_review_prompt
fi

box+=(--setenv DISABLE_AUTOUPDATER 1)
command=("$HOME/.local/bin/claude")
if [[ -n "$oauth_token" ]]; then
    command=(/bin/sh -c '
        CLAUDE_CODE_OAUTH_TOKEN=$(cat -- "$HOME/.claude/worker-oauth-token") || exit 1
        export CLAUDE_CODE_OAUTH_TOKEN
        exec "$@"
    ' sh "${command[@]}")
fi

sys_prompt=()
if [[ -f "$work/CLAUDE.md" ]]; then
    sys_prompt=(--append-system-prompt-file "$worktree/CLAUDE.md")
fi

if (( ! write )); then
    tool_flags=(--tools "Read,Grep,Glob,Bash")
else
    tool_flags=(--disallowedTools "Agent,Task,Skill")
fi

printf '%s' "$prompt" >"$run/prompt"

status=0
run_worker_box "$timeout_spec" "${command[@]}" -p \
    --model "$model" --effort "$effort" \
    --output-format json --no-session-persistence --strict-mcp-config --no-chrome \
    --setting-sources "" --settings '{"disableAllHooks":true}' \
    "${sys_prompt[@]}" "${tool_flags[@]}" \
    --permission-mode bypassPermissions --permission-prompts none \
    <"$run/prompt" >"$run/result" || status=$?

failed=0
check_claude_result || failed=1

return_worker_patch
exit "$failed"
