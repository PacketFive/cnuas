"""Tests for the live telemetry bridge.

A fake ORV3 shelf runs in-process, so the whole path from Modbus framing to USD
time samples is covered on a machine with no Renode, no GPU and no emulator.
The end-to-end run against the real shelf is a separate, manual step.
"""

from __future__ import annotations

import socket
import struct
import threading

import pytest

pytest.importorskip("pxr", reason="usd-core is required to test USD emission")

from pxr import Usd  # noqa: E402

from cnuas_facility import catalog, live, orv3, power, schema, spec, usd  # noqa: E402

REGMAP_PSU = "bmc/firmware/orv3/regmaps/orv3_psu.json"
REGMAP_BBU = "bmc/firmware/orv3/regmaps/orv3_bbu.json"


# --- A fake shelf ----------------------------------------------------------


class FakeShelf(threading.Thread):
    """A Modbus RTU slave set that behaves like the emulated power shelf.

    It answers on the same unit addresses with the same encodings, so the client
    under test cannot tell the difference. Load is settable, which is what makes
    it useful for asserting that a change on the wire reaches the stage.
    """

    daemon = True

    def __init__(self, *, psus: int = 6, load_a: float = 21.0) -> None:
        super().__init__()
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.port = self.server.getsockname()[1]
        self.psus = psus
        self.load_a = load_a
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()
        self.server.close()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        with conn:
            while not self._stop.is_set():
                try:
                    request = conn.recv(256)
                except OSError:
                    return
                if not request or len(request) < 8:
                    return

                unit, func, start, count = struct.unpack(">BBHH", request[:6])
                if func != 0x03:
                    continue

                words = self._registers(unit, start, count)
                if words is None:
                    continue  # unpopulated slot stays silent, as on a real bus

                body = bytes([unit, 0x03, len(words) * 2]) + b"".join(
                    struct.pack(">H", w) for w in words
                )
                conn.sendall(body + struct.pack("<H", orv3.crc16(body)))

    def _registers(self, unit: int, start: int, count: int) -> list[int] | None:
        if orv3.PSU_BASE <= unit < orv3.PSU_BASE + self.psus:
            return self._span(self._psu_table(), start, count)
        if orv3.BBU_BASE <= unit < orv3.BBU_BASE + 6:
            return self._span(self._bbu_table(), start, count)
        return None

    @staticmethod
    def _span(table: dict, start: int, count: int) -> list[int] | None:
        """Serve any contiguous span, the way the firmware does.

        A master is entitled to read a block that covers several fields at once
        so their values agree with each other. Holes in the map read as zero,
        which is what the firmware returns for an address it does not implement.
        """
        words = []
        for address in range(start, start + count):
            for base, value in table.items():
                if base <= address < base + len(value):
                    words.append(value[address - base])
                    break
            else:
                words.append(0)

        # A read that touches nothing at all is a read of an empty slot.
        if all(word == 0 for word in words) and not any(
            base <= start < base + len(value) for base, value in table.items()
        ):
            return None
        return words

    def _psu_table(self) -> dict[int, list[int]]:
        volts = 48.0 - 0.002 * self.load_a
        watts_out = volts * self.load_a
        watts_in = watts_out / 0.95

        return {
            8: self._string("CNUAS PS3000", 8),
            67: [5400],
            69: [self._fixed(25.0, 7)],
            79: [self._fixed(volts, 10)],
            80: [self._fixed(self.load_a, 6)],
            82: [self._fixed(watts_out, 3)],
            87: [self._fixed(watts_in, 3)],
            88: [self._fixed(230.0, 6)],
        }

    def _bbu_table(self) -> dict[int, list[int]]:
        return {
            8: self._string("CNUAS BBU-11S", 8),
            122: [int(round((25.0 + 273.15) / 0.1))],
            126: [100],
            128: [int(round(45.65 / 0.001))],
        }

    @staticmethod
    def _string(text: str, words: int) -> list[int]:
        raw = text.encode("ascii").ljust(words * 2, b"\x00")
        return [struct.unpack(">H", raw[i : i + 2])[0] for i in range(0, words * 2, 2)]

    @staticmethod
    def _fixed(value: float, precision: int) -> int:
        return int(round(value * (1 << precision))) & 0xFFFF


@pytest.fixture
def shelf():
    fake = FakeShelf()
    fake.start()
    yield fake
    fake.stop()


# --- The client ------------------------------------------------------------


def test_uri_round_trip():
    assert orv3.parse_modbus_uri("modbus-rtu://127.0.0.1:3485/0xc0") == (
        "127.0.0.1",
        3485,
        0xC0,
    )
    assert schema.modbus_uri(0xC5, port=9999).endswith("9999/0xc5")


def test_uri_rejects_nonsense():
    with pytest.raises(ValueError):
        orv3.parse_modbus_uri("http://example.com/0xc0")
    with pytest.raises(ValueError):
        orv3.parse_modbus_uri("modbus-rtu://127.0.0.1:3485")


def test_client_reads_a_populated_psu(shelf):
    with orv3.ShelfClient("127.0.0.1", shelf.port) as client:
        psu = client.read_psu(orv3.PSU_BASE)

    assert psu is not None
    assert psu.model == "CNUAS PS3000"
    assert psu.amps == pytest.approx(21.0, abs=0.02)
    assert 47.0 < psu.volts < 48.1
    assert psu.output_watts == pytest.approx(psu.volts * psu.amps, rel=0.01)
    assert psu.input_watts > psu.output_watts, "energy must not be created"


def test_client_reports_an_empty_slot_as_none(shelf):
    with orv3.ShelfClient("127.0.0.1", shelf.port, timeout=0.3) as client:
        assert client.read_psu(orv3.PSU_BASE + 7) is None


def test_shelf_reading_sums_the_rack(shelf):
    with orv3.ShelfClient("127.0.0.1", shelf.port) as client:
        reading = client.read_shelf()

    assert reading.populated == 6
    assert len(reading.bbus) == 6
    assert reading.state_of_charge == pytest.approx(100.0)
    # Six PSUs at roughly a kilowatt each, and the facility pays the input side.
    assert reading.input_watts > reading.output_watts
    assert 5.0 < reading.rack_kw < 8.0
    assert 0.90 < reading.efficiency < 1.0


def test_crc_matches_the_firmware():
    """Guards the framing itself.

    These are the same four vectors ``test_crc`` in
    ``bmc/firmware/orv3/test/test_orv3.c`` asserts on, so the Python master and
    the C slaves are provably computing the same CRC.
    """
    assert orv3.crc16(b"\x01\x03\x00\x00\x00\x01") == 0x0A84
    assert orv3.crc16(b"\xc0\x03\x00\x08\x00\x08") == 0x1FD5
    assert orv3.crc16(b"\xf7\x06\x00\x5e\x00\x01") == 0x4E3D
    assert orv3.crc16(b"\x40\x03\x00\x7e\x00\x01") == 0x03EB


def test_inlined_registers_match_the_generated_regmap():
    """The register table is inlined so the package works without the repo.

    That is only safe if it cannot drift, which is what this asserts.
    """
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    for path, table in ((REGMAP_PSU, orv3.PSU_REGISTERS), (REGMAP_BBU, orv3.BBU_REGISTERS)):
        regmap_path = root / path
        if not regmap_path.exists():
            pytest.skip(f"{path} is not present; running outside the repository")

        entries = {r["name"]: r for r in json.loads(regmap_path.read_text())["registers"]}

        for name, register in table.items():
            assert name in entries, f"{name} is not in {path}"
            entry = entries[name]
            assert register.begin == entry["begin"], name
            assert register.length == entry["length"], name
            assert register.fmt == entry["format"], name
            assert register.precision == entry.get("precision", 0), name
            assert register.scale == entry.get("scale", 1.0), name
            assert register.shift == entry.get("shift", 0.0), name
            assert register.sign == bool(entry.get("sign", False)), name


# --- The bridge ------------------------------------------------------------


def make_stage(tmp_path, shelf, name: str = "campus") -> Usd.Stage:
    """A generated campus, repointed at the fake shelf."""
    path = tmp_path / f"{name}.usda"
    usd.write_campus(spec.default_campus(), str(path))
    stage = Usd.Stage.Open(str(path))

    for prim in live.find_emulated_racks(stage):
        attr = prim.GetAttribute(schema.TELEMETRY_SOURCE)
        _, _, unit = orv3.parse_modbus_uri(attr.Get())
        attr.Set(schema.modbus_uri(unit, port=shelf.port))

    return stage


@pytest.fixture
def stage(tmp_path, shelf):
    return make_stage(tmp_path, shelf)


def test_emulated_racks_are_discovered_from_the_stage(stage):
    prims = live.find_emulated_racks(stage)
    assert len(prims) == 2
    assert all("DH1" in p.GetPath().pathString for p in prims)


def test_a_sample_measures_both_racks(stage):
    prims = live.find_emulated_racks(stage)
    sample = live.sample_once(stage, prims, index=0, seconds=0.0)

    assert len(sample.racks) == 2
    for rack in sample.racks:
        assert rack.populated == 6
        assert 5.0 < rack.kw < 8.0
    assert sample.rated_kw == pytest.approx(2 * catalog.CNUAS_ORV3.power_kw)
    assert 0.8 < sample.utilisation < 1.4


def test_running_writes_time_samples(stage):
    campus = spec.default_campus()
    samples = live.run(stage, campus, samples=3, interval=0.0, fps=24.0)

    assert len(samples) == 3

    rack = stage.GetPrimAtPath(samples[0].racks[0].prim_path)
    attr = rack.GetAttribute(schema.POWER_DRAW_KW)
    assert len(attr.GetTimeSamples()) == 3
    assert attr.Get(attr.GetTimeSamples()[0]) > 0.0


def test_the_measurement_reaches_the_campus_total(tmp_path, shelf):
    """The whole point: turn the load down on the wire, and the megawatts on the
    grid connection must fall.

    Two stages rather than two runs on one, because a second run starts its
    clock again and would land its samples on top of the first run's.
    """
    campus = spec.default_campus()

    def facility_mw(load_a: float, name: str) -> float:
        shelf.load_a = load_a
        stage = make_stage(tmp_path, shelf, name)
        samples = live.run(stage, campus, samples=1, interval=0.0, fps=24.0)
        world = stage.GetPrimAtPath("/World")
        return world.GetAttribute(schema.POWER_FACILITY_KW).Get(
            samples[0].seconds * 24.0
        ) / 1000.0

    busy = facility_mw(40.0, "busy")
    idle = facility_mw(5.0, "idle")

    assert busy > idle * 3, f"busy {busy:.0f} MW should dwarf idle {idle:.0f} MW"
    # 40 A across six PSUs is well above the reference rack's 6 kW rating, so
    # the extrapolated campus must exceed its design load.
    assert busy > power.campus_load(campus).facility_mw


def test_a_block_read_agrees_with_reading_one_at_a_time(shelf):
    """The block path is an optimisation, so it must not change the answers."""
    names = ["PSU_Output_Voltage", "PSU_Output_Current", "PSU_Output_Power"]
    with orv3.ShelfClient("127.0.0.1", shelf.port) as client:
        block = client.read_block(orv3.PSU_BASE, orv3.PSU_REGISTERS, names)
        one_by_one = {
            name: client.read_named(orv3.PSU_BASE, orv3.PSU_REGISTERS, name)
            for name in names
        }

    assert block == one_by_one


def test_efficiency_stays_physical(shelf):
    """A shelf that reports more out than in means the fields were sampled at
    different instants. Reading them in one transaction is what prevents it."""
    for load in (5.0, 21.0, 55.0):
        shelf.load_a = load
        with orv3.ShelfClient("127.0.0.1", shelf.port) as client:
            reading = client.read_shelf()
        assert 0.0 < reading.efficiency <= 1.0, f"{reading.efficiency} at {load} A"


def test_extrapolation_is_labelled(stage):
    """Scaling two racks to 1,920 is defensible only if it is declared."""
    live.run(stage, spec.default_campus(), samples=1, interval=0.0)
    world = stage.GetPrimAtPath("/World")

    assert world.GetAttribute(schema.SAMPLE_COUNT).Get(0.0) == 2
    assert world.GetAttribute(schema.UTILISATION).Get(0.0) > 0.0


def test_every_measured_value_lands_on_the_rack(stage, shelf):
    """Nothing that came off the wire should be dropped on the floor."""
    shelf.load_a = 30.0
    samples = live.run(stage, spec.default_campus(), samples=1, interval=0.0)
    time_code = samples[0].seconds * 24.0
    prim = live.find_emulated_racks(stage)[0]

    assert prim.GetAttribute(schema.LIVE_VOLTS_DC).Get(time_code) > 40.0
    assert 0.5 < prim.GetAttribute(schema.LIVE_EFFICIENCY).Get(time_code) <= 1.0
    assert prim.GetAttribute(schema.LIVE_STATE_OF_CHARGE).Get(time_code) > 0.0
    assert prim.GetAttribute(schema.LIVE_POPULATED).Get(time_code) == 6
    assert prim.GetAttribute(schema.THERMAL_INLET_C).Get(time_code) > 0.0


def test_design_figures_survive_as_the_default(stage):
    """A time-sampled attribute must still answer at the default time code with
    the design rating, so an unanimated viewer sees a sane campus."""
    rack_path = live.find_emulated_racks(stage)[0].GetPath().pathString
    rated = stage.GetPrimAtPath(rack_path).GetAttribute(schema.POWER_RATED_KW).Get()

    live.run(stage, spec.default_campus(), samples=2, interval=0.0)

    assert rated == pytest.approx(catalog.CNUAS_ORV3.power_kw)
    assert stage.GetPrimAtPath(rack_path).GetAttribute(
        schema.POWER_RATED_KW
    ).Get() == pytest.approx(rated)


def test_stage_time_range_is_set(stage):
    live.run(stage, spec.default_campus(), samples=3, interval=0.0, fps=24.0)
    assert stage.GetStartTimeCode() == pytest.approx(0.0)
    assert stage.GetTimeCodesPerSecond() == pytest.approx(24.0)


def test_a_dead_shelf_fails_loudly(stage, shelf):
    shelf.stop()
    with pytest.raises((orv3.ShelfError, OSError)):
        live.run(stage, spec.default_campus(), samples=1, interval=0.0)


def test_a_stage_without_telemetry_is_rejected(tmp_path):
    from pxr import UsdGeom

    empty = Usd.Stage.CreateNew(str(tmp_path / "empty.usda"))
    UsdGeom.Xform.Define(empty, "/World")

    with pytest.raises(ValueError, match="telemetry"):
        live.run(empty, spec.default_campus(), samples=1, interval=0.0)
