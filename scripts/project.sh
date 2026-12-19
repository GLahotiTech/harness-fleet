# Resolve the primary checkout from a target repository, independently of the toolkit.
unset GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE GIT_INDEX_FILE

project_at() {
    local requested=$1 first
    project_top=$(git -C "$requested" rev-parse --show-toplevel 2>/dev/null) || return 1
    common_dir=$(git -C "$project_top" rev-parse --path-format=absolute --git-common-dir) || return 1
    common_dir=$(realpath -e -- "$common_dir") || return 1
    project_top=$(realpath -e -- "$project_top") || return 1
    IFS= read -r -d '' first < <(git -C "$project_top" worktree list --porcelain -z) || return 1
    [[ "$first" == 'worktree '* ]] || return 1
    main=$(realpath -e -- "${first#worktree }") || return 1
    [[ -d "$main/.git" && ! -L "$main/.git" && "$main/.git" == "$common_dir" ]]
}

project_base() {
    # A remote default branch is useful when the primary checkout has local commits.
    local remote
    if remote=$(git -C "$main" symbolic-ref -q refs/remotes/origin/HEAD) &&
       git -C "$main" rev-parse --verify --quiet "$remote^{commit}" >/dev/null; then
        printf '%s\n' "$remote"
    else
        printf '%s\n' HEAD
    fi
}

worker_binary() {
    local tool=$1 override=$2 candidate
    if [[ -n "$override" ]]; then
        candidate=$override
    else
        candidate=$(type -P "$tool") || candidate="$HOME/.local/bin/$tool"
    fi
    candidate=$(realpath -e -- "$candidate") || return 1
    [[ -f "$candidate" && -x "$candidate" ]] || return 1
    printf '%s\n' "$candidate"
}

# version_at_least <version> <minimum>: compare dotted numeric versions, e.g. 5.3.3 and 5.2.
version_at_least() {
    local -a have need
    local i
    [[ "$1" =~ ^[0-9]+(\.[0-9]+)*$ && "$2" =~ ^[0-9]+(\.[0-9]+)*$ ]] || return 1
    IFS=. read -r -a have <<<"$1"
    IFS=. read -r -a need <<<"$2"
    for i in "${!need[@]}"; do
        ((10#${have[i]:-0} > 10#${need[i]})) && return 0
        ((10#${have[i]:-0} < 10#${need[i]})) && return 1
    done
    return 0
}

# How to install each vendor CLI. doctor.sh and vendor_login.sh both print these.
declare -gA install_command=(
    [claude]='curl -fsSL https://claude.ai/install.sh | bash'
    [codex]='curl -fsSL https://chatgpt.com/codex/install.sh | sh'
    [agy]='curl -fsSL https://antigravity.google/cli/install.sh | bash'
)
