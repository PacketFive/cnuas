"""Tests for the VM CLI Typer wiring.

These tests do not actually start qemu - they verify the CLI plumbing.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cnuas_tools.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _fake_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point CNUAS_DATA_DIR and CNUAS_REPO_ROOT into tmp_path."""
    monkeypatch.setenv("CNUAS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CNUAS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CNUAS_RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("CNUAS_REPO_ROOT", str(tmp_path / "repo"))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "MODULE.bazel").write_text("")
    (repo / "src").mkdir()
    yield tmp_path


def test_vm_help_works() -> None:
    result = runner.invoke(app, ["vm", "--help"])
    assert result.exit_code == 0
    for cmd in ("up", "down", "ssh", "scp", "console", "list", "lab", "lab-down", "destroy"):
        assert cmd in result.output


def test_vm_list_empty() -> None:
    result = runner.invoke(app, ["vm", "list"])
    assert result.exit_code == 0
    assert "no VMs registered" in result.output or "Name" in result.output


def test_vm_up_no_image(tmp_path: Path) -> None:
    """vm up fails cleanly when no golden image is present."""
    result = runner.invoke(app, ["vm", "up", "vm-a"])
    # FileNotFoundError surfaces as a non-zero exit; the message must
    # mention "image build" so the user knows what to do.
    assert result.exit_code != 0
    assert "image build" in (result.output + str(result.exception or ""))


def test_vm_ssh_unknown_vm() -> None:
    result = runner.invoke(app, ["vm", "ssh", "no-such-vm"])
    assert result.exit_code == 2
    assert "not known" in result.output


def test_vm_console_unknown_vm() -> None:
    result = runner.invoke(app, ["vm", "console", "no-such-vm"])
    assert result.exit_code == 2
    assert "not known" in result.output


def test_vm_destroy_unknown_vm_noop(tmp_path: Path) -> None:
    """destroy on an unknown VM still 'succeeds' (the user wanted it gone)."""
    result = runner.invoke(app, ["vm", "destroy", "no-such-vm"])
    # Engine.is_running returns False for unknown; destroy proceeds.
    assert result.exit_code == 0
    assert "destroyed" in result.output
