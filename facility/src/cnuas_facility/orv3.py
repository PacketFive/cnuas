"""Read a Cnuas ORV3 power shelf over RS-485, from the facility twin's side.

This is the read half of the bridge between the emulator and the twin. It
speaks Modbus RTU to the shelf that Renode is running, the same protocol Meta's
rackmon speaks to real ORV3 hardware, and returns the watts a rack is actually
drawing.

The measurement is genuine. The firmware computes output power from a load
current it is given, applies a droop and an efficiency curve, and publishes the
result in registers 79, 80 and 82. Nothing here invents a number; it decodes
what the shelf reports.

The register definitions below are a small subset of the generated regmap at
``bmc/firmware/orv3/regmaps/orv3_psu.json``. They are inlined rather than read
from that file so an installed copy of this package works without the
repository present. ``test_orv3_client.py`` asserts the two agree, so drift is
caught rather than silently tolerated.
"""

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass, field

PSU_BASE = 0xC0
BBU_BASE = 0x40

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 3485


@dataclass(frozen=True)
class Register:
    """One entry of the ORV3 register map."""

    begin: int
    length: int
    fmt: str = "FLOAT"
    precision: int = 0
    scale: float = 1.0
    shift: float = 0.0
    sign: bool = False


PSU_REGISTERS: dict[str, Register] = {
    "PSU_MFR_Model": Register(begin=8, length=8, fmt="STRING"),
    "PSU_RPM_Fan0": Register(begin=67, length=1, fmt="INTEGER"),
    "PSU_Temp0_Inlet": Register(begin=69, length=1, precision=7, sign=True),
    "PSU_Output_Voltage": Register(begin=79, length=1, precision=10),
    "PSU_Output_Current": Register(begin=80, length=1, precision=6),
    "PSU_Output_Power": Register(begin=82, length=1, precision=3),
    "PSU_Input_Power": Register(begin=87, length=1, precision=3),
    "PSU_Input_Voltage_AC": Register(begin=88, length=1, precision=6),
}

BBU_REGISTERS: dict[str, Register] = {
    "Manufacture_Model": Register(begin=8, length=8, fmt="STRING"),
    "Temp1": Register(begin=122, length=1, scale=0.1, shift=-273.15),
    "Relative_State_Of_Charge": Register(begin=126, length=1, fmt="INTEGER"),
    "Battery_Voltage": Register(begin=128, length=1, scale=0.001),
}


# --- Modbus RTU ------------------------------------------------------------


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


def decode(register: Register, words: list[int]):
    """Turn raw Modbus words into a value, per the ORV3 encoding rules."""
    if register.fmt == "STRING":
        raw = b"".join(struct.pack(">H", w) for w in words)
        return raw.decode("ascii", errors="replace").strip("\x00 ")

    raw = words[0]
    if register.sign and raw >= 0x8000:
        raw -= 0x10000

    value = raw / float(1 << register.precision)
    return value * register.scale + register.shift


class ShelfClient:
    """A Modbus RTU master on the shelf's RS-485 segment.

    The segment is reached through the TCP endpoint the Renode ``Rs485Segment``
    exposes, which is the same socket the OpenBMC RMC attaches to with
    ``-serial tcp:127.0.0.1:3485``. Only one master may be on a segment at a
    time, so do not run this alongside a live rackmon.
    """

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        timeout: float = 2.0,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)

    def __enter__(self) -> "ShelfClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self.sock.close()

    def _drain(self) -> None:
        """Discard anything left on the wire from a previous transaction.

        On a multi-drop segment a late reply from the last poll is
        indistinguishable from an early reply to this one, so the wire is
        cleared before every request.
        """
        self.sock.settimeout(0.05)
        try:
            while self.sock.recv(4096):
                pass
        except (socket.timeout, TimeoutError, BlockingIOError, OSError):
            pass
        finally:
            self.sock.settimeout(self.timeout)

    def read_registers(self, unit: int, start: int, count: int) -> list[int] | None:
        """Function code 0x03. Returns None if the unit does not answer."""
        expected = 5 + count * 2
        self._drain()
        self.sock.sendall(build_read(unit, start, count))

        data = b""
        try:
            while len(data) < expected:
                chunk = self.sock.recv(expected - len(data))
                if not chunk:
                    break
                data += chunk
        except (socket.timeout, TimeoutError):
            pass

        if len(data) < 5:
            return None
        if data[0] != unit:
            raise ShelfError(
                f"reply came from unit 0x{data[0]:02X}, expected 0x{unit:02X}"
            )
        if data[1] & 0x80:
            raise ShelfError(
                f"unit 0x{unit:02X} raised exception {data[2]} for register {start}"
            )
        if crc16(data[:-2]) != struct.unpack("<H", data[-2:])[0]:
            raise ShelfError(f"bad CRC in reply from unit 0x{unit:02X}")

        payload = data[3:-2]
        return [
            struct.unpack(">H", payload[i : i + 2])[0]
            for i in range(0, len(payload), 2)
        ]

    def read_named(self, unit: int, registers: dict[str, Register], name: str):
        register = registers[name]
        words = self.read_registers(unit, register.begin, register.length)
        if words is None:
            return None
        return decode(register, words)

    def read_block(
        self, unit: int, registers: dict[str, Register], names: list[str]
    ) -> dict[str, object] | None:
        """Read several registers in one transaction.

        Output power and input power taken in separate transactions can come
        from different instants, and on a rack whose load is moving that yields
        efficiencies above 100 percent. Real rackmon reads contiguous spans for
        the same reason, so read the whole span once and slice it up.
        """
        spans = [registers[name] for name in names]
        start = min(span.begin for span in spans)
        end = max(span.begin + span.length for span in spans)

        words = self.read_registers(unit, start, end - start)
        if words is None:
            return None

        out: dict[str, object] = {}
        for name, span in zip(names, spans):
            offset = span.begin - start
            out[name] = decode(span, words[offset : offset + span.length])
        return out

    def read_psu(self, unit: int) -> "PsuReading | None":
        """Poll one PSU. Returns None if the slot is empty."""
        model = self.read_named(unit, PSU_REGISTERS, "PSU_MFR_Model")
        if model is None:
            return None

        # One transaction for everything electrical, so the numbers agree with
        # each other, and one for the slower thermal and fan readings.
        power = self.read_block(
            unit,
            PSU_REGISTERS,
            [
                "PSU_Output_Voltage",
                "PSU_Output_Current",
                "PSU_Output_Power",
                "PSU_Input_Power",
            ],
        )
        if power is None:
            return None

        thermal = (
            self.read_block(
                unit, PSU_REGISTERS, ["PSU_RPM_Fan0", "PSU_Temp0_Inlet"]
            )
            or {}
        )

        return PsuReading(
            unit=unit,
            model=model,
            volts=power["PSU_Output_Voltage"] or 0.0,
            amps=power["PSU_Output_Current"] or 0.0,
            output_watts=power["PSU_Output_Power"] or 0.0,
            input_watts=power["PSU_Input_Power"] or 0.0,
            inlet_c=thermal.get("PSU_Temp0_Inlet") or 0.0,
            fan_rpm=int(thermal.get("PSU_RPM_Fan0") or 0),
        )

    def read_bbu(self, unit: int) -> "BbuReading | None":
        """Poll one BBU. Returns None if the slot is empty."""
        model = self.read_named(unit, BBU_REGISTERS, "Manufacture_Model")
        if model is None:
            return None

        block = self.read_block(
            unit,
            BBU_REGISTERS,
            ["Temp1", "Relative_State_Of_Charge", "Battery_Voltage"],
        )
        if block is None:
            return None

        return BbuReading(
            unit=unit,
            model=model,
            state_of_charge=float(block["Relative_State_Of_Charge"] or 0.0),
            pack_volts=block["Battery_Voltage"] or 0.0,
            temp_c=block["Temp1"] or 0.0,
        )

    def read_shelf(self, *, psus: int = 6, bbus: int = 6) -> "ShelfReading":
        """Poll every populated slot on the shelf."""
        reading = ShelfReading()

        for slot in range(psus):
            psu = self.read_psu(PSU_BASE + slot)
            if psu is not None:
                reading.psus.append(psu)

        for slot in range(bbus):
            bbu = self.read_bbu(BBU_BASE + slot)
            if bbu is not None:
                reading.bbus.append(bbu)

        return reading


class ShelfError(RuntimeError):
    """The shelf answered, but not in a way that makes sense."""


# --- Readings --------------------------------------------------------------


@dataclass
class PsuReading:
    """One PSU, as it reported itself."""

    unit: int
    model: str
    volts: float
    amps: float
    output_watts: float
    input_watts: float
    inlet_c: float
    fan_rpm: int

    @property
    def efficiency(self) -> float:
        return self.output_watts / self.input_watts if self.input_watts else 0.0


@dataclass
class BbuReading:
    """One battery backup unit."""

    unit: int
    model: str
    state_of_charge: float
    pack_volts: float
    temp_c: float


@dataclass
class ShelfReading:
    """Everything one poll of a shelf produced."""

    psus: list[PsuReading] = field(default_factory=list)
    bbus: list[BbuReading] = field(default_factory=list)

    @property
    def output_watts(self) -> float:
        """What the rack is drawing off the 48 V busbar."""
        return sum(p.output_watts for p in self.psus)

    @property
    def input_watts(self) -> float:
        """What the shelf is drawing from the busway.

        This is the number the facility cares about, because the conversion
        losses are paid for upstream of the rack and land in the hall as heat.
        """
        return sum(p.input_watts for p in self.psus)

    @property
    def rack_kw(self) -> float:
        return self.input_watts / 1000.0

    @property
    def efficiency(self) -> float:
        return self.output_watts / self.input_watts if self.input_watts else 0.0

    @property
    def populated(self) -> int:
        return len(self.psus)

    @property
    def state_of_charge(self) -> float:
        """Mean state of charge of the ride-through batteries."""
        if not self.bbus:
            return 0.0
        return sum(b.state_of_charge for b in self.bbus) / len(self.bbus)


def parse_modbus_uri(uri: str) -> tuple[str, int, int]:
    """Split ``modbus-rtu://host:port/0xc0`` into host, port and unit address.

    This is the URI written onto emulated rack prims as
    ``cnuas:telemetry:source``, so this function is what turns a prim in the
    twin back into a socket and an address on the shelf.
    """
    if not uri.startswith("modbus-rtu://"):
        raise ValueError(f"not a Modbus RTU URI: {uri!r}")

    rest = uri[len("modbus-rtu://") :]
    authority, _, unit_text = rest.partition("/")
    if not unit_text:
        raise ValueError(f"no unit address in {uri!r}")

    host, _, port_text = authority.partition(":")
    port = int(port_text) if port_text else DEFAULT_PORT

    return host, port, int(unit_text, 0)
