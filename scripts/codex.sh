#!/usr/bin/env bash
# Run headless Codex (codex exec, codex exec review) boxed on a throwaway copy of one linked worktree.
# The box and what comes back: scripts/worker_box.sh. Codex's own sandbox cannot start inside the box,
# so it runs with approvals and its sandbox off. CODEX_HOME is private: a generated config (hooks,
# plugins, apps, browser, computer use, web search and sub-agents off) and a login copy whose access
# token must outlast the timeout and whose refresh token is removed, so the host login never rotates
# and is never written.
set -euo pipefail

worker_script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${worker_script%/*}/worker_box.sh"

usage() {
    local status=${1:-2}
    printf '%s\n' 'Usage:
  scripts/codex.sh task <worktree> <brief.md> [--read-only] [--sota]
  scripts/codex.sh review <worktree> [--base <ref>] [--goal <text>] [--sota]
  scripts/codex.sh adversarial <worktree> [--base <ref>] [--goal <text>] [--sota] [--] [focus text]'
    exit "$status"
}

if [[ $# == 1 && ( "$1" == --help || "$1" == -h ) ]]; then
    usage 0
fi
parse_worker_args "$@"

model=${CODEX_MODEL-}
if [[ ! -v CODEX_MODEL ]]; then
    if [[ "$mode" == adversarial ]]; then
        model=gpt-6.2-sol
    else
        model=gpt-6.1-terra
    fi
fi
case "$model" in
    gpt-6-luna) model_cat=low ;;
    gpt-6.1-terra) model_cat=mid ;;
    gpt-6.2-sol) model_cat=high ;;
    gpt-6.3-astra) model_cat=sota ;;
    *) fail "Unknown or disallowed CODEX_MODEL: $model" ;;
esac
if [[ "$model_cat" == sota ]] && (( ! sota )); then
    fail "Model $model is SOTA; pass --sota to use it"
fi
if [[ "$mode" == adversarial && "$model_cat" != high && "$model_cat" != sota ]]; then
    fail "Adversarial mode requires a High or SOTA model, got $model ($model_cat)"
fi

effort=${CODEX_EFFORT-}
if [[ ! -v CODEX_EFFORT ]]; then
    if [[ "$mode" != adversarial && "$model_cat" == low ]]; then
        effort=low
    else
        effort=medium
    fi
fi
case "$effort" in
    low|medium|high) ;;
    *) fail "Invalid CODEX_EFFORT: $effort (must be low, medium, or high)" ;;
esac
if [[ "$mode" == adversarial && "$effort" == low ]]; then
    fail "Adversarial mode does not allow CODEX_EFFORT=low"
fi

parse_worker_timeout CODEX_TIMEOUT

codex_bin=$(worker_binary codex "${CODEX_BIN:-}") ||
    fail "Expected a native codex executable on PATH or at CODEX_BIN"
bin_dir=$(dirname -- "$codex_bin")
release=$(dirname -- "$bin_dir")
box_home=$(realpath -- "$HOME")
# The linked worktree is inside main, so this also rejects any overlap with the worktree.
if [[ "${bin_dir##*/}" != bin || "$box_home/.codex/" == "${release%/}/"* ||
      "$box_home/.local/bin/" == "${release%/}/"* ||
      "$release/" == "$main/"* || "$main/" == "${release%/}/"* ||
      ! -f "$codex_bin" || ! -x "$codex_bin" || ! -f "$release/bin/codex-exec-server" || ! -x "$release/bin/codex-exec-server" ]]; then
    fail "Expected a Codex release with bin/codex and bin/codex-exec-server: $release"
fi

check_worker_quota codex "$codex_bin"
init_worker_run

auth_file=$HOME/.codex/auth.json
[[ -e "$auth_file" ]] || fail "codex is not logged in: $auth_file is missing"
mkdir -m 700 "$run/codex"
python3 -I - "$auth_file" "$run/codex/auth.json" "$timeout_secs" <<'PY' || exit 2
import base64
import json
import math
import os
import re
import sys
from datetime import datetime, timezone

source, destination, timeout_secs = sys.argv[1:]
now = datetime.now(timezone.utc)
try:
    with open(source, encoding="utf-8") as auth:
        data = json.load(auth)
    tokens = data["tokens"]
    header, payload, signature = tokens["access_token"].split(".")
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in (header, payload, signature)):
        raise ValueError
    header_json = json.loads(base64.urlsafe_b64decode(header + "=" * (-len(header) % 4)))
    if not isinstance(header_json, dict):
        raise ValueError
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    exp = claims["exp"]
    if (
        type(exp) not in (int, float)
        or not math.isfinite(exp)
        or exp < now.timestamp() + int(timeout_secs) + 600
    ):
        raise ValueError
except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
    sys.exit("codex.sh: run codex in a terminal once to refresh the login")

tokens["refresh_token"] = ""
data["last_refresh"] = now.isoformat().replace("+00:00", "Z")
flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
with os.fdopen(os.open(destination, flags, 0o600), "w", encoding="utf-8") as auth:
    json.dump(data, auth)
PY

cat >"$run/codex/config.toml" <<EOF
model = "$model"
model_reasoning_effort = "$effort"
approval_policy = "never"
web_search = "disabled"
project_doc_fallback_filenames = ["CLAUDE.md"]

[agents]
enabled = false

[features]
hooks = false
plugins = false
apps = false
remote_plugin = false
browser_use = false
browser_use_external = false
computer_use = false
image_generation = false
daemon_auto_start = false
daemon_updates = false
EOF

copy_worker_tree
build_worker_box
box+=(
    --bind "$run/codex" "$HOME/.codex"
    --ro-bind "$release" "$release"
    --setenv PATH "$release/bin:$HOME/.local/bin:/usr/bin"
    --setenv CODEX_HOME "$HOME/.codex"
)

args=(-)
if [[ "$mode" == review && -z "$goal" ]]; then
    args=(review --base "$base")
    input=/dev/null
elif [[ "$mode" == task ]]; then
    input=$brief
else
    [[ "$mode" != review ]] || args=(review -)
    read_review_prompt
    input=$run/prompt
    printf '%s' "$prompt" >"$input"
fi

status=0
run_worker_box "$timeout_spec" "$codex_bin" exec \
    --dangerously-bypass-approvals-and-sandbox --ephemeral --strict-config --json \
    "${args[@]}" <"$input" >"$run/result" || status=$?

failed=0
python3 -I - "$run/result" "$status" "$timeout_spec" "$mode" <<'PY' || failed=1
import json
import sys

result_path, status_str, timeout_spec, mode = sys.argv[1:]
status = int(status_str)
if status == 124:
    print(f"codex.sh: timed out after {timeout_spec}", file=sys.stderr)
elif status == 137:
    print("codex.sh: timed out or killed by the memory budget", file=sys.stderr)

last_turn = None
turn_failed = False
response = ""
pending_response = ""
errors = []
completed_at = 0
with open(result_path, encoding="utf-8", errors="replace") as result:
    for line_number, line in enumerate(result, 1):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or not isinstance(kind := event.get("type"), str):
            continue
        if kind.startswith("turn."):
            last_turn = kind
        if kind == "turn.started":
            pending_response = ""
        elif kind == "turn.completed":
            completed_at = line_number
            response, pending_response = pending_response, ""
        elif kind == "turn.failed":
            turn_failed = True
            detail = event.get("error")
            message = detail.get("message") if isinstance(detail, dict) else detail
            errors.append((kind, line_number, message))
        elif kind == "error":
            errors.append((kind, line_number, event.get("message")))
        elif kind == "item.completed":
            item = event.get("item")
            if (
                isinstance(item, dict)
                and item.get("type") == "agent_message"
                and item.get("phase") in (None, "final_answer")
            ):
                pending_response = item.get("text")

for kind, line_number, message in errors:
    label = "warning" if kind == "error" and line_number < completed_at else kind
    print(f"codex.sh: {label}: {message or kind}", file=sys.stderr)

# Native reviews emit these as ordinary, unphased agent messages in Codex 0.178.0.
if mode == "review" and response in (
    "Review was interrupted. Please re-run /review and wait for it to complete.",
    "Reviewer failed to output a response.",
):
    sys.exit(f"codex.sh: {response}")

if (
    status or any(line_number > completed_at for _, line_number, _ in errors)
    or last_turn != "turn.completed" or turn_failed
    or not isinstance(response, str) or not response.strip()
):
    sys.exit(f"codex.sh: run failed (exit {status}, last turn event: {last_turn})")

print(response)
PY

return_worker_patch
exit "$failed"
