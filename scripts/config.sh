# The project's settings: .fleet/config, read from the default branch's last commit and only parsed,
# never run. Sourced by worker_box.sh, worktree.sh and bin/fleet. Needs project.sh and a fail function.
# Lines: base=<ref>, timeout=<int>[s|m|h] and, any number of times, critical=<glob>. A glob matches a
# whole path, and `*` also matches `/`.

cfg_base= cfg_timeout=
cfg_critical=()

# timeout_check <spec>: set timeout_secs, or return 1 (not a timeout) or 2 (over the 7200s cap).
timeout_check() {
    local number
    [[ $1 =~ ^[1-9][0-9]*[smh]?$ ]] || return 1
    # Reject oversized integers before using bash arithmetic.
    number=${1%[smh]}
    (( ${#number} <= 4 )) || return 2
    case $1 in
        *m) timeout_secs=$((number * 60)) ;;
        *h) timeout_secs=$((number * 3600)) ;;
        *) timeout_secs=$number ;;
    esac
    (( timeout_secs <= 7200 )) || return 2
}

# config_parse <text> <label>: set cfg_base, cfg_timeout and cfg_critical, or stop and name the line.
config_parse() {
    local text=$1 label=$2 line key value n=0 code
    cfg_base= cfg_timeout= cfg_critical=()
    while IFS= read -r line || [[ -n $line ]]; do
        n=$((n + 1))
        line=${line%$'\r'}
        [[ $line =~ ^[[:space:]]*(#|$) ]] && continue
        [[ $line =~ ^([A-Za-z_]+)=(.*)$ ]] || fail "$label line $n: expected key=value, a comment or a blank line"
        key=${BASH_REMATCH[1]} value=${BASH_REMATCH[2]}
        case $key in
            base)
                [[ -z $cfg_base ]] || fail "$label line $n: base is set twice"
                [[ -n $value && $value != -* && ! $value =~ [[:space:][:cntrl:]] ]] ||
                    fail "$label line $n: invalid base: $value"
                cfg_base=$value
                ;;
            timeout)
                [[ -z $cfg_timeout ]] || fail "$label line $n: timeout is set twice"
                code=0
                timeout_check "$value" || code=$?
                case $code in
                    0) ;;
                    1) fail "$label line $n: invalid timeout: $value (expected <int>[s|m|h], max 7200s)" ;;
                    *) fail "$label line $n: timeout exceeds 7200s cap: $value" ;;
                esac
                cfg_timeout=$value
                ;;
            critical)
                [[ -n $value && ! $value =~ [[:cntrl:]] ]] || fail "$label line $n: invalid glob: $value"
                cfg_critical+=("$value")
                ;;
            *) fail "$label line $n: unknown key: $key" ;;
        esac
    done <<<"$text"
}

# config_load: the project's config from the default branch (needs $main), or nothing when there is none.
# The directories given tell whether the project has a config but no default branch to read it from.
config_load() {
    local ref d
    cfg_base= cfg_timeout= cfg_critical=()
    if ref=$(default_branch); then
        project_blob "$ref" .fleet/config "Project config" "the default branch"
        (( ! blob_found )) || config_parse "$blob" ".fleet/config"
    else
        for d in "$@"; do
            [[ ! -e $d/.fleet/config ]] ||
                fail "$no_settings_ref"
        done
    fi
}

# critical_match <path>: is the path covered by a critical glob?
critical_match() {
    local glob
    for glob in "${cfg_critical[@]}"; do
        # shellcheck disable=SC2053
        [[ $1 == $glob ]] && return 0
    done
    return 1
}

# critical_paths <git dir> <from> <to>: print the critical paths changed between two commits, one per
# NUL. Both sides of a rename count, and so does a submodule that the branch's .gitmodules says to ignore.
critical_paths() {
    local path
    (( ${#cfg_critical[@]} )) || return 0
    git -C "$1" diff --name-only --no-renames --ignore-submodules=none -z "$2" "$3" -- |
        while IFS= read -r -d '' path; do
            # Explicit, because the caller's && turns off set -e here: a lost path must fail the whole list.
            ! critical_match "$path" || printf '%s\0' "$path" || exit 1
        done
}

# config_critical <checkout> <add|rm|ls> [<glob>]: fleet config critical, in the top of a Git checkout.
config_critical() {
    local top=$1 action=$2 glob=${3-} file tmp line path found=0 n
    file=$top/.fleet/config
    [[ -f $file && ! -L $file && ! -L $top/.fleet ]] ||
        fail "There is no .fleet/config here. Run: fleet init (or fleet update --project in a set-up project)"
    n=$(wc -c <"$file") && (( n <= 32768 )) || fail ".fleet/config is larger than 32 KiB"
    config_parse "$(<"$file")" ".fleet/config"
    case $action in
        ls)
            (( ${#cfg_critical[@]} == 0 )) || printf '%s\n' "${cfg_critical[@]}"
            printf 'Fleet reads .fleet/config from the default branch, so these count once they are merged.\n' >&2
            return 0
            ;;
    esac
    [[ -n $glob && ! $glob =~ [[:cntrl:]] ]] || fail "A glob cannot be empty or hold control characters"
    for line in "${cfg_critical[@]}"; do [[ $line != "$glob" ]] || found=1; done
    if [[ $action == add ]]; then
        if (( found )); then
            printf 'critical=%s is already listed.\n' "$glob"
            return 0
        fi
        found=0
        while IFS= read -r -d '' path; do
            # shellcheck disable=SC2053
            if [[ $path == $glob ]]; then found=1; break; fi
        done < <(git -C "$top" ls-files -z)
        (( found )) || printf 'warning: no tracked file matches %s\n' "$glob" >&2
    else
        (( found )) || fail "critical=$glob is not in .fleet/config"
    fi
    tmp=$(mktemp "$top/.fleet/config.XXXXXX") || fail "Could not write in $top/.fleet"
    {
        if [[ $action == add ]]; then
            cat -- "$file"
            [[ ! -s $file || $(tail -c 1 -- "$file" | wc -l) == 1 ]] || echo
            printf 'critical=%s\n' "$glob"
        else
            while IFS= read -r line || [[ -n $line ]]; do
                [[ ${line%$'\r'} == "critical=$glob" ]] || printf '%s\n' "$line"
            done <"$file"
        fi
    } >"$tmp" && chmod --reference="$file" -- "$tmp" && mv -f -- "$tmp" "$file" || {
        rm -f -- "$tmp"
        fail "Could not update .fleet/config"
    }
    printf '%s critical=%s. Fleet reads .fleet/config from the default branch, so this counts once it is merged.\n' \
        "$([[ $action == add ]] && echo Added || echo Removed)" "$glob"
}
