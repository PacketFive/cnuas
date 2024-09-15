"""``cnuas-tools vm`` - VM lifecycle commands (Phase 6.2e)."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from cnuas_tools.config import load_paths
from cnuas_tools.log import get_logger
from cnuas_tools.run import which
from cnuas_tools.vm.engine import UpRequest
from cnuas_tools.vm.engine_qemu_direct import QemuDirectEngine
from cnuas_tools.vm.state import VmState, is_running, vm_dir

log = get_logger(__name__)
console = Console()

app = typer.Typer(
    help="Bring up, tear down, and SSH to Cnuas VMs.",
    no_args_is_help=True,
)


# ---- helpers ---------------------------------------------------------------


#: Default per-VM mapping. Two slots (vm-a, vm-b) are reserved with
#: deterministic ports / MACs / fabric sockets so users don't have to
#: pass --port and --gpu-id by hand for the common case.
_VM_DEFAULTS: dict[str, dict[str, str | int]] = {
    "vm-a": {
        "ssh_port": 2222,
        "fabric_port": 0,
        "mac": "52:54:00:42:00:01",
    },
    "vm-b": {
        "ssh_port": 2223,
        "fabric_port": 1,
        "mac": "52:54:00:42:00:02",
    },
}


def _golden_image() -> Path:
    """Locate the golden image.

    Lookup order (first hit wins):

      1. ``$CNUAS_DATA_DIR/images/current.qcow2`` symlink (set by
         ``cnuas-tools deploy install``).  This is the canonical
         deployed-mode path -- end users who pip-installed the wheel
         only ever have this.
      2. ``$CNUAS_DATA_DIR/images/cnuas-vm-v*.qcow2``: highest
         version wins.  Lets devs hand-drop images in the deploy
         tree without symlink wrangling.
      3. ``cnuas/out/cnuas-vm-v*.qcow2``: highest version wins.
         Source-tree builds end up here via ``image build``.
    """
    paths = load_paths()
    images_dir = paths.data_dir / "images"
    current = images_dir / "current.qcow2"
    if current.is_symlink() or current.is_file():
        return current.resolve()
    deployed = sorted(images_dir.glob("cnuas-vm-v*.qcow2"))
    if deployed:
        return deployed[-1]
    if paths.repo_root is not None:
        repo_candidates = sorted(paths.out_dir.glob("cnuas-vm-v*.qcow2"))
        if repo_candidates:
            return repo_candidates[-1]
    raise FileNotFoundError(
        f"no cnuas-vm-v*.qcow2 found.\n"
        f"  searched: {current}, {images_dir}/cnuas-vm-v*.qcow2"
        f"{(', ' + str(paths.out_dir) + '/cnuas-vm-v*.qcow2') if paths.repo_root else ''}\n"
        f"Run `cnuas-tools deploy install` (deployed) or "
        f"`cnuas-tools image build` (source tree)."
    )


def _switch_run_dir() -> Path:
    """Where the Cnuas switch listens. Matches CNUAS_RUN_DIR."""
    paths = load_paths()
    return paths.run_dir


def _fabric_socket(port: int) -> Path:
    """UNIX socket of switch port ``port``."""
    return _switch_run_dir() / f"port_{port}.sock"


def _start_switch_if_needed() -> int | None:
    """Start cnuas-vswitchd if it isn't already running.

    Returns the PID, or None if the switch binary is unavailable.
    """
    pidfile = _switch_run_dir() / "cnuas-vswitchd.pid"
    if pidfile.is_file():
        try:
            pid = int(pidfile.read_text().strip())
            os.kill(pid, 0)
            log.info("switch already running (pid=%d)", pid)
            return pid
        except (ValueError, ProcessLookupError):
            log.info("stale switch pid file; restarting")
            pidfile.unlink(missing_ok=True)

    repo_root = load_paths().repo_root
    if repo_root is None:
        # Deployed mode: the daemon was installed by `apt install`
        # via the cnuas-vswitchd .deb, so it lives on $PATH.
        from shutil import which
        bin_str = which("cnuas-vswitchd")
        if bin_str is None:
            log.warning(
                "cnuas-vswitchd not on $PATH; switch will not start. "
                "Run `cnuas-tools deploy install` first."
            )
            return None
        bin_path = Path(bin_str)
    else:
        bin_path = (
            repo_root / "src" / "cnuasswitch" / "switch" / "build"
            / "cnuas-vswitchd"
        )
        if not bin_path.is_file():
            log.warning(
                "cnuas-vswitchd not built; switch will not start. Run "
                "`cnuas-tools pkg build cnuas-vswitchd` (or `make -C "
                "src/cnuasswitch/switch`) first."
            )
            return None

    run_dir = _switch_run_dir()
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "cnuas-vswitchd.log"
    log.info("starting switch -> %s (logs %s)", bin_path, log_path)
    proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
        [str(bin_path), "--run-dir", str(run_dir), "--foreground"],
        stdin=subprocess.DEVNULL,
        stdout=log_path.open("ab"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    pidfile.write_text(f"{proc.pid}\n")
    # Give it a moment to bind its sockets.
    time.sleep(0.4)
    return proc.pid


def _stop_switch() -> None:
    """Stop the switch we started via _start_switch_if_needed."""
    pidfile = _switch_run_dir() / "cnuas-vswitchd.pid"
    if not pidfile.is_file():
        return
    try:
        pid = int(pidfile.read_text().strip())
        log.info("stopping switch (pid=%d)", pid)
        os.kill(pid, 15)  # SIGTERM
    except (ValueError, ProcessLookupError):
        pass
    pidfile.unlink(missing_ok=True)


# ---- commands --------------------------------------------------------------


@app.command("up")
def up(
    name: str = typer.Argument(..., help="VM name (e.g. vm-a)."),
    gpus: int = typer.Option(1, "--gpus", help="Number of CnuasGPU devices to attach."),
    port: int = typer.Option(
        -1,
        "--port",
        help="Fabric switch port number (default: auto from vm-a/vm-b defaults).",
    ),
    ssh_port: int = typer.Option(
        -1,
        "--ssh-port",
        help="Host TCP port forwarded to guest :22 (default: auto).",
    ),
    vcpus: int = typer.Option(4, "--vcpus", help="vCPU count."),
    ram_gb: int = typer.Option(4, "--ram-gb", help="Guest RAM in GiB."),
    sol_socket: Path = typer.Option(
        None,
        "--sol-socket",
        help=(
            "UNIX socket of a sled BMC's host UART. When given, the guest "
            "console is connected to it instead of only serial.log, so the "
            "BMC can publish it as Serial over LAN."
        ),
    ),
) -> None:
    """Bring up a VM from the golden image."""
    paths = load_paths()
    defaults = _VM_DEFAULTS.get(name, {})
    if ssh_port < 0:
        ssh_port = int(defaults.get("ssh_port", 2222))
    if port < 0:
        port = int(defaults.get("fabric_port", 0))
    mac = str(defaults.get("mac", ""))

    image_path = _golden_image()
    vmdir = vm_dir(paths.data_dir, name)
    vmdir.mkdir(parents=True, exist_ok=True)
    overlay = vmdir / "disk.qcow2"
    seed_iso = vmdir / "seed.iso"

    # Allocate GPU IDs (1-based, deterministic per VM).
    base = port * 8 + 1
    gpu_ids = tuple(range(base, base + gpus))

    # Make sure the switch is running so the vNIC has somewhere to connect.
    _start_switch_if_needed()

    engine = QemuDirectEngine()
    result = engine.up(
        UpRequest(
            name=name,
            image_path=image_path,
            overlay_disk=overlay,
            seed_iso=seed_iso,
            ssh_port=ssh_port,
            fabric_socket=_fabric_socket(port),
            gpu_ids=gpu_ids,
            vcpus=vcpus,
            ram_gb=ram_gb,
            mac=mac,
            sol_socket=sol_socket,
        )
    )
    console.print(f"[green]up[/green]     {name} pid={result.pid} ssh_port={result.ssh_port}")
    console.print(f"        ssh   : ssh -p {result.ssh_port} cnuas@localhost")
    console.print(f"        console: cnuas-tools vm console {name}")


@app.command("down")
def down(
    name: str = typer.Argument(...),
    force: bool = typer.Option(False, "--force", help="SIGKILL instead of SIGTERM."),
) -> None:
    """Shut down a VM."""
    engine = QemuDirectEngine()
    engine.down(name, force=force)
    console.print(f"[yellow]down[/yellow]   {name}")


@app.command("console")
def console_cmd(
    name: str = typer.Argument(...),
) -> None:
    """Tail the serial-console log of a running VM."""
    paths = load_paths()
    vmdir = vm_dir(paths.data_dir, name)
    state = VmState.load(vmdir)
    if state is None:
        typer.echo(f"vm {name} not known", err=True)
        raise typer.Exit(code=2)
    log_path = vmdir / "serial.log"
    if not log_path.is_file():
        typer.echo(f"no serial.log at {log_path}", err=True)
        raise typer.Exit(code=2)
    console.print(f"[bold]tail -f {log_path}[/bold] (Ctrl-C to exit)")
    # Exec tail -f so the user gets a streaming view.
    os.execvp("tail", ["tail", "-n", "200", "-f", str(log_path)])


@app.command("ssh")
def ssh_cmd(
    name: str = typer.Argument(..., help="VM name."),
    cmd: list[str] = typer.Argument(
        None,
        help="Optional command to run remotely; omit for interactive shell.",
    ),
) -> None:
    """SSH into a running VM."""
    paths = load_paths()
    state = VmState.load(vm_dir(paths.data_dir, name))
    if state is None:
        typer.echo(f"vm {name} not known", err=True)
        raise typer.Exit(code=2)
    if not is_running(state):
        typer.echo(f"vm {name} is not running", err=True)
        raise typer.Exit(code=2)

    if which("ssh") is None:
        typer.echo("ssh not installed", err=True)
        raise typer.Exit(code=2)

    argv = [
        "ssh",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "UserKnownHostsFile=" + str(vm_dir(paths.data_dir, name) / "known_hosts"),
        "-p",
        str(state.ssh_port),
        "cnuas@localhost",
    ]
    if cmd:
        argv.extend(cmd)
    log.debug("ssh argv: %s", argv)
    os.execvp("ssh", argv)


@app.command("scp")
def scp_cmd(
    src: str = typer.Argument(..., help="Source path (LOCAL or NAME:REMOTE)."),
    dst: str = typer.Argument(..., help="Destination path (LOCAL or NAME:REMOTE)."),
) -> None:
    """Copy files to/from a running VM. Use ``NAME:PATH`` for the
    remote side; the tool rewrites it to the right ssh port."""
    paths = load_paths()

    def _resolve(part: str) -> str:
        if ":" not in part:
            return part
        head, rest = part.split(":", 1)
        state = VmState.load(vm_dir(paths.data_dir, head))
        if state is None:
            return part
        return f"cnuas@localhost:{rest}"

    # Pick the ssh_port from either side (whichever specifies a VM).
    port = None
    for part in (src, dst):
        if ":" in part:
            head = part.split(":", 1)[0]
            st = VmState.load(vm_dir(paths.data_dir, head))
            if st:
                port = st.ssh_port
                break
    if port is None:
        typer.echo("no VM referenced in src or dst", err=True)
        raise typer.Exit(code=2)

    argv = [
        "scp",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-P",
        str(port),
        _resolve(src),
        _resolve(dst),
    ]
    log.debug("scp argv: %s", argv)
    os.execvp("scp", argv)


@app.command("list")
def list_vms() -> None:
    """List known VMs and their state."""
    paths = load_paths()
    base = paths.vms_dir
    if not base.is_dir():
        typer.echo("no VMs registered.")
        return

    table = Table(show_header=True, header_style="bold")
    table.add_column("Name")
    table.add_column("State")
    table.add_column("PID")
    table.add_column("SSH port")
    table.add_column("Fabric socket")
    table.add_column("GPUs")
    for d in sorted(base.iterdir()):
        if not d.is_dir():
            continue
        state = VmState.load(d)
        if state is None:
            continue
        running = "running" if is_running(state) else "stopped"
        pid = str(state.pid) if state.pid else "-"
        gpus = ",".join(str(x) for x in state.gpu_ids) or "-"
        table.add_row(state.name, running, pid, str(state.ssh_port), state.fabric_socket, gpus)
    console.print(table)


@app.command("lab")
def lab() -> None:
    """Bring up the full demo lab (switch + vm-a + vm-b, both with 1 CnuasGPU)."""
    _start_switch_if_needed()
    up(name="vm-a", gpus=1, port=0, ssh_port=2222, vcpus=4, ram_gb=4)
    up(name="vm-b", gpus=1, port=1, ssh_port=2223, vcpus=4, ram_gb=4)


@app.command("lab-down")
def lab_down() -> None:
    """Tear down the demo lab."""
    paths = load_paths()
    for name in ("vm-a", "vm-b"):
        state = VmState.load(vm_dir(paths.data_dir, name))
        if state is not None and is_running(state):
            down(name=name, force=False)
    _stop_switch()


@app.command("destroy")
def destroy(
    name: str = typer.Argument(...),
    purge: bool = typer.Option(
        False, "--purge", help="Also delete the per-VM overlay disk and state dir."
    ),
) -> None:
    """Stop and optionally delete a VM."""
    paths = load_paths()
    engine = QemuDirectEngine()
    if engine.is_running(name):
        engine.down(name, force=True)
    if purge:
        d = vm_dir(paths.data_dir, name)
        if d.is_dir():
            log.info("removing %s", d)
            shutil.rmtree(d)
    console.print(f"[red]destroyed[/red] {name}")
