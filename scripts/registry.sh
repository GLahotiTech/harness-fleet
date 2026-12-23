# The model registry: which models and efforts each CLI may run, by tier. Sourced by the launchers (through
# worker_box.sh), bin/fleet, quota.sh and models_check.sh. Needs project.sh and a fail function.
# Lists: templates/tiers (shipped) and .fleet/tiers (project), read from the default branch's last commit.
# The text is only parsed, never run. A project line replaces the shipped list of that CLI and tier.

registry_file=${BASH_SOURCE[0]%/*/*}/templates/tiers
reg_name='^[A-Za-z0-9][A-Za-z0-9._-]*$'
reg_tiers=(entry general expert sota)

# reg_models: "<cli> <tier>" -> model names, the default first. reg_efforts: "<cli> <tier> <model>" -> its
# efforts. reg_tier: "<cli> <model> <effort>" -> tier. reg_src: "<cli> <tier>" -> project. reg_base_efforts:
# the shipped `efforts` of a CLI.
declare -gA reg_models=() reg_efforts=() reg_tier=() reg_src=() reg_base_efforts=()

# model_family <cli> <model>: claude, gpt or gemini; fails for a name whose family is not known.
model_family() {
    case $1/$2 in
        claude/gpt-* | claude/gemini-* | codex/claude-* | codex/gemini-*) return 1 ;;
        claude/* | agy/claude-*) echo claude ;;
        codex/* | agy/gpt-*) echo gpt ;;
        agy/gemini-*) echo gemini ;;
        *) return 1 ;;
    esac
}

# efforts_check <effort>...: print what is wrong with a list of efforts, or nothing.
efforts_check() {
    local effort seen=' '
    (( $# )) || { echo "no efforts given"; return; }
    for effort; do
        [[ $effort == @(low|medium|high|xhigh) ]] || { echo "unknown effort: $effort (low, medium, high or xhigh)"; return; }
        [[ $seen != *" $effort "* ]] || { echo "effort $effort is given twice"; return; }
        seen+="$effort "
    done
}

# registry_parse <text> <label> <shipped|project>: add the lists to the registry or stop the run.
registry_parse() {
    local text=$1 label=$2 origin=$3 line n=0 cli= key tier item model efforts effort problem other kept base
    local -A raw=() at=() placed=()
    local -a words list
    while IFS= read -r line || [[ -n $line ]]; do
        n=$((n + 1))
        line=${line%$'\r'}
        [[ $line =~ ^[[:space:]]*(#|$) ]] && continue
        if [[ $line =~ ^[[:space:]]*\[([^]]*)\][[:space:]]*$ ]]; then
            cli=${BASH_REMATCH[1]}
            [[ $cli == @(claude|codex|agy) ]] || fail "$label line $n: unknown CLI: $cli"
            [[ -z ${at[$cli]-} ]] || fail "$label line $n: [$cli] is there twice"
            at[$cli]=$n
            continue
        fi
        [[ $line =~ ^[[:space:]]*([A-Za-z_]+)[[:space:]]*=(.*)$ ]] ||
            fail "$label line $n: expected [<cli>] or <tier> = <model>[:<efforts>] ..."
        key=${BASH_REMATCH[1]} line=${BASH_REMATCH[2]}
        [[ -n $cli ]] || fail "$label line $n: $key comes before a [<cli>] line"
        [[ $key == @(efforts|entry|general|expert|sota) ]] || fail "$label line $n: unknown tier: $key"
        [[ -z ${at["$cli $key"]-} ]] || fail "$label line $n: $key is there twice for $cli"
        raw["$cli $key"]=$line at["$cli $key"]=$n
    done <<<"$text"

    for cli in claude codex agy; do
        base=${reg_base_efforts[$cli]-}
        if [[ -n ${at["$cli efforts"]-} ]]; then
            read -r -a words <<<"${raw["$cli efforts"]}"
            problem=$(efforts_check "${words[@]}")
            [[ -z $problem ]] || fail "$label line ${at["$cli efforts"]}: $problem"
            base="${words[*]}"
            [[ -n ${at["$cli entry"]-}${at["$cli general"]-}${at["$cli expert"]-}${at["$cli sota"]-} ]] ||
                fail "$label line ${at["$cli efforts"]}: efforts applies only to the tiers of its own section, and [$cli] has none"
            [[ $origin != shipped ]] || reg_base_efforts[$cli]=$base
        fi
        for tier in "${reg_tiers[@]}"; do
            n=${at["$cli $tier"]-}
            [[ -n $n ]] || continue
            for model in ${reg_models["$cli $tier"]-}; do
                for effort in ${reg_efforts["$cli $tier $model"]}; do
                    [[ -n ${placed["$cli $model $effort"]-} ]] || unset "reg_tier[$cli $model $effort]"
                done
                unset "reg_efforts[$cli $tier $model]"
            done
            list=()
            read -r -a words <<<"${raw["$cli $tier"]}"
            for item in "${words[@]}"; do
                model=${item%%:*} efforts=$base
                if [[ $item == *:* ]]; then
                    efforts=${item#*:}
                    # Plain words only: the lists are split without quotes below.
                    [[ $efforts != *[!a-z,]* ]] || fail "$label line $n: invalid efforts: $(printf %q "$item")"
                    [[ $efforts != *,,* && $efforts != ,* && $efforts != *, ]] || fail "$label line $n: invalid efforts: $item"
                    efforts=${efforts//,/ }
                fi
                [[ $model =~ $reg_name ]] || fail "$label line $n: invalid model name: $model (letters, digits, . _ - only)"
                [[ $model != *orchestrator* ]] || fail "$label line $n: Fleet does not run orchestrator models: $model"
                model_family "$cli" "$model" >/dev/null || fail "$label line $n: $cli does not run $model, or its family is not known"
                [[ $cli != agy || $model != *-@(low|medium|high|xhigh|max|ultra) ]] ||
                    fail "$label line $n: write $model without its effort: ${model%-*}:${model##*-}"
                # shellcheck disable=SC2086
                problem=$(efforts_check $efforts)
                [[ -z $problem ]] || fail "$label line $n: $model: $problem"
                [[ " ${list[*]} " != *" $model "* ]] || fail "$label line $n: $model is listed twice"
                for effort in $efforts; do
                    [[ -z ${placed["$cli $model $effort"]-} ]] ||
                        fail "$label line $n: $model at $effort is listed twice for $cli"
                    placed["$cli $model $effort"]=1
                    # A project may move a model: its place wins over the shipped one.
                    other=${reg_tier["$cli $model $effort"]-}
                    if [[ -n $other && $other != "$tier" ]]; then
                        kept=" ${reg_efforts["$cli $other $model"]} "
                        kept=${kept/ $effort / }
                        read -r kept <<<"$kept" || true
                        if [[ -n $kept ]]; then
                            reg_efforts["$cli $other $model"]=$kept
                        else
                            unset "reg_efforts[$cli $other $model]"
                            kept=" ${reg_models["$cli $other"]} "
                            read -r kept <<<"${kept/ $model / }" || true
                            reg_models["$cli $other"]=$kept
                        fi
                    fi
                    reg_tier["$cli $model $effort"]=$tier
                done
                list+=("$model")
                reg_efforts["$cli $tier $model"]=$efforts
            done
            reg_models["$cli $tier"]="${list[*]}"
            [[ $origin != project ]] || reg_src["$cli $tier"]=project
        done
    done
}

# registry_load [<main> <dir>...]: the shipped list, and with <main> the project's lines from the default
# branch. All the directories tell whether the project has Fleet files.
registry_load() {
    local text d
    reg_ref=
    reg_models=() reg_efforts=() reg_tier=() reg_src=() reg_base_efforts=()
    text=$(<"$registry_file") || fail "Could not read $registry_file"
    registry_parse "$text" "Fleet's tiers" shipped
    if (( $# )); then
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
}

# tier_allowed: stop when model_tier does not fit the run (sota, attack, strict). $1 names the choice.
tier_allowed() {
    [[ $model_tier != sota ]] || (( sota )) || fail "Model $model is SOTA; pass --sota to use it"
    [[ $mode != adversarial || $model_tier == @(expert|sota) ]] ||
        fail "Adversarial mode requires an Expert or SOTA model, got $model ($model_tier)"
    (( ! strict )) || [[ $model_tier == @(expert|sota) ]] ||
        fail "A strict review needs an Expert model: $1 is $model_tier"
}

# select_model <cli>: set model, model_tier, model_family and effort for this run, or refuse. Needs the
# arguments parsed (mode, sota, strict, tier_opt, effort_opt, model_opt, main, worktree). --model wins over
# <CLI>_MODEL, which is then not looked at. For agy the effort is the end of the model name: a name may be
# given with it or without it. xhigh runs only when --effort asks for it.
select_model() {
    local cli=$1 upper=${1^^} var evar want want_as tier named= named_as= efforts= tiers=
    var=${upper}_MODEL evar=${upper}_EFFORT
    # Claude Code sets CLAUDE_EFFORT to its own session's effort in every command it runs. That is no
    # choice for the worker.
    if [[ $cli == claude && -n ${CLAUDECODE:-} && -n ${CLAUDE_EFFORT:-} ]]; then
        [[ -n $effort_opt ]] ||
            worker_message "ignoring CLAUDE_EFFORT, which Claude Code sets for its own session; use --effort"
        unset CLAUDE_EFFORT
    fi
    registry_load "$main" "$worktree"

    # What the caller asked for: a model, a tier, an effort, and how to say so in a message.
    if [[ -n $model_opt ]]; then
        named=$model_opt named_as="--model $model_opt"
    elif [[ -n ${!var:-} ]]; then
        named=${!var} named_as="$var=${!var}"
    fi
    model=$named want=$effort_opt want_as="--effort $effort_opt"
    if [[ $cli == agy ]]; then
        if [[ $named =~ ^(.+)-(low|medium|high|xhigh)$ ]]; then
            model=${BASH_REMATCH[1]}
            [[ -z $want || $want == "${BASH_REMATCH[2]}" ]] ||
                fail "$named_as has effort ${BASH_REMATCH[2]}, which contradicts --effort $want"
            [[ -n $want ]] || want=${BASH_REMATCH[2]} want_as=$named_as
        fi
    elif [[ -z $want && -n ${!evar:-} ]]; then
        want=${!evar} want_as="$evar=$want"
        [[ $want == @(low|medium|high|xhigh) ]] ||
            fail "Invalid $evar: $want (must be low, medium, or high)"
    fi
    [[ $want != xhigh || $effort_opt == xhigh ]] || fail "xhigh needs an explicit --effort xhigh ($want_as)"
    if (( strict )); then
        # Strict: Expert (or SOTA) at high effort or above. What the caller asked for may not be lower.
        [[ -z $tier_opt || $tier_opt == expert || $tier_opt == sota ]] ||
            fail "A strict review needs an Expert model: --tier $tier_opt is lower"
        [[ -z $want || $want == @(high|xhigh) ]] || fail "A strict review needs high effort: $want_as is lower"
    fi

    if [[ -n $named ]]; then
        for tier in "${reg_tiers[@]}"; do
            [[ -n ${reg_efforts["$cli $tier $model"]-} ]] || continue
            tiers+=${tiers:+ or }$tier
            [[ -n $tier_opt && $tier_opt != "$tier" ]] || efforts+=" ${reg_efforts["$cli $tier $model"]}"
        done
        [[ -n $tiers ]] || fail "Unknown or disallowed ${named_as%[= ]"$named"}: $named"
        [[ -n $efforts ]] || fail "$named_as is $tiers, which contradicts --tier $tier_opt"
        if [[ -n $want && " $efforts " != *" $want "* && -n ${reg_tier["$cli $model $want"]-} ]]; then
            fail "$named_as at $want effort is ${reg_tier["$cli $model $want"]}, which contradicts --tier $tier_opt"
        fi
    else
        model_tier=$tier_opt
        [[ -n $model_tier ]] || if [[ $mode == adversarial ]] || (( strict )); then model_tier=expert; else model_tier=general; fi
        model=${reg_models["$cli $model_tier"]-}
        model=${model%% *}
        [[ -n $model ]] || fail "No $model_tier model for $cli: add one to .fleet/tiers or choose another --tier"
        tier_allowed "$model"
        efforts=${reg_efforts["$cli $model_tier $model"]}
    fi

    effort=$want
    if [[ -z $effort ]]; then
        # Medium, or the nearest that the model and the run allow. Never xhigh.
        for want in medium high low; do
            (( ! strict )) || [[ $want == high ]] || continue
            [[ $mode != adversarial || $want != low ]] || continue
            [[ " $efforts " == *" $want "* ]] || continue
            [[ -n $effort ]] || effort=$want
            # A model in two tiers: prefer the effort whose tier this run may use.
            tier=${reg_tier["$cli $model $want"]}
            [[ $tier != sota ]] || (( sota )) || continue
            [[ $mode != adversarial && $strict == 0 || $tier == @(expert|sota) ]] || continue
            effort=$want
            break
        done
        [[ -n $effort ]] || fail "$model of $cli has no effort that this run may choose (allowed:${efforts:+ }${efforts# })"
    fi
    [[ " $efforts " == *" $effort "* ]] || fail "$model of $cli may not run at $effort effort (allowed: ${efforts# })"
    if [[ -n $named ]]; then
        model_tier=${reg_tier["$cli $model $effort"]}
        tier_allowed "$named_as"
    fi
    [[ $mode != adversarial || $effort != low ]] || fail "Adversarial mode does not allow low effort ($want_as)"
    model_family=$(model_family "$cli" "$model")
    [[ $cli != agy ]] || model+=-$effort
}

# The one line every run prints before it starts.
announce_model() {
    worker_message "model $model, tier $model_tier, effort $effort"
}

# registry_print: the registry as registry_load left it (fleet models).
registry_print() {
    local cli tier model notes
    [[ -z $reg_ref ]] || printf 'Project changes: .fleet/tiers on %s\n\n' "${reg_ref#refs/}"
    printf '%-7s %-8s %-24s %-7s %-22s %s\n' CLI TIER MODEL FAMILY EFFORTS NOTES
    for cli in claude codex agy; do
        for tier in "${reg_tiers[@]}"; do
            [[ -n ${reg_models["$cli $tier"]-} ]] ||
                printf '%-7s %-8s %-24s %-7s %-22s %s\n' "$cli" "$tier" - - - "no model${reg_src["$cli $tier"]+, from .fleet/tiers}"
            notes=default
            for model in ${reg_models["$cli $tier"]-}; do
                [[ -z ${reg_src["$cli $tier"]-} ]] || notes+=${notes:+, }'from .fleet/tiers'
                printf '%-7s %-8s %-24s %-7s %-22s %s\n' "$cli" "$tier" "$model" "$(model_family "$cli" "$model")" \
                    "${reg_efforts["$cli $tier $model"]}" "$notes"
                notes=
            done
        done
    done
    printf '\nOnly these models and efforts run. Without --tier, attack uses expert and the other commands general.\n'
    printf 'sota needs --sota, and xhigh needs --effort xhigh. A project changes a list in .fleet/tiers.\n'
}
