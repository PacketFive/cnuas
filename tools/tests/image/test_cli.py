"""CLI tests for the ``image`` subcommand group.

We don't actually build an image here - that takes minutes and requires
virt-customize. We verify the CLI plumbing: --help, error handling on
missing files, manifest inspect & verify.
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from cnuas_tools.cli import app
from cnuas_tools.image.manifest import build_manifest, write_manifest, write_sha256_file

runner = CliRunner()


def test_image_build_help_works() -> None:
    result = runner.invoke(app, ["image", "build", "--help"])
    assert result.exit_code == 0
    assert "--recipe" in result.output
    assert "--out" in result.output


def test_image_build_missing_recipe_errors(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["image", "build", "--recipe", str(tmp_path / "nope.yaml")],
    )
    assert result.exit_code == 2
    assert "recipe error" in result.output


def test_image_verify_missing_sidecar_errors(tmp_path: Path) -> None:
    img = tmp_path / "img.qcow2"
    img.write_bytes(b"x")
    result = runner.invoke(app, ["image", "verify", str(img)])
    assert result.exit_code == 2


def test_image_verify_ok(tmp_path: Path) -> None:
    img = tmp_path / "img.qcow2"
    img.write_bytes(b"x" * 4096)
    sidecar = img.with_suffix(img.suffix + ".sha256")
    write_sha256_file(img, sidecar)
    result = runner.invoke(app, ["image", "verify", str(img)])
    assert result.exit_code == 0
    assert "OK" in result.output


def test_image_inspect_shows_manifest_fields(tmp_path: Path) -> None:
    img = tmp_path / "img.qcow2"
    img.write_bytes(b"x" * 1024)
    m = build_manifest(
        name="cnuas-vm",
        version="0.2.0",
        base_url="https://example.com",
        base_sha256=None,
        kernel_version="6.8.0-test",
        components={},
        image_path=img,
        repo_root=tmp_path,
    )
    manifest_path = img.with_suffix(img.suffix + ".manifest.json")
    write_manifest(m, manifest_path)
    result = runner.invoke(app, ["image", "inspect", str(img)])
    assert result.exit_code == 0
    assert "cnuas-vm" in result.output
    assert "0.2.0" in result.output
    assert "6.8.0-test" in result.output


def test_image_inspect_takes_json_directly(tmp_path: Path) -> None:
    manifest_path = tmp_path / "m.manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "name": "x",
                "version": "1",
                "manifest_version": 1,
                "base_image": {"url": "u", "sha256": None},
                "components": {},
                "image_sha256": "deadbeef",
            }
        )
    )
    result = runner.invoke(app, ["image", "inspect", str(manifest_path)])
    assert result.exit_code == 0
    assert "deadbeef" in result.output
