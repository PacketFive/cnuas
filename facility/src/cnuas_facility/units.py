"""Dimensions and unit conversions for the Cnuas facility twin.

Everything in the generated USD scene is metres, Z-up, which is what Isaac Sim
and the Omniverse DSX blueprint expect. These constants exist so that no
magic numbers appear in the geometry code, and so the numbers that came from a
standard can be traced back to it.
"""

from __future__ import annotations

# --- Generic conversions ---------------------------------------------------

INCH_M = 0.0254
FOOT_M = 0.3048
SQFT_M2 = FOOT_M * FOOT_M
ACRE_M2 = 4046.8564224

# --- OCP Open Rack v3 ------------------------------------------------------
#
# ORv3 is not a deeper 19" rack. The rack unit is taller, the bay is wider, and
# power arrives on a rear 48 V busbar rather than per-server AC inlets.
# See docs/Cnuas_Topology.md section 2 and the OCP Open Rack v3 base spec.

OU_M = 0.048
"""One OpenU. 48 mm, against 44.45 mm for a 19-inch rack unit."""

ORV3_BAY_WIDTH_M = 21 * INCH_M
"""Equipment bay width, 21 inches. The rack shell is wider still."""

ORV3_RACK_WIDTH_M = 0.600
ORV3_RACK_DEPTH_M = 1.200

ORV3_HEIGHT_41OU_M = 41 * OU_M
ORV3_HEIGHT_44OU_M = 44 * OU_M

CNUAS_RACK_OU = 24
"""The Cnuas reference rack is a half-height 24 OU ORv3, per Cnuas_Topology 2.1."""

CNUAS_RACK_HEIGHT_M = CNUAS_RACK_OU * OU_M

# --- Data hall layout ------------------------------------------------------
#
# Industry-typical hot-aisle / cold-aisle geometry. Aisle widths are driven by
# service clearance and by the fire code, not by airflow alone.

COLD_AISLE_WIDTH_M = 1.200
HOT_AISLE_WIDTH_M = 1.200
ROW_PITCH_M = 2.400
"""Centre-to-centre spacing of two rack rows facing the same aisle."""

RACK_PITCH_M = 0.600
"""Centre-to-centre spacing of racks along a row."""

DATA_HALL_CLEAR_HEIGHT_M = 6.0
"""Slab to underside of structure. Modern halls are slab-on-grade with
overhead containment, busway and piping rather than a raised floor."""

BUSWAY_HEIGHT_M = 4.2
CONTAINMENT_HEIGHT_M = 2.6

# --- Building --------------------------------------------------------------

DATA_HALL_STOREY_HEIGHT_M = 8.5
SUPPORT_STOREY_HEIGHT_M = 4.5
