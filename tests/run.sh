#!/usr/bin/env bash
# Run every test module in its own process, several at a time. CI runs this.
# Usage: tests/run.sh [jobs]   (default: the number of CPUs)
# Prints one line per module with its skipped tests, and the whole log of a module that fails.
set -uo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit
jobs=${1:-$(nproc)}
[[ $# -le 1 && "$jobs" =~ ^[1-9][0-9]*$ ]] || { echo 'Usage: tests/run.sh [jobs]' >&2; exit 2; }
logs=$(mktemp -d) || exit
trap 'rm -rf -- "$logs"' EXIT

run_module() {
    local name=${1##*/} log
    name=${name%.py}
    log=$2/$name
    if "${PYTHON:-python3}" -B -m unittest -v "tests.$name" >"$log" 2>&1; then
        # One write, so that lines of parallel modules do not mix.
        printf '%s\n' "ok      $name: $(grep -E '^Ran [0-9]+ test' "$log")$(
            grep -E '\.\.\. skipped ' "$log" | sed 's/^/\n        /')"
    else
        printf '%s\n' "FAILED  $name
$(cat -- "$log")"
        return 1
    fi
}
export -f run_module

# xargs runs the remaining modules after a failure and then exits with 123.
printf '%s\0' tests/test_*.py | xargs -0 -P "$jobs" -I{} bash -c 'run_module "$@"' bash {} "$logs"
status=$?
ran=$(cat -- "$logs"/* | awk '/^Ran [0-9]+ tests? in / { sum += $2 } END { print sum + 0 }')
printf '%s tests, %s\n' "$ran" "$( ((status == 0)) && echo OK || echo FAILED)"
exit "$status"
