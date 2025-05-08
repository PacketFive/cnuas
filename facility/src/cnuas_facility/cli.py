"""Command line entry point for the Cnuas facility twin.

    cnuas-facility build --out campus.usda
    cnuas-facility power
    cnuas-facility rooms
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config, plan, power, spec


def _campus(args: argparse.Namespace) -> spec.CampusSpec:
    return config.load_campus(args.config) if args.config else spec.default_campus()


def _build(args: argparse.Namespace) -> int:
    from . import usd  # imported lazily so `power` works without usd-core

    campus = _campus(args)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    stage = usd.write_campus(campus, str(out))
    prims = sum(1 for _ in stage.Traverse())

    report = power.campus_load(campus)
    print(f"Wrote {out} ({out.stat().st_size / 1_048_576:.1f} MiB, {prims:,} prims)")
    print(
        f"  {len(campus.buildings)} buildings, {campus.hall_count} data halls, "
        f"{report.rack_count:,} racks, {report.facility_mw:.0f} MW facility load"
    )
    return 0


def _power(args: argparse.Namespace) -> int:
    campus = _campus(args)
    print(power.format_report(power.campus_load(campus), depth=args.depth))
    return 0


def _rooms(args: argparse.Namespace) -> int:
    """List the room programme, which is the part worth reviewing against
    TIA-942 before anyone looks at the geometry."""
    planned = plan.plan_campus(_campus(args))

    for building in planned.buildings:
        print(f"\n{building.spec.label}  ({building.spec.shape}-shaped)")
        for room in building.rooms:
            rt = room.room_type
            tia = f"  [{rt.tia942}]" if rt.tia942 else ""
            print(f"  {room.name:<22} {rt.label:<34} {room.rect.area:>8,.0f} m2{tia}")

    return 0


def _live(args: argparse.Namespace) -> int:
    """Sample the emulated ORV3 shelf and animate the stage from it."""
    from pxr import Usd

    from . import live

    stage_path = Path(args.stage)
    if not stage_path.exists():
        print(
            f"{stage_path} does not exist. Generate it first:\n"
            f"    cnuas-facility build --out {stage_path}",
            file=sys.stderr,
        )
        return 1

    campus = _campus(args)
    stage = Usd.Stage.Open(str(stage_path))

    samples = max(1, int(args.duration / args.interval))
    print(
        f"Sampling the ORV3 shelf for up to {args.duration:.0f} s at "
        f"{args.interval:.1f} s into {stage_path}"
    )

    try:
        collected = live.run(
            stage,
            campus,
            samples=samples,
            interval=args.interval,
            fps=args.fps,
            deadline=args.duration,
            on_sample=lambda s: print("  " + live.format_sample(s, campus)),
        )
    except (ConnectionRefusedError, OSError) as error:
        print(
            f"Could not reach the shelf: {error}\n"
            "Start it with:\n"
            "    make -C bmc/firmware/orv3 firmware\n"
            "    renode bmc/renode/scripts/cnuas-orv3-power-shelf.resc",
            file=sys.stderr,
        )
        return 1

    out = Path(args.out) if args.out else stage_path
    stage.GetRootLayer().Export(str(out))

    first, last = collected[0], collected[-1]
    print(
        f"\nWrote {out} with {len(collected)} time samples over "
        f"{last.seconds:.1f} s"
    )
    print(
        f"  measured {first.measured_kw:.3f} kW to {last.measured_kw:.3f} kW "
        f"across {len(first.racks)} emulated rack(s)"
    )
    return 0


def _template(args: argparse.Namespace) -> int:
    destination = Path(args.out)
    config.write_template(destination)
    print(f"Wrote editable campus configuration to {destination}")
    return 0


def _validate(args: argparse.Namespace) -> int:
    try:
        campus = config.load_campus(args.config)
    except config.ConfigError as error:
        print(f"Invalid campus configuration:\n{error}", file=sys.stderr)
        return 1
    report = power.campus_load(campus)
    print(
        f"Valid: {campus.label}; {len(campus.buildings)} buildings, "
        f"{campus.hall_count} halls, {report.rack_count:,} racks, "
        f"{report.facility_mw:.1f} MW facility load"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cnuas-facility",
        description="Generate the Cnuas hyperscale AI datacenter campus twin.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_config(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--config",
            default="",
            help="strict JSON campus specification; omit for the reference campus",
        )

    build = subparsers.add_parser("build", help="write the campus as an OpenUSD stage")
    build.add_argument(
        "--out", default="build/campus.usda",
        help="output path; .usda is text and diffable, .usdc is binary and fast",
    )
    add_config(build)
    build.set_defaults(func=_build)

    power_cmd = subparsers.add_parser("power", help="print the power roll-up")
    power_cmd.add_argument("--depth", type=int, default=1, help="tree depth to print")
    add_config(power_cmd)
    power_cmd.set_defaults(func=_power)

    rooms = subparsers.add_parser("rooms", help="list the room programme")
    add_config(rooms)
    rooms.set_defaults(func=_rooms)

    live_cmd = subparsers.add_parser(
        "live",
        help="drive the stage from live ORV3 power shelf measurements",
    )
    live_cmd.add_argument("--stage", default="build/campus.usda")
    live_cmd.add_argument(
        "--out", default="", help="write here instead of over the input stage"
    )
    live_cmd.add_argument(
        "--duration", type=float, default=30.0, help="seconds to sample for"
    )
    live_cmd.add_argument(
        "--interval", type=float, default=1.0, help="seconds between samples"
    )
    live_cmd.add_argument(
        "--fps", type=float, default=24.0, help="USD time codes per second"
    )
    add_config(live_cmd)
    live_cmd.set_defaults(func=_live)

    template = subparsers.add_parser(
        "template", help="write an editable reference campus JSON specification"
    )
    template.add_argument("--out", default="campus.json")
    template.set_defaults(func=_template)

    validate = subparsers.add_parser(
        "validate", help="validate a campus JSON specification without writing USD"
    )
    validate.add_argument("--config", required=True)
    validate.set_defaults(func=_validate)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except config.ConfigError as error:
        print(f"Invalid campus configuration:\n{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
