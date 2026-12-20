# The model registry: which models each CLI may run, with family, tier and effort. Sourced by the
# launchers (through worker_box.sh) and by bin/fleet. Needs project.sh and a fail function.
# Lines: templates/tiers (shipped) and .fleet/tiers (project), read from the default branch's last
# commit. The text is only parsed, never run.

registry_file=${BASH_SOURCE[0]%/*/*}/templates/tiers
reg_name='^[A-Za-z0-9][A-Za-z0-9._-]*$'
# Keyed by "<cli> <model>", and for the defaults by "<cli> <tier>".
declare -gA reg_src=() reg_family=() reg_tier=() reg_effort=() reg_on=() reg_default=() reg_shipped_default=() reg_project_default=()
reg_keys=()

# registry_parse <text> <label> <shipped|project>: add the lines to the registry or stop the run.
registry_parse() {
    local text=$1 label=$2 origin=$3 line n=0 key problem
    local -a f
    local -A seen=() flagged=()
    while IFS= read -r line || [[ -n $line ]]; do
        n=$((n + 1))
        [[ $line =~ ^[[:space:]]*(#|$) ]] && continue
        read -r -a f <<<"$line"
        problem=$(registry_check "$origin" "${f[@]}")
        [[ -z $problem ]] || fail "$label line $n: $problem"
        key="${f[0]} ${f[1]}"
        [[ -z ${seen[$key]-} ]] || fail "$label line $n: ${f[1]} is listed twice for ${f[0]}"
        seen[$key]=1
        [[ $origin != project ]] || reg_src[$key]=project
        if (( ${#f[@]} == 3 )); then
            [[ -n ${reg_family[$key]-} ]] || fail "$label line $n: ${f[1]} is not a model of ${f[0]}, so it cannot be switched off"
            reg_on[$key]=0
            continue
        fi
        if [[ ${f[5]-} == default ]]; then
            [[ -z ${flagged["${f[0]} ${f[3]}"]-} ]] || fail "$label line $n: two default models for ${f[0]} ${f[3]}"
            flagged["${f[0]} ${f[3]}"]=${f[1]}
        fi
        [[ -n ${reg_family[$key]-} ]] || reg_keys+=("$key")
        reg_family[$key]=${f[2]} reg_tier[$key]=${f[3]} reg_effort[$key]=${f[4]} reg_on[$key]=1
    done <<<"$text"
    if [[ $origin == shipped ]]; then
        for key in "${!flagged[@]}"; do reg_shipped_default[$key]=${flagged[$key]}; done
    else
        for key in "${!flagged[@]}"; do reg_project_default[$key]=${flagged[$key]}; done
    fi
}

# registry_check <origin> <field>...: print what is wrong with one line, or nothing.
registry_check() {
    local origin=$1 cli=${2-} model=${3-} family=${4-} tier=${5-} effort=${6-} flag=${7-}
    shift
    [[ $cli == @(claude|codex|agy) ]] || { echo "unknown CLI: $cli"; return; }
    [[ $model =~ $reg_name ]] || { echo "invalid model name: $model (letters, digits, . _ - only)"; return; }
    if (( $# == 3 )) && [[ $family == off ]]; then
        [[ $origin == project ]] || echo "off is only for project lines"
        return
    fi
    (( $# == 5 || $# == 6 )) || { echo "expected: <cli> <model> <family> <tier> <effort> [default], or <cli> <model> off"; return; }
    [[ $family == @(claude|gpt|gemini) ]] || { echo "unknown family: $family"; return; }
    case $cli/$family in
        claude/claude | codex/gpt | agy/*) ;;
        *) echo "$cli does not run $family models"; return ;;
    esac
    [[ $tier == @(entry|general|expert|sota) ]] || { echo "unknown tier: $tier"; return; }
    if [[ $cli == agy ]]; then
        [[ $effort == @(low|medium|high|-) ]] || echo "effort must be low, medium, high or -"
    else
        [[ $effort == - ]] || echo "effort must be - for $cli (it is an option)"
    fi
    [[ -z $flag || $flag == default ]] || echo "unexpected: $flag"
}

# registry_load [<main> <dir>...]: the shipped list, and with <main> the project's lines from the default
# branch. The directories (the checkout and its worktree) tell whether the project has Fleet files.
registry_load() {
    local text key d tier cli
    reg_keys=() reg_ref=
    reg_src=() reg_family=() reg_tier=() reg_effort=() reg_on=() reg_default=() reg_shipped_default=() reg_project_default=()
    text=$(<"$registry_file") || fail "Could not read $registry_file"
    registry_parse "$text" "Fleet's tiers" shipped
    if (( $# )); then
        shift
        if reg_ref=$(default_branch); then
            project_blob "$reg_ref" .fleet/tiers "Project tiers" "the default branch"
            (( ! blob_found )) || registry_parse "$blob" ".fleet/tiers" project
        else
            for d in "$@"; do
                [[ ! -e $d/.fleet/tiers && ! -e $d/.fleet/config ]] ||
                    fail "$no_settings_ref"
            done
        fi
    fi
    # Default per CLI and tier: a project default, else the shipped one if it still stands, else the first.
    for cli in claude codex agy; do
        for tier in entry general expert sota; do
            d=${reg_project_default["$cli $tier"]-}
            [[ -n $d ]] || d=${reg_shipped_default["$cli $tier"]-}
            if [[ -z $d || ${reg_on["$cli $d"]-} != 1 || ${reg_tier["$cli $d"]-} != "$tier" ]]; then
                d=
                for key in "${reg_keys[@]}"; do
                    if [[ $key == "$cli "* && ${reg_on[$key]} == 1 && ${reg_tier[$key]} == "$tier" ]]; then
                        d=${key#* }
                        break
                    fi
                done
            fi
            [[ -z $d ]] || reg_default["$cli $tier"]=$d
        done
    done
}

# select_model <cli>: set model, model_tier, model_family and effort for this run, or refuse. Needs the
# arguments parsed (mode, sota, tier_opt, effort_opt, model_opt, main, worktree). --model wins over
# <CLI>_MODEL, which is then not looked at. For agy, whose effort is part of the model name, a named model
# that is not listed and has no effort suffix means <name>-<effort>.
select_model() {
    local cli=$1 upper=${1^^} var evar want key k named= named_as joined=
    var=${upper}_MODEL evar=${upper}_EFFORT
    # Claude Code sets CLAUDE_EFFORT to its own session's effort in every command it runs. That is no
    # choice for the worker.
    if [[ $cli == claude && -n ${CLAUDECODE:-} && -n ${CLAUDE_EFFORT:-} ]]; then
        [[ -n $effort_opt ]] ||
            worker_message "ignoring CLAUDE_EFFORT, which Claude Code sets for its own session; use --effort"
        unset CLAUDE_EFFORT
    fi
    if (( strict )); then
        # Strict: Expert (or SOTA) at high effort. What the caller asked for explicitly may not be lower.
        [[ -z $tier_opt || $tier_opt == expert || $tier_opt == sota ]] ||
            fail "A strict review needs an Expert model: --tier $tier_opt is lower"
        [[ -z $effort_opt || $effort_opt == high ]] ||
            fail "A strict review needs high effort: --effort $effort_opt is lower"
        [[ $cli == agy || -z ${!evar:-} || ${!evar} == high ]] ||
            fail "A strict review needs high effort: $evar=${!evar} is lower"
    fi
    registry_load "$main" "$worktree"
    # A model the caller named, and how to say so in a message.
    if [[ -n $model_opt ]]; then
        named=$model_opt named_as="--model $model_opt"
    else
        named=${!var:-} named_as="$var=${!var:-}"
    fi
    if [[ -n $named ]]; then
        model=$named
        # An exact line, switched off or not, always wins over adding the effort.
        if [[ $cli == agy && -z ${reg_family["agy $named"]-} && $named != *-@(low|medium|high) ]]; then
            joined=${effort_opt:-medium}
            (( ! strict )) || joined=high
            model=$named-$joined
        fi
        key="$cli $model"
        [[ ${reg_on[$key]-} == 1 ]] ||
            fail "Unknown or disallowed ${named_as%[= ]"$named"}: $named${joined:+ (also tried $model)}"
        [[ -z $joined ]] || named_as+=" (that is $model)"
        model_tier=${reg_tier[$key]}
        (( ! strict )) || [[ $model_tier == expert || $model_tier == sota ]] ||
            fail "A strict review needs an Expert model: $named_as is $model_tier"
        [[ -z $tier_opt || $tier_opt == "$model_tier" ]] ||
            fail "$named_as is $model_tier, which contradicts --tier $tier_opt"
    else
        model_tier=$tier_opt
        [[ -n $model_tier ]] || if [[ $mode == adversarial ]] || (( strict )); then model_tier=expert; else model_tier=general; fi
        model=${reg_default["$cli $model_tier"]-}
        [[ -n $model ]] || fail "No $model_tier model for $cli: add one to .fleet/tiers or choose another --tier"
        key="$cli $model"
    fi
    if [[ $model_tier == sota ]] && (( ! sota )); then
        fail "Model $model is SOTA; pass --sota to use it"
    fi
    if [[ $mode == adversarial && $model_tier != expert && $model_tier != sota ]]; then
        fail "Adversarial mode requires an Expert or SOTA model, got $model ($model_tier)"
    fi
    if [[ $cli == agy ]]; then
        effort=${reg_effort[$key]}
        if [[ -n $named ]]; then
            [[ -z $effort_opt || $effort_opt == "$effort" ]] ||
                fail "$named_as has effort ${effort/#-/unknown}, which contradicts --effort $effort_opt"
            # A project line can give a name another effort than its suffix says.
            [[ -z $joined || $effort == "$joined" ]] ||
                fail "$named_as has effort ${effort/#-/unknown}, not $joined"
        else
            # The model of this tier and family that has the wanted effort; the family never changes.
            want=${effort_opt:-medium}
            (( ! strict )) || want=high
            if [[ $effort != "$want" ]]; then
                for k in "${reg_keys[@]}"; do
                    if [[ $k == "agy "* && ${reg_on[$k]} == 1 && ${reg_tier[$k]} == "$model_tier" &&
                          ${reg_family[$k]} == "${reg_family[$key]}" && ${reg_effort[$k]} == "$want" ]]; then
                        model=${k#agy } key=$k
                        break
                    fi
                done
            fi
            effort=${reg_effort[$key]}
            if (( strict )) && [[ $effort != high ]]; then
                fail "No agy $model_tier model of the ${reg_family[$key]} family has known high effort, which a strict review needs"
            elif [[ -n $effort_opt && $effort != "$effort_opt" ]]; then
                fail "No agy $model_tier model of the ${reg_family[$key]} family has $effort_opt effort"
            elif [[ $effort == - ]]; then
                fail "Model $model has no known effort; name it with --model to run it"
            fi
        fi
        model_family=${reg_family[$key]}
        [[ $effort != - ]] || effort=unknown
        effort_from="model $model"
        if (( strict )) && [[ $effort != high ]]; then
            fail "A strict review needs high effort: $named_as has effort $effort"
        fi
    else
        model_family=${reg_family[$key]}
        effort=$effort_opt effort_from=--effort
        if [[ -z $effort ]]; then
            effort=${!evar:-} effort_from=$evar
            [[ -n $effort ]] || if (( strict )); then effort=high; else effort=medium; fi
        fi
        case $effort in
            low | medium | high) ;;
            *) fail "Invalid $evar: $effort (must be low, medium, or high)" ;;
        esac
    fi
    if [[ $mode == adversarial && $effort == low ]]; then
        fail "Adversarial mode does not allow low effort ($effort_from)"
    fi
}

# The one line every run prints before it starts.
announce_model() {
    worker_message "model $model, tier $model_tier, effort $effort"
}

# registry_print: the registry as registry_load left it (fleet models).
registry_print() {
    local key notes tier cli
    [[ -z $reg_ref ]] || printf 'Project changes: .fleet/tiers on %s\n\n' "${reg_ref#refs/}"
    printf '%-7s %-32s %-7s %-8s %-8s %s\n' CLI MODEL FAMILY TIER EFFORT NOTES
    for cli in claude codex agy; do
        for key in "${reg_keys[@]}"; do
            [[ $key == "$cli "* ]] || continue
            notes=
            [[ ${reg_default["$cli ${reg_tier[$key]}"]-} != "${key#* }" ]] || notes="default for ${reg_tier[$key]}"
            [[ ${reg_on[$key]} == 1 ]] || notes=off
            [[ -z ${reg_src[$key]-} ]] || notes+=${notes:+, }'from .fleet/tiers'
            printf '%-7s %-32s %-7s %-8s %-8s %s\n' "$cli" "${key#* }" "${reg_family[$key]}" "${reg_tier[$key]}" "${reg_effort[$key]}" "$notes"
        done
    done
    printf '\nWithout --tier, attack uses expert and the other commands use general. sota needs --sota.\n'
    printf 'A project changes the list with lines in .fleet/tiers, read from the default branch.\n'
}
