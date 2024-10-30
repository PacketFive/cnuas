"""Tests for the VmState dataclass."""

from __future__ import annotations

import json
from pathlib import Path

from cnuas_tools.vm.state import VmState, vm_dir


def _make_state(name: str = "vm-x") -> VmState:
    return VmState(
        name=name,
        image_path="/opt/golden.qcow2",
        disk_path="/var/lib/vm/disk.qcow2",
        seed_iso_path="/var/lib/vm/seed.iso",
        ssh_port=2222,
        fabric_socket="/run/cnuas/port_0.sock",
        gpu_ids=(1, 2),
        mac="52:54:00:42:00:01",
        pid=12345,
        engine="qemu_direct",
    )


def test_save_load_roundtrip(tmp_path: Path) -> None:
    state = _make_state()
    state.save(tmp_path)
    back = VmState.load(tmp_path)
    assert back is not None
    assert back.name == state.name
    assert back.gpu_ids == state.gpu_ids
    assert back.pid == state.pid


def test_load_missing_returns_none(tmp_path: Path) -> None:
    assert VmState.load(tmp_path) is None


def test_save_is_atomic(tmp_path: Path) -> None:
    """save() writes via a .tmp + rename so a partial file never lingers."""
    state = _make_state()
    state.save(tmp_path)
    assert not (tmp_path / "state.json.tmp").exists()
    raw = json.loads((tmp_path / "state.json").read_text())
    assert raw["name"] == "vm-x"
    assert isinstance(raw["gpu_ids"], list)


def test_vm_dir() -> None:
    p = vm_dir(Path("/data"), "vm-a")
    assert p == Path("/data/vms/vm-a")
