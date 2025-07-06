# SPDX-License-Identifier: Apache-2.0
"""Tests for component service times and deterministic scheduling."""

from __future__ import annotations

import pytest

from cnuas_timing.model import (
    ComponentProfile,
    PipelineStage,
    TimingProfile,
    VirtualTimeline,
    Work,
    simulate,
)


def profile(*components: ComponentProfile) -> TimingProfile:
    return TimingProfile("test", "1", {item.name: item for item in components})


def test_instruction_rate_converts_to_nanoseconds():
    cpu = ComponentProfile("cpu", instruction_rate_mips=1000)
    assert cpu.duration_ns(Work(instructions=2500)) == pytest.approx(2500)


def test_clock_converts_cycles_to_nanoseconds():
    gpu = ComponentProfile("gpu", clock_mhz=1000)
    assert gpu.duration_ns(Work(cycles=500)) == pytest.approx(500)


def test_bandwidth_converts_bytes_to_nanoseconds():
    link = ComponentProfile("link", bandwidth_gbps=100)
    assert link.duration_ns(Work(bytes=12500)) == pytest.approx(1000)


def test_packet_rate_converts_packets_to_nanoseconds():
    nic = ComponentProfile("nic", packet_rate_mpps=100)
    assert nic.duration_ns(Work(packets=100)) == pytest.approx(1000)


def test_compute_rate_converts_operations_to_nanoseconds():
    gpu = ComponentProfile("gpu", compute_tops=1)
    assert gpu.duration_ns(Work(operations=1_000_000)) == pytest.approx(1000)


def test_overlap_uses_bottleneck_resource():
    item = ComponentProfile(
        "item", bandwidth_gbps=8, packet_rate_mpps=1000, resource_mode="overlap"
    )
    assert item.duration_ns(Work(bytes=1000, packets=1)) == pytest.approx(1000)


def test_serial_adds_resource_costs():
    item = ComponentProfile(
        "item", bandwidth_gbps=8, packet_rate_mpps=1000, resource_mode="serial"
    )
    assert item.duration_ns(Work(bytes=1000, packets=1)) == pytest.approx(1001)


def test_fixed_and_calibrated_costs_are_applied():
    item = ComponentProfile(
        "item",
        fixed_latency_ns=10,
        clock_mhz=1000,
        calibration_scale=2,
        calibration_offset_ns=5,
    )
    assert item.duration_ns(Work(cycles=10)) == pytest.approx(45)


def test_missing_rate_rejects_work():
    with pytest.raises(ValueError, match="no rate for bytes"):
        ComponentProfile("cpu", clock_mhz=1000).duration_ns(Work(bytes=1))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"fixed_latency_ns": -1},
        {"clock_mhz": 0},
        {"bandwidth_gbps": -1},
        {"lanes": 0},
        {"calibration_scale": 0},
        {"resource_mode": "invalid"},
        {"evidence": "calibrated"},
    ],
)
def test_invalid_components_are_rejected(kwargs):
    with pytest.raises(ValueError):
        ComponentProfile("bad", **kwargs)


def test_work_rejects_negative_amounts():
    with pytest.raises(ValueError):
        Work(packets=-1)


def test_single_lane_queues_simultaneous_jobs():
    p = profile(ComponentProfile("device", fixed_latency_ns=100))
    result = simulate(
        p,
        [PipelineStage("run", "device", Work())],
        jobs=2,
    )
    assert result.latencies_ns == (100, 200)
    assert result.events[1].queue_ns == 100


def test_two_lanes_run_two_jobs_in_parallel():
    p = profile(ComponentProfile("device", fixed_latency_ns=100, lanes=2))
    result = simulate(
        p,
        [PipelineStage("run", "device", Work())],
        jobs=2,
    )
    assert result.completed_ps == (100_000, 100_000)
    assert {event.lane for event in result.events} == {0, 1}


def test_pipeline_is_sequential_with_independent_resources():
    p = profile(
        ComponentProfile("a", fixed_latency_ns=10),
        ComponentProfile("b", fixed_latency_ns=20),
    )
    result = simulate(
        p,
        [
            PipelineStage("first", "a", Work()),
            PipelineStage("second", "b", Work()),
        ],
    )
    assert result.mean_latency_ns == 30
    assert result.events[1].start_ps == result.events[0].end_ps


def test_arrival_interval_avoids_queueing():
    p = profile(ComponentProfile("device", fixed_latency_ns=100))
    result = simulate(
        p,
        [PipelineStage("run", "device", Work())],
        jobs=3,
        arrival_interval_ns=100,
    )
    assert result.latencies_ns == (100, 100, 100)
    assert result.throughput_per_second == pytest.approx(10_000_000)


def test_schedule_is_repeatable():
    p = profile(ComponentProfile("device", fixed_latency_ns=12.3456, lanes=2))
    stages = [PipelineStage("run", "device", Work())]
    assert simulate(p, stages, jobs=10) == simulate(p, stages, jobs=10)


def test_timeline_reset_clears_contention():
    p = profile(ComponentProfile("device", fixed_latency_ns=10))
    timeline = VirtualTimeline(p)
    stage = PipelineStage("run", "device", Work())
    timeline.schedule(job=0, stage=stage, submitted_ps=0)
    timeline.reset()
    assert timeline.schedule(job=1, stage=stage, submitted_ps=0).start_ps == 0


def test_p95_uses_nearest_rank():
    p = profile(ComponentProfile("device", fixed_latency_ns=10))
    result = simulate(p, [PipelineStage("run", "device", Work())], jobs=20)
    assert result.p95_latency_ns == 190


def test_simulation_rejects_empty_pipeline():
    with pytest.raises(ValueError, match="pipeline"):
        simulate(profile(ComponentProfile("a")), [], jobs=1)


def test_simulation_rejects_zero_jobs():
    with pytest.raises(ValueError, match="jobs"):
        simulate(
            profile(ComponentProfile("a")),
            [PipelineStage("a", "a", Work())],
            jobs=0,
        )
