"""``cnuas-tools release`` --- GitHub Releases publishing.

Two commands:

  * ``publish``  builds compat.json from ``out/``, then creates the
    Release (if missing) and uploads every artefact + the compat.json
    via the ``gh`` CLI.

  * ``verify``   downloads a published release into a temp dir and
    re-checks every sha256 against the compat.json.

Why ``gh`` and not raw REST API?  Token discovery (``gh auth login``,
``GH_TOKEN``, keyring), multipart upload, retries, and rate-limit
handling are all already solved.  Re-implementing them in the
publisher costs maintenance, gains nothing.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

import typer
from rich.console import Console

from cnuas_tools.config import load_paths
from cnuas_tools.deploy import compat as compat_mod
from cnuas_tools.deploy import github as gh_api
from cnuas_tools.release.manifest import (
    build_bundle_compat,
    build_component_compat,
)

log = logging.getLogger(__name__)
app = typer.Typer(help="Publish Cnuas artefacts to GitHub Releases.",
                  no_args_is_help=True)
console = Console()


def _need_gh() -> None:
    """Fail early if ``gh`` isn't installed or authenticated."""
    if not shutil.which("gh"):
        console.print(
            "[bold red]error[/]: the `gh` CLI is required for publishing.  "
            "Install: https://cli.github.com/  then `gh auth login`."
        )
        raise typer.Exit(code=1)
    r = subprocess.run(
        ["gh", "auth", "status"], capture_output=True, text=True
    )
    if r.returncode != 0:
        console.print(
            f"[bold red]error[/]: `gh auth status` failed:\n{r.stderr}"
            "\nRun [cyan]gh auth login[/] and retry."
        )
        raise typer.Exit(code=1)


def _gh(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    log.info("gh %s", " ".join(args))
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        console.print(
            f"[bold red]gh {args[0]} failed[/] (rc={r.returncode}):\n"
            f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        )
        raise typer.Exit(code=1)
    return r


@app.command("publish")
def publish(
    version: str = typer.Argument(..., help="Release tag (e.g. v0.3.0)."),
    repo: str = typer.Option("PacketFive/cnuas", "--repo",
                             help="GitHub repo to publish to."),
    component: str | None = typer.Option(
        None, "--component", "-c",
        help="Publish a per-component release instead of the bundle.",
    ),
    title: str | None = typer.Option(None, "--title", help="Release title."),
    notes: str | None = typer.Option(
        None, "--notes",
        help="Release notes; reads stdin if literal '-'.",
    ),
    draft: bool = typer.Option(True, "--draft/--no-draft",
                               help="Create as draft (default)."),
    prerelease: bool = typer.Option(False, "--prerelease",
                                    help="Mark as prerelease."),
) -> None:
    """Build compat.json from out/ and create the Release on GitHub."""
    _need_gh()
    paths = load_paths()
    if paths.repo_root is None:
        console.print(
            "[bold red]error[/]: publish needs the Cnuas source tree (out/ + "
            "linux/ + qemu/).  Run from a clone or set CNUAS_REPO_ROOT."
        )
        raise typer.Exit(code=1)
    repo_root = paths.repo_root
    out_dir = paths.out_dir
    if not out_dir.is_dir():
        console.print(f"[bold red]error[/]: {out_dir} doesn't exist.")
        raise typer.Exit(code=1)

    compat_obj: compat_mod.CompatBundle | compat_mod.CompatComponent
    if component:
        compat_obj, asset_paths = build_component_compat(
            component, version, out_dir, repo_root,
        )
    else:
        compat_obj, asset_paths = build_bundle_compat(
            version, out_dir, repo_root,
        )

    console.print(
        f"[bold]release publish[/]  repo=[cyan]{repo}[/]  "
        f"tag=[cyan]{version}[/]  "
        f"target=[cyan]{component or 'bundle'}[/]"
    )
    console.print(f"kernel: [cyan]{compat_obj.kernel_version}[/]  "
                  f"qemu: [cyan]{compat_obj.qemu_tag}[/]")
    console.print(f"assets to upload: [cyan]{len(asset_paths)}[/]")
    for p in asset_paths:
        console.print(f"  - {p.name}")

    with tempfile.TemporaryDirectory(prefix="cnuas-publish-") as td:
        workdir = Path(td)
        compat_path = workdir / "compat.json"
        compat_path.write_text(compat_mod.dumps(compat_obj), encoding="utf-8")

        # Read notes from stdin or file if requested.
        body = ""
        if notes == "-":
            import sys
            body = sys.stdin.read()
        elif notes:
            body = notes

        # gh release view: does the tag already exist?
        view = _gh(["release", "view", version, "--repo", repo],
                   check=False)
        if view.returncode != 0:
            create = [
                "release", "create", version,
                "--repo", repo,
                "--title", title or version,
            ]
            if draft:
                create.append("--draft")
            if prerelease:
                create.append("--prerelease")
            if body:
                create.extend(["--notes", body])
            else:
                create.extend(["--notes", ""])
            _gh(create)
            console.print(f"created release [green]{version}[/]")
        else:
            console.print(f"release [green]{version}[/] already exists; "
                          "uploading assets")

        # Upload everything: --clobber so re-runs replace old files.
        upload = [
            "release", "upload", version,
            *(str(p) for p in asset_paths),
            str(compat_path),
            "--repo", repo,
            "--clobber",
        ]
        _gh(upload)
        console.print(f"uploaded {len(asset_paths) + 1} asset(s)")
    console.print("[bold green]publish complete.[/]")


@app.command("verify")
def verify(
    version: str = typer.Argument(...),
    repo: str = typer.Option("PacketFive/cnuas", "--repo"),
) -> None:
    """Fetch a published release and re-verify every sha256."""
    try:
        rel = gh_api.get_release(repo, version)
    except gh_api.ReleaseError as e:
        console.print(f"[bold red]error[/]: {e}")
        raise typer.Exit(code=1) from e

    asset = rel.find_asset("compat.json")
    if asset is None:
        console.print("[bold red]error[/]: release has no compat.json")
        raise typer.Exit(code=1)
    with tempfile.TemporaryDirectory(prefix="cnuas-verify-") as td:
        workdir = Path(td)
        gh_api.download(asset, workdir / "compat.json", progress=False)
        compat_obj = compat_mod.load(workdir / "compat.json")
        console.print(f"compat.json: [green]ok[/] (schema={compat_obj.schema})")
        ok = True
        for spec in compat_obj.assets:
            a = rel.find_asset(spec.name)
            if a is None:
                console.print(f"  [red]MISSING[/] {spec.name}")
                ok = False
                continue
            try:
                gh_api.download(a, workdir / spec.name,
                                expected_sha256=spec.sha256, progress=False)
                console.print(f"  [green]ok[/]      {spec.name}")
            except gh_api.ReleaseError as e:
                console.print(f"  [red]FAIL[/]    {spec.name}: {e}")
                ok = False
        if isinstance(compat_obj, compat_mod.CompatBundle) and compat_obj.image:
            spec = compat_obj.image
            a = rel.find_asset(spec.name)
            if a is None:
                console.print(f"  [red]MISSING[/] {spec.name}")
                ok = False
            else:
                try:
                    gh_api.download(a, workdir / spec.name,
                                    expected_sha256=spec.sha256,
                                    progress=False)
                    console.print(f"  [green]ok[/]      {spec.name}")
                except gh_api.ReleaseError as e:
                    console.print(f"  [red]FAIL[/]    {spec.name}: {e}")
                    ok = False
    if ok:
        console.print("[bold green]all assets verified.[/]")
    else:
        raise typer.Exit(code=1)


@app.command("manifest")
def manifest(
    version: str = typer.Argument(..., help="Release tag, used in compat.json."),
    component: str | None = typer.Option(None, "--component", "-c"),
) -> None:
    """Print the compat.json that publish would generate (no upload)."""
    paths = load_paths()
    if paths.repo_root is None:
        console.print("[bold red]error[/]: manifest needs the Cnuas source tree.")
        raise typer.Exit(code=1)
    repo_root = paths.repo_root
    compat_obj: compat_mod.CompatBundle | compat_mod.CompatComponent
    if component:
        compat_obj, _ = build_component_compat(
            component, version, paths.out_dir, repo_root,
        )
    else:
        compat_obj, _ = build_bundle_compat(
            version, paths.out_dir, repo_root,
        )
    print(compat_mod.dumps(compat_obj), end="")
