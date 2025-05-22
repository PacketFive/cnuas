"""The ``cnuas:`` USD attribute conventions.

OpenUSD has no ratified schema for datacenter physical metadata; NVIDIA's DSX
blueprint embeds its own in the scene rather than publishing one. So this
module defines a small, explicit namespace of custom attributes and applies
them consistently, which is the approach the OpenUSD documentation recommends
until a standard exists.

The point of putting the numbers on the prims rather than only in a report is
that the scene then carries its own truth: open the campus in Isaac Sim, select
a rack, and its rated draw, its cooling method and its telemetry source are
right there. It is also what a later phase needs in order to write live values
back onto the same attributes.
"""

from __future__ import annotations

from pxr import Sdf, Usd

NAMESPACE = "cnuas"

# --- Attribute names -------------------------------------------------------

KIND = f"{NAMESPACE}:kind"
"""What this prim is, in facility terms: ``campus``, ``building``, ``room``,
``rack``, ``plant``, ``site``."""

LABEL = f"{NAMESPACE}:label"
TIA942 = f"{NAMESPACE}:tia942"
"""The TIA-942-B name of a space, where the standard defines one."""

ROOM_CATEGORY = f"{NAMESPACE}:room:category"
ROOM_PURPOSE = f"{NAMESPACE}:room:purpose"
ROOM_AREA = f"{NAMESPACE}:room:areaM2"

POWER_RATED_KW = f"{NAMESPACE}:power:ratedKw"
"""Design draw. What the facility is built to feed."""

POWER_DRAW_KW = f"{NAMESPACE}:power:drawKw"
"""Instantaneous draw. Written by telemetry; equal to the rating until then."""

POWER_IT_KW = f"{NAMESPACE}:power:itKw"
POWER_FACILITY_KW = f"{NAMESPACE}:power:facilityKw"
POWER_PUE = f"{NAMESPACE}:power:pue"

THERMAL_HEAT_KW = f"{NAMESPACE}:thermal:heatKw"
THERMAL_COOLING = f"{NAMESPACE}:thermal:cooling"
"""``air``, ``dtc``, ``rdhx`` or ``immersion``."""

THERMAL_INLET_C = f"{NAMESPACE}:thermal:inletC"
THERMAL_OUTLET_C = f"{NAMESPACE}:thermal:outletC"

RACK_TYPE = f"{NAMESPACE}:rack:type"
RACK_SLOT = f"{NAMESPACE}:rack:slot"
RACK_EMULATED = f"{NAMESPACE}:rack:emulated"
"""True when Cnuas actually runs this rack, so its telemetry is measured
rather than modelled."""

TELEMETRY_SOURCE = f"{NAMESPACE}:telemetry:source"
"""Where live values for this prim come from, as a URI. For an emulated ORv3
rack this is the Modbus RTU unit on the RS-485 segment."""

RACK_COUNT = f"{NAMESPACE}:rackCount"

SAMPLE_COUNT = f"{NAMESPACE}:live:sampleCount"
"""How many racks a live figure was extrapolated from.

Scaling two measured racks up to a fleet of 1,920 is a defensible thing to do
and an indefensible thing to hide, so the count travels with the number.
"""

UTILISATION = f"{NAMESPACE}:live:utilisation"
"""Measured draw as a fraction of rating, which is what scales the fleet."""

LIVE_VOLTS_DC = f"{NAMESPACE}:live:voltsDc"
"""Busbar voltage read off the shelf. Droops as the rack draws more."""

LIVE_EFFICIENCY = f"{NAMESPACE}:live:efficiency"
"""Shelf conversion efficiency, output power over input power."""

LIVE_STATE_OF_CHARGE = f"{NAMESPACE}:live:stateOfCharge"
"""Battery backup state of charge in percent, averaged across the BBUs."""

LIVE_POPULATED = f"{NAMESPACE}:live:populated"
"""How many power supplies answered. A drop here is a failed supply."""


_TYPES = {
    KIND: Sdf.ValueTypeNames.Token,
    LABEL: Sdf.ValueTypeNames.String,
    TIA942: Sdf.ValueTypeNames.String,
    ROOM_CATEGORY: Sdf.ValueTypeNames.Token,
    ROOM_PURPOSE: Sdf.ValueTypeNames.String,
    ROOM_AREA: Sdf.ValueTypeNames.Float,
    POWER_RATED_KW: Sdf.ValueTypeNames.Float,
    POWER_DRAW_KW: Sdf.ValueTypeNames.Float,
    POWER_IT_KW: Sdf.ValueTypeNames.Float,
    POWER_FACILITY_KW: Sdf.ValueTypeNames.Float,
    POWER_PUE: Sdf.ValueTypeNames.Float,
    THERMAL_HEAT_KW: Sdf.ValueTypeNames.Float,
    THERMAL_COOLING: Sdf.ValueTypeNames.Token,
    THERMAL_INLET_C: Sdf.ValueTypeNames.Float,
    THERMAL_OUTLET_C: Sdf.ValueTypeNames.Float,
    RACK_TYPE: Sdf.ValueTypeNames.String,
    RACK_SLOT: Sdf.ValueTypeNames.String,
    RACK_EMULATED: Sdf.ValueTypeNames.Bool,
    TELEMETRY_SOURCE: Sdf.ValueTypeNames.String,
    RACK_COUNT: Sdf.ValueTypeNames.Int,
    SAMPLE_COUNT: Sdf.ValueTypeNames.Int,
    UTILISATION: Sdf.ValueTypeNames.Float,
    LIVE_VOLTS_DC: Sdf.ValueTypeNames.Float,
    LIVE_EFFICIENCY: Sdf.ValueTypeNames.Float,
    LIVE_STATE_OF_CHARGE: Sdf.ValueTypeNames.Float,
    LIVE_POPULATED: Sdf.ValueTypeNames.Int,
}


def annotate(prim: Usd.Prim, **values: object) -> Usd.Prim:
    """Write ``cnuas:`` attributes onto a prim.

    Keys are the constants above. Unknown keys are rejected rather than
    silently written, so a typo in an attribute name fails at author time
    instead of producing a scene that quietly carries the wrong metadata.
    """
    for name, value in values.items():
        if value is None:
            continue
        try:
            value_type = _TYPES[name]
        except KeyError:
            raise KeyError(f"{name!r} is not a cnuas facility attribute") from None

        attr = prim.CreateAttribute(name, value_type, custom=True)
        attr.Set(value)

    return prim


def modbus_uri(unit_address: int, *, host: str = "127.0.0.1", port: int = 3485) -> str:
    """Telemetry URI for a rack whose power shelf is on the ORV3 RS-485 segment.

    The Cnuas ORV3 satellites answer Modbus RTU on this socket, so a rack's real
    output voltage and current can be read from the emulated power shelf and
    written back onto :data:`POWER_DRAW_KW`.
    """
    return f"modbus-rtu://{host}:{port}/{unit_address:#04x}"
