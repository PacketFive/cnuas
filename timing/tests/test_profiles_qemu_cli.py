# SPDX-License-Identifier: Apache-2.0
"""Tests for profile I/O, QEMU mapping, and command-line output."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cnuas_timing import cli
from cnuas_timing.model import ComponentProfile, TimingProfile
from cnuas_timing.profiles import dump_profile, load_profile
from cnuas_timing.qemu import (
    deterministic_args,
    icount_elapsed_ns,
    icount_instruction_ns,
)


ROOT = Path(__file__).parents[1]
PROFILE = ROOT / "profiles" / "cnuas-analytic-v0.json"


def test_reference_profile_loads_all_cnuas_domains():
    profile = load_profile(PROFILE)
    assert {
        "bmc-rs485",
        "cnuasgpu-compute",
        "cnuaslink",
        "cnuasnic",
        "cnuasswitch",
        "facility-control",
        "guest-cpu-icount-shift0",
        "pcie-gen5-x16",
    } <= profile.components.keys()
    assert {item.evidence for item in profile.components.values()} == {"analytic"}


def test_profile_round_trip_is_stable(tmp_path):
    original = TimingProfile(
        "roundtrip",
        "1",
        {"cpu": ComponentProfile("cpu", clock_mhz=1000, notes="test")},
    )
    path = tmp_path / "profile.json"
    dump_profile(original, path)
    assert load_profile(path) == original


def test_profile_rejects_unknown_component_fields(tmp_path):
    for field in ("unknown", "name"):
        path = tmp_path / f"bad-{field}.json"
        path.write_text(
            json.dumps(
                {
                    "name": "bad",
                    "version": "1",
                    "components": {"x": {field: 1}},
                }
            )
        )
        with pytest.raises(ValueError, match="unknown fields"):
            load_profile(path)


@pytest.mark.parametrize("shift, expected", [(0, 1), (1, 2), (10, 1024)])
def test_icount_shift_maps_instruction_time(shift, expected):
    assert icount_instruction_ns(shift) == expected
    assert icount_elapsed_ns(10, shift) == expected * 10


def test_icount_rejects_invalid_shift_and_instruction_count():
    with pytest.raises(ValueError):
        icount_instruction_ns(-1)
    with pytest.raises(ValueError):
        icount_instruction_ns(11)
    with pytest.raises(ValueError):
        icount_elapsed_ns(-1, 0)


def test_qemu_arguments_are_deterministic_tcg_mode():
    args = deterministic_args(2)
    assert "tcg,thread=single" in args
    assert "shift=2,align=off,sleep=off" in args
    assert args[-1] == "clock=vm"


def test_predict_cli_labels_analytic_evidence(capsys):
    result = cli.main(
        [
            "predict",
            str(PROFILE),
            "guest-cpu-icount-shift0",
            "--instructions",
            "100",
        ]
    )
    output = json.loads(capsys.readouterr().out)
    assert result == 0
    assert output["duration_ns"] == 100
    assert output["evidence"] == "analytic"
    assert output["target"] is None


def test_simulate_cli_runs_example(capsys):
    result = cli.main(
        [
            "simulate",
            str(PROFILE),
            str(ROOT / "examples" / "rdma-gpu-pipeline.json"),
            "--jobs",
            "2",
        ]
    )
    output = json.loads(capsys.readouterr().out)
    assert result == 0
    assert output["jobs"] == 2
    assert output["mean_latency_ns"] > 0
    assert output["events"] is None


def test_cli_reports_bad_component(capsys):
    assert cli.main(["predict", str(PROFILE), "missing"]) == 2
    assert "unknown component" in capsys.readouterr().err
