"""Top-level CLI tests.

Exercises:
  - `cnuas-tools --version` prints the expected string.
  - `cnuas-tools --help` lists all four subcommand groups.
  - Each subcommand group's stub returns non-zero with a clear message.
"""

from __future__ import annotations

from typer.testing import CliRunner

from cnuas_tools.cli import app
from cnuas_tools.version import __version__

runner = CliRunner()


def test_version_flag_prints_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_help_lists_subcommands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for group in ("pkg", "image", "vm", "release"):
        assert group in result.output


def test_pkg_list_works() -> None:
    """``pkg list`` now lists targets (Phase 6.2c). Just make sure it
    succeeds; the detailed assertions live in tests/pkg/test_cli.py."""
    result = runner.invoke(app, ["pkg", "list"])
    assert result.exit_code == 0


def test_image_build_help_works_top_level() -> None:
    """``image build`` is implemented in Phase 6.2d. Just make sure
    the CLI dispatches with --help."""
    result = runner.invoke(app, ["image", "build", "--help"])
    assert result.exit_code == 0


def test_vm_up_is_implemented(tmp_path, monkeypatch) -> None:
    """vm up is implemented (Phase 6.2e). Without a golden image present
    it fails fast with FileNotFoundError; we just confirm the CLI
    dispatches into the implementation, not the old stub."""
    # Point CNUAS_REPO_ROOT at a tmp_path with no out/ so the lookup
    # fails cleanly; the test only cares that the CLI doesn't print
    # "Not yet implemented".
    monkeypatch.setenv("CNUAS_REPO_ROOT", str(tmp_path))
    monkeypatch.setenv("CNUAS_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "MODULE.bazel").write_text("")
    (tmp_path / "src").mkdir()
    result = runner.invoke(app, ["vm", "up", "vm-a"])
    assert "Not yet implemented" not in result.output


def test_release_publish_requires_gh_cli(monkeypatch) -> None:
    """`release publish` surfaces a clear error when the `gh` CLI is
    unavailable, rather than the old 'Not yet implemented' stub.

    `gh` is forced to look missing. Without that this test is not
    hermetic: on a machine where `gh` is installed *and* authenticated,
    the command proceeds and creates a real draft release on GitHub.
    """
    monkeypatch.setattr(
        "cnuas_tools.release.cli.shutil.which", lambda _cmd: None
    )
    result = runner.invoke(app, ["release", "publish", "0.2.0"])
    assert result.exit_code != 0
    assert "gh" in result.output.lower()
