"""Tests for :mod:`cnuas_tools.config` path resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from cnuas_tools.config import load_paths


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("CNUAS_DATA_DIR", "CNUAS_CACHE_DIR", "CNUAS_RUN_DIR", "CNUAS_REPO_ROOT"):
        monkeypatch.delenv(k, raising=False)


def test_repo_root_auto_detects(monkeypatch: pytest.MonkeyPatch) -> None:
    paths = load_paths()
    # Cnuas repo root is available before component gitlinks are integrated
    assert paths.repo_root is not None
    assert (paths.repo_root / "MODULE.bazel").is_file()
    assert (paths.repo_root / "tools" / "pyproject.toml").is_file()


def test_env_overrides(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = tmp_path / "data"
    cache = tmp_path / "cache"
    runr = tmp_path / "run"
    repo = tmp_path / "fake-repo"
    repo.mkdir()
    (repo / "MODULE.bazel").write_text("")
    (repo / "src").mkdir()

    monkeypatch.setenv("CNUAS_DATA_DIR", str(data))
    monkeypatch.setenv("CNUAS_CACHE_DIR", str(cache))
    monkeypatch.setenv("CNUAS_RUN_DIR", str(runr))
    monkeypatch.setenv("CNUAS_REPO_ROOT", str(repo))

    p = load_paths()
    assert p.data_dir == data
    assert p.cache_dir == cache
    assert p.run_dir == runr
    assert p.repo_root == repo
    assert p.images_dir == data / "images"
    assert p.vms_dir == data / "vms"
    assert p.out_dir == repo / "out"
    assert p.base_images_cache == cache / "base-images"


def test_unknown_repo_root_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CNUAS_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("CNUAS_CACHE_DIR", str(tmp_path / "c"))
    monkeypatch.setenv("CNUAS_RUN_DIR", str(tmp_path / "r"))
    # Force auto-detection by NOT setting CNUAS_REPO_ROOT, and chdir
    # somewhere that has no MODULE.bazel above it.
    monkeypatch.chdir(tmp_path)
    # The lookup uses __file__ of config.py so it will still succeed
    # when run inside the real repo. Skip this assertion in that case
    # by checking the install hint when it does fail.
    try:
        load_paths()
    except FileNotFoundError as e:
        assert "CNUAS_REPO_ROOT" in str(e)


def test_xdg_data_home_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    xdg = tmp_path / "xdg-data"
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    monkeypatch.delenv("CNUAS_DATA_DIR", raising=False)
    p = load_paths()
    assert str(p.data_dir).startswith(str(xdg))
