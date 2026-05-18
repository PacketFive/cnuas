"""Image-manifest generation and verification.

A manifest is a JSON sidecar that records exactly what went into a
``cnuas-vm-vX.Y.Z.qcow2`` build. The fields are stable: future
versions append rather than rename.

    {
      "name":         "cnuas-vm",
      "version":      "0.2.0",
      "built_at":     "2026-05-17T22:00:00Z",
      "host":         "node-dev",
      "git_sha":      "a67c15d…",
      "base_image": {
        "url":    "https://...",
        "sha256": "..."
      },
      "kernel_version": "6.8.0-106-generic",
      "components": {
        "cnuas-libcnuasrt":  {"version": "0.2.0", "deb_sha256": "..."},
        ...
      },
      "image_sha256": "..."
    }

``image_sha256`` is computed last; the manifest is written without it
and then patched with the resulting checksum.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import platform
from dataclasses import dataclass
from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.run import run

log = get_logger(__name__)

MANIFEST_VERSION = 1


@dataclass(frozen=True)
class ComponentRecord:
    """Per-component entry in the manifest."""

    version: str
    deb_sha256: str


def sha256_file(path: Path, *, chunk: int = 1 << 20) -> str:
    """Streaming SHA-256 of a file (1 MiB chunks)."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            buf = f.read(chunk)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _git_sha(repo_root: Path) -> str | None:
    try:
        proc = run(["git", "-C", str(repo_root), "rev-parse", "HEAD"], check=False)
        if proc.returncode == 0:
            return proc.stdout.strip()
    except FileNotFoundError:
        pass
    return None


def _now_utc_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_manifest(
    *,
    name: str,
    version: str,
    base_url: str,
    base_sha256: str | None,
    kernel_version: str,
    components: dict[str, ComponentRecord],
    image_path: Path,
    repo_root: Path,
) -> dict[str, object]:
    """Assemble the manifest dictionary (with image_sha256 computed)."""
    return {
        "manifest_version": MANIFEST_VERSION,
        "name": name,
        "version": version,
        "built_at": _now_utc_iso(),
        "host": platform.node(),
        "git_sha": _git_sha(repo_root),
        "base_image": {"url": base_url, "sha256": base_sha256},
        "kernel_version": kernel_version,
        "components": {
            k: {"version": v.version, "deb_sha256": v.deb_sha256}
            for k, v in sorted(components.items())
        },
        "image_sha256": sha256_file(image_path),
    }


def write_manifest(manifest: dict[str, object], dest: Path) -> None:
    """Write the manifest as pretty-printed JSON with a trailing newline."""
    dest.write_text(json.dumps(manifest, indent=2, sort_keys=False) + "\n")


def write_sha256_file(image_path: Path, dest: Path) -> None:
    """Write a sha256sum-formatted sidecar (``<hex>  <filename>\\n``)."""
    digest = sha256_file(image_path)
    dest.write_text(f"{digest}  {image_path.name}\n")


def verify_image(image_path: Path) -> bool:
    """Verify the image against its ``.sha256`` sidecar.

    Returns ``True`` on match, ``False`` on mismatch. Raises if the
    sidecar is missing.
    """
    sidecar = image_path.with_suffix(image_path.suffix + ".sha256")
    if not sidecar.is_file():
        raise FileNotFoundError(f"sha256 sidecar missing: {sidecar}")
    expected = sidecar.read_text().split()[0]
    actual = sha256_file(image_path)
    log.info(
        "image_sha256 expected=%s actual=%s -> %s",
        expected,
        actual,
        "OK" if expected == actual else "MISMATCH",
    )
    return expected == actual


def read_manifest(path: Path) -> dict[str, object]:
    """Read a manifest JSON file."""
    if not path.is_file():
        raise FileNotFoundError(f"manifest not found: {path}")
    data: dict[str, object] = json.loads(path.read_text())
    return data
