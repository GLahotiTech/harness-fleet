"""Check tracked Markdown for broken local links and potentially stale wording."""

import argparse
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

DESTINATION = r"(?P<target><[^>]+>|[^\s)]+)"
LINK = re.compile(rf"\[[^\]\n]*\]\(\s*{DESTINATION}")
REFERENCE = re.compile(rf"^ {{0,3}}\[[^\]\n]+\]:\s*{DESTINATION}")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
INLINE_CODE = re.compile(r"(`+).*?\1")
HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.+?)(?:\s+#+)?$")
STALE = re.compile(
    r"\b20\d\d-\d\d-\d\d\b|\b\d{1,3}(?:,\d{3})+\b|\b(?:as of|so far|not yet|still)\b",
    re.IGNORECASE,
)


def markdown_lines(text):
    """Yield source lines outside fenced examples."""
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        match = FENCE.match(line)
        if fence:
            if match and match[1].startswith(fence) and not match[2].strip():
                fence = ""
        elif match:
            fence = match[1]
        else:
            yield number, line


def anchors(lines):
    names = set()
    for _, line in lines:
        if match := HEADING.match(line):
            label = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", match[1]).lower()
            name = re.sub(r"[^\w\- ]", "", label).replace(" ", "-")
            candidate = name
            suffix = 1
            while candidate in names:
                candidate = f"{name}-{suffix}"
                suffix += 1
            names.add(candidate)
    return names


def check(root):
    listed = subprocess.check_output(
        ["git", "-C", root, "ls-files", "-z", "--", "."], stderr=subprocess.PIPE
    )
    tracked = {Path(os.fsdecode(name)) for name in listed.split(b"\0") if name}
    directories = {parent for path in tracked for parent in path.parents}
    docs = {}
    broken = []
    for path in sorted(tracked):
        if path.suffix.lower() != ".md":
            continue
        source = root / path
        if source.resolve() != source:
            continue
        if source.is_file():
            docs[path] = list(markdown_lines(source.read_text(encoding="utf-8")))
        else:
            broken.append(f"{path}: missing tracked Markdown file")
    headings = {path: anchors(lines) for path, lines in docs.items()}

    maybe = []
    for path, lines in docs.items():
        for number, line in lines:
            body = INLINE_CODE.sub("", line)
            links = list(LINK.finditer(body))
            if definition := REFERENCE.match(body):
                links.append(definition)
            for link in links:
                target = link["target"].removeprefix("<").removesuffix(">")
                try:
                    parsed = urlsplit(target)
                except ValueError:
                    broken.append(f"{path}:{number}: invalid link {target}")
                    continue
                if parsed.scheme or parsed.netloc:
                    continue
                resolved = path
                if parsed.path:
                    relative = unquote(parsed.path)
                    start = root if relative.startswith("/") else root / path.parent
                    dest = Path(os.path.abspath(start / relative.lstrip("/")))
                    if not dest.is_relative_to(root) or not dest.resolve().is_relative_to(root):
                        broken.append(f"{path}:{number}: link escapes the project: {target}")
                        continue
                    resolved = dest.relative_to(root)
                if (resolved not in tracked and resolved not in directories) or not (
                    root / resolved
                ).exists():
                    broken.append(f"{path}:{number}: missing link destination {target}")
                elif (
                    parsed.fragment
                    and resolved in headings
                    and unquote(parsed.fragment) not in headings[resolved]
                ):
                    broken.append(f"{path}:{number}: missing heading {target}")
            if STALE.search(body):
                maybe.append(f"{path}:{number}: {line.strip()[:140]}")
    return broken, maybe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        broken, maybe = check(args.project.resolve(strict=True))
    except subprocess.CalledProcessError as error:
        parser.exit(2, f"{error.stderr.decode(errors='replace').strip()}\n")
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")
    print(f"BROKEN ({len(broken)})", *broken, sep="\n")
    print(f"MAYBE OLD ({len(maybe)})", *maybe, sep="\n")
    return bool(broken)


if __name__ == "__main__":
    raise SystemExit(main())
