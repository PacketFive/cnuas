# ORV3 register map provenance

The JSON and CSV files in this directory are **vendored, unmodified** from
Meta's OpenBMC `rackmon` implementation, which is the reference host-side
implementation of Open Rack v3 power-shelf management.

| File | Upstream path |
|---|---|
| `orv3_psu.json` | `common/recipes-core/rackmon2/rackmon/configs/register_map/orv3_psu.json` |
| `orv3_bbu.json` | `common/recipes-core/rackmon2/rackmon/configs/register_map/orv3_bbu.json` |
| `orv3_psu.csv` | `common/recipes-core/rackmon2/rackmon/configs/register_map/csv/orv3_psu.csv` |
| `orv3_bbu.csv` | `common/recipes-core/rackmon2/rackmon/configs/register_map/csv/orv3_bbu.csv` |

| Field | Value |
|---|---|
| Source | <https://github.com/facebook/openbmc>, branch `helium` |
| Upstream licence | Apache License 2.0 |
| Retrieved | 2026-07-26 |

Attribution is retained per Apache-2.0 section 4. These files are treated as
read-only inputs; do not hand-edit them. Refresh them from upstream with
`scripts/fetch-orv3-regmaps.sh` and regenerate the C tables with
`scripts/gen-orv3-regmap.py`.

## Why these files are the source of truth

The Cnuas ORV3 PSU and BBU models are generated from these maps rather than
from invented registers, so that unmodified `rackmon` running on the emulated
RMC sees exactly the register layout, scaling and addressing it expects.

Key facts encoded here:

| Property | PSU | BBU |
|---|---|---|
| Modbus address range | 192-247 (`0xC0`-`0xF7`) | 64-127 (`0x40`-`0x7F`) |
| Probe register | 8 | 8 |
| Default baud rate | 19200 | 19200 |
| Time-sync register | 98 | 302 |

The ORV3 rack-management transport is **Modbus RTU over RS-485**, not PMBus.
PMBus over SMBus/I2C exists on some PSUs as a vendor sideband, but it is not the
rack-management path and is not modelled as primary here.
