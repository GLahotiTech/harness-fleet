#!/usr/bin/env python3
"""Install deny-only edit hooks in the primary checkout without discarding existing settings."""

import argparse
import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path

GUARD = Path(".claude/hooks/portable-edit-guard.sh")
FIND_ROOT = 'root=$(git rev-parse --show-toplevel 2>/dev/null) && [ -n "$root" ]'
COMMANDS = (
    (
        ".claude/settings.json",
        "hooks",
        "^(Edit|Write|NotebookEdit)$",
        f'"$CLAUDE_PROJECT_DIR/{GUARD}" || exit 2',
    ),
    (
        ".codex/hooks.json",
        "hooks",
        "^apply_patch$",
        f'{FIND_ROOT} && "$root/{GUARD}" || exit 2',
    ),
    (
        ".agents/hooks.json",
        "portable-edit-guard",
        "^(write_file|edit_file)$",
        f'{FIND_ROOT} && "$root/{GUARD}" --agy || '
        """printf '%s\\n' '{"decision":"deny","reason":"Blocked: edit guard unavailable"}'""",
    ),
)


def top_level(repo):
    env = {
        key: val
        for key, val in os.environ.items()
        if key
        not in {
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_COMMON_DIR",
        }
    }
    output = subprocess.check_output(
        ["git", "-C", repo, "rev-parse", "--show-toplevel"], env=env, text=True
    )
    return Path(output.removesuffix("\n"))


def safe_path(repo, relative):
    path = repo / relative
    for candidate in (path, *path.parents):
        if candidate == repo:
            break
        if candidate.is_symlink():
            raise ValueError(f"refusing symlink: {candidate}")
        if candidate.exists() and not (
            candidate.is_file() if candidate == path else candidate.is_dir()
        ):
            raise ValueError(f"unexpected file type: {candidate}")
    return path


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate JSON key")
    return result


def merged_settings(path, key, matcher, command):
    settings = (
        json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        if path.exists()
        else {}
    )
    if not isinstance(settings, dict):
        raise ValueError(f"{path}: expected a JSON object")
    hooks = settings.setdefault(key, {})
    if not isinstance(hooks, dict):
        raise ValueError(f"{path}: expected {key} to be an object")
    entries = hooks.setdefault("PreToolUse", [])
    if not isinstance(entries, list):
        raise ValueError(f"{path}: expected PreToolUse to be a list")
    entry = {"matcher": matcher, "hooks": [{"type": "command", "command": command}]}
    if entry in entries:
        return None
    entries.append(entry)
    return (json.dumps(settings, indent=2, ensure_ascii=False) + "\n").encode()


def write_file(path, content, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        tmp = Path(staged.name)
        try:
            staged.write(content)
            staged.close()
            tmp.chmod(mode)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def install(repo):
    if top_level(repo) != repo or not (repo / ".git").is_dir() or (repo / ".git").is_symlink():
        raise ValueError("pass the primary checkout path")
    guard = safe_path(repo, GUARD)
    guard_content = (Path(__file__).resolve().parents[1] / "templates" / "hooks" / GUARD.name).read_bytes()
    if guard.exists() and guard.read_bytes() != guard_content:
        raise ValueError(f"existing guard differs: {guard}")
    changes = []
    for relative, key, matcher, command in COMMANDS:
        path = safe_path(repo, relative)
        content = merged_settings(path, key, matcher, command)
        if content is not None:
            mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
            changes.append((path, content, mode))
    if not guard.exists() or not os.access(guard, os.X_OK):
        write_file(guard, guard_content, 0o755)
    for path, content, mode in changes:
        write_file(path, content, mode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    args = parser.parse_args()
    try:
        install(args.repo.resolve(strict=True))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"install-hooks.py: {error}\n")


if __name__ == "__main__":
    main()
