#!/usr/bin/env bash
# fleet models --check: compare the model list with what the installed CLIs offer. No model is called.
# agy lists its models with `agy models`, Codex with `codex debug models`; Claude Code has no such command.
# Exit 1 when a listed model or effort is not offered, 2 when no CLI could be asked, else 0.
# FLEET_MODELS_SECONDS (default 60) limits each question; it is for the tests.
set -euo pipefail
script=$(realpath -e -- "${BASH_SOURCE[0]}")
engine=${script%/*/*}
source "$engine/scripts/project.sh"
source "$engine/scripts/registry.sh"

fail() {
    printf 'fleet: %s\n' "$1" >&2
    exit 2
}

# offered <cli>: print "<model> <effort>" lines, or fail.
offered() {
    local cli=$1 variable=${1^^}_BIN binary text
    binary=$(worker_binary "$cli" "${!variable:-}" 2>/dev/null) || return 1
    local -a ask=(models)
    [[ $cli == agy ]] || ask=(debug models)
    text=$(timeout --foreground -k 2 "${FLEET_MODELS_SECONDS:-60}" "$binary" "${ask[@]}" </dev/null 2>/dev/null) || return 1
    if [[ $cli == agy ]]; then
        sed -nE 's/^([A-Za-z0-9._-]+)-(low|medium|high|xhigh)([[:space:]].*)?$/\1 \2/p' <<<"$text"
    else
        jq -r '.models[] | .slug as $slug | (.supported_reasoning_levels // [])[].effort | "\($slug) \(.)"' <<<"$text" 2>/dev/null
    fi | grep .
}

! agy_sandbox || fail "$agy_sandbox_text"
if project_at "$PWD"; then registry_load "$main" "$project_top"; else registry_load; fi

asked=0 missing=0
echo 'claude: cannot be checked, Claude Code has no command that lists its models'
for cli in codex agy; do
    if ! list=$(offered "$cli"); then
        printf '%s: could not be asked (not installed, logged out or no answer)\n' "$cli"
        continue
    fi
    asked=1 bad=0
    declare -A has=() known=()
    while read -r model effort; do has["$model $effort"]=1; done <<<"$list"
    for key in "${!reg_tier[@]}"; do
        [[ $key == "$cli "* ]] || continue
        read -r _ model effort <<<"$key"
        known[$model]=1
        [[ -n ${has["$model $effort"]-} ]] || bad=1
    done
    if (( bad )); then
        missing=1
        for tier in "${reg_tiers[@]}"; do
            for model in ${reg_models["$cli $tier"]-}; do
                for effort in ${reg_efforts["$cli $tier $model"]}; do
                    [[ -n ${has["$model $effort"]-} ]] ||
                        printf '%s: NOT OFFERED: %s at %s (%s)\n' "$cli" "$model" "$effort" "$tier"
                done
            done
        done
    else
        printf '%s: every listed model and effort is offered\n' "$cli"
    fi
    while read -r model; do
        [[ -n ${known[$model]-} || $model == *orchestrator* ]] || printf '%s: offered but not listed: %s\n' "$cli" "$model"
    done < <(cut -d' ' -f1 <<<"$list" | sort -u)
done
(( asked )) || exit 2
exit "$missing"
