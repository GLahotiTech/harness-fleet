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
    if [[ -n "${FLEET_USAGE-}" ]]; then
        printf '%s\n' "$FLEET_USAGE"
        exit "$status"
    fi
    printf '%s\n' 'Usage:
  scripts/codex.sh task <worktree> <brief.md> [--read-only] [--sota] [--low-quota] [--tier <tier>] [--effort <effort>] [--model <name>]
  scripts/codex.sh critique <checkout> <plan.md> [--sota] [--low-quota] [--tier <tier>] [--effort <effort>] [--model <name>]
  scripts/codex.sh review <checkout> [--base <ref>] [--goal <text>] [--sota] [--low-quota] [--strict] [--tier <tier>] [--effort <effort>] [--model <name>]
  scripts/codex.sh adversarial <checkout> [--base <ref>] [--goal <text>] [--sota] [--low-quota] [--tier <tier>] [--effort <effort>] [--model <name>] [--] [focus text]'
    exit "$status"
}

if [[ $# == 1 && ( "$1" == --help || "$1" == -h ) ]]; then
    usage 0
fi
parse_worker_args "$@"

select_model codex

parse_worker_timeout CODEX_TIMEOUT
save_step codex

codex_bin=$(worker_binary codex "${CODEX_BIN:-}") ||
    fail "Expected a native codex executable on PATH or at CODEX_BIN"
bin_dir=$(dirname -- "$codex_bin")
release=$(dirname -- "$bin_dir")
box_home=$(realpath -- "$HOME")
# The release directory is mounted read-only at its own path, so it may not overlap the checkout.
if [[ "${bin_dir##*/}" != bin || "$box_home/.codex/" == "${release%/}/"* ||
      "$box_home/.local/bin/" == "${release%/}/"* ||
      "$release/" == "$worktree/"* || "$worktree/" == "${release%/}/"* ||
      ! -f "$codex_bin" || ! -x "$codex_bin" || ! -f "$release/bin/codex-exec-server" || ! -x "$release/bin/codex-exec-server" ]]; then
    fail "Expected a Codex release with bin/codex and bin/codex-exec-server: $release"
fi

check_worker_quota codex "$codex_bin"
init_worker_run

# Write the login copy, or refuse. Anything unexpected in the login is a refusal.
# No token text is printed: jq's errors are dropped.
copy_codex_login() {
    (
        umask 077
        set -o noclobber
        mkdir -m 700 "$run/codex" &&
        jq -s --argjson timeout "$timeout_secs" '
            def part: gsub("-"; "+") | gsub("_"; "/")
                | . + ([range((4 - length % 4) % 4) | "="] | join("")) | @base64d | fromjson;
            if length == 1 and (.[0] | type) == "object" and (.[0].tokens | type) == "object"
                    and (.[0].tokens.access_token | type) == "string"
            then .[0] else error("login") end
            | (.tokens.access_token | split(".")) as $parts
            | if ($parts | length) == 3
                    and all($parts[]; test("\\A[A-Za-z0-9_-]+\\z"))
                    and ($parts[0] | part | type) == "object"
                    and ($parts[1] | part | .exp | type) == "number"
                    and ($parts[1] | part | .exp) >= now + $timeout + 600
                    and ($parts[1] | part | .exp) < 1e11
              then .tokens.refresh_token = "" | .last_refresh = (now | floor | todate)
              else error("login") end
        ' "$HOME/.codex/auth.json" >"$run/codex/auth.json"
    ) 2>/dev/null
}

copy_codex_login || fail "run codex in a terminal once to refresh the login"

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

announce_model
copy_worker_tree
build_worker_box
box+=(
    --bind "$run/codex" "$HOME/.codex"
    --ro-bind "$release" "$release"
    --setenv PATH "$release/bin:$HOME/.local/bin:/usr/bin"
    --setenv CODEX_HOME "$HOME/.codex"
)

args=(-)
if [[ "$mode" == task ]]; then
    read_task_prompt
    input=$run/prompt
    printf '%s' "$prompt" >"$input"
else
    read_review_prompt
    if [[ "$mode" == review && -z "$goal" && -z "$rules" ]]; then
        # No project rules and no goal: Codex's own review prompt does the job.
        args=(review --base "$base")
        input=/dev/null
    else
        [[ "$mode" != review ]] || args=(review -)
        input=$run/prompt
        printf '%s' "$prompt" >"$input"
    fi
fi

status=0
run_worker_box "$timeout_spec" "$codex_bin" exec \
    --dangerously-bypass-approvals-and-sandbox --ephemeral --strict-config --json \
    "${args[@]}" <"$input" >"$run/result" || status=$?

# Print the final answer of the last completed turn, or the reason the run failed. Any failure,
# jq's included, fails the run; the patch still goes through the gate.
codex_result() {
    if (( status == 124 )); then
        worker_message "timed out after $timeout_spec"
    elif (( status == 137 )); then
        worker_message "timed out or killed by the memory budget"
    fi
    jq -nrR --argjson status "$status" --arg mode "$mode" '
        def message($kind): if type == "string" and length > 0 then . else $kind end;
        reduce inputs as $line (
            {n: 0, last: null, failed: false, response: "", pending: "", errors: [], done: 0};
            .n += 1
            | ([$line | try fromjson catch empty] | .[0]) as $event
            | if ($event | type) == "object" and ($event.type | type) == "string" then
                $event.type as $kind
                | (if ($kind | startswith("turn.")) then .last = $kind else . end)
                | if $kind == "turn.started" then .pending = ""
                  elif $kind == "turn.completed" then .done = .n | .response = .pending | .pending = ""
                  elif $kind == "turn.failed" then
                      .failed = true
                      | .errors += [{kind: $kind, n: .n,
                          message: ($event.error | if type == "object" then .message else . end | message($kind))}]
                  elif $kind == "error" then
                      .errors += [{kind: $kind, n: .n, message: ($event.message | message($kind))}]
                  elif $kind == "item.completed" and ($event.item | type) == "object"
                          and $event.item.type == "agent_message"
                          and ($event.item.phase == null or $event.item.phase == "final_answer")
                  then .pending = $event.item.text
                  else . end
              else . end)
        | . as $s
        | ($s.errors[]
            | "codex.sh: \(if .kind == "error" and .n < $s.done then "warning" else .kind end): \(.message)\n"
            | stderr | empty),
          (if $mode == "review" and ($s.response | type) == "string" and ($s.response == "Review was interrupted. Please re-run /review and wait for it to complete." or $s.response == "Reviewer failed to output a response.")
           then "codex.sh: \($s.response)\n" | halt_error(1)
           elif $status != 0 or $s.last != "turn.completed" or $s.failed
                or any($s.errors[]; .n > $s.done)
                or ($s.response | type) != "string" or ($s.response | test("\\S") | not)
           then "codex.sh: run failed (exit \($status), last turn event: \($s.last // "none"))\n" | halt_error(1)
           else $s.response end)
    ' "$run/result"
}

failed=0
codex_result || failed=1

return_worker_patch
(( failed )) || ask_second_review
exit "$failed"
