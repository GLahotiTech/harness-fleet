#!/usr/bin/env bash
# Install or remove the deny-only edit hooks in a project's primary checkout.
#
# Usage: install-hooks.sh [--remove] <primary checkout>
set -u -o pipefail

usage() {
    cat <<'TEXT'
Usage: install-hooks.sh [--remove] <primary checkout>

Install copies templates/hooks/portable-edit-guard.sh to .claude/hooks/ in the project and adds a
PreToolUse entry to .claude/settings.json, .codex/hooks.json and .agents/hooks.json. Other settings
keep their values and order. Nothing is written unless every check passed. Installing again
changes nothing, except that a guard that lost its execute bit gets it back.

--remove deletes those entries, then a PreToolUse list, key object or settings file that this
leaves empty, then the guard, then .claude/hooks, .claude, .codex and .agents if they are empty.
It refuses a guard that differs from the template, and an entry that was changed but still uses the
guard. Settings files with other content stay.
Removing when nothing is installed succeeds and changes nothing.

Refused with exit 2 and no change: a path that is not the primary checkout, a symlink or an
unexpected file type on the way to a file, a guard that differs, invalid JSON, more than one JSON
document, duplicate keys, text that is not UTF-8, NaN or Infinity, and a null or wrong type where
an object or list belongs.

Known limits:
  - Remove also deletes an equal entry that you added by hand.
  - Remove also deletes an empty {} settings file, or an empty list or object, that existed before
    installing, because nothing records it.
  - A failure while renaming or deleting can leave a partial result. Run the command again.
A project-wide record of what was installed belongs to `fleet uninstall`.
TEXT
}

die() {
    printf 'install-hooks.sh: %s\n' "$*" >&2
    exit 2
}

guard_rel=.claude/hooks/portable-edit-guard.sh
find_root='root=$(git rev-parse --show-toplevel 2>/dev/null) && [ -n "$root" ]'
files=(.claude/settings.json .codex/hooks.json .agents/hooks.json)
keys=(hooks hooks portable-edit-guard)
matchers=('^(Edit|Write|NotebookEdit)$' '^apply_patch$' '^(write_file|edit_file)$')
commands=(
    "\"\$CLAUDE_PROJECT_DIR/$guard_rel\" || exit 2"
    "$find_root && \"\$root/$guard_rel\" || exit 2"
    "$find_root && \"\$root/$guard_rel\" --agy || printf '%s\\n' '{\"decision\":\"deny\",\"reason\":\"Blocked: edit guard unavailable\"}'"
)
empty_dirs=(.claude/hooks .claude .codex .agents)

# Reads one settings document and prints the new document, "null" for a file that is now empty, or
# nothing for no change. $events is the number of values in the file as the stream parser sees it.
# jq keeps only the last of two equal keys, so a lower count in the parsed document means one.
program='
[inputs] as $docs
| if ($docs | length) != 1 then error("expected exactly one JSON document") else $docs[0] end
| if ([tostream | select(length == 2)] | length) != $events then error("duplicate JSON key") else . end
| if any(.. | numbers; isnan or isinfinite) then error("a number that jq cannot keep") else . end
| if type != "object" then error("expected a JSON object") else . end
| (if has($key) then .[$key] else {} end) as $hooks
| if ($hooks | type) != "object" then error("expected \($key) to be an object")
  elif ($hooks | has("PreToolUse")) and ($hooks.PreToolUse | type) != "array"
  then error("expected PreToolUse to be a list")
  else . end
| {matcher: $matcher, hooks: [{type: "command", command: $command}]} as $entry
| ((.[$key].PreToolUse // []) | any(.[]; . == $entry)) as $present
| if $remove then
    if $present | not then empty
    else
      .[$key].PreToolUse |= map(select(. != $entry))
      | if (.[$key].PreToolUse | length) == 0 then del(.[$key].PreToolUse) else . end
      | if (.[$key] | length) == 0 then del(.[$key]) else . end
      | if length == 0 then null else . end
    end
  elif $present then empty
  else .[$key] = ((.[$key] // {}) | .PreToolUse = ((.PreToolUse // []) + [$entry]))
  end'

remove=0
repo_arg=
while (($#)); do
    case $1 in
        -h | --help) usage; exit 0 ;;
        --remove) remove=1 ;;
        --) shift; break ;;
        -*) die "unknown option: $1" ;;
        *) [[ -z "$repo_arg" ]] || die "pass one project path"; repo_arg=$1 ;;
    esac
    shift
done
if (($#)); then
    (($# == 1)) && [[ -z "$repo_arg" ]] || die "pass one project path"
    repo_arg=$1
fi
[[ -n "$repo_arg" ]] || die "pass the primary checkout path"

scratch=
staged=()
made_dirs=()

cleanup() {
    local item i
    for item in ${staged[@]+"${staged[@]}"}; do rm -f -- "$item"; done
    for ((i = ${#made_dirs[@]} - 1; i >= 0; i--)); do rmdir -- "${made_dirs[i]}" 2>/dev/null; done
    [[ -z "$scratch" ]] || rm -rf -- "$scratch"
}
interrupted() {
    trap '' INT TERM HUP
    exit "$1"
}
trap cleanup EXIT
trap 'interrupted 130' INT
trap 'interrupted 143' TERM
trap 'interrupted 129' HUP

# An old jq rounds large numbers, which would change a user's settings.
[[ $(jq -nc '[12345678901234567891]' 2>/dev/null) == '[12345678901234567891]' ]] || die "jq 1.8.1 or newer is required"

scratch=$(mktemp -d) || die "no temporary directory"
printf '{}' >"$scratch/empty.json" || die "cannot write to $scratch"

repo=$(cd -P -- "$repo_arg" 2>/dev/null && pwd -P) || die "not a directory: $repo_arg"
top=$(env -u GIT_DIR -u GIT_WORK_TREE -u GIT_COMMON_DIR git -C "$repo" rev-parse --show-toplevel 2>/dev/null)
if [[ "$top" != "$repo" || ! -d "$repo/.git" || -L "$repo/.git" ]]; then
    die "pass the primary checkout path"
fi

self=${BASH_SOURCE[0]}
[[ "$self" == */* ]] || self=./$self
here=$(cd -P -- "${self%/*}" && pwd -P) || die "cannot find the script directory"
template=$here/../templates/hooks/portable-edit-guard.sh
[[ -f "$template" && -r "$template" ]] || die "missing template: $template"

check_path() {
    local path=$repo/$1
    while [[ "$path" != "$repo" ]]; do
        [[ ! -L "$path" ]] || die "refusing symlink: $path"
        if [[ -e "$path" ]]; then
            if [[ "$path" == "$repo/$1" ]]; then
                [[ -f "$path" ]] || die "unexpected file type: $path"
            else
                [[ -d "$path" ]] || die "unexpected file type: $path"
            fi
        fi
        path=${path%/*}
    done
}

# Create the missing directories above a file and remember them for the cleanup.
make_parents() {
    local dir=${1%/*} missing=()
    while [[ ! -d "$dir" ]]; do
        missing+=("$dir")
        dir=${dir%/*}
    done
    local i
    for ((i = ${#missing[@]} - 1; i >= 0; i--)); do
        mkdir -- "${missing[i]}" || die "cannot create ${missing[i]}"
        made_dirs+=("${missing[i]}")
    done
}

# Stage a file beside its target with its final mode. The kind is "file" (copy) or "text".
stage_names=()
stage_targets=()
stage_file() {
    local target=$1 mode=$2 kind=$3 data=$4 tmp
    make_parents "$target"
    tmp=$(mktemp "${target%/*}/.${target##*/}.XXXXXX") || die "cannot stage $target"
    staged+=("$tmp")
    if [[ "$kind" == file ]]; then
        cp -- "$data" "$tmp" || die "cannot stage $target"
    else
        printf '%s\n' "$data" >"$tmp" || die "cannot stage $target"
    fi
    chmod -- "$mode" "$tmp" || die "cannot stage $target"
    stage_names+=("$tmp")
    stage_targets+=("$target")
}

delete_targets=()
repair_guard=
guard=$repo/$guard_rel
check_path "$guard_rel"
guard_exists=0
if [[ -e "$guard" ]]; then
    guard_exists=1
    cmp -s -- "$template" "$guard" || die "existing guard differs: $guard"
fi

if ((!remove)); then
    if ((!guard_exists)); then
        stage_file "$guard" 755 file "$template"
    elif [[ ! -x "$guard" ]]; then
        repair_guard=$guard
    fi
fi

for i in "${!files[@]}"; do
    check_path "${files[i]}"
    path=$repo/${files[i]}
    src=$scratch/empty.json
    mode=644
    if [[ -e "$path" ]]; then
        src=$path
        mode=$(stat -c %a -- "$path") || die "cannot read the mode of $path"
    elif ((remove)); then
        continue
    fi
    # jq replaces bytes that are not UTF-8 with U+FFFD, which would change a setting.
    jq -R -s -e 'contains("\ufffd") | not' -- "$src" >/dev/null 2>&1 || die "$path: expected UTF-8 text"
    events=$(jq -n --stream '[inputs | select(length == 2)] | length' -- "$src" 2>"$scratch/err") ||
        die "$path: $(head -n 1 "$scratch/err")"
    out=$(jq -n --argjson events "$events" --argjson remove "$( ((remove)) && echo true || echo false)" \
        --arg key "${keys[i]}" --arg matcher "${matchers[i]}" --arg command "${commands[i]}" \
        "$program" -- "$src" 2>"$scratch/err") || die "$path: $(head -n 1 "$scratch/err")"
    # An entry that was changed after installing is not removed. It would call a missing guard.
    if ((remove && guard_exists)); then
        after=$src
        if [[ -n "$out" ]]; then
            after=$scratch/after.json
            printf '%s\n' "$out" >"$after" || die "cannot write to $scratch"
        fi
        uses=$(jq --arg key "${keys[i]}" 'any(.[$key]? | .. | objects | .command? | strings;
            contains("portable-edit-guard.sh"))' -- "$after" 2>"$scratch/err") ||
            die "$path: $(head -n 1 "$scratch/err")"
        [[ "$uses" == false ]] || die "$path has a changed entry that uses the guard: remove it by hand first"
    fi
    if [[ -z "$out" ]]; then
        continue
    elif [[ "$out" == null ]]; then
        delete_targets+=("$path")
    else
        stage_file "$path" "$mode" text "$out"
    fi
done

changed=0
if ((remove)); then
    for ((i = 0; i < ${#stage_names[@]}; i++)); do
        mv -f -- "${stage_names[i]}" "${stage_targets[i]}" || die "cannot write ${stage_targets[i]}"
        changed=1
    done
    ((!guard_exists)) || delete_targets+=("$guard")
    for item in ${delete_targets[@]+"${delete_targets[@]}"}; do
        rm -f -- "$item" || die "cannot delete $item"
        changed=1
    done
    if ((changed)); then
        for item in "${empty_dirs[@]}"; do
            [[ -d "$repo/$item" && ! -L "$repo/$item" ]] && rmdir -- "$repo/$item" 2>/dev/null
        done
    fi
else
    for ((i = 0; i < ${#stage_names[@]}; i++)); do
        mv -f -- "${stage_names[i]}" "${stage_targets[i]}" || die "cannot write ${stage_targets[i]}"
    done
    [[ -z "$repair_guard" ]] || chmod 755 -- "$repair_guard" || die "cannot make the guard executable"
fi
exit 0
