#!/usr/bin/env bash
# Check tracked Markdown for broken local links and potentially stale wording.
#
# Usage: check_refs.sh [project]
#
# The project (default: the current directory) is what is scanned and the boundary for links.
# Prints "BROKEN (n)" and "MAYBE OLD (n)" with their entries. Needs Bash 5.2+, Git and jq 1.8.1+.
# Exit 0 if nothing is broken, 1 if something is, 2 on an error (reason on stderr).
set -u -o pipefail
set -f
export LC_ALL=C
unset CDPATH

fail() {
    printf 'check_refs.sh: %s\n' "$1" >&2
    exit 2
}

# jq does the text work for one document. It prints NUL-separated records of six fields:
#   A doc "" name "" ""            a heading anchor
#   L doc line target path frag    a local link (path and frag percent-decoded)
#   M doc line text "" ""          a line with possibly stale wording
read -r -d '' program <<'JQ'
def lines: split("\n") | (if length > 0 and .[-1] == "" then .[:-1] else . end) | map(sub("\r$"; ""));

def lower: explode | map(
  if (. >= 65 and . <= 90) or (. >= 192 and . <= 222 and . != 215)
     or (. >= 913 and . <= 939 and . != 930) or (. >= 1040 and . <= 1071) then . + 32
  elif . >= 1024 and . <= 1039 then . + 80
  elif ((. >= 256 and . <= 311) or (. >= 330 and . <= 375)) and . % 2 == 0 then . + 1
  elif ((. >= 313 and . <= 328) or (. >= 377 and . <= 382)) and . % 2 == 1 then . + 1
  else . end) | implode;

# A run of escapes that is malformed, not UTF-8 or a NUL stays as it is.
def decode: gsub("(?<run>(?:%[0-9A-Fa-f]{2})+)";
  .run as $run | (try ($run | @urid) catch $run) | if contains("\u0000") then $run else . end);

def blocks: reduce (lines | to_entries[]) as $e ({fence: "", out: []};
    .fence as $open
    | ($e.value | capture("^ {0,3}(?<f>`{3,}|~{3,})(?<rest>.*)$") // null) as $m
    | if $open != "" then
        if $m and ($m.f | startswith($open)) and ($m.rest | test("^\\s*$")) then .fence = "" else . end
      elif $m then .fence = $m.f
      else .out += [{n: ($e.key + 1), t: $e.value}] end) | .out;

def anchors: reduce (.[].t | capture("^ {0,3}#{1,6}\\s+(?<h>.+?)(?:\\s+#+)?$").h) as $h ({names: {}, list: []};
    ($h | gsub("\\[(?<x>[^\\]]+)\\]\\([^)]+\\)"; .x) | lower | gsub("[^\\p{L}\\p{N}_ -]"; "") | gsub(" "; "-")) as $base
    | .names as $names
    | ({c: $base, i: 0} | until(.c as $c | $names | has($c) | not; .i += 1 | .c = $base + "-" + (.i | tostring)) | .c) as $name
    | .names[$name] = true | .list += [$name]) | .list[];

def destination: "(?<target><[^>]+>|[^\\s)]+)";
def stale: "\\b20\\d\\d-\\d\\d-\\d\\d\\b|\\b\\d{1,3}(?:,\\d{3})+\\b|\\b(?:as of|so far|not yet|still)\\b";

blocks as $ls
| ($ls | anchors | ["A", $doc, "", ., "", ""][]),
  ($ls[] | .n as $n | .t as $line
   | ($line | gsub("(`+).*?\\1"; "")) as $body
   | (([$body | capture("\\[[^\\]\\n]*\\]\\(\\s*" + destination; "g")]
        + [$body | capture("^ {0,3}\\[[^\\]\\n]+\\]:\\s*" + destination)])[]
       | (.target | ltrimstr("<") | rtrimstr(">")) as $t
       | if ($t | test("^[A-Za-z][A-Za-z0-9+.-]*:")) or ($t | startswith("//")) then empty
         else ($t | capture("^(?<p>[^#?]*)(?:\\?(?<q>[^#]*))?(?:#(?<f>.*))?$")) as $u
           | "L", $doc, ($n | tostring), $t, ($u.p | decode), (($u.f // "") | decode)
         end),
      (if $body | test(stale; "i") then
         "M", $doc, ($n | tostring), ($line | gsub("^\\s+|\\s+$"; "") | .[:140]), "", ""
       else empty end))
JQ

(($# <= 1)) || fail 'usage: check_refs.sh [project]'
project=${1:-.}
[[ -d "$project" ]] || fail "not a directory: $project"
root=$(cd -P -- "$project" && pwd -P) || fail "cannot enter $project"
command -v git >/dev/null || fail 'git is required'
command -v jq >/dev/null || fail 'jq is required'

tmp=$(mktemp -d) || fail 'cannot make a temporary directory'
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

git -C "$root" ls-files -z -- . >"$tmp/files" 2>"$tmp/err" || fail "git ls-files failed: $(<"$tmp/err")"
sort -z <"$tmp/files" >"$tmp/sorted" || fail 'sort failed'
mapfile -d '' -t tracked <"$tmp/sorted"

declare -A is_tracked=() is_dir=([.]=1) is_doc=() anchor=() symlinked=()
docs=()
broken=()

# Is project-relative $1, or a directory on the way to it, a symlink?
through_symlink() {
    local at=$1
    while [[ ! -L "$root/$at" ]]; do
        [[ $at == */* ]] || return 1
        at=${at%/*}
    done
}

for path in "${tracked[@]}"; do
    is_tracked[$path]=1
    dir=$path
    while [[ $dir == */* ]]; do
        dir=${dir%/*}
        [[ -z ${is_dir[$dir]+x} ]] || break
        is_dir[$dir]=1
    done
    [[ ${path,,} == *.md ]] || continue
    ! through_symlink "$path" || continue
    if [[ -f "$root/$path" ]]; then
        docs+=("$path")
        is_doc[$path]=1
    else
        broken+=("$path: missing tracked Markdown file")
    fi
done

: >"$tmp/records"
for path in "${docs[@]}"; do
    jq -R -s --raw-output0 --arg doc "$path" "$program" "$root/$path" >>"$tmp/records" 2>"$tmp/err" ||
        fail "jq failed on $path: $(<"$tmp/err")"
done
mapfile -d '' -t records <"$tmp/records"
((${#records[@]} % 6 == 0)) || fail 'jq printed a broken record'

for ((i = 0; i < ${#records[@]}; i += 6)); do
    [[ ${records[i]} != A ]] || anchor["${records[i + 1]}#${records[i + 3]}"]=1
done

# Set REPLY to the project-relative path of $1, or fail if it goes above the project.
normalize() {
    local part
    local -a out=()
    local IFS=/
    for part in $1; do
        case $part in
            . | '') ;;
            ..)
                ((${#out[@]})) || return 1
                unset "out[${#out[@]}-1]"
                ;;
            *) out+=("$part") ;;
        esac
    done
    REPLY="${out[*]}"
    [[ -n "$REPLY" ]] || REPLY=.
}

# Succeed if the real location of project-relative $1 stays inside the project.
stays_inside() {
    local path=$1 prefix= part real
    local -a parts
    local IFS=/
    [[ -z ${symlinked[$path]+x} ]] || return "${symlinked[$path]}"
    symlinked[$path]=0
    for part in $path; do
        prefix=${prefix:+$prefix/}$part
        if [[ -L "$root/$prefix" ]]; then
            real=$(realpath -m -- "$root/$path") || fail "realpath failed on $path"
            [[ $real == "$root" || $real == "$root"/* ]] || symlinked[$path]=1
            break
        fi
    done
    return "${symlinked[$path]}"
}

maybe=()
for ((i = 0; i < ${#records[@]}; i += 6)); do
    doc=${records[i + 1]} line=${records[i + 2]}
    case ${records[i]} in
        M) maybe+=("$doc:$line: ${records[i + 3]}") ;;
        L)
            target=${records[i + 3]} rel=${records[i + 4]} fragment=${records[i + 5]}
            resolved=$doc
            if [[ -n $rel ]]; then
                if [[ $rel == /* ]]; then
                    full=$rel
                elif [[ $doc == */* ]]; then
                    full=${doc%/*}/$rel
                else
                    full=$rel
                fi
                if ! normalize "$full" || ! stays_inside "$REPLY"; then
                    broken+=("$doc:$line: link escapes the project: $target")
                    continue
                fi
                resolved=$REPLY
            fi
            if [[ ( -z ${is_tracked[$resolved]+x} && -z ${is_dir[$resolved]+x} ) || ! -e "$root/$resolved" ]]; then
                broken+=("$doc:$line: missing link destination $target")
            elif [[ -n $fragment && -n ${is_doc[$resolved]+x} && -z ${anchor["$resolved#$fragment"]+x} ]]; then
                broken+=("$doc:$line: missing heading $target")
            fi
            ;;
    esac
done

printf 'BROKEN (%d)\n' "${#broken[@]}"
((${#broken[@]} == 0)) || printf '%s\n' "${broken[@]}"
printf 'MAYBE OLD (%d)\n' "${#maybe[@]}"
((${#maybe[@]} == 0)) || printf '%s\n' "${maybe[@]}"
((${#broken[@]} == 0))
