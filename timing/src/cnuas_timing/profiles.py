# SPDX-License-Identifier: Apache-2.0
"""Strict JSON serialization for timing profiles and calibration data."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .model import ComponentProfile, TimingProfile


def load_profile(path: str | Path) -> TimingProfile:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    required = {"name", "version", "components"}
    missing = required - data.keys()
    if missing:
        raise ValueError(f"profile is missing: {', '.join(sorted(missing))}")
    components: dict[str, ComponentProfile] = {}
    for name, item in data["components"].items():
        if not isinstance(item, dict):
            raise ValueError(f"component {name!r} must be an object")
        allowed = set(ComponentProfile.__dataclass_fields__) - {"name"}
        unknown = set(item) - allowed
        if unknown:
            raise ValueError(
                f"component {name!r} has unknown fields: {', '.join(sorted(unknown))}"
            )
        components[name] = ComponentProfile(name=name, **item)
    return TimingProfile(
        name=data["name"],
        version=data["version"],
        description=data.get("description", ""),
        components=components,
    )


def profile_dict(profile: TimingProfile) -> dict[str, Any]:
    return {
        "name": profile.name,
        "version": profile.version,
        "description": profile.description,
        "components": {
            name: {
                key: value
                for key, value in asdict(component).items()
                if key != "name" and value is not None
            }
            for name, component in sorted(profile.components.items())
        },
    }


def dump_profile(profile: TimingProfile, path: str | Path) -> None:
    Path(path).write_text(
        json.dumps(profile_dict(profile), indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
