"""Tests for USD emission.

The stage is written to a temporary file and read back, so these assert on what
Isaac Sim would actually load rather than on what the writer intended.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("pxr", reason="usd-core is required to test USD emission")

from pxr import Usd, UsdGeom  # noqa: E402

from cnuas_facility import config, power, schema, spec, usd  # noqa: E402


@pytest.fixture(scope="module")
def stage(tmp_path_factory) -> Usd.Stage:
    path = tmp_path_factory.mktemp("usd") / "campus.usda"
    usd.write_campus(spec.default_campus(), str(path))
    return Usd.Stage.Open(str(path))


def test_stage_is_z_up_and_in_metres():
    """Isaac Sim and the Omniverse DSX blueprint both assume Z-up metres."""
    import tempfile
    import os

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "c.usda")
        stage = usd.write_campus(spec.default_campus(), path)
        assert UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.z
        assert UsdGeom.GetStageMetersPerUnit(stage) == pytest.approx(1.0)


def test_default_prim_is_world(stage):
    assert stage.GetDefaultPrim().GetPath().pathString == "/World"


def test_campus_prim_carries_the_power_roll_up(stage):
    world = stage.GetPrimAtPath("/World")
    report = power.campus_load(spec.default_campus())

    assert world.GetAttribute(schema.RACK_COUNT).Get() == report.rack_count
    assert world.GetAttribute(schema.POWER_IT_KW).Get() == pytest.approx(
        report.it_kw, rel=1e-4
    )
    assert world.GetAttribute(schema.POWER_FACILITY_KW).Get() == pytest.approx(
        report.facility_kw, rel=1e-4
    )


def test_every_building_is_present(stage):
    for name in ("DC1", "DC2", "DC3"):
        prim = stage.GetPrimAtPath(f"/World/Buildings/{name}")
        assert prim.IsValid(), name
        assert prim.GetAttribute(schema.KIND).Get() == "building"


def test_rooms_carry_their_tia942_names(stage):
    prim = stage.GetPrimAtPath("/World/Buildings/DC1/Rooms/MDA")
    assert prim.IsValid()
    assert "Main Distribution Area" in prim.GetAttribute(schema.TIA942).Get()
    assert prim.GetAttribute(schema.ROOM_CATEGORY).Get() == "network"


def test_detailed_hall_emits_every_rack(stage):
    racks = stage.GetPrimAtPath("/World/Buildings/DC1/Halls/DH1/Racks")
    assert racks.IsValid()
    assert len(racks.GetChildren()) == 120


def test_emulated_racks_carry_a_modbus_telemetry_source(stage):
    """These two racks are the bridge between the twin and the emulator: their
    power will be read live off the ORV3 RS-485 power shelf."""
    for name, address in (("Rack_A01", "0xc0"), ("Rack_A02", "0xc1")):
        prim = stage.GetPrimAtPath(f"/World/Buildings/DC1/Halls/DH1/Racks/{name}")
        assert prim.GetAttribute(schema.RACK_EMULATED).Get() is True
        assert prim.GetAttribute(schema.RACK_TYPE).Get() == "CnuasORv3_24OU"
        assert prim.GetAttribute(schema.TELEMETRY_SOURCE).Get().endswith(address)


def test_non_emulated_racks_have_no_telemetry_source(stage):
    prim = stage.GetPrimAtPath("/World/Buildings/DC1/Halls/DH1/Racks/Rack_A03")
    assert prim.GetAttribute(schema.RACK_EMULATED).Get() is False
    assert not prim.GetAttribute(schema.TELEMETRY_SOURCE).IsValid()


def test_emulated_racks_are_collected(stage):
    hall = stage.GetPrimAtPath("/World/Buildings/DC1/Halls/DH1")
    collection = Usd.CollectionAPI(hall, "emulatedRacks")
    assert len(collection.GetIncludesRel().GetTargets()) == 2


def test_geometry_stays_within_the_site(stage):
    campus = spec.default_campus()
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    box = cache.ComputeWorldBound(stage.GetPrimAtPath("/World")).ComputeAlignedRange()

    assert box.GetMin()[0] >= -1.0
    assert box.GetMin()[1] >= -1.0
    assert box.GetMax()[0] <= campus.site_w + 1.0
    assert box.GetMax()[1] <= campus.site_d + 1.0


def test_stage_has_lighting_so_it_opens_visible(stage):
    assert stage.GetPrimAtPath("/World/Lights/Sun").IsValid()
    assert stage.GetPrimAtPath("/World/Lights/Sky").IsValid()


def test_generation_is_deterministic(tmp_path):
    """Planting is scattered from a fixed seed, so a committed .usda diffs
    cleanly and two runs never disagree."""
    first = tmp_path / "a.usda"
    second = tmp_path / "b.usda"
    usd.write_campus(spec.default_campus(), str(first))
    usd.write_campus(spec.default_campus(), str(second))

    assert first.read_text() == second.read_text()


def test_annotate_rejects_an_unknown_attribute(tmp_path):
    stage = Usd.Stage.CreateNew(str(tmp_path / "x.usda"))
    prim = UsdGeom.Xform.Define(stage, "/X").GetPrim()

    with pytest.raises(KeyError):
        schema.annotate(prim, **{"cnuas:nonsense": 1.0})


def test_custom_configuration_builds_a_readable_stage(tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples" / "custom-campus.json"
    campus = config.load_campus(example)
    output = tmp_path / "custom.usda"

    written = usd.write_campus(campus, str(output))
    assert written.GetPrimAtPath("/World").GetAttribute(schema.RACK_COUNT).Get() == 48

    reopened = Usd.Stage.Open(str(output))
    assert reopened.GetPrimAtPath("/World/Buildings/DC1/Halls/DH1").IsValid()
