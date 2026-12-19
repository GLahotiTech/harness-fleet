# Shared helpers, only sourced: the project of a checkout (project_at sets project_top, common_dir and
# main, the primary checkout), its default branch, files read from a commit, and the vendor CLIs (where
# they are, how to install them, their login check). project_blob needs a fail function.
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

no_settings_ref='This project has Fleet settings, but no default branch to read them from (origin/HEAD, main or master). Create a branch named main, or run: git remote set-head origin <branch>'

# The default branch: origin/HEAD, else the local main, else master. Never the branch that is checked
# out. Prints the full ref and fails when there is none. Needs $main.
default_branch() {
    local ref
    if ref=$(git -C "$main" symbolic-ref -q refs/remotes/origin/HEAD) &&
       git -C "$main" rev-parse --verify --quiet "$ref^{commit}" >/dev/null; then
        printf '%s\n' "$ref"
        return 0
    fi
    for ref in refs/heads/main refs/heads/master; do
        if git -C "$main" rev-parse --verify --quiet "$ref^{commit}" >/dev/null; then
            printf '%s\n' "$ref"
            return 0
        fi
    done
    return 1
}

# project_blob <commit> <path> <label> <where>: read a project file from a commit, never from a work
# tree. Sets blob_found (0 when the path is absent there, which is no error) and blob, the text.
# Anything else odd stops the run: a link, a directory, or a large or binary file. Needs $main and fail.
project_blob() {
    local commit=$1 path=$2 label=$3 where=$4 part= segment listing meta mode_bits type size oid nul
    local -a segments
    blob_found=0 blob=
    IFS=/ read -r -a segments <<<"$path"
    for segment in "${segments[@]}"; do
        part+=${part:+/}$segment
        listing=$(git -C "$main" ls-tree -z --long "$commit" -- "$part" | tr '\0' '\n') ||
            fail "Could not read $part from $where"
        [[ -n $listing ]] || return 0
        meta=${listing%%$'\t'*}
        read -r mode_bits type oid size <<<"$meta"
        if [[ $part == "$path" ]]; then
            [[ $mode_bits == 100644 || $mode_bits == 100755 ]] ||
                fail "$label $path in $where must be a regular file (found mode $mode_bits)"
        else
            [[ $type == tree ]] || fail "$label: $part in $where is not a directory"
        fi
    done
    (( size <= 32768 )) || fail "$label $path in $where is larger than 32 KiB"
    nul=$(git -C "$main" cat-file blob "$oid" | tr -d -c '\0' | wc -c) ||
        fail "Could not read $path from $where"
    (( nul == 0 )) || fail "$label $path in $where contains a NUL byte"
    blob=$(git -C "$main" cat-file blob "$oid") || fail "Could not read $path from $where"
    blob_found=1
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

# The Claude account the runs use: CLAUDE_TOKEN_FILE, else ~/.claude/worker-oauth-token, else the login.
# Sets token_file and oauth_token (both empty without a token file). On a problem it sets
# token_problem and returns 1. Used by claude.sh and fleet quota, so both read the same account.
claude_token() {
    token_file= oauth_token= token_problem=
    if [[ -n "${CLAUDE_TOKEN_FILE+x}" ]]; then
        [[ -f "$CLAUDE_TOKEN_FILE" ]] || { token_problem="CLAUDE_TOKEN_FILE does not exist: $CLAUDE_TOKEN_FILE"; return 1; }
        token_file=$CLAUDE_TOKEN_FILE
    elif [[ -f "$HOME/.claude/worker-oauth-token" ]]; then
        token_file=$HOME/.claude/worker-oauth-token
    fi
    [[ -n "$token_file" ]] || return 0
    oauth_token=$(<"$token_file") || { token_problem="Cannot read the token file: $token_file"; return 1; }
    oauth_token=${oauth_token%"${oauth_token##*[![:space:]]}"}
    [[ -n "$oauth_token" ]] || { token_problem="Token file is empty: $token_file"; return 1; }
}

# How to ask each CLI whether it is logged in, shared by vendor_login.sh and fleet quota.
declare -gA status_args=([claude]='auth status' [codex]='login status' [agy]='login --status')

# check_status <binary> <cli>: print in, out or unknown. The output is discarded, since it can hold account
# details. FLEET_LOGIN_TIMEOUT (seconds) is for tests only.
# It waits for the check in the background, so that a trap in the caller (TERM) runs at once; the caller
# can stop it through status_child.
check_status() {
    local code=0
    # shellcheck disable=SC2086
    timeout -k 2 "${FLEET_LOGIN_TIMEOUT:-10}" "$1" ${status_args[$2]} </dev/null >/dev/null 2>&1 &
    status_child=$!
    wait "$status_child" || code=$?
    case "$code" in
        0) echo in ;;
        1) echo out ;;
        *) echo unknown ;;
    esac
}
