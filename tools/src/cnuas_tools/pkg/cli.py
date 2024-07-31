"""``cnuas-tools pkg`` - Debian package builds."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from cnuas_tools.config import load_paths
from cnuas_tools.log import get_logger
from cnuas_tools.pkg.targets import BuildContext, StubTarget, Target, available_targets, get_target

log = get_logger(__name__)
console = Console()

app = typer.Typer(help="Build Cnuas Debian packages.", no_args_is_help=True)


@app.command("list")
def list_targets() -> None:
    """List available build targets."""
    targets = available_targets()
    if not targets:
        typer.echo("No targets registered.")
        raise typer.Exit(code=1)

    table = Table(show_header=True, header_style="bold")
    table.add_column("Target")
    table.add_column("Version")
    table.add_column("Arch")
    table.add_column("Status")
    table.add_column("Description")
    for t in targets:
        status = "stub" if isinstance(t, StubTarget) else "ready"
        table.add_row(t.name, t.version, t.architecture, status, t.description)
    console.print(table)


@app.command("build")
def build(
    targets: list[str] = typer.Argument(
        None,
        help="Targets to build (default: all real targets).",
    ),
    out: Path = typer.Option(
        None,
        "--out",
        help="Output directory for .deb files (default: <repo>/out/).",
    ),
) -> None:
    """Build one or more Debian package targets.

    Without arguments, builds every registered target that has a real
    implementation (stubs are skipped). With explicit names, the listed
    targets are built and any unknown / stub names produce errors.
    """
    paths = load_paths()
    out_dir = out if out else paths.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    selected: list[Target] = []
    if targets:
        for name in targets:
            try:
                selected.append(get_target(name))
            except KeyError as e:
                typer.echo(str(e), err=True)
                raise typer.Exit(code=2) from e
    else:
        selected = [t for t in available_targets() if not isinstance(t, StubTarget)]
        if not selected:
            typer.echo("No real targets registered.", err=True)
            raise typer.Exit(code=1)

    log.info("building %d target(s) -> %s", len(selected), out_dir)

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="cnuas-pkg-") as tmp:
        staging_root = Path(tmp)
        for target in selected:
            log.info("---- building %s ----", target.name)
            try:
                ctx = BuildContext(paths=paths, staging_root=staging_root, out_dir=out_dir)
                result = target.build(ctx)
                for art in result.artefacts:
                    console.print(f"[green]ok[/green] {art}")
            except NotImplementedError as e:
                console.print(f"[yellow]skip[/yellow] {target.name}: {e}")
            except Exception as e:
                log.error("%s failed: %s", target.name, e)
                failures.append(target.name)

    if failures:
        typer.echo(f"\nFailures: {', '.join(failures)}", err=True)
        raise typer.Exit(code=1)


@app.command("clean")
def clean(
    out: Path = typer.Option(
        None,
        "--out",
        help="Output directory to clean (default: <repo>/out/).",
    ),
) -> None:
    """Remove the out/ directory contents produced by ``pkg build``."""
    paths = load_paths()
    out_dir = out if out else paths.out_dir
    if out_dir.exists():
        log.info("removing %s", out_dir)
        shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
    else:
        log.info("nothing to clean at %s", out_dir)
