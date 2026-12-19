#!/usr/bin/env bash
# Set up the Git checkout <dir> for Fleet (init) or take Fleet out of it again (uninstall).
# Usage: project_setup.sh <init|uninstall> <dir>
# Nothing is committed. Everything this script writes or deletes is in the fixed lists below; the record
# .fleet/installed.json (repository content, not trusted) can only narrow what uninstall removes.
# Order: lock, check, stage whole files in .fleet/.tmp, write the record, then one `mv` per file, so a run
# that is killed leaves whole files and can be repeated or removed.
set -euo pipefail

script=$(realpath -e -- "${BASH_SOURCE[0]}")
engine=${script%/*/*}
tpl=$engine/templates/project
version=${FLEET_VERSION:-unknown}

FILES=(.fleet/skills/fleet/SKILL.md .fleet/prompts/review.md .fleet/prompts/adversarial.md .fleet/VERSION)
LINKS=(.claude/skills/fleet .agents/skills/fleet)
LINK_TARGET=../../.fleet/skills/fleet
DIRS=(.fleet .fleet/skills .fleet/skills/fleet .fleet/prompts .claude .claude/skills .agents .agents/skills)
NAMES=(CLAUDE.md AGENTS.md)
RECORD=.fleet/installed.json
STAGE=.fleet/.tmp

fail() { printf 'fleet: %s\n' "$*" >&2; exit 2; }

# What the record says init created. Keys are paths from the lists above and nothing else.
declare -A rec_file=() rec_link=() rec_dir=() rec_ilink=() rec_bcreated=() rec_bnl=() rec_bsha=()
have_record=0
put_kind=() put_rel=() put_arg=()
kept=() removed=()

template() {
    case $1 in
        .fleet/VERSION) printf '%s\n' "$version" ;;
        .fleet/skills/fleet/SKILL.md) cat -- "$tpl/SKILL.md" ;;
        *) cat -- "$tpl/${1##*/}" ;;
    esac
}

template_sha() { local sum; sum=$(template "$1" | sha256sum); printf '%s\n' "${sum%% *}"; }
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

fleet_blank() { [[ -d .fleet && ! -L .fleet && $(ls -A .fleet) == .tmp ]]; }

json_list() { jq -nc '$ARGS.positional' --args -- "$@"; }

load_record() {
    local kind a b c d tsv
    [[ -e $RECORD || -L $RECORD ]] || return 0
    [[ -f $RECORD && ! -L $RECORD ]] && (( $(stat -c %s -- "$RECORD") <= 65536 )) ||
        fail "$RECORD is not a small regular file; fix or delete it"
    tsv=$(jq -rs --argjson f "$(json_list "${FILES[@]}")" --argjson l "$(json_list "${LINKS[@]}")" \
        --argjson d "$(json_list "${DIRS[@]}")" --argjson n "$(json_list "${NAMES[@]}")" '
        def inside($a): . as $x | $a | any(.[]; . == $x);
        def names($a): type == "object" and all(keys[]; inside($a));
        def paths($a): type == "array" and all(.[]; type == "string" and inside($a));
        if length == 1 and (.[0] | type == "object" and (keys | sort) ==
               ["blocks", "dirs", "files", "instruction_links", "links", "version"]
               and .version == 1
               and (.files | names($f)) and all(.files[]; type == "string" and test("^[0-9a-f]{64}$"))
               and (.links | paths($l)) and (.dirs | paths($d)) and (.instruction_links | paths($n))
               and (.blocks | names($n))
               and all(.blocks[]; type == "object" and (keys | sort) == ["created", "newlines", "sha256"]
                       and (.created | type == "boolean") and (.newlines | IN(0, 1, 2))
                       and (.sha256 | type == "string" and test("^[0-9a-f]{64}$"))))
        then .[0] | (.files | to_entries[] | "file\t\(.key)\t\(.value)"),
            (.links[] | "link\t\(.)"), (.dirs[] | "dir\t\(.)"),
            (.blocks | to_entries[] | "block\t\(.key)\t\(.value.created)\t\(.value.newlines)\t\(.value.sha256)"),
            (.instruction_links[] | "ilink\t\(.)")
        else error("invalid") end' -- "$RECORD") || fail "$RECORD is not a valid Fleet record; fix or delete it"
    have_record=1
    while IFS=$'\t' read -r kind a b c d; do
        case $kind in
            file) rec_file[$a]=$b ;;
            link) rec_link[$a]=1 ;;
            dir) rec_dir[$a]=1 ;;
            block) rec_bcreated[$a]=$b rec_bnl[$a]=$c rec_bsha[$a]=$d ;;
            ilink) rec_ilink[$a]=1 ;;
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
    } | LC_ALL=C sort | jq -SRn '[inputs | split("\t")] as $r | {
        version: 1,
        files: ([$r[] | select(.[0] == "file") | {key: .[1], value: .[2]}] | from_entries),
        links: [$r[] | select(.[0] == "link") | .[1]],
        dirs: [$r[] | select(.[0] == "dir") | .[1]],
        blocks: ([$r[] | select(.[0] == "block") | {key: .[1], value: {created: (.[2] == "true"), newlines: (.[3] | tonumber), sha256: .[4]}}] | from_entries),
        instruction_links: [$r[] | select(.[0] == "ilink") | .[1]]}'
}

# find_block <file>: sets blk_s and blk_e to the marker lines (0 when there is no block). Fails when the
# markers are repeated, unmatched, out of order or not whole lines (a trailing CR is allowed).
find_block() {
    local f=$1 cr=$'\r' loose_s loose_e
    local -a sa ea
    blk_s=0 blk_e=0
    loose_s=$(LC_ALL=C grep -acF 'fleet:start' -- "$f" || true)
    loose_e=$(LC_ALL=C grep -acF 'fleet:end' -- "$f" || true)
    mapfile -t sa < <(LC_ALL=C grep -anE "^<!-- fleet:start -->${cr}?\$" -- "$f" | cut -d: -f1 || true)
    mapfile -t ea < <(LC_ALL=C grep -anE "^<!-- fleet:end -->${cr}?\$" -- "$f" | cut -d: -f1 || true)
    (( ${#sa[@]} == loose_s && ${#ea[@]} == loose_e && loose_s == loose_e && loose_s <= 1 )) || return 1
    if (( loose_s == 1 )); then
        blk_s=${sa[0]} blk_e=${ea[0]}
        (( blk_s < blk_e )) || return 1
    fi
    return 0
}

# block_sha <file> <first line> <last line>: line endings do not count as an edit.
block_sha() { local sum; sum=$(sed -n "$2,$3p" -- "$1" | tr -d '\r' | sed '$a\' | sha256sum); printf '%s\n' "${sum%% *}"; }

# ---- init: check, then plan ----

plan_files() {
    local rel want
    for rel in "${FILES[@]}"; do
        safe_parents "$rel" || fail "Refusing: a symbolic link or file is in the way of $rel"
        want=$(template_sha "$rel")
        if [[ -L $rel ]]; then
            fail "Refusing: $rel is a symbolic link"
        elif [[ ! -e $rel ]]; then
            rec_file[$rel]=$want
            put_kind+=(file) put_rel+=("$rel") put_arg+=("")
        elif [[ ! -f $rel ]]; then
            fail "Refusing: $rel is not a regular file"
        elif template "$rel" | cmp -s - "$rel"; then
            [[ -z ${rec_file[$rel]-} ]] || rec_file[$rel]=$want
        elif [[ -z ${rec_file[$rel]-} ]]; then
            fail "Refusing: $rel exists with other content and Fleet did not create it"
        elif [[ $(file_sha "$rel") == "${rec_file[$rel]}" ]]; then
            kept+=("$rel (from another Fleet version, left alone)")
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
            file) template "${put_rel[i]}" >"$s" ;;
            link | ilink) ln -s -- "${put_arg[i]}" "$s" ;;
            create) cat -- "$tpl/block.md" >"$s" ;;
            append)
                cp -p -- "${put_rel[i]}" "$s"
                for ((n = 0; n < put_arg[i]; n++)); do printf '\n' >>"$s"; done
                cat -- "$tpl/block.md" >>"$s" ;;
        esac
    done
}

show_plan() {
    local i rel
    for i in "${!put_kind[@]}"; do
        rel=${put_rel[i]}
        case ${put_kind[i]} in
            link | ilink) printf 'new link %s -> %s\n' "$rel" "${put_arg[i]}" ;;
            append) diff -u --label "a/$rel" --label "b/$rel" -- "$rel" "$STAGE/$i" || true ;;
            *) diff -u --label /dev/null --label "b/$rel" -- /dev/null "$STAGE/$i" || true ;;
        esac
    done
}

warn_ignored() {
    local rel ignored=()
    for rel in "${put_rel[@]}" "$RECORD"; do
        git check-ignore -q --no-index -- "$rel" 2>/dev/null && ignored+=("$rel") || true
    done
    (( ${#ignored[@]} == 0 )) ||
        printf 'fleet: warning: Git ignores %s; other checkouts will not get them.\n' "${ignored[*]}" >&2
}

init() {
    local i
    for i in .fleet .claude .agents; do
        [[ ! -L $i ]] || fail "Refusing: $i is a symbolic link"
        [[ ! -e $i || -d $i ]] || fail "Refusing: $i is not a directory"
    done
    load_record
    plan_files
    plan_links
    plan_instructions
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
            return 0
        fi
    fi
    warn_ignored
    stage_all
    record_json >"$STAGE/record"
    show_plan
    mv -T -- "$STAGE/record" "$RECORD"
    for i in "${!put_kind[@]}"; do
        [[ ${put_rel[i]} != */* ]] || mkdir -p -- "${put_rel[i]%/*}"
        mv -T -- "$STAGE/$i" "${put_rel[i]}"
    done
    rm -rf -- "$STAGE"
    echo 'Fleet is set up here. Nothing was committed.'
    report_kept
}

report_kept() {
    local k
    for k in "${kept[@]}"; do printf '  kept: %s\n' "$k"; done
}

# ---- uninstall ----

remove_block() {
    local name=$1 n=${rec_bnl[$1]} pre=$STAGE/pre post=$STAGE/post new=$STAGE/new
    [[ -f $name && ! -L $name ]] || { unset "rec_bcreated[$name]" "rec_bnl[$name]" "rec_bsha[$name]"; return 0; }
    if ! find_block "$name"; then
        kept+=("$name (fleet markers are broken)")
        return 0
    fi
    if (( blk_s == 0 )); then
        unset "rec_bcreated[$name]" "rec_bnl[$name]" "rec_bsha[$name]"
        return 0
    fi
    if [[ $(block_sha "$name" "$blk_s" "$blk_e") != "${rec_bsha[$name]}" ]]; then
        kept+=("$name (the fleet block was edited)")
        return 0
    fi
    fresh_stage
    head -n "$((blk_s - 1))" -- "$name" >"$pre"
    tail -n "+$((blk_e + 1))" -- "$name" >"$post"
    if (( n > 0 && $(stat -c %s -- "$pre") >= n )) &&
       tail -c "$n" -- "$pre" | cmp -s - <(head -c "$n" /dev/zero | tr '\0' '\n'); then
        truncate -s "-$n" -- "$pre"
    fi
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

uninstall() {
    local rel i d sum remaining
    [[ ! -L .fleet ]] || fail "Refusing: .fleet is a symbolic link"
    if [[ ! -e $RECORD && ! -L $RECORD ]]; then
        if fleet_blank; then
            rm -rf -- "$STAGE"
            rmdir -- .fleet
            echo 'Removed the leftovers of an unfinished init.'
        else
            echo 'Fleet is not set up here; nothing to remove.'
        fi
        return 0
    fi
    load_record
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
        elif [[ $(file_sha "$rel") == "${rec_file[$rel]}" ]]; then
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
    remaining=$(( ${#rec_file[@]} + ${#rec_link[@]} + ${#rec_ilink[@]} + ${#rec_bcreated[@]} ))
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
    [[ $# == 2 && $1 == @(init|uninstall) ]] || fail 'usage: project_setup.sh <init|uninstall> <dir>'
    cd -- "$2"
    exec {lock}<.
    flock -n "$lock" || fail 'Another fleet init or uninstall is running in this checkout.'
    "$1"
}

main "$@"
