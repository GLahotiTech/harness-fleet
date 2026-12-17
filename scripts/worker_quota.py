"""Read the available quota before launching a worker task.

Usage: worker_quota.py <agy|claude|codex> <binary> <min_percent> [model]

A run that starts on an empty quota dies half way and the task is done again, so the launchers
refuse to start unless every window that applies to the model has more than <min_percent> left.
Windows (all read-only queries, no model call):
  agy     `agy usage --json`: the model group (Gemini, or Claude and GPT); skip disabled windows
  codex   app-server `account/rateLimits/read`: the 5 h and the weekly window
  claude  `claude -p /usage`: session and weekly windows that apply to the model.
          CLAUDE_CODE_OAUTH_TOKEN in the environment selects the worker account.

Exit 0 for enough left, 3 for too little left, or 4 if the quota could not be read.
The one-line answer goes to stderr.
"""

import json
import os
import re
import select
import subprocess
import sys
import time
from datetime import UTC, datetime

LOW, UNKNOWN = 3, 4
QUERY_SECONDS = 60


class Unreadable(Exception):
    pass


def run(argv: list[str]) -> str:
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=QUERY_SECONDS,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Unreadable(f"{argv[0]}: {error}") from error
    if done.returncode != 0:
        raise Unreadable(f"{argv[0]} exited {done.returncode}")
    return done.stdout


def agy_windows(binary: str, model: str) -> list[tuple[str, float, str]]:
    try:
        groups = json.loads(run([binary, "usage", "--json"]))["command"]["data"]["groups"]
    except (ValueError, KeyError, TypeError) as error:
        raise Unreadable(f"agy usage gave no groups: {error!r}") from error
    wanted = "Claude" if model.startswith("claude-") else "Gemini"
    windows = []
    for group in groups:
        if not str(group.get("name", "")).startswith(wanted):
            continue
        for bucket in group.get("buckets", []):
            if bucket.get("disabled"):
                continue
            left = bucket.get("remaining_fraction")
            if not isinstance(left, int | float):
                raise Unreadable(
                    f"agy usage bucket without a remaining fraction: {bucket.get('id')}"
                )
            windows.append(
                (
                    f"{group['name']} {bucket.get('window')}",
                    round(left * 100, 6),
                    str(bucket.get("reset_time") or ""),
                )
            )
    return windows


def codex_windows(binary: str) -> list[tuple[str, float, str]]:
    requests = [
        {
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": {"name": "worker-quota", "version": "0"}},
        },
        {"method": "initialized"},
        {"id": 2, "method": "account/rateLimits/read"},
    ]
    try:
        process = subprocess.Popen(
            [binary, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except OSError as error:
        raise Unreadable(f"codex: {error}") from error
    try:
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write("".join(json.dumps(request) + "\n" for request in requests))
        process.stdin.flush()
        deadline = time.monotonic() + QUERY_SECONDS
        answer = None
        pending = b""
        # Read the descriptor directly. select cannot see buffered lines.
        while answer is None:
            if not select.select([process.stdout], [], [], max(0.0, deadline - time.monotonic()))[
                0
            ]:
                raise Unreadable("codex app-server did not answer in time")
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                raise Unreadable("codex app-server closed before it answered")
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and message.get("id") == 2:
                    answer = message
    finally:
        process.kill()
        process.wait()
    result = answer.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("rateLimits"), dict):
        raise Unreadable(f"codex rate limits read failed: {str(answer.get('error'))[:200]}")
    windows = []
    if result.get("ordinaryUsageAllowed") is False:
        windows.append(("codex usage not allowed", 0.0, ""))
    for key in ("primary", "secondary"):
        window = result["rateLimits"].get(key)
        if isinstance(window, dict) and isinstance(window.get("usedPercent"), int | float):
            minutes = window.get("windowDurationMins")
            resets = window.get("resetsAt")
            when = (
                datetime.fromtimestamp(resets, UTC).isoformat(timespec="minutes") if resets else ""
            )
            windows.append((f"codex {minutes} min", round(100.0 - window["usedPercent"], 6), when))
    return windows


def claude_windows(binary: str, model: str) -> list[tuple[str, float, str]]:
    text = run([binary, "-p", "/usage"])
    families = {"opus", "sonnet", "haiku", "fable"}
    others = {name for name in families if name not in model.lower()}
    windows = []
    for line in text.splitlines():
        found = re.match(r"\s*(Current [^:]+):\s*(\d+(?:\.\d+)?)% used(.*)", line)
        if not found or any(name in found.group(1).lower() for name in others):
            continue
        reset = re.search(r"resets (.*)$", found.group(3))
        windows.append(
            (
                found.group(1),
                round(100.0 - float(found.group(2)), 6),
                reset.group(1) if reset else "",
            )
        )
    return windows


def main() -> int:
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    tool, binary, model = sys.argv[1], sys.argv[2], (sys.argv[4] if len(sys.argv) == 5 else "")
    minimum = float(sys.argv[3])
    try:
        if tool == "agy":
            windows = agy_windows(binary, model)
        elif tool == "codex":
            windows = codex_windows(binary)
        elif tool == "claude":
            windows = claude_windows(binary, model)
        else:
            sys.exit(__doc__)
        if not windows:
            raise Unreadable(f"{tool} gave no quota window that applies to {model or tool}")
    except Unreadable as error:
        print(f"{tool} quota unreadable: {error}", file=sys.stderr)
        return UNKNOWN
    name, left, reset = min(windows, key=lambda window: window[1])
    print(
        f"{tool} quota: {left:.0f}% left in the tightest window ({name}), "
        f"resets {reset or 'unknown'}",
        file=sys.stderr,
    )
    return 0 if left > minimum else LOW


if __name__ == "__main__":
    os.environ.setdefault("LC_ALL", "C")
    sys.exit(main())
