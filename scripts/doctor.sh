#!/usr/bin/env bash
# Check the host prerequisites without reading credentials or changing a checkout.
set -euo pipefail
script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${script%/*}/project.sh"

# FLEET_DOCTOR_ROOT is for tests only: a prefix for /proc/sys, /etc/apparmor.d and /usr/bin/bwrap.
root=${FLEET_DOCTOR_ROOT:-}
fix=0
case "${1-}" in
    '') ;;
    --fix) fix=1 ;;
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

missing=0
packages=()
remedies=()
old_hint='Fleet supports Ubuntu 26.04. Find which one runs first with: type -a'
bash_version="${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]}.${BASH_VERSINFO[2]}"
if version_at_least "$bash_version" 5.2; then
    printf 'bash: %s\n' "$bash_version"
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
        printf 'jq: %s\n' "$jq_version"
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
        printf '%s: %s\n' "$command" "$(command -v "$command")"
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
        printf 'bubblewrap namespaces: ready\n'
    else
        printf 'bubblewrap namespaces: unavailable\n' >&2
        missing=1
        bwrap_advice
    fi
fi
found=0
declare -A install_command=(
    [claude]='curl -fsSL https://claude.ai/install.sh | bash'
    [codex]='curl -fsSL https://chatgpt.com/codex/install.sh | sh'
    [agy]='curl -fsSL https://antigravity.google/cli/install.sh | bash'
)
cli_fixes=()
for tool in agy claude codex uv; do
    variable=${tool^^}_BIN
    if binary=$(worker_binary "$tool" "${!variable:-}" 2>/dev/null); then
        if [[ "$tool" == codex && ( ! -f "${binary%/*}/codex-exec-server" ||
            ! -x "${binary%/*}/codex-exec-server" ) ]]; then
            printf 'codex: missing codex-exec-server beside %s\n' "$binary" >&2
            remedies+=("$binary has no codex-exec-server beside it, so it is not the standalone Codex. Remove it or set CODEX_BIN to the standalone one, which this installs: ${install_command[codex]}")
        else
            printf '%s: %s\n' "$tool" "$binary"
            [[ "$tool" == uv ]] || found=$((found + 1))
        fi
    else
        printf '%s: unavailable (set %s)\n' "$tool" "$variable"
        if [[ -n "${!variable:-}" ]]; then
            remedies+=("$variable is set to ${!variable}, which is not an executable file. Correct or unset it.")
        elif [[ "$tool" != uv ]]; then
            cli_fixes+=("$tool")
        fi
    fi
done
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
