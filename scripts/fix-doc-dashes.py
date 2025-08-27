#!/usr/bin/env python3
"""Replace em and en dashes with hyphens in Markdown.

Fenced code blocks and inline code spans are left untouched so that command
lines, sample output and identifiers are not rewritten.

Usage:
    scripts/fix-doc-dashes.py [--apply] [path ...]

Without --apply the script only reports what it would change.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

SKIP_DIRS = {
    ".git",
    ".venv-cnuas",
    "site",
    "build",
    "out",
    "linux",
    "qemu",
    "node_modules",
    "rdma-core",
}

FENCE_RE = re.compile(r"^(?:```|~~~)")
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")


def fix_segment(text: str) -> str:
    """Rewrite dashes in a run of prose."""
    # Spaced em or en dash acting as punctuation.
    text = re.sub(r"\s*\u2014\s*", " - ", text)
    text = re.sub(r"(?<=\d)\s*\u2013\s*(?=\d)", "-", text)
    text = re.sub(r"\s*\u2013\s*", " - ", text)
    # Collapse an accidental double space introduced at a line edge.
    text = re.sub(r"^ - ", "- ", text)
    return text


def fix_line(line: str) -> str:
    """Apply the dash rewrite outside inline code spans."""
    out: list[str] = []
    last = 0
    for match in INLINE_CODE_RE.finditer(line):
        out.append(fix_segment(line[last : match.start()]))
        out.append(match.group(0))
        last = match.end()
    out.append(fix_segment(line[last:]))
    return "".join(out)


SOURCE_SUFFIXES = {
    ".c",
    ".h",
    ".py",
    ".sh",
    ".yml",
    ".yaml",
    ".toml",
    ".repl",
    ".resc",
    ".bb",
    ".conf",
}


def fix_text(text: str) -> tuple[str, int]:
    lines = text.split("\n")
    in_fence = False
    changes = 0
    for index, line in enumerate(lines):
        if FENCE_RE.match(line.lstrip()):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if "\u2014" not in line and "\u2013" not in line:
            continue
        new = fix_line(line)
        if new != line:
            lines[index] = new
            changes += 1
    return "\n".join(lines), changes


def fix_source(text: str) -> tuple[str, int]:
    """Rewrite dashes in a non-Markdown file, comments and strings alike."""
    lines = text.split("\n")
    changes = 0
    for index, line in enumerate(lines):
        if "\u2014" not in line and "\u2013" not in line:
            continue
        new = fix_segment(line)
        if new != line:
            lines[index] = new
            changes += 1
    return "\n".join(lines), changes


def iter_files(roots: list[Path], include_source: bool):
    suffixes = {".md"} | (SOURCE_SUFFIXES if include_source else set())
    for root in roots:
        if root.is_file():
            yield root
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in suffixes:
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            yield path


def main(argv: list[str]) -> int:
    flags = {"--apply", "--source"}
    args = [a for a in argv[1:] if a not in flags]
    apply = "--apply" in argv
    include_source = "--source" in argv
    roots = [Path(a) for a in args] or [Path(".")]

    total = 0
    for path in iter_files(roots, include_source):
        original = path.read_text(encoding="utf-8", errors="strict")
        if path.suffix == ".md":
            updated, changes = fix_text(original)
        else:
            updated, changes = fix_source(original)
        if not changes:
            continue
        total += changes
        print(f"{path}: {changes} line(s)")
        if apply:
            path.write_text(updated, encoding="utf-8")

    verb = "rewrote" if apply else "would rewrite"
    print(f"\n{verb} {total} line(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
