#!/usr/bin/env python3
"""Drive an IT load profile into the emulated ORV3 power shelf.

Real PSUs do not choose how much current they deliver. The rack does, and the
rack's draw is the sum of whatever the blades happen to be doing. Until Cnuas
boots real workloads on the emulated blades, something has to stand in for
that. This script is that stand-in.

It talks to the Renode monitor over telnet and writes the runtime load register
at 0x30000010 on every satellite machine. The firmware re-reads that word on
each plant tick, so the PSU output current, output power, input power,
efficiency and inlet temperature all move in response, and anything reading the
shelf over RS-485 sees a rack that breathes.

Start Renode with a monitor port:

    renode --disable-xwt --port 1234 bmc/renode/scripts/cnuas-orv3-power-shelf.resc

then, in another shell:

    python3 bmc/renode/tests/orv3_load_driver.py --profile diurnal --duration 60

Profiles:

    idle      a rack sitting at its floor draw
    diurnal   a slow sine between the floor and the design load
    training  long plateaus near the design load with short checkpoint dips
    burst     square waves between idle and peak, the worst case for the grid
    step      a single step to --peak halfway through, for A/B checks
"""

from __future__ import annotations

import argparse
import math
import random
import socket
import sys
import time

# The satellites created by cnuas-orv3-power-shelf.resc.
MACHINES = [f"psu{i}" for i in range(6)] + [f"bbu{i}" for i in range(6)]

LOAD_REGISTER = 0x30000010

# Per-PSU amps. The reference rack draws about 6 kW off a 48 V busbar shared
# across six supplies, so roughly 21 A each is a believable idle. A GB200 class
# rack under training peaks far higher; 55 A each keeps every supply inside the
# 62.5 A the firmware models as full load.
FLOOR_A = 8.0
IDLE_A = 21.0
PEAK_A = 55.0

# Half period of the burst square wave.
BURST_PERIOD_S = 5.0


class Monitor:
    """A line-oriented client for the Renode monitor telnet port."""

    def __init__(self, host: str, port: int, timeout: float = 5.0) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._banner()

    def close(self) -> None:
        self.sock.close()

    def __enter__(self) -> "Monitor":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _banner(self) -> None:
        """Swallow whatever the monitor prints before its first prompt."""
        self.sock.settimeout(1.0)
        try:
            while True:
                if not self.sock.recv(4096):
                    break
        except (TimeoutError, socket.timeout):
            pass
        self.sock.settimeout(5.0)

    def commands(self, lines: list[str]) -> None:
        """Send a batch and drain whatever the monitor echoes back.

        One drain for the whole batch, not one per line. Draining after every
        command costs a socket timeout each time, which put a floor of several
        seconds under the update rate and made the faster profiles alias.
        """
        payload = "".join(line + "\n" for line in lines)
        self.sock.sendall(payload.encode("ascii"))

        self.sock.settimeout(0.25)
        try:
            while True:
                if not self.sock.recv(65536):
                    break
        except (TimeoutError, socket.timeout):
            pass
        self.sock.settimeout(5.0)

    def command(self, line: str) -> None:
        self.commands([line])

    def set_load(self, machines: list[str], amps: float) -> None:
        milliamps = max(0, int(round(amps * 1000.0)))
        batch: list[str] = []
        for name in machines:
            batch.append(f'mach set "{name}"')
            batch.append(f"sysbus WriteDoubleWord {LOAD_REGISTER:#x} {milliamps}")
        self.commands(batch)


def profile_value(name: str, elapsed: float, duration: float, peak: float) -> float:
    """Amps per PSU at ``elapsed`` seconds into a run of ``duration``."""
    fraction = elapsed / duration if duration > 0 else 0.0

    if name == "idle":
        return IDLE_A

    if name == "diurnal":
        # One full day compressed into the run.
        swing = (math.sin(2.0 * math.pi * fraction - math.pi / 2.0) + 1.0) / 2.0
        return FLOOR_A + swing * (peak - FLOOR_A)

    if name == "training":
        # Flat out, apart from a checkpoint every fifth of the run where the
        # GPUs stall on the storage fabric.
        phase = (fraction * 5.0) % 1.0
        if phase > 0.88:
            return IDLE_A
        return peak * random.uniform(0.94, 1.0)

    if name == "burst":
        # Toggled on wall time rather than on a fraction of the run, so the
        # square wave keeps its period whatever --duration is set to.
        return peak if int(elapsed / BURST_PERIOD_S) % 2 == 0 else FLOOR_A

    if name == "step":
        return IDLE_A if fraction < 0.5 else peak

    raise ValueError(f"unknown profile {name!r}")


PROFILES = ("idle", "diurnal", "training", "burst", "step")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1234, help="Renode monitor port")
    parser.add_argument("--profile", default="diurnal", choices=PROFILES)
    parser.add_argument("--duration", type=float, default=60.0, help="seconds")
    parser.add_argument("--interval", type=float, default=2.0, help="seconds")
    parser.add_argument("--peak", type=float, default=PEAK_A, help="amps per PSU")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument(
        "--machines",
        default=",".join(MACHINES),
        help="comma separated Renode machine names",
    )
    args = parser.parse_args()

    if args.seed is not None:
        random.seed(args.seed)

    machines = [name.strip() for name in args.machines.split(",") if name.strip()]

    try:
        monitor = Monitor(args.host, args.port)
    except OSError as exc:
        print(
            f"cannot reach the Renode monitor at {args.host}:{args.port}: {exc}\n"
            "Start Renode with --port 1234 and the power shelf script.",
            file=sys.stderr,
        )
        return 1

    print(
        f"driving {args.profile} into {len(machines)} nodes "
        f"for {args.duration:.0f}s, peak {args.peak:.1f} A per PSU"
    )

    started = time.monotonic()
    try:
        with monitor:
            while True:
                elapsed = time.monotonic() - started
                if elapsed > args.duration:
                    break
                amps = profile_value(
                    args.profile, elapsed, args.duration, args.peak
                )
                monitor.set_load(machines, amps)
                shelf_kw = amps * 6 * 48.0 / 1000.0
                print(
                    f"  t={elapsed:6.1f}s  {amps:5.1f} A/PSU  "
                    f"~{shelf_kw:5.1f} kW at the rack"
                )
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\ninterrupted")

    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
