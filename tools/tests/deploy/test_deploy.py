"""Unit tests for :mod:`cnuas_tools.deploy`.

Pure unit tests --- no network, no apt, no /dev/kvm.  We hit the
real schema serialiser/parser, the component registry, and exercise
the CLI surface via the typer test client with the GitHub layer
monkey-patched to a captive in-memory release.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cnuas_tools.deploy import compat, components, github
from cnuas_tools.deploy.cli import app as deploy_app


def test_components_registry_has_canonical_set() -> None:
    assert set(components.COMPONENTS) == {"cnuasnic", "cnuasgpu", "cnuasswitch", "cnuaslink"}
    for name, comp in components.COMPONENTS.items():
        assert comp.name == name
        assert "/" in comp.repo
        assert comp.debs
        assert comp.provides


def test_components_get_cnuas_and_unknown() -> None:
    assert components.get("cnuas").name == "cnuas"
    assert components.get("cnuasnic").name == "cnuasnic"
    with pytest.raises(KeyError):
        components.get("nonexistent")


def test_gpu_component_provides_both_kernel_backends() -> None:
    provides = components.get("cnuasgpu").provides
    assert "cnuasgpu.ko" in provides
    assert "cnuasgpu_host.ko" in provides


def test_compat_bundle_roundtrip() -> None:
    obj = compat.CompatBundle(
        release="v0.3.0",
        kernel_version="6.19.0-cnuas+",
        qemu_tag="cnuas-qemu-v0.2.0",
        components={"cnuasnic": "0.1.0", "cnuasgpu": "0.2.0"},
        assets=[compat.AssetSpec("a.deb", "deadbeef" * 8, 100)],
        image=compat.AssetSpec("cnuas-vm-v0.2.0.qcow2",
                               "cafebabe" * 8, 999),
    )
    s = compat.dumps(obj)
    back = compat.loads(s)
    assert isinstance(back, compat.CompatBundle)
    assert back.release == obj.release
    assert back.kernel_version == obj.kernel_version
    assert back.components == obj.components
    assert back.assets[0].sha256 == obj.assets[0].sha256
    assert back.image is not None
    assert back.image.name == obj.image.name


def test_compat_component_roundtrip() -> None:
    obj = compat.CompatComponent(
        component="cnuasnic",
        version="0.1.0",
        kernel_version="6.19.0-cnuas+",
        qemu_tag="cnuas-qemu-v0.2.0",
        cnuas_min="0.3.0",
        assets=[compat.AssetSpec("a.deb", "ab" * 32, 50)],
    )
    s = compat.dumps(obj)
    back = compat.loads(s)
    assert isinstance(back, compat.CompatComponent)
    assert back.component == "cnuasnic"
    assert back.cnuas_min == "0.3.0"


def test_compat_rejects_unknown_schema() -> None:
    with pytest.raises(compat.CompatError):
        compat.loads(json.dumps({"schema": 999, "kind": "bundle"}))


def test_compat_rejects_unknown_kind() -> None:
    with pytest.raises(compat.CompatError):
        compat.loads(json.dumps({"schema": 1, "kind": "whatever"}))


def test_compat_kernel_check_match() -> None:
    import platform
    compat.check_kernel(platform.release())  # no-op


def test_compat_kernel_check_mismatch_raises() -> None:
    with pytest.raises(compat.CompatError):
        compat.check_kernel("6.0.0-impossible")


def test_compat_kernel_check_ignore_warns_not_raises(capsys: pytest.CaptureFixture[str]) -> None:
    compat.check_kernel("6.0.0-impossible", ignore=True)
    err = capsys.readouterr().err
    assert "warning" in err


# --- CLI: install --dry-run with the github layer stubbed -----------

def _sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_deploy_install_dry_run_uses_compat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """End-to-end dry-run: fetch release, parse compat, verify
    every asset's sha256 against the served bytes, stop before
    apt install (--dry-run)."""

    # Captive in-memory release.
    deb_bytes = b"x" * 1024
    image_bytes = b"y" * 2048
    deb_sha = _sha256_of(deb_bytes)
    img_sha = _sha256_of(image_bytes)

    import platform
    bundle = compat.CompatBundle(
        release="v0.3.0",
        kernel_version=platform.release(),  # match running kernel
        qemu_tag="cnuas-qemu-v0.2.0",
        components={"cnuasnic": "0.1.0"},
        assets=[compat.AssetSpec(
            "cnuas-nic-modules_0.1.0_amd64.deb", deb_sha, len(deb_bytes))],
        image=compat.AssetSpec("cnuas-vm-v0.2.0.qcow2", img_sha, len(image_bytes)),
    )
    compat_bytes = compat.dumps(bundle).encode("utf-8")

    # Synthetic release with three assets: compat.json, the deb,
    # and the image.
    fake_release = github.Release(
        tag="v0.3.0",
        name="v0.3.0",
        body="",
        assets=(
            github.Asset("compat.json", "https://example.invalid/compat.json",
                         len(compat_bytes)),
            github.Asset("cnuas-nic-modules_0.1.0_amd64.deb",
                         "https://example.invalid/deb", len(deb_bytes)),
            github.Asset("cnuas-vm-v0.2.0.qcow2",
                         "https://example.invalid/img", len(image_bytes)),
        ),
    )
    served: dict[str, bytes] = {
        "https://example.invalid/compat.json": compat_bytes,
        "https://example.invalid/deb": deb_bytes,
        "https://example.invalid/img": image_bytes,
    }

    def fake_get_release(repo: str, tag: str | None = None) -> github.Release:
        assert repo == "PacketFive/cnuas"
        return fake_release

    def fake_download(asset: github.Asset, dest: Path, *,
                      expected_sha256: str | None = None,
                      progress: bool = True) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = served[asset.url]
        if expected_sha256 and _sha256_of(data) != expected_sha256.lower():
            raise github.ReleaseError("test: sha mismatch")
        dest.write_bytes(data)
        return dest

    # Monkey-patch the symbols that the CLI module imports.
    import cnuas_tools.deploy.cli as cli_mod
    monkeypatch.setattr(cli_mod.github, "get_release", fake_get_release)
    monkeypatch.setattr(cli_mod.github, "download", fake_download)

    # Point CNUAS_DATA_DIR at tmp so we don't pollute the user's
    # XDG path with test state.
    monkeypatch.setenv("CNUAS_DATA_DIR", str(tmp_path / "data"))

    runner = CliRunner()
    r = runner.invoke(deploy_app, ["install", "--dry-run"])
    assert r.exit_code == 0, r.output
    assert "resolved release: v0.3.0" in r.output
    assert "--dry-run" in r.output
