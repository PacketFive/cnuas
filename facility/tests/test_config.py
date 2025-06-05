"""Tests for user-authored facility configuration files."""

from __future__ import annotations

import json

import pytest

from cnuas_facility import config, power, spec
from cnuas_facility.cli import main


def test_reference_template_round_trips(tmp_path):
    path = tmp_path / "campus.json"
    config.write_template(path)
    loaded = config.load_campus(path)

    expected = power.campus_load(spec.default_campus())
    actual = power.campus_load(loaded)
    assert actual.rack_count == expected.rack_count
    assert actual.facility_kw == pytest.approx(expected.facility_kw)


def test_automatic_plant_counts_follow_custom_rack_count(tmp_path):
    path = tmp_path / "campus.json"
    config.write_template(path)
    raw = json.loads(path.read_text())
    raw["buildings"][0]["hall"]["racks_per_row"] = 20
    path.write_text(json.dumps(raw))

    campus = config.load_campus(path)
    building = campus.buildings[0]
    report = power.building_load(building, campus.pue)
    yards = {yard.name: yard for yard in campus.yards}
    assert yards["GeneratorYardDC1"].count == power.generator_count(report)
    assert yards["CoolingYardDC1"].count == power.cooler_count(report)


def test_unknown_field_is_rejected(tmp_path):
    path = tmp_path / "campus.json"
    config.write_template(path)
    raw = json.loads(path.read_text())
    raw["silent_typo"] = True
    path.write_text(json.dumps(raw))

    with pytest.raises(config.ConfigError, match="silent_typo"):
        config.load_campus(path)
    assert main(["power", "--config", str(path)]) == 2


def test_invalid_layout_reports_overlap(tmp_path):
    path = tmp_path / "campus.json"
    config.write_template(path)
    raw = json.loads(path.read_text())
    raw["buildings"][1]["origin_x"] = raw["buildings"][0]["origin_x"]
    raw["buildings"][1]["origin_y"] = raw["buildings"][0]["origin_y"]
    path.write_text(json.dumps(raw))

    with pytest.raises(config.ConfigError, match="overlaps"):
        config.load_campus(path)


def test_cli_template_validate_and_custom_power(tmp_path, capsys):
    path = tmp_path / "campus.json"
    assert main(["template", "--out", str(path)]) == 0
    assert main(["validate", "--config", str(path)]) == 0
    assert main(["power", "--config", str(path), "--depth", "0"]) == 0

    output = capsys.readouterr().out
    assert "Valid:" in output
    assert "Grid connection" in output


def test_custom_rack_configuration_can_be_loaded_repeatedly():
    path = "examples/custom-campus.json"
    first = config.load_campus(path)
    second = config.load_campus(path)
    assert power.campus_load(first).facility_kw == pytest.approx(
        power.campus_load(second).facility_kw
    )
