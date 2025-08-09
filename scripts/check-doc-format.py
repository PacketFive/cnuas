#!/usr/bin/env python3
"""Check Markdown against the Cnuas document formatting rules.

Checks performed:
  * no em dash and no en dash
  * no double hyphen standing in for a dash
  * no "Word: sentence" style headings or bold labels
  * no words from the discouraged-word list

Fenced code blocks, inline code spans, HTML comments and link targets are
stripped before scanning, so command lines and identifiers do not trip it.

The "Word: sentence" rule covers headings, titles, sections and emphasis,
so a bold label followed by a colon is a violation as well. Use a table
for key and value data, or write the label into the sentence. Pass
--no-emphasis to suppress that one check while editing.

Usage:
    scripts/check-doc-format.py [--no-emphasis] [path ...]

With no arguments it scans the project Markdown, skipping vendored trees.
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

DISCOURAGED = [
    "advent",
    "akin",
    "along with",
    "amidst",
    "arduous",
    "cannot be overstated",
    "conversely",
    "delve",
    "ecommerce",
    "entails",
    "entrenched",
    "essential",
    "foster",
    "foray",
    "furthermore",
    "glean",
    "grasp",
    "hinder",
    "honest",
    "honestly",
    "i hope this email finds you well",
    "in conclusion",
    "in today's rapidly evolving market",
    "integral",
    "intricate",
    "kaleidoscope",
    "linchpin",
    "manifold",
    "moreover",
    "multifaceted",
    "nuanced",
    "on the contrary",
    "pivotal",
    "plethora",
    "preemptively",
    "pronged",
    "realm",
    "robust",
    "strive",
    "tailor",
    "tapestry",
    "truthfully",
    "underpins",
    "unparalleled",
    "vast",
]

WORD_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(re.escape(w) for w in DISCOURAGED) + r")(?![\w-])",
    re.IGNORECASE,
)

# "## Word: some following sentence" but not "## Cnuas: 3" style numeric refs.
HEADING_COLON_RE = re.compile(r"^\s{0,3}#{1,6}\s+([^:\n]{1,60}):\s+\S")

# A bold label introducing a paragraph, for example "**Role:** the thing".
EMPHASIS_COLON_RE = re.compile(r"^\s*(?:[-*]\s+)?\*\*([^*\n]{1,60}):\*\*\s+\S")


def strip_noise(text: str) -> str:
    """Blank out regions where the rules do not apply, preserving line numbers."""

    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))

    text = re.sub(r"^```.*?^```", blank, text, flags=re.S | re.M)
    text = re.sub(r"^~~~.*?^~~~", blank, text, flags=re.S | re.M)
    text = re.sub(r"<!--.*?-->", blank, text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", blank, text)
    text = re.sub(r"\]\([^)\n]*\)", blank, text)
    text = re.sub(r"^\s*(?:\[[^\]]+\]:|https?://)\S*", blank, text, flags=re.M)
    text = re.sub(r"<[^>\n]+>", blank, text)
    return text


def check(path: Path, emphasis: bool = True) -> list[str]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    text = strip_noise(raw)
    problems: list[str] = []

    for lineno, line in enumerate(text.splitlines(), 1):
        loc = f"{path}:{lineno}"
        if "\u2014" in line:
            problems.append(f"{loc}: em dash")
        if "\u2013" in line:
            problems.append(f"{loc}: en dash")
        # Flag "--" only where it stands in for a dash in prose. GNU long
        # options such as --json and --expand are legitimate.
        if re.search(r"\s--\s", line) or re.search(r"[A-Za-z]--[A-Za-z]", line):
            problems.append(f"{loc}: double hyphen")
        heading = HEADING_COLON_RE.match(line)
        if heading and not heading.group(1).strip().startswith("!"):
            problems.append(f"{loc}: colon heading '{heading.group(1).strip()}:'")
        if emphasis:
            found = EMPHASIS_COLON_RE.match(line)
            if found:
                problems.append(
                    f"{loc}: emphasis colon '{found.group(1).strip()}:'"
                )
        for match in WORD_RE.finditer(line):
            problems.append(f"{loc}: discouraged word '{match.group(0)}'")

    return problems


def iter_markdown(roots: list[Path]):
    for root in roots:
        if root.is_file():
            yield root
            continue
        for path in sorted(root.rglob("*.md")):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            yield path


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if a != "--no-emphasis"]
    emphasis = "--no-emphasis" not in argv
    roots = [Path(a) for a in args] or [Path(".")]
    problems: list[str] = []
    scanned = 0
    for path in iter_markdown(roots):
        scanned += 1
        problems.extend(check(path, emphasis))

    for problem in problems:
        print(problem)

    print(f"\nscanned {scanned} file(s), {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
