"""compat.json schema + validation.

Every Release (bundle or component) ships a ``compat.json`` alongside
the binary assets.  Its job is to make the version coherence rules
machine-checkable so the deploy CLI can refuse a destructive install
with a clear error rather than overlaying mismatched kernel modules
on a running host.

Schema v1 (bundle):
    {
        "schema": 1,
        "kind":   "bundle",
        "release": "v0.3.0",
        "kernel_version": "6.12.0-cnuas+",
        "qemu_tag": "cnuas-qemu-v0.2.0",
        "components": {
            "cnuasnic":    {"version": "0.1.0"},
            "cnuasgpu":    {"version": "0.2.0"},
            "cnuasswitch": {"version": "0.1.0"},
            "cnuaslink":   {"version": "0.1.0"}
        },
        "assets": [
            {"name": "...deb", "sha256": "...", "size": 12345},
            ...
        ],
        "image": {"name": "cnuas-vm-vX.Y.Z.qcow2",
                  "sha256": "...", "size": 12345}
    }

Schema v1 (component):
    {
        "schema": 1,
        "kind":   "component",
        "component": "cnuasnic",
        "version": "0.1.0",
        "kernel_version": "6.12.0-cnuas+",
        "qemu_tag": "cnuas-qemu-v0.2.0",
        "cnuas_min": "0.3.0",
        "assets": [
            {"name": "...deb", "sha256": "...", "size": 12345},
            ...
        ]
    }

The kernel-version check uses ``uname -r`` exact match by default;
``--ignore-kernel`` overrides for power users who know what they're
doing.  Future schemas can relax this to a semver range without
breaking older clients (the schema field gates compat).
"""

from __future__ import annotations

import dataclasses
import json
import platform
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1


class CompatError(RuntimeError):
    """Raised on schema or runtime-environment mismatch."""


@dataclasses.dataclass
class AssetSpec:
    name: str
    sha256: str
    size: int


@dataclasses.dataclass
class CompatBundle:
    release: str
    kernel_version: str
    qemu_tag: str
    components: dict[str, str]              # name -> version
    assets: list[AssetSpec]
    image: AssetSpec | None

    kind: str = "bundle"
    schema: int = SCHEMA_VERSION


@dataclasses.dataclass
class CompatComponent:
    component: str
    version: str
    kernel_version: str
    qemu_tag: str
    cnuas_min: str
    assets: list[AssetSpec]

    kind: str = "component"
    schema: int = SCHEMA_VERSION


def _asset_from(d: dict[str, Any]) -> AssetSpec:
    return AssetSpec(
        name=str(d["name"]),
        sha256=str(d["sha256"]).lower(),
        size=int(d.get("size") or 0),
    )


def loads(text: str) -> CompatBundle | CompatComponent:
    """Parse a compat.json string into the typed dataclass.

    Raises CompatError on schema mismatch.
    """
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise CompatError(f"compat.json: invalid JSON: {e}") from e
    if not isinstance(d, dict):
        raise CompatError("compat.json: top-level must be an object")
    schema = d.get("schema")
    if schema != SCHEMA_VERSION:
        raise CompatError(
            f"compat.json: unsupported schema {schema!r}; "
            f"this cnuas-tools speaks schema {SCHEMA_VERSION}.  "
            "Upgrade cnuas-tools (`pip install -U cnuas-tools`)."
        )
    kind = d.get("kind")
    if kind == "bundle":
        return CompatBundle(
            release=str(d.get("release") or ""),
            kernel_version=str(d.get("kernel_version") or ""),
            qemu_tag=str(d.get("qemu_tag") or ""),
            components={
                str(k): str((v or {}).get("version") or "")
                for k, v in (d.get("components") or {}).items()
            },
            assets=[_asset_from(a) for a in (d.get("assets") or [])],
            image=_asset_from(d["image"]) if d.get("image") else None,
        )
    if kind == "component":
        return CompatComponent(
            component=str(d.get("component") or ""),
            version=str(d.get("version") or ""),
            kernel_version=str(d.get("kernel_version") or ""),
            qemu_tag=str(d.get("qemu_tag") or ""),
            cnuas_min=str(d.get("cnuas_min") or ""),
            assets=[_asset_from(a) for a in (d.get("assets") or [])],
        )
    raise CompatError(f"compat.json: unknown kind {kind!r}")


def load(path: Path) -> CompatBundle | CompatComponent:
    return loads(path.read_text(encoding="utf-8"))


def dumps(obj: CompatBundle | CompatComponent) -> str:
    """Serialise back to canonical JSON (sorted keys, 2-space indent)."""
    d: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "kind": obj.kind,
    }
    if isinstance(obj, CompatBundle):
        d.update({
            "release": obj.release,
            "kernel_version": obj.kernel_version,
            "qemu_tag": obj.qemu_tag,
            "components": {
                k: {"version": v} for k, v in sorted(obj.components.items())
            },
            "assets": [
                {"name": a.name, "sha256": a.sha256, "size": a.size}
                for a in obj.assets
            ],
        })
        if obj.image is not None:
            d["image"] = {
                "name": obj.image.name,
                "sha256": obj.image.sha256,
                "size": obj.image.size,
            }
    else:
        d.update({
            "component": obj.component,
            "version": obj.version,
            "kernel_version": obj.kernel_version,
            "qemu_tag": obj.qemu_tag,
            "cnuas_min": obj.cnuas_min,
            "assets": [
                {"name": a.name, "sha256": a.sha256, "size": a.size}
                for a in obj.assets
            ],
        })
    return json.dumps(d, indent=2, sort_keys=True) + "\n"


def check_kernel(expected: str, *, ignore: bool = False) -> None:
    """Compare ``expected`` against the running kernel's ``uname -r``.

    Bundle / component installs both require an exact match because
    out-of-tree modules built for kernel A won't load on kernel B,
    even at the patch level.  ``ignore=True`` downgrades to a warning
    on stderr for power users.
    """
    running = platform.release()
    if expected and running == expected:
        return
    msg = (
        f"running kernel is {running!r}; this release was built for "
        f"{expected!r}.  Out-of-tree modules won't load on a "
        "mismatched kernel."
    )
    if ignore:
        import sys
        print(f"warning: {msg}", file=sys.stderr)
        return
    raise CompatError(msg + "  Re-run with --ignore-kernel to override.")
