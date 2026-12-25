#!/usr/bin/env bash
# fleet handoff <cli> [--from <cli>] [--model <name>] [--sota] [--low-quota] [--effort xhigh]: run the saved
# step of the newest run (or of one CLI) on another CLI at the same tier, or on the other model family of agy.
# Without --model the quota chooses the family in agy. The step is data from disk: every field is checked, nothing is run
# from it, and the launcher arguments are built as an array. Saving the step: scripts/worker_box.sh.
set -euo pipefail

script=$(realpath -e -- "${BASH_SOURCE[0]}")
engine=${script%/*/*}
source "$engine/scripts/project.sh"
source "$engine/scripts/registry.sh"

fail() {
    printf 'fleet: %s\n%s\n' "$1" "${FLEET_USAGE-Usage: fleet handoff <claude|codex|agy> [--from <cli>] [--model <name>] [--sota] [--low-quota] [--effort xhigh]}" >&2
    exit 2
}

[[ $# -ge 2 ]] || fail 'missing CLI for handoff'
top=$1 target=$2
shift 2
[[ $target == @(claude|codex|agy) ]] || fail "unknown CLI: $target"
from= model= sota=0 xhigh=0 low_quota=0
while (( $# )); do
    case $1 in
        --sota) sota=1; shift ;;
        --low-quota) low_quota=1; shift ;;
        --effort)
            [[ $# -ge 2 && $2 == xhigh ]] || fail 'handoff keeps the effort of the step; only --effort xhigh can be given'
            xhigh=1
            shift 2
            ;;
        --from)
            [[ $# -ge 2 && $2 == @(claude|codex|agy) ]] || fail '--from needs claude, codex or agy'
            from=$2
            shift 2
            ;;
        --model)
            [[ $# -ge 2 && -n $2 && $2 != -* ]] || fail '--model needs a name'
            model=$2
            shift 2
            ;;
        *) fail "unexpected argument: $1" ;;
    esac
done

# The checks a saved step must pass, as jq. Strings that are printed or become words are limited.
valid='
  def hex: type == "string" and test("^[0-9a-f]{40}([0-9a-f]{24})?$");
  type == "object" and .version == 1
  and (.run_id | type == "string" and test("^[0-9]{19}-[0-9]+-[0-9]+$"))
  and (.cli | IN("claude", "codex", "agy"))
  and ((has("family") | not) or (.cli == "claude" and .family == "claude")
       or (.cli == "codex" and .family == "gpt")
       or (.cli == "agy" and (.family | IN("claude", "gpt", "gemini"))))
  and (.mode | IN("task", "critique", "review", "adversarial"))
  and (.read_only | type == "boolean") and (.strict | type == "boolean") and (.effort_chosen | type == "boolean")
  and (.tier | IN("entry", "general", "expert", "sota"))
  and (.effort | IN("low", "medium", "high", "xhigh"))
  and (.head | hex)
  and (.goal | type == "string") and (.focus | type == "string")
  and (.brief == null or (.brief | type == "string" and length <= 1048576))
  and (.base == null or (.base | hex))
  and ((.mode | IN("task", "critique")) == (.brief != null))
  and ((.mode | IN("review", "adversarial")) == (.base != null))
  and (.read_only or .mode == "task") and (.strict == false or .mode == "review")
  and (.end == null or (.end | type == "object" and (.how | IN("finished", "failed", "refused", "signal"))
       and (.reason | IN("", "quota", "login", "other"))))'

gitdir=$(git -C "$top" rev-parse --absolute-git-dir) || fail 'not inside a Git project'
dir=$gitdir/fleet-handoff
[[ -d $dir && ! -L $dir ]] || fail 'no saved step here: nothing has run in this checkout yet'

best= best_id=
for cli in claude codex agy; do
    [[ -z $from || $from == "$cli" ]] || continue
    file=$dir/$cli.json
    [[ -f $file && ! -L $file ]] || continue
    if ! jq -e "$valid" "$file" >/dev/null 2>&1; then
        [[ -z $from ]] || fail "the saved step of $cli is not valid"
        printf 'fleet: ignoring the saved step of %s: it is not valid\n' "$cli" >&2
        continue
    fi
    id=$(jq -r .run_id "$file")
    if [[ $id > $best_id ]]; then best=$file best_id=$id; fi
done
[[ -n $best ]] || fail "no saved step${from:+ for $from}"

# One value per field, each ended by a NUL: only the strings that cannot hold a NUL are free text.
mapfile -d '' -t f < <(jq -j '[.cli, .mode, (.read_only | tostring), (.strict | tostring), .tier, .effort,
    (.effort_chosen | tostring), .head, .base // "", .goal, .focus, .end.how // "", .end.reason // "", .family // ""][] | ., "\u0000"' "$best")
(( ${#f[@]} == 14 )) || fail 'the saved step could not be read'
step_cli=${f[0]} mode=${f[1]} read_only=${f[2]} strict=${f[3]} tier=${f[4]} effort=${f[5]}
chosen=${f[6]} head=${f[7]} base=${f[8]} goal=${f[9]} focus=${f[10]} how=${f[11]} reason=${f[12]} family=${f[13]}

(( ! xhigh )) || [[ $effort == xhigh ]] || fail "the step ran at $effort effort, not xhigh: leave out --effort xhigh"

# The same CLI only for agy, with a model of another family, which has its own quota. The launcher checks the name.
if [[ $target == "$step_cli" ]]; then
    ran="the step ran on $step_cli${family:+ with a $family model} already: hand it to another CLI"
    [[ $target == agy ]] || fail "$ran"
    [[ -n $family ]] || fail "the step does not say which model family ran it: hand it to another CLI, or run the original command again with --model <name>"
    if [[ -n $model ]]; then
        new_family=$(model_family "$target" "$model") || fail "$target has no model of a known family with the name $model"
        [[ $new_family != "$family" ]] || fail "$ran, or name a model of another family with --model"
    fi
fi

# pick_family [<family that ran the step>]: set model to the default model of a family of agy that fits the step
# and did not run it. With more than one, the first in the quota ranking; without a ranking, the list's order.
pick_family() {
    local ran_by=${1-} want= name fam pool efforts order=()
    local -A first=()
    if (( xhigh )); then want=xhigh
    elif [[ $effort == xhigh || $strict == true ]]; then want=high
    elif [[ $chosen == true ]]; then want=$effort
    fi
    project_at "$top" || fail 'not inside a Git project'
    registry_load "$main" "$project_top"
    for name in ${reg_models["agy $tier"]-}; do
        fam=$(model_family agy "$name")
        [[ $fam != "$ran_by" && -z ${first[$fam]-} ]] || continue
        # Without a wanted effort the launcher takes medium, high or low, and low not for an attack.
        efforts=" ${reg_efforts["agy $tier $name"]} "
        [[ -n $want && $efforts == *" $want "* || -z $want && ( $efforts == *@(" medium "|" high ")* ||
           $mode != adversarial && $efforts == *" low "* ) ]] || continue
        first[$fam]=$name order+=("$fam")
    done
    if (( ${#order[@]} > 1 )); then
        while IFS= read -r pool; do
            for fam in "${order[@]}"; do
                [[ $pool == 'agy Gemini' && $fam == gemini || $pool == 'agy Claude' && $fam != gemini ]] || continue
                model=${first[$fam]}
                break 2
            done
        done < <(cd -- "$top" && "$engine/scripts/quota.sh" --pools agy 2>/dev/null)
    fi
    [[ -n $model || ${#order[@]} == 0 ]] || model=${first[${order[0]}]}
    [[ -n $model ]] || return 0
    fam=$(model_family agy "$model")
    printf 'fleet: agy runs this step on %s (%s)\n' "$model" "$fam" >&2
    [[ $mode == task ]] ||
        printf 'fleet: this is no second opinion if a %s model wrote the work; --model names another one\n' "$fam" >&2
}
if [[ $target == agy && -z $model ]]; then
    if [[ $step_cli == agy ]]; then
        pick_family "$family"
        [[ -n $model ]] || fail "$ran. Fleet lists no other family for agy at the $tier tier that fits the step"
    elif [[ -z ${AGY_MODEL-} ]]; then
        pick_family
    fi
fi

case $how/$reason in
    finished/*) ended='finished' ;;
    failed/*) ended='failed' ;;
    refused/quota) ended='refused: the quota was too low' ;;
    refused/login) ended='refused: the login was missing or about to expire' ;;
    refused/*) ended='refused' ;;
    signal/*) ended='stopped by a signal' ;;
    *) ended='no end recorded (still running, or killed)' ;;
esac
when=$(date -d "@${best_id:0:10}" '+%Y-%m-%d %H:%M' 2>/dev/null) || when=unknown
printf 'fleet: handing off the %s step of %s (saved %s, %s tier): %s\n' "$mode" "$step_cli" "$when" "$tier" "$ended"
[[ $(git -C "$top" rev-parse HEAD) == "$head" ]] ||
    printf 'fleet: warning: HEAD moved since the step was saved (%s)\n' "${head:0:12}" >&2

tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
args=("$mode" "$top")
case $mode in
    task | critique)
        jq -j .brief "$best" >"$tmp/brief.md"
        [[ $mode != task || $read_only == false ]] || args+=(--read-only)
        args+=("$tmp/brief.md")
        ;;
    *)
        args+=(--base "$base")
        [[ -z $goal ]] || args+=(--goal "$goal")
        [[ $strict == false ]] || args+=(--strict)
        ;;
esac
args+=(--tier "$tier")
[[ -z $model ]] || args+=(--model "$model")
if (( xhigh )); then
    args+=(--effort xhigh)
elif [[ $effort == xhigh ]]; then
    # Like SOTA, xhigh needs an explicit yes each time.
    printf 'fleet: the step ran at xhigh effort; this run uses high (pass --effort xhigh to keep it)\n' >&2
    args+=(--effort high)
elif [[ $chosen == true ]]; then
    args+=(--effort "$effort")
fi
(( ! sota )) || args+=(--sota)
(( ! low_quota )) || args+=(--low-quota)
[[ $mode != adversarial ]] || args+=(-- ${focus:+"$focus"})
# The new run saves its own step, so that it can be handed on.
# In the background, so that a signal sent only to this script reaches the run; set -m keeps SIGINT
# working in it.
child=
trap '[[ -z $child ]] || kill -TERM "$child" 2>/dev/null || true' INT TERM HUP
set -m
"$engine/scripts/$target.sh" "${args[@]}" </dev/null &
child=$!
set +m
while :; do
    code=0
    wait "$child" || code=$?
    # A trapped signal ends wait early: wait again until the run is gone.
    kill -0 "$child" 2>/dev/null || break
done
exit "$code"
