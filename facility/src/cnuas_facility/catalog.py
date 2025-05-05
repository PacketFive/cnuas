"""Equipment catalogue for the Cnuas facility twin.

Each entry carries the dimensions needed to place it and the electrical and
thermal figures needed to add it up. Sources are named in the docstrings
because these numbers drive the campus power model, and a number without a
provenance is a number nobody can argue with later.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import units


@dataclass(frozen=True)
class RackType:
    """A rack as the facility sees it: a footprint that eats power and rejects heat."""

    name: str
    label: str
    width_m: float
    depth_m: float
    height_m: float
    power_kw: float
    """Design power draw of a fully populated rack."""
    cooling: str
    """One of ``air``, ``dtc`` (direct to chip), ``rdhx``, ``immersion``."""
    note: str = ""


@dataclass(frozen=True)
class PlantItem:
    """A piece of facility plant: switchgear, a generator, a CDU, a cooler."""

    name: str
    label: str
    width_m: float
    depth_m: float
    height_m: float
    rating_kw: float = 0.0
    """Electrical rating for power gear, or heat rejection duty for mechanical."""
    category: str = "electrical"
    note: str = ""


# --- Racks -----------------------------------------------------------------

CNUAS_ORV3 = RackType(
    name="CnuasORv3_24OU",
    label="Cnuas ORv3 development rack, 24 OU",
    width_m=units.ORV3_RACK_WIDTH_M,
    depth_m=units.ORV3_RACK_DEPTH_M,
    height_m=units.CNUAS_RACK_HEIGHT_M,
    # Two switches, a management host, eight blades and a 1+1 power shelf.
    # Modest next to an AI rack, which is the point: it is the rack the
    # emulator actually runs, and its draw is measured, not assumed.
    power_kw=6.0,
    cooling="air",
    note="The rack Cnuas emulates. Power is read live from the ORV3 power shelf.",
)

GB200_NVL72 = RackType(
    name="GB200_NVL72",
    label="NVIDIA GB200 NVL72",
    width_m=0.600,
    depth_m=1.200,
    height_m=48 * units.OU_M,
    # NVIDIA and Vertiv both publish 120-132 kW for a fully configured NVL72.
    power_kw=132.0,
    cooling="dtc",
    note="Liquid cooling is mandatory at this density.",
)

STORAGE_RACK = RackType(
    name="StorageRack",
    label="Storage rack",
    width_m=0.600,
    depth_m=1.200,
    height_m=42 * 0.04445,
    power_kw=12.0,
    cooling="air",
)

NETWORK_RACK = RackType(
    name="NetworkRack",
    label="Network / spine rack",
    width_m=0.600,
    depth_m=1.200,
    height_m=42 * 0.04445,
    power_kw=15.0,
    cooling="air",
)

RACK_TYPES = {r.name: r for r in (CNUAS_ORV3, GB200_NVL72, STORAGE_RACK, NETWORK_RACK)}

# --- Electrical plant ------------------------------------------------------

MV_SWITCHGEAR = PlantItem(
    name="MVSwitchgear",
    label="Medium-voltage switchgear lineup, 34.5 kV",
    width_m=6.0,
    depth_m=2.4,
    height_m=2.6,
    rating_kw=40_000.0,
    category="electrical",
)

TRANSFORMER = PlantItem(
    name="Transformer",
    label="Step-down transformer, 34.5 kV to 415 V",
    width_m=3.2,
    depth_m=2.6,
    height_m=2.8,
    rating_kw=3_000.0,
    category="electrical",
)

GENERATOR = PlantItem(
    name="Generator",
    label="Standby generator, 3 MW, in acoustic enclosure",
    width_m=14.0,
    depth_m=3.6,
    height_m=4.2,
    rating_kw=3_000.0,
    category="electrical",
    note="Gensets carry the site until utility returns; ORv3 BBUs carry the ride-through.",
)

# --- Mechanical plant ------------------------------------------------------

CDU = PlantItem(
    name="CDU",
    label="Coolant distribution unit, 2 MW",
    width_m=1.2,
    depth_m=1.2,
    height_m=2.2,
    rating_kw=2_000.0,
    category="mechanical",
    note="Isolates the technology cooling loop at the chip from the facility water loop.",
)

FAN_WALL = PlantItem(
    name="FanWallUnit",
    label="Fan wall unit with cooling coil",
    width_m=3.0,
    depth_m=1.8,
    height_m=4.0,
    rating_kw=350.0,
    category="mechanical",
)

EVAP_COOLER = PlantItem(
    name="IndirectEvapCooler",
    label="Indirect evaporative cooler, membrane type",
    width_m=12.0,
    depth_m=4.0,
    height_m=5.0,
    rating_kw=1_400.0,
    category="mechanical",
    note="Membrane evaporative cooling of the facility water loop, in the manner of Meta's StatePoint.",
)

DRY_COOLER = PlantItem(
    name="DryCooler",
    label="Closed-circuit dry cooler",
    width_m=12.0,
    depth_m=3.0,
    height_m=3.4,
    rating_kw=1_200.0,
    category="mechanical",
)

PLANT_ITEMS = {
    p.name: p
    for p in (
        MV_SWITCHGEAR,
        TRANSFORMER,
        GENERATOR,
        CDU,
        FAN_WALL,
        EVAP_COOLER,
        DRY_COOLER,
    )
}


@dataclass(frozen=True)
class RoomType:
    """A named interior space.

    ``tia942`` carries the TIA-942-B name where the standard defines one, so the
    scene graph can be read by anyone who knows the standard rather than only by
    people who know this repository.
    """

    key: str
    label: str
    tia942: str = ""
    category: str = "support"
    """``white`` (raised IT space), ``network``, ``electrical``, ``mechanical``, ``support``."""
    purpose: str = ""


ROOM_TYPES: dict[str, RoomType] = {
    r.key: r
    for r in [
        RoomType(
            key="DataHall",
            label="Data Hall",
            tia942="Equipment Distribution Area (EDA)",
            category="white",
            purpose="Rack rows in hot and cold aisle containment. The white space.",
        ),
        RoomType(
            key="EntranceRoom",
            label="Entrance Room",
            tia942="Entrance Room (ER)",
            category="network",
            purpose="Where carrier conduits terminate and the demarcation sits.",
        ),
        RoomType(
            key="MeetMeRoom",
            label="Meet-Me Room",
            tia942="Meet-Me Room (MMR)",
            category="network",
            purpose="Carrier-neutral cross-connect between providers.",
        ),
        RoomType(
            key="MDA",
            label="Main Distribution Area",
            tia942="Main Distribution Area (MDA), the MDF",
            category="network",
            purpose="Core routers, backbone switches and the main fibre cross-connect.",
        ),
        RoomType(
            key="HDA",
            label="Horizontal Distribution Area",
            tia942="Horizontal Distribution Area (HDA), the IDF",
            category="network",
            purpose="Per-hall aggregation between the MDA and the rack rows.",
        ),
        RoomType(
            key="FibreDistribution",
            label="Fibre Distribution Area",
            tia942="part of the MDA",
            category="network",
            purpose="Fibre patch frames, splice enclosures and structured cabling.",
        ),
        RoomType(
            key="MVSwitchgearRoom",
            label="Medium-Voltage Switchgear Room",
            category="electrical",
            purpose="Medium-voltage breakers between the substation and the transformers.",
        ),
        RoomType(
            key="TransformerVault",
            label="Transformer Vault",
            category="electrical",
            purpose="Step-down from medium voltage to the low-voltage distribution.",
        ),
        RoomType(
            key="ParallelingSwitchgearRoom",
            label="Paralleling Switchgear Room",
            category="electrical",
            purpose="Transfers the load between utility and the generator plant.",
        ),
        RoomType(
            key="BatteryRoom",
            label="Battery Room",
            category="electrical",
            purpose=(
                "Vestigial by design. ORv3 puts the ride-through battery in the rack, "
                "so this room holds control and telecoms batteries only."
            ),
        ),
        RoomType(
            key="CDURoom",
            label="Coolant Distribution Room",
            category="mechanical",
            purpose="Coolant distribution units between the facility water and the chip loops.",
        ),
        RoomType(
            key="FanWallGallery",
            label="Fan Wall Gallery",
            category="mechanical",
            purpose="Fan wall units and cooling coils along the data hall wall.",
        ),
        RoomType(
            key="PumpRoom",
            label="Pump Room",
            category="mechanical",
            purpose="Facility water pumps and headers.",
        ),
        RoomType(
            key="WaterTreatment",
            label="Water Treatment Room",
            category="mechanical",
            purpose="Filtration, dosing and make-up water for the cooling loops.",
        ),
        RoomType(
            key="NOC",
            label="Network Operations Centre",
            category="support",
            purpose="Round-the-clock monitoring of the campus.",
        ),
        RoomType(
            key="Staging",
            label="Staging and Burn-in Room",
            category="support",
            purpose="Racks are built, imaged and burned in here before they go live.",
        ),
        RoomType(
            key="LoadingDock",
            label="Loading Dock",
            category="support",
            purpose="Dock-high bays for rack delivery.",
        ),
        RoomType(
            key="Storeroom",
            label="Spares Store",
            category="support",
            purpose="Field-replaceable units and consumables.",
        ),
        RoomType(
            key="SecurityVestibule",
            label="Security Vestibule",
            category="support",
            purpose="Interlocked airlock with badge and biometric control.",
        ),
        RoomType(
            key="Office",
            label="Office",
            category="support",
            purpose="Site engineering and administration.",
        ),
        RoomType(
            key="Amenities",
            label="Amenities",
            category="support",
            purpose="Break room, lockers and welfare.",
        ),
    ]
}


@dataclass
class Catalogue:
    """Convenience accessor bundling the tables above."""

    racks: dict[str, RackType] = field(default_factory=lambda: dict(RACK_TYPES))
    plant: dict[str, PlantItem] = field(default_factory=lambda: dict(PLANT_ITEMS))
    rooms: dict[str, RoomType] = field(default_factory=lambda: dict(ROOM_TYPES))
