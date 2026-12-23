#!/usr/bin/env bash
# The harness step of fleet init: show which vendor CLIs are installed and logged in, and on a terminal
# offer to log in, or to install one while fewer than two are logged in.
# Usage: vendor_login.sh [--no-input] [claude|codex|agy]. With a CLI it handles only that one, and also
# offers to log in again. Nothing is asked without a terminal, with --no-input or with CI set.
# It always exits 0: it advises and never decides whether init worked.
# FLEET_LOGIN_TIMEOUT (seconds) is for tests only.
set -euo pipefail
script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${script%/*}/project.sh"

interactive=0
[[ -t 0 && -t 1 && -z ${CI:-} ]] && interactive=1
only=
for arg; do
    if [[ $arg == --no-input ]]; then interactive=0; else only=$arg; fi
done
all=(claude codex agy)

# ask <question>: true after y or yes. Enter, Ctrl-D and anything else mean no. Ctrl-C means no here and to
# every later question: a trapped signal does not end `read`, so a subshell, where the trap is off, reads.
ask() {
    local answer=
    (( interactive )) || return 1
    trap 'interactive=0' INT
    answer=$(read -r -p "$1 [y/N] " reply && printf '%s' "$reply") || { answer=; echo; }
    trap - INT
    (( interactive )) || return 1
    [[ ${answer,,} == @(y|yes) ]]
}

# run <command>...: an interrupt ends the command, not this script, since the project files are complete.
# Sets code.
run() {
    code=0
    trap ':' INT
    "$@" || code=$?
    trap - INT
}

log_in() {
    # shellcheck disable=SC2086
    run "${cli_path[$1]}" ${login_args[$1]}
    (( code == 0 )) || printf '  %s: login ended with status %d\n' "$1" "$code"
    cli_states "$1"
    case ${cli_is[$1]} in
        in) printf '  %s: logged in\n' "$1" ;;
        out) printf '  %s: still not logged in. %s\n' "$1" "${cli_problem[$1]}" ;;
        *) printf '  %s: could not check the login\n' "$1" ;;
    esac
}

offer_login() {
    if ask "Log in to ${cli_name[$1]} now?"; then
        log_in "$1"
    else
        printf '  Log in later with: %s %s\n' "$1" "${login_args[$1]}"
    fi
}

offer_install() {
    if (( interactive )); then
        printf "%s's own installer may ask questions and change your shell files. Fleet does not undo that.\n" "${cli_name[$1]}"
        printf '  %s\n' "${install_command[$1]}"
    fi
    if ! ask "Run it to install ${cli_name[$1]}?"; then
        printf '  Install %s later with: %s\n' "${cli_name[$1]}" "${install_command[$1]}"
        return
    fi
    # pipefail, or a failed download would look like a success.
    run bash -o pipefail -c "${install_command[$1]}"
    (( code == 0 )) || printf '  %s: the installer ended with status %d\n' "$1" "$code"
    hash -r
    cli_states "$1"
    case ${cli_is[$1]} in
        missing) printf '  %s: still not found. If it was installed, open a new terminal and run: fleet init %s\n' "$1" "$1" ;;
        unusable) printf '  %s: %s\n' "$1" "${cli_problem[$1]}" ;;
        out) offer_login "$1" ;;
        in) printf '  %s: logged in\n' "$1" ;;
        *) printf '  %s: installed, but could not check the login\n' "$1" ;;
    esac
}

# Fills ready with the names of the CLIs that are logged in.
count_ready() {
    local cli
    ready=()
    for cli in "${all[@]}"; do
        [[ ${cli_is[$cli]} != in ]] || ready+=("${cli_name[$cli]}")
    done
}

cli_states "${all[@]}"
declare -A text=([missing]='not installed' [unusable]='cannot be used' [out]='not logged in'
    [unknown]='installed, could not check the login' [in]='logged in')
printf '\nHarnesses:\n'
for cli in "${all[@]}"; do
    [[ -z $only || $cli == "$only" ]] || continue
    printf '  %-12s %s\n' "${cli_name[$cli]}" "${text[${cli_is[$cli]}]}"
    [[ -z ${cli_problem[$cli]} ]] || printf '    %s\n' "${cli_problem[$cli]}"
done
echo

if [[ -n $only ]]; then
    case ${cli_is[$only]} in
        missing) offer_install "$only" ;;
        out) offer_login "$only" ;;
        in | unknown)
            # The workers prefer a token file to the login, so another login would change nothing.
            if [[ $only == claude ]] && claude_token && [[ -n $token_file ]]; then
                printf '  Fleet uses the token in %s, not the login. Replace or delete that file to change the account.\n' "$token_file"
            elif ask "Log in to ${cli_name[$only]} again, for example with another account?"; then
                log_in "$only"
            elif (( ! interactive )); then
                printf '  Log in again with: %s %s\n' "$only" "${login_args[$only]}"
            fi
            ;;
    esac
else
    # Logins first: with two of them, nothing more has to be installed.
    for cli in "${all[@]}"; do
        [[ ${cli_is[$cli]} != out ]] || offer_login "$cli"
    done
    for cli in "${all[@]}"; do
        [[ ${cli_is[$cli]} == missing ]] || continue
        count_ready
        if (( ${#ready[@]} < 2 )); then
            offer_install "$cli"
        else
            printf 'Optional: add %s with: fleet init %s\n' "${cli_name[$cli]}" "$cli"
        fi
    done
fi

count_ready
case ${#ready[@]} in
    0) printf 'No harness is logged in, so Fleet cannot run anything yet. Run fleet init again after you set one up.\n' ;;
    1) if [[ ${cli_is[agy]} == in ]]; then
           printf 'Only Antigravity is logged in. Its Gemini and Claude models can review each other, if your plan has both: name the reviewer with --model.\n'
       else
           printf 'Only %s is logged in. Fleet works, but a review is independent only with a second harness.\n' "${ready[0]}"
       fi ;;
    2) printf 'Logged in: %s and %s. They can review each other.\n' "${ready[@]}" ;;
    *) printf 'Logged in: %s, %s and %s. They can review each other.\n' "${ready[@]}" ;;
esac
exit 0
