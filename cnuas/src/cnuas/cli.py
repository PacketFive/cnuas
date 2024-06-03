"""``cnuas`` unified command-line interface.

Every command drives :class:`cnuas.service.CnuasService`, the same layer the
REST API uses. Human-readable Rich tables are printed by default; pass
``--json`` for machine-readable output suitable for scripting.
"""

from __future__ import annotations

import json as _json
import sys
from typing import Any, Optional

import typer
from rich.console import Console
from rich.table import Table

from . import __version__
from .adapters.sled import RESET_TYPES
from .config import Settings
from .errors import CnuasError
from .service import CnuasService

console = Console()
err_console = Console(stderr=True)

app = typer.Typer(
    add_completion=False,
    help="Cnuas, unified control plane for the Cnuas Virtual AI HPC Infrastructure.",
    no_args_is_help=True,
)

switch_app = typer.Typer(no_args_is_help=True, help="CnuasSwitch RoCE/IB fabric control.")
fabric_app = typer.Typer(no_args_is_help=True, help="CnuasLink GPU-fabric control.")
gpu_app = typer.Typer(no_args_is_help=True, help="CnuasGPU device control.")
nic_app = typer.Typer(no_args_is_help=True, help="CnuasNIC / RDMA device control.")
vm_app = typer.Typer(no_args_is_help=True, help="Virtual-machine lifecycle control.")
sled_app = typer.Typer(no_args_is_help=True, help="Sled BMC host power control.")
system_app = typer.Typer(no_args_is_help=True, help="Platform inventory, health, versions.")

app.add_typer(switch_app, name="switch")
app.add_typer(fabric_app, name="fabric")
app.add_typer(gpu_app, name="gpu")
app.add_typer(nic_app, name="nic")
app.add_typer(vm_app, name="vm")
app.add_typer(sled_app, name="sled")
app.add_typer(system_app, name="system")


class _State:
    json: bool = False
    service: Optional[CnuasService] = None


_state = _State()


def _service() -> CnuasService:
    if _state.service is None:
        _state.service = CnuasService(Settings.from_env())
    return _state.service


@app.callback()
def main(
    json_output: bool = typer.Option(
        False, "--json", help="Emit raw JSON instead of formatted tables."
    ),
) -> None:
    _state.json = json_output


def _emit(data: Any, table: Optional[Table] = None) -> None:
    if _state.json or table is None:
        console.print_json(_json.dumps(data, default=str))
    else:
        console.print(table)


def _run(fn: Any) -> Any:
    try:
        return fn()
    except CnuasError as exc:
        err_console.print(f"[red]error[/red] {exc}")
        raise typer.Exit(code=1)


@app.command()
def version() -> None:
    """Print the Cnuas control-plane version."""
    _emit({"cnuas": __version__})


# --------------------------------------------------------------------------
# system
# --------------------------------------------------------------------------
@system_app.command("health")
def system_health() -> None:
    """Probe every component and report reachability."""
    data = _service().health()
    table = Table("Component", "Available", "Detail", title=f"Health: {data['status']}")
    for c in data["components"]:
        table.add_row(c["component"], "yes" if c["available"] else "no", c["detail"])
    _emit(data, table)


@system_app.command("inventory")
def system_inventory() -> None:
    """Snapshot every reachable component."""
    _emit(_run(lambda: _service().inventory()))


@system_app.command("versions")
def system_versions() -> None:
    """Show per-component versions from git tags."""
    data = _run(lambda: _service().versions())
    table = Table("Component", "Version")
    for name, ver in data.items():
        table.add_row(name, ver)
    _emit(data, table)


# --------------------------------------------------------------------------
# switch
# --------------------------------------------------------------------------
@switch_app.command("ports")
def switch_ports(port: Optional[int] = typer.Argument(None)) -> None:
    """List switch ports, or one port when PORT is given."""
    data = _run(lambda: _service().switch.port_status(port))
    ports = data.get("ports") if isinstance(data, dict) else None
    if ports is None and "port" in (data or {}):
        ports = [data]
    table = Table("Port", "Role", "Link", "Mode", "MAC")
    for p in ports or []:
        table.add_row(
            str(p.get("port")),
            str(p.get("role", "")),
            str(p.get("link_state", "")),
            str(p.get("mode", "")),
            str(p.get("mac", "")),
        )
    _emit(data, table)


@switch_app.command("set-mode")
def switch_set_mode(port: int, mode: str) -> None:
    """Set a port mode (STRICT_ETH, STRICT_IB, AUTO)."""
    _emit(_run(lambda: _service().switch.set_port_mode(port, mode)))


@switch_app.command("set-link")
def switch_set_link(
    port: int,
    up: bool = typer.Option(True, "--up/--down", help="Bring the link up or down."),
) -> None:
    """Set a port's link state."""
    _emit(_run(lambda: _service().switch.set_link_state(port, up)))


@switch_app.command("set-pfc")
def switch_set_pfc(
    port: int,
    on: bool = typer.Option(True, "--on/--off"),
    priorities: Optional[list[int]] = typer.Option(None, "--priority", "-p"),
) -> None:
    """Configure Priority Flow Control on a port."""
    _emit(_run(lambda: _service().switch.set_pfc(port, on, priorities)))


@switch_app.command("set-ecn")
def switch_set_ecn(
    port: int,
    on: bool = typer.Option(True, "--on/--off"),
    threshold: Optional[int] = typer.Option(None, "--threshold"),
    probability: Optional[int] = typer.Option(None, "--probability"),
) -> None:
    """Configure ECN marking on a port."""
    _emit(_run(lambda: _service().switch.set_ecn(port, on, threshold, probability)))


@switch_app.command("set-ets")
def switch_set_ets(
    port: int,
    bandwidth: list[int] = typer.Argument(..., help="Per-TC bandwidth shares."),
) -> None:
    """Configure ETS bandwidth shares on a port."""
    _emit(_run(lambda: _service().switch.set_ets(port, bandwidth)))


@switch_app.command("fdb")
def switch_fdb(
    action: str = typer.Argument("show", help="show | add | del"),
    mac: Optional[str] = typer.Option(None, "--mac"),
    vlan: int = typer.Option(0, "--vlan"),
    port: Optional[int] = typer.Option(None, "--port"),
) -> None:
    """Show or edit the Ethernet forwarding database."""
    svc = _service().switch
    if action == "show":
        _emit(_run(lambda: svc.fdb_dump()))
    elif action == "add":
        if mac is None or port is None:
            raise typer.BadParameter("add requires --mac and --port")
        _emit(_run(lambda: svc.fdb_add(mac, vlan, port)))
    elif action == "del":
        if mac is None:
            raise typer.BadParameter("del requires --mac")
        _emit(_run(lambda: svc.fdb_del(mac, vlan)))
    else:
        raise typer.BadParameter("action must be show, add, or del")


@switch_app.command("lft")
def switch_lft(
    action: str = typer.Argument("show", help="show | add | del"),
    dlid: Optional[int] = typer.Option(None, "--dlid"),
    port: Optional[int] = typer.Option(None, "--port"),
) -> None:
    """Show or edit the InfiniBand linear forwarding table."""
    svc = _service().switch
    if action == "show":
        _emit(_run(lambda: svc.lft_dump()))
    elif action == "add":
        if dlid is None or port is None:
            raise typer.BadParameter("add requires --dlid and --port")
        _emit(_run(lambda: svc.lft_add(dlid, port)))
    elif action == "del":
        if dlid is None:
            raise typer.BadParameter("del requires --dlid")
        _emit(_run(lambda: svc.lft_del(dlid)))
    else:
        raise typer.BadParameter("action must be show, add, or del")


@switch_app.command("sm")
def switch_sm(action: str = typer.Argument("status", help="status|enable|disable|trigger")) -> None:
    """Control the in-switch Subnet Manager."""
    svc = _service().switch
    fn = {
        "status": svc.sm_status,
        "enable": svc.sm_enable,
        "disable": svc.sm_disable,
        "trigger": svc.sm_trigger,
    }.get(action)
    if fn is None:
        raise typer.BadParameter("action must be status, enable, disable, or trigger")
    _emit(_run(fn))


@switch_app.command("telemetry")
def switch_telemetry(action: str = typer.Argument("show", help="show | clear")) -> None:
    """Show or reset switch telemetry counters."""
    svc = _service().switch
    if action == "show":
        _emit(_run(lambda: svc.telemetry_dump()))
    elif action == "clear":
        _emit(_run(lambda: svc.telemetry_clear()))
    else:
        raise typer.BadParameter("action must be show or clear")


# --------------------------------------------------------------------------
# fabric (CnuasLink)
# --------------------------------------------------------------------------
@fabric_app.command("ports")
def fabric_ports() -> None:
    """List CnuasLink GPU-fabric ports."""
    _emit(_run(lambda: _service().cnuaslink.port_status()))


@fabric_app.command("gpu-fdb")
def fabric_gpu_fdb() -> None:
    """Dump the GPU forwarding database."""
    _emit(_run(lambda: _service().cnuaslink.gpu_fdb_dump()))


@fabric_app.command("set-link")
def fabric_set_link(
    port: int,
    up: bool = typer.Option(True, "--up/--down"),
) -> None:
    """Set a CnuasLink port's link state."""
    _emit(_run(lambda: _service().cnuaslink.set_link_state(port, up)))


@fabric_app.command("telemetry")
def fabric_telemetry(action: str = typer.Argument("show", help="show | clear")) -> None:
    """Show or reset CnuasLink telemetry counters."""
    svc = _service().cnuaslink
    if action == "show":
        _emit(_run(lambda: svc.telemetry_dump()))
    elif action == "clear":
        _emit(_run(lambda: svc.telemetry_clear()))
    else:
        raise typer.BadParameter("action must be show or clear")


@fabric_app.command("version")
def fabric_version() -> None:
    """Show the CnuasLink daemon version."""
    _emit(_run(lambda: _service().cnuaslink.version()))


# --------------------------------------------------------------------------
# gpu
# --------------------------------------------------------------------------
@gpu_app.command("list")
def gpu_list() -> None:
    """List CnuasGPU devices."""
    data = _run(lambda: _service().gpu.list())
    table = Table("GPU", "SMs", "Mem (used/total)", "Link", "Source")
    for g in data:
        mem = f"{g.get('devmem_used', '?')}/{g.get('devmem_size', '?')}"
        table.add_row(
            str(g.get("gpu_id")),
            str(g.get("sm_count", "")),
            mem,
            "up" if g.get("link_up") else "down",
            str(g.get("source", "")),
        )
    _emit(data, table)


@gpu_app.command("info")
def gpu_info(gpu_id: int) -> None:
    """Show detailed info for one GPU."""
    _emit(_run(lambda: _service().gpu.info(gpu_id)))


@gpu_app.command("link")
def gpu_link(gpu_id: int) -> None:
    """Show a GPU's CnuasLink status."""
    _emit(_run(lambda: _service().gpu.link_status(gpu_id)))


# --------------------------------------------------------------------------
# nic
# --------------------------------------------------------------------------
@nic_app.command("list")
def nic_list() -> None:
    """List CnuasNIC / RDMA devices."""
    data = _run(lambda: _service().nic.list())
    table = Table("Device", "Ports", "GUID")
    for n in data:
        states = ",".join(str(p.get("state", "")) for p in n.get("ports", []))
        table.add_row(str(n.get("device")), states, str(n.get("node_guid", "")))
    _emit(data, table)


@nic_app.command("info")
def nic_info(device: str) -> None:
    """Show detailed info for one RDMA device."""
    _emit(_run(lambda: _service().nic.info(device)))


# --------------------------------------------------------------------------
# vm
# --------------------------------------------------------------------------
@vm_app.command("list")
def vm_list() -> None:
    """List known VMs and their state."""
    data = _run(lambda: _service().vm.list())
    table = Table("Name", "State", "PID", "SSH", "GPUs")
    for v in data:
        table.add_row(
            str(v.get("name")),
            str(v.get("state")),
            str(v.get("pid") or "-"),
            str(v.get("ssh_port") or "-"),
            ",".join(str(x) for x in v.get("gpu_ids", [])) or "-",
        )
    _emit(data, table)


@vm_app.command("status")
def vm_status(name: str) -> None:
    """Show one VM's state."""
    _emit(_run(lambda: _service().vm.status(name)))


@vm_app.command("up")
def vm_up(name: str, gpus: int = typer.Option(1, "--gpus")) -> None:
    """Bring up a VM from the golden image."""
    _emit(_run(lambda: _service().vm.up(name, gpus)))


@vm_app.command("down")
def vm_down(name: str, force: bool = typer.Option(False, "--force")) -> None:
    """Shut down a VM."""
    _emit(_run(lambda: _service().vm.down(name, force)))


@vm_app.command("reset")
def vm_reset(
    name: str,
    reset_type: str = typer.Option(
        "ForceRestart",
        "--reset-type",
        help="Redfish ResetType: " + ", ".join(RESET_TYPES),
    ),
) -> None:
    """Issue a Redfish reset against the blade's sled BMC."""
    _emit(_run(lambda: _service().vm.reset(name, reset_type)))


@vm_app.command("lab")
def vm_lab() -> None:
    """Bring up the default two-VM lab (vm-a + vm-b)."""
    _emit(_run(lambda: _service().vm.lab()))


# --------------------------------------------------------------------------
# sled
# --------------------------------------------------------------------------
@sled_app.command("list")
def sled_list() -> None:
    """List blades that a sled BMC manages, and where that BMC is."""
    data = _run(lambda: _service().sled.list())
    table = Table("VM", "BMC endpoint")
    for entry in data:
        table.add_row(entry["vm"], entry["endpoint"])
    _emit(data, table)


@sled_app.command("power")
def sled_power(name: str) -> None:
    """Ask a sled BMC what state it believes its host is in."""
    _emit(_run(lambda: {"vm": name, "power_state": _service().sled.power_state(name)}))


# --------------------------------------------------------------------------
# api
# --------------------------------------------------------------------------
@app.command("api")
def api(
    host: Optional[str] = typer.Option(None, "--host", help="Bind address."),
    port: Optional[int] = typer.Option(None, "--port", help="Bind port."),
    reload: bool = typer.Option(False, "--reload", help="Auto-reload (dev only)."),
) -> None:
    """Run the Cnuas REST API service."""
    import uvicorn

    settings = Settings.from_env()
    bind_host = host or settings.api_host
    bind_port = port or settings.api_port
    console.print(
        f"[green]Cnuas REST API[/green] http://{bind_host}:{bind_port}  "
        f"(docs at /docs, openapi at /openapi.json)"
    )
    uvicorn.run(
        "cnuas.api.app:app",
        host=bind_host,
        port=bind_port,
        reload=reload,
    )


def run() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(app())
