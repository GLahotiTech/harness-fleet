#!/usr/bin/env bash
# Create the worktree .trees/<name> on a new branch task/<name> and print its path.
# Usage: worktree.sh <primary-checkout> <name> [base] (fleet tree new <name> [base])
set -euo pipefail
script=$(realpath -e -- "${BASH_SOURCE[0]}")
source "${script%/*}/project.sh"
source "${script%/*}/config.sh"

fail() { printf 'worktree.sh: %s\n' "$*" >&2; exit 2; }
[[ $# == 2 || $# == 3 ]] || fail 'Usage: worktree.sh <primary-checkout> <name> [base]'
target=$(realpath -e -- "$1") || fail "Unknown checkout: $1"
project_at "$target" && [[ "$target" == "$main" ]] || fail 'Pass the primary checkout path.'
name=$2
[[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] &&
    git check-ref-format "refs/heads/task/$name" || fail "Invalid task name: $name"
[[ "$name" != briefs ]] || fail "Invalid task name: $name (reserved for briefs in .trees/briefs)"
if [[ -n ${3-} ]]; then
    base=$3
else
    config_load "$main"
    base=${cfg_base:-$(project_base)}
fi
commit=$(git -C "$main" rev-parse --verify --quiet --end-of-options "$base^{commit}") ||
    fail "Unknown base: $base"
[[ ! -L "$main/.trees" ]] || fail '.trees must be a real directory.'
[[ -z "$(git -C "$main" ls-files -- .trees)" ]] || fail '.trees contains tracked files.'
worktree=$main/.trees/$name
[[ ! -e "$worktree" && ! -L "$worktree" ]] || fail "Path already exists: $worktree"
if git -C "$main" show-ref --verify --quiet "refs/heads/task/$name"; then
    fail "Branch already exists: task/$name"
fi

if ! git -C "$main" check-ignore -q -- ".trees/$name/"; then
    exclude=$common_dir/info/exclude
    [[ ! -L "$common_dir/info" && ! -L "$exclude" ]] || fail 'Refusing a symlinked Git exclude file.'
    mkdir -p -- "$common_dir/info"
    printf '\n/.trees/\n' >>"$exclude"
    git -C "$main" check-ignore -q -- ".trees/$name/" || fail 'Add /.trees/ to the project ignore rules.'
fi
git -C "$main" worktree add -q -b "task/$name" "$worktree" "$commit"
printf '%s\n' "$worktree"
