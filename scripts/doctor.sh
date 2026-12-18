#!/usr/bin/env bash
# Check the host prerequisites without reading credentials or changing a checkout.
set -euo pipefail
script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${script%/*}/project.sh"

missing=0
bash_version="${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]}.${BASH_VERSINFO[2]}"
if version_at_least "$bash_version" 5.2; then
    printf 'bash: %s\n' "$bash_version"
else
    printf 'bash: %s, need 5.2 or newer\n' "$bash_version" >&2
    missing=1
fi
for command in git python3 timeout bwrap; do
    if command -v "$command" >/dev/null; then
        printf '%s: %s\n' "$command" "$(command -v "$command")"
    else
        printf '%s: missing\n' "$command" >&2
        missing=1
    fi
done
if command -v bwrap >/dev/null; then
    if bwrap --unshare-all --share-net --ro-bind /usr /usr \
        --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 /usr/bin/true; then
        printf 'bubblewrap namespaces: ready\n'
    else
        printf 'bubblewrap namespaces: unavailable\n' >&2
        missing=1
    fi
fi
for tool in agy claude codex uv; do
    variable=${tool^^}_BIN
    if binary=$(worker_binary "$tool" "${!variable:-}" 2>/dev/null); then
        if [[ "$tool" == codex && ( ! -f "${binary%/*}/codex-exec-server" ||
            ! -x "${binary%/*}/codex-exec-server" ) ]]; then
            printf 'codex: missing codex-exec-server beside %s\n' "$binary" >&2
        else
            printf '%s: %s\n' "$tool" "$binary"
        fi
    else
        printf '%s: unavailable (set %s)\n' "$tool" "$variable"
    fi
done
exit "$missing"
