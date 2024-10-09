"""Tests for the plain binary .deb assembler."""

from __future__ import annotations

from pathlib import Path

import pytest

from cnuas_tools.pkg.binary import BinaryDebSpec, assemble_binary_deb


@pytest.fixture
def lib_factory(tmp_path: Path):
    """Create a fake .so file in tmp_path."""

    def _make() -> Path:
        f = tmp_path / "libfoo.so.1.0.0"
        f.write_bytes(b"\x7fELF\0FAKE")
        return f

    return _make


def test_assemble_binary_deb_basic(tmp_path: Path, lib_factory) -> None:
    so = lib_factory()
    spec = BinaryDebSpec(
        name="cnuas-foo",
        version="1.0.0",
        architecture="amd64",
        description="Foo lib",
        long_description="A foo.",
        files=((so, "/usr/lib/libfoo.so.1.0.0"),),
        symlinks=(("libfoo.so.1.0.0", "/usr/lib/libfoo.so.1"),),
        depends="libc6",
        postinst_body="ldconfig",
        prerm_body="ldconfig",
    )
    staging = tmp_path / "staging"
    out_dir = tmp_path / "out"
    staging.mkdir()
    deb = assemble_binary_deb(spec, staging, out_dir)
    assert deb.exists()
    assert deb.name == "cnuas-foo_1.0.0_amd64.deb"

    # File copied
    root = staging / spec.name
    assert (root / "usr/lib/libfoo.so.1.0.0").is_file()
    # Symlink
    link = root / "usr/lib/libfoo.so.1"
    assert link.is_symlink()
    assert link.readlink() == Path("libfoo.so.1.0.0")
    # Control
    control = (root / "DEBIAN" / "control").read_text()
    assert "Package: cnuas-foo" in control
    assert "Architecture: amd64" in control
    assert "Depends: libc6" in control
    # Maintainer scripts
    for s in ("postinst", "prerm"):
        p = root / "DEBIAN" / s
        assert p.is_file()
        assert p.stat().st_mode & 0o111
        assert "ldconfig" in p.read_text()


def test_assemble_binary_deb_missing_file_raises(tmp_path: Path) -> None:
    spec = BinaryDebSpec(
        name="x",
        version="0",
        architecture="amd64",
        description="d",
        long_description="d",
        files=((tmp_path / "nope", "/usr/bin/x"),),
    )
    with pytest.raises(FileNotFoundError):
        assemble_binary_deb(spec, tmp_path / "stg", tmp_path / "out")


def test_assemble_binary_deb_no_depends_no_scripts(tmp_path: Path, lib_factory) -> None:
    so = lib_factory()
    spec = BinaryDebSpec(
        name="x",
        version="0.1",
        architecture="amd64",
        description="d",
        long_description="d",
        files=((so, "/usr/lib/x"),),
    )
    deb = assemble_binary_deb(spec, tmp_path / "stg", tmp_path / "out")
    assert deb.exists()
    root = tmp_path / "stg" / "x"
    control = (root / "DEBIAN" / "control").read_text()
    assert "Depends:" not in control
    assert not (root / "DEBIAN" / "postinst").exists()
    assert not (root / "DEBIAN" / "prerm").exists()
