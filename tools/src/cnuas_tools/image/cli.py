"""``cnuas-tools image`` - golden VM image builder."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from cnuas_tools.image.builder import ImageBuilder, ImageBuildError
from cnuas_tools.image.manifest import read_manifest, verify_image
from cnuas_tools.image.recipe import default_recipe_path, load_recipe
from cnuas_tools.log import get_logger

log = get_logger(__name__)
console = Console()

app = typer.Typer(help="Build and inspect the golden VM image.", no_args_is_help=True)


@app.command("build")
def build(
    recipe: Path = typer.Option(
        None,
        "--recipe",
        help=("Path to a recipe YAML; defaults to the bundled " "recipes/cnuas-vm.yaml."),
    ),
    out: Path = typer.Option(
        None,
        "--out",
        help="Output directory (default: <repo>/out/).",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help=(
            "Show the virt-customize and virt-sparsify invocations "
            "without running them. Useful for debugging recipes."
        ),
    ),
) -> None:
    """Produce cnuas-vm-vX.Y.Z.qcow2 with manifest and sha256."""
    recipe_path = recipe or default_recipe_path()
    log.info("recipe: %s", recipe_path)
    try:
        r = load_recipe(recipe_path)
    except (FileNotFoundError, KeyError, ValueError) as e:
        typer.echo(f"recipe error: {e}", err=True)
        raise typer.Exit(code=2) from e

    builder = ImageBuilder(r, dry_run=dry_run)
    try:
        result = builder.build(out_dir=out)
    except ImageBuildError as e:
        typer.echo(f"build failed: {e}", err=True)
        raise typer.Exit(code=1) from e

    console.print(f"[green]image  [/green] {result.image_path}")
    console.print(f"[green]sha256 [/green] {result.sha256_path}")
    console.print(f"[green]manifest[/green] {result.manifest_path}")


@app.command("inspect")
def inspect(
    image: Path = typer.Argument(
        ...,
        help="Path to a cnuas-vm-*.qcow2 (or its .manifest.json).",
    ),
) -> None:
    """Print the manifest of a built image."""
    if image.suffix == ".json":
        manifest_path = image
    else:
        manifest_path = image.with_suffix(image.suffix + ".manifest.json")
    try:
        manifest = read_manifest(manifest_path)
    except FileNotFoundError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=2) from e

    table = Table(show_header=False, box=None)
    table.add_column("Field", style="bold")
    table.add_column("Value")
    for k in ("name", "version", "built_at", "host", "git_sha", "kernel_version"):
        if k in manifest:
            table.add_row(k, str(manifest[k]))
    base = manifest.get("base_image", {})
    if isinstance(base, dict):
        table.add_row("base_image.url", str(base.get("url", "")))
        table.add_row("base_image.sha256", str(base.get("sha256", "")))
    table.add_row("image_sha256", str(manifest.get("image_sha256", "")))
    console.print(table)

    comps = manifest.get("components", {})
    if isinstance(comps, dict) and comps:
        ct = Table(show_header=True, header_style="bold", title="Components")
        ct.add_column("Package")
        ct.add_column("Version")
        ct.add_column("deb sha256 (first 12)")
        for name, info in sorted(comps.items()):
            assert isinstance(info, dict)
            sha = str(info.get("deb_sha256", ""))
            ct.add_row(name, str(info.get("version", "")), sha[:12] + ("…" if sha else ""))
        console.print(ct)

    log.debug("full manifest: %s", json.dumps(manifest, indent=2))


@app.command("verify")
def verify(
    image: Path = typer.Argument(..., help="Path to a cnuas-vm-*.qcow2."),
) -> None:
    """Verify a built image against its .sha256 sidecar."""
    try:
        ok = verify_image(image)
    except FileNotFoundError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=2) from e
    if ok:
        console.print(f"[green]OK[/green]   {image}")
        raise typer.Exit(code=0)
    console.print(f"[red]FAIL[/red] {image}")
    raise typer.Exit(code=1)
