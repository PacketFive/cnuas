"""Tests for the Target / registry abstractions."""

from __future__ import annotations

import pytest

from cnuas_tools.pkg.targets import (
    BuildContext,
    BuildResult,
    StubTarget,
    Target,
    available_targets,
    get_target,
)


def test_registry_has_all_real_targets() -> None:
    names = [t.name for t in available_targets()]
    # All targets are now real.
    for n in (
        "cnuas-linux-image",
        "cnuas-gpu-modules",
        "cnuas-nic-modules",
        "cnuas-libcnuasrt",
        "cnuas-vswitchd",
        "cnuas-cli",
        "cnuas-link-cli",
    ):
        assert n in names


def test_no_stub_targets_registered() -> None:
    """All stubs were promoted to real targets in Phase 6.2c."""
    assert all(not isinstance(t, StubTarget) for t in available_targets())


def test_get_target_unknown_raises() -> None:
    with pytest.raises(KeyError):
        get_target("definitely-not-a-target")


def test_stub_target_class_still_works(tmp_path) -> None:
    """The StubTarget class is still exported and behaves correctly when
    instantiated directly. We just no longer ship any stubs at registration
    time as of Phase 6.2c."""
    from cnuas_tools.config import load_paths

    stub = StubTarget(
        name="future-target",
        description="A future target",
        version="9.9.9",
        architecture="all",
        phase="Phase 999",
    )
    assert stub.name == "future-target"
    paths = load_paths()
    ctx = BuildContext(paths=paths, staging_root=tmp_path, out_dir=tmp_path)
    with pytest.raises(NotImplementedError):
        stub.build(ctx)


def test_real_target_has_required_fields() -> None:
    t = get_target("cnuas-libcnuasrt")
    assert t.name == "cnuas-libcnuasrt"
    assert t.version
    assert t.architecture in ("amd64", "arm64", "all")
    assert t.deb_filename == f"{t.name}_{t.version}_{t.architecture}.deb"


def test_target_subclass_must_implement_methods() -> None:
    """A class that doesn't override the abstract methods can't be
    instantiated."""

    class Incomplete(Target):  # missing version, architecture, build
        pass

    with pytest.raises(TypeError):
        Incomplete()  # type: ignore[abstract]


def test_build_result_immutable() -> None:
    r = BuildResult(target="x", version="0.1", artefacts=())
    with pytest.raises(AttributeError):
        r.target = "y"  # type: ignore[misc]
