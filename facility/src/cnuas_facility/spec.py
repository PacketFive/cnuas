"""Declarative description of a Cnuas datacenter campus.

The spec says what the campus is; :mod:`cnuas_facility.plan` works out where
everything goes; :mod:`cnuas_facility.usd` writes it out. Keeping the three
apart means the numbers can be changed without touching geometry code.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import catalog


@dataclass
class DataHallSpec:
    """One data hall: the white space, in TIA-942 terms an EDA."""

    name: str
    rows: int = 4
    racks_per_row: int = 30
    rack_type: str = "GB200_NVL72"
    width_m: float = 48.0
    depth_m: float = 30.0
    detailed: bool = False
    """When true, individual racks, containment, busway and CDUs are emitted.

    Every hall contributes to the power model whether or not it is detailed.
    A coarse hall is a named volume with a rack count; detail is geometry, not
    accounting.
    """
    cnuas_racks: int = 0
    """Leading rack slots occupied by real emulated Cnuas ORv3 racks."""

    @property
    def rack_count(self) -> int:
        return self.rows * self.racks_per_row

    @property
    def area_m2(self) -> float:
        return self.width_m * self.depth_m


@dataclass
class BuildingSpec:
    """A datacenter building, shaped ``I``, ``H`` or ``E``."""

    name: str
    label: str
    shape: str
    origin_x: float
    origin_y: float
    halls_per_wing: int
    hall: DataHallSpec = field(default_factory=lambda: DataHallSpec(name="DH"))
    wing_depth_m: float = 40.0
    spine_width_m: float = 40.0
    wing_gap_m: float = 60.0
    detailed_hall: str | None = None
    """Name of the one hall in this building to emit in full detail."""
    cnuas_racks: int = 0
    """Emulated Cnuas racks, placed in the detailed hall."""

    @property
    def wing_count(self) -> int:
        return {"I": 1, "H": 2, "E": 3}[self.shape.upper()]

    @property
    def hall_count(self) -> int:
        return self.wing_count * self.halls_per_wing


@dataclass
class Lake:
    """A retention pond. They are amenity, but they are also thermal and
    stormwater infrastructure, which is why hyperscale campuses have them."""

    name: str
    cx: float
    cy: float
    rx: float
    ry: float
    rotation_deg: float = 0.0


@dataclass
class Grove:
    """A planted area."""

    name: str
    x: float
    y: float
    w: float
    d: float
    density: float = 0.006
    """Trees per square metre."""


@dataclass
class Yard:
    """An outdoor plant compound: gensets, coolers, tanks, parking, admin."""

    name: str
    label: str
    kind: str
    x: float
    y: float
    w: float
    d: float
    count: int = 0
    item: str = ""
    rows: int = 1
    """Plant is placed as a ``rows`` deep grid, because at campus scale a
    single line of generators would be hundreds of metres long."""


@dataclass
class CampusSpec:
    """The whole site."""

    name: str = "CnuasRidge"
    label: str = "Cnuas Ridge AI Campus"
    site_w: float = 1000.0
    site_d: float = 800.0
    pue: float = 1.15
    """Design power usage effectiveness. Hyperscale best-in-class is 1.06 to 1.15."""
    road_width_m: float = 9.0
    loop_road_inset_m: float = 68.0
    service_spine_x_m: float = 290.0
    buildings: list[BuildingSpec] = field(default_factory=list)
    lakes: list[Lake] = field(default_factory=list)
    groves: list[Grove] = field(default_factory=list)
    yards: list[Yard] = field(default_factory=list)

    @property
    def rack_count(self) -> int:
        return sum(b.hall_count * b.hall.rack_count for b in self.buildings)

    @property
    def hall_count(self) -> int:
        return sum(b.hall_count for b in self.buildings)


def default_campus() -> CampusSpec:
    """The reference Cnuas campus.

    Three datacenter buildings in the three shapes hyperscalers actually build,
    sixteen data halls between them, sized so the campus lands close to the
    300 MW mark that a mature AI campus is planned around.

    The rack density deserves a word. A hall here carries 120 liquid-cooled
    racks at 132 kW in 1,440 m2, about 11 kW per square metre. That is very
    high by the standards of an air-cooled hall, and it is why the halls look
    sparsely populated: an AI hall runs out of power and cooling long before it
    runs out of floor, so the floor is given over to coolant distribution and
    to the next phase rather than to more racks.
    """
    hall = DataHallSpec(name="DH", rows=4, racks_per_row=30, rack_type="GB200_NVL72")

    buildings = [
        BuildingSpec(
            name="DC1",
            label="DC1, linear building",
            shape="I",
            origin_x=80.0,
            origin_y=80.0,
            halls_per_wing=4,
            hall=hall,
            # The Cnuas emulator's own racks live here, in the first hall.
            detailed_hall="DH1",
            cnuas_racks=2,
        ),
        BuildingSpec(
            name="DC2",
            label="DC2, H-shaped building",
            shape="H",
            origin_x=80.0,
            origin_y=250.0,
            halls_per_wing=3,
            hall=hall,
        ),
        BuildingSpec(
            name="DC3",
            label="DC3, E-shaped building",
            shape="E",
            origin_x=80.0,
            origin_y=470.0,
            halls_per_wing=2,
            hall=hall,
        ),
    ]

    campus = CampusSpec(buildings=buildings)
    campus.lakes = [
        Lake(name="NorthPond", cx=640.0, cy=660.0, rx=120.0, ry=55.0),
        Lake(name="SouthPond", cx=640.0, cy=200.0, rx=100.0, ry=70.0),
    ]
    campus.groves = [
        Grove(name="WestScreenPlanting", x=10.0, y=60.0, w=55.0, d=680.0),
        Grove(name="EastScreenPlanting", x=945.0, y=60.0, w=45.0, d=680.0),
        Grove(name="SouthMeadow", x=300.0, y=20.0, w=380.0, d=44.0),
        Grove(name="NorthMeadow", x=60.0, y=740.0, w=400.0, d=50.0),
    ]

    # Plant counts follow the load rather than the other way round, so changing
    # the rack numbers above resizes the yards. See cnuas_facility.power.
    from . import power  # imported here to keep the module import graph acyclic

    yards: list[Yard] = [
        Yard(
            name="Substation",
            label="Utility substation, 230 kV to 34.5 kV",
            kind="substation",
            x=790.0, y=560.0, w=120.0, d=130.0,
        ),
        Yard(
            name="WaterStorage",
            label="Cooling water storage",
            kind="tanks",
            x=760.0, y=470.0, w=80.0, d=80.0,
        ),
        Yard(
            name="AdminBuilding",
            label="Administration and operations building",
            kind="admin",
            x=760.0, y=180.0, w=150.0, d=70.0,
        ),
        Yard(
            name="Parking",
            label="Staff parking",
            kind="parking",
            x=700.0, y=20.0, w=150.0, d=44.0,
        ),
    ]

    yard_sites = {
        "DC1": ((80.0, 20.0), (80.0, 170.0)),
        "DC2": ((340.0, 250.0), (340.0, 340.0)),
        "DC3": ((340.0, 470.0), (340.0, 560.0)),
    }

    for building in buildings:
        load = power.building_load(building, campus.pue)
        (gen_x, gen_y), (cool_x, cool_y) = yard_sites[building.name]

        gens = power.generator_count(load)
        gen_rows = 2 if gens <= 28 else 3
        yards.append(
            Yard(
                name=f"GeneratorYard{building.name}",
                label=f"{building.name} generator yard, {gens} at 3 MW",
                kind="generators",
                x=gen_x, y=gen_y, w=195.0, d=22.0 * gen_rows,
                count=gens, item="Generator", rows=gen_rows,
            )
        )

        coolers = power.cooler_count(load)
        cool_rows = 2 if coolers <= 20 else 3
        yards.append(
            Yard(
                name=f"CoolingYard{building.name}",
                label=f"{building.name} heat rejection yard, {coolers} units",
                kind="cooling",
                x=cool_x, y=cool_y, w=150.0, d=12.0 * cool_rows,
                count=coolers, item="IndirectEvapCooler", rows=cool_rows,
            )
        )

    campus.yards = yards
    return campus


def rack_type_of(hall: DataHallSpec) -> catalog.RackType:
    return catalog.RACK_TYPES[hall.rack_type]
