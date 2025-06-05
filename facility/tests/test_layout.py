"""Tests for the space planner.

These are the tests that matter most, because a rack that does not fit is a
mistake you cannot see in a render but can see in an assertion.
"""

from __future__ import annotations

import pytest

from cnuas_facility import catalog, layout, plan, spec, units
from cnuas_facility.layout import Rect


def test_subdivide_preserves_area():
    rect = Rect(10.0, 20.0, 100.0, 40.0)
    slices = layout.subdivide(rect, "x", [1.0, 2.0, 1.0])

    assert len(slices) == 3
    assert sum(s.area for s in slices) == pytest.approx(rect.area)
    assert slices[0].w == pytest.approx(25.0)
    assert slices[1].w == pytest.approx(50.0)
    assert slices[-1].x1 == pytest.approx(rect.x1)


@pytest.mark.parametrize("shape,wings", [("I", 2), ("H", 3), ("E", 4)])
def test_footprint_wing_counts(shape, wings):
    assert len(layout.footprint(shape)) == wings


def test_footprint_has_exactly_one_spine():
    for shape in ("I", "H", "E"):
        spines = [w for w in layout.footprint(shape) if w.role == "spine"]
        assert len(spines) == 1, shape


def test_hall_rows_alternate_facing():
    """Two rows of a pair must face each other's cold aisle, or containment
    means nothing."""
    grid = layout.plan_hall(Rect(0, 0, 48, 30), rows=4, racks_per_row=30)

    facings = {slot.row: slot.facing for slot in grid.slots}
    assert facings[0] == 0.0
    assert facings[1] == 180.0
    assert facings[0] != facings[1]


def test_hall_racks_stay_inside_the_room():
    hall = Rect(0.0, 0.0, 48.0, 30.0)
    grid = layout.plan_hall(hall, rows=4, racks_per_row=30)

    assert grid.rack_count == 120
    for slot in grid.slots:
        assert hall.x < slot.x < hall.x1
        assert hall.y < slot.y < hall.y1


def test_hall_rejects_a_row_that_does_not_fit():
    with pytest.raises(ValueError, match="racks need"):
        layout.plan_hall(Rect(0, 0, 20, 30), rows=2, racks_per_row=60)


def test_hall_rejects_too_many_rows():
    with pytest.raises(ValueError, match="rows need"):
        layout.plan_hall(Rect(0, 0, 48, 12), rows=8, racks_per_row=10)


def test_every_room_type_used_by_the_planner_exists():
    keys = {k for k, _ in plan.SPINE_PROGRAMME} | {k for k, _ in plan.HALL_SUPPORT_PROGRAMME}
    assert keys <= set(catalog.ROOM_TYPES)


def test_default_campus_room_programme_covers_tia942_essentials():
    """A datacenter without an ER, an MMR, an MDA and an HDA is not a
    datacenter anyone in the industry would recognise."""
    planned = plan.plan_campus(spec.default_campus())
    keys = {room.room_key for b in planned.buildings for room in b.rooms}

    for required in ("EntranceRoom", "MeetMeRoom", "MDA", "HDA", "DataHall"):
        assert required in keys


def test_exactly_one_hall_is_detailed_and_it_holds_the_emulated_racks():
    planned = plan.plan_campus(spec.default_campus())

    detailed = [h for h in planned.halls if h.detailed]
    assert len(detailed) == 1

    hall = detailed[0]
    emulated = [r for r in hall.racks if r.emulated]
    assert len(emulated) == 2
    assert all(r.rack_type is catalog.CNUAS_ORV3 for r in emulated)
    assert [r.slot_id for r in emulated] == ["A01", "A02"]


def test_coarse_halls_still_carry_racks_for_the_power_model():
    planned = plan.plan_campus(spec.default_campus())
    for hall in planned.halls:
        assert len(hall.racks) == hall.spec.rack_count


def test_liquid_cooled_halls_get_cdus():
    planned = plan.plan_campus(spec.default_campus())
    for hall in planned.halls:
        if spec.rack_type_of(hall.spec).cooling == "dtc":
            assert hall.cdus, f"{hall.name} is liquid cooled but has no CDU"


def test_plant_is_laid_out_as_a_grid_inside_its_yard():
    campus = spec.default_campus()
    planned = plan.plan_campus(campus)

    yards = {y.name: y for y in campus.yards}
    for item in planned.plant:
        yard = yards[item.owner]
        assert yard.x <= item.x <= yard.x + yard.w
        assert yard.y <= item.y <= yard.y + yard.d

    counts: dict[str, int] = {}
    for item in planned.plant:
        counts[item.owner] = counts.get(item.owner, 0) + 1
    for name, count in counts.items():
        assert count == yards[name].count


def _site_rects(campus, planned) -> list[tuple[str, Rect]]:
    rects = [(f"building {b.spec.name}", b.bounds) for b in planned.buildings]
    rects += [(f"yard {y.name}", Rect(y.x, y.y, y.w, y.d)) for y in campus.yards]
    rects += [(f"grove {g.name}", Rect(g.x, g.y, g.w, g.d)) for g in campus.groves]
    rects += [
        (f"lake {l.name}", Rect(l.cx - l.rx, l.cy - l.ry, 2 * l.rx, 2 * l.ry))
        for l in campus.lakes
    ]
    rects += [(f"road {r.name}", r.rect) for r in planned.roads]
    return rects


def test_nothing_on_the_masterplan_overlaps():
    """The masterplan is hand-placed, so this is the test that keeps it honest.

    Roads are allowed to meet each other, since that is what a junction is.
    Everything else must be clear of everything else.
    """
    campus = spec.default_campus()
    planned = plan.plan_campus(campus)
    rects = _site_rects(campus, planned)

    clashes = [
        f"{a[0]} overlaps {b[0]}"
        for i, a in enumerate(rects)
        for b in rects[i + 1:]
        if a[1].overlaps(b[1])
        and not (a[0].startswith("road") and b[0].startswith("road"))
    ]
    assert not clashes, "\n".join(clashes)


def test_everything_is_inside_the_site_boundary():
    campus = spec.default_campus()
    planned = plan.plan_campus(campus)

    for name, rect in _site_rects(campus, planned):
        assert 0 <= rect.x and rect.x1 <= campus.site_w, name
        assert 0 <= rect.y and rect.y1 <= campus.site_d, name


def test_rooms_stay_inside_their_building():
    planned = plan.plan_campus(spec.default_campus())
    for building in planned.buildings:
        bounds = building.bounds
        for room in building.rooms:
            assert bounds.x - 1e-6 <= room.rect.x and room.rect.x1 <= bounds.x1 + 1e-6
            assert bounds.y - 1e-6 <= room.rect.y and room.rect.y1 <= bounds.y1 + 1e-6


def test_cnuas_rack_matches_the_documented_reference_rack():
    """docs/Cnuas_Topology.md section 2 defines a 24 OU ORv3 rack. If that
    changes, the twin must change with it."""
    assert catalog.CNUAS_ORV3.height_m == pytest.approx(24 * units.OU_M)
    assert catalog.CNUAS_ORV3.cooling == "air"
