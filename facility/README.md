# Cnuas facility twin

A procedural generator that turns a declarative description of a hyperscale AI
datacenter campus into an OpenUSD stage, ready to open in NVIDIA Isaac Sim or
any USD viewer.

The point is not a pretty picture. The point is that the same model carries the
geometry and the numbers, so a question like "how many megawatts does the grid
connection have to be, and where do the generators that back it up physically
go" has one answer rather than two.

## What it generates

The reference campus, `default_campus()`, is a 1,000 by 800 metre site holding
three datacenter buildings, sixteen data halls, 1,920 racks and a 291 MW
facility load.

| Element | What is generated |
| --- | --- |
| Site | Terrain, two stormwater retention ponds, four planted screening belts, a perimeter fire loop road, a north to south service spine and a spur to every building |
| DC1 | An `I` shaped building, four data halls |
| DC2 | An `H` shaped building, six data halls |
| DC3 | An `E` shaped building, six data halls |
| Rooms | The full TIA-942-B programme in every building, from the Entrance Room through the MDA to the data hall |
| Plant yards | Standby generators and heat rejection units per building, sized from the load, plus the substation, water storage, admin block and parking |
| Data hall DH1 | Emitted rack by rack, with hot and cold aisle containment, overhead busway and in-row coolant distribution units |

The letter shapes are not styling. In an `H` or an `E` the central spine carries
the electrical and mechanical plant while the data halls occupy the limbs, so
every busway run and every pipe header stays short. The shape is the
distribution strategy made visible.

## The two racks that are real

Fifteen of the sixteen halls are emitted as named volumes with a rack count and
a load. One hall, DH1 in DC1, is emitted rack by rack, and the first two racks
in row A of that hall are the two ORv3 racks that Cnuas actually emulates.

Those two prims carry a telemetry URI:

```
cnuas:telemetry:source = "modbus-rtu://127.0.0.1:3485/0xc0"
```

That is the address of a real PSU on the emulated ORV3 power shelf described in
`bmc/firmware/orv3/README.md`. Reading `PSU_Output_Voltage` and
`PSU_Output_Current` off it gives a measured wattage that can be written back
onto `cnuas:power:drawKw`, which is how the twin will eventually be driven by
the emulator rather than by a spreadsheet.

## Usage

```bash
pip3 install -e facility

cnuas-facility power                # the power roll-up, no USD needed
cnuas-facility rooms                # the room programme, per building
cnuas-facility build --out build/campus.usda
```

For a custom campus, generate the strict JSON template, edit it, and validate
before authoring a stage:

```bash
cnuas-facility template --out build/my-campus.json
cnuas-facility validate --config build/my-campus.json
cnuas-facility power --config build/my-campus.json --depth 2
cnuas-facility rooms --config build/my-campus.json
cnuas-facility build --config build/my-campus.json --out build/my-campus.usda
```

`examples/custom-campus.json` is a smaller complete example with a custom rack
type and automatically sized generator and cooling yards.

`.usda` is text, so it diffs. `.usdc` is binary and opens faster. Generation is
deterministic, including the scattered planting, so two runs produce identical
files.

## Viewing the campus

The generator runs anywhere, headless, with no GPU. Viewing needs a renderer,
and you have three options in increasing order of effort.

### Any USD viewer

```bash
pip3 install usd-core        # the pip wheel does not ship usdview
usdcat facility/build/campus.usda | head    # inspect without a viewer
```

For a real viewport, `usdview` comes with a source build of OpenUSD, or use
Blender 4.x, which imports `.usda` directly and needs no NVIDIA stack at all.
This is the quickest way to confirm the campus looks right.

### NVIDIA Isaac Sim

Isaac Sim needs an RTX GPU and its own Python interpreter. Install it from the
NVIDIA Omniverse launcher or the container, then:

```bash
cd /path/to/isaac-sim
./python.sh /path/to/cnuas/facility/scripts/open_in_isaac.py \
    --stage /path/to/cnuas/facility/build/campus.usda
```

The script loads the stage, prints the campus power figures read back off the
`/World` prim, and holds the viewport open. It handles both the Isaac Sim 4.5
and 4.2 launcher modules. For an unattended render:

```bash
./python.sh .../open_in_isaac.py --screenshot /tmp/campus.png
```

You can also just drag `campus.usda` onto a running Isaac Sim window. The
script exists so the load is scriptable and so the `cnuas:` attributes are
verified to survive the round trip into Kit.

### Omniverse USD Composer

Open `campus.usda` directly. The stage is Z-up in metres with a sun and a sky
light already in it, so it renders on open with no setup.

## The `cnuas:` attributes

OpenUSD has no ratified schema for facility power and thermal data, so this
package defines a namespaced set of custom attributes and applies them
consistently. They are listed in `src/cnuas_facility/schema.py`. Select any prim
in a viewer and its rating, its draw, its cooling method and its TIA-942 name
are right there in the property panel.

| Attribute | Meaning |
| --- | --- |
| `cnuas:kind` | `campus`, `building`, `room`, `rack`, `plant` or `site` |
| `cnuas:tia942` | The TIA-942-B name of a space |
| `cnuas:power:ratedKw` | Design draw |
| `cnuas:power:drawKw` | Instantaneous draw, equal to the rating until telemetry overwrites it |
| `cnuas:power:pue` | Power usage effectiveness |
| `cnuas:thermal:heatKw` | Heat to reject |
| `cnuas:thermal:cooling` | `air`, `dtc`, `rdhx` or `immersion` |
| `cnuas:rack:emulated` | True on the racks Cnuas actually runs |
| `cnuas:telemetry:source` | Where live values come from |
| `cnuas:live:utilisation` | Measured draw over rating, the factor the fleet is scaled by |
| `cnuas:live:sampleCount` | How many racks a live figure was extrapolated from |
| `cnuas:live:voltsDc` | Busbar voltage read off the shelf |
| `cnuas:live:efficiency` | Shelf conversion efficiency |
| `cnuas:live:stateOfCharge` | Mean battery backup charge, in percent |
| `cnuas:live:populated` | How many supplies answered |

Writing an unknown attribute raises rather than silently succeeding, so a typo
fails when the stage is authored instead of producing a scene that quietly
carries the wrong metadata.

## Layout of the package

| Module | Responsibility |
| --- | --- |
| `units.py` | Dimensions traceable to Open Rack v3 and to hall layout practice |
| `catalog.py` | Racks, plant and the TIA-942 room types, with their electrical and thermal figures |
| `layout.py` | Pure geometry: rectangles, building footprints, the hot and cold aisle rack grid |
| `spec.py` | The declarative campus description, including `default_campus()` |
| `config.py` | Strict JSON loading, editable template emission, automatic plant counts and spatial validation |
| `plan.py` | Resolves a spec into placed rooms, racks, plant and roads in site coordinates |
| `power.py` | The roll-up from rack to grid connection, and the plant sizing that follows from it |
| `schema.py` | The `cnuas:` USD attribute conventions |
| `geom.py` | USD primitives and materials |
| `usd.py` | Composes the scene graph |
| `orv3.py` | Modbus RTU master for the emulated ORV3 power shelf |
| `live.py` | Turns shelf measurements into USD time samples across the fleet |
| `cli.py` | The `cnuas-facility` command |

Nothing below `usd.py` imports `pxr`, so the space planning and the power
arithmetic are testable without a renderer, and `cnuas-facility power` runs
without USD installed at all.

## Tests

```bash
cd facility && python3 -m pytest -q
```

The tests that guard the masterplan are:
`test_nothing_on_the_masterplan_overlaps` asserts that no building, yard, pond,
planting belt or road runs through any other, and
`test_everything_is_inside_the_site_boundary` asserts the campus fits on its own
site. Both run without a GPU.

## Live power

The generator writes design figures onto the prims. `cnuas-facility live` then
replaces them with measurements taken off the emulated ORV3 power shelf, so the
campus stops being a drawing of a 300 MW site and starts behaving like one.

The chain runs like this:

```
load driver  ->  0x30000010  ->  PSU model  ->  RS-485 Modbus RTU  ->  USD time samples
 (Renode monitor)  (firmware)    (firmware)      (facility/orv3.py)      (facility/live.py)
```

Start the shelf, with a monitor port so the load can be driven:

```bash
make -C bmc/firmware/orv3 firmware
renode --disable-xwt --port 1234 bmc/renode/scripts/cnuas-orv3-power-shelf.resc
```

Give it a workload to carry:

```bash
python3 bmc/renode/tests/orv3_load_driver.py --profile diurnal --duration 60
```

Then sample it into the stage:

```bash
cnuas-facility live --stage build/campus.usda --duration 45 --interval 2
```

```
  t=   0.0s   2.486kW  2.683kW 47.98V   49.0A eff= 95% inlet=25.0C  util=43.1%  campus= 125.4 MW
  t=  12.6s   8.535kW  9.621kW 47.95V  170.8A eff= 96% inlet=25.0C  util=151.3%  campus= 440.5 MW
  t=  28.4s  16.691kW 16.662kW 47.89V  329.6A eff= 95% inlet=25.0C  util=277.9%  campus= 809.3 MW
```

Two racks are real. The other 1,918 are scaled by the measured utilisation, and
`cnuas:live:sampleCount` records that so nobody mistakes the extrapolation for a
measurement. Utilisation runs above 100 percent when the driver pushes past the
reference rack's 6 kW rating, which is the point: it shows what the grid
connection would have to carry.

Values land as USD time samples against a real-time clock, so scrubbing the
timeline in Isaac replays the run at the speed it happened.

## What is not here yet

Cooling that responds to the measured heat, a plant model that follows the load
rather than being sized from it, and workloads on emulated blades driving the
rack draw instead of `orv3_load_driver.py` standing in for them.
