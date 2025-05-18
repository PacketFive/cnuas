"""Resolve a :mod:`cnuas_facility.spec` into placed geometry.

The output is a fully positioned model in site coordinates: every room, every
rack slot, every piece of plant. Nothing here touches USD, so the space
planning can be asserted on in tests that run anywhere.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import catalog, layout, spec, units
from .layout import Rect


@dataclass
class PlacedRoom:
    """A room, positioned in site coordinates."""

    name: str
    room_key: str
    rect: Rect
    height_m: float
    building: str
    hall: spec.DataHallSpec | None = None
    """Set only for rooms of type ``DataHall``."""

    @property
    def room_type(self) -> catalog.RoomType:
        return catalog.ROOM_TYPES[self.room_key]


@dataclass
class PlacedRack:
    """One rack, positioned in site coordinates."""

    name: str
    rack_type: catalog.RackType
    x: float
    y: float
    yaw_deg: float
    row: int
    position: int
    hall: str
    building: str
    emulated: bool = False
    """True when this rack is one the Cnuas emulator actually runs."""

    @property
    def slot_id(self) -> str:
        """Row letter and position, the way a technician would name it."""
        return f"{chr(ord('A') + self.row)}{self.position + 1:02d}"


@dataclass
class PlacedPlant:
    """A piece of plant, positioned in site coordinates."""

    name: str
    item: catalog.PlantItem
    x: float
    y: float
    yaw_deg: float = 0.0
    owner: str = ""


@dataclass
class PlannedHall:
    """A data hall with its rack grid resolved."""

    name: str
    spec: spec.DataHallSpec
    rect: Rect
    building: str
    racks: list[PlacedRack] = field(default_factory=list)
    cold_aisles: list[Rect] = field(default_factory=list)
    hot_aisles: list[Rect] = field(default_factory=list)
    cdus: list[PlacedPlant] = field(default_factory=list)

    @property
    def detailed(self) -> bool:
        return self.spec.detailed


@dataclass
class PlannedBuilding:
    """A building with its wings, rooms and halls resolved."""

    spec: spec.BuildingSpec
    wings: list[layout.Wing] = field(default_factory=list)
    rooms: list[PlacedRoom] = field(default_factory=list)
    halls: list[PlannedHall] = field(default_factory=list)
    bounds: Rect = Rect(0.0, 0.0, 0.0, 0.0)


@dataclass
class PlacedRoad:
    """A stretch of roadway, in site coordinates."""

    name: str
    rect: Rect
    kind: str
    """``loop`` for the perimeter fire road, ``spine`` for the internal
    service road, ``spur`` for a building connection."""


@dataclass
class PlannedCampus:
    """The whole site, resolved."""

    spec: spec.CampusSpec
    buildings: list[PlannedBuilding] = field(default_factory=list)
    plant: list[PlacedPlant] = field(default_factory=list)
    roads: list[PlacedRoad] = field(default_factory=list)

    @property
    def halls(self) -> list[PlannedHall]:
        return [h for b in self.buildings for h in b.halls]


# Rooms cut out of the spine, in order along its long axis, with the relative
# share of the spine each one takes. The sequence runs from the service end
# through the plant to the people, which is how these buildings are actually
# organised.
SPINE_PROGRAMME: list[tuple[str, float]] = [
    ("LoadingDock", 1.4),
    ("Storeroom", 0.8),
    ("Staging", 1.6),
    ("MVSwitchgearRoom", 1.3),
    ("TransformerVault", 1.2),
    ("ParallelingSwitchgearRoom", 1.0),
    ("BatteryRoom", 0.6),
    ("PumpRoom", 0.9),
    ("WaterTreatment", 0.7),
    ("EntranceRoom", 0.7),
    ("MeetMeRoom", 0.8),
    ("MDA", 1.2),
    ("FibreDistribution", 0.8),
    ("NOC", 1.0),
    ("SecurityVestibule", 0.4),
    ("Office", 1.0),
    ("Amenities", 0.6),
]

# The strip of each hall wing left over behind the halls. One set per hall.
HALL_SUPPORT_PROGRAMME: list[tuple[str, float]] = [
    ("HDA", 1.0),
    ("CDURoom", 1.4),
    ("FanWallGallery", 1.6),
]


def plan_building(building: spec.BuildingSpec) -> PlannedBuilding:
    """Place every room and rack of one building."""
    hall_spec = building.hall
    wing_w = building.halls_per_wing * hall_spec.width_m

    wings = layout.footprint(
        building.shape,
        wing_w=wing_w,
        wing_d=building.wing_depth_m,
        spine_w=building.spine_width_m,
        wing_gap=building.wing_gap_m,
    )

    # Move the whole footprint to its place on the site.
    dx, dy = building.origin_x, building.origin_y
    wings = [layout.Wing(w.name, w.rect.translated(dx, dy), w.role, w.axis) for w in wings]

    planned = PlannedBuilding(spec=building, wings=wings)
    planned.bounds = layout.footprint_bounds(wings)

    hall_index = 0
    for wing in wings:
        if wing.role == "spine":
            planned.rooms.extend(_plan_spine(wing, building))
            continue

        cells = layout.subdivide(
            wing.rect, "x", [1.0] * building.halls_per_wing
        )
        for cell in cells:
            hall_index += 1
            planned.halls.append(
                _plan_hall_cell(cell, hall_index, building, planned)
            )

    return planned


def _plan_spine(wing: layout.Wing, building: spec.BuildingSpec) -> list[PlacedRoom]:
    """Cut the plant spine into its programme of rooms."""
    weights = [w for _, w in SPINE_PROGRAMME]
    slices = layout.subdivide(wing.rect, wing.axis, weights)

    return [
        PlacedRoom(
            name=f"{key}",
            room_key=key,
            rect=rect,
            height_m=units.SUPPORT_STOREY_HEIGHT_M,
            building=building.name,
        )
        for (key, _), rect in zip(SPINE_PROGRAMME, slices)
    ]


def _plan_hall_cell(
    cell: Rect,
    index: int,
    building: spec.BuildingSpec,
    planned: PlannedBuilding,
) -> PlannedHall:
    """Place one data hall and the support rooms that serve it."""
    hall_spec = building.hall
    name = f"DH{index}"

    detailed = building.detailed_hall == name
    this_hall = spec.DataHallSpec(
        name=name,
        rows=hall_spec.rows,
        racks_per_row=hall_spec.racks_per_row,
        rack_type=hall_spec.rack_type,
        width_m=hall_spec.width_m,
        depth_m=hall_spec.depth_m,
        detailed=detailed,
        cnuas_racks=building.cnuas_racks if detailed else 0,
    )

    # The hall sits at the outer face of the wing; the support strip takes the
    # remaining depth behind it.
    hall_rect = Rect(cell.x, cell.y + (cell.d - this_hall.depth_m), cell.w, this_hall.depth_m)
    support_rect = Rect(cell.x, cell.y, cell.w, cell.d - this_hall.depth_m)

    planned.rooms.append(
        PlacedRoom(
            name=name,
            room_key="DataHall",
            rect=hall_rect,
            height_m=units.DATA_HALL_CLEAR_HEIGHT_M,
            building=building.name,
            hall=this_hall,
        )
    )

    if support_rect.d > 1.0:
        weights = [w for _, w in HALL_SUPPORT_PROGRAMME]
        for (key, _), rect in zip(
            HALL_SUPPORT_PROGRAMME, layout.subdivide(support_rect, "x", weights)
        ):
            planned.rooms.append(
                PlacedRoom(
                    name=f"{key}_{name}",
                    room_key=key,
                    rect=rect,
                    height_m=units.SUPPORT_STOREY_HEIGHT_M,
                    building=building.name,
                )
            )

    hall = PlannedHall(
        name=name, spec=this_hall, rect=hall_rect, building=building.name
    )
    _populate_hall(hall, building)
    return hall


def _populate_hall(hall: PlannedHall, building: spec.BuildingSpec) -> None:
    """Resolve the rack grid, aisles and in-row CDUs of a hall."""
    rack_type = spec.rack_type_of(hall.spec)

    grid = layout.plan_hall(
        hall.rect,
        rows=hall.spec.rows,
        racks_per_row=hall.spec.racks_per_row,
        rack_width=units.RACK_PITCH_M,
        rack_depth=rack_type.depth_m,
    )

    hall.cold_aisles = grid.cold_aisles
    hall.hot_aisles = grid.hot_aisles

    remaining_emulated = hall.spec.cnuas_racks
    for slot in grid.slots:
        emulated = remaining_emulated > 0 and slot.row == 0
        if emulated:
            remaining_emulated -= 1

        this_type = catalog.CNUAS_ORV3 if emulated else rack_type
        hall.racks.append(
            PlacedRack(
                name=f"Rack_{chr(ord('A') + slot.row)}{slot.position + 1:02d}",
                rack_type=this_type,
                x=slot.x,
                y=slot.y,
                yaw_deg=slot.facing,
                row=slot.row,
                position=slot.position,
                hall=hall.name,
                building=building.name,
                emulated=emulated,
            )
        )

    # One CDU per row pair, at the end of the row, sized off the row's load.
    row_pairs = max(1, (hall.spec.rows + 1) // 2)
    row_load_kw = hall.spec.rack_count / row_pairs * rack_type.power_kw
    if rack_type.cooling == "dtc":
        needed = max(1, int(row_load_kw // catalog.CDU.rating_kw) + 1)
        for pair in range(row_pairs):
            for unit in range(needed):
                hall.cdus.append(
                    PlacedPlant(
                        name=f"CDU_{pair + 1}_{unit + 1}",
                        item=catalog.CDU,
                        x=hall.rect.x + 2.0 + unit * (catalog.CDU.width_m + 0.3),
                        y=hall.rect.y + 4.0 + pair * units.ROW_PITCH_M * 2,
                        owner=hall.name,
                    )
                )


def plan_campus(campus: spec.CampusSpec) -> PlannedCampus:
    """Place the entire campus."""
    planned = PlannedCampus(spec=campus)
    planned.buildings = [plan_building(b) for b in campus.buildings]

    for yard in campus.yards:
        if not yard.count or not yard.item:
            continue
        item = catalog.PLANT_ITEMS[yard.item]
        rows = max(1, yard.rows)
        cols = math.ceil(yard.count / rows)
        col_pitch = yard.w / cols
        row_pitch = yard.d / rows

        for i in range(yard.count):
            col, row = i % cols, i // cols
            planned.plant.append(
                PlacedPlant(
                    name=f"{yard.name}_{i + 1:02d}",
                    item=item,
                    x=yard.x + (col + 0.5) * col_pitch,
                    y=yard.y + (row + 0.5) * row_pitch,
                    owner=yard.name,
                )
            )

    planned.roads = _plan_roads(campus, planned)
    return planned


# Road geometry. The loop is set well in from the boundary so the screen
# planting sits outside it; the service spine runs north to south between the
# buildings and the plant yards, which is the route a rack takes from the dock
# and the route a fire appliance takes to any face of any building.
def _plan_roads(campus: spec.CampusSpec, planned: PlannedCampus) -> list[PlacedRoad]:
    w = campus.road_width_m
    inset = campus.loop_road_inset_m
    spine_x = campus.service_spine_x_m
    sw, sd = campus.site_w, campus.site_d

    roads = [
        PlacedRoad("LoopSouth", Rect(inset, inset, sw - 2 * inset, w), "loop"),
        PlacedRoad("LoopNorth", Rect(inset, sd - inset - w, sw - 2 * inset, w), "loop"),
        PlacedRoad("LoopWest", Rect(inset, inset, w, sd - 2 * inset), "loop"),
        PlacedRoad("LoopEast", Rect(sw - inset - w, inset, w, sd - 2 * inset), "loop"),
        PlacedRoad(
            "ServiceSpine", Rect(spine_x, inset, w, sd - 2 * inset), "spine"
        ),
    ]

    # Each building reaches east to the service spine. Short runs, and no road
    # crosses a plant yard or a pond.
    for building in planned.buildings:
        bounds = building.bounds
        length = spine_x + w - bounds.x1
        if length <= 0:
            continue
        roads.append(
            PlacedRoad(
                f"Spur{building.spec.name}",
                Rect(bounds.x1, bounds.cy - w / 2.0, length, w),
                "spur",
            )
        )

    return roads
