"""Adapter-level tests against fake daemons and fake sysfs trees."""

from __future__ import annotations

import pytest

from cnuas.adapters import (
    GpuAdapter,
    CnuasLinkAdapter,
    NicAdapter,
    SledAdapter,
    SwitchAdapter,
    VmAdapter,
)
from cnuas.errors import (
    CommandError,
    ComponentUnavailable,
    InvalidRequest,
    NotFoundError,
)


def test_switch_port_status_all(fake_env, switch_server):
    sw = SwitchAdapter(fake_env)
    data = sw.port_status()
    assert data["status"] == "ok"
    assert len(data["ports"]) == 4


def test_switch_port_status_one(fake_env, switch_server):
    sw = SwitchAdapter(fake_env)
    data = sw.port_status(1)
    assert data["port"] == 1
    assert data["link_state"] == "UP"


def test_switch_set_mode(fake_env, switch_server):
    sw = SwitchAdapter(fake_env)
    data = sw.set_port_mode(2, "STRICT_IB")
    assert data["mode"] == "STRICT_IB"


def test_switch_sm_status(fake_env, switch_server):
    sw = SwitchAdapter(fake_env)
    assert sw.sm_status()["state"] == "MASTER"


def test_switch_unavailable(fake_env):
    # No server running -> ComponentUnavailable.
    sw = SwitchAdapter(fake_env)
    with pytest.raises(ComponentUnavailable):
        sw.port_status()


def test_switch_error_response(fake_env, switch_server):
    sw = SwitchAdapter(fake_env)
    with pytest.raises(CommandError):
        sw.port_status(99)  # no such port -> error


def test_cnuaslink_version(fake_env, cnuaslink_server):
    hl = CnuasLinkAdapter(fake_env)
    assert hl.version()["version"] == "v1"


def test_cnuaslink_ports(fake_env, cnuaslink_server):
    hl = CnuasLinkAdapter(fake_env)
    assert hl.port_status()["ports"][0]["port"] == 0


def test_gpu_list_from_sysfs(fake_env):
    gpu = GpuAdapter(fake_env)
    assert gpu.device_ids() == [0]
    info = gpu.info(0)
    assert info["gpu_id"] == 0
    assert info["source"] == "sysfs"
    assert info["devmem_used"] == 1048576
    assert info["link_up"] == 1


def test_gpu_not_found(fake_env):
    gpu = GpuAdapter(fake_env)
    with pytest.raises(NotFoundError):
        gpu.info(7)


def test_nic_list(fake_env):
    nic = NicAdapter(fake_env)
    devs = nic.list()
    assert devs[0]["device"] == "cnuas0"
    assert devs[0]["ports"][0]["link_layer"] == "InfiniBand"


def test_vm_list_and_status(fake_env):
    vm = VmAdapter(fake_env)
    vms = vm.list()
    assert vms[0]["name"] == "vm-a"
    assert vms[0]["state"] == "stopped"
    assert vm.status("vm-a")["ssh_port"] == 2222


def test_vm_status_missing(fake_env):
    vm = VmAdapter(fake_env)
    with pytest.raises(NotFoundError):
        vm.status("nope")


# --------------------------------------------------------------------------
# sled BMC
# --------------------------------------------------------------------------
def test_sled_list_and_manages(sled_env, redfish_server):
    sled = SledAdapter(sled_env)
    assert sled.manages("vm-a") is True
    assert sled.manages("vm-b") is False
    assert sled.list() == [{"vm": "vm-a", "endpoint": redfish_server.url}]


def test_sled_endpoint_unknown_vm(sled_env):
    with pytest.raises(NotFoundError):
        SledAdapter(sled_env).endpoint("vm-b")


def test_sled_power_state_and_reset(sled_env, redfish_server):
    sled = SledAdapter(sled_env)
    assert sled.power_state("vm-a") == "Off"
    result = sled.reset("vm-a", "On")
    assert result["ok"] is True
    assert redfish_server.resets == [{"ResetType": "On"}]
    assert sled.power_state("vm-a") == "On"


def test_sled_reset_sends_basic_auth(sled_env, redfish_server):
    SledAdapter(sled_env).power_state("vm-a")
    assert redfish_server.authorizations
    assert redfish_server.authorizations[0].startswith("Basic ")


def test_sled_rejects_unknown_reset_type(sled_env, redfish_server):
    with pytest.raises(InvalidRequest):
        SledAdapter(sled_env).reset("vm-a", "Reboot")
    assert redfish_server.resets == []


def test_sled_unreachable_bmc_is_unavailable(fake_env):
    fake_env.sled_bmcs = {"vm-a": "http://127.0.0.1:1"}
    with pytest.raises(ComponentUnavailable):
        SledAdapter(fake_env).power_state("vm-a")


def test_vm_up_and_down_go_through_the_bmc(sled_env, redfish_server):
    vm = VmAdapter(sled_env)
    up = vm.up("vm-a")
    assert up["via"] == "sled-bmc"
    down = vm.down("vm-a")
    forced = vm.down("vm-a", force=True)
    assert forced["via"] == "sled-bmc" and down["via"] == "sled-bmc"
    assert redfish_server.resets == [
        {"ResetType": "On"},
        {"ResetType": "GracefulShutdown"},
        {"ResetType": "ForceOff"},
    ]


def test_vm_reset_passes_the_reset_type_through(sled_env, redfish_server):
    result = VmAdapter(sled_env).reset("vm-a", "ForceRestart")
    assert result["name"] == "vm-a"
    assert redfish_server.resets == [{"ResetType": "ForceRestart"}]


def test_vm_without_a_sled_does_not_use_redfish(fake_env, redfish_server):
    """A blade with no BMC keeps the old path: the tool, not Redfish."""
    fake_env.vm_tool = ["definitely-not-on-path-cnuas-tools", "vm"]
    with pytest.raises(ComponentUnavailable):
        VmAdapter(fake_env).up("vm-a")
    assert redfish_server.resets == []


def test_vm_list_names_the_managing_bmc(sled_env, redfish_server):
    record = VmAdapter(sled_env).status("vm-a")
    assert record["sled_bmc"] == redfish_server.url
