"""Golden-image recipe loader.

A recipe is a YAML file that describes what goes into the Cnuas VM
image:

  - base cloud-image URL + sha256
  - disk size
  - apt + Cnuas package lists
  - cloud-init user
  - kernel modules to autoload
  - udev rules
  - post-install commands

We deliberately keep the recipe small and self-describing; the builder
(builder.py) does the work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class BaseImage:
    """Source cloud image to use as the starting point."""

    source: str  # "cloud-image"; future: "iso", "raw-url"
    url: str
    sha256: str | None  # may be None for "latest"; we pin in real recipes


@dataclass(frozen=True)
class PackageList:
    """apt packages + Cnuas .deb names to install in the image."""

    apt: tuple[str, ...] = ()
    cnuas: tuple[str, ...] = ()


@dataclass(frozen=True)
class UserSpec:
    """Default user baked into the image (cloud-init also overrides)."""

    name: str = "cnuas"
    sudo: str = "ALL=(ALL) NOPASSWD:ALL"
    password: str = "cnuas"
    ssh_pwauth: bool = True


@dataclass(frozen=True)
class UdevRule:
    """A single udev rule to drop into /etc/udev/rules.d."""

    file: str
    rule: str


@dataclass(frozen=True)
class Recipe:
    """Parsed recipe describing one golden-image variant."""

    name: str
    description: str
    version: str
    base: BaseImage
    disk_size_gb: int
    packages: PackageList
    user: UserSpec
    modules_load: tuple[str, ...] = ()
    services_enable: tuple[str, ...] = ()
    services_disable: tuple[str, ...] = ()
    udev: tuple[UdevRule, ...] = ()
    post_install: tuple[str, ...] = field(default_factory=tuple)


def _require(d: dict[str, object], key: str, where: str) -> object:
    if key not in d:
        raise KeyError(f"recipe missing '{key}' under {where}")
    return d[key]


def load_recipe(path: Path) -> Recipe:
    """Parse a recipe YAML file into a :class:`Recipe`."""
    if not path.is_file():
        raise FileNotFoundError(f"recipe not found: {path}")
    raw = yaml.safe_load(path.read_text())
    if not isinstance(raw, dict):
        raise ValueError(f"recipe {path} did not parse to a mapping")

    base_raw = _require(raw, "base", "<root>")
    assert isinstance(base_raw, dict)
    base = BaseImage(
        source=str(_require(base_raw, "source", "base")),
        url=str(_require(base_raw, "url", "base")),
        sha256=base_raw.get("sha256"),
    )

    disk_raw = _require(raw, "disk", "<root>")
    assert isinstance(disk_raw, dict)
    size_raw = _require(disk_raw, "size_gb", "disk")
    assert isinstance(size_raw, (int, str))
    disk_size_gb = int(size_raw)

    pkg_raw = raw.get("packages") or {}
    apt_list = tuple(str(x) for x in (pkg_raw.get("apt") or []))
    cnuas_list = tuple(str(x) for x in (pkg_raw.get("cnuas") or []))
    packages = PackageList(apt=apt_list, cnuas=cnuas_list)

    user_raw = raw.get("user") or {}
    user = UserSpec(
        name=str(user_raw.get("name", "cnuas")),
        sudo=str(user_raw.get("sudo", "ALL=(ALL) NOPASSWD:ALL")),
        password=str(user_raw.get("password", "cnuas")),
        ssh_pwauth=bool(user_raw.get("ssh_pwauth", True)),
    )

    modules_load = tuple(str(x) for x in (raw.get("modules_load") or []))
    services = raw.get("services") or {}
    services_enable = tuple(str(x) for x in (services.get("enable") or []))
    services_disable = tuple(str(x) for x in (services.get("disable") or []))

    udev_raw = raw.get("udev") or []
    udev_rules = tuple(UdevRule(file=str(u["file"]), rule=str(u["rule"])) for u in udev_raw)

    post_install = tuple(str(c) for c in (raw.get("post_install") or []))

    return Recipe(
        name=str(_require(raw, "name", "<root>")),
        description=str(raw.get("description", "")),
        version=str(_require(raw, "version", "<root>")),
        base=base,
        disk_size_gb=disk_size_gb,
        packages=packages,
        user=user,
        modules_load=modules_load,
        services_enable=services_enable,
        services_disable=services_disable,
        udev=udev_rules,
        post_install=post_install,
    )


def default_recipe_path() -> Path:
    """Path to the bundled recipe shipped with cnuas-tools."""
    return Path(__file__).parent / "recipes" / "cnuas-vm.yaml"
