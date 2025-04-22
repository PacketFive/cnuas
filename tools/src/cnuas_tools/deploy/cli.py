"""``cnuas-tools deploy`` CLI.

End-user surface for the two-tier install model.  See
``docs/Cnuas_Deployment.md`` for the conceptual model and
``deploy/__init__.py`` for the short version.

Commands:
    cnuas-tools deploy install                       # bundle (latest)
    cnuas-tools deploy install --version v0.3.0       # bundle (pinned)
    cnuas-tools deploy install --component cnuasnic      # component (latest)
    cnuas-tools deploy install --component cnuasgpu \
                                --version v0.5.0       # component (pinned)
    cnuas-tools deploy list                           # show installed
    cnuas-tools deploy check                          # verify compat
    cnuas-tools deploy uninstall [--component NAME]   # remove

All commands honour:

    --ignore-kernel    bypass the running-kernel-vs-release-kernel
                       check (advanced; out-of-tree modules WILL
                       fail to load if kernels actually differ)
    --dry-run          fetch + verify; don't apt install
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from cnuas_tools.config import load_paths
from cnuas_tools.deploy import compat as compat_mod
from cnuas_tools.deploy import components as comp_reg
from cnuas_tools.deploy import github
from cnuas_tools.deploy import install as installer

log = logging.getLogger(__name__)
app = typer.Typer(
    name="deploy",
    help="Install / upgrade / remove Cnuas artefacts from GitHub Releases.",
    no_args_is_help=True,
)
console = Console()


# Asset name conventions.  Both the bundle and per-component Releases
# ship the compat.json under this exact filename so the CLI can find
# it without guessing.
_COMPAT_ASSET = "compat.json"


def _err(msg: str) -> "typer.Exit":
    console.print(f"[bold red]error[/]: {msg}")
    return typer.Exit(code=1)


def _fetch_release_and_compat(
    repo: str,
    tag: str | None,
    workdir: Path,
) -> tuple[github.Release, compat_mod.CompatBundle | compat_mod.CompatComponent]:
    """Resolve a release and download + parse its compat.json.

    Returns (release, compat).  Raises typer.Exit on any error.
    """
    try:
        rel = github.get_release(repo, tag)
    except github.ReleaseError as e:
        raise _err(str(e)) from e

    asset = rel.find_asset(_COMPAT_ASSET)
    if asset is None:
        raise _err(
            f"release {rel.tag} on {repo} has no {_COMPAT_ASSET} asset; "
            "this release was not produced by `cnuas-tools release publish` "
            "or predates the deployment system."
        )
    target = workdir / _COMPAT_ASSET
    try:
        github.download(asset, target, progress=False)
        compat = compat_mod.load(target)
    except (github.ReleaseError, compat_mod.CompatError) as e:
        raise _err(str(e)) from e
    return rel, compat


def _download_compat_assets(
    release: github.Release,
    compat: compat_mod.CompatBundle | compat_mod.CompatComponent,
    workdir: Path,
) -> list[Path]:
    """Download every asset declared in compat.assets.

    Verifies sha256 against the compat record (which is itself
    pinned by the Release's own asset name -> tag mapping).
    Returns the list of local paths in declared order.
    """
    paths: list[Path] = []
    for spec in compat.assets:
        a = release.find_asset(spec.name)
        if a is None:
            raise _err(
                f"compat.json declares asset {spec.name!r} but the "
                f"release has no such asset; release is corrupt."
            )
        dst = workdir / spec.name
        try:
            github.download(a, dst, expected_sha256=spec.sha256)
        except github.ReleaseError as e:
            raise _err(str(e)) from e
        paths.append(dst)
    return paths


@app.command("install")
def install(
    component: str = typer.Option(
        "cnuas", "--component", "-c",
        help="Component name; 'cnuas' = full bundle (default).",
    ),
    version: str | None = typer.Option(
        None, "--version", "-v",
        help="Release tag (e.g. v0.3.0). Default: latest.",
    ),
    ignore_kernel: bool = typer.Option(
        False, "--ignore-kernel",
        help="Don't refuse on kernel mismatch (you will likely break modprobe).",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run",
        help="Download + verify but don't apt install / move image.",
    ),
) -> None:
    """Install a Cnuas bundle or component from a GitHub Release."""
    try:
        comp = comp_reg.get(component)
    except KeyError as e:
        raise _err(str(e)) from e

    console.print(
        f"[bold]cnuas-tools deploy install[/]  repo=[cyan]{comp.repo}[/]  "
        f"tag=[cyan]{version or 'latest'}[/]  component=[cyan]{comp.name}[/]"
    )

    with tempfile.TemporaryDirectory(prefix="cnuas-deploy-") as td:
        workdir = Path(td)
        release, compat = _fetch_release_and_compat(comp.repo, version, workdir)
        console.print(f"resolved release: [green]{release.tag}[/]")
        console.print(f"compat.json: schema=[cyan]{compat.schema}[/]  "
                      f"kind=[cyan]{compat.kind}[/]  "
                      f"kernel=[cyan]{compat.kernel_version}[/]")

        # Kernel coherence: refuse early before we burn bandwidth.
        try:
            compat_mod.check_kernel(compat.kernel_version,
                                    ignore=ignore_kernel)
        except compat_mod.CompatError as e:
            raise _err(str(e)) from e

        # Pull every asset listed in compat.json.
        debs = _download_compat_assets(release, compat, workdir)
        console.print(f"downloaded {len(debs)} asset(s)")

        # The image is bundle-only.
        image_path: Path | None = None
        if isinstance(compat, compat_mod.CompatBundle) and compat.image:
            img_asset = release.find_asset(compat.image.name)
            if img_asset is None:
                raise _err(
                    f"compat.json declares image {compat.image.name!r} "
                    "but the release has no such asset."
                )
            image_path = workdir / compat.image.name
            try:
                github.download(img_asset, image_path,
                                expected_sha256=compat.image.sha256)
            except github.ReleaseError as e:
                raise _err(str(e)) from e

        if dry_run:
            console.print("[yellow]--dry-run: stopping before apt install[/]")
            return

        # Apt install in declared order; the bundle order is chosen
        # so depended-on .debs land first (e.g. modules before the
        # rdma provider that links against them).
        for deb in debs:
            console.print(f"installing [green]{deb.name}[/] ...")
            try:
                installer.apt_install_deb(deb)
            except installer.InstallError as e:
                raise _err(str(e)) from e

        # Drop the image (bundle only).
        installed_image: Path | None = None
        if image_path is not None:
            console.print(f"installing image [green]{image_path.name}[/] ...")
            try:
                installed_image = installer.install_image(image_path)
            except installer.InstallError as e:
                raise _err(str(e)) from e

        # Persist state.
        if isinstance(compat, compat_mod.CompatBundle):
            installer.record_bundle(compat, debs, installed_image)
        else:
            installer.record_component(compat, debs)

    console.print("[bold green]install complete.[/]")
    if isinstance(compat, compat_mod.CompatBundle):
        console.print(
            "Next: [cyan]cnuas-tools vm lab[/] brings up the lab "
            "(needs /dev/kvm group membership and the kernel modules "
            "loaded via [cyan]sudo modprobe cnuas_net cnuas_ib[/])."
        )


@app.command("list")
def list_cmd() -> None:
    """Show what's currently installed (per deploy.json state)."""
    state = installer.get_state()

    if state.bundle:
        b = state.bundle
        console.print(f"[bold]Bundle:[/] release=[green]{b.get('release')}[/]  "
                      f"kernel=[cyan]{b.get('kernel_version')}[/]  "
                      f"installed=[dim]{b.get('installed_at')}[/]")
        if b.get("image"):
            console.print(f"  image: {b['image']}")
    else:
        console.print("[dim]No bundle installed.[/]")

    if state.components:
        tab = Table("component", "version", "source", "installed",
                    title="Components")
        for name in sorted(state.components):
            c = state.components[name]
            tab.add_row(
                name,
                c.get("version", "?"),
                c.get("source", "?"),
                c.get("installed_at", "?"),
            )
        console.print(tab)
    else:
        console.print("[dim]No components recorded.[/]")


@app.command("check")
def check() -> None:
    """Re-validate installed-state kernel against the running kernel."""
    import platform
    running = platform.release()
    console.print(f"running kernel: [cyan]{running}[/]")
    state = installer.get_state()
    expected: str | None = None
    if state.bundle:
        expected = state.bundle.get("kernel_version") or None
    if expected is None and state.components:
        for c in state.components.values():
            if c.get("kernel_version"):
                expected = c["kernel_version"]
                break
    if expected is None:
        console.print("[yellow]nothing installed (no deploy.json or empty)[/]")
        return
    console.print(f"installed-for kernel: [cyan]{expected}[/]")
    if running == expected:
        console.print("[bold green]OK[/]")
    else:
        console.print(
            "[bold red]mismatch[/]: reboot into the matching kernel or "
            "reinstall against the running kernel."
        )
        raise typer.Exit(code=1)


@app.command("uninstall")
def uninstall(
    component: str | None = typer.Option(
        None, "--component", "-c",
        help="Component name; default: every installed .deb in deploy.json.",
    ),
) -> None:
    """Remove installed .debs (apt-get remove)."""
    state = installer.get_state()
    removed: list[str] = []
    if component:
        try:
            comp = comp_reg.get(component)
        except KeyError as e:
            raise _err(str(e)) from e
        for pat in comp.debs:
            pkg = pat.split("_", 1)[0]
            installer.apt_remove(pkg)
            removed.append(pkg)
    else:
        seen: set[str] = set()
        if state.bundle:
            for d in state.bundle.get("debs") or []:
                pkg = Path(d).name.split("_", 1)[0]
                if pkg in seen:
                    continue
                installer.apt_remove(pkg)
                seen.add(pkg)
                removed.append(pkg)
        for _cname, cstate in (state.components or {}).items():
            for d in cstate.get("debs") or []:
                pkg = Path(d).name.split("_", 1)[0]
                if pkg in seen:
                    continue
                installer.apt_remove(pkg)
                seen.add(pkg)
                removed.append(pkg)
    if removed:
        console.print(f"removed: {', '.join(removed)}")
    else:
        console.print("[yellow]nothing to remove[/]")
    # Note: we don't wipe deploy.json -- a second `deploy install`
    # should be able to upgrade in place.  `deploy install --version
    # X` will overwrite the entries naturally.


@app.command("paths")
def paths_cmd() -> None:
    """Print the install / image / state paths the deploy CLI uses."""
    p = load_paths()
    state_path = p.data_dir / "state" / "deploy.json"
    img_dir = p.data_dir / "images"
    console.print(f"data_dir:     [cyan]{p.data_dir}[/]")
    console.print(f"images_dir:   [cyan]{img_dir}[/]")
    console.print(f"current.qcow2: [cyan]{img_dir / 'current.qcow2'}[/]")
    console.print(f"state file:   [cyan]{state_path}[/]")


# Recommended kernel sysctls for the host that runs the VM lab.  The
# defaults clamp UDS socket buffers at ~208 KiB per direction, which
# is too small for the multi-packet RoCEv2 datapath (a 64 KiB WRITE
# burst from perftest fragments into 16 jumbo frames; tx_depth=128
# means ~18 MiB of inflight traffic between the switch and any one
# vNIC).  Without these bumps, frames are silently dropped at the
# switch <-> vNIC socket, the responder NAKs out-of-sequence, and
# multi-packet bandwidth tests fail with IBV_WC_REM_OP_ERR.
_HOST_SYSCTLS: dict[str, int] = {
    "net.core.rmem_max": 16 * 1024 * 1024,
    "net.core.wmem_max": 16 * 1024 * 1024,
    "net.unix.max_dgram_qlen": 2048,
}


@app.command("host-tune")
def host_tune(
    apply: bool = typer.Option(
        False, "--apply",
        help="Actually run `sudo sysctl -w`; default is dry-run.",
    ),
) -> None:
    """Show (or apply with --apply) the host sysctls the VM lab needs.

    Required so the switch <-> vNIC UDS sockets can absorb a
    multi-packet RoCEv2 burst.  Run once per host boot, or persist
    by adding the lines below to /etc/sysctl.d/99-cnuas.conf .
    """
    import subprocess
    console.print("[bold]Cnuas host sysctls:[/]")
    for k, v in _HOST_SYSCTLS.items():
        console.print(f"  {k} = {v}")
    if not apply:
        console.print(
            "\n[dim]Re-run with --apply to set them now,[/] or persist via\n"
            "[cyan]sudo tee /etc/sysctl.d/99-cnuas.conf <<EOF[/]\n"
            + "\n".join(f"{k} = {v}" for k, v in _HOST_SYSCTLS.items())
            + "\n[cyan]EOF\nsudo sysctl --system[/]"
        )
        return
    for k, v in _HOST_SYSCTLS.items():
        cmd = ["sudo", "sysctl", "-w", f"{k}={v}"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            console.print(f"[red]{k}: {r.stderr.strip()}[/]")
            raise typer.Exit(code=1)
        console.print(f"[green]ok[/] {k} = {v}")
