# SPDX-License-Identifier: Apache-2.0
"""Target-specific affine calibration and held-out error reporting."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .model import ComponentProfile


@dataclass(frozen=True)
class Observation:
    """One analytic prediction paired with a physical measurement."""

    predicted_ns: float
    measured_ns: float
    label: str = ""

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.predicted_ns)
            or not math.isfinite(self.measured_ns)
            or self.predicted_ns <= 0
            or self.measured_ns <= 0
        ):
            raise ValueError("prediction and measurement must be finite and positive")


@dataclass(frozen=True)
class Calibration:
    """Affine correction fitted for one component and physical target."""

    component: str
    target: str
    scale: float
    offset_ns: float
    observations: int
    fit_rmse_ns: float

    def predict(self, analytic_ns: float) -> float:
        return max(0.0, analytic_ns * self.scale + self.offset_ns)

    def apply(self, profile: ComponentProfile) -> ComponentProfile:
        if profile.name != self.component:
            raise ValueError(
                f"calibration is for {self.component}, not {profile.name}"
            )
        return replace(
            profile,
            evidence="calibrated",
            target=self.target,
            calibration_scale=self.scale,
            calibration_offset_ns=self.offset_ns,
        )


@dataclass(frozen=True)
class ErrorReport:
    """Error metrics over data not used to fit the calibration."""

    observations: int
    mae_ns: float
    rmse_ns: float
    mape_pct: float
    max_abs_error_ns: float


def fit(
    component: str,
    target: str,
    observations: list[Observation],
) -> Calibration:
    """Fit measured = scale * analytic + offset using least squares."""
    if not component or not target:
        raise ValueError("component and target must not be empty")
    if not observations:
        raise ValueError("at least one observation is required")

    if len(observations) == 1:
        scale = observations[0].measured_ns / observations[0].predicted_ns
        offset = 0.0
    else:
        x_mean = sum(item.predicted_ns for item in observations) / len(observations)
        y_mean = sum(item.measured_ns for item in observations) / len(observations)
        variance = sum((item.predicted_ns - x_mean) ** 2 for item in observations)
        if variance == 0:
            raise ValueError("at least two distinct predictions are required")
        covariance = sum(
            (item.predicted_ns - x_mean) * (item.measured_ns - y_mean)
            for item in observations
        )
        scale = covariance / variance
        offset = y_mean - scale * x_mean
        if scale <= 0:
            raise ValueError("observations produce a non-positive calibration scale")

    errors = [
        max(0.0, item.predicted_ns * scale + offset) - item.measured_ns
        for item in observations
    ]
    rmse = math.sqrt(sum(error * error for error in errors) / len(errors))
    return Calibration(
        component=component,
        target=target,
        scale=scale,
        offset_ns=offset,
        observations=len(observations),
        fit_rmse_ns=rmse,
    )


def validate(
    calibration: Calibration,
    observations: list[Observation],
) -> ErrorReport:
    """Evaluate a fitted calibration against held-out observations."""
    if not observations:
        raise ValueError("at least one held-out observation is required")
    errors = [
        calibration.predict(item.predicted_ns) - item.measured_ns
        for item in observations
    ]
    absolute = [abs(error) for error in errors]
    return ErrorReport(
        observations=len(observations),
        mae_ns=sum(absolute) / len(absolute),
        rmse_ns=math.sqrt(sum(error * error for error in errors) / len(errors)),
        mape_pct=100.0
        * sum(error / item.measured_ns for error, item in zip(absolute, observations))
        / len(observations),
        max_abs_error_ns=max(absolute),
    )
