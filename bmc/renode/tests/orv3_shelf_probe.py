#!/usr/bin/env python3
"""Modbus RTU master that probes the Cnuas ORV3 power shelf over RS-485.

This is the end-to-end check for the emulated shelf. It speaks the same
protocol Meta's rackmon speaks to real ORV3 hardware: Modbus RTU framing on a
multi-drop RS-485 segment, PSUs at 0xC0 upwards and BBUs at 0x40 upwards.

The segment is reached through the Renode RS-485 socket bridge, which is the
same TCP endpoint the OpenBMC RMC attaches to with
``-serial tcp:127.0.0.1:3485``.

Usage:
    make -C bmc/firmware/orv3 firmware
    renode bmc/renode/scripts/cnuas-orv3-power-shelf.resc   # in another shell
    python3 bmc/renode/tests/orv3_shelf_probe.py
"""

from __future__ import annotations

import argparse
import json
import socket
import struct
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
REGMAP_DIR = REPO_ROOT / "bmc" / "firmware" / "orv3" / "regmaps"

PSU_BASE = 0xC0
BBU_BASE = 0x40


def crc16(data: bytes) -> int:
    """Modbus RTU CRC16: polynomial 0xA001, seed 0xFFFF."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def build_read(unit: int, start: int, count: int) -> bytes:
    body = struct.pack(">BBHH", unit, 0x03, start, count)
    return body + struct.pack("<H", crc16(body))


def build_write(unit: int, reg: int, value: int) -> bytes:
    body = struct.pack(">BBHH", unit, 0x06, reg, value)
    return body + struct.pack("<H", crc16(body))


class Rs485Master:
    """The RMC side of the segment."""

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.timeout = timeout
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)

    def close(self) -> None:
        self.sock.close()

    def _drain(self) -> None:
        """Discard anything left on the wire from a previous transaction."""
        self.sock.settimeout(0.05)
        try:
            while self.sock.recv(4096):
                pass
        except (socket.timeout, TimeoutError, BlockingIOError, OSError):
            pass
        finally:
            self.sock.settimeout(self.timeout)

    def transact(self, request: bytes, expected_len: int) -> bytes | None:
        self._drain()
        self.sock.sendall(request)

        data = b""
        try:
            while len(data) < expected_len:
                chunk = self.sock.recv(expected_len - len(data))
                if not chunk:
                    break
                data += chunk
        except (socket.timeout, TimeoutError):
            pass

        return data if data else None

    def read_registers(self, unit: int, start: int, count: int) -> list[int] | None:
        # addr + func + bytecount + payload + crc
        expected = 5 + count * 2
        resp = self.transact(build_read(unit, start, count), expected)

        if resp is None or len(resp) < 5:
            return None
        if resp[0] != unit:
            raise AssertionError(
                f"response came from unit 0x{resp[0]:02X}, expected 0x{unit:02X}"
            )
        if resp[1] & 0x80:
            raise AssertionError(
                f"unit 0x{unit:02X} raised exception {resp[2]} for register {start}"
            )
        if crc16(resp[:-2]) != struct.unpack("<H", resp[-2:])[0]:
            raise AssertionError(f"bad CRC in response from 0x{unit:02X}")

        payload = resp[3:-2]
        return [
            struct.unpack(">H", payload[i : i + 2])[0]
            for i in range(0, len(payload), 2)
        ]

    def write_register(self, unit: int, reg: int, value: int) -> bool:
        resp = self.transact(build_write(unit, reg, value), 8)
        return resp is not None and len(resp) == 8 and not (resp[1] & 0x80)


def load_map(name: str) -> dict:
    doc = json.loads((REGMAP_DIR / f"orv3_{name}.json").read_text())
    return {r["name"]: r for r in doc["registers"]}


def decode(reg: dict, words: list[int]):
    if reg["format"] == "STRING":
        raw = b"".join(struct.pack(">H", w) for w in words)
        return raw.decode("ascii", errors="replace").strip("\x00 ")

    raw = words[0]
    if reg.get("sign") and raw >= 0x8000:
        raw -= 0x10000

    value = raw / float(1 << reg.get("precision", 0))
    return value * reg.get("scale", 1.0) + reg.get("shift", 0.0)


def read_named(master: Rs485Master, unit: int, regmap: dict, name: str):
    reg = regmap[name]
    words = master.read_registers(unit, reg["begin"], reg["length"])
    if words is None:
        return None
    return decode(reg, words)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3485)
    parser.add_argument("--psus", type=int, default=6)
    parser.add_argument("--bbus", type=int, default=6)
    parser.add_argument("--timeout", type=float, default=3.0)
    args = parser.parse_args()

    psu_map = load_map("psu")
    bbu_map = load_map("bbu")

    master = Rs485Master(args.host, args.port, args.timeout)
    failures = 0

    print("ORV3 RS-485 shelf probe")
    print(f"  segment: {args.host}:{args.port}\n")

    print("PSUs")
    for slot in range(args.psus):
        unit = PSU_BASE + slot
        model = read_named(master, unit, psu_map, "PSU_MFR_Model")

        if model is None:
            print(f"  0x{unit:02X}  NO RESPONSE")
            failures += 1
            continue

        vout = read_named(master, unit, psu_map, "PSU_Output_Voltage")
        iout = read_named(master, unit, psu_map, "PSU_Output_Current")
        vin = read_named(master, unit, psu_map, "PSU_Input_Voltage_AC")
        temp = read_named(master, unit, psu_map, "PSU_Temp0_Inlet")
        fan = read_named(master, unit, psu_map, "PSU_RPM_Fan0")

        print(
            f"  0x{unit:02X}  {model:<14} vin={vin:6.1f}V vout={vout:5.2f}V "
            f"iout={iout:5.1f}A inlet={temp:5.1f}C fan={fan:.0f}rpm"
        )

        if not 40.0 <= vout <= 56.0:
            print(f"        ! output voltage {vout} outside the 48V class range")
            failures += 1

    print("\nBBUs")
    for slot in range(args.bbus):
        unit = BBU_BASE + slot
        model = read_named(master, unit, bbu_map, "Manufacture_Model")

        if model is None:
            print(f"  0x{unit:02X}  NO RESPONSE")
            failures += 1
            continue

        soc = read_named(master, unit, bbu_map, "Relative_State_Of_Charge")
        volts = read_named(master, unit, bbu_map, "Battery_Voltage")
        temp = read_named(master, unit, bbu_map, "Temp1")
        cell1 = read_named(master, unit, bbu_map, "Cell_Voltage1")

        print(
            f"  0x{unit:02X}  {model:<14} soc={soc:5.0f}% pack={volts:6.2f}V "
            f"cell1={cell1:.0f}mV temp={temp:5.1f}C"
        )

        if not 0 <= soc <= 100:
            print(f"        ! state of charge {soc} out of range")
            failures += 1

    # An unpopulated address must stay silent. That proves the multi-drop
    # filtering works, rather than one node answering on everyone's behalf.
    print("\nUnpopulated address")
    quiet = master.read_registers(PSU_BASE + 7, 8, 1)
    if quiet is None:
        print("  0xC7  silent, as expected")
    else:
        print(f"  0xC7  UNEXPECTED RESPONSE {quiet}")
        failures += 1

    master.close()

    print(f"\n{'FAILED' if failures else 'OK'}: {failures} problem(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
