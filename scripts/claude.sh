#!/usr/bin/env bash
# Run headless Claude Code (claude -p) boxed on a throwaway copy of one linked worktree.
# The box and what comes back: scripts/worker_box.sh. The login copy is .credentials.json (checked to
# outlast the timeout) or CLAUDE_CODE_OAUTH_TOKEN from a dedicated token file; hooks and MCP are off.
set -euo pipefail

worker_script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${worker_script%/*}/worker_box.sh"

usage() {
    local status=${1:-2}
    printf '%s\n' 'Usage:
  scripts/claude.sh task <worktree> <brief.md> [--read-only] [--sota]
  scripts/claude.sh review <worktree> [--base <ref>] [--goal <text>] [--sota]
  scripts/claude.sh adversarial <worktree> [--base <ref>] [--goal <text>] [--sota] [--] [focus text]'
    exit "$status"
}

if [[ $# == 1 && ( "$1" == --help || "$1" == -h ) ]]; then
    usage 0
fi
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
    haiku) model_cat=low ;;
    sonnet) model_cat=mid ;;
    opus) model_cat=high ;;
    fable) model_cat=sota ;;
    *) fail "Unknown or disallowed CLAUDE_MODEL: $model" ;;
esac
if [[ "$model_cat" == sota ]] && (( ! sota )); then
    fail "Model $model is SOTA; pass --sota to use it"
fi
if [[ "$mode" == adversarial && "$model_cat" != high && "$model_cat" != sota ]]; then
    fail "Adversarial mode requires a High or SOTA model, got $model ($model_cat)"
fi

effort=${CLAUDE_EFFORT:-}
if [[ -z "$effort" ]]; then
    if [[ "$mode" != adversarial && "$model_cat" == low ]]; then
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
    python3 -I - "$creds" "$timeout_secs" <<'PY' || exit 2
import json
import sys
from datetime import datetime, timezone

creds_path, timeout_secs = sys.argv[1], int(sys.argv[2])
try:
    with open(creds_path, encoding="utf-8") as f:
        data = json.load(f)
except (OSError, ValueError):
    sys.exit(f"claude.sh: invalid credentials JSON in {creds_path}")

if not isinstance(data, dict):
    sys.exit(f"claude.sh: credentials JSON must be an object in {creds_path}")

oauth = data.get("claudeAiOauth")
exp = oauth.get("expiresAt") if isinstance(oauth, dict) else None
if exp is None:
    exp = data.get("expiresAt")

if exp is not None:
    exp_ts = None
    if isinstance(exp, (int, float)) and not isinstance(exp, bool):
        exp_ts = exp / 1000.0 if exp > 1e12 else float(exp)
    elif isinstance(exp, str):
        try:
            num = float(exp)
        except ValueError:
            try:
                dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
            except ValueError:
                sys.exit(f"claude.sh: unparseable expiresAt in {creds_path}")
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            exp_ts = dt.timestamp()
        else:
            exp_ts = num / 1000.0 if num > 1e12 else num
    else:
        sys.exit(f"claude.sh: invalid expiresAt type in {creds_path}")

    remaining = exp_ts - datetime.now(timezone.utc).timestamp()
    needed = timeout_secs + 600
    if remaining < needed:
        rem_mins = max(0, int(remaining // 60))
        need_mins = int((needed + 59) // 60)
        sys.exit(
            f"claude.sh: OAuth credentials expire in {rem_mins}m (need {need_mins}m); "
            "run 'claude auth login' or set a long-lived token"
        )
PY
fi

if [[ -n "$oauth_token" ]]; then
    CLAUDE_CODE_OAUTH_TOKEN=$oauth_token check_worker_quota claude "$claude_bin" "$model"
else
    check_worker_quota claude "$claude_bin" "$model"
fi
init_worker_run

mkdir -p "$run/claude"
chmod 700 "$run/claude"
if [[ -n "$creds" ]]; then
    cp -- "$creds" "$run/claude/.credentials.json"
else
    (umask 077; printf '%s' "$oauth_token" >"$run/claude/worker-oauth-token")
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
python3 -I - "$run/result" "$status" "$timeout_spec" <<'PY' || failed=1
import json
import sys

result_path, status_str, timeout_spec = sys.argv[1], sys.argv[2], sys.argv[3]
status = int(status_str)

if status in (124, 137):
    print(f"claude.sh: timed out after {timeout_spec} (exit {status})", file=sys.stderr)

try:
    with open(result_path, encoding="utf-8") as file:
        raw = file.read()
except OSError as exc:
    sys.exit(f"claude.sh: failed to read result ({exc}, exit {status})")

result = None
try:
    result = json.loads(raw)
except ValueError:
    lines = [line for line in raw.splitlines() if line.strip()]
    if lines:
        try:
            result = json.loads(lines[-1])
        except ValueError:
            result = None

if not isinstance(result, dict):
    sys.exit(f"claude.sh: claude gave no JSON object result (exit {status})")

response = result.get("result") if isinstance(result.get("result"), str) else ""
if response:
    print(response)

ok = (
    status == 0
    and result.get("type") == "result"
    and result.get("subtype") == "success"
    and result.get("is_error") is False
    and result.get("api_error_status") is None
    and not result.get("permission_denials")
    and bool(response.strip())
)

if not ok:
    sys.exit(
        "claude.sh: run failed: "
        f"exit={status}, subtype={result.get('subtype')}, "
        f"is_error={result.get('is_error')}, api_error_status={result.get('api_error_status')}, "
        f"terminal_reason={result.get('terminal_reason')}, "
        f"permission_denials={result.get('permission_denials')}"
    )
PY

return_worker_patch
exit "$failed"
