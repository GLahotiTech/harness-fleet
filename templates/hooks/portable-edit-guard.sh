#!/usr/bin/env bash
# Edit guard: a PreToolUse hook that runs before a CLI edits a file and refuses edits that would
# land in the wrong place. Needs Bash 5.2+, jq 1.8.1+, Git and realpath (GNU or uutils).
#
# It refuses an edit when the target:
#   - is in the primary checkout (the directory that holds the main .git). Task edits belong in a
#     linked worktree under <primary checkout>/.trees/, so the maintainer's checkout stays untouched.
#   - looks like a secret: *.env, .env.*, *.key, *.pem, or any path through a secrets/ or
#     credentials/ directory. This applies inside worktrees too.
# One exception: Markdown notes (*.md) directly in <primary checkout>/.trees/ or anywhere under
# .trees/briefs/ are allowed, if no symlink is on the path and Git ignores them.
# Both the path as written and the path a symlink resolves to are checked, so a link inside a
# worktree cannot be used to write into the primary checkout or a secret file.
#
# It covers only direct-edit tools, because the CLI sends it the target path:
#   Claude Code: Edit, Write, NotebookEdit       Codex: apply_patch (every file in the patch)
#   Antigravity (agy): write_file, edit_file     (pass --agy; it answers in agy's JSON format)
# It cannot see writes made by shell commands or scripts; those use the CLI's own permissions.
#
# Allow: exit 0 with no output (with --agy: prints {}). Refuse: one "Blocked: <reason>" line on
# stderr and exit 2 (with --agy: a {"decision":"deny",...} reply and exit 0). Anything unexpected
# also refuses: a malformed payload, an unknown tool or argument, a failed tool, a target with a
# control character, a target starting with ~, or a path under /proc or /dev/fd.
# Reasons are fixed sentences without the path.
# jq reads the payload. It accepts some malformed values, such as 01 or text that is not UTF-8. In a
# target such text is refused; in other fields it is ignored, because only the targets decide.
#
# Installed into a project by `fleet init`, which copies this file unchanged to .fleet/hooks/ and
# registers it in .claude/settings.json, .codex/hooks.json and .agents/hooks.json. It must sit two
# directories below the checkout root.
set -u
export LC_ALL=C
unset GIT_DIR GIT_COMMON_DIR GIT_WORK_TREE GIT_INDEX_FILE
# Only the one answer line may reach stderr.
exec {report}>&2 2>/dev/null

agy=0
for arg in "$@"; do
    [[ "$arg" == --agy ]] && agy=1
done
decided=0

refuse() {
    decided=1
    if ((agy)); then
        printf '{"decision":"deny","reason":"Blocked: %s"}\n' "$1"
        exit 0
    fi
    printf 'Blocked: %s\n' "$1" >&"$report"
    exit 2
}

allow() {
    decided=1
    ((agy)) && printf '{}\n'
    exit 0
}

# A shell that dies by itself must not look like an allowed (or non-blocking) edit.
trap '((decided)) || refuse "the hook failed"' EXIT

if (($# > 1)) || { (($# == 1)) && [[ "$1" != --agy ]]; }; then
    refuse "unexpected hook arguments"
fi

read -r -d '' program <<'JQ'
def bad: test("[\\x00-\\x1f\\x7f\\x{80}-\\x{9f}\\x{fffd}]");
def text: if type == "string" and test("\\S") and (bad | not) then . else error("text") end;
def squeeze: gsub("^\\s+|\\s+$"; "");
def inner_spaces: if gsub(" "; "") | test("\\s") then error("path") else . end;

# Every file an apply_patch block adds, updates, deletes, or moves to. A line that does not fit
# raises an error, so a malformed patch is refused instead of skipped.
def patch_paths:
  if type != "string" then error("patch") else . end
  | squeeze | gsub("\r\n"; "\n") | split("\n") as $l
  | if ($l | length) < 3 or $l[0] != "*** Begin Patch" or $l[-1] != "*** End Patch"
    then error("patch") else . end
  | reduce $l[1:-1][] as $line ({op: null, start: false, paths: []};
      ($line | squeeze) as $t
      | ([$t | capture("^\\*\\*\\* (?<op>Add File|Update File|Delete File): (?<path>.+)$")]
         | first // null) as $h
      | if $h != null then
          .op = $h.op | .start = true | .paths += [$h.path | squeeze | inner_spaces]
        elif .op == "Update File" then
          if .start and ($t | startswith("*** Move to: ")) then
            .paths += [$t | ltrimstr("*** Move to: ") | squeeze | inner_spaces] | .start = false
          elif ($line | startswith(" ") or startswith("+") or startswith("-") or startswith("@@ "))
               or $line == "@@" or $line == "*** End of File" or $line == "" then
            .start = false
          else error("patch") end
        elif .op == "Add File" and ($line | startswith("+")) then .start = false
        else error("patch") end)
  | .paths[];

[inputs]
| if length == 1 and (.[0] | type) == "object" then .[0] else error("payload") end
| (.cwd | text | if startswith("/") then . else error("cwd") end) as $cwd
| (if $agy == 1 then
     (.toolCall | if type == "object" then . else error("tool") end)
     | if (.name == "write_file" or .name == "edit_file") and (.args | type) == "object"
       then [.args.Path] else error("tool") end
   else
     (.tool_input | if type == "object" then . else error("tool") end) as $in
     | .tool_name as $tool
     | if $tool == "Edit" or $tool == "Write" then [$in.file_path]
       elif $tool == "NotebookEdit" then [$in.notebook_path]
       elif $tool == "apply_patch" then [$in.command | patch_paths]
       else error("tool") end
   end) as $targets
| if ($targets | length) == 0 then error("targets") else . end
| $cwd, ($targets[] | text | if startswith("~") then error("tilde") else . end)
JQ

payload=$(jq -r -n --argjson agy "$agy" "$program") || refuse "not a valid edit request"
mapfile -t lines <<<"$payload"
((${#lines[@]} >= 2)) || refuse "not a valid edit request"
cwd=${lines[0]}
targets=("${lines[@]:1}")

# resolve <lex|phys|strict> <path>...: set resolved[] to realpath's answer for each path.
# The output is read up to the NUL, so a trailing newline in a name is kept, and the exit status
# of realpath comes back as the last record.
resolved=()
resolve() {
    local mode=$1 count=$(($# - 1)) flags record
    local -a records
    case "$mode" in
        lex) flags=(-m -s) ;;
        phys) flags=(-m) ;;
        *) flags=(-e) ;;
    esac
    shift
    mapfile -d '' -t records < <(realpath -z "${flags[@]}" -- "$@"; printf '%s\0' "$?")
    ((${#records[@]} == count + 1)) && [[ "${records[count]}" == 0 ]] || return 1
    resolved=("${records[@]:0:count}")
    for record in "${resolved[@]}"; do
        [[ "$record" == /* && "$record" != *[[:cntrl:]]* ]] || return 1
    done
}

lexists() { [[ -e "$1" || -L "$1" ]]; }

# Locate the primary checkout from this script's own repository, not from the cwd.
resolve phys "$0" || refuse "could not locate the primary checkout"
self=${resolved[0]}
common=$(git -C "${self%/*}" rev-parse --path-format=absolute --git-common-dir) \
    || refuse "could not locate the primary checkout"
resolve strict "$common" || refuse "could not locate the primary checkout"
common=${resolved[0]}
home=${self%/*/*/*}
if [[ "$common" != "$home/.git" ]]; then
    # A copy of this script in a worktree resolves to that checkout, but Git reports the shared
    # directory in the primary checkout.
    [[ "${home%/*}" == */.trees && "$common" == "${home%/*/*}/.git" ]] \
        || refuse "could not locate the primary checkout"
fi
root=${common%/.git}
[[ -n "$root" && "$common" == "$root/.git" ]] || refuse "could not locate the primary checkout"

declare -A worktrees_ok=()

# check_path <absolute normalized path>: refuse unless this path is fine to edit.
check_path() {
    local p=$1 name=${1##*/} rel part cur i n trees wt gitfile out
    local -a parts two

    if [[ "$p" == /proc || "$p" == /proc/* || "$p" == /dev/fd || "$p" == /dev/fd/* ]]; then
        refuse "the target is under /proc or /dev/fd"
    fi
    case "$name" in
        .env* | secrets* | credentials* | id_rsa* | id_ed25519* | .npmrc | .pypirc \
            | *.env | *.key | *.pem | *.p12 | *.pfx) refuse "the target is a secret path" ;;
    esac
    IFS=/ read -ra parts <<<"$p"
    for part in "${parts[@]}"; do
        case "$part" in
            secrets* | credentials*) refuse "the target is a secret path" ;;
        esac
    done
    [[ "$p" == "$root" || "$p" == "$root/"* ]] || return 0

    rel=${p#"$root"}
    rel=${rel#/}
    parts=()
    [[ -z "$rel" ]] || IFS=/ read -ra parts <<<"$rel"
    n=${#parts[@]}
    if [[ "${parts[0]-}" == .trees ]] && { ((n == 2)) || { ((n >= 3)) && [[ "${parts[1]}" == briefs ]]; }; }; then
        # A note, unless .trees/briefs is a worktree: then it is validated like any other.
        if ((n >= 3)) && lexists "$root/.trees/briefs/.git"; then
            :
        else
            [[ "$name" == *.md ]] || refuse "the target is not a Markdown note in .trees/"
            cur=$root/.trees
            i=1
            while :; do
                [[ ! -L "$cur" ]] || refuse "a symlink is on the path of the note"
                # A repository nested below briefs/ has its own ignore rules and tracked files.
                if [[ "$cur" != "$p" ]] && lexists "$cur/.git"; then
                    refuse "the note is in a Git repository"
                fi
                ((i < n)) || break
                cur=$cur/${parts[i]}
                ((i++))
            done
            # Without --no-index, a tracked file counts as not ignored, so a tracked note is refused.
            # Git reads the name as a pathspec, so a note name with a wildcard is refused.
            [[ "$rel" != *[\*\?\[\\]* ]] || refuse "the note name has a wildcard"
            git -C "$root" check-ignore -q -- "$rel" \
                || refuse "the note is not ignored by Git"
            return 0
        fi
    fi
    if ((n < 3)) || [[ "${parts[0]}" != .trees ]]; then
        refuse "the target is in the primary checkout. Edit in a linked worktree"
    fi
    trees=$root/.trees
    wt=$trees/${parts[1]}
    gitfile=$wt/.git
    if [[ -L "$trees" || -L "$wt" || -L "$gitfile" || ! -f "$gitfile" ]]; then
        refuse "the target is not in a linked worktree"
    fi
    [[ -z "${worktrees_ok[$wt]-}" ]] || return 0
    out=$(git -C "$wt" rev-parse --path-format=absolute --show-toplevel --git-common-dir) \
        || refuse "the target is not in a linked worktree"
    mapfile -t two <<<"$out"
    ((${#two[@]} == 2)) || refuse "the target is not in a linked worktree"
    resolve phys "${two[0]}" "${two[1]}" || refuse "the target is not in a linked worktree"
    [[ "${resolved[0]}" == "$wt" && "${resolved[1]}" == "$root/.git" ]] \
        || refuse "the target belongs to a different repository"
    worktrees_ok[$wt]=1
}

# Check each target as written and as resolved (symlinks followed); both must pass.
full=()
for target in "${targets[@]}"; do
    if [[ "$target" == /* ]]; then
        full+=("$target")
    else
        full+=("$cwd/$target")
    fi
done
resolve lex "${full[@]}" || refuse "could not resolve the target"
written=("${resolved[@]}")
resolve phys "${full[@]}" || refuse "could not resolve the target"
followed=("${resolved[@]}")
for i in "${!full[@]}"; do
    check_path "${written[i]}"
    [[ "${followed[i]}" == "${written[i]}" ]] || check_path "${followed[i]}"
done
allow
