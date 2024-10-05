"""Tests for the recipe loader."""

from __future__ import annotations

from pathlib import Path

import pytest

from cnuas_tools.image.recipe import Recipe, UdevRule, default_recipe_path, load_recipe


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "recipe.yaml"
    p.write_text(text)
    return p


def test_bundled_recipe_parses() -> None:
    r = load_recipe(default_recipe_path())
    assert isinstance(r, Recipe)
    assert r.name == "cnuas-vm"
    assert r.disk_size_gb > 0
    assert "cnuas-libcnuasrt" in r.packages.cnuas
    assert "cnuas-linux-image" in r.packages.cnuas
    # modules_load is empty now: Cnuas modules autoload via the
    # modules-load.d snippets shipped in their own .debs.
    assert r.modules_load == ()


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_recipe(tmp_path / "nope.yaml")


def test_missing_required_field_raises(tmp_path: Path) -> None:
    bad = _write(tmp_path, "name: x\nversion: 1.0\n")
    with pytest.raises(KeyError):
        load_recipe(bad)


def test_minimal_recipe_loads(tmp_path: Path) -> None:
    yaml = """\
name: tiny
version: 0.1
base:
  source: cloud-image
  url: https://example.com/img.qcow2
disk:
  size_gb: 8
"""
    r = load_recipe(_write(tmp_path, yaml))
    assert r.name == "tiny"
    assert r.disk_size_gb == 8
    assert r.packages.apt == ()
    assert r.packages.cnuas == ()
    assert r.user.name == "cnuas"  # defaults
    assert r.user.ssh_pwauth is True


def test_udev_rules_parse(tmp_path: Path) -> None:
    yaml = """\
name: x
version: 0.1
base:
  source: cloud-image
  url: https://example.com/img.qcow2
disk:
  size_gb: 8
udev:
  - file: 90-foo.rules
    rule: KERNEL=="foo", MODE="0660"
"""
    r = load_recipe(_write(tmp_path, yaml))
    assert len(r.udev) == 1
    assert isinstance(r.udev[0], UdevRule)
    assert r.udev[0].file == "90-foo.rules"
    assert 'KERNEL=="foo"' in r.udev[0].rule


def test_not_a_mapping_raises(tmp_path: Path) -> None:
    bad = _write(tmp_path, "- a\n- b\n")
    with pytest.raises(ValueError):
        load_recipe(bad)
