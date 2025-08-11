#!/usr/bin/env python3
"""Open the generated campus in NVIDIA Isaac Sim.

Isaac Sim needs a GPU and its own Python, so this script is not run by the test
suite. Run it with Isaac's interpreter, not the system one:

    ./python.sh /path/to/cnuas/facility/scripts/open_in_isaac.py \\
        --stage /path/to/cnuas/facility/build/campus.usda

On Isaac Sim 5.x the launcher is ``isaacsim.simulation_app``; on 4.x it is
``omni.isaac.kit``. Both are tried, so this works either way.

Without ``--headless`` the viewport opens and stays open until the window is
closed. With ``--screenshot`` the stage is loaded, one frame is rendered to
that path and the app exits, which is what a render box wants.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _simulation_app(headless: bool):
    try:
        from isaacsim.simulation_app import SimulationApp  # Isaac Sim 5.x
    except ImportError:
        try:
            from omni.isaac.kit import SimulationApp  # Isaac Sim 4.x
        except ImportError:
            sys.exit(
                "Isaac Sim was not found. Run this with Isaac's own interpreter, "
                "for example ./python.sh from the Isaac Sim install directory."
            )

    return SimulationApp({"headless": headless, "renderer": "RayTracedLighting"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stage",
        default=str(Path(__file__).resolve().parents[1] / "build" / "campus.usda"),
        help="the .usda or .usdc file produced by `cnuas-facility build`",
    )
    parser.add_argument("--headless", action="store_true")
    parser.add_argument(
        "--screenshot", default="", help="write one frame here, then exit"
    )
    args = parser.parse_args(argv)

    stage_path = Path(args.stage).resolve()
    if not stage_path.exists():
        sys.exit(
            f"{stage_path} does not exist. Generate it first:\n"
            f"    cnuas-facility build --out {stage_path}"
        )

    app = _simulation_app(headless=args.headless or bool(args.screenshot))

    import omni.usd  # imported after the app exists, which is how Kit works

    context = omni.usd.get_context()
    context.open_stage(str(stage_path))

    # Seven hundred odd prims with materials on all of them, so give the asset
    # loader a moment before anything asks the stage a question.
    for _ in range(120):
        app.update()

    stage = context.get_stage()
    world = stage.GetPrimAtPath("/World")

    print(f"Opened {stage_path}")
    print(f"  {world.GetAttribute('cnuas:label').Get()}")
    print(f"  racks         {world.GetAttribute('cnuas:rackCount').Get():,}")
    print(f"  IT load       {world.GetAttribute('cnuas:power:itKw').Get() / 1000:.1f} MW")
    print(
        "  facility load "
        f"{world.GetAttribute('cnuas:power:facilityKw').Get() / 1000:.1f} MW"
    )
    print("  emulated racks at /World/Buildings/DC1/Halls/DH1/Racks/Rack_A01 and A02")

    if args.screenshot:
        import omni.kit.viewport.utility as viewport_utility

        viewport_utility.capture_viewport_to_file(
            viewport_utility.get_active_viewport(), args.screenshot
        )
        for _ in range(60):
            app.update()
        print(f"  wrote {args.screenshot}")
        app.close()
        return 0

    if args.headless:
        app.close()
        return 0

    while app.is_running():
        app.update()

    app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
