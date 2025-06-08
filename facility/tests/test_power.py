"""Tests for the power and heat roll-up."""

from __future__ import annotations

import pytest

from cnuas_facility import catalog, power, spec


def test_hall_load_counts_emulated_racks_separately():
    """Two 6 kW Cnuas racks must not be counted as two 132 kW AI racks."""
    hall = spec.DataHallSpec(name="DH1", rows=4, racks_per_row=30, cnuas_racks=2)
    report = power.hall_load(hall, 1.15)

    expected = 118 * catalog.GB200_NVL72.power_kw + 2 * catalog.CNUAS_ORV3.power_kw
    assert report.it_kw == pytest.approx(expected)
    assert report.rack_count == 120


def test_facility_load_is_it_load_times_pue():
    report = power.hall_load(spec.DataHallSpec(name="DH1"), 1.15)
    assert report.facility_kw == pytest.approx(report.it_kw * 1.15)
    assert report.overhead_kw == pytest.approx(report.it_kw * 0.15)


def test_heat_equals_it_load():
    """Essentially all power into IT kit leaves as heat."""
    report = power.hall_load(spec.DataHallSpec(name="DH1"), 1.15)
    assert report.heat_kw == pytest.approx(report.it_kw)


def test_campus_totals_are_the_sum_of_the_buildings():
    campus = spec.default_campus()
    report = power.campus_load(campus)

    assert report.rack_count == campus.rack_count
    assert report.it_kw == pytest.approx(sum(c.it_kw for c in report.children))
    assert len(report.children) == len(campus.buildings)


def test_default_campus_lands_near_the_300_mw_design_point():
    """The campus is sized against a real planning target. If a change to the
    rack numbers moves it far off, that should be a deliberate decision."""
    report = power.campus_load(spec.default_campus())
    assert 250.0 <= report.facility_mw <= 350.0
    assert report.rack_count == 1920


def test_plant_counts_are_n_plus_one():
    report = power.campus_load(spec.default_campus())

    import math

    assert power.generator_count(report) == math.ceil(report.facility_kw / 3000.0) + 1
    assert power.cooler_count(report) == math.ceil(report.heat_kw / 3500.0) + 1
    assert power.cdu_count(report) == math.ceil(report.heat_kw / 2000.0) + 1


def test_yard_sizing_follows_the_load():
    """Yards are derived, not hand-counted. Raising the load must raise the
    generator count."""
    campus = spec.default_campus()
    yards = {y.name: y for y in campus.yards}

    for building in campus.buildings:
        load = power.building_load(building, campus.pue)
        yard = yards[f"GeneratorYard{building.name}"]
        assert yard.count == power.generator_count(load)
        assert yard.count * 3000.0 >= load.facility_kw


def test_format_report_mentions_the_grid_connection():
    text = power.format_report(power.campus_load(spec.default_campus()))
    assert "Grid connection" in text
    assert "MW" in text
