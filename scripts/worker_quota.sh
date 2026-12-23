#!/usr/bin/env bash
# Read the available quota before launching a worker task.
#
# Usage: worker_quota.sh <agy|claude|codex> <binary> <min_percent> [model [family]]
#
# A run that starts on an empty quota dies half way and the task is done again, so the launchers
# refuse to start unless every window that applies to the model has at least <min_percent> left.
# Windows (all read-only queries, no model call):
#   agy     `agy usage --json`: the model group, by the model's family in the registry (gemini, else Claude
#           and GPT); skip disabled windows
#   codex   app-server `account/rateLimits/read`: the 5 h and the weekly window
#   claude  `claude -p /usage`: session and weekly windows that apply to the model.
#           CLAUDE_CODE_OAUTH_TOKEN in the environment selects the worker account.
#
# With --list (worker_quota.sh --list <tool> <binary>) it prints every window of the CLI instead, one per
# line on stdout: name, percent left (rounded down to one decimal, or "unknown") and reset, separated by tabs. No window is
# filtered by model, and a CLI that runs out of time exits 5, not 4.
#
# Exit 0 for enough left, 3 for too little left, 4 if the quota could not be read, or 1 for wrong
# usage. The one-line answer goes to stderr. INT, TERM and HUP stop the CLI and exit 130, 143, 129.
# WORKER_QUOTA_SECONDS (1-3600, default 60) limits each query. It is a hook for the tests.
set -u -o pipefail

# Work in the C locale; the CLI gets the caller's.
caller_locale=${LC_ALL-}
caller_has_locale=${LC_ALL+1}
export LC_ALL=C

# Keep Bash's job messages and tool errors off stderr: only the answer goes there.
exec {report}>&2 2>/dev/null

usage() {
    printf 'Usage: worker_quota.sh [--list] <agy|claude|codex> <binary> <min_percent> [model [family]]\n' >&"$report"
    exit 1
}

# unreadable <reason> [code]: the code is only used with --list, where 5 means out of time.
unreadable() {
    printf '%s quota unreadable: %s\n' "$tool" "$1" >&"$report"
    exit $((listing ? ${2-4} : 4))
}

dir=
reaped=0

# timeout leads its own process group and passes TERM on to it, killing 2 s later if the CLI stays.
# A descendant that ignores TERM can outlive the CLI, so kill what is left of the group.
# Only one background job is ever started, so $! is the CLI's timeout.
stop_cli() {
    local pid=${!-}
    [[ -n "$pid" ]] && ((!reaped)) || return 0
    kill -TERM "$pid"
    wait "$pid"
    kill -KILL -- "-$pid"
    reaped=1
}

cleanup() {
    stop_cli
    [[ -z "$dir" ]] || rm -rf -- "$dir"
}

interrupted() {
    trap '' INT TERM HUP
    exit "$1"
}

listing=0
if [[ "${1-}" == --list ]]; then
    (($# == 3)) || usage
    listing=1
    set -- "$2" "$3" 0
fi
(($# >= 3 && $# <= 5)) || usage
tool=$1 binary=$2 minimum=$3 model=${4-} family=${5-}
[[ "$tool" == @(agy|claude|codex) && "$minimum" =~ ^[0-9]{1,3}(\.[0-9]+)?$ ]] || usage

limit=${WORKER_QUOTA_SECONDS-}
if [[ "$limit" =~ ^[0-9]{1,4}$ ]] && ((10#$limit >= 1 && 10#$limit <= 3600)); then
    limit=$((10#$limit))
else
    limit=60
fi

trap cleanup EXIT
trap 'interrupted 130' INT
trap 'interrupted 143' TERM
trap 'interrupted 129' HUP
dir=$(mktemp -d) || unreadable "no temporary directory"

# Replace the current (background) subshell with the CLI under its time limit.
exec_cli() {
    if [[ -n "$caller_has_locale" ]]; then
        export LC_ALL="$caller_locale"
    else
        unset LC_ALL
    fi
    exec timeout -k 2 "$limit" "$binary" "$@" {report}>&-
}

# run_cli <args>: run the CLI to its end, with its output in $dir/out.
run_cli() {
    local code
    # In the background: a trap would wait for a foreground child to end.
    exec_cli "$@" </dev/null >"$dir/out" &
    wait "$!"
    code=$?
    # Whether it finished or ran out of time, leave none of its children behind.
    kill -KILL -- "-$!"
    reaped=1
    ((code != 124 && code != 137)) || unreadable "the CLI did not finish in time" 5
    ((code == 0)) || unreadable "the CLI exited $code"
}

# The readers set $windows to JSON objects {name, left, reset}, one per line. A left that is not a
# number makes the result unknown, unless another window is already too low.
number='def number: type == "number" and isfinite and (isnan | not);'

agy_windows() {
    local wanted=Gemini
    [[ -z "$family" || "$family" == gemini ]] || wanted=Claude
    ((!listing)) || wanted=
    run_cli usage --json
    windows=$(jq -cs --arg wanted "$wanted" "$number"'
        if length != 1 or (.[0].command.data.groups | type) != "array" then error("no groups") else . end
        | .[0].command.data.groups[]
        | select(.name | type == "string" and startswith($wanted))
        | .name as $group
        | .buckets[]?
        | select(.disabled != true)
        | {name: "\($group) \(.window)",
           left: (.remaining_fraction | if number then . * 100 else null end),
           reset: .reset_time}' "$dir/out") || unreadable "agy usage gave no usable JSON"
}

claude_windows() {
    run_cli -p /usage
    windows=$(jq -Rc --arg model "$model" --argjson list "$listing" "$number"'
        capture("^\\s*(?<name>Current [^:]+):\\s*(?<used>[^ %]*)% used(?<rest>.*)")
        | (.name | ascii_downcase) as $name
        | select($list == 1 or (["opus", "sonnet", "haiku", "fable"]
            | any(. as $family | ($name | contains($family))
                and ($model | ascii_downcase | contains($family) | not))
            | not))
        | {name,
           left: (.used | if test("^[0-9]+(\\.[0-9]+)?$") then 100 - tonumber else null end),
           reset: ((.rest | capture("resets (?<at>.*)$") | .at) // "")}' "$dir/out") ||
        unreadable "claude usage could not be parsed"
}

# Keep the answer to request 2; skip everything else.
codex_line() {
    [[ -z "$answer" && "$1" == *'"id"'* ]] || return 0
    answer=$(jq -c 'select(type == "object" and .id == 2)' <<<"$1") || answer=
}

codex_windows() {
    local to from chunk buffer='' alive got status deadline
    answer=
    mkfifo "$dir/in" "$dir/out" || unreadable "no pipes"
    # Read-write, so that no open can block.
    exec {to}<>"$dir/in" || unreadable "no pipes"
    exec {from}<>"$dir/out" || unreadable "no pipes"
    deadline=$((${EPOCHREALTIME/./} + limit * 1000000))
    exec_cli app-server <"$dir/in" >"$dir/out" {to}>&- {from}>&- &
    printf '%s\n' \
        '{"id":1,"method":"initialize","params":{"clientInfo":{"name":"worker-quota","version":"0"}}}' \
        '{"method":"initialized"}' \
        '{"id":2,"method":"account/rateLimits/read"}' >&"$to" || unreadable "no request sent"

    # Holding both ends means EOF never comes: see that the server left, then read what remains.
    while [[ -z "$answer" ]]; do
        alive=1
        kill -0 "$!" || alive=0
        chunk=
        # A short wait; on a timeout Bash still stores what it read.
        read -r -N 4096 -t 0.05 -u "$from" chunk
        status=$?
        ((status == 0 || status > 128)) || unreadable "reading codex app-server failed"
        got=${#chunk}
        while [[ "$chunk" == *$'\n'* && -z "$answer" ]]; do
            codex_line "$buffer${chunk%%$'\n'*}"
            buffer=
            chunk=${chunk#*$'\n'}
            ((${EPOCHREALTIME/./} < deadline)) || break
        done
        buffer+=$chunk
        [[ -z "$answer" ]] || break
        ((${EPOCHREALTIME/./} < deadline)) || unreadable "codex app-server did not answer in time" 5
        ((${#buffer} <= 1048576)) || unreadable "codex app-server sent too long a line"
        ((alive || got)) || unreadable "codex app-server closed before it answered"
    done
    stop_cli

    windows=$(jq -c "$number"'
        .result
        | if (.rateLimits | type) != "object" then error("no rate limits") else . end
        | (select(.ordinaryUsageAllowed == false)
            | {name: "codex usage not allowed", left: 0, reset: ""}),
          (.rateLimits | .primary, .secondary
            | select(type == "object")
            | .resetsAt as $at
            | {name: "codex \(.windowDurationMins) min",
               left: (if (.usedPercent | number) and ($at == null or ($at | number))
                      then 100 - .usedPercent else null end),
               reset: (if ($at | number) and $at != 0
                       then $at | floor | gmtime | strftime("%Y-%m-%dT%H:%M+00:00")
                       else "" end)})' <<<"$answer") || unreadable "codex rate limits read failed"
}

"${tool}_windows"

if ((listing)); then
    jq -r '[.name, (.left | if type == "number" then . * 10 + 0.000001 | floor / 10 | tostring else "unknown" end),
            (.reset | if . == null or . == "" then "unknown" else tostring end)]
           | map(gsub("[[:cntrl:]]"; " ")) | @tsv' <<<"$windows" | grep . ||
        unreadable "no window found"
    exit 0
fi

# Round away float noise, so that a window exactly at the minimum counts as enough. A low window refuses
# the run even if another one could not be read.
result=$(jq -rs --arg tool "$tool" --arg minimum "$minimum" '
    ($minimum | tonumber) as $minimum
    | length as $count
    | map(select(.left | type == "number") | .left |= (. * 1000000 | round) / 1000000)
    | length as $read
    | min_by(.left)
    | if $count == 0 then "4 \($tool) quota unreadable: no window applies"
    elif $read < $count and (. == null or .left >= $minimum)
    then "4 \($tool) quota unreadable: a value is not a number"
    else "\(if .left >= $minimum then 0 else 3 end) \($tool) quota: \(.left * 10 + 0.000001 | floor / 10)% left"
          + " in the tightest window (\(.name)), resets "
          + (.reset | if . == null or . == "" then "unknown" else tostring end)
    end
    | gsub("[[:cntrl:]]"; " ")' <<<"$windows") || unreadable "the windows could not be compared"
[[ "$result" == [034]' '* ]] || unreadable "the windows could not be compared"
printf '%s\n' "${result#* }" >&"$report"
exit "${result%% *}"
