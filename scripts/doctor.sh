#!/usr/bin/env bash
# Check the computer and the vendor CLIs, logins included, without changing anything.
# Usage: doctor.sh [--fix | --host]. --fix also prints the commands that would fix what it found; it runs none.
# --host (for fleet init) checks only the computer, and prints one line when nothing is missing, else the
# problems and how to fix them.
# The login checks ask each CLI, discard its output, and look for the login that the workers copy. They print no
# part of it.
# Exit 0 if nothing that Fleet needs on the computer is missing, else 1. A CLI never changes the exit status.
set -euo pipefail
script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${script%/*}/project.sh"

# FLEET_DOCTOR_ROOT is for tests only: a prefix for /proc/sys, /etc/apparmor.d and /usr/bin/bwrap.
root=${FLEET_DOCTOR_ROOT:-}
fix=0 host=0
case "${1-}" in
    '') ;;
    --fix) fix=1 ;;
    --host) fix=1 host=1 ;;
    *)
        printf 'doctor: unknown option: %s\nUsage: doctor.sh [--fix]\n' "$1" >&2
        exit 2
        ;;
esac
(( $# <= 1 )) || { printf 'doctor: unexpected argument: %s\nUsage: doctor.sh [--fix]\n' "$2" >&2; exit 2; }

bwrap_advice() {
    local path packaged=1
    path=$(realpath -e -- "$(command -v bwrap)" 2>/dev/null) || path=
    if [[ "$path" != "$root/usr/bin/bwrap" ]]; then
        packaged=0
        remedies+=("bwrap on PATH is not /usr/bin/bwrap, the only path Ubuntu's AppArmor profile covers. Use the packaged bubblewrap.")
    fi
    if [[ "$(cat "$root/proc/sys/user/max_user_namespaces" 2>/dev/null)" == 0 ]]; then
        remedies+=("user.max_user_namespaces is 0. This is a host or container limit: ask the administrator to allow user namespaces.")
    fi
    if (( packaged )) && [[ "$(cat "$root/proc/sys/kernel/apparmor_restrict_unprivileged_userns" 2>/dev/null)" == 1 ]]; then
        if [[ -e "$root/etc/apparmor.d/bwrap-userns-restrict" ]]; then
            remedies+=("AppArmor restricts user namespaces and may block bwrap. Reload its profile: sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict")
        else
            remedies+=("AppArmor restricts user namespaces and the bwrap profile is missing. Restore it: sudo apt-get install --reinstall -o Dpkg::Options::=--force-confmiss apparmor")
        fi
    fi
}

# A check that passed.
good() { (( host )) || printf "$@"; }

missing=0
packages=()
remedies=()
old_hint='Fleet supports Ubuntu 26.04. Find which one runs first with: type -a'
bash_version="${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]}.${BASH_VERSINFO[2]}"
if version_at_least "$bash_version" 5.2; then
    good 'bash: %s\n' "$bash_version"
else
    printf 'bash: %s, need 5.2 or newer\n' "$bash_version" >&2
    missing=1
    remedies+=("$old_hint bash")
fi
if command -v jq >/dev/null; then
    jq_version=$(jq --version 2>/dev/null) || jq_version=unknown
    jq_version=${jq_version#jq-}
    # Drop a packaging suffix such as -4ubuntu2 or +dfsg-1; a prerelease such as 1.8.1rc1 stays.
    jq_number=$jq_version
    [[ ! "$jq_version" =~ ^([0-9.]+)(-[0-9]|\+(dfsg|ds))[0-9A-Za-z.+~-]*$ ]] || jq_number=${BASH_REMATCH[1]}
    if version_at_least "$jq_number" 1.8.1; then
        good 'jq: %s\n' "$jq_version"
    else
        printf 'jq: %s, need 1.8.1 or newer\n' "$jq_version" >&2
        missing=1
        remedies+=("$old_hint jq")
    fi
else
    printf 'jq: missing, need 1.8.1 or newer\n' >&2
    missing=1
    packages+=(jq)
fi
for command in git timeout bwrap; do
    if command -v "$command" >/dev/null; then
        good '%s: %s\n' "$command" "$(command -v "$command")"
    else
        printf '%s: missing\n' "$command" >&2
        missing=1
        case "$command" in
            timeout) packages+=(coreutils) ;;
            bwrap) packages+=(bubblewrap) ;;
            *) packages+=("$command") ;;
        esac
    fi
done
if command -v bwrap >/dev/null; then
    if bwrap --unshare-all --share-net --ro-bind /usr /usr \
        --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 /usr/bin/true; then
        good 'bubblewrap namespaces: ready\n'
    else
        printf 'bubblewrap namespaces: unavailable\n' >&2
        missing=1
        bwrap_advice
    fi
fi
! agy_sandbox || printf '%s.\n' "$agy_sandbox_text" >&2
found=0
cli_fixes=()
if (( ! host )); then
    declare -A login_text=([in]='logged in' [out]='not logged in' [unknown]='could not check the login')
    cli_states agy claude codex
    for tool in agy claude codex; do
        case ${cli_is[$tool]} in
            missing)
                printf '%s: unavailable (set %s)\n' "$tool" "${tool^^}_BIN"
                cli_fixes+=("$tool")
                ;;
            unusable)
                printf '%s: cannot be used\n' "$tool" >&2
                remedies+=("${cli_problem[$tool]}")
                ;;
            *)
                printf '%s: %s, %s\n' "$tool" "${cli_path[$tool]}" "${login_text[${cli_is[$tool]}]}"
                found=$((found + 1))
                [[ ${cli_is[$tool]} != out ]] ||
                    remedies+=("${cli_problem[$tool]:-Log in to ${cli_name[$tool]}: $tool ${login_args[$tool]}}")
                ;;
        esac
    done
    if binary=$(worker_binary uv "${UV_BIN:-}" 2>/dev/null); then
        printf 'uv: %s\n' "$binary"
    else
        printf 'uv: unavailable (set UV_BIN)\n'
        [[ -z "${UV_BIN:-}" ]] ||
            remedies+=("UV_BIN is set to $UV_BIN, which is not an executable file. Correct or unset it.")
    fi
fi
if (( host && ! missing )); then
    echo 'Computer: ready'
    exit 0
fi
if (( fix )); then
    if (( ${#cli_fixes[@]} )); then
        if (( found )); then
            remedies+=("Optional: more CLIs. Two from different vendors make reviews independent.")
        else
            remedies+=("Install at least one CLI. Two from different vendors make reviews independent.")
        fi
        for tool in "${cli_fixes[@]}"; do
            remedies+=("  $tool: ${install_command[$tool]}")
        done
    fi
    printf '\nTo fix:\n'
    if (( ${#packages[@]} )); then
        printf '  sudo apt-get update && sudo apt-get install %s\n' "${packages[*]}"
    fi
    for line in "${remedies[@]}"; do
        printf '  %s\n' "$line"
    done
    (( ${#packages[@]} || ${#remedies[@]} )) || printf '  nothing\n'
fi
exit "$missing"
