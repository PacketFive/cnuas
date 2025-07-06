# SPDX-License-Identifier: Apache-2.0
"""Tests for fitting and held-out error metrics."""

from __future__ import annotations

import pytest

from cnuas_timing.calibration import Observation, fit, validate
from cnuas_timing.model import ComponentProfile, Work


def test_fit_recovers_affine_correction():
    result = fit(
        "nic",
        "target-a",
        [
            Observation(100, 220),
            Observation(200, 420),
            Observation(300, 620),
        ],
    )
    assert result.scale == pytest.approx(2)
    assert result.offset_ns == pytest.approx(20)
    assert result.fit_rmse_ns == pytest.approx(0)


def test_one_observation_fits_scale_through_origin():
    result = fit("nic", "target-a", [Observation(100, 125)])
    assert result.scale == pytest.approx(1.25)
    assert result.offset_ns == 0


def test_equal_predictions_cannot_fit_affine_model():
    with pytest.raises(ValueError, match="distinct"):
        fit("nic", "target", [Observation(1, 2), Observation(1, 3)])


def test_nonpositive_slope_is_rejected():
    with pytest.raises(ValueError, match="non-positive"):
        fit("nic", "target", [Observation(1, 4), Observation(2, 3)])


def test_calibration_marks_component_and_names_target():
    calibration = fit("nic", "board-rev-a", [Observation(100, 120)])
    component = calibration.apply(ComponentProfile("nic", fixed_latency_ns=100))
    assert component.evidence == "calibrated"
    assert component.target == "board-rev-a"
    assert component.duration_ns(Work()) == pytest.approx(120)


def test_calibration_rejects_wrong_component():
    calibration = fit("nic", "target", [Observation(100, 120)])
    with pytest.raises(ValueError, match="not gpu"):
        calibration.apply(ComponentProfile("gpu"))


def test_validation_reports_expected_error_metrics():
    calibration = fit(
        "nic",
        "target",
        [Observation(100, 100), Observation(200, 200)],
    )
    report = validate(
        calibration,
        [Observation(100, 110), Observation(200, 180)],
    )
    assert report.mae_ns == pytest.approx(15)
    assert report.rmse_ns == pytest.approx((250 ** 0.5))
    assert report.mape_pct == pytest.approx((10 / 110 + 20 / 180) * 50)
    assert report.max_abs_error_ns == 20


def test_observation_rejects_zero_values():
    with pytest.raises(ValueError):
        Observation(0, 1)


def test_fit_and_validate_require_data():
    with pytest.raises(ValueError):
        fit("nic", "target", [])
    calibration = fit("nic", "target", [Observation(1, 1)])
    with pytest.raises(ValueError):
        validate(calibration, [])
