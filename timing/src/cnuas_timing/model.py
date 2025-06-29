# SPDX-License-Identifier: Apache-2.0
"""Deterministic component and pipeline timing primitives."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

Evidence = Literal["analytic", "calibrated"]
ResourceMode = Literal["overlap", "serial"]


def _nonnegative(name: str, value: float) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


@dataclass(frozen=True)
class Work:
    """A component-independent description of one unit of work."""

    instructions: float = 0.0
    cycles: float = 0.0
    bytes: float = 0.0
    packets: float = 0.0
    operations: float = 0.0

    def __post_init__(self) -> None:
        for name in ("instructions", "cycles", "bytes", "packets", "operations"):
            _nonnegative(name, getattr(self, name))


@dataclass(frozen=True)
class ComponentProfile:
    """Rates and fixed cost for a named modelled resource.

    Dynamic costs either overlap, making the slowest resource the bottleneck,
    or run serially. Calibration is an affine correction fitted to physical
    measurements for a named target.
    """

    name: str
    fixed_latency_ns: float = 0.0
    instruction_rate_mips: float | None = None
    clock_mhz: float | None = None
    bandwidth_gbps: float | None = None
    packet_rate_mpps: float | None = None
    compute_tops: float | None = None
    lanes: int = 1
    resource_mode: ResourceMode = "overlap"
    evidence: Evidence = "analytic"
    target: str | None = None
    calibration_scale: float = 1.0
    calibration_offset_ns: float = 0.0
    uncertainty_pct: float | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("component name must not be empty")
        _nonnegative("fixed_latency_ns", self.fixed_latency_ns)
        for name in (
            "instruction_rate_mips",
            "clock_mhz",
            "bandwidth_gbps",
            "packet_rate_mpps",
            "compute_tops",
        ):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(f"{name} must be finite and positive")
        if self.lanes < 1:
            raise ValueError("lanes must be at least one")
        if self.resource_mode not in ("overlap", "serial"):
            raise ValueError("resource_mode must be overlap or serial")
        if not math.isfinite(self.calibration_scale) or self.calibration_scale <= 0:
            raise ValueError("calibration_scale must be finite and positive")
        if not math.isfinite(self.calibration_offset_ns):
            raise ValueError("calibration_offset_ns must be finite")
        if self.uncertainty_pct is not None:
            _nonnegative("uncertainty_pct", self.uncertainty_pct)
        if self.evidence == "calibrated" and not self.target:
            raise ValueError("a calibrated component requires a named target")

    def duration_ns(self, work: Work) -> float:
        """Return modelled service time, including any fitted correction."""
        terms: list[float] = []
        resources = (
            ("instructions", self.instruction_rate_mips, 1_000.0),
            ("cycles", self.clock_mhz, 1_000.0),
            ("bytes", self.bandwidth_gbps, 8.0),
            ("packets", self.packet_rate_mpps, 1_000.0),
            ("operations", self.compute_tops, 0.001),
        )
        for work_name, rate, factor in resources:
            amount = getattr(work, work_name)
            if amount and rate is None:
                raise ValueError(f"{self.name} has no rate for {work_name}")
            if amount:
                terms.append(amount * factor / rate)

        dynamic = (
            sum(terms)
            if self.resource_mode == "serial"
            else max(terms, default=0.0)
        )
        analytic = self.fixed_latency_ns + dynamic
        return max(
            0.0,
            analytic * self.calibration_scale + self.calibration_offset_ns,
        )


@dataclass(frozen=True)
class TimingProfile:
    """Versioned collection of component profiles."""

    name: str
    version: str
    components: dict[str, ComponentProfile]
    description: str = ""

    def __post_init__(self) -> None:
        if not self.name or not self.version:
            raise ValueError("profile name and version must not be empty")
        if not self.components:
            raise ValueError("profile must contain at least one component")
        for key, component in self.components.items():
            if key != component.name:
                raise ValueError(f"component key {key!r} does not match its name")

    def component(self, name: str) -> ComponentProfile:
        try:
            return self.components[name]
        except KeyError as error:
            raise KeyError(f"unknown component {name!r}") from error


@dataclass(frozen=True)
class PipelineStage:
    """One component visit in an end-to-end pipeline."""

    name: str
    component: str
    work: Work


@dataclass(frozen=True)
class Event:
    """One scheduled component visit, stored in integer picoseconds."""

    job: int
    stage: str
    component: str
    lane: int
    submitted_ps: int
    start_ps: int
    end_ps: int

    @property
    def queue_ns(self) -> float:
        return (self.start_ps - self.submitted_ps) / 1_000.0

    @property
    def duration_ns(self) -> float:
        return (self.end_ps - self.start_ps) / 1_000.0


@dataclass(frozen=True)
class SimulationResult:
    """End-to-end timing and the event trace used to derive it."""

    jobs: int
    events: tuple[Event, ...]
    submitted_ps: tuple[int, ...]
    completed_ps: tuple[int, ...]

    @property
    def latencies_ns(self) -> tuple[float, ...]:
        return tuple(
            (completed - submitted) / 1_000.0
            for submitted, completed in zip(self.submitted_ps, self.completed_ps)
        )

    @property
    def mean_latency_ns(self) -> float:
        values = self.latencies_ns
        return sum(values) / len(values) if values else 0.0

    @property
    def p95_latency_ns(self) -> float:
        values = sorted(self.latencies_ns)
        if not values:
            return 0.0
        return values[math.ceil(len(values) * 0.95) - 1]

    @property
    def elapsed_ns(self) -> float:
        if not self.completed_ps:
            return 0.0
        return (max(self.completed_ps) - min(self.submitted_ps)) / 1_000.0

    @property
    def throughput_per_second(self) -> float:
        return self.jobs * 1_000_000_000.0 / self.elapsed_ns if self.elapsed_ns else 0.0


@dataclass
class VirtualTimeline:
    """Integer-picosecond scheduler with deterministic lane selection."""

    profile: TimingProfile
    _available: dict[str, list[int]] = field(default_factory=dict, init=False)

    def reset(self) -> None:
        self._available.clear()

    def schedule(
        self,
        *,
        job: int,
        stage: PipelineStage,
        submitted_ps: int,
    ) -> Event:
        component = self.profile.component(stage.component)
        lanes = self._available.setdefault(component.name, [0] * component.lanes)
        lane = min(range(len(lanes)), key=lambda index: (lanes[index], index))
        start = max(submitted_ps, lanes[lane])
        duration = math.ceil(component.duration_ns(stage.work) * 1_000.0)
        end = start + duration
        lanes[lane] = end
        return Event(
            job=job,
            stage=stage.name,
            component=component.name,
            lane=lane,
            submitted_ps=submitted_ps,
            start_ps=start,
            end_ps=end,
        )


def simulate(
    profile: TimingProfile,
    stages: list[PipelineStage],
    *,
    jobs: int = 1,
    arrival_interval_ns: float = 0.0,
) -> SimulationResult:
    """Run repeated jobs through a sequential pipeline.

    Components contend independently. Repeated references to the same
    component share its lane availability and therefore model queueing.
    """
    if jobs < 1:
        raise ValueError("jobs must be at least one")
    if not stages:
        raise ValueError("pipeline must contain at least one stage")
    _nonnegative("arrival_interval_ns", arrival_interval_ns)

    timeline = VirtualTimeline(profile)
    interval_ps = math.ceil(arrival_interval_ns * 1_000.0)
    submitted: list[int] = []
    completed: list[int] = []
    events: list[Event] = []

    for job in range(jobs):
        job_submitted = job * interval_ps
        submitted.append(job_submitted)
        ready = job_submitted
        for stage in stages:
            event = timeline.schedule(job=job, stage=stage, submitted_ps=ready)
            events.append(event)
            ready = event.end_ps
        completed.append(ready)

    return SimulationResult(
        jobs=jobs,
        events=tuple(events),
        submitted_ps=tuple(submitted),
        completed_ps=tuple(completed),
    )
