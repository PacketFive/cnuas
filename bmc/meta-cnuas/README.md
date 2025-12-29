# meta-cnuas

An OpenBMC layer that adds the Cnuas virtual OCP rack machines on top of the
ASPEED AST2600 support in `meta-aspeed`. It is structured for contribution to
the OpenBMC project.

Cnuas emulates a complete Open Rack v3 AI and HPC rack in software. The data
plane (RoCE and InfiniBand NIC, GPU fabric, switches) already runs as QEMU
devices and userspace daemons. This layer provides the out-of-band management
plane: real OpenBMC firmware on QEMU `ast2600`, one image per BMC, wired into
the rack over an isolated management network.

## Machines

| Machine | Role | Manages |
|---|---|---|
| `cnuas-sled` | DC-SCM class sled BMC | One compute blade: power, thermal, SOL, firmware |
| `cnuas-tor` | Switch BMC | A CnuasSwitch or CnuasLink switch: ASIC, power, optics |
| `cnuas-rmc` | Rack Management Controller | Power shelf: PSUs, battery backup, rack thermal |

All three are AST2600 based and boot the phosphor distro.

`cnuas-rmc` carries its own device tree,
[`aspeed-bmc-cnuas-rmc.dts`](recipes-kernel/linux/linux-aspeed/aspeed-bmc-cnuas-rmc.dts),
because the thing that makes an RMC an RMC cannot be expressed by the evb tree:
UART6 is the RS-485 multi-drop segment to the power shelf rather than a second
host console.

`cnuas-sled` likewise carries
[`aspeed-bmc-cnuas-sled.dts`](recipes-kernel/linux/linux-aspeed/aspeed-bmc-cnuas-sled.dts).
What it adds over the evb tree is `gpio-line-names` for the four host
power-control signals, `POWER_OUT` and `RESET_OUT` on GPIO I0 and I1 and
`PS_PWROK` and `POST_COMPLETE` on I2 and I3, plus UART1 for the host console.
Group I is used because no aspeed peripheral claims those pins, so the same
offsets are free on a stock image and the bridge can be exercised before this
layer has been built.
Those names are the contract between the firmware and the host side: libgpiod
consumers on the BMC find the lines by name, and `cnuas-tools sledbmc` drives
the same pins from outside through QEMU's QMP monitor, so they cannot be
renamed on one side alone.

`cnuas-tor` carries
[`aspeed-bmc-cnuas-tor.dts`](recipes-kernel/linux/linux-aspeed/aspeed-bmc-cnuas-tor.dts).
Its distinctive sideband is I2C rather than a host or an RS-485 segment: nine
QSFP-DD cages, the eight rack facing ones behind a PCA9548 because every CMIS
module answers at 0x50 and they cannot share a segment, and the spine facing
uplink on its own bus so a wedged fabric module cannot take the rack's uplink
diagnostics down with it. Nine is the CnuasSwitch data plane: `CNUAS_NUM_FABRIC_PORTS`
is 8 and `CNUAS_UPLINK_PORT` is 8, and the tenth port in `cnuas_common.h` is
the console, which has no optical module to poll. The cages themselves are not
described, because a transceiver is pluggable and a static device node would
claim a module is present in an empty cage; presence is a GPIO, and userspace
binds the CMIS driver as modules come and go.

The three trees are carried in this layer rather than in the kernel layer so
that adding one layer is enough to build the machine; all three are written to
be upstreamable to `arch/arm/boot/dts/aspeed/` unchanged, and all three compile
with `dtc` against the upstream `aspeed-g6.dtsi`.

## Layout

| Path | Purpose |
|---|---|
| `conf/layer.conf` | Layer metadata and dependencies |
| `conf/machine/*.conf` | The three Cnuas machine definitions |
| `conf/templates/default/` | The `bblayers.conf` and `local.conf` samples `setup` needs |
| `recipes-phosphor/packagegroups/` | `packagegroup-cnuas-apps`, the `virtual/obmc-*-mgmt` providers |
| `recipes-phosphor/configuration/entity-manager/` | Sensor and FRU topology (entity-manager JSON) |
| `recipes-x86/chassis/` | The sled's `x86-power-control` host power configuration |
| `recipes-phosphor/console/` | The sled's Serial over LAN configuration (`obmc-console` on `ttyS0`) |
| `recipes-kernel/linux/` | Cnuas device trees and the append that builds them |
| `recipes-cnuas/rackmon/` | `cnuas-rackmond`, the power shelf's Modbus RTU master, built from `../../rmc` |
| `recipes-cnuas/images/` | Cnuas Redfish and Manager branding |

## Host power control

The sled's power state machine is `x86-power-control`, the OpenBMC service
that owns an x86 host's power sequencing. It is the right one here because the
managed host is an x86-64 QEMU guest and the BMC reaches it exactly as a
DC-SCM BMC reaches a motherboard: it pulses a power button line, holds it to
force off, pulses a reset line, and reads power-good and POST-complete back.

[`recipes-x86/chassis/x86-power-control_%.bbappend`](recipes-x86/chassis/x86-power-control_%25.bbappend)
installs a `power-config-host0.json` naming only the four lines the sled has.
Omitting `SIO_ONCONTROL`, `SIO_POWER_GOOD` and `SIO_S5` is what makes the
service disable SIO support, which is correct: a blade has no Super I/O. The
front panel buttons are omitted for the same reason, since a sled's buttons
are on the rack. The timings are stretched from the upstream defaults because
the other end of the pins is emulated; the file says why, line by line.

`packagegroup-cnuas-apps` is what pulls it in. The machine confs point the
`virtual/obmc-*-mgmt` providers at it, and only `cnuas-sled` gets a chassis
management package with anything in it. Two things about that are easy to get
wrong and were: the packagegroup sets `PACKAGE_ARCH` to `MACHINE_ARCH` before
inheriting the class, because an `allarch` packagegroup has `MACHINE` dropped
from `OVERRIDES` and the `:cnuas-sled` appends would quietly do nothing; and
`cnuas-sled` declares `obmc-phosphor-chassis-mgmt` in `MACHINE_FEATURES`,
because the image only pulls `virtual-obmc-chassis-mgmt` in when that feature
is in `COMBINED_FEATURES`, so naming a `PREFERRED_PROVIDER` alone leaves the
package out of the image. `x86-power-control` is also named as the
`VIRTUAL-RUNTIME` chassis and host state manager, in place of
phosphor-state-manager's, since both implement the same D-Bus interfaces.

With that in place the whole path works from Redfish: a `ComputerSystem.Reset`
of `On` reaches `x86-power-control`, which pulses `POWER_OUT`, which
`cnuas-tools sledbmc` turns into a running blade, which drives `PS_PWROK`
back so `CurrentHostState` becomes `Running`. `ForceOff` and `ForceRestart`
work the same way. `phosphor-ipmi-host` and `phosphor-ipmi-net` come with the
image, so `ipmitool -I lanplus ... -C 17 chassis power on|off|soft|reset|status`
lands on the same `RequestedHostTransition` and drives the same blade.

## Serial over LAN

The blade's console is a plain UART rather than an LPC virtual UART, because
there is no LPC bus to put one on: the blade is a QEMU guest whose serial port
is a host-side chardev, and it meets the BMC on UART1. `aspeed-g6.dtsi` aliases
that to `serial0`, so Linux calls it `ttyS0`, and
[`recipes-phosphor/console/obmc-console_%.bbappend`](recipes-phosphor/console/obmc-console_%25.bbappend)
ships the matching `server.ttyS0.conf`. `OBMC_CONSOLE_HOST_TTY` in the machine
conf is what makes the recipe look for that name.

`console-id` is `default`, not upstream's `host`. The image ships no
`client.2200.conf`, so the `obmc-console-client` that `obmc-console-ssh` runs
as a forced command asks for its compiled-in name, and bmcweb's legacy
`/console0` route maps to the same one. Naming it `host` leaves both refusing
the connection.

## Building

This layer is consumed from an OpenBMC checkout. Add it to `bblayers.conf`
alongside `meta-aspeed` and the phosphor layers, then build a machine:

```sh
# from an openbmc/openbmc checkout, with meta-cnuas beside the other layers
. setup cnuas-sled
bitbake obmc-phosphor-image
```

`setup` finds machines with `find meta-*`, which does not follow symlinks, so
a `meta-cnuas` symlinked into the checkout will not be found. Either copy the
layer in or write `conf/bblayers.conf` by hand with the layer's real path;
`conf/templates/default/bblayers.conf.sample` is the list to start from.

The resulting image boots on QEMU:

```sh
qemu-system-arm -M ast2600-evb -nographic \
    -drive file=obmc-phosphor-image-cnuas-sled.static.mtd,format=raw,if=mtd \
    -net nic -net user,hostfwd=tcp::2443-:443,hostfwd=tcp::2222-:22
```

Reach `bmcweb` over Redfish at `https://localhost:2443/redfish/v1/` and the
serial console on the foreground terminal.

All three machines build and boot. Each needs something from QEMU that the
bare command above does not give it, and each has a script that supplies it:

| Machine | Needs | Script |
|---|---|---|
| `cnuas-sled` | A blade on the power pins, over QMP | [`../scripts/run-sled.sh`](../scripts/run-sled.sh) |
| `cnuas-rmc` | UART6 wired to the Renode shelf's RS-485 listener, which means a sixth `-serial` | [`../scripts/run-rmc.sh`](../scripts/run-rmc.sh) |
| `cnuas-tor` | A PCA9548 on I2C bus 4, or the mux driver's probe fails and the eight cage busses never register, plus a `cmis-module` in each cage | [`../scripts/run-tor.sh`](../scripts/run-tor.sh) |

On `cnuas-rmc` the shelf readings then appear under
`/redfish/v1/Chassis/chassis/Sensors`, 56 of them, without any manual step:
`cnuas-rackmond` is enabled in the image and declares `Conflicts=` against the
console instance for its port, so it owns the RS-485 segment from boot.

On `cnuas-tor` the mux registers `i2c-16` through `i2c-23` and every cage
answers at 0x50, readable with the `i2c-tools` in the image. The module is a
QEMU device, `qemu/hw/i2c/cmis_module.c`, not a Renode satellite: QEMU has no
I2C-over-TCP transport to bridge one to, so an I2C target has to live on the
emulated bus.

The daemon is built from [`../rmc`](../rmc) through a `file://` `SRC_URI`
rather than fetched from git. The tree bitbake needs is already on disk beside
the recipe that builds it, and reaching for github.com to get a copy of it only
introduces ways to fail: the repository is private, so an anonymous fetch 404s,
and a pinned `SRCREV` silently builds yesterday's daemon against today's device
tree. Nothing is listed in `RDEPENDS` either, because naming `dbus` resolves to
the reference implementation, which conflicts with the `dbus-broker` OpenBMC
actually runs, and the rootfs then fails to assemble.

## Relationship to the rest of Cnuas

The management topology, fidelity tiers, and how these BMCs wire into the QEMU
blades are described in
[`docs/Cnuas_OCP_Rack_Management_Design.md`](../../docs/Cnuas_OCP_Rack_Management_Design.md).
The Renode satellite microcontrollers the RMC and switch BMCs talk to over
sideband buses are in [`../renode`](../renode).
