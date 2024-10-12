"""CLI tests for the ``pkg`` subcommand group.

Exercises the CliRunner path - no actual builds. Targets that would
otherwise invoke ``make`` are not built; we test `list` and the
behaviour of unknown / stub names.
"""

from __future__ import annotations

from typer.testing import CliRunner

from cnuas_tools.cli import app

runner = CliRunner()


def test_pkg_list_shows_real_targets() -> None:
    result = runner.invoke(app, ["pkg", "list"])
    assert result.exit_code == 0
    for n in (
        "cnuas-linux-image",
        "cnuas-gpu-modules",
        "cnuas-nic-modules",
        "cnuas-libcnuasrt",
        "cnuas-vswitchd",
        "cnuas-cli",
        "cnuas-link-cli",
    ):
        assert n in result.output
    # All ready now.
    assert "ready" in result.output


def test_pkg_build_unknown_target_errors() -> None:
    result = runner.invoke(app, ["pkg", "build", "definitely-not-a-target"])
    assert result.exit_code != 0
    assert "Unknown target" in result.output


def test_pkg_build_named_target_runs(tmp_path) -> None:
    """Building a single target dispatches without an argument-parse
    error. Whether the underlying build succeeds depends on the
    environment (compiler, libguestfs, etc.); we only check that the
    CLI plumbing works.
    """
    out = tmp_path / "out"
    result = runner.invoke(app, ["pkg", "build", "cnuas-libcnuasrt", "--out", str(out)])
    # 0 (succeeded) or 1 (build failed) are both acceptable here; 2 means
    # arg parse error which would be the real bug.
    assert result.exit_code in (0, 1)


def test_pkg_clean_creates_empty_out(tmp_path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "stale.deb").write_text("x")
    result = runner.invoke(app, ["pkg", "clean", "--out", str(out)])
    assert result.exit_code == 0
    assert out.is_dir()
    assert list(out.iterdir()) == []
