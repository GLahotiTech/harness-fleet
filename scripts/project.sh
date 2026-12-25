# Shared helpers, only sourced: the project of a checkout (project_at sets project_top, common_dir and
# main, the primary checkout), its default branch, files read from a commit, and the vendor CLIs (where
# they are, how to install them, their login check). project_blob needs a fail function.
# Percent that a quota window must have left for a run to start (worker_box.sh) or be ranked (quota.sh).
quota_minimum=3.5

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

# How to install each vendor CLI. doctor.sh prints these; vendor_login.sh also runs one after a yes.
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

# The name people know each CLI by, and how to log in to it.
declare -gA cli_name=([claude]='Claude Code' [codex]='Codex' [agy]='Antigravity')
declare -gA login_args=([claude]='auth login' [codex]='login' [agy]='login')

# How to ask each CLI whether it is logged in, shared by cli_state and fleet quota.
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

# agy_sandbox: does this command run in Antigravity's own terminal sandbox? It hides the logins, cuts off the
# network and allows no sandbox inside it, so nothing of Fleet that needs a CLI works there. Its system call
# filter answers "Function not implemented"; a computer or container without user namespaces says something else.
agy_sandbox() {
    local problem
    [[ -n ${ANTIGRAVITY_AGENT-} && ! -e $HOME/.gemini/antigravity-cli/antigravity-oauth-token ]] || return 1
    problem=$(LC_ALL=C bwrap --ro-bind / / true 2>&1 >/dev/null) && return 1
    [[ $problem == *'Function not implemented'* ]]
}
agy_sandbox_text="Antigravity's terminal sandbox hides the logins and the network from Fleet. Run the same command outside it (an agent sets BypassSandbox on the command)"

# Is there a login that the launcher of <cli> can copy? For claude, claude_token must have run.
worker_login() {
    case $1 in
        claude) [[ -n $oauth_token || -f $HOME/.claude/.credentials.json ]] ;;
        codex)
            [[ -f $HOME/.codex/auth.json ]] || return 1
            ! command -v jq >/dev/null ||
                jq -e '.tokens.access_token | type == "string"' "$HOME/.codex/auth.json" >/dev/null 2>&1
            ;;
        agy) [[ -f $HOME/.gemini/antigravity-cli/antigravity-oauth-token ]] ;;
    esac
}

# cli_state <cli>: print three lines: the state, the binary and the problem, if any. The states are
# missing, unusable (the problem says why), out (logged out), unknown (the check failed) and in (logged in).
# A login that the launchers cannot copy, such as an API key, counts as logged out and has a problem.
# "in" does not promise a run: the Codex launcher also refuses a login that expires too soon.
cli_state() {
    local cli=$1 variable=${1^^}_BIN binary= problem= state
    if ! binary=$(worker_binary "$cli" "${!variable:-}" 2>/dev/null); then
        state=missing
        if [[ -n ${!variable:-} ]]; then
            state=unusable
            problem="$variable is set to ${!variable}, which is not an executable file. Correct or unset it."
        fi
    elif [[ $cli == codex && ! ( ${binary%/*} == */bin && -f ${binary%/*}/codex-exec-server && -x ${binary%/*}/codex-exec-server ) ]]; then
        state=unusable
        problem="$binary has no codex-exec-server beside it in a bin directory, so it is not the standalone Codex. Remove it or set CODEX_BIN to the standalone one, which this installs: ${install_command[codex]}"
    elif [[ $cli == claude ]] && ! claude_token; then
        state=unusable
        problem=$token_problem
    else
        # In a subshell, so that the worker token does not stay in the environment.
        state=$(
            [[ $cli != claude || -z $oauth_token ]] || export CLAUDE_CODE_OAUTH_TOKEN=$oauth_token
            check_status "$binary" "$cli"
        )
        if [[ $state == in ]] && ! worker_login "$cli"; then
            state=out
            problem="It has a login, but not one that Fleet's workers can use. Log in with a subscription: $cli ${login_args[$cli]}"
        fi
    fi
    printf '%s\n' "$state" "$binary" "$problem"
}

# cli_states <cli>...: run cli_state for all of them at the same time. Fills cli_is, cli_path and cli_problem.
cli_states() {
    local cli fd
    local -A fds=()
    declare -gA cli_is cli_path cli_problem
    for cli; do
        exec {fd}< <(cli_state "$cli")
        fds[$cli]=$fd
    done
    for cli; do
        fd=${fds[$cli]}
        { IFS= read -r "cli_is[$cli]" && IFS= read -r "cli_path[$cli]" && IFS= read -r "cli_problem[$cli]"; } <&"$fd" ||
            cli_is[$cli]=unknown
        exec {fd}<&-
    done
}
