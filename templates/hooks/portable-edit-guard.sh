#!/usr/bin/env bash
# Edit guard: a PreToolUse hook that runs before a CLI edits a file and refuses edits that would
# land in the wrong place.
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
# Any malformed payload, unknown tool, or failure also refuses the edit (fail closed).
# Exit 2 (or an agy "deny" reply) blocks the edit and shows the reason to the CLI. For an edit
# inside a linked worktree of this repository, Claude Code gets an "allow" decision so the user
# is not prompted again for it.
#
# Installed into a project by scripts/install-hooks.py, which copies this file unchanged and
# registers it in .claude/settings.json, .codex/hooks.json and .agents/hooks.json.
agy_mode=0
for arg in "$@"; do
    [[ "$arg" == "--agy" ]] && agy_mode=1
done

fail_hook() {
    if (( agy_mode )); then
        printf '{"decision":"deny","reason":"Blocked: %s"}\n' "$1"
        exit 0
    fi
    printf 'Blocked: %s\n' "$1" >&2
    exit 2
}

code=$(cat <<'PY'
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HEADER = re.compile(r"\*\*\* (Add File|Update File|Delete File): (.+)")
AGY_TOOLS = {"write_file": "Path", "edit_file": "Path"}
CLAUDE_TOOLS = {"Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}


def patch_paths(patch):
    # Yield every file an apply_patch block adds, updates, deletes, or moves to. Anything that is
    # not a well-formed patch raises, so a malformed patch is refused instead of skipped.
    if not isinstance(patch, str):
        raise ValueError("expected an apply_patch block with file operations")
    lines = patch.strip().replace("\r\n", "\n").split("\n")
    if len(lines) < 3 or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        raise ValueError("expected an apply_patch block with file operations")

    operation = None
    at_start = False
    for line in lines[1:-1]:
        if header := HEADER.fullmatch(line.strip()):
            operation = header[1]
            at_start = True
            yield header[2].strip()
            continue
        if operation == "Update File":
            if at_start and line.strip().startswith("*** Move to: "):
                yield line.strip().removeprefix("*** Move to: ").strip()
            elif not (line.startswith((" ", "+", "-", "@@ ")) or line in ("@@", "*** End of File", "")):
                raise ValueError("invalid update line in apply_patch")
        elif operation != "Add File" or not line.startswith("+"):
            raise ValueError("invalid file operation in apply_patch")
        at_start = False


def check_target(candidate, root, git_env):
    name = candidate.name
    if (name.startswith((".env", "secrets", "credentials", "id_rsa", "id_ed25519"))
        or name in (".npmrc", ".pypirc")
        or name.endswith((".env", ".key", ".pem", ".p12", ".pfx"))
        or any(part.startswith(("secrets", "credentials")) for part in candidate.parts)):
        raise ValueError(f"{candidate} is a secret path")
    if not candidate.is_relative_to(root):
        return

    parts = candidate.relative_to(root).parts
    is_note = parts[:1] == (".trees",) and (
        len(parts) == 2 or (len(parts) >= 3 and parts[1] == "briefs"))
    if is_note and len(parts) >= 3 and os.path.lexists(root / ".trees" / "briefs" / ".git"):
        is_note = False  # .trees/briefs is a worktree: validate it like any other
    if is_note:
        if not candidate.name.endswith(".md"):
            raise ValueError(f"{candidate} is not a Markdown note in .trees/")
        current = root / ".trees"
        for part in (None,) + parts[1:]:
            if part is not None:
                current = current / part
            if current.is_symlink():
                raise ValueError(f"{current} is a symlink")
            # A repository nested below briefs/ has its own ignore rules and tracked files.
            if current != candidate and os.path.lexists(current / ".git"):
                raise ValueError(f"{current} is a Git repository, not a notes directory")
        # Without --no-index, a tracked file counts as not ignored, so a tracked note is refused.
        ignored = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "-q", "--", "/".join(parts)],
            env=git_env, capture_output=True,
        )
        if ignored.returncode != 0:
            raise ValueError(f"{candidate} is not ignored by Git")
        return
    if len(parts) < 3 or parts[0] != ".trees":
        raise ValueError(f"{candidate} is in the primary checkout. Edit in a linked worktree")
    trees = root / ".trees"
    worktree = trees / parts[1]
    gitfile = worktree / ".git"
    if trees.is_symlink() or worktree.is_symlink() or gitfile.is_symlink() or not gitfile.is_file():
        raise ValueError(f"{worktree} is not a linked worktree")
    result = subprocess.check_output(
        ["git", "-C", str(worktree), "rev-parse", "--path-format=absolute",
         "--show-toplevel", "--git-common-dir"],
        text=True, env=git_env,
    )
    if [Path(line).resolve() for line in result.splitlines()] != [worktree, root / ".git"]:
        raise ValueError(f"{worktree} belongs to a different repository")


args = sys.argv[2:]
agy_mode = "--agy" in args

try:
    if args not in ([], ["--agy"]):
        raise ValueError("unexpected hook arguments")
    payload = json.load(sys.stdin)
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object payload")
    # The edit target can be relative, so it is resolved against the cwd the CLI reports.
    cwd_raw = payload["cwd"]
    if not isinstance(cwd_raw, str) or "\0" in cwd_raw:
        raise ValueError("expected an absolute payload cwd")
    cwd = Path(cwd_raw)
    if not cwd.is_absolute():
        raise ValueError("expected an absolute payload cwd")

    if agy_mode:
        tool_call = payload["toolCall"]
        if not isinstance(tool_call, dict):
            raise ValueError("expected a toolCall object")
        tool = tool_call["name"]
        tool_input = tool_call["args"]
        if not isinstance(tool_input, dict):
            raise ValueError("expected a toolCall.args object")
        field = AGY_TOOLS[tool]
        paths = [tool_input[field]]
    else:
        tool = payload["tool_name"]
        tool_input = payload["tool_input"]
        if not isinstance(tool_input, dict):
            raise ValueError("expected a tool_input object")
        if tool == "apply_patch":
            paths = list(patch_paths(tool_input["command"]))
        else:
            field = CLAUDE_TOOLS[tool]
            paths = [tool_input[field]]

    if not paths or any(not isinstance(path, str) or not path.strip() or "\0" in path for path in paths):
        raise ValueError("expected a nonempty edit target")

    # Locate the primary checkout from this script's own repository, not from the cwd. Clearing the
    # GIT_* variables stops the caller's environment from pointing git at another repository.
    git_env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        git_env.pop(name, None)
    common_dir = Path(subprocess.check_output(
        ["git", "-C", str(Path(sys.argv[1]).resolve().parent),
         "rev-parse", "--path-format=absolute", "--git-common-dir"],
        text=True, env=git_env,
    ).rstrip("\n")).resolve(strict=True)
    root = Path(sys.argv[1]).resolve().parents[2]
    if common_dir != root / ".git":
        # A copy of this script in a worktree resolves to that checkout, but
        # Git reports the shared directory in the primary checkout.
        if root.parent.name != ".trees" or common_dir != root.parent.parent / ".git":
            raise ValueError("could not locate the primary checkout")
    root = common_dir.parent
    # Check each path as written and as resolved (symlinks followed); both must pass.
    for path in paths:
        target = cwd / path
        candidates = {Path(os.path.abspath(target)), target.resolve()}
        if path.startswith("~") and (expanded := Path(os.path.expanduser(path))).is_absolute():
            candidates.update({Path(os.path.abspath(expanded)), expanded.resolve()})
        for candidate in candidates:
            check_target(candidate, root, git_env)

    if agy_mode:
        print("{}")
except Exception as error:
    if agy_mode:
        print(json.dumps({"decision": "deny", "reason": f"Blocked: {error}"}))
        sys.exit(0)
    print(f"Blocked: {error}", file=sys.stderr)
    sys.exit(2)
PY
) || fail_hook "hook script failed"

python3 -c "$code" "$0" "$@" || fail_hook "hook execution failed"
