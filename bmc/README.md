# Cnuas rack management plane

The out-of-band management plane for the Cnuas virtual OCP rack. It turns the
emulated Open Rack v3 data plane into a complete, manageable rack: real OpenBMC
firmware per BMC, a Rack Management Controller, the sideband microcontrollers
they talk to, and an isolated management network, all reachable over Redfish and
IPMI exactly as real hardware would be.

Teaching OCP management (Redfish, IPMI, power and thermal, firmware update) is a
primary objective, so the default is real firmware rather than a mock.

## Layout

| Path | Purpose |
|---|---|
| `meta-cnuas/` | OpenBMC Yocto layer adding the Cnuas machines (sled, switch, RMC) on AST2600. Structured for contribution to OpenBMC. |
| `firmware/orv3/` | Portable C firmware for the ORV3 power-shelf satellites: Modbus RTU slave, PSU and BBU models, host tests. |
| `firmware/frontpanel/` | Bare-metal front-panel MCU firmware: LEDs, buttons, UART framing and host tests. |
| `renode/` | Renode platforms, scripts and the RS-485 segment plugin for the sideband microcontrollers (PSU, BBU, fans, optics, sequencer, front panel). |
| `rmc/` | `cnuas-rackmond` and `cnuas-rackmon`: the Modbus RTU master that runs on the RMC's OpenBMC and the CLI that queries it. |
| `scripts/` | One script per machine: `run-rmc.sh` starts the Renode shelf and the RMC wired together, `run-sled.sh` the sled BMC and the blade it powers, `run-tor.sh` the switch BMC with its optics mux. |

## How the pieces fit

```
  cnuas CLI / REST API   (Redfish aggregator, orchestrator)
            |
   isolated management bridge (out-of-band)
       |          |             |
  sled BMC    switch BMC       RMC          <- OpenBMC on QEMU ast2600 (meta-cnuas)
  (x8)        (x2)             (x1)
   |                            |
  QEMU blade                 sideband buses: RS-485, I2C, GPIO
  (power, SOL)                  |
                       RS-485 multi-drop segment (Renode)
                          |     |          |     |
                        psu0 .. psu5   bbu0 .. bbu5   <- Renode satellites
                       0xC0 - 0xC5     0x40 - 0x45
```

The BMC controls its paired QEMU blade for power and Serial over LAN. The RMC
and switch BMCs reach their physical-infrastructure microcontrollers over
sideband buses that Renode simulates.

The power shelf is the first of these to be built. ORV3 manages PSUs and BBUs
with Modbus RTU over a multi-drop RS-485 segment, the bus Meta's `rackmon`
speaks, so the RMC polls twelve satellites that share one pair of wires and
answer only to their own unit address. QEMU serial chardevs are point to point
and cannot carry a multi-drop segment, so the segment lives in Renode and
terminates one leg in a TCP socket the RMC attaches to. See
[`firmware/orv3/README.md`](firmware/orv3/README.md).

## Design

The full architecture, fidelity tiers, protocol surface, and delivery phases are
in [`docs/Cnuas_OCP_Rack_Management_Design.md`](../docs/Cnuas_OCP_Rack_Management_Design.md).

## Status

All three machines build, boot and do their job. `meta-cnuas` provides the layer,
three machine definitions each with its own device tree, and a sensor topology
example. All three are complete end to end: the RMC reads the ORV3 shelf, the
sled BMC powers its blade, and the switch BMC reads its optical modules.

The ORV3 power shelf is working end to end, from a real BMC. Twelve satellites
run real firmware on a Renode RS-485 segment and answer Modbus RTU with
registers generated from the `rackmon` maps. An upstream OpenBMC image boots on
QEMU with its UART6 wired to that segment, and `cnuas-rackmond` running on it
sweeps all six PSUs and all six BBUs with no timeouts. Start the pair with
[`scripts/run-rmc.sh`](scripts/run-rmc.sh); see [`rmc/README.md`](rmc/README.md).

The readings are published on the BMC's own D-Bus as 56 sensor objects under
`/xyz/openbmc_project/sensors`, so `busctl` and the object mapper see them and
Redfish serves them at `/redfish/v1/Chassis/chassis/Sensors`.

That runs on the machine built for it rather than on a stock image with the
binaries copied in. `cnuas-rmc` builds, and `run-rmc.sh` boots it by default:
its device tree makes UART6 an RS-485 segment instead of a second console, and
`cnuas-rackmond` is enabled in the image and declares `Conflicts=` against the
console instance for that port, so it owns the bus from boot and all 56 sensors
appear on Redfish with no manual step. The UART-connected front-panel satellite
also runs real firmware. I2C-only satellite descriptions remain scaffolding and
must become QEMU devices before OpenBMC can communicate with them.

The sled BMC now powers a real blade. `cnuas-sled` has a device tree naming the
four host power-control lines, and `cnuas-tools sledbmc` bridges them to a
QEMU blade: it watches `POWER_OUT` and `RESET_OUT` over the BMC's QMP monitor,
turns ATX button semantics into blade lifecycle commands, and reports
`PS_PWROK` and `POST_COMPLETE` back. Start the pair with
[`scripts/run-sled.sh`](scripts/run-sled.sh); the BMC is not given a blade to
start, it powers one on itself. All four cases have been driven from a booted
OpenBMC shell with stock `libgpiod`: short press powers the blade on, a reset
pulse restarts it, a second short press powers it off, and a six second hold
forces it off with the release ignored. See
[`tools/src/cnuas_tools/sledbmc/`](../tools/src/cnuas_tools/sledbmc/).

Two things had to be true for that to work. The lines live on GPIO group I
(offsets 64-71), because group E is claimed by the ethernet pinctrl on stock
aspeed boards; and the bridge supplies pull-ups, because a cold AST2600
presents every pin low, which under active-low signalling reads as a button
held down forever. It also exposed a genuine bug in QEMU's `aspeed_gpio`
model: a pin that became an output kept its stale input level, because the
direction-write path never re-ran `aspeed_gpio_update()`, and Linux writes the
value before flipping the direction. That is fixed in the QEMU submodule
(`hw/gpio/aspeed_gpio.c`) and is worth sending upstream.

Driving the lines by hand with `gpioset` proves the wiring, but it is not how
the blade is driven. `meta-cnuas` builds an image that runs
`x86-power-control` against those same `gpio-line-names`. Redfish is the whole
path end to end:

```sh
curl -sk -u root:0penBmc -X POST -H 'Content-Type: application/json' \
    -d '{"ResetType":"On"}' \
    https://127.0.0.1:2444/redfish/v1/Systems/system/Actions/ComputerSystem.Reset
```

That lands in `bmcweb`, becomes a `RequestedHostTransition` on D-Bus, and
`x86-power-control` pulses `POWER_OUT` for a second. The bridge sees the pulse
on the QEMU GPIO model, starts the blade, and drives `PS_PWROK` back, at which
point `CurrentHostState` goes to `Running` and Redfish reports `PowerState:
On`. `ForceOff` holds the line for four seconds and the blade is killed;
`ForceRestart` pulses `RESET_OUT` and the blade restarts. All four verified
against the built image.

The switch BMC is the third machine. `cnuas-tor` builds and boots with its own
device tree, whose subject is I2C: a PCA9548 fanning bus 4 out to the eight
rack facing QSFP-DD cages, the uplink cage on bus 5 off the mux on purpose, and
`gpio-line-names` for the presence, reset and low power line every CMIS module
has, named per port so libgpiod consumers address them by port number. On a
booted image `gpiofind QSFP_PRESENT_0` resolves, and the mux registers its
eight child busses once QEMU is given a `pca9548` to probe, which is what
[`scripts/run-tor.sh`](scripts/run-tor.sh) does.

The modules behind that mux are real too. `qemu/hw/i2c/cmis_module.c` models a
QSFP-DD module's management interface: the CMIS lower memory with live
temperature and supply voltage, page 00h identity, page 01h advertising, page
02h thresholds, page 10h lane control and page 11h per lane Tx bias, Tx power
and Rx power, selected through the page register at byte 127 exactly as a real
module does. `run-tor.sh` puts one in each of the nine cages, with staggered
temperatures and serial numbers ending in the port number, so a sweep that
returns nine identical readings is visibly a bug. Every module answers at
0x50, which is the whole reason a switch needs the mux, and stock `i2c-tools`
on the booted BMC read them:

```sh
i2cdetect -y -r 16                   # 0x50 present on the first cage
i2cget -y 16 0x50 0x00               # 0x18, QSFP-DD
i2cget -y 16 0x50 0x0e               # temperature, 1/256 C, big endian
i2cset -y 16 0x50 0x7f 0x11          # select page 11h
i2cdump -y -r 136-176 16 0x50 b      # per lane Tx bias, Tx and Rx power
```

IPMI reaches the same state machine, because `phosphor-ipmi-host` turns a
chassis control command into the same `RequestedHostTransition`.
`run-sled.sh` forwards RMCP+ from the host, so a stock `ipmitool` works:

```sh
ipmitool -I lanplus -H 127.0.0.1 -p 6231 -U root -P 0penBmc -C 17 \
    chassis power status
```

`status`, `on`, `off`, `soft` and `reset` are all verified against the built
image, and agree with what Redfish reports. `off` is the four second hold and
kills the blade; `soft` is the short press, so the blade is asked to shut
down and goes away on its own. The `-C 17` is not optional: OpenBMC only
offers cipher suite 17, and ipmitool still defaults to 3.

Serial over LAN is the third path, and it is a real console rather than a log
file. The blade's serial port is a UNIX socket the sled BMC serves on UART1,
which Linux there calls `ttyS0`, so `obmc-console-server` publishes it exactly
as it would a physical host UART. `run-sled.sh` forwards the console ssh port,
so the stock client is all that is needed:

```sh
ssh -p 2200 root@127.0.0.1        # leave with ~.
```

That gives the blade's login prompt, and typing at it types at the blade;
verified by logging in as `cnuas` and reading `who am i` back as `ttyS0`. The
same stream is available over Redfish's `/console0` websocket, and the BMC
keeps `/var/log/obmc-console.log` so the boot can be read after the fact.
`cnuas-tools vm console` still works too: the blade's chardev logs to
`serial.log` as well as writing to the socket.

Each sled gets its own copy of the flash, so one machine's persisted settings
cannot leak into another and two QEMUs never share a raw mtd file. The copy is
refreshed whenever it did not come from the golden image currently on disk.
Comparing timestamps is not enough for that, because QEMU writes to the copy
while it runs and so the copy is almost always newer than its own source; a
stamp recording which image the copy was made from is the only reliable test.
Without it a rebuilt image is silently ignored and the sled boots the previous
firmware, which is a long and confusing way to discover that a change did
build. `run-sled.sh --reflash` discards the sled's persisted settings without
rebuilding anything.

Getting there meant making the layer build, which it never had: no
`conf/templates`, no packagegroup behind the `PREFERRED_PROVIDER` lines, no
`UBOOT_MACHINE`, a `BBFILES` glob too shallow to see the entity-manager
recipe, `AUTOREV` on a private repository, `mtd-ubi-tar` without the UBI
layout to back it, and `UNPACKDIR` compatibility lines that modern bitbake
rejects outright. Two subtler ones mattered more: a packagegroup is `allarch`
unless told otherwise, which silently drops the `:cnuas-sled` overrides that
decide what a sled installs, and naming a `PREFERRED_PROVIDER` for
`virtual/obmc-chassis-mgmt` does nothing unless the machine also declares the
`obmc-phosphor-chassis-mgmt` feature that gates it.

The PCIe Link Capabilities work for the CnuasNIC and CnuasGPU devices (Gen5 x16
baseline) is complete in the QEMU submodule.
