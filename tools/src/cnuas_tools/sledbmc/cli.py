"""``cnuas-tools sledbmc`` - couple an OpenBMC sled BMC to a blade VM."""

from __future__ import annotations

import json
import signal
import threading
from dataclasses import asdict
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from .blade import VmBlade
from .bridge import BridgeConfig, PinMap, PowerBridge
from .gpio import ASPEED_GPIO_PATH, QmpGpio

app = typer.Typer(no_args_is_help=True, help="Sled BMC power bridge.")
console = Console()


def _pins(power: str, reset: str, power_ok: str, post: str) -> PinMap:
    pins = PinMap(power_out=power, reset_out=reset, power_ok=power_ok, post_complete=post)
    try:
        pins.validate()
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=2) from e
    return pins


_QMP = typer.Option(..., "--qmp", help="UNIX socket of the sled BMC's QMP monitor.")
_VM = typer.Option(..., "--vm", help="Name of the blade VM this BMC controls.")
_QOM = typer.Option(ASPEED_GPIO_PATH, "--qom-path", help="QOM path of the GPIO controller.")
_POWER = typer.Option("gpioI0", "--power-pin", help="Pin the BMC drives as POWER_OUT.")
_RESET = typer.Option("gpioI1", "--reset-pin", help="Pin the BMC drives as RESET_OUT.")
_POWER_OK = typer.Option("gpioI2", "--power-ok-pin", help="Pin the BMC reads as POWER_OK.")
_POST = typer.Option("gpioI3", "--post-pin", help="Pin the BMC reads as POST_COMPLETE.")


@app.command("bridge")
def bridge_cmd(
    qmp: Path = _QMP,
    vm: str = _VM,
    qom_path: str = _QOM,
    power_pin: str = _POWER,
    reset_pin: str = _RESET,
    power_ok_pin: str = _POWER_OK,
    post_pin: str = _POST,
    interval: float = typer.Option(0.2, "--interval", help="Poll interval in seconds."),
    long_press: float = typer.Option(
        4.0, "--long-press", help="Seconds of hold that force power off."
    ),
    post_delay: float = typer.Option(
        5.0, "--post-delay", help="Seconds after power-on before POST_COMPLETE asserts."
    ),
    blade_arg: list[str] = typer.Option(
        None,
        "--blade-arg",
        help="Extra argument passed to `cnuas-tools vm up`; repeatable.",
    ),
) -> None:
    """Run the power bridge until interrupted.

    Reads the BMC's power and reset lines over QMP, drives the blade VM, and
    reports power-good and POST-complete back to the BMC.

    QEMU's monitor socket serves one client at a time, so nothing else may hold
    it while this runs; that includes `sledbmc status`.
    """
    config = BridgeConfig(
        pins=_pins(power_pin, reset_pin, power_ok_pin, post_pin),
        poll_interval=interval,
        long_press_seconds=long_press,
        post_complete_delay=post_delay,
    )
    gpio = QmpGpio(qmp, qom_path=qom_path)
    bridge = PowerBridge(gpio, VmBlade(vm, extra_up_args=blade_arg or []), config)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    console.print(f"[cyan]bridge[/cyan] {qmp} <-> vm {vm}; Ctrl-C to stop")
    try:
        bridge.run(stop)
    finally:
        gpio.close()


@app.command("status")
def status_cmd(
    qmp: Path = _QMP,
    vm: str = _VM,
    qom_path: str = _QOM,
    power_pin: str = _POWER,
    reset_pin: str = _RESET,
    power_ok_pin: str = _POWER_OK,
    post_pin: str = _POST,
    as_json: bool = typer.Option(False, "--json", help="Emit JSON instead of a table."),
) -> None:
    """Show the current level of every bridged pin and the blade's state."""
    config = BridgeConfig(pins=_pins(power_pin, reset_pin, power_ok_pin, post_pin))
    gpio = QmpGpio(qmp, qom_path=qom_path)
    try:
        snapshot = PowerBridge(gpio, VmBlade(vm), config).status()
    finally:
        gpio.close()

    if as_json:
        typer.echo(json.dumps(asdict(snapshot), indent=2))
        return

    table = Table(title=f"sled bmc {qmp.name} / vm {vm}")
    table.add_column("signal")
    table.add_column("pin")
    table.add_column("level")
    for signal_name, info in snapshot.pins.items():
        table.add_row(signal_name, info.pin, str(info.level))
    console.print(table)
    running = snapshot.blade_running
    console.print(f"blade: [{'green' if running else 'yellow'}]{'on' if running else 'off'}[/]")
