"""Tests for the :mod:`cnuas_tools.run` subprocess wrapper.

Uses real /bin/true and /bin/false to avoid mocking subprocess; the
wrapper has no other state.
"""

from __future__ import annotations

import pytest

from cnuas_tools.run import RunError, require, run, which


def test_run_success_captures_stdout() -> None:
    proc = run(["printf", "hello"])
    assert proc.returncode == 0
    assert proc.stdout == "hello"


def test_run_check_raises_on_failure() -> None:
    with pytest.raises(RunError) as excinfo:
        run(["false"])
    assert excinfo.value.returncode == 1


def test_run_check_false_returns_failure() -> None:
    proc = run(["false"], check=False)
    assert proc.returncode == 1


def test_run_error_message_includes_cmd_and_streams() -> None:
    with pytest.raises(RunError) as excinfo:
        run(["sh", "-c", "echo out; echo err 1>&2; exit 7"])
    msg = str(excinfo.value)
    assert "7" in msg
    assert "out" in msg
    assert "err" in msg


def test_which_returns_path_for_present_binary() -> None:
    assert which("sh") is not None


def test_which_returns_none_for_missing_binary() -> None:
    assert which("definitely-not-a-real-program-xyz") is None


def test_require_raises_for_missing_binary() -> None:
    with pytest.raises(FileNotFoundError):
        require("definitely-not-a-real-program-xyz")


def test_require_returns_path_for_present_binary() -> None:
    p = require("sh")
    assert p.endswith("sh")
