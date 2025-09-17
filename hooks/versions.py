"""MkDocs hook: inject live component versions from git tags.

At build time this replaces version placeholders in any page with the current
``git describe`` output of each submodule, so datasheets and docs always show
the real per-component version without manual edits.

Placeholder syntax (use anywhere in Markdown):

    @@VERSION:cnuasnic@@        -> e.g. v0.1.0-23-gd97b1c9
    @@VERSION:cnuasswitch@@
    @@VERSION:cnuasgpu@@
    @@VERSION:cnuaslink@@
    @@VERSION:kernel@@
    @@VERSION:qemu@@
    @@VERSION:cnuas@@          -> the superproject itself

A convenience table can be emitted with:

    @@VERSION_TABLE@@

Registered via ``hooks:`` in mkdocs.yml.
"""

import subprocess
from pathlib import Path

# Map placeholder key -> submodule path (relative to repo root).
_COMPONENTS = {
    "cnuasnic": "src/cnuasnic",
    "cnuasswitch": "src/cnuasswitch",
    "cnuasgpu": "src/cnuasgpu",
    "cnuaslink": "src/cnuaslink",
    "kernel": "linux",
    "qemu": "qemu",
    "cnuas": ".",
}

# Human-readable labels for the generated table.
_LABELS = {
    "cnuas": "Cnuas (superproject)",
    "cnuasswitch": "CnuasSwitch",
    "cnuasnic": "CnuasNIC",
    "cnuasgpu": "CnuasGPU",
    "cnuaslink": "CnuasLink",
    "kernel": "Linux kernel fork",
    "qemu": "QEMU fork",
}

_REPO_ROOT = Path(__file__).resolve().parents[1]
_cache: dict[str, str] = {}


def _describe(rel_path: str) -> str:
    """Return ``git describe --tags --always`` for a submodule path."""
    if rel_path in _cache:
        return _cache[rel_path]
    version = "unknown"
    try:
        out = subprocess.run(
            ["git", "-C", str(_REPO_ROOT / rel_path),
             "describe", "--tags", "--always", "--dirty"],
            capture_output=True, text=True, timeout=10,
        )
        if out.returncode == 0 and out.stdout.strip():
            version = out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    _cache[rel_path] = version
    return version


def _version_table() -> str:
    lines = [
        "| Component | Version (git tag) |",
        "|---|---|",
    ]
    for key in ("cnuas", "cnuasswitch", "cnuasnic", "cnuasgpu", "cnuaslink", "kernel", "qemu"):
        lines.append(f"| {_LABELS[key]} | `{_describe(_COMPONENTS[key])}` |")
    return "\n".join(lines)


def on_page_markdown(markdown: str, **kwargs) -> str:
    """MkDocs event: substitute version placeholders before rendering."""
    if "@@VERSION" not in markdown:
        return markdown

    if "@@VERSION_TABLE@@" in markdown:
        markdown = markdown.replace("@@VERSION_TABLE@@", _version_table())

    for key, rel_path in _COMPONENTS.items():
        token = f"@@VERSION:{key}@@"
        if token in markdown:
            markdown = markdown.replace(token, _describe(rel_path))
    return markdown
