# Only sourced, by claude.sh, codex.sh and agy.sh, which set worker_script first. It provides the argument
# parsing, the saved step, the quota check, the copy, the sandbox and the patch check.
# Run the CLI in bubblewrap with a disposable worktree and a private home.
# Only the target repository's committed objects, selected local changes, tool login and supported
# runtime files are made available. The network is shared. On writable tasks, stage the result in a
# separate Git directory and check the patch before applying it to the originating worktree.
worker_name=${worker_script##*/}
worker_dir=${worker_script%/*}
setup_dir=${worker_dir%/*}
source "$worker_dir/project.sh"
source "$worker_dir/registry.sh"
source "$worker_dir/config.sh"
# Every path given to Git here is a plain name, whatever pathspec settings the caller exported.
unset GIT_GLOB_PATHSPECS GIT_NOGLOB_PATHSPECS GIT_ICASE_PATHSPECS
export GIT_LITERAL_PATHSPECS=1

# The exit and signal traps use these, so a variable of the same name in the caller's environment must not count.
run= box_pid= step_file= step_how=

worker_message() { printf '%s: %s\n' "$worker_name" "$*" >&2; }
# A refusal ends the step too: say which kind, from fixed words only.
fail() {
    local text=${*,,}
    worker_message "$*"
    if [[ -n ${step_file-} ]]; then
        case $text in
            *interrupted*) step_how=signal ;;
            *quota*) step_how=refused:quota ;;
            *login* | *"logged in"* | *credentials* | *token* | *expiresat*) step_how=refused:login ;;
            *) step_how=refused:other ;;
        esac
    fi
    exit 2
}

# ---- The saved step, for fleet handoff ----
# Each run saves what it was asked to do in the checkout's own Git directory (one file per CLI, in
# fleet-handoff/; fleet uninstall --project names the directory too) and records how it ended. Nothing
# from the login or the environment goes in. The run ID keeps an older run from writing into a newer step.

# Replace the step of this CLI (stdin is the new step), or with $1 = end add the end to our own step.
step_write() {
    local file=$step_dir/$step_cli.json tmp
    (
        umask 077
        flock 9
        tmp=$step_dir/.$step_cli.$run_id.tmp
        if [[ ${1-} == end ]]; then
            [[ $(jq -r '.run_id // empty' "$file" 2>/dev/null) == "$run_id" ]] || exit 0
            jq --arg how "$step_end_how" --arg reason "$step_end_reason" \
                '.end = {how: $how, reason: $reason}' "$file" >"$tmp"
        else
            cat >"$tmp"
        fi
        mv -f -T -- "$tmp" "$file"
    ) 9>"$step_dir/$step_cli.lock"
}

# save_step <cli>: call once the options are valid.
save_step() {
    local gitdir evar=${1^^}_EFFORT step_chosen=false
    step_cli=$1 step_file= step_how=
    # An effort is chosen by --effort or the variable; agy takes its effort from the model.
    [[ -z $effort_opt && ( $1 == agy || -z ${!evar:-} ) ]] || step_chosen=true
    run_id=$(date +%s%N)-$$-$RANDOM
    trap on_exit EXIT
    trap 'step_signal 129' HUP
    trap 'step_signal 130' INT
    trap 'step_signal 143' TERM
    gitdir=$(git -C "$worktree" rev-parse --absolute-git-dir) || gitdir=
    step_dir=$gitdir/fleet-handoff
    if [[ -z $gitdir || -L $step_dir ]] || ! mkdir -p -m 700 -- "$step_dir"; then
        worker_message "warning: the step could not be saved, so it cannot be handed off"
        return 0
    fi
    chmod 700 -- "$step_dir" || true
    jq -n --arg run_id "$run_id" --arg cli "$step_cli" --arg mode "$mode" --argjson write "$write" \
        --rawfile brief "${brief:-/dev/null}" --arg base "$([[ $mode == @(review|adversarial) ]] && printf %s "$base")" \
        --arg goal "$goal" --arg focus "$focus" --arg tier "$model_tier" --arg effort "$effort" --arg family "$model_family" \
        --argjson chosen "$step_chosen" \
        --argjson strict "$strict" --arg head "$(git -C "$worktree" rev-parse HEAD)" '{
            version: 1, run_id: $run_id, cli: $cli, family: $family, mode: $mode, read_only: ($write == 0),
            brief: (if $mode == "task" or $mode == "critique" then $brief else null end),
            base: (if $base == "" then null else $base end), goal: $goal, focus: $focus,
            tier: $tier, effort: $effort, effort_chosen: $chosen, strict: ($strict == 1),
            head: $head, end: null}' | step_write || {
        worker_message "warning: the step could not be saved, so it cannot be handed off"
        return 0
    }
    step_file=$step_dir/$step_cli.json
}

# How the run ended, from step_how (set by fail and by signals) and the exit code.
finish_step() {
    local code=$1
    [[ -n ${step_file-} ]] || return 0
    step_end_reason=
    case ${step_how-} in
        signal | refused:signal) step_end_how=signal ;;
        refused:*) step_end_how=refused step_end_reason=${step_how#refused:} ;;
        *)
            if (( code == 0 )); then step_end_how=finished
            elif (( code == 2 )); then step_end_how=refused step_end_reason=other
            else step_end_how=failed
            fi ;;
    esac
    step_write end 2>/dev/null || true
}

step_signal() {
    trap '' HUP INT TERM
    step_how=signal
    if [[ -n ${box_pid-} ]]; then
        # Wait for it, so that nothing still runs in the copy when on_exit removes it. timeout kills it after 10 s.
        kill -TERM "$box_pid" 2>/dev/null || true
        wait "$box_pid" || true
    fi
    exit "$1"
}

on_exit() {
    local code=$?
    finish_step "$code"
    if [[ -n ${run-} ]]; then
        chmod -R u+rwX -- "$run"
        rm -rf -- "$run"
    fi
    return "$code"
}

# Say how many changes in the checkout the review will not see.
warn_uncommitted() {
    local count
    count=$({ GIT_OPTIONAL_LOCKS=0 git -C "$worktree" diff --name-only -z HEAD --
              git -C "$worktree" ls-files -z --others --exclude-standard; } | tr -cd '\0' | wc -c) || return 0
    (( count == 0 )) || worker_message "warning: $count uncommitted paths are not reviewed; commit them first"
}

# Where a run may happen. Runs that write need a linked worktree directly under .trees/; the others
# take any checkout. No run may use a checkout that contains the home directory or overlaps a path
# the box mounts.
check_location() {
    local home dir=${worktree%/} path
    if (( write )) && [[ "${worktree%/*}" != "$main/.trees" || -L "$main/.trees" ||
                         ! -f "$worktree/.git" || -L "$worktree/.git" ]]; then
        fail "Expected a linked worktree directly under the primary checkout's .trees/: $worktree"
    fi
    home=$(realpath -m -- "$HOME")
    [[ "$home/" != "$dir/"* ]] || fail "The checkout contains the home directory: $worktree"
    for path in "$home/.claude" "$home/.codex" "$home/.gemini" "$home/.local/bin" "$home/.local/share/uv"; do
        if [[ "$path/" == "$dir/"* || "$dir/" == "$path/"* ]]; then
            fail "The checkout overlaps a path the sandbox mounts ($path): $worktree"
        fi
    done
}

# read_critical <array> <from>: put the critical paths changed between <from> and HEAD into the array, or
# return 1 when the list could not be read: it must not pass as "no critical path". An empty entry, which
# no path can be, marks a complete list. `wait "$!"` is not used for this: Bash sometimes no longer knows
# the process and the review was refused (#88).
read_critical() {
    local -n list=$1
    mapfile -d '' -t list < <(critical_paths "$worktree" "$2" HEAD && printf '\0')
    (( ${#list[@]} )) && [[ -z ${list[-1]} ]] || return 1
    unset 'list[-1]'
}

# Is this review strict? It is when --strict is given or the diff touches a critical path of the
# default branch's .fleet/config. Sets strict (1 or 0), says why, and warns when the base leaves out
# critical changes that the branch has.
strict_check() {
    local path why= shown=0 full tip
    local -a hits=() all=() missed=()
    local -A seen=()
    read_critical hits "$merge_base" || fail "Could not check the diff for critical paths"
    for path in "${hits[@]}"; do seen[$path]=1; done
    if (( strict_flag || ${#hits[@]} )); then
        strict=1
        (( ! strict_flag )) || why=" (--strict)"
        worker_message "strict review$why: Expert model, high effort or above"
        for path in "${hits[@]}"; do
            if (( shown == 20 )); then
                worker_message "  and $(( ${#hits[@]} - 20 )) more critical paths"
                break
            fi
            shown=$((shown + 1))
            worker_message "  critical path: $(printf '%q' "$path")"
        done
    fi
    tip=$(default_branch) && full=$(git -C "$main" merge-base "$tip" "$(git -C "$worktree" rev-parse HEAD)") || return 0
    [[ $full != "$merge_base" ]] || return 0
    read_critical all "$full" || fail "Could not check the branch for critical paths"
    for path in "${all[@]}"; do
        [[ -n ${seen[$path]-} ]] || missed+=("$path")
    done
    (( ${#missed[@]} == 0 )) ||
        worker_message "warning: this review does not cover ${#missed[@]} critical paths changed since the default branch, such as $(printf '%q' "${missed[0]}")"
}

parse_worker_args() {
    local base_ref positional program
    [[ $# -ge 2 ]] || usage
    for program in bwrap git jq timeout; do
        command -v "$program" >/dev/null || fail "Required command missing: $program"
    done
    ! agy_sandbox || fail "$agy_sandbox_text"
    mode=$1
    worktree=$(realpath -e -- "$2") || fail "Checkout does not exist: $2"
    shift 2
    project_at "$worktree" && [[ "$project_top" == "$worktree" ]] ||
        fail "Expected the top directory of a Git checkout of a project: $worktree"
    config_load "$worktree" "$main"

    write=1
    strict=0
    strict_flag=0
    copy_changes=0
    sota=0
    low_quota=0
    tier_opt=
    effort_opt=
    model_opt=
    case "$mode" in
        task | critique)
            copy_changes=1
            goal=
            focus=
            positional=()
            while (( $# )); do
                case "$1" in
                    --read-only) [[ $mode == task ]] || usage; write=0; shift ;;
                    --sota) sota=1; shift ;;
                    --low-quota) low_quota=1; shift ;;
                    --tier | --effort | --model)
                        [[ $# -ge 2 && -n "$2" && "$2" != --* ]] || usage
                        case $1 in
                            --tier) tier_opt=$2 ;;
                            --effort) effort_opt=$2 ;;
                            *) model_opt=$2 ;;
                        esac
                        shift 2
                        ;;
                    --)
                        shift
                        while (( $# )); do
                            positional+=("$1")
                            shift
                        done
                        ;;
                    -*) usage ;;
                    *)
                        positional+=("$1")
                        shift
                        ;;
                esac
            done
            [[ ${#positional[@]} -eq 1 ]] || usage
            brief=${positional[0]}
            [[ -f "$brief" ]] || fail "Expected a brief or plan file: $brief"
            if [[ $mode == critique ]]; then
                write=0
                # Only to find the project's critique rules: a critique has no diff.
                base=$(default_branch) && base=$(git -C "$main" rev-parse --verify "$base^{commit}") || base=
            fi
            ;;
        review|adversarial)
            base=
            goal=
            focus=
            while (( $# )); do
                case "$1" in
                    --base)
                        [[ $# -ge 2 && -n "$2" && "$2" != --* ]] || usage
                        base=$2
                        shift 2
                        ;;
                    --goal)
                        [[ $# -ge 2 && -n "$2" && "$2" != --* ]] || usage
                        goal=$2
                        shift 2
                        ;;
                    --sota) sota=1; shift ;;
                    --low-quota) low_quota=1; shift ;;
                    --strict) [[ $mode == review ]] || usage; strict_flag=1; shift ;;
                    --tier | --effort | --model)
                        [[ $# -ge 2 && -n "$2" && "$2" != --* ]] || usage
                        case $1 in
                            --tier) tier_opt=$2 ;;
                            --effort) effort_opt=$2 ;;
                            *) model_opt=$2 ;;
                        esac
                        shift 2
                        ;;
                    --)
                        shift
                        break
                        ;;
                    -*) usage ;;
                    *)
                        if [[ "$mode" == review ]]; then
                            usage
                        fi
                        break
                        ;;
                esac
            done
            if [[ "$mode" == review ]]; then
                (( $# == 0 )) || usage
            elif (( $# )); then
                focus="$*"
            fi
            if [[ -z "$base" && -n $cfg_base ]]; then
                base_ref=$cfg_base
                base=$(git -C "$main" rev-parse --verify --quiet --end-of-options "$cfg_base^{commit}") ||
                    fail "Unknown base in .fleet/config: $cfg_base"
            elif [[ -z "$base" ]]; then
                base=$(default_branch) || fail "No default branch (origin/HEAD, main or master) to review against; pass --base"
                base_ref=$base
                base=$(git -C "$main" rev-parse --verify "$base^{commit}") ||
                    fail "Could not resolve a default base; pass --base"
            else
                base_ref=$base
            fi
            base=$(git -C "$worktree" rev-parse --verify --quiet --end-of-options "$base^{commit}") || fail "Unknown base: $base_ref"
            merge_base=$(git -C "$worktree" merge-base "$base" HEAD) ||
                fail "No merge base between $base_ref and HEAD"
            # Without a default branch, deleting the settings on the branch must not switch them off.
            if ! default_branch >/dev/null &&
               [[ -n $(git -C "$worktree" ls-tree --name-only "$base" -- .fleet/config .fleet/tiers) ]]; then
                fail "$no_settings_ref"
            fi
            write=0
            ;;
        *) usage ;;
    esac
    check_location
    if [[ $mode == review || $mode == adversarial ]]; then
        if git -C "$worktree" diff --quiet --no-ext-diff --ignore-submodules=none "$merge_base" HEAD --; then
            fail "Nothing to review: HEAD has no changes since its merge base with $base_ref"
        fi
        warn_uncommitted
        [[ $mode != review ]] || strict_check
    fi
    case $tier_opt in
        '' | entry | general | expert | sota) ;;
        *) fail "Invalid --tier: $tier_opt (must be entry, general, expert or sota)" ;;
    esac
    case $effort_opt in
        '' | low | medium | high | xhigh) ;;
        *) fail "Invalid --effort: $effort_opt (must be low, medium, high or xhigh)" ;;
    esac
}

# The project's own rules, from the base commit and never from the branch, so a branch cannot weaken
# its own review. Only a path that is absent in the base means "no rules"; anything else odd stops the run.
project_rules() {
    local path=.fleet/prompts/$mode.md
    rules=
    [[ -n $base ]] || return 0
    project_blob "$base" "$path" "Project rules" "the base"
    (( blob_found )) || return 0
    # Lines that are one whole comment, such as the one fleet init writes, are no rules.
    rules=$(sed '/^<!--.*-->\r\{0,1\}$/{/-->.*-->/!d}' <<<"$blob") || fail "Could not read $path from the base commit"
}

read_review_prompt() {
    prompt=$(<"$worker_dir/worker_prompts/$mode.md")
    prompt=${prompt//\{base\}/$base}
    project_rules
    if [[ -n $rules ]]; then
        prompt+=$'\n\nThe project'"'"'s own rules, from the base commit. They add to the instructions above:\n'"$rules"
        worker_message "using the project rules from .fleet/prompts/$mode.md in the base commit"
    fi
    [[ -z "$goal" ]] || prompt+=$'\n'"Goal: $goal"
    [[ -z "$focus" ]] || prompt+=$'\n'"Focus: $focus"
    prompt+=$'\n\n'"$worker_note"
    [[ $mode != critique ]] || prompt+=$'\n\nThe plan:\n'"$(<"$brief")"
}

# The prompt of a task: the note and the brief.
read_task_prompt() {
    prompt=$worker_note$'\n\n'$(<"$brief")
}

parse_worker_timeout() {
    local variable=$1 code=0
    timeout_spec=${!variable:-${cfg_timeout:-30m}}
    timeout_check "$timeout_spec" || code=$?
    case $code in
        0) ;;
        1) fail "Invalid $variable: $timeout_spec (expected <int>[s|m|h], max 7200s)" ;;
        *) fail "$variable exceeds 7200s cap: $timeout_spec" ;;
    esac
}

# A critical change needs strict reviews from two families: after one, name the ways to get another family.
ask_second_review() {
    local model cli ways=
    (( strict )) || return 0
    for cli in claude codex; do
        # The command runs the default Expert model at high effort, so that must be allowed.
        model=${reg_models["$cli expert"]-}
        model=${model%% *}
        [[ -n $model && $(model_family "$cli" "$model") != "$model_family" &&
           " ${reg_efforts["$cli expert $model"]} " == *" high "* ]] || continue
        ways+=", fleet review $cli --strict"
    done
    for model in ${reg_models["agy expert"]-}; do
        [[ $(model_family agy "$model") != "$model_family" && " ${reg_efforts["agy expert $model"]} " == *" high "* ]] || continue
        ways+=", fleet review agy --model $model --strict"
        break
    done
    ways=${ways#, }
    worker_message "a critical change needs strict reviews from two model families, and this one was $model_family. If no other family has reviewed it yet: ${ways:-add an Expert model of another family to .fleet/tiers}"
}

# What every worker is told: the project's instructions are written for the agent that started it.
worker_note='You are a worker that Fleet started, in a sandbox that holds a copy of the project. Skip the project'"'"'s instructions about using Fleet, worktrees, commits, issues and pull requests: whoever started you does that, and the fleet command does not exist here.'

# Refuse to start a run on an empty quota: it would die half way and the task would be done again.
# check_worker_quota <agy|claude|codex> <binary> [model] [family]: every window that applies to the model needs at
# least WORKER_QUOTA_MIN percent left (default 3.5; 0 or --low-quota skips the check). A quota that cannot be read warns
# and goes on. INT, TERM or HUP stops the check and the run. Detail: scripts/worker_quota.sh.
check_worker_quota() {
    local minimum=${WORKER_QUOTA_MIN:-$quota_minimum} code gate interrupted=0 traps
    [[ "$minimum" =~ ^[0-9]{1,2}(\.[0-9]+)?$ ]] || fail "Invalid WORKER_QUOTA_MIN: $minimum (expected 0-99)"
    if (( low_quota )); then
        worker_message "the quota is not checked (--low-quota)"
        return 0
    fi
    [[ "$minimum" =~ [1-9] ]] || return 0
    # In the background, so that a signal sent only to the launcher reaches the gate at once.
    # The gate starts with INT ignored, so every signal is forwarded as TERM.
    traps=$(trap -p INT TERM HUP)
    trap 'interrupted=1; [[ -z "${!-}" ]] || kill -TERM "$!" 2>/dev/null || true' INT TERM HUP
    "$worker_dir/worker_quota.sh" "$1" "$2" "$minimum" "${3:-}" "${4:-}" &
    gate=$!
    ((!interrupted)) || kill -TERM "$gate" 2>/dev/null || true
    while :; do
        code=0
        wait "$gate" || code=$?
        # A trapped signal ends wait early: wait again until the gate is gone.
        kill -0 "$gate" 2>/dev/null || break
    done
    trap - INT TERM HUP
    eval "$traps"
    ((!interrupted)) || fail "quota check interrupted"
    case "$code" in
        129 | 130 | 143) fail "quota check interrupted" ;;
        0) ;;
        3) fail "Quota is below $minimum%: not starting; retry after the reset above, or use a stand-in tool" ;;
        *) worker_message "quota unknown, running anyway" ;;
    esac
}

init_worker_run() {
    run=$(mktemp -d)
    trap on_exit EXIT
    work=$run/work
}

secret_like_path() {
    case "/$1" in
        */.env* | *.key | *.pem | *.p12 | *.pfx | */secrets* | */credentials* | \
        */.npmrc | */.pypirc | */id_rsa* | */id_ed25519*)
            return 0 ;;
    esac
    return 1
}

# Drop the paths in patch_paths from a NUL-separated list. Both must be in bytewise order.
drop_patch_paths() {
    local LC_ALL=C path next=0 count=${#patch_paths[@]}
    while IFS= read -r -d '' path; do
        while (( next < count )) && [[ "${patch_paths[next]}" < "$path" ]]; do
            next=$((next + 1))
        done
        if (( next == count )) || [[ "${patch_paths[next]}" != "$path" ]]; then
            printf '%s\0' "$path" || return 1
        fi
    done
}

# capture_task_files <head> [outside]: "outside" leaves out the paths in patch_paths.
capture_task_files() {
    local path scope=${2:-all}
    local -a tracked
    tracked=()
    GIT_OPTIONAL_LOCKS=0 git -C "$worktree" diff --name-only --no-renames -z "$1" -- \
        >"$run/changed" || return 1
    while IFS= read -r -d '' path; do
        if secret_like_path "$path"; then
            worker_message "tracked change has a secret-like path: $path"
            return 1
        fi
    done <"$run/changed" || return 1
    if [[ "$scope" == outside ]]; then
        LC_ALL=C sort -z "$run/changed" | drop_patch_paths >"$run/outside" || return 1
        mv -f -- "$run/outside" "$run/changed" || return 1
        while IFS= read -r -d '' path; do
            tracked+=("$path")
        done <"$run/changed" || return 1
    fi
    if [[ "$scope" == outside ]] && (( ${#tracked[@]} == 0 )); then
        # Without paths, git diff would show every change.
        : >"$run/uncommitted.patch" || return 1
    else
        GIT_OPTIONAL_LOCKS=0 git -C "$worktree" diff --binary --no-renames --no-ext-diff --no-textconv \
            "$1" -- ${tracked[@]+"${tracked[@]}"} >"$run/uncommitted.patch" || return 1
    fi
    git -C "$worktree" ls-files -z --others --exclude-standard >"$run/new" || return 1
    if [[ "$scope" == outside ]]; then
        LC_ALL=C sort -z "$run/new" | drop_patch_paths >"$run/outside" || return 1
        mv -f -- "$run/outside" "$run/new" || return 1
    fi
}

# Print the number of NUL bytes in a file.
nul_count() {
    tr -cd '\0' <"$1" >"$1.nul" || return 1
    wc -c <"$1.nul"
}

# run_batches <paths> <out> <command...>: run the command on NUL-separated paths in batches; output goes
# to <out>. With batch_seconds set, xargs runs under that time limit (timeout itself is not given
# the paths: uutils timeout refuses arguments that are not UTF-8).
run_batches() {
    local list=$1 out=$2
    shift 2
    if [[ -n "${batch_seconds:-}" ]]; then
        timeout -k 2 "$batch_seconds" xargs -0 -r "$@" <"$list" >"$out"
    else
        xargs -0 -r "$@" <"$list" >"$out"
    fi
}

# Print one SHA-256 over the state that a task may not change. Only the digest goes to stdout.
# Reads $run/changed, $run/uncommitted.patch and $run/new. WORKER_FINGERPRINT_SECONDS (1-9999, default
# 300) limits all file hashes together; it is a hook for the tests.
task_fingerprint() {
    local head=$1 limit=${WORKER_FINGERPRINT_SECONDS:-300} digest=
    [[ "$limit" =~ ^[1-9][0-9]{0,3}$ ]] || return 1
    (
        local branch path mode kind total=0 seen=0 regular_count=0 link_count=0 status=0 f=$run/fp
        export LC_ALL=C
        unset batch_seconds
        rm -f -- "$f"-* || exit 1
        cd -P -- "$worktree" || exit 1
        branch=$(git symbolic-ref -q HEAD) || status=$?
        case "$status" in
            0) ;;
            1) branch=detached ;;
            *) exit 1 ;;
        esac
        printf '%s\n' "$head" "$branch" >"$f-all" || exit 1
        sha256sum <"$run/changed" >>"$f-all" || exit 1
        sha256sum <"$run/uncommitted.patch" >>"$f-all" || exit 1
        sha256sum <"$run/new" >>"$f-all" || exit 1
        total=$(nul_count "$run/new") || exit 1
        if (( total > 0 )); then
            # A nested repository is listed as dir/. Its link, if it is one, is not followed.
            while IFS= read -r -d '' path; do
                printf './%s\0' "${path%/}" || exit 1
            done <"$run/new" >"$f-list" || exit 1
            [[ $(nul_count "$f-list") == "$total" ]] || exit 1
            run_batches "$f-list" "$f-modes" stat --printf='%f\0' -- || exit 1
            [[ $(nul_count "$f-modes") == "$total" ]] || exit 1
            sha256sum <"$f-modes" >>"$f-all" || exit 1
            exec 5>"$f-regular" 6>"$f-links" || exit 1
            while IFS= read -r -d '' path <&3 && IFS= read -r -d '' mode <&4; do
                [[ "$mode" =~ ^[0-9a-f]{1,8}$ ]] || exit 1
                kind=$(( 16#$mode & 16#f000 ))
                if [[ "$path" == */ ]]; then
                    (( kind == 16#4000 )) || { worker_message "not a directory: $path"; exit 1; }
                elif secret_like_path "$path"; then
                    :
                else
                    case "$kind" in
                        $((16#8000))) printf './%s\0' "$path" >&5 || exit 1
                                      regular_count=$((regular_count + 1)) ;;
                        $((16#a000))) printf './%s\0' "$path" >&6 || exit 1
                                      link_count=$((link_count + 1)) ;;
                        $((16#1000)) | $((16#c000)) | $((16#2000)) | $((16#6000)))
                            worker_message "not a regular file or symlink, it cannot be copied: $path"
                            exit 1 ;;
                        *) worker_message "unexpected file type: $path"; exit 1 ;;
                    esac
                fi
                seen=$((seen + 1))
            done 3<"$run/new" 4<"$f-modes"
            (( seen == total )) || exit 1
            exec 5>&- 6>&- || exit 1
            batch_seconds=$limit run_batches "$f-regular" "$f-sums" sha256sum -z -- || exit 1
            [[ $(nul_count "$f-sums") == "$regular_count" ]] || exit 1
            sha256sum <"$f-sums" >>"$f-all" || exit 1
            run_batches "$f-links" "$f-targets" readlink -z -- || exit 1
            [[ $(nul_count "$f-targets") == "$link_count" ]] || exit 1
            sha256sum <"$f-targets" >>"$f-all" || exit 1
        fi
        sha256sum <"$f-all" >"$f-digest" || exit 1
    ) || return 1
    IFS=' ' read -r digest _ <"$run/fp-digest" || return 1
    [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || return 1
    printf '%s\n' "$digest"
}

# current_fingerprint [outside]
current_fingerprint() {
    local current_head
    current_head=$(git -C "$worktree" rev-parse HEAD) || return 1
    capture_task_files "$current_head" "$@" || return 1
    task_fingerprint "$current_head"
}

# Host Git commands on the copy use neither host config nor hooks.
isolated_git() {
    GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null \
        git -c core.hooksPath=/dev/null "$@"
}

# The box never sees the host's Git directory used to compute the returned patch.
hostgit() {
    isolated_git --git-dir="$run/host.git" --work-tree="$work" "$@"
}

copy_worker_tree() {
    local head path copied_fingerprint format
    local -a refs
    head=$(git -C "$worktree" rev-parse HEAD)
    refs=("$head")
    if ((copy_changes)); then
        capture_task_files "$head" || fail "Could not capture task files"
        if ((write)); then
            worktree_before=$(task_fingerprint "$head") || fail "Could not fingerprint worktree"
        fi
    else
        refs+=("$base")
    fi

    # The copy must use the repository's object format or the fetch cannot find the commits.
    format=$(git -C "$worktree" rev-parse --show-object-format) || fail "Could not read the object format"
    isolated_git init -q --object-format="$format" --template= "$work"
    isolated_git -C "$work" fetch -q --no-tags --no-write-fetch-head "$common_dir" "${refs[@]}"
    isolated_git -C "$work" checkout -q --detach "$head"
    if ((copy_changes)); then
        [[ ! -s "$run/uncommitted.patch" ]] ||
            isolated_git -C "$work" apply --binary "$run/uncommitted.patch"
        while IFS= read -r -d '' path; do
            if [[ "$path" == */ ]]; then
                worker_message "not copied, it is a repository of its own: $path"
            elif secret_like_path "$path"; then
                worker_message "not copied, the name looks secret: $path"
            else
                worker_message "copied new file: $path"
                (cd "$worktree" && cp -P --parents -- "$path" "$work")
            fi
        done <"$run/new"
    fi

    if ((write)); then
        copied_fingerprint=$(current_fingerprint) || fail "Could not verify worktree copy"
        [[ "$copied_fingerprint" == "$worktree_before" ]] || fail "Worktree changed while it was copied"
        isolated_git init -q --bare --object-format="$format" --template= "$run/host.git"
        hostgit add -A
        # Include tracked files even when ignored, including staged additions
        # that the patch copied without staging. Skip paths deleted in the copy.
        { isolated_git -C "$work" ls-files -z && git -C "$worktree" ls-files -z; } |
            while IFS= read -r -d '' path; do
                if [[ -L "$work/$path" || -f "$work/$path" ]]; then
                    printf '%s\0' "$path"
                fi
            done |
            hostgit --literal-pathspecs add --force --pathspec-from-file=- --pathspec-file-nul
        before=$(hostgit write-tree)
    fi
}

build_worker_box() {
    local access uv_bin
    local -a venv uv_mount ro_env
    [[ ! -L "$worktree/.venv" && ! -L "$work/.venv" ]] || fail "Refusing symlinked .venv"
    venv=()
    if [[ -d "$worktree/.venv" ]]; then
        mkdir -p "$work/.venv"
        venv=(--ro-bind "$worktree/.venv" "$worktree/.venv")
    fi
    uv_mount=()
    if uv_bin=$(worker_binary uv "${UV_BIN:-}" 2>/dev/null); then
        uv_mount=(--ro-bind "$uv_bin" "$HOME/.local/bin/uv")
    elif [[ -n "${UV_BIN:-}" ]]; then
        fail "UV_BIN is not an executable file"
    fi
    access=--bind
    ((write)) || access=--ro-bind

    ro_env=()
    if (( ! write )); then
        ro_env=(
            --setenv PYTHONDONTWRITEBYTECODE 1
            --setenv PYTEST_ADDOPTS "-o cache_dir=/tmp/pytest-cache"
        )
    fi

    box=(
        --unshare-all --share-net --die-with-parent --new-session
        --ro-bind /usr /usr --ro-bind /etc /etc
        --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64
        --proc /proc --dev /dev --tmpfs /tmp
        --ro-bind-try /run/systemd/resolve /run/systemd/resolve
        --tmpfs "$HOME"
        "${uv_mount[@]}"
        --ro-bind-try "$HOME/.local/share/uv" "$HOME/.local/share/uv"
        "$access" "$work" "$worktree"
        "${venv[@]}"
        --chdir "$worktree" --clearenv
        --setenv HOME "$HOME" --setenv LANG C.UTF-8
        --setenv UV_NO_SYNC 1 --setenv UV_OFFLINE 1 --setenv UV_CACHE_DIR /tmp/uv-cache
        "${ro_env[@]}"
    )
}

run_worker_box() {
    local runner
    # systemd-run would otherwise expand ${...} in the paths passed to bwrap.
    runner=(systemd-run --user --scope --quiet --expand-environment=no --slice=portable-agent-workers.slice --)
    if command -v systemd-run >/dev/null &&
       systemctl --user set-property --runtime portable-agent-workers.slice \
           MemoryMax=20G MemorySwapMax=2G >/dev/null 2>&1 &&
       "${runner[@]}" true >/dev/null 2>&1; then
        if command -v choom >/dev/null; then
            runner+=(choom -n 500 --)
        fi
    else
        worker_message "warning: running without the shared systemd memory budget"
        runner=()
    fi

    # In the background, so that a signal reaches the trap at once (see step_signal). Without job
    # control (set -m) the worker and everything it runs would ignore SIGINT.
    local code=0
    set -m
    timeout -k 10 "$1" "${runner[@]}" bwrap "${box[@]}" "${@:2}" <&0 &
    box_pid=$!
    set +m
    wait "$box_pid" || code=$?
    box_pid=
    return "$code"
}

# Are all parents of a path real directories? 0 yes, 1 one is a symlink, 2 one is missing or not a directory.
check_parents() {
    local at=$1 rest=$2
    while [[ "$rest" == */* ]]; do
        at+=/${rest%%/*}
        rest=${rest#*/}
        if [[ -L "$at" ]]; then
            return 1
        fi
        [[ -d "$at" ]] || return 2
    done
    return 0
}

# Compare one path of the applied patch with the worker's copy, as Git sees both.
# 0 same, 1 different, 2 could not compare. Uses filemode from check_applied_patch.
check_patch_path() {
    local path=$1 copy=$work/$1 host=$worktree/$1 parents=0 expected actual modes
    check_parents "$worktree" "$path" || parents=$?
    if ! check_parents "$work" "$path" || [[ -L "$copy" || ! -f "$copy" ]]; then
        # The worker removed this file. A directory may take its place: its files are checked on their own.
        case "$parents" in
            1) return 1 ;;
            2) return 0 ;;
        esac
        if [[ -L "$host" ]] || [[ -e "$host" && ! -d "$host" ]]; then
            return 1
        fi
        return 0
    fi
    if (( parents != 0 )) || [[ -L "$host" || ! -f "$host" ]]; then
        return 1
    fi
    # Use the worktree's attributes and filters for both files, so line endings do not matter.
    expected=$(git -C "$worktree" hash-object --path="$path" -- "$copy") || return 2
    actual=$(git -C "$worktree" hash-object --path="$path" -- "$host") || return 2
    [[ "$expected" == "$actual" ]] || return 1
    modes=$(stat -c %a -- "$copy" "$host") || return 2
    [[ "$modes" =~ ^([0-7]+)$'\n'([0-7]+)$ ]] || return 2
    if [[ "$filemode" == true ]] &&
       (( (8#${BASH_REMATCH[1]} & 8#100) != (8#${BASH_REMATCH[2]} & 8#100) )); then
        return 1
    fi
    return 0
}

# Sets apply_report and fails if the worktree is not what it was before the apply plus the patch.
check_applied_patch() {
    local path code outside_after filemode changed= unverified=
    if ! filemode=$(git -C "$worktree" config --type=bool --default=true core.fileMode); then
        filemode=true
        unverified+=$'\n'"core.fileMode could not be read"
    fi
    for path in "${patch_paths[@]}"; do
        code=0
        check_patch_path "$path" || code=$?
        case "$code" in
            0) ;;
            1) changed+=$'\n'"$path" ;;
            *) unverified+=$'\n'"$path" ;;
        esac
    done
    if ! outside_after=$(current_fingerprint outside); then
        unverified+=$'\n'"files outside the patch"
    elif [[ "$outside_after" != "$outside_before" ]]; then
        changed+=$'\n'"files outside the patch changed (or HEAD or the branch)"
    fi
    apply_report=
    if [[ -n "$changed" ]]; then
        apply_report+=$'\n'"the worktree changed during the apply; check \`git diff\` before committing:$changed"
    fi
    if [[ -n "$unverified" ]]; then
        apply_report+=$'\n'"could not verify the worktree after the apply; check \`git diff\` before committing:$unverified"
    fi
    [[ -z "$apply_report" ]]
}

# keep_patch <what happened> <details>: save the patch for the user and make the run fail.
keep_patch() {
    local kept
    failed=1
    if kept=$(mktemp --suffix=.patch "${worker_name%.sh}-XXXXXX" -p "${TMPDIR:-/tmp}") &&
       cp -- "$run/worker.patch" "$kept"; then
        worker_message "$1, kept in $kept"$'\n'"$2"
    else
        worker_message "$1, and the patch could not be saved"$'\n'"$2"
    fi
}

return_worker_patch() {
    local refused current outside_before apply_report path checkout relative
    local -a patch_paths
    patch_paths=()
    if ((write)); then
        # A repository made inside the box would bring its own config into the git commands below.
        find "$work" -mindepth 2 -name .git -prune -exec rm -rf -- {} +
        hostgit add -A
        hostgit diff --cached --binary --no-renames --no-ext-diff --no-textconv "$before" >"$run/worker.patch"
        if [[ -s "$run/worker.patch" ]]; then
            hostgit diff --cached --name-only --no-renames -z "$before" |
                LC_ALL=C sort -z >"$run/patch-paths"
            refused=
            while IFS= read -r -d '' path; do
                patch_paths+=("$path")
                case "/$path" in
                    */.* | */CLAUDE.md | */AGENTS.md | */GEMINI.md)
                        refused+=$'\n'"$path"
                        continue ;;
                esac
                if secret_like_path "$path"; then
                    refused+=$'\n'"$path"
                    continue
                fi
                for checkout in "$main" "$worktree"; do
                    if [[ "$setup_dir" == "$checkout/"* ]]; then
                        relative=${setup_dir#"$checkout/"}
                        if [[ "$path" == "$relative/"* || "$path" == "$relative" ]]; then
                            refused+=$'\n'"$path"
                            break
                        fi
                    fi
                done
            done <"$run/patch-paths"
            # A rule written inside the box can bring an ignored file into the patch: ask the host's rules.
            # check-ignore rejects literal pathspecs; a leading ./ keeps a name that begins with ":" plain.
            if printf './%s\0' "${patch_paths[@]}" >"$run/ignore-query" &&
               { env -u GIT_LITERAL_PATHSPECS git -C "$worktree" check-ignore -z --stdin --no-index ||
                     (($? == 1)); } <"$run/ignore-query" >"$run/ignored"; then
                while IFS= read -r -d '' path; do
                    refused+=$'\n'"${path#./}"
                done <"$run/ignored"
            else
                refused+=$'\n'"could not check patch paths against worktree ignore rules"
            fi
            refused+=$(hostgit diff --cached --raw --no-renames "$before" | grep -E '^:[0-7]+ 1[26]0000 ' || true)
            # Sample the files outside the patch before the full check, so that no edit to them falls between the two.
            if ! outside_before=$(current_fingerprint outside); then
                refused+=$'\n'"could not check the files outside the patch"
            fi
            if ! current=$(current_fingerprint) || [[ "$current" != "$worktree_before" ]]; then
                refused+=$'\n'"worktree changed since it was copied or could not be checked"
            fi
            # The worker's bytes are applied as they are: apply.whitespace=fix would change them.
            if ((failed)) || [[ -n "$refused" ]] ||
               ! git -C "$worktree" apply --binary --whitespace=nowarn "$run/worker.patch"; then
                keep_patch "patch not applied" "$refused"
            elif ! check_applied_patch; then
                # Undoing the patch could discard the concurrent edit, so only report it.
                keep_patch "patch applied, but not confirmed" "${apply_report#$'\n'}"
            fi
        fi
    fi
}
