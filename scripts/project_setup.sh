#!/usr/bin/env bash
# Set up the Git checkout <dir> for Fleet (init), move it to this engine's templates (update) or take Fleet
# out of it again (uninstall).
# Usage: project_setup.sh <init|update|uninstall> <dir> [--diff]
# init lists the new files and shows a diff only of the files that were there; --diff shows all contents.
# Nothing is committed. Everything this script writes or deletes is in the fixed lists below; the record
# .fleet/installed.json (repository content, not trusted) cannot name anything else. At worst a forged hash
# makes an edit to one of those Fleet files or to the marked block count as unedited.
# Order: lock, check, stage whole files in .fleet/.tmp, write the record, then one `mv` per file, so a run
# that is killed leaves whole files and can be repeated or removed. update records additions first in the
# same way, and the new baselines of replaced files last.
set -euo pipefail

script=$(realpath -e -- "${BASH_SOURCE[0]}")
engine=${script%/*/*}
tpl=$engine/templates/project
version=${FLEET_VERSION:-unknown}

GUARD=.fleet/hooks/portable-edit-guard.sh
FILES=(.fleet/skills/fleet/SKILL.md .fleet/prompts/review.md .fleet/prompts/adversarial.md .fleet/prompts/critique.md .fleet/tiers .fleet/config .fleet/VERSION
    "$GUARD" .codex/rules/fleet-command.rules)
LINKS=(.claude/skills/fleet .agents/skills/fleet)
LINK_TARGET=../../.fleet/skills/fleet
DIRS=(.fleet .fleet/skills .fleet/skills/fleet .fleet/prompts .fleet/hooks .claude .claude/skills .agents .agents/skills
    .codex .codex/rules)
NAMES=(CLAUDE.md AGENTS.md)
RECORD=.fleet/installed.json
EMPTY_SHA=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  # of a file without content
STAGE=.fleet/.tmp

# Settings files that get the edit guard (and for Claude Code the allow entries). Each has the key that
# holds PreToolUse, the matcher of the guard entry and the command that runs the guard.
find_root='root=$(git rev-parse --show-toplevel 2>/dev/null) && [ -n "$root" ]'
SETTINGS=(.claude/settings.json .codex/hooks.json .agents/hooks.json)
SET_KEY=(hooks hooks portable-edit-guard)
SET_MATCHER=('^(Edit|Write|NotebookEdit)$' '^apply_patch$' '^(write_file|edit_file)$')
# Removal finds our entries by these exact values: a release that changes one must also know the old one.
SET_COMMAND=(
    "\"\$CLAUDE_PROJECT_DIR/$GUARD\" || exit 2"
    "$find_root && \"\$root/$GUARD\" || exit 2"
    "$find_root && \"\$root/$GUARD\" --agy || printf '%s\\n' '{\"decision\":\"deny\",\"reason\":\"Blocked: edit guard unavailable\"}'"
)
# Containers a settings file can have that init may have created, outermost first.
SET_CONTAINERS=(file hooks portable-edit-guard PreToolUse permissions permissions.allow)
# Commands an agent may run without asking. init, update and uninstall are not among them.
ALLOWED=(task review attack critique tree doctor version models quota handoff)

fail() { printf 'fleet: %s\n' "$*" >&2; exit 2; }

# What the record says init created. Keys are paths from the lists above and nothing else.
declare -A rec_set=() set_doc=()
declare -A rec_file=() rec_link=() rec_dir=() rec_ilink=() rec_bcreated=() rec_bnl=() rec_bsha=()
have_record=0
put_kind=() put_rel=() put_arg=()
kept=() removed=()
ALLOW_ENTRIES=()
added_allow=0
for c in "${ALLOWED[@]}"; do ALLOW_ENTRIES+=("Bash(fleet $c *)"); done

# Sets tpl_file to the template of <path>. VERSION has none.
template_file() {
    case $1 in
        .fleet/skills/fleet/SKILL.md) tpl_file=$tpl/SKILL.md ;;
        "$GUARD") tpl_file=$engine/templates/hooks/portable-edit-guard.sh ;;
        *) tpl_file=$tpl/${1##*/} ;;
    esac
}

template() {
    local tpl_file
    if [[ $1 == .fleet/VERSION ]]; then printf '%s\n' "$version"; return; fi
    template_file "$1"
    cat -- "$tpl_file"
}

same_as_template() {
    local tpl_file
    if [[ $1 == .fleet/VERSION ]]; then template "$1" | cmp -s - "$1"; return; fi
    template_file "$1"
    cmp -s -- "$tpl_file" "$1"
}

# False when this engine no longer ships the template of <path>.
template_exists() {
    local tpl_file
    [[ $1 != .fleet/VERSION ]] || return 0
    template_file "$1"
    [[ -f $tpl_file ]]
}

# Fills tpl_sha with the hash of every template this engine ships, with one sha256sum for all files.
declare -A tpl_sha=()
load_template_shas() {
    local rel tpl_file sum i=0 rels=() paths=()
    for rel in "${FILES[@]}"; do
        [[ $rel != .fleet/VERSION ]] && template_exists "$rel" || continue
        template_file "$rel"
        rels+=("$rel") paths+=("$tpl_file")
    done
    while IFS= read -r -d '' sum; do
        tpl_sha[${rels[i++]}]=${sum%% *}
    done < <(sha256sum --zero -- "${paths[@]}")
    (( i == ${#rels[@]} )) || fail 'Could not read the templates'
    sum=$(template .fleet/VERSION | sha256sum)
    tpl_sha[.fleet/VERSION]=${sum%% *}
}

file_sha() { local sum; sum=$(sha256sum -- "$1"); printf '%s\n' "${sum%% *}"; }

other_name() { if [[ $1 == CLAUDE.md ]]; then echo AGENTS.md; else echo CLAUDE.md; fi; }

# True when no component above $1 is a symbolic link or a file.
safe_parents() {
    local p=$1
    while [[ $p == */* ]]; do
        p=${p%/*}
        [[ ! -L $p ]] || return 1
        [[ ! -e $p || -d $p ]] || return 1
    done
}

# The staging directory must be new: a repository could hold a link with its name.
fresh_stage() { rm -rf -- "$STAGE"; mkdir -p -- "$STAGE"; }

fleet_blank() { [[ -d .fleet && ! -L .fleet && $(ls -A .fleet) == @(|.tmp) ]]; }

# Only for the constants in this script: they hold nothing that JSON must escape.
json_list() {
    local x out=
    for x; do out+=",\"$x\""; done
    printf '[%s]\n' "${out:1}"
}

# The containers of a settings file that init can create (see SET_CONTAINERS).
set_containers() {
    local c
    for c in "${SET_CONTAINERS[@]}"; do
        case $c in
            hooks | portable-edit-guard) [[ $c == "${SET_KEY[$1]}" ]] || continue ;;
            permissions | permissions.allow) (( $1 == 0 )) || continue ;;
        esac
        printf '%s\n' "$c"
    done
}

settings_map() {
    local i out= containers
    for i in "${!SETTINGS[@]}"; do
        mapfile -t containers < <(set_containers "$i")
        out+=",\"${SETTINGS[i]}\":$(json_list "${containers[@]}")"
    done
    printf '{%s}\n' "${out:1}"
}

# json_problem <file>: checks that jq can read and write the file without changing a value. On success
# it sets jevents, the number of values in the file as the stream parser sees it; jq keeps only the last
# of two equal keys, so a lower count in the parsed document means a duplicate key. On failure it sets
# jmsg. jq replaces bytes that are not UTF-8 with U+FFFD, which would change a setting.
json_problem() {
    jq -R -s -e 'contains("\ufffd") | not' -- "$1" >/dev/null 2>&1 || { jmsg='expected UTF-8 text'; return 1; }
    jevents=$(jq -n --stream '[inputs | select(length == 2)] | length' -- "$1" 2>&1) || { jmsg=${jevents%%$'\n'*}; return 1; }
}

# The checks both programs start with. jq writes "<skipped: too deep>" for values nested more than 256 levels
# and still succeeds, so refuse those before anything is written.
JSON_CHECKS='
{matcher: $matcher, hooks: [{type: "command", command: $command}]} as $entry
| [inputs] as $docs
| (if $absent then [{}] else $docs end) as $docs
| if ($docs | length) != 1 then error("expected exactly one JSON document") else $docs[0] end
| if ([tostream | select(length == 2)] | length) != $events then error("duplicate JSON key") else . end
| if any(.. | numbers; isnan or isinfinite) then error("a number that jq cannot keep") else . end
| if type != "object" then error("expected a JSON object") else . end
| if any(paths; length > 250) then error("values nested too deeply") else . end
| (if has($key) then .[$key] else {} end) as $hooks
| if ($hooks | type) != "object" then error("expected \($key) to be an object")
  elif ($hooks | has("PreToolUse")) and ($hooks.PreToolUse | type) != "array"
  then error("expected PreToolUse to be a list")
  else . end
| if ($allow | length) > 0 and has("permissions") then
    if (.permissions | type) != "object" then error("expected permissions to be an object")
    elif (.permissions | has("allow")) and (.permissions.allow | type) != "array"
    then error("expected permissions.allow to be a list")
    else . end
  else . end'

# Prints the number of new allow entries and the record entry, one line each, and then the new document, or
# nothing when the file already has it all.
ADD_PROGRAM=$JSON_CHECKS'
| {doc: ., hook: false, allow: [], created: []}
| (if (.doc | has($key)) then . else .created += [$key] end)
| (if ((.doc[$key] // {}) | has("PreToolUse")) then . else .created += ["PreToolUse"] end)
| if ((.doc[$key].PreToolUse // []) | any(.[]; . == $entry)) then .
  else .hook = true
    | .doc[$key] = ((.doc[$key] // {}) | .PreToolUse = ((.PreToolUse // []) + [$entry])) end
| ((if ($allow | length) > 0 then $allow - (.doc.permissions.allow // []) else [] end)) as $missing
| if ($missing | length) == 0 then .
  else
    (if (.doc | has("permissions")) then . else .created += ["permissions"] end)
    | (if ((.doc.permissions // {}) | has("allow")) then . else .created += ["permissions.allow"] end)
    | .allow = $missing
    | .doc.permissions = ((.doc.permissions // {}) | .allow = ((.allow // []) + $missing))
  end
| if .hook or (.allow | length) > 0 then . else empty end
| . as $add
| ($old // {before: $before, hook: false, allow: [], created: []}) as $o
| ($add.allow | length), ({before: $o.before, hook: ($o.hook or $add.hook), allow: ($o.allow + ($add.allow - $o.allow)),
    created: (($o.created + $add.created + (if $absent then ["file"] else [] end)) | unique)} | tojson),
  .doc'

# Takes out one equal entry per recorded entry, then the containers the record says init created, if they
# are empty now. Prints changed, empty, whether init created the file and the hash from before init on one
# line, and then the document.
REMOVE_PROGRAM='$rec.allow as $allow | '$JSON_CHECKS'
| . as $old
| def drop($x):
    (first(range(length) as $i | select(.[$i] == $x) | $i) // null) as $i
    | if $i == null then . else del(.[$i]) end;
  def obj($k): ((.[$k] // null) | type) == "object";
  def tidy($c):
    if $c == "permissions.allow" then
      if obj("permissions") and (.permissions.allow? == []) then del(.permissions.allow) else . end
    elif $c == "permissions" then if .permissions == {} then del(.permissions) else . end
    elif $c == "PreToolUse" then
      if obj($key) and (.[$key].PreToolUse? == []) then del(.[$key].PreToolUse) else . end
    elif $c == $key then if .[$key] == {} then del(.[$key]) else . end
    else . end;
  (if $rec.hook and obj($key) and ((.[$key].PreToolUse // null) | type) == "array"
   then .[$key].PreToolUse |= drop($entry) else . end)
  | reduce $rec.allow[] as $a (.;
      if obj("permissions") and ((.permissions.allow // null) | type) == "array"
      then .permissions.allow |= drop($a) else . end)
  | reduce ("permissions.allow", "permissions", "PreToolUse", $key) as $c (.;
      if ($rec.created | index($c)) != null then tidy($c) else . end)
  | ([. != $old, . == {}, ($rec.created | index("file")) != null, $rec.before] | @tsv), .'

restore="restore it from Git (git checkout <commit> -- $RECORD); without it Fleet cannot update or remove what it added"

# True when Fleet's files are here but their record is gone.
record_lost() { [[ ! -e $RECORD && ! -L $RECORD && ( -e .fleet/skills/fleet/SKILL.md || -e $GUARD ) ]]; }

load_record() {
    local kind a b c d tsv
    [[ -e $RECORD || -L $RECORD ]] || return 0
    [[ -f $RECORD && ! -L $RECORD ]] && (( $(stat -c %s -- "$RECORD") <= 65536 )) ||
        fail "$RECORD is not a small regular file; $restore"
    tsv=$(jq -rs --argjson f "$(json_list "${FILES[@]}")" --argjson l "$(json_list "${LINKS[@]}")" \
        --argjson d "$(json_list "${DIRS[@]}")" --argjson n "$(json_list "${NAMES[@]}")" \
        --argjson sets "$(settings_map)" --argjson al "$(json_list "${ALLOW_ENTRIES[@]}")" '
        def inside($a): . as $x | $a | any(.[]; . == $x);
        def names($a): type == "object" and all(keys[]; inside($a));
        def paths($a): type == "array" and all(.[]; type == "string" and inside($a));
        if length == 1 and (.[0] | type == "object" and (keys | sort) ==
               ["blocks", "dirs", "files", "instruction_links", "links", "settings", "version"]
               and .version == 1
               and (.files | names($f)) and all(.files[]; type == "string" and test("^[0-9a-f]{64}$"))
               and (.links | paths($l)) and (.dirs | paths($d)) and (.instruction_links | paths($n))
               and (.blocks | names($n))
               and (.settings | names($sets | keys))
               and all(.settings | to_entries[]; .key as $k | .value | type == "object"
                       and (keys | sort) == ["allow", "before", "created", "hook"]
                       and (.hook | type == "boolean") and (.allow | paths($al))
                       and (.created | paths($sets[$k]))
                       and (.before | type == "string" and test("^[0-9a-f]{64}$")))
               and all(.blocks[]; type == "object" and (keys | sort) == ["created", "newlines", "sha256"]
                       and (.created | type == "boolean") and (.newlines | IN(0, 1, 2))
                       and (.sha256 | type == "string" and test("^[0-9a-f]{64}$"))))
        then .[0] | (.files | to_entries[] | "file\t\(.key)\t\(.value)"),
            (.links[] | "link\t\(.)"), (.dirs[] | "dir\t\(.)"),
            (.blocks | to_entries[] | "block\t\(.key)\t\(.value.created)\t\(.value.newlines)\t\(.value.sha256)"),
            (.instruction_links[] | "ilink\t\(.)"),
            (.settings | to_entries[] | "set\t\(.key)\t\(.value | tojson)")
        else error("invalid") end' -- "$RECORD") || fail "$RECORD is not a valid Fleet record; $restore"
    have_record=1
    while IFS=$'\t' read -r kind a b c d; do
        case $kind in
            file) rec_file[$a]=$b ;;
            link) rec_link[$a]=1 ;;
            dir) rec_dir[$a]=1 ;;
            block) rec_bcreated[$a]=$b rec_bnl[$a]=$c rec_bsha[$a]=$d ;;
            ilink) rec_ilink[$a]=1 ;;
            set) rec_set[$a]=$b ;;
        esac
    done <<<"$tsv"
}

record_json() {
    local p
    {
        for p in "${!rec_file[@]}"; do printf 'file\t%s\t%s\n' "$p" "${rec_file[$p]}"; done
        for p in "${!rec_link[@]}"; do printf 'link\t%s\n' "$p"; done
        for p in "${!rec_dir[@]}"; do printf 'dir\t%s\n' "$p"; done
        for p in "${!rec_bcreated[@]}"; do printf 'block\t%s\t%s\t%s\t%s\n' "$p" "${rec_bcreated[$p]}" "${rec_bnl[$p]}" "${rec_bsha[$p]}"; done
        for p in "${!rec_ilink[@]}"; do printf 'ilink\t%s\n' "$p"; done
        for p in "${!rec_set[@]}"; do printf 'set\t%s\t%s\n' "$p" "${rec_set[$p]}"; done
    } | LC_ALL=C sort | jq -SRn '[inputs | split("\t")] as $r | {
        version: 1,
        files: ([$r[] | select(.[0] == "file") | {key: .[1], value: .[2]}] | from_entries),
        links: [$r[] | select(.[0] == "link") | .[1]],
        dirs: [$r[] | select(.[0] == "dir") | .[1]],
        blocks: ([$r[] | select(.[0] == "block") | {key: .[1], value: {created: (.[2] == "true"), newlines: (.[3] | tonumber), sha256: .[4]}}] | from_entries),
        instruction_links: [$r[] | select(.[0] == "ilink") | .[1]],
        settings: ([$r[] | select(.[0] == "set") | {key: .[1], value: (.[2] | fromjson)}] | from_entries)}'
}

# find_block <file>: sets blk_s and blk_e to the marker lines (0 when there is no block). Fails when the
# markers are repeated, unmatched, out of order or not whole lines (a trailing CR is allowed).
find_block() {
    local f=$1 cr=$'\r' loose_s loose_e
    local -a sa ea
    blk_s=0 blk_e=0
    [[ $(LC_ALL=C grep -acE 'fleet:(start|end)' -- "$f" || true) != 0 ]] || return 0
    loose_s=$(LC_ALL=C grep -acF 'fleet:start' -- "$f" || true)
    loose_e=$(LC_ALL=C grep -acF 'fleet:end' -- "$f" || true)
    mapfile -t sa < <(LC_ALL=C grep -anE "^<!-- fleet:start -->${cr}?\$" -- "$f" || true)
    mapfile -t ea < <(LC_ALL=C grep -anE "^<!-- fleet:end -->${cr}?\$" -- "$f" || true)
    (( ${#sa[@]} == loose_s && ${#ea[@]} == loose_e && loose_s == loose_e && loose_s <= 1 )) || return 1
    if (( loose_s == 1 )); then
        blk_s=${sa[0]%%:*} blk_e=${ea[0]%%:*}
        (( blk_s < blk_e )) || return 1
    fi
    return 0
}

# block_sha <file> <first line> <last line>: line endings do not count as an edit.
block_sha() { local sum; sum=$(sed -n "$2,$3p" -- "$1" | tr -d '\r' | sed '$a\' | sha256sum); printf '%s\n' "${sum%% *}"; }

# ---- init: check, then plan ----

plan_files() {
    local rel want
    load_template_shas
    for rel in "${FILES[@]}"; do
        safe_parents "$rel" || fail "Refusing: a symbolic link or file is in the way of $rel"
        want=${tpl_sha[$rel]-}
        if [[ -z $want ]]; then
            # This Fleet no longer ships the template. A project that is already set up needs only update,
            # which removes the file if it is still here and recorded.
            (( have_record )) || fail "The template for $rel is missing"
            [[ -n ${rec_file[$rel]-} && ( -e $rel || -L $rel ) ]] || continue
        fi
        if [[ -L $rel ]]; then
            fail "Refusing: $rel is a symbolic link"
        elif [[ ! -e $rel ]]; then
            rec_file[$rel]=$want
            put_kind+=(file) put_rel+=("$rel") put_arg+=("")
        elif [[ ! -f $rel ]]; then
            fail "Refusing: $rel is not a regular file"
        elif [[ -n $want ]] && same_as_template "$rel"; then
            [[ -z ${rec_file[$rel]-} ]] || rec_file[$rel]=$want
            if [[ $rel == "$GUARD" && ! -x $rel ]]; then put_kind+=(chmod) put_rel+=("$rel") put_arg+=(""); fi
        elif [[ -z ${rec_file[$rel]-} ]]; then
            fail "Refusing: $rel exists with other content and Fleet did not create it"
        elif [[ $(file_sha "$rel") == "${rec_file[$rel]}" ]]; then
            kept+=("$rel (from another Fleet version; run fleet update --project)")
        else
            kept+=("$rel (edited, left alone)")
        fi
    done
}

plan_links() {
    local rel parent other_parent rp ro
    for rel in "${LINKS[@]}"; do
        parent=${rel%/*}
        safe_parents "$parent" || fail "Refusing: a symbolic link or file is in the way of $parent"
        if [[ -L $parent ]]; then
            # One skills directory may be a link to the other, then one Fleet link serves both.
            other_parent=.agents/skills
            [[ $parent != .agents/skills ]] || other_parent=.claude/skills
            rp=$(realpath -e -- "$parent" 2>/dev/null) || rp=
            ro=$(realpath -e -- "$other_parent" 2>/dev/null) || ro=
            [[ -n $rp && $rp == "$ro" && ! -L $other_parent ]] ||
                fail "Refusing: $parent is a symbolic link, but not to $other_parent"
            continue
        fi
        [[ ! -e $parent || -d $parent ]] || fail "Refusing: $parent is not a directory"
        if [[ -L $rel ]]; then
            [[ $(readlink -- "$rel") == "$LINK_TARGET" ]] || fail "Refusing: $rel is a link to somewhere else"
        elif [[ -e $rel ]]; then
            fail "Refusing: $rel exists and is not Fleet's link"
        else
            rec_link[$rel]=1
            put_kind+=(link) put_rel+=("$rel") put_arg+=("$LINK_TARGET")
        fi
    done
}

# Adds the guard entry, and for Claude Code the allow entries, to the three settings files. The new text
# of each file is kept in set_doc; nothing is written yet.
plan_settings() {
    local i f absent src out before old
    for i in "${!SETTINGS[@]}"; do
        f=${SETTINGS[i]}
        safe_parents "$f" || fail "Refusing: a symbolic link or file is in the way of $f"
        [[ ! -L $f ]] || fail "Refusing: $f is a symbolic link"
        [[ ! -e $f || -f $f ]] || fail "Refusing: $f is not a regular file"
        absent=true src=/dev/null jevents=1 old=null  # the stream parser counts {} as one value
        before=$EMPTY_SHA
        if [[ -e $f ]]; then
            absent=false src=$f
            json_problem "$f" || fail "Refusing: $f: $jmsg"
            before=$(file_sha "$f") old=${rec_set[$f]-null}
        fi
        out=$(jq -nr --argjson absent "$absent" --argjson events "$jevents" --arg key "${SET_KEY[i]}" \
            --arg matcher "${SET_MATCHER[i]}" --arg command "${SET_COMMAND[i]}" \
            --argjson allow "$( ((i == 0)) && json_list "${ALLOW_ENTRIES[@]}" || echo '[]')" \
            --argjson old "$old" --arg before "$before" \
            "$ADD_PROGRAM" -- "$src" 2>&1) || fail "Refusing: $f: ${out%%$'\n'*}"
        [[ -n $out ]] || continue
        [[ ${out%%$'\n'*} == 0 ]] || added_allow=1
        out=${out#*$'\n'}
        rec_set[$f]=${out%%$'\n'*}
        set_doc[$f]=${out#*$'\n'}
        put_kind+=(settings) put_rel+=("$f") put_arg+=("")
    done
}

# instruction_kind <name>: none, file, link (any symbolic link) or other.
instruction_kind() {
    if [[ -L $1 ]]; then echo link
    elif [[ ! -e $1 ]]; then echo none
    elif [[ -f $1 ]]; then echo file
    else echo other; fi
}

# link_to <name>: the link <name> must resolve to the other instruction file.
link_to() {
    local rp ro
    rp=$(realpath -e -- "$1" 2>/dev/null) || rp=
    ro=$(realpath -e -- "$(other_name "$1")" 2>/dev/null) || ro=
    [[ -n $rp && $rp == "$ro" ]] || fail "Refusing: $1 is a link that does not lead to $(other_name "$1")"
}

new_instruction_link() {
    rec_ilink[$1]=1
    put_kind+=(ilink) put_rel+=("$1") put_arg+=("$(other_name "$1")")
}

plan_block() {
    local name=$1 nl=0 sha
    sha=$(file_sha "$tpl/block.md")
    if [[ ! -e $name ]]; then
        rec_bcreated[$name]=true rec_bnl[$name]=0 rec_bsha[$name]=$sha
        put_kind+=(create) put_rel+=("$name") put_arg+=("")
        return
    fi
    find_block "$name" || fail "Refusing: the fleet markers in $name are repeated, unmatched or not whole lines"
    (( blk_s == 0 )) || return 0
    if [[ -s $name ]]; then
        nl=1
        tail -c 1 -- "$name" | cmp -s - <(printf '\n') || nl=2
    fi
    rec_bcreated[$name]=false rec_bnl[$name]=$nl rec_bsha[$name]=$sha
    put_kind+=(append) put_rel+=("$name") put_arg+=("$nl")
}

plan_instructions() {
    local kc ka
    kc=$(instruction_kind CLAUDE.md) ka=$(instruction_kind AGENTS.md)
    local imports=0
    if [[ $kc == file ]] && LC_ALL=C grep -aqE "^@AGENTS\\.md"$'\r?$' -- CLAUDE.md; then imports=1; fi
    case $kc/$ka in
        file/file)
            (( imports )) || plan_block CLAUDE.md
            plan_block AGENTS.md ;;
        file/none | none/none)
            (( ! imports )) || fail "Refusing: CLAUDE.md imports AGENTS.md, which does not exist"
            plan_block CLAUDE.md
            new_instruction_link AGENTS.md ;;
        none/file)
            plan_block AGENTS.md
            new_instruction_link CLAUDE.md ;;
        file/link)
            link_to AGENTS.md
            plan_block CLAUDE.md ;;
        link/file)
            link_to CLAUDE.md
            plan_block AGENTS.md ;;
        *) fail "Refusing: CLAUDE.md and AGENTS.md are not files or links to each other" ;;
    esac
}

# note_dirs <path>: record the directories above <path> that init will have to make.
note_dirs() {
    local p=$1
    while [[ $p == */* ]]; do
        p=${p%/*}
        if [[ ! -e $p && ! -L $p ]] || { [[ $p == .fleet ]] && fleet_blank; }; then rec_dir[$p]=1; fi
    done
}

# ---- init: stage, show, write ----

stage_all() {
    local i s n
    fresh_stage
    for i in "${!put_kind[@]}"; do
        s=$STAGE/$i
        case ${put_kind[i]} in
            file | replace)
                [[ ${put_kind[i]} == file ]] || cp -p -- "${put_rel[i]}" "$s"
                template "${put_rel[i]}" >"$s"
                [[ ${put_rel[i]} != "$GUARD" ]] || chmod 755 -- "$s" ;;
            chmod | delete) ;;
            newblock)
                read -r n _ <<<"${put_arg[i]}"
                cp -p -- "${put_rel[i]}" "$s"
                { head -n "$((n - 1))" -- "${put_rel[i]}"; cat -- "$tpl/block.md"
                  tail -n "+$((${put_arg[i]#* } + 1))" -- "${put_rel[i]}"; } >"$s" ;;
            settings)
                if [[ -e ${put_rel[i]} ]]; then cp -p -- "${put_rel[i]}" "$s"; else : >"$s"; chmod 644 -- "$s"; fi
                printf '%s\n' "${set_doc[${put_rel[i]}]}" >"$s" ;;
            link | ilink) ln -s -- "${put_arg[i]}" "$s" ;;
            create) cat -- "$tpl/block.md" >"$s" ;;
            append)
                cp -p -- "${put_rel[i]}" "$s"
                for ((n = 0; n < put_arg[i]; n++)); do printf '\n' >>"$s"; done
                cat -- "$tpl/block.md" >>"$s" ;;
        esac
    done
}

# show_plan [brief]: what this run writes. With brief, a new file is only named.
show_plan() {
    local i rel brief=${1-}
    for i in "${!put_kind[@]}"; do
        rel=${put_rel[i]}
        if [[ -n $brief && ! -e $rel && ! -L $rel && ${put_kind[i]} != @(link|ilink|delete) ]]; then
            printf 'new file %s\n' "$rel"
            continue
        fi
        case ${put_kind[i]} in
            link | ilink) printf 'new link %s -> %s\n' "$rel" "${put_arg[i]}" ;;
            chmod) printf 'make %s executable\n' "$rel" ;;
            delete) printf 'delete %s (Fleet no longer has this template)\n' "$rel" ;;
            append | settings | replace | newblock)
                if [[ -e $rel ]]; then
                    diff -u --label "a/$rel" --label "b/$rel" -- "$rel" "$STAGE/$i" || true
                else
                    diff -u --label /dev/null --label "b/$rel" -- /dev/null "$STAGE/$i" || true
                fi ;;
            *) diff -u --label /dev/null --label "b/$rel" -- /dev/null "$STAGE/$i" || true ;;
        esac
    done
}

warn_ignored() {
    local ignored
    mapfile -d '' -t ignored < <(printf '%s\0' "${put_rel[@]}" "$RECORD" | git check-ignore -z --stdin --no-index 2>/dev/null)
    (( ${#ignored[@]} == 0 )) ||
        printf 'fleet: warning: Git ignores %s; other checkouts will not get them.\n' "${ignored[*]}" >&2
}

# In a home directory these paths are the CLIs' user settings, so the guard would block every other project.
refuse_home() {
    [[ -z ${HOME-} || ! . -ef $HOME ]] ||
        fail 'Refusing: this Git checkout is your home directory, so its settings apply to every project. Run this inside a project.'
}

# The edit guard works only where it finds the primary checkout: there, and directly under its .trees/.
refuse_place() {
    local top common
    top=$(pwd -P)
    common=$(realpath -e -- "$(git rev-parse --path-format=absolute --git-common-dir)")
    [[ $common == "$top/.git" || ( ${top%/*} == */.trees && $common == "${top%/*/*}/.git" ) ]] ||
        fail 'Refusing: the edit guard would block every edit in this worktree. Run init in the primary checkout or in a worktree directly under its .trees/.'
}

init() {
    local i lost=0
    refuse_home
    refuse_place
    ! record_lost || lost=1
    need_jq
    for i in .fleet .claude .agents .codex; do
        [[ ! -L $i ]] || fail "Refusing: $i is a symbolic link"
        [[ ! -e $i || -d $i ]] || fail "Refusing: $i is not a directory"
    done
    load_record
    plan_files
    plan_links
    plan_instructions
    plan_settings
    for i in "${!put_rel[@]}"; do note_dirs "${put_rel[i]}"; done
    (( ${#put_rel[@]} == 0 )) || note_dirs "$RECORD"
    if (( ${#put_rel[@]} == 0 )); then
        fresh_stage
        record_json >"$STAGE/record"
        if (( ! have_record )) || cmp -s "$STAGE/record" "$RECORD"; then
            rm -rf -- "$STAGE"
            ! fleet_blank || rmdir -- .fleet
            echo 'Fleet is already set up here; nothing to change.'
            report_kept
            report_lost
            return 0
        fi
    fi
    warn_ignored
    stage_all
    record_json >"$STAGE/record"
    if (( full_diff )); then show_plan; else show_plan brief; fi
    [[ -e $RECORD ]] || printf 'new file %s\n' "$RECORD"
    mv -T -- "$STAGE/record" "$RECORD"
    for i in "${!put_kind[@]}"; do
        if [[ ${put_kind[i]} == chmod ]]; then
            chmod 755 -- "${put_rel[i]}"
            continue
        fi
        [[ ${put_rel[i]} != */* || -d ${put_rel[i]%/*} ]] || mkdir -p -- "${put_rel[i]%/*}"
        mv -T -- "$STAGE/$i" "${put_rel[i]}"
    done
    rm -rf -- "$STAGE"
    echo 'Fleet is set up here. Nothing was committed.'
    report_kept
    report_lost
    next_steps
}

next_steps() {
    echo 'From now on a hook refuses direct edits by an agent in this checkout: it works in worktrees under .trees/.'
    printf 'An agent may run these fleet commands without asking: %s.\n' "${ALLOWED[*]}"
    echo 'Next: read the new files, commit them and get the commit onto your default branch. New worktrees start there.'
    echo 'Then trust this project in Claude Code and in Codex. Until you do, they ignore its permissions and hooks.'
    agy_rules
}

agy_rules() {
    local c
    echo 'For agy, add these rules to permissions.allow in ~/.gemini/antigravity-cli/settings.json:'
    for c in "${ALLOWED[@]}"; do printf '  "command(fleet %s)"\n' "$c"; done
}

# ---- update ----

# Each template against the file and its baseline in the record. VERSION goes last. New baselines go to
# post_file, post_drop and post_block, which join the record only after the files are in place.
plan_update_files() {
    local rel want have base order=()
    load_template_shas
    for rel in "${FILES[@]}"; do [[ $rel == .fleet/VERSION ]] || order+=("$rel"); done
    order+=(.fleet/VERSION)
    for rel in "${order[@]}"; do
        safe_parents "$rel" || fail "Refusing: a symbolic link or file is in the way of $rel"
        [[ ! -L $rel ]] || fail "Refusing: $rel is a symbolic link"
        [[ ! -e $rel || -f $rel ]] || fail "Refusing: $rel is not a regular file"
        base=${rec_file[$rel]-}
        if ! template_exists "$rel"; then
            [[ -n $base ]] || continue
            post_drop+=("$rel")
            [[ -e $rel ]] || continue
            if [[ $(file_sha "$rel") == "$base" ]]; then
                put_kind+=(delete) put_rel+=("$rel") put_arg+=("")
            else
                kept+=("$rel (edited, and Fleet no longer has this template; no longer recorded)")
            fi
            continue
        fi
        want=${tpl_sha[$rel]}
        if [[ ! -e $rel ]]; then
            rec_file[$rel]=$want
            put_kind+=(file) put_rel+=("$rel") put_arg+=("")
            continue
        fi
        have=$(file_sha "$rel")
        if [[ $have == "$want" ]]; then
            # Without a baseline it was there before init, so it stays the user's.
            [[ -z $base ]] || post_file[$rel]=$want
            if [[ $rel == "$GUARD" && ! -x $rel ]]; then put_kind+=(chmod) put_rel+=("$rel") put_arg+=(""); fi
        elif [[ -z $base ]]; then
            fail "Refusing: $rel exists with other content and Fleet did not create it"
        elif [[ $rel == .fleet/VERSION || $have == "$base" ]]; then
            post_file[$rel]=$want
            put_kind+=(replace) put_rel+=("$rel") put_arg+=("")
        elif [[ $base == "$want" ]]; then
            :  # edited, and the template did not change
        else
            kept+=("$rel (edited, and the template changed too; the diff to the new template is shown)")
            conflicts+=$(diff -u --label "a/$rel" --label "b/$rel (new template)" -- "$rel" <(template "$rel") || true)$'\n'
        fi
    done
}

# The block in each instruction file init put it in, by the same rule as a file.
plan_update_blocks() {
    local name want have base
    want=$(file_sha "$tpl/block.md")
    for name in "${!rec_bcreated[@]}"; do
        [[ -f $name && ! -L $name ]] || continue
        find_block "$name" || fail "Refusing: the fleet markers in $name are repeated, unmatched or not whole lines"
        (( blk_s > 0 )) || continue
        have=$(block_sha "$name" "$blk_s" "$blk_e")
        base=${rec_bsha[$name]}
        if [[ $have == "$want" ]]; then
            post_block[$name]=$want
        elif [[ $have == "$base" ]]; then
            post_block[$name]=$want
            put_kind+=(newblock) put_rel+=("$name") put_arg+=("$blk_s $blk_e")
        elif [[ $base != "$want" ]]; then
            kept+=("$name (the fleet block was edited, and the template changed too; the diff to the new block is shown)")
            conflicts+=$(diff -u --label "a/$name" --label "b/$name (new block)" -- \
                <(sed -n "${blk_s},${blk_e}p" -- "$name" | tr -d '\r') "$tpl/block.md" || true)$'\n'
        fi
    done
}

update() {
    local i conflicts= post_drop=()
    local -A post_file=() post_block=()
    refuse_home
    [[ ! -L .fleet ]] || fail "Refusing: .fleet is a symbolic link"
    ! record_lost || fail "$RECORD is missing; $restore"
    [[ -f $RECORD && ! -L $RECORD ]] || fail 'Fleet is not set up here; run fleet init first.'
    need_jq
    for i in .claude .agents .codex; do
        [[ ! -L $i ]] || fail "Refusing: $i is a symbolic link"
        [[ ! -e $i || -d $i ]] || fail "Refusing: $i is not a directory"
    done
    load_record
    plan_update_files
    plan_links
    plan_update_blocks
    plan_instructions
    plan_settings
    for i in "${!put_rel[@]}"; do [[ ${put_kind[i]} == @(delete|replace|newblock|chmod) ]] || note_dirs "${put_rel[i]}"; done
    warn_ignored
    stage_all
    record_json >"$STAGE/additions"
    for i in "${!post_file[@]}"; do rec_file[$i]=${post_file[$i]}; done
    for i in "${!post_block[@]}"; do rec_bsha[$i]=${post_block[$i]}; done
    for i in "${post_drop[@]}"; do unset "rec_file[$i]"; done
    record_json >"$STAGE/record"
    if (( ${#put_rel[@]} == 0 )) && cmp -s "$STAGE/record" "$RECORD"; then
        rm -rf -- "$STAGE"
        echo 'Fleet is already up to date here; nothing to change.'
        report_kept
        printf '%s' "$conflicts"
        return 0
    fi
    show_plan
    printf '%s' "$conflicts"
    cmp -s "$STAGE/additions" "$RECORD" || mv -T -- "$STAGE/additions" "$RECORD"
    for i in "${!put_kind[@]}"; do
        case ${put_kind[i]} in
            chmod) chmod 755 -- "${put_rel[i]}"; continue ;;
            delete) rm -f -- "${put_rel[i]}"; continue ;;
        esac
        [[ ${put_rel[i]} != */* || -d ${put_rel[i]%/*} ]] || mkdir -p -- "${put_rel[i]%/*}"
        mv -T -- "$STAGE/$i" "${put_rel[i]}"
    done
    mv -T -- "$STAGE/record" "$RECORD"
    rm -rf -- "$STAGE"
    echo 'Fleet is updated here. Nothing was committed.'
    (( ! added_allow )) || agy_rules
    report_kept
}

# An old jq rounds large numbers, which would change a user's settings.
need_jq() {
    [[ $(jq -nc '[12345678901234567891]' 2>/dev/null) == '[12345678901234567891]' ]] || fail 'jq 1.8.1 or newer is required'
}

report_lost() {
    (( ! lost )) || printf 'fleet: warning: Fleet files were here without %s; %s.\n' "$RECORD" "$restore" >&2
}

report_kept() {
    local k
    for k in "${kept[@]}"; do printf '  kept: %s\n' "$k"; done
}

# ---- uninstall ----

remove_block() {
    local eol eols sum name=$1 n=${rec_bnl[$1]} pre=$STAGE/pre post=$STAGE/post new=$STAGE/new
    [[ -f $name && ! -L $name ]] || { unset "rec_bcreated[$name]" "rec_bnl[$name]" "rec_bsha[$name]"; return 0; }
    if ! find_block "$name"; then
        kept+=("$name (fleet markers are broken)")
        return 0
    fi
    if (( blk_s == 0 )); then
        unset "rec_bcreated[$name]" "rec_bnl[$name]" "rec_bsha[$name]"
        return 0
    fi
    sum=$(block_sha "$name" "$blk_s" "$blk_e")
    if [[ $sum != "${rec_bsha[$name]}" && $sum != "$(file_sha "$tpl/block.md")" ]]; then
        kept+=("$name (the fleet block was edited)")
        return 0
    fi
    fresh_stage
    head -n "$((blk_s - 1))" -- "$name" >"$pre"
    tail -n "+$((blk_e + 1))" -- "$name" >"$post"
    # Take out the newlines that init added, if the blank line before the block is still there. An editor may
    # have changed them to CRLF with the block. Text after the block still needs the line before it to end.
    (( n < 2 )) || [[ ! -s $post ]] || n=1
    eols=($'\n')
    if sed -n "${blk_s}p" -- "$name" | grep -q $'\r'; then eols=($'\r\n' $'\n'); fi
    for eol in "${eols[@]}"; do
        if (( n > 0 )) && tail -c "$((2 * ${#eol}))" -- "$pre" | cmp -s - <(printf '%s%s' "$eol" "$eol"); then
            truncate -s "-$((n * ${#eol}))" -- "$pre"
            break
        fi
    done
    if [[ ${rec_bcreated[$name]} == true && ! -s $pre && ! -s $post ]]; then
        rm -f -- "$name"
        removed+=("$name")
    else
        cp -p -- "$name" "$new"
        cat -- "$pre" "$post" >"$new"
        mv -T -- "$new" "$name"
        removed+=("the fleet block in $name")
        [[ ${rec_bcreated[$name]} != true ]] || kept+=("$name (created by init, but has other text now)")
    fi
    unset "rec_bcreated[$name]" "rec_bnl[$name]" "rec_bsha[$name]"
}

# Takes the recorded entries out of one settings file. A file that cannot be read stays as it is, with its
# record, and so does the guard (see guard_users).
remove_settings() {
    local f=$1 i res changed empty created before doc nl new=$STAGE/new sum
    for i in "${!SETTINGS[@]}"; do [[ ${SETTINGS[i]} == "$f" ]] && break; done
    if ! safe_parents "$f" || [[ -L $f ]]; then
        kept+=("$f (a symbolic link is on the way; its Fleet entries stay)")
        guard_users+=("$f")
        return 0
    fi
    [[ -e $f ]] || { unset "rec_set[$f]"; return 0; }
    if [[ ! -f $f ]] || ! json_problem "$f"; then
        kept+=("$f (cannot be read as JSON: ${jmsg:-not a file}; its Fleet entries stay)")
        guard_users+=("$f")
        return 0
    fi
    res=$(jq -nr --argjson absent false --argjson events "$jevents" --arg key "${SET_KEY[i]}" \
        --arg matcher "${SET_MATCHER[i]}" --arg command "${SET_COMMAND[i]}" \
        --argjson rec "${rec_set[$f]}" "$REMOVE_PROGRAM" -- "$f" 2>&1) || {
        kept+=("$f (cannot be changed: ${res%%$'\n'*}; its Fleet entries stay)")
        guard_users+=("$f")
        return 0
    }
    IFS=$'\t' read -r changed empty created before <<<"${res%%$'\n'*}"
    if [[ $empty == true && $created == true ]]; then
        rm -f -- "$f"
        removed+=("$f")
    elif [[ $changed == true ]]; then
        # Write back the bytes init found when the result is the same document; jq may format others.
        doc=${res#*$'\n'}
        fresh_stage
        cp -p -- "$f" "$new"
        for nl in $'\n' ''; do
            sum=$(printf '%s%s' "$doc" "$nl" | sha256sum)
            [[ ${sum%% *} == "$before" ]] && break
            [[ -n $nl ]] || nl=$'\n'
        done
        printf '%s%s' "$doc" "$nl" >"$new"
        mv -T -- "$new" "$f"
        removed+=("the Fleet entries in $f")
    fi
    unset "rec_set[$f]"
}

# guard_users: the settings files that may still call the guard. remove_settings adds the ones it could
# not read; this adds the ones that name it.
find_guard_users() {
    local f uses
    for f in "${SETTINGS[@]}"; do
        [[ -e $f || -L $f ]] || continue
        [[ " ${guard_users[*]-} " != *" $f "* ]] || continue
        if ! safe_parents "$f" || [[ -L $f || ! -f $f ]] || ! json_problem "$f" ||
           ! uses=$(jq --arg g "$GUARD" 'any(.. | objects | .command? | strings; contains($g))' -- "$f" 2>/dev/null) ||
           [[ $uses != false ]]; then
            guard_users+=("$f")
        fi
    done
}

# The steps that runs saved for fleet handoff, in this checkout's Git directory and in every
# worktree's. Needs no record. A link in place of a directory is removed, never followed.
remove_steps() {
    local common dir
    common=$(git rev-parse --path-format=absolute --git-common-dir) || return 0
    for dir in "$common/fleet-handoff" "$common"/worktrees/*/fleet-handoff; do
        if [[ -L $dir ]]; then
            rm -f -- "$dir"
        elif [[ -d $dir ]]; then
            rm -rf -- "$dir"
        else
            continue
        fi
        echo "  removed: ${dir#"$common"/}"
    done
}

uninstall() {
    local rel i d sum remaining
    [[ ! -L .fleet ]] || fail "Refusing: .fleet is a symbolic link"
    ! record_lost || fail "$RECORD is missing; $restore"
    if [[ ! -e $RECORD && ! -L $RECORD ]]; then
        remove_steps
        if fleet_blank; then
            rm -rf -- "$STAGE"
            rmdir -- .fleet
            echo 'Removed the leftovers of an unfinished init.'
        else
            echo 'Fleet is not set up here; nothing to remove.'
        fi
        return 0
    fi
    need_jq
    load_record
    remove_steps
    guard_users=()
    for rel in "${!rec_set[@]}"; do remove_settings "$rel"; done
    find_guard_users
    for rel in "${!rec_link[@]}"; do
        if ! safe_parents "$rel"; then
            kept+=("$rel (a symbolic link is on the way)")
        elif [[ -L $rel && $(readlink -- "$rel") == "$LINK_TARGET" ]]; then
            rm -f -- "$rel"
            removed+=("$rel")
        elif [[ -e $rel || -L $rel ]]; then
            kept+=("$rel (not Fleet's link)")
        fi
        unset "rec_link[$rel]"
    done
    for rel in "${!rec_ilink[@]}"; do
        if [[ -L $rel && $(readlink -- "$rel") == "$(other_name "$rel")" ]]; then
            rm -f -- "$rel"
            removed+=("$rel")
        elif [[ -e $rel || -L $rel ]]; then
            kept+=("$rel (not Fleet's link)")
        fi
        unset "rec_ilink[$rel]"
    done
    for rel in "${!rec_file[@]}"; do
        if [[ ! -e $rel && ! -L $rel ]]; then
            unset "rec_file[$rel]"
        elif ! safe_parents "$rel" || [[ -L $rel || ! -f $rel ]]; then
            kept+=("$rel (a symbolic link is on the way, or not a file)")
            unset "rec_file[$rel]"
        elif [[ $rel == "$GUARD" ]] && (( ${#guard_users[@]} )); then
            kept+=("$rel (still named in ${guard_users[*]})")
        elif [[ $rel == .fleet/VERSION || $(file_sha "$rel") == "${rec_file[$rel]}" ]] || { template_exists "$rel" && same_as_template "$rel"; }; then
            rm -f -- "$rel"
            removed+=("$rel")
            unset "rec_file[$rel]"
        else
            kept+=("$rel (edited)")
        fi
    done
    for rel in "${!rec_bcreated[@]}"; do remove_block "$rel"; done
    for ((i = ${#DIRS[@]} - 1; i > 0; i--)); do
        d=${DIRS[i]}
        [[ -n ${rec_dir[$d]-} ]] || continue
        if [[ ! -e $d && ! -L $d ]] || { safe_parents "$d" && [[ -d $d && ! -L $d ]] && rmdir -- "$d" 2>/dev/null; }; then
            unset "rec_dir[$d]"
        fi
    done
    remaining=$(( ${#rec_file[@]} + ${#rec_link[@]} + ${#rec_ilink[@]} + ${#rec_bcreated[@]} + ${#rec_set[@]} ))
    if (( remaining == 0 )); then
        rm -rf -- "$STAGE"
        rm -f -- "$RECORD"
        ! rmdir -- .fleet 2>/dev/null || true
    else
        fresh_stage
        record_json >"$STAGE/record"
        mv -T -- "$STAGE/record" "$RECORD"
        rm -rf -- "$STAGE"
    fi
    for rel in "${removed[@]}"; do printf '  removed: %s\n' "$rel"; done
    report_kept
    echo 'Fleet is removed from this project.'
}

main() {
    full_diff=0
    if [[ $# == 3 && $1 == init && $3 == --diff ]]; then
        full_diff=1
        set -- "$1" "$2"
    fi
    [[ $# == 2 && $1 == @(init|update|uninstall) ]] || fail 'usage: project_setup.sh <init|update|uninstall> <dir> [--diff]'
    cd -- "$2"
    exec {lock}<.
    flock -n "$lock" || fail 'Another fleet init, update or uninstall is running in this checkout.'
    "$1"
}

main "$@"
