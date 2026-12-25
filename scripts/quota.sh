#!/usr/bin/env bash
# fleet quota: every limit of every installed CLI, read at the same time.
# Usage: quota.sh [<cli>|none], the harness that runs this session (default: the one whose variable is set).
# quota.sh --pools <cli> asks only that CLI and prints the names of its ranked pools, best first (for handoff.sh).
# For each CLI (claude, codex, agy) it prints each window with the percent left, its
# reset and the tiers it affects, or says that the CLI is not installed, logged out, unreadable or timed
# out. No model is called, and no token or raw CLI output is printed. Exit 0 if one CLI answered, else 1.
# Claude uses the same account as the runs (the worker token file, see claude_token in project.sh).
# It ends with a ranking of the quota pools, for whoever chooses the next worker: Fleet itself never picks one.
# INT, TERM and HUP stop every query and remove the temporary files. WORKER_QUOTA_SECONDS limits a query.
set -euo pipefail
script=$(realpath -e -- "${BASH_SOURCE[0]}")
engine=${script%/*/*}
source "$engine/scripts/project.sh"
source "$engine/scripts/registry.sh"

fail() {
    printf 'fleet: %s\n' "$1" >&2
    exit 2
}

# window_tiers <cli> <window name>: the tiers of the models the window limits, from the registry.
window_tiers() {
    local lname=${2,,} tier model family word only= out=
    if [[ $1 == claude ]]; then
        for word in opus sonnet haiku fable; do [[ $lname != *"$word"* ]] || only=$word; done
    fi
    for tier in "${reg_tiers[@]}"; do
        for model in ${reg_models["$1 $tier"]-}; do
            [[ -z $only || ${model,,} == *"$only"* ]] || continue
            if [[ $1 == agy ]]; then
                family=$(model_family agy "$model")
                [[ $lname == gemini* && $family == gemini || $lname != gemini* && $family != gemini ]] || continue
            fi
            [[ $tier != sota ]] || out+=${out:+, }SOTA
            [[ $tier == sota ]] || out+=${out:+, }${tier^}
            break
        done
    done
    echo "${out:-no model}"
}

# reset_epoch <text>: when a window resets, in seconds, from an ISO time (agy, codex) or as claude prints it:
# "Dec 24, 5:30am (Asia/Kolkata)", or only the time. Prints nothing when it cannot tell.
reset_epoch() {
    local text=$1 zone day clock at year
    if [[ $text =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T ]]; then
        date -d "$text" +%s 2>/dev/null || true
        return 0
    fi
    [[ $text =~ ^(([A-Z][a-z]{2}\ [0-9]{1,2}),\ )?([0-9]{1,2}(:[0-9]{2})?[ap]m)(\ \(([A-Za-z0-9_+/-]+)\))?$ ]] || return 0
    day=${BASH_REMATCH[2]} clock=${BASH_REMATCH[3]} zone=${BASH_REMATCH[6]}
    # date takes an unknown zone for UTC without a word.
    [[ -z $zone || -f /usr/share/zoneinfo/$zone ]] || return 0
    [[ -z $zone ]] || local -x TZ=$zone
    if [[ -z $day ]]; then
        at=$(date -d "$(date -d "@$now" +%F) $clock" +%s 2>/dev/null) || return 0
        ((at > now - 3600)) || at=$((at + 86400))
    else
        # The year is not given: take the one that puts the day nearest to now.
        year=$(date -d "@$now" +%Y)
        at=$(date -d "$day $year $clock" +%s 2>/dev/null) || return 0
        if ((at < now - 15552000)); then
            at=$(date -d "$day $((year + 1)) $clock" +%s 2>/dev/null) || return 0
        elif ((at > now + 15552000)); then
            at=$(date -d "$day $((year - 1)) $clock" +%s 2>/dev/null) || return 0
        fi
    fi
    printf '%s\n' "$at"
}

# pool <label> <cli> <window name pattern>...: add the windows of one pool that match a pattern to $dir/pools.
pool() {
    local label=$1 cli=$2 name left reset pattern reserved=false
    shift 2
    # A worker token is taken for another account than the session's, unless the harness was named by hand.
    [[ $orchestrators != *" $cli "* || ( $cli == claude && -n $oauth_token && $explicit == 0 ) ]] || reserved=true
    while IFS=$'\t' read -r name left reset; do
        for pattern; do
            # shellcheck disable=SC2053
            [[ $name == $pattern ]] || continue
            jq -cn --arg pool "$label" --arg name "$name" --arg left "$left" --arg at "$(reset_epoch "$reset")" \
                --argjson reserved "$reserved" '$ARGS.named' >>"$dir/pools"
            break
        done
    done <"$dir/$cli.windows"
}

# rank: print the pools, best first. Score: the weekly percent left per hour until its reset (at least 5 hours,
# at most and when unknown a week), scaled down when a shorter window has less than 20% left or the week less
# than 10%. A pool of the harness that runs this session keeps a reserve of 30% and 10%: below it ranks last.
rank() {
    local name word others=()
    now=$(date +%s)
    : >"$dir/pools"
    claude_token || oauth_token=
    if [[ -f $dir/claude.ok ]]; then
        # A model with a window of its own is a pool of its own, limited by the shared windows too.
        for word in opus sonnet haiku fable; do
            name=$(cut -f1 "$dir/claude.windows" | grep -im1 "$word") || continue
            [[ $(window_tiers claude "$name") != @(SOTA|'no model') ]] || continue
            others+=("${word^}")
            pool "claude ${word^}" claude "$name" 'Current session' '*all models*'
        done
        # What is left for the shared pool: a model that has no window of its own and is not SOTA.
        for name in ${reg_models["claude entry"]-} ${reg_models["claude general"]-} ${reg_models["claude expert"]-}; do
            for word in "${others[@]}"; do [[ ${name,,} != *"${word,,}"* ]] || continue 2; done
            pool "claude${others[*]:+ (not ${others[*]})}" claude 'Current session' '*all models*'
            break
        done
    fi
    [[ ! -f $dir/codex.ok || $(window_tiers codex all) == @(SOTA|'no model') ]] || pool codex codex '*'
    if [[ -f $dir/agy.ok ]]; then
        [[ $(window_tiers agy gemini) == @(SOTA|'no model') ]] || pool 'agy Gemini' agy 'Gemini*'
        [[ $(window_tiers agy claude) == @(SOTA|'no model') ]] || pool 'agy Claude' agy '[!G]*'
    fi
    jq -rs --argjson now "$now" --arg minimum "$minimum" '
        ($minimum | tonumber) as $minimum
        | def weekly: (.name | ascii_downcase | contains("week"))
              or ((.name | capture("^codex (?<m>[0-9]+) min$") | .m | tonumber) // 0) > 1440;
        def hours: if .at == "" then 168 else [168, ([5, ((.at | tonumber) - $now) / 3600] | max)] | min end;
        [group_by(.pool)[]
            | {pool: .[0].pool, reserved: .[0].reserved,
               left: map(.left | tonumber? // null),
               week: map(select(weekly) | {left: (.left | tonumber? // null), hours: hours}),
               short: map(select(weekly | not) | .left | tonumber? // null)}
            | if any(.left[]; . != null and . < $minimum) then .why = "below \($minimum)%"
              elif any(.left[]; . == null) then .why = "a limit cannot be read"
              elif .week == [] then .why = "no weekly limit"
              else
                (.week | map(.left) | min) as $week | (.short | min // 100) as $short
                | .score = (.week | map(.left / .hours) | min) * ([1, $short / 20] | min) * ([1, $week / 10] | min)
                | .kept = (.reserved and ($short < 30 or $week < 10))
              end]
        | (map(select(.why == null)) | sort_by([.kept, -.score])) as $ranked
        | map(select(.why != null)) as $out
        | "", "Use first (weekly percent left per hour until the reset; the review still needs another model family):",
          ($ranked | to_entries[] | "  \(.key + 1). \(.value.pool)  \(.value.score * 100 | round / 100)"
              + (if .value.kept then "  (last: reserve of the harness that runs this session)" else "" end)),
          (if $ranked == [] then "  none: ask which subscription may be used up" else empty end),
          ($out[] | "  not ranked: \(.pool), \(.why)")' "$dir/pools"
}

# query <cli>: runs as a background job and writes $dir/<cli>.state (and .windows when it answered).
# A TERM from the parent stops the check or query that is running.
query() {
    local cli=$1 variable=${1^^}_BIN binary code=0
    status_child= child=
    trap 'stop_children; exit 143' TERM
    if ! binary=$(worker_binary "$cli" "${!variable:-}" 2>/dev/null); then
        echo "not installed" >"$dir/$cli.state"
        return 0
    fi
    if [[ $cli == claude ]]; then
        if ! claude_token; then
            echo "unreadable: $token_problem" >"$dir/$cli.state"
            return 0
        fi
        [[ -z $oauth_token ]] || export CLAUDE_CODE_OAUTH_TOKEN=$oauth_token
    fi
    # Not in $(...), so that the trap above can reach the check.
    check_status "$binary" "$cli" >"$dir/$cli.login"
    if [[ $(<"$dir/$cli.login") == out ]]; then
        echo "logged out" >"$dir/$cli.state"
        return 0
    fi
    "$engine/scripts/worker_quota.sh" --list "$cli" "$binary" >"$dir/$cli.windows" 2>/dev/null </dev/null &
    child=$!
    wait "$child" || code=$?
    case $code in
        0) echo ok ;;
        5) echo "timed out" ;;
        *) echo unreadable ;;
    esac >"$dir/$cli.state"
}

stop_children() {
    local pid
    for pid in "$status_child" "$child"; do
        [[ -z $pid ]] || kill -TERM "$pid" 2>/dev/null || true
    done
    wait || true
}

# On a signal, stop every query (each one stops its own CLI and removes its own files) and leave.
pids=()
finish() {
    trap '' INT TERM HUP
    local pid
    for pid in "${pids[@]}"; do kill -TERM "$pid" 2>/dev/null || true; done
    wait || true
    exit "$1"
}

clis=(claude codex agy) pools_only=0
if [[ ${1-} == --pools ]]; then
    [[ $# == 2 && $2 == @(claude|codex|agy) ]] || fail '--pools needs claude, codex or agy'
    clis=("$2") pools_only=1
    set -- none
fi
(($# <= 1)) && [[ ${1-none} == @(claude|codex|agy|none) ]] || fail "unexpected argument: $1"
orchestrators=" ${1-} " explicit=$#
minimum=${WORKER_QUOTA_MIN:-$quota_minimum}
[[ $minimum =~ ^[0-9]{1,2}(\.[0-9]+)?$ ]] || fail "Invalid WORKER_QUOTA_MIN: $minimum (expected 0-99)"
if ((!$#)); then
    [[ -z ${CLAUDECODE-} ]] || orchestrators+='claude '
    [[ -z ${CODEX_THREAD_ID-} ]] || orchestrators+='codex '
    [[ -z ${ANTIGRAVITY_AGENT-} ]] || orchestrators+='agy '
fi
! agy_sandbox || fail "$agy_sandbox_text"
dir=$(mktemp -d) || fail "no temporary directory"
trap 'rm -rf -- "$dir"' EXIT
trap 'finish 130' INT
trap 'finish 143' TERM
trap 'finish 129' HUP

if project_at "$PWD"; then
    registry_load "$main" "$project_top"
else
    registry_load
fi

# Background jobs start with INT ignored, so the signals reach them as TERM from finish.
for cli in "${clis[@]}"; do
    query "$cli" &
    pids+=($!)
done
wait || true

if ((pools_only)); then
    [[ $(cat "$dir/${clis[0]}.state" 2>/dev/null) == ok ]] || exit 1
    : >"$dir/${clis[0]}.ok"
    rank | sed -nE 's/^  [0-9]+\. (.*)  [0-9.]+( .*)?$/\1/p'
    exit 0
fi

answered=0
for cli in claude codex agy; do
    state=unreadable
    [[ ! -f "$dir/$cli.state" ]] || state=$(<"$dir/$cli.state")
    if [[ $state != ok ]]; then
        printf '%s: %s\n' "$cli" "$state"
        continue
    fi
    answered=1
    : >"$dir/$cli.ok"
    printf '%s:\n' "$cli"
    while IFS=$'\t' read -r name left reset; do
        [[ $left == unknown ]] || left+='%'
        printf '  %-32s %8s left   resets %-26s %s\n' "$name" "$left" "$reset" "$(window_tiers "$cli" "$name")"
    done <"$dir/$cli.windows"
done
((!answered)) || rank
((answered))
