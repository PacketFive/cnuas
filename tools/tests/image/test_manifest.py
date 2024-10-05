"""Tests for image manifest generation and verification."""

from __future__ import annotations

from pathlib import Path

import pytest

from cnuas_tools.image.manifest import (
    ComponentRecord,
    build_manifest,
    read_manifest,
    sha256_file,
    verify_image,
    write_manifest,
    write_sha256_file,
)


@pytest.fixture
def fake_image(tmp_path: Path) -> Path:
    img = tmp_path / "cnuas-vm-v0.2.0.qcow2"
    img.write_bytes(b"fake qcow2 contents" * 1024)
    return img


def test_sha256_file_matches_known(tmp_path: Path) -> None:
    f = tmp_path / "x"
    f.write_text("hello")
    expected = "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    assert sha256_file(f) == expected


def test_build_manifest_has_required_fields(fake_image: Path, tmp_path: Path) -> None:
    components = {
        "cnuas-libcnuasrt": ComponentRecord(version="0.2.0", deb_sha256="0" * 64),
    }
    m = build_manifest(
        name="cnuas-vm",
        version="0.2.0",
        base_url="https://example.com/base.img",
        base_sha256="a" * 64,
        kernel_version="6.8.0-test",
        components=components,
        image_path=fake_image,
        repo_root=tmp_path,
    )
    assert m["name"] == "cnuas-vm"
    assert m["version"] == "0.2.0"
    assert m["kernel_version"] == "6.8.0-test"
    assert m["manifest_version"] == 1
    assert "built_at" in m
    base = m["base_image"]
    assert isinstance(base, dict)
    assert base["url"] == "https://example.com/base.img"
    comps = m["components"]
    assert isinstance(comps, dict)
    assert "cnuas-libcnuasrt" in comps


def test_write_and_read_manifest_roundtrip(fake_image: Path, tmp_path: Path) -> None:
    m = build_manifest(
        name="x",
        version="0.0.1",
        base_url="https://example.com",
        base_sha256=None,
        kernel_version="k",
        components={},
        image_path=fake_image,
        repo_root=tmp_path,
    )
    dest = tmp_path / "out.manifest.json"
    write_manifest(m, dest)
    back = read_manifest(dest)
    assert back["name"] == "x"
    assert back["version"] == "0.0.1"
    assert back["image_sha256"] == m["image_sha256"]


def test_verify_image_ok(fake_image: Path) -> None:
    sidecar = fake_image.with_suffix(fake_image.suffix + ".sha256")
    write_sha256_file(fake_image, sidecar)
    assert verify_image(fake_image) is True


def test_verify_image_mismatch(fake_image: Path) -> None:
    sidecar = fake_image.with_suffix(fake_image.suffix + ".sha256")
    sidecar.write_text(f"{'0' * 64}  {fake_image.name}\n")
    assert verify_image(fake_image) is False


def test_verify_image_missing_sidecar_raises(fake_image: Path) -> None:
    with pytest.raises(FileNotFoundError):
        verify_image(fake_image)


def test_read_manifest_missing_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_manifest(tmp_path / "nope.json")
