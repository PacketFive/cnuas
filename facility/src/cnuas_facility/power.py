"""Power and heat roll-up for the Cnuas campus.

Racks add up to rows, rows to halls, halls to buildings, buildings to a campus
and a grid connection. This module is the arithmetic, kept apart from the
geometry so the same numbers can be asserted on in tests, printed by the CLI
and written onto USD prims.

Two conventions, both standard practice:

* Facility power is IT power multiplied by PUE. Hyperscale best-in-class PUE
  is 1.06 to 1.15; the industry average is nearer 1.55.
* Essentially all electrical power delivered to IT equipment leaves as heat, so
  the heat rejection duty is taken as equal to the IT load.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import catalog, spec


#: Design PUE by cooling approach, at hyperscale scale and in a temperate
#: climate. The spread is dominated by how the heat leaves the chip: the
#: closer the working fluid gets to the silicon, the less air has to be moved
#: and the less the mechanical plant costs to run.
PUE_BY_COOLING = {
    "air": 1.45,
    "rdhx": 1.30,
    "dtc": 1.15,
    "immersion": 1.08,
}

#: How the overhead divides. Mechanical is the chillers, pumps and fans;
#: electrical is transformer, switchgear and UPS loss; the remainder is
#: lighting, controls and the occupied parts of the building.
OVERHEAD_SPLIT = {
    "mechanical": 0.72,
    "electrical": 0.22,
    "other": 0.06,
}


@dataclass
class LoadReport:
    """A power roll-up at one level of the hierarchy."""

    name: str
    label: str
    rack_count: int
    it_kw: float
    pue: float
    children: list["LoadReport"] = field(default_factory=list)
    area_m2: float = 0.0

    @property
    def facility_kw(self) -> float:
        return self.it_kw * self.pue

    @property
    def overhead_kw(self) -> float:
        return self.facility_kw - self.it_kw

    @property
    def heat_kw(self) -> float:
        """Heat to reject. All the IT power ends up as heat."""
        return self.it_kw

    @property
    def density_kw_m2(self) -> float:
        return self.it_kw / self.area_m2 if self.area_m2 else 0.0

    @property
    def it_mw(self) -> float:
        return self.it_kw / 1000.0

    @property
    def facility_mw(self) -> float:
        return self.facility_kw / 1000.0


def hall_load(hall: spec.DataHallSpec, pue: float) -> LoadReport:
    """Roll a data hall up from its rack grid.

    The leading ``cnuas_racks`` slots hold real emulated Cnuas racks, which draw
    far less than an AI rack, so they are counted separately rather than being
    smeared into the average.
    """
    rack_type = spec.rack_type_of(hall)
    emulated = min(hall.cnuas_racks, hall.rack_count)
    standard = hall.rack_count - emulated

    it_kw = standard * rack_type.power_kw + emulated * catalog.CNUAS_ORV3.power_kw

    return LoadReport(
        name=hall.name,
        label=f"Data hall {hall.name}",
        rack_count=hall.rack_count,
        it_kw=it_kw,
        pue=pue,
        area_m2=hall.area_m2,
    )


def building_load(building: spec.BuildingSpec, pue: float) -> LoadReport:
    """Roll a building up from its halls."""
    halls: list[LoadReport] = []
    for index in range(1, building.hall_count + 1):
        name = f"DH{index}"
        detailed = building.detailed_hall == name
        halls.append(
            hall_load(
                spec.DataHallSpec(
                    name=name,
                    rows=building.hall.rows,
                    racks_per_row=building.hall.racks_per_row,
                    rack_type=building.hall.rack_type,
                    width_m=building.hall.width_m,
                    depth_m=building.hall.depth_m,
                    detailed=detailed,
                    cnuas_racks=building.cnuas_racks if detailed else 0,
                ),
                pue,
            )
        )

    return LoadReport(
        name=building.name,
        label=building.label,
        rack_count=sum(h.rack_count for h in halls),
        it_kw=sum(h.it_kw for h in halls),
        pue=pue,
        children=halls,
        area_m2=sum(h.area_m2 for h in halls),
    )


def campus_load(campus: spec.CampusSpec) -> LoadReport:
    """Roll the whole campus up to a grid connection."""
    buildings = [building_load(b, campus.pue) for b in campus.buildings]

    return LoadReport(
        name=campus.name,
        label=campus.label,
        rack_count=sum(b.rack_count for b in buildings),
        it_kw=sum(b.it_kw for b in buildings),
        pue=campus.pue,
        children=buildings,
        area_m2=sum(b.area_m2 for b in buildings),
    )


def generator_count(report: LoadReport, *, unit_kw: float = 3000.0, redundancy: int = 1) -> int:
    """Standby generators needed to carry a load, N+``redundancy``.

    Generators carry the site once the utility has gone. They do not carry the
    ride-through: on an ORv3 fleet that is the battery in each rack, which is
    exactly why the central battery room is nearly empty.
    """
    return math.ceil(report.facility_kw / unit_kw) + redundancy


def cooler_count(report: LoadReport, *, unit_kw: float = 3500.0, redundancy: int = 1) -> int:
    """Heat rejection units needed for a load, N+``redundancy``."""
    return math.ceil(report.heat_kw / unit_kw) + redundancy


def cdu_count(report: LoadReport, *, unit_kw: float = 2000.0, redundancy: int = 1) -> int:
    """Coolant distribution units needed for a liquid-cooled load."""
    return math.ceil(report.heat_kw / unit_kw) + redundancy


def format_report(report: LoadReport, *, depth: int = 2) -> str:
    """A readable summary, deepest level first suppressed beyond ``depth``."""
    lines: list[str] = []

    def emit(node: LoadReport, level: int) -> None:
        indent = "  " * level
        lines.append(
            f"{indent}{node.label:<38} "
            f"{node.rack_count:>6} racks  "
            f"IT {node.it_mw:>7.2f} MW  "
            f"facility {node.facility_mw:>7.2f} MW"
        )
        if level < depth:
            for child in node.children:
                emit(child, level + 1)

    emit(report, 0)
    lines.append("")
    lines.append(f"  PUE                     {report.pue:.2f}")
    lines.append(f"  IT load                 {report.it_mw:.1f} MW")
    lines.append(f"  Facility overhead       {report.overhead_kw / 1000.0:.1f} MW")
    lines.append(f"  Grid connection         {report.facility_mw:.1f} MW")
    lines.append(f"  Heat to reject          {report.heat_kw / 1000.0:.1f} MW")
    lines.append(f"  White space             {report.area_m2:,.0f} m2")
    lines.append(f"  Power density           {report.density_kw_m2:.1f} kW/m2")
    lines.append(f"  Standby generators      {generator_count(report)} at 3 MW")
    return "\n".join(lines)
