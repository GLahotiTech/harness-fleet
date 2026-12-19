#!/usr/bin/env bash
# Installs Fleet for the current user, or removes it with --uninstall.
#   ~/.local/bin/fleet -> ~/.local/share/fleet/current/bin/fleet
#   ~/.local/share/fleet/current -> <version>, next to the other version directories and the
#   record `.installed`, which names every directory this install created. `.stage`, `.current.tmp`
#   and `.installed.tmp` there are reserved for a run in progress, and a later run removes them.
# Run from a clone it installs that clone's HEAD. Otherwise it installs the latest release.
# --latest (`fleet update`) always installs the latest release, and needs an existing install.
# An install also puts ~/.local/bin on PATH, with one marked line in the startup file of the login shell,
# unless it is there already or FLEET_NO_MODIFY_PATH is set. --uninstall removes exactly that line.
# Everything is in functions and `main` is the last line, so a cut-off download runs nothing.
set -euo pipefail

# FLEET_REPO_URL is for the tests.
REPO_URL=${FLEET_REPO_URL:-https://github.com/GLahotiTech/harness-fleet.git}
VERSION_RE='^(v[0-9]+\.[0-9]+\.[0-9]+|git-[0-9a-f]{12})$'

die() {
    printf 'install.sh: %s\n' "$*" >&2
    exit 1
}

usage() {
    printf 'Usage: install.sh [--latest | --uninstall]\n'
}

# Children must not keep the lock open after this script ends.
nolock() {
    "$@" {lock_fd}<&-
}

init_state() {
    stage='' tmplink='' version='' commit='' old_current=''
    switch_done=0 link_created=0 version_created=0 record_created=0 record_touched=0
    created_dirs=() rec_versions=() rec_dirs=() saved_versions=() saved_dirs=()
}

# Sets apt_line to the command that installs every missing package, or to nothing. Fleet never runs it.
find_packages() {
    local pair packages=()
    for pair in git:git flock:util-linux timeout:coreutils jq:jq bwrap:bubblewrap; do
        command -v "${pair%%:*}" >/dev/null || packages+=("${pair#*:}")
    done
    apt_line=
    ((${#packages[@]} == 0)) || apt_line="sudo apt-get update && sudo apt-get install ${packages[*]}"
}

setup_env() {
    [[ ${HOME-} == /* && -d $HOME ]] || die 'HOME must be the absolute path of a directory'
    find_packages
    if [[ $mode != uninstall ]] && ! { command -v git && command -v flock; } >/dev/null; then
        die "some packages are missing. Install them, then run this again:
  $apt_line"
    fi
    command -v git >/dev/null || die 'git is required'
    command -v flock >/dev/null || die 'flock is required'
    bindir=$HOME/.local/bin
    base=$HOME/.local/share/fleet
    link=$bindir/fleet
    record=$base/.installed
    link_target=$base/current/bin/fleet
    export GIT_TERMINAL_PROMPT=0
    local v
    for v in $(git rev-parse --local-env-vars); do
        unset "$v"
    done
}

take_lock() {
    exec {lock_fd}<"$HOME" || die "cannot open $HOME"
    flock -n "$lock_fd" || die 'another Fleet install, update or uninstall is running'
}

# Fills rec_versions and rec_dirs. Fails on anything the install would not have written.
read_record() {
    rec_versions=() rec_dirs=()
    local line first=1
    while IFS= read -r line || [[ -n $line ]]; do
        if ((first)); then
            [[ $line == 'fleet-install 1' ]] || return 1
            first=0
            continue
        fi
        case $line in
            'version '*)
                [[ ${line#version } =~ $VERSION_RE ]] || return 1
                rec_versions+=("${line#version }")
                ;;
            'dir '*)
                case ${line#dir } in
                    .local | .local/bin | .local/share | .local/share/fleet) rec_dirs+=("${line#dir }") ;;
                    *) return 1 ;;
                esac
                ;;
            *) return 1 ;;
        esac
    done <"$record"
    ((first == 0))
}

# Some callers run without errexit, so a failed write must not reach the mv. The temporary file is
# removed first, so that a link with its name is not followed.
write_record() {
    local tmp=$base/.installed.tmp item text='fleet-install 1'
    for item in "${rec_dirs[@]}"; do text+=$'\n'"dir $item"; done
    for item in "${rec_versions[@]}"; do text+=$'\n'"version $item"; done
    rm -f -- "$tmp" && printf '%s\n' "$text" >"$tmp" && mv -f -- "$tmp" "$record"
}

is_recorded() {
    local item
    for item in "${rec_versions[@]}"; do
        [[ $item != "$1" ]] || return 0
    done
    return 1
}

link_is_ours() {
    [[ -L $link && $(readlink -- "$link") == "$link_target" ]]
}

# Is there nothing in the base, or only the first record of an install that was killed writing it?
base_is_unused() {
    local entries
    entries=$(ls -A -- "$base") || return 1
    [[ -z $entries || ($entries == .installed.tmp && -f $base/.installed.tmp && ! -L $base/.installed.tmp) ]]
}

# Refuses, before any download or write, anything that is not absent or ours.
check_state() {
    local p
    for p in .local .local/bin .local/share; do
        if [[ -L $HOME/$p && ! -e $HOME/$p ]]; then die "$HOME/$p is a dangling link; leaving it alone"; fi
        [[ ! -e $HOME/$p || -d $HOME/$p ]] || die "$HOME/$p is not a directory; leaving it alone"
    done
    if [[ -L $base ]]; then die "$base is a link; leaving it alone"; fi
    [[ ! -e $base || -d $base ]] || die "$base is not a directory; leaving it alone"
    if [[ -d $base ]] && ! base_is_unused; then
        [[ -f $record && ! -L $record ]] || die "$base exists and is not a Fleet install; leaving it alone"
        read_record || die "the record $record is damaged; leaving everything alone"
        if [[ -L $base/current ]]; then
            old_current=$(readlink -- "$base/current")
            { [[ $old_current =~ $VERSION_RE ]] && is_recorded "$old_current"; } ||
                die "$base/current is not one of ours; leaving it alone"
        elif [[ -e $base/current ]]; then
            die "$base/current is not a link; leaving it alone"
        fi
    fi
    if [[ -L $link ]]; then
        link_is_ours || die "$link is a different link; leaving it alone"
    elif [[ -e $link ]]; then
        die "$link already exists; leaving it alone"
    fi
}

# Sets clone_dir when this script is the one in a Git clone that tracks it.
find_clone() {
    clone_dir=
    local src=${BASH_SOURCE[0]-} dir top
    [[ -n $src && -f $src ]] || return 0
    dir=$(cd -- "$(dirname -- "$src")" && pwd -P) || return 0
    top=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null) || return 0
    [[ $top == "$dir" ]] || return 0
    git -C "$dir" ls-files --error-unmatch -- install.sh bin/fleet >/dev/null 2>&1 || return 0
    clone_dir=$dir
}

# Sets ref to the highest vX.Y.Z tag, or main if there is none, and ref_commit to its full commit.
# A failed listing is an error.
resolve_release() {
    local out
    out=$(nolock git ls-remote --tags -- "$REPO_URL") || die "cannot list the releases of $REPO_URL"
    ref=$(printf '%s\n' "$out" |
        sed -n 's|.*[[:space:]]refs/tags/\(v[0-9]\+\.[0-9]\+\.[0-9]\+\)$|\1|p' |
        LC_ALL=C sort -V | tail -n 1)
    if [[ -n $ref ]]; then
        # An annotated tag lists its own object and, peeled with ^{}, its commit.
        ref_commit=$(printf '%s\n' "$out" | awk -v r="refs/tags/$ref" '$2 == r "^{}" {p = $1} $2 == r {t = $1} END {print p ? p : t}')
    else
        ref=main
        ref_commit=$(nolock git ls-remote -- "$REPO_URL" refs/heads/main | awk '{print $1}') || ref_commit=
        [[ -n $ref_commit ]] || die "cannot find main in $REPO_URL"
    fi
}

# Update: the install must exist, and nothing is written when it already has the latest commit.
check_update() {
    [[ -L $base/current ]] ||
        die 'Fleet is not installed. Install it with: curl -fsSL https://raw.githubusercontent.com/GLahotiTech/harness-fleet/main/install.sh | bash'
    resolve_release
    if [[ -f $base/current/VERSION && $(sed -n 2p -- "$base/current/VERSION") == "$ref_commit" ]]; then
        echo "Fleet $old_current is already current."
        exit 0
    fi
}

make_dirs() {
    local p
    for p in .local .local/bin .local/share .local/share/fleet; do
        [[ -d $HOME/$p ]] && continue
        mkdir -- "$HOME/$p"
        created_dirs+=("$p")
    done
    saved_versions=("${rec_versions[@]}")
    saved_dirs=("${rec_dirs[@]}")
    if [[ -f $record ]]; then
        ((${#created_dirs[@]})) || return 0
    else
        record_created=1
    fi
    record_touched=1
    rec_dirs+=("${created_dirs[@]}")
    write_record
}

# Leftovers of a killed run. We hold the lock and the record marks the base as ours.
remove_leftovers() {
    rm -rf -- "${base:?}/.stage"
    rm -f -- "$base/.current.tmp" "$base/.installed.tmp"
}

make_stage() {
    remove_leftovers
    stage=$base/.stage
    mkdir -- "$stage"
}

stage_clone() {
    commit=$(git -C "$clone_dir" rev-parse HEAD) || die "no commit in $clone_dir"
    version=$(git -C "$clone_dir" tag --points-at HEAD | { grep -E -- "$VERSION_RE" || true; } | LC_ALL=C sort -V | tail -n 1)
    [[ $version =~ $VERSION_RE ]] || version=git-${commit:0:12}
    if [[ -n $(git -C "$clone_dir" status --porcelain --untracked-files=no) ]]; then
        echo "Note: uncommitted changes in $clone_dir are not installed; only its HEAD is."
    fi
    nolock git -C "$clone_dir" archive --format=tar HEAD | tar -x -C "$stage"
}

stage_release() {
    nolock git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$ref" -- "$REPO_URL" "$stage"
    commit=$(git -C "$stage" rev-parse HEAD)
    rm -rf -- "${stage:?}/.git"
    if [[ $ref == main ]]; then version=git-${commit:0:12}; else version=$ref; fi
}

verify_stage() {
    local out
    printf '%s\n%s\n' "$version" "$commit" >"$stage/VERSION"
    chmod 755 "$stage"
    out=$(nolock "$stage/bin/fleet" --version) && [[ $out == "$version" ]] ||
        die 'the downloaded copy failed its own version check'
}

# Same files with the same contents and executable bits?
same_tree() {
    diff -r -q -- "$1" "$2" >/dev/null &&
        [[ $(cd -- "$1" && find . -type f -perm -u+x | LC_ALL=C sort) == \
            "$(cd -- "$2" && find . -type f -perm -u+x | LC_ALL=C sort)" ]]
}

# Moves the staged copy to <version>, or reuses an identical recorded one.
place_version() {
    local dest=$base/$version
    if [[ -e $dest || -L $dest ]]; then
        is_recorded "$version" && [[ -d $dest && ! -L $dest ]] && same_tree "$stage" "$dest" ||
            die "$dest already exists with other files; run 'fleet uninstall' or 'install.sh --uninstall' first"
        rm -rf -- "${stage:?}"
        stage=
        return 0
    fi
    is_recorded "$version" || rec_versions+=("$version")
    record_touched=1
    write_record
    version_created=1
    mv -T -- "$stage" "$dest"
    stage=
}

make_link() {
    link_is_ours && return 0
    link_created=1
    ln -s -- "$link_target" "$link"
}

# The commit point: after this the new version is the active one.
switch_current() {
    tmplink=$base/.current.tmp
    rm -f -- "$tmplink"
    ln -s -- "$version" "$tmplink"
    mv -fT -- "$tmplink" "$base/current"
    switch_done=1
    tmplink=
}

# Asks the disk, because a signal can arrive between the switch and the next command.
switched() {
    [[ -n $version && -L $base/current && $(readlink -- "$base/current") == "$version" ]]
}

# After the switch, failures are only warnings. Keeps the new version and the one before it.
prune_old() {
    local v kept=()
    for v in "${rec_versions[@]}"; do
        if [[ $v == "$version" || $v == "$old_current" ]]; then
            kept+=("$v")
        elif [[ -d $base/$v && ! -L $base/$v ]]; then
            rm -rf -- "${base:?}/$v" || { echo "Warning: could not remove $base/$v" >&2; kept+=("$v"); }
        elif [[ -e $base/$v || -L $base/$v ]]; then
            echo "Warning: $base/$v is not a directory; left alone" >&2
            kept+=("$v")
        fi
    done
    rec_versions=("${kept[@]}")
    write_record || echo "Warning: could not update $record" >&2
}

# Undoes what this run created, before the switch.
rollback() {
    set +e
    [[ -z $stage ]] || rm -rf -- "$stage"
    [[ -z $tmplink ]] || rm -f -- "$tmplink"
    if ((link_created)) && link_is_ours; then rm -f -- "$link"; fi
    if ((version_created)); then rm -rf -- "${base:?}/$version"; fi
    if ((record_created)); then
        rm -f -- "$record" "$base/.installed.tmp"
    elif ((record_touched)); then
        rec_versions=("${saved_versions[@]}")
        rec_dirs=("${saved_dirs[@]}")
        write_record
    fi
    local i
    for ((i = ${#created_dirs[@]} - 1; i >= 0; i--)); do
        rmdir -- "$HOME/${created_dirs[i]}" 2>/dev/null
    done
}

on_exit() {
    local rc=$?
    trap - EXIT
    if ((rc != 0 && !switch_done)) && { [[ $version == "$old_current" ]] || ! switched; }; then rollback; fi
    exit "$rc"
}

# ---- PATH ----

# The comment marks the line as Fleet's. Uninstall looks for the whole line, so never change it: an older
# install would keep its line.
RC_MARK='# added by the Fleet installer'
RC_LINE='case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac '$RC_MARK
FISH_FILE='# Written by the Fleet installer, which removes it on uninstall.
contains -- "$HOME/.local/bin" $PATH; or set -gx PATH "$HOME/.local/bin" $PATH'

# Sets rc_files to every startup file this script may have changed, and fish_file to the one it may create.
startup_files() {
    rc_files=("$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile")
    if [[ ${ZDOTDIR-} == /* && $ZDOTDIR != "$HOME" ]]; then rc_files+=("$ZDOTDIR/.zshrc"); fi
    local config=$HOME/.config
    if [[ ${XDG_CONFIG_HOME-} == /* ]]; then config=$XDG_CONFIG_HOME; fi
    fish_file=$config/fish/conf.d/fleet.fish
}

# Adds ~/.local/bin to the startup file of the login shell ($SHELL) and sets path_note to what happened.
# It creates no startup file, except its own for fish. Runs after the switch, so a failure is only a note.
add_to_path() {
    local rc last newline= when='New terminals will find fleet.'
    path_note="Add this line to the startup file of your shell: export PATH=\"\$HOME/.local/bin:\$PATH\""
    [[ -z ${FLEET_NO_MODIFY_PATH-} ]] || return 0
    startup_files
    case ${SHELL-} in
        */fish)
            path_note="Add ~/.local/bin to your PATH with: fish_add_path ~/.local/bin"
            if [[ -f $fish_file && $(<"$fish_file") == "$FISH_FILE" ]]; then
                path_note="$fish_file already adds ~/.local/bin to your PATH. New terminals will find fleet."
                return 0
            fi
            [[ -d ${fish_file%/*} && ! -e $fish_file && ! -L $fish_file ]] || return 0
            { printf '%s\n' "$FISH_FILE" >"$fish_file"; } 2>/dev/null || return 0
            path_note="Added ~/.local/bin to your PATH with $fish_file. New terminals will find fleet."
            return 0
            ;;
        */zsh) rc=$HOME/.zshrc; if [[ ${ZDOTDIR-} == /* ]]; then rc=$ZDOTDIR/.zshrc; fi ;;
        */bash) rc=$HOME/.bashrc ;;
        */sh | */dash | */ksh)
            rc=$HOME/.profile
            when='Fleet will be found after you log in again.'
            ;;
        *) return 0 ;;
    esac
    [[ -f $rc && -r $rc && -w $rc ]] || return 0
    if grep -qaxF -- "$RC_LINE" "$rc"; then
        path_note="$rc already has the Fleet line for your PATH. $when"
        return 0
    fi
    # Someone changed or switched off the line, so leave it alone.
    ! grep -qaF -- "$RC_MARK" "$rc" || return 0
    last=$(tail -c 1 -- "$rc" | od -An -tx1) || return 0
    # It must be a line of its own.
    [[ -z $last || $last == *0a ]] || newline=$'\n'
    { printf '%s%s\n' "$newline" "$RC_LINE" >>"$rc"; } 2>/dev/null || return 0
    path_note="Added ~/.local/bin to your PATH in $rc. $when"
}

# Takes Fleet's line out of <file>. The new file replaces the old one in one step, and a link stays a link.
remove_line() {
    local real tmp
    real=$(realpath -e -- "$1") && [[ -w $real ]] && tmp=$(mktemp -- "$real.fleet-XXXXXX") || return 1
    # grep gives 1 when no other line is left.
    cp -p -- "$real" "$tmp" && { grep -avxF -- "$RC_LINE" "$real" >"$tmp" || (($? == 1)); } &&
        mv -fT -- "$tmp" "$real" && return 0
    rm -f -- "$tmp"
    return 1
}

# Undoes add_to_path. A file without exactly Fleet's line is not touched and not mentioned.
remove_from_path() {
    local rc undone=0
    startup_files
    for rc in "${rc_files[@]}"; do
        [[ -f $rc && -r $rc ]] && grep -qaxF -- "$RC_LINE" "$rc" || continue
        if remove_line "$rc"; then undone=1; else left+=("the line with '$RC_MARK' in $rc (cannot write the file)"); fi
    done
    if [[ -f $fish_file && ! -L $fish_file && $(<"$fish_file") == "$FISH_FILE" ]]; then
        if rm -f -- "$fish_file"; then undone=1; else left+=("$fish_file"); fi
    fi
    ((undone)) || return 0
    removed=1
    if [[ -d $bindir && -n $(ls -A -- "$bindir") ]]; then
        echo "Took $bindir off your PATH, but other programs are in it. To keep it there, add to your startup file:"
        # shellcheck disable=SC2016
        echo '  export PATH="$HOME/.local/bin:$PATH"'
    fi
}

report() {
    local path_note= need_path=0
    echo "Installed fleet $version."
    case ":$PATH:" in
        *":$bindir:"*) ;;
        *) need_path=1 ;;
    esac
    if [[ $mode == install ]] && ((need_path)); then
        add_to_path
        echo "$path_note"
    fi
    if [[ -n $apt_line ]]; then
        echo 'Fleet needs more packages. Install them with:'
        echo "  $apt_line"
    fi
    [[ $mode == install ]] || return 0
    echo 'Next, in your project:'
    # shellcheck disable=SC2016
    ((!need_path)) || echo '  export PATH="$HOME/.local/bin:$PATH"   # only for this terminal'
    echo '  fleet init'
}

do_install() {
    check_state
    clone_dir=
    if [[ $mode == update ]]; then check_update; else find_clone; fi
    if [[ -n $clone_dir ]]; then
        echo "Installing HEAD of the clone at $clone_dir."
    else
        [[ $mode == update ]] || resolve_release
        echo "Installing $ref from $REPO_URL."
    fi
    make_dirs
    make_stage
    if [[ -n $clone_dir ]]; then stage_clone; else stage_release; fi
    verify_stage
    place_version
    make_link
    switch_current
    [[ $version == "$old_current" ]] || prune_old
    report
}

do_uninstall() {
    local left=() removed=0 installed=0 v d i e
    if [[ -L $base || (-e $base && ! -d $base) ]]; then die "$base is not a Fleet install; leaving it alone"; fi
    if [[ -d $base ]] && ! base_is_unused; then
        installed=1
        [[ -f $record && ! -L $record ]] || die "$base has no install record; leaving it alone"
        read_record || die "the record $record is damaged; leaving everything alone"
    fi
    if link_is_ours; then
        rm -f -- "$link"
        removed=1
    elif [[ -e $link || -L $link ]]; then
        left+=("$link (not ours)")
    fi
    remove_from_path
    if ((installed)); then
        removed=1
        if [[ -L $base/current ]]; then
            v=$(readlink -- "$base/current")
            if [[ $v =~ $VERSION_RE ]] && is_recorded "$v"; then rm -f -- "$base/current"; fi
        fi
        remove_leftovers
        for v in "${rec_versions[@]}"; do
            d=$base/$v
            if [[ -d $d && ! -L $d ]]; then rm -rf -- "${base:?}/$v"; fi
        done
        rm -f -- "$record"
        for ((i = ${#rec_dirs[@]} - 1; i >= 0; i--)); do
            rmdir -- "$HOME/${rec_dirs[i]}" 2>/dev/null || true
        done
        if [[ -d $base ]]; then
            while IFS= read -r e; do left+=("$base/$e"); done < <(ls -A -- "$base")
        fi
    fi
    if ((removed)); then echo 'Removed Fleet.'; else echo 'Fleet is not installed.'; fi
    if ((${#left[@]})); then
        echo 'Left in place:'
        printf '  %s\n' "${left[@]}"
    fi
    echo 'Projects keep what fleet init set up; run fleet uninstall --project in each one first.'
}

main() {
    mode=install
    case ${1-} in
        '') ;;
        --uninstall) mode=uninstall; shift ;;
        --latest) mode=update; shift ;;
        -h | --help) usage; return 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    (($# == 0)) || { usage >&2; exit 2; }
    init_state
    setup_env
    take_lock
    trap on_exit EXIT
    trap 'exit 143' TERM
    trap 'exit 130' INT
    trap 'exit 129' HUP
    if [[ $mode == uninstall ]]; then do_uninstall; else do_install; fi
}

main "$@"; exit
