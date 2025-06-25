# SPDX-License-Identifier: Apache-2.0
"""Command line interface for predictions, calibration, and QEMU arguments."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .calibration import Observation, fit, validate
from .model import PipelineStage, Work, simulate
from .profiles import load_profile
from .qemu import deterministic_args


def _work(args: argparse.Namespace) -> Work:
    return Work(
        instructions=args.instructions,
        cycles=args.cycles,
        bytes=args.bytes,
        packets=args.packets,
        operations=args.operations,
    )


def _add_work(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--instructions", type=float, default=0)
    parser.add_argument("--cycles", type=float, default=0)
    parser.add_argument("--bytes", type=float, default=0)
    parser.add_argument("--packets", type=float, default=0)
    parser.add_argument("--operations", type=float, default=0)


def _predict(args: argparse.Namespace) -> int:
    component = load_profile(args.profile).component(args.component)
    duration = component.duration_ns(_work(args))
    print(
        json.dumps(
            {
                "component": component.name,
                "duration_ns": duration,
                "evidence": component.evidence,
                "target": component.target,
                "uncertainty_pct": component.uncertainty_pct,
            },
            indent=2,
        )
    )
    return 0


def _simulate(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    data = json.loads(Path(args.pipeline).read_text(encoding="utf-8"))
    stages = [
        PipelineStage(
            name=item["name"],
            component=item["component"],
            work=Work(**item.get("work", {})),
        )
        for item in data["stages"]
    ]
    result = simulate(
        profile,
        stages,
        jobs=args.jobs,
        arrival_interval_ns=args.arrival_interval_ns,
    )
    print(
        json.dumps(
            {
                "profile": f"{profile.name}:{profile.version}",
                "evidence": sorted(
                    {profile.component(stage.component).evidence for stage in stages}
                ),
                "jobs": result.jobs,
                "elapsed_ns": result.elapsed_ns,
                "mean_latency_ns": result.mean_latency_ns,
                "p95_latency_ns": result.p95_latency_ns,
                "throughput_per_second": result.throughput_per_second,
                "events": [asdict(event) for event in result.events]
                if args.trace
                else None,
            },
            indent=2,
        )
    )
    return 0


def _read_observations(path: str) -> list[Observation]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Observation(**item) for item in data["observations"]]


def _calibrate(args: argparse.Namespace) -> int:
    calibration = fit(
        args.component,
        args.target,
        _read_observations(args.observations),
    )
    print(json.dumps(asdict(calibration), indent=2))
    return 0


def _validate(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.calibration).read_text(encoding="utf-8"))
    from .calibration import Calibration

    calibration = Calibration(**data)
    report = validate(calibration, _read_observations(args.observations))
    print(json.dumps(asdict(report), indent=2))
    return 0


def _qemu_args(args: argparse.Namespace) -> int:
    print(" ".join(deterministic_args(args.shift)))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cnuas-timing",
        description="Cnuas calibrated virtual-time and performance model.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    predict = commands.add_parser("predict", help="predict one component service time")
    predict.add_argument("profile")
    predict.add_argument("component")
    _add_work(predict)
    predict.set_defaults(func=_predict)

    pipeline = commands.add_parser("simulate", help="simulate a JSON pipeline")
    pipeline.add_argument("profile")
    pipeline.add_argument("pipeline")
    pipeline.add_argument("--jobs", type=int, default=1)
    pipeline.add_argument("--arrival-interval-ns", type=float, default=0)
    pipeline.add_argument("--trace", action="store_true")
    pipeline.set_defaults(func=_simulate)

    calibrate = commands.add_parser("calibrate", help="fit physical measurements")
    calibrate.add_argument("component")
    calibrate.add_argument("target")
    calibrate.add_argument("observations")
    calibrate.set_defaults(func=_calibrate)

    check = commands.add_parser("validate", help="score held-out measurements")
    check.add_argument("calibration")
    check.add_argument("observations")
    check.set_defaults(func=_validate)

    qemu = commands.add_parser("qemu-args", help="print deterministic QEMU icount args")
    qemu.add_argument("--shift", type=int, default=0)
    qemu.set_defaults(func=_qemu_args)

    try:
        return args.func(args) if (args := parser.parse_args(argv)) else 0
    except (KeyError, ValueError, OSError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
