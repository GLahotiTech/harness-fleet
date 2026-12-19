#!/usr/bin/env bash
# Report which vendor CLIs are installed and logged in, and offer to log in on a terminal.
# Usage: vendor_login.sh. It always exits 0: it advises and never decides whether init worked.
# FLEET_LOGIN_TIMEOUT (seconds) is for tests only.
set -euo pipefail
script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${script%/*}/project.sh"

declare -A name=([claude]=Claude [codex]=Codex [agy]=Antigravity)
declare -A login_args=([claude]='auth login' [codex]='login' [agy]='login')

interactive=0
[[ -t 0 && -t 1 ]] && interactive=1
ready=0
unchecked=()
printf '\nVendor CLIs:\n'
for cli in claude codex agy; do
    variable=${cli^^}_BIN
    if ! binary=$(worker_binary "$cli" "${!variable:-}" 2>/dev/null); then
        printf '  %s: not installed. Install it with: %s\n' "$cli" "${install_command[$cli]}"
        continue
    fi
    state=$(check_status "$binary" "$cli")
    if [[ $state == out ]]; then
        printf '  %s: not logged in\n' "$cli"
        offered=0
        if (( interactive )); then
            answer=
            # Ctrl-C here means no, for this CLI and the ones after it. A trapped signal does not end `read`,
            # so a subshell, where the trap is off, does the reading.
            trap 'interactive=0' INT
            answer=$(read -r -p "Log in to ${name[$cli]} now? [y/N] " reply && printf '%s' "$reply") || answer=
            trap - INT
            (( interactive )) || { answer=; echo; }
            if [[ $answer == [yY] || ${answer,,} == yes ]]; then
                offered=1
                # An interrupt ends the login, not this script: the project files are already complete.
                trap ':' INT
                code=0
                # shellcheck disable=SC2086
                "$binary" ${login_args[$cli]} || code=$?
                trap - INT
                (( code == 0 )) || printf '  %s: login ended with status %d\n' "$cli" "$code"
                state=$(check_status "$binary" "$cli")
            fi
        fi
        if (( ! offered )); then
            printf '  Log in later with: %s %s\n' "$cli" "${login_args[$cli]}"
        fi
    fi
    case "$state" in
        in) printf '  %s: logged in\n' "$cli"; ready=$((ready + 1)) ;;
        out) (( ! offered )) || printf '  %s: still not logged in\n' "$cli" ;;
        *) printf '  %s: could not check the login, so it is not counted\n' "$cli"; unchecked+=("$cli") ;;
    esac
done
if (( ready == 0 )); then
    printf 'No CLI is logged in, so fleet task, review and attack cannot run yet.\n'
elif (( ready == 1 )); then
    printf 'Only one CLI is logged in, so reviews would not be independent: the writer and the reviewer would be the same vendor.\n'
fi
if (( ${#unchecked[@]} )); then
    printf 'Could not check: %s.\n' "${unchecked[*]}"
fi
exit 0
