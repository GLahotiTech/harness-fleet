#!/usr/bin/env bash
# fleet quota: every limit of every installed CLI, read at the same time.
# Usage: quota.sh. For each CLI (claude, codex, agy) it prints each window with the percent left, its
# reset and the tiers it affects, or says that the CLI is not installed, logged out, unreadable or timed
# out. No model is called, and no token or raw CLI output is printed. Exit 0 if one CLI answered, else 1.
# Claude uses the same account as the runs (the worker token file, see claude_token in project.sh).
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
    local lname=${2,,} key model word only= tier out=()
    local -A have=()
    if [[ $1 == claude ]]; then
        for word in opus sonnet haiku fable; do [[ $lname != *"$word"* ]] || only=$word; done
    fi
    for key in "${reg_keys[@]}"; do
        [[ $key == "$1 "* && ${reg_on[$key]} == 1 ]] || continue
        model=${key#* }
        case $1 in
            claude) [[ -z $only || ${model,,} == *"$only"* ]] || continue ;;
            agy)
                if [[ $lname == gemini* ]]; then
                    [[ ${reg_family[$key]} == gemini ]] || continue
                else
                    [[ ${reg_family[$key]} != gemini ]] || continue
                fi
                ;;
        esac
        have[${reg_tier[$key]}]=1
    done
    for tier in entry general expert sota; do
        [[ -z ${have[$tier]-} ]] || out+=("$([[ $tier == sota ]] && echo SOTA || echo "${tier^}")")
    done
    ((${#out[@]})) || { echo "no model"; return; }
    local IFS=, joined
    joined="${out[*]}"
    echo "${joined//,/, }"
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

(($# == 0)) || fail "unexpected argument: $1"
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
for cli in claude codex agy; do
    query "$cli" &
    pids+=($!)
done
wait || true

answered=0
for cli in claude codex agy; do
    state=unreadable
    [[ ! -f "$dir/$cli.state" ]] || state=$(<"$dir/$cli.state")
    if [[ $state != ok ]]; then
        printf '%s: %s\n' "$cli" "$state"
        continue
    fi
    answered=1
    printf '%s:\n' "$cli"
    while IFS=$'\t' read -r name left reset; do
        [[ $left == unknown ]] || left+='%'
        printf '  %-32s %8s left   resets %-26s %s\n' "$name" "$left" "$reset" "$(window_tiers "$cli" "$name")"
    done <"$dir/$cli.windows"
done
((answered))
