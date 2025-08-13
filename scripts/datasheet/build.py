#!/usr/bin/env python3
"""Render the Cnuas datasheet library to branded PDF and plain text.

Every Markdown file in ``docs/datasheets`` (except the index) is a component
datasheet. This script turns each one into:

* ``out/datasheets/<name>.pdf``  branded PDF for publication on the website
* ``out/datasheets/<name>.txt``  plain text render of the same content

The Markdown stays the single source of truth, so the website, the PDF and the
text file can never drift apart.

Requirements: ``pandoc`` and ``xelatex``. Mermaid diagrams are rendered with
``mmdc`` when it is available and are otherwise replaced by a pointer to the
online documentation, so a missing Node toolchain degrades the output rather
than failing the build.

Usage::

    python scripts/datasheet/build.py                 # everything
    python scripts/datasheet/build.py CnuasGPU        # one datasheet
    python scripts/datasheet/build.py --format txt    # text only
    python scripts/datasheet/build.py --check         # metadata check only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASHEET_DIR = REPO_ROOT / "docs" / "datasheets"
TEMPLATE = Path(__file__).resolve().parent / "template.tex"
TABLE_FILTER = Path(__file__).resolve().parent / "tables.lua"
OUT_DIR = REPO_ROOT / "out" / "datasheets"
DIAGRAM_CACHE = OUT_DIR / ".diagrams"
LOGO = REPO_ROOT / "docs" / "assets" / "logo" / "cnuas-logo-transparent.png"

# Publisher identity stamped into the banner and the footer of every sheet.
PUBLISHER = {
    "company": "PacketFive",
    "company-address": "Packet Five Networks Ltd., Dublin, Ireland",
    "project": "Cnuas Virtual AI/HPC Infrastructure",
    "product": "Cnuas Virtual AI/HPC Infrastructure",
    "project-url": "https://github.com/PacketFive/cnuas",
    "contact": "info@packetfive.com",
    "licence": "Apache License 2.0",
    "licence-url": "https://github.com/PacketFive/cnuas/blob/main/LICENSE",
}

REQUIRED_META = ("docid", "revision", "status", "subtitle")

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
ADMONITION = re.compile(
    r'^!!! (\w+)(?: +"([^"]*)")?[ \t]*\n((?:(?:[ \t]{4}.*)?\n)*)', re.MULTILINE
)
MERMAID = re.compile(r"^```mermaid\n(.*?)^```\n", re.DOTALL | re.MULTILINE)
VERSION_TOKEN = re.compile(r"@@VERSION:([a-z0-9_]+)@@")


def _today() -> str:
    from datetime import date  # noqa: PLC0415

    return date.today().strftime("%d %B %Y")


class BuildError(RuntimeError):
    """Raised when a datasheet cannot be rendered."""


# --------------------------------------------------------------- metadata


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    """Split a simple ``key: value`` YAML front matter block from the body."""
    match = FRONT_MATTER.match(text)
    if not match:
        return {}, text
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip().strip('"')
    return meta, text[match.end():]


def resolve_versions(text: str) -> str:
    """Replace ``@@VERSION:key@@`` placeholders using the mkdocs hook."""
    sys.path.insert(0, str(REPO_ROOT))
    try:
        from hooks import versions  # noqa: PLC0415
    except ImportError:
        return VERSION_TOKEN.sub("unknown", text)
    return VERSION_TOKEN.sub(
        lambda m: versions._describe(versions._COMPONENTS.get(m.group(1), ".")),
        text,
    )


# ------------------------------------------------------------- diagrams


def _mermaid_renderer() -> list[str] | None:
    """Return an argv prefix that runs mermaid-cli, or None if unavailable."""
    if shutil.which("mmdc"):
        return ["mmdc"]
    if os.environ.get("CNUAS_DATASHEET_NPX") and shutil.which("npx"):
        return ["npx", "-y", "@mermaid-js/mermaid-cli@11"]
    return None


def render_mermaid(source: str) -> Path | None:
    """Render one Mermaid diagram to PNG, caching on a hash of its source."""
    digest = hashlib.sha256(source.encode()).hexdigest()[:16]
    png = DIAGRAM_CACHE / f"{digest}.png"
    if png.exists():
        return png
    renderer = _mermaid_renderer()
    if renderer is None:
        return None
    DIAGRAM_CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".mmd", delete=False) as handle:
        handle.write(source)
        mmd = Path(handle.name)
    try:
        subprocess.run(
            [*renderer, "-i", str(mmd), "-o", str(png), "-b", "white", "-s", "2"],
            check=True,
            capture_output=True,
            timeout=300,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    finally:
        mmd.unlink(missing_ok=True)
    return png if png.exists() else None


# ---------------------------------------------------------- preprocessing


def _dedent_block(block: str) -> str:
    lines = [line[4:] if line.startswith("    ") else line
             for line in block.splitlines()]
    return "\n".join(lines).strip("\n")


def expand_admonitions(text: str, target: str) -> str:
    """Turn mkdocs ``!!!`` admonitions into something the target understands."""

    def replace(match: re.Match[str]) -> str:
        kind, title, body = match.group(1), match.group(2), match.group(3)
        title = title or kind.capitalize()
        body = _dedent_block(body)
        if target == "txt":
            indented = "\n".join(f"  {line}" for line in body.splitlines())
            return f"**{title.upper()}**\n\n{indented}\n\n"
        return (
            "```{=latex}\n"
            f"\\begin{{cnuasnote}}{{{_tex_escape(title)}}}\n"
            "```\n\n"
            f"{body}\n\n"
            "```{=latex}\n"
            "\\end{cnuasnote}\n"
            "```\n\n"
        )

    return ADMONITION.sub(replace, text)


def expand_mermaid(text: str, target: str) -> str:
    """Replace Mermaid fences with a rendered image or a textual pointer."""

    def replace(match: re.Match[str]) -> str:
        source = match.group(1)
        if target == "txt":
            return ("[Diagram omitted from the plain text edition. "
                    "See the PDF or the online documentation.]\n\n")
        png = render_mermaid(source)
        if png is None:
            return ("*Diagram available in the online documentation at "
                    f"{PUBLISHER['project-url']}.*\n\n")
        return f"![]({png})\n\n"

    return MERMAID.sub(replace, text)


def rewrite_links(text: str) -> str:
    """Point relative Markdown links at the published documentation site."""
    base = f"{PUBLISHER['project-url']}/blob/main/docs"

    def replace(match: re.Match[str]) -> str:
        label, target = match.group(1), match.group(2)
        if target.startswith(("http://", "https://", "#", "mailto:")):
            return match.group(0)
        clean = target.split("#", 1)[0]
        if clean.startswith("../"):
            resolved = f"{base}/{clean[3:]}"
        else:
            resolved = f"{base}/datasheets/{clean}"
        return f"[{label}]({resolved})"

    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", replace, text)


def _tex_escape(value: str) -> str:
    for char, repl in (("\\", r"\textbackslash{}"), ("&", r"\&"), ("%", r"\%"),
                       ("$", r"\$"), ("#", r"\#"), ("_", r"\_"),
                       ("{", r"\{"), ("}", r"\}")):
        value = value.replace(char, repl)
    return value


def preprocess(text: str, target: str) -> str:
    text = resolve_versions(text)
    text = expand_mermaid(text, target)
    text = expand_admonitions(text, target)
    if target == "pdf":
        text = rewrite_links(text)
    # The first heading is reproduced by the banner, so drop it.
    text = re.sub(r"\A\s*# .*\n", "", text)
    return text


# ------------------------------------------------------------------ build


def _title_of(body: str, path: Path) -> str:
    match = re.search(r"^# (.+)$", body, re.MULTILINE)
    return match.group(1).strip() if match else path.stem.replace("_", " ")


def build_one(path: Path, formats: tuple[str, ...]) -> list[Path]:
    raw = path.read_text(encoding="utf-8")
    meta, body = parse_front_matter(raw)
    missing = [key for key in REQUIRED_META if key not in meta]
    if missing:
        raise BuildError(f"{path.name}: missing front matter keys {missing}")

    title = _title_of(body, path)
    date = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "log", "-1", "--format=%ad",
         "--date=format:%d %B %Y", "--", str(path.relative_to(REPO_ROOT))],
        capture_output=True, text=True, check=False,
    ).stdout.strip() or _today()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for fmt in formats:
        prepared = preprocess(body, fmt)
        out = OUT_DIR / f"{path.stem}.{fmt}"
        if fmt == "txt":
            header = (
                f"{PUBLISHER['company']} | {PUBLISHER['project']}\n"
                f"{title}\n"
                f"{meta['subtitle']}\n"
                f"Document {meta['docid']}  Revision {meta['revision']}  "
                f"Issued {date}  Status {meta['status']}\n"
                + "=" * 78 + "\n\n"
            )
            footer = (
                "\n" + "=" * 78 + "\n"
                f"{PUBLISHER['company']}, {PUBLISHER['company-address']}.\n"
                f"{PUBLISHER['project']} is published at "
                f"{PUBLISHER['project-url']} under the\n"
                f"{PUBLISHER['licence']}; read it at "
                f"{PUBLISHER['licence-url']}.\n"
                f"{PUBLISHER['product']} is emulation software. It is not "
                "affiliated with, endorsed by, or derived\nfrom any hardware "
                "vendor, and every device it models is a software artefact.\n"
                "The work is published by its authors in a personal capacity "
                "and is not\nsponsored or endorsed by any employer.\n"
                "Specifications describe the referenced revision of the "
                "software and may\nchange without notice. "
                f"Contact {PUBLISHER['contact']}.\n"
            )
            rendered = subprocess.run(
                ["pandoc", "-f", "gfm", "-t", "plain", "--columns=78",
                 "--wrap=auto"],
                input=prepared, capture_output=True, text=True, check=False,
            )
            if rendered.returncode != 0:
                raise BuildError(f"{path.name}: pandoc text: {rendered.stderr}")
            out.write_text(header + rendered.stdout + footer, encoding="utf-8")
        else:
            variables = [
                "--variable", f"title-plain={title}",
                "--variable", f"logo={LOGO}",
                "--variable", f"date={date}",
            ]
            for key, value in {**PUBLISHER, **meta}.items():
                variables += ["--variable", f"{key}={value}"]
            result = subprocess.run(
                ["pandoc", "-f", "gfm+raw_attribute", "-t", "pdf",
                 "--pdf-engine=xelatex", "--template", str(TEMPLATE),
                 "--lua-filter", str(TABLE_FILTER),
                 "--highlight-style=tango", "--resource-path",
                 f"{DATASHEET_DIR}:{REPO_ROOT}", *variables,
                 "-o", str(out)],
                input=prepared, capture_output=True, text=True, check=False,
            )
            if result.returncode != 0:
                raise BuildError(f"{path.name}: pandoc pdf: {result.stderr[-3000:]}")
        written.append(out)
    return written


def datasheets() -> list[Path]:
    return sorted(p for p in DATASHEET_DIR.glob("*.md") if p.name != "index.md")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*",
                        help="datasheet name fragments, default all")
    parser.add_argument("--format", choices=("pdf", "txt", "both"),
                        default="both")
    parser.add_argument("--check", action="store_true",
                        help="validate front matter without rendering")
    args = parser.parse_args()

    selected = datasheets()
    if args.names:
        selected = [p for p in selected
                    if any(n.lower() in p.stem.lower() for n in args.names)]
    if not selected:
        print("no datasheets matched", file=sys.stderr)
        return 1

    if args.check:
        failures = 0
        seen: dict[str, str] = {}
        for path in selected:
            meta, _ = parse_front_matter(path.read_text(encoding="utf-8"))
            missing = [key for key in REQUIRED_META if key not in meta]
            if missing:
                print(f"FAIL {path.name}: missing {missing}")
                failures += 1
                continue
            docid = meta["docid"]
            if docid in seen:
                print(f"FAIL {path.name}: document id {docid} also used by "
                      f"{seen[docid]}")
                failures += 1
            seen[docid] = path.name
        print(f"checked {len(selected)} datasheet(s), {failures} problem(s)")
        return 1 if failures else 0

    for tool in ("pandoc", "xelatex"):
        if not shutil.which(tool):
            print(f"required tool not found: {tool}", file=sys.stderr)
            return 1

    formats = ("pdf", "txt") if args.format == "both" else (args.format,)
    manifest = []
    failures = 0
    for path in selected:
        try:
            written = build_one(path, formats)
        except BuildError as exc:
            print(f"FAIL {exc}", file=sys.stderr)
            failures += 1
            continue
        meta, _ = parse_front_matter(path.read_text(encoding="utf-8"))
        manifest.append({
            "source": str(path.relative_to(REPO_ROOT)),
            "docid": meta.get("docid"),
            "revision": meta.get("revision"),
            "status": meta.get("status"),
            "outputs": [str(p.relative_to(REPO_ROOT)) for p in written],
        })
        for out in written:
            print(f"  {out.relative_to(REPO_ROOT)}  "
                  f"{out.stat().st_size // 1024} KiB")

    if manifest:
        (OUT_DIR / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"built {len(manifest)} datasheet(s), {failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
