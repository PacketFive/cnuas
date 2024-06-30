"""Typer root for ``cnuas-tools``.

Subcommands are organised as separate Typer apps (one per group) so that
new groups can be added without touching the others. Each group lives in
its own subpackage:

    cnuas_tools.pkg.cli      ->  cnuas-tools pkg ...
    cnuas_tools.image.cli    ->  cnuas-tools image ...
    cnuas_tools.vm.cli       ->  cnuas-tools vm ...
    cnuas_tools.release.cli  ->  cnuas-tools release ...
    cnuas_tools.sledbmc.cli  ->  cnuas-tools sledbmc ...
"""

from __future__ import annotations

import typer

from cnuas_tools.deploy.cli import app as deploy_app
from cnuas_tools.image.cli import app as image_app
from cnuas_tools.log import configure as configure_logging
from cnuas_tools.pkg.cli import app as pkg_app
from cnuas_tools.release.cli import app as release_app
from cnuas_tools.sledbmc.cli import app as sledbmc_app
from cnuas_tools.version import __version__
from cnuas_tools.vm.cli import app as vm_app

app = typer.Typer(
    name="cnuas-tools",
    help="Cnuas build, image, and VM-lifecycle tools.",
    no_args_is_help=True,
    add_completion=True,
)

app.add_typer(pkg_app, name="pkg", help="Build and manage Cnuas Debian packages.")
app.add_typer(image_app, name="image", help="Build and inspect the golden VM image.")
app.add_typer(vm_app, name="vm", help="Bring up, tear down, and SSH to Cnuas VMs.")
app.add_typer(release_app, name="release", help="Publish artefacts to GitHub Releases.")
app.add_typer(deploy_app, name="deploy", help="Install Cnuas artefacts from GitHub Releases.")
app.add_typer(sledbmc_app, name="sledbmc", help="Bridge a sled BMC's GPIO to a blade VM.")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"cnuas-tools {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging."),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """Top-level entrypoint; sets up logging before any subcommand runs."""
    configure_logging(verbose=verbose)
    _ = version  # consumed by the callback above


if __name__ == "__main__":  # pragma: no cover
    app()
