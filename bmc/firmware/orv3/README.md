# ORV3 power-shelf satellite firmware

Firmware for the Open Rack v3 power-shelf satellites: six power supply units and
six battery backup units on a shared RS-485 segment, answering Modbus RTU from
the Rack Management Controller.

This is real firmware, not a scripted responder. The same C sources build twice:
once for Cortex-M, which is what Renode runs, and once for the host, which is
what CI runs. That keeps the ORV3 register and bus behaviour under test on
machines that have no simulator installed.

## Why RS-485 and Modbus

ORV3 rack management is Modbus RTU over a multi-drop RS-485 segment at 19200
baud. That is the bus Meta's `rackmon` speaks in OpenBMC. PMBus and I2C exist
inside some vendors' PSUs as a private sideband, but they are not the
rack-management path.

Unit addresses encode shelf position. The address byte is
`[T1 T0][R2 R1 R0][D2 D1 D0]`: device type, rack, slot. PSUs are type `11` and
BBUs are type `01`, so for rack 0 this shelf is:

| Node | Unit addresses |
|---|---|
| `psu0` to `psu5` | `0xC0` to `0xC5` |
| `bbu0` to `bbu5` | `0x40` to `0x45` |

The property that makes multi-drop work is silence. A node that sees a frame
addressed elsewhere, or a frame with a bad CRC, returns nothing at all. Exactly
one node answers any given frame, and `test_shelf_segment` asserts that across
all twelve.

Staying silent is not enough on its own, because a node hears the other nodes'
replies as well as the master's requests. A payload byte inside somebody else's
reply can equal this node's unit address and start a frame that then swallows
the front of the next real request. Real hardware is rescued from this by
timing, the 3.5 character silence that delimits a Modbus frame, but the
emulated wire is a TCP socket and a host scheduler can stall a frame mid flight
for long enough to break that assumption in the other direction. So the frame
assembler validates the CRC before dispatching and, when validation fails,
discards the leading byte and realigns on the next byte that could plausibly
start a frame for this unit. Framing is then self synchronising and does not
depend on how the transport chops the bytes up.

## Layout

| Path | Purpose |
|---|---|
| `include/`, `src/` | Portable core: register codec, Modbus RTU slave, PSU and BBU models. No target headers, no libc beyond `<string.h>` and `<math.h>`. |
| `regmaps/` | Register maps vendored from `rackmon`, with their Apache-2.0 attribution in `NOTICE.md`. |
| `target/cortex-m/` | The Renode target: startup, linker script, NS16550 driver, main loop. |
| `test/` | Host unit tests. |

Register tables are generated from the vendored maps, so the emulated registers
stay byte-compatible with what real `rackmon` expects:

```sh
python3 scripts/gen-orv3-regmap.py          # regenerate the headers
python3 scripts/gen-orv3-regmap.py --check  # fail if they are stale (CI)
```

## One image, twelve personalities

A single firmware image serves every node. Personality comes from a strap block
the Renode script writes at `0x30000000` before the CPU starts, mirroring the
`RS485_Addr` pins and slot detect on real hardware:

| Offset | Meaning |
|---|---|
| `0x0` | Magic `0x4F525633`, `"ORV3"` |
| `0x4` | Device type, 0 for PSU and 1 for BBU |
| `0x8` | Modbus unit address |
| `0xC` | Slot |
| `0x10` | Rack load in milliamps per supply |

The first four words are straps: read once at boot, fixed for the life of the
node, exactly like pins on a backplane. The fifth is not. It is a runtime input,
re-read on every plant tick, and it is how the rack tells its supplies how hard
they are working.

Nothing about a real power supply chooses its own output current. The load does.
So the plant model takes that word as the current being drawn and derives
everything else from it: the droop on the 48 V busbar, conversion efficiency,
input power, fan speed and the inlet temperature that follows the dissipation
with a thirty second lag.

Change it while the shelf runs:

```sh
mach set "psu0"
sysbus WriteDoubleWord 0x30000010 30000
```

`bmc/renode/tests/orv3_load_driver.py` drives a workload profile into all twelve
nodes through the Renode monitor, which is what stands in for real blades until
Cnuas runs workloads on them.

## Building and running

```sh
make test        # host unit tests, what CI runs
make firmware    # build/cnuas-orv3.elf for Renode
```

Bring up the whole shelf, from the repository root:

```sh
make -C bmc/firmware/orv3 firmware
renode bmc/renode/scripts/cnuas-orv3-power-shelf.resc
```

The segment is then reachable on TCP `127.0.0.1:3485`. Check it end to end with
a Modbus master that probes every node and confirms an unpopulated address stays
silent:

```sh
python3 bmc/renode/tests/orv3_shelf_probe.py
```

## Attaching the RMC

The RMC runs real OpenBMC on QEMU `ast2600`, so the segment has to reach across
simulators. `Rs485Segment`, in `bmc/renode/plugins/`, is the wire: it delivers
every byte to every other node and terminates one leg in a TCP socket. QEMU
attaches to that socket as an ordinary serial port:

```sh
qemu-system-arm -machine ast2600-evb ... -serial tcp:127.0.0.1:3485
```

`rackmon` on the OpenBMC side then discovers the shelf on its own, because the
addressing, the baud rate and the register layout are the ones it already knows.
