#!/usr/bin/env python3
"""Operator control and rack level telemetry for the ORV3 power shelf.

The RS-485 segment carries the ORV3 protocol and nothing else, so power
faults are injected through a separate control channel the shelf daemon
opens rather than through registers the real map does not define.

    ./shelfctl.py status
    ./shelfctl.py mains off 0
    ./shelfctl.py watch
"""

from __future__ import annotations

import argparse
import socket
import sys
import time

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 3486


class Shelf:
    def __init__(self, host: str, port: int, timeout: float = 5.0) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.io = self.sock.makefile("rw", encoding="ascii", newline="\n")
        self.io.readline()  # greeting

    def command(self, text: str) -> list[str]:
        self.io.write(text + "\n")
        self.io.flush()
        # The daemon answers one command with one or more lines and does not
        # frame them, so the reply is taken as whatever arrives before a
        # short quiet period.
        self.sock.settimeout(0.6)
        lines: list[str] = []
        try:
            while True:
                line = self.io.readline()
                if not line:
                    break
                lines.append(line.rstrip("\r\n"))
        except (TimeoutError, socket.timeout):
            pass
        finally:
            self.sock.settimeout(5.0)
        return [line for line in lines if line]

    def close(self) -> None:
        try:
            self.io.write("quit\n")
            self.io.flush()
        except OSError:
            pass
        self.sock.close()


def parse_status(lines: list[str]) -> tuple[float, list[dict[str, str]]]:
    threshold = 0.0
    racks = []
    for line in lines:
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "shed-threshold" and len(fields) > 1:
            threshold = float(fields[1])
        elif fields[0] == "rack":
            record = {"rack": fields[1]}
            for field in fields[2:]:
                if "=" in field:
                    key, value = field.split("=", 1)
                    record[key] = value
            racks.append(record)
    return threshold, racks


STATE_LABEL = {
    "utility": "on utility feed",
    "battery": "on batteries",
    "shed": "shed, supplies held off",
}


def render(threshold: float, racks: list[dict[str, str]]) -> str:
    out = [
        f"{'RACK':<6}{'FEED':<10}{'STATE':<26}{'CHARGE':>8}"
        f"{'DC BUS':>10}{'PSU OUT':>10}{'AC IN':>10}"
    ]
    for record in racks:
        soc = float(record.get("soc", 0.0))
        out.append(
            f"{record['rack']:<6}"
            f"{record.get('mains', ''):<10}"
            f"{STATE_LABEL.get(record.get('state', ''), record.get('state', '')):<26}"
            f"{soc:>7.1f}%"
            f"{float(record.get('bus_w', 0.0)) / 1000:>9.2f}kW"
            f"{float(record.get('output_w', 0.0)) / 1000:>9.2f}kW"
            f"{float(record.get('input_w', 0.0)) / 1000:>9.2f}kW"
        )
    out.append("")
    out.append(f"A rack on batteries is shed at {threshold:.0f}% charge.")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("words", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    words = args.words or ["status"]

    try:
        shelf = Shelf(args.host, args.port)
    except OSError as exc:
        print(
            f"cannot reach the shelf control channel on "
            f"{args.host}:{args.port}, {exc}",
            file=sys.stderr,
        )
        return 1

    try:
        if words[0] == "watch":
            while True:
                threshold, racks = parse_status(shelf.command("status"))
                print("\033[2J\033[H", end="")
                print("ORV3 rack telemetry, live from the shelf\n")
                print(render(threshold, racks))
                time.sleep(args.interval)
        reply = shelf.command(" ".join(words))
        if words[0] == "status":
            threshold, racks = parse_status(reply)
            print(render(threshold, racks))
        else:
            print("\n".join(reply))
    except KeyboardInterrupt:
        print()
    finally:
        shelf.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
