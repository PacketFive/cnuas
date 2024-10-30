"""Tests for cloud_init seed rendering."""

from __future__ import annotations

from pathlib import Path

import pytest

from cnuas_tools.vm.cloud_init import SeedSpec, _prefix_from_mask, render


def test_render_dhcp_default() -> None:
    spec = SeedSpec(vm_name="vm-x", instance_id="vm-x-deadbeef")
    user_data, meta_data, network = render(spec)
    assert "hostname: vm-x" in user_data
    assert "instance-id: vm-x-deadbeef" in meta_data
    assert "dhcp4: true" in network


def test_render_static_ip() -> None:
    spec = SeedSpec(
        vm_name="vm-y",
        instance_id="vm-y-1",
        static_ip="10.42.0.11",
        netmask="255.255.255.0",
        gateway="10.42.0.1",
    )
    _, _, network = render(spec)
    assert "10.42.0.11/24" in network
    assert "via: 10.42.0.1" in network
    assert "dhcp4" not in network


def test_render_ssh_keys() -> None:
    keys = ("ssh-ed25519 AAAA... user@host",)
    spec = SeedSpec(vm_name="vm-z", instance_id="vm-z-1", ssh_authorized_keys=keys)
    user_data, _, _ = render(spec)
    assert "ssh-ed25519 AAAA... user@host" in user_data


def test_render_no_ssh_keys() -> None:
    spec = SeedSpec(vm_name="vm-z", instance_id="vm-z-1")
    user_data, _, _ = render(spec)
    assert "ssh_authorized_keys:\n      []" in user_data


@pytest.mark.parametrize(
    ("mask", "expected"),
    [
        ("255.255.255.0", 24),
        ("255.255.0.0", 16),
        ("255.0.0.0", 8),
        ("255.255.255.128", 25),
        ("255.255.255.252", 30),
    ],
)
def test_prefix_from_mask(mask: str, expected: int) -> None:
    assert _prefix_from_mask(mask) == expected


def test_collect_default_ssh_keys_handles_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When ~/.ssh doesn't exist, return empty tuple."""
    from cnuas_tools.vm import cloud_init

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert cloud_init.collect_default_ssh_keys() == ()
