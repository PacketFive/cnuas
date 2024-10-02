"""Tests for the ImageBuilder pipeline.

These do not run virt-customize for real - that needs an Ubuntu base
image (~600 MB) and outbound network. Instead we use ``--dry-run`` so
the builder constructs the argv but doesn't invoke libguestfs.

The base-image fetch is also mocked: we drop a fake "downloaded" file
into the cache before running.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cnuas_tools.config import Paths
from cnuas_tools.image.builder import ImageBuilder, ImageBuildError
from cnuas_tools.image.recipe import load_recipe


def _write_minimal_recipe(tmp_path: Path) -> Path:
    p = tmp_path / "recipe.yaml"
    p.write_text(
        """\
name: test-vm
version: 0.0.1
base:
  source: cloud-image
  url: https://example.com/fake.qcow2
disk:
  size_gb: 1
packages:
  apt: [dkms]
  cnuas: []
modules_load:
  - cnuasgpu
"""
    )
    return p


def _make_paths(tmp_path: Path) -> Paths:
    data = tmp_path / "data"
    cache = tmp_path / "cache"
    run = tmp_path / "run"
    repo = tmp_path / "repo"
    out = tmp_path / "out"
    repo.mkdir()
    (repo / "MODULE.bazel").write_text("")
    (repo / "src").mkdir()
    out.mkdir()
    return Paths(data_dir=data, cache_dir=cache, run_dir=run, repo_root=repo)


def _seed_base_image(paths: Paths, name: str) -> Path:
    """Plant a fake "already-downloaded" base image in the cache."""
    paths.base_images_cache.mkdir(parents=True, exist_ok=True)
    img = paths.base_images_cache / name
    # qemu-img wants a real qcow2; create one with qemu-img create.
    from cnuas_tools.run import run as _run

    _run(["qemu-img", "create", "-f", "qcow2", str(img), "64M"])
    return img


def test_builder_dry_run_with_zero_cnuas_pkgs(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    img = _seed_base_image(paths, "fake.qcow2")
    assert img.exists()

    recipe = load_recipe(_write_minimal_recipe(tmp_path))
    builder = ImageBuilder(recipe, paths=paths, dry_run=True)
    result = builder.build(out_dir=paths.repo_root / "out")

    # Image was copied + resized; manifest + sha256 written.
    assert result.image_path.exists()
    assert result.sha256_path.exists()
    assert result.manifest_path.exists()
    # Manifest is well-formed JSON.
    import json

    manifest = json.loads(result.manifest_path.read_text())
    assert manifest["name"] == "test-vm"
    assert manifest["version"] == "0.0.1"
    assert manifest["kernel_version"] == "dry-run"
    assert manifest["components"] == {}


def test_builder_missing_cnuas_deb_raises(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    _seed_base_image(paths, "fake.qcow2")

    recipe_text = """\
name: test-vm
version: 0.0.1
base:
  source: cloud-image
  url: https://example.com/fake.qcow2
disk:
  size_gb: 1
packages:
  apt: []
  cnuas:
    - cnuas-libcnuasrt
"""
    p = tmp_path / "r.yaml"
    p.write_text(recipe_text)
    recipe = load_recipe(p)
    builder = ImageBuilder(recipe, paths=paths, dry_run=True)
    with pytest.raises(ImageBuildError) as e:
        builder.build(out_dir=paths.repo_root / "out")
    assert "cnuas-libcnuasrt" in str(e.value)


def test_builder_finds_existing_deb(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    _seed_base_image(paths, "fake.qcow2")

    # Plant a fake .deb in paths.out_dir. Note paths.out_dir is
    # repo_root / "out", which _make_paths creates separately as
    # tmp_path/"out". The builder uses self.paths.out_dir for the
    # search, which resolves to repo_root/"out" not tmp_path/"out".
    deb_dir = paths.out_dir
    deb_dir.mkdir(parents=True, exist_ok=True)
    deb = deb_dir / "cnuas-libcnuasrt_0.2.0_amd64.deb"
    deb.write_bytes(b"!<arch>\nfake")

    recipe_text = """\
name: test-vm
version: 0.0.1
base:
  source: cloud-image
  url: https://example.com/fake.qcow2
disk:
  size_gb: 1
packages:
  apt: []
  cnuas:
    - cnuas-libcnuasrt
"""
    p = tmp_path / "r.yaml"
    p.write_text(recipe_text)
    recipe = load_recipe(p)
    builder = ImageBuilder(recipe, paths=paths, dry_run=True)
    result = builder.build(out_dir=paths.out_dir)

    # Manifest records the component.
    import json

    manifest = json.loads(result.manifest_path.read_text())
    assert "cnuas-libcnuasrt" in manifest["components"]
    rec = manifest["components"]["cnuas-libcnuasrt"]
    assert rec["version"] == "0.2.0"
    assert len(rec["deb_sha256"]) == 64


def test_builder_preflight_fails_when_tools_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When dry_run=False, the builder checks for libguestfs tools up
    front and gives a clear error if they're missing."""
    paths = _make_paths(tmp_path)
    _seed_base_image(paths, "fake.qcow2")

    # Force `which` to return None so the pre-flight thinks every tool
    # is missing.
    from cnuas_tools.image import builder as builder_mod

    monkeypatch.setattr(
        builder_mod,
        "ImageBuilder",
        builder_mod.ImageBuilder,  # keep reference
        raising=False,
    )
    monkeypatch.setattr(
        "cnuas_tools.run.which",
        lambda _name: None,
    )

    recipe = load_recipe(_write_minimal_recipe(tmp_path))
    real_builder = ImageBuilder(recipe, paths=paths, dry_run=False)
    with pytest.raises(ImageBuildError) as e:
        real_builder.build(out_dir=paths.repo_root / "out")
    msg = str(e.value)
    assert "missing required tools" in msg
    assert "virt-customize" in msg
    assert "libguestfs-tools" in msg
