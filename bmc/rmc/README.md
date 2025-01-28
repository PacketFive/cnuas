# Cnuas rack management controller

`cnuas-rackmond` polls the ORV3 power shelf over Modbus RTU and serves the
readings; `cnuas-rackmon` is the operator CLI that talks to it. Both run on the
OpenBMC image, and both build and run on a workstation against the Renode
segment directly, which is how the tests and most development are done.

The pair follows Meta's `rackmon2` in role and register usage: one Modbus RTU
master, twelve satellites on a shared RS-485 segment, PSUs at unit addresses
`0xC0` to `0xC5` and BBUs at `0x40` to `0x45`. It is a fresh portable C
implementation rather than a port, because it has to build with nothing but a
cross compiler and link statically into a stock image.

## Build

```
make test    # host unit tests
make host    # daemon and CLI for this machine
make bmc     # static armhf binaries for the BMC (CROSS=arm-linux-gnueabihf-)
```

## Run

Against the Renode segment from the workstation:

```
./build/cnuas-rackmond --bus tcp:127.0.0.1:3485 --once
```

On the BMC, over the real UART:

```
cnuas-rackmond --bus /dev/ttyS5 --timeout 2000 --interval 5 &
cnuas-rackmon status
```

`--once` prints a single sweep as JSON and exits. Without it the daemon sweeps
every `--interval` seconds and answers `ping`, `sweep` and `status` on the UNIX
socket, one JSON object per line.

`--verbose` traces every frame in both directions, which is the first thing to
reach for when a unit stops answering.

## D-Bus and Redfish

`--dbus` additionally publishes every reading on the BMC's system bus, which is
what makes the shelf visible to the stock OpenBMC tooling:

```
cnuas-rackmond --bus /dev/ttyS5 --timeout 2000 --interval 5 --dbus &

busctl tree xyz.openbmc_project.Cnuas.RackMon
busctl get-property xyz.openbmc_project.Cnuas.RackMon \
    /xyz/openbmc_project/sensors/power/rack_output_power \
    xyz.openbmc_project.Sensor.Value Value
curl -sk -u root:0penBmc \
    https://BMC/redfish/v1/Chassis/chassis/Sensors/power_rack_output_power
```

The daemon owns `xyz.openbmc_project.Cnuas.RackMon` and serves 56 objects under
`/xyz/openbmc_project/sensors`, each implementing `Sensor.Value`,
`State.Decorator.Availability`, `State.Decorator.OperationalStatus` and
`Association.Definitions`, plus the shelf's inventory item at
`/xyz/openbmc_project/inventory/system/chassis`. Values are refreshed on every
sweep and changes are emitted as `PropertiesChanged`.

The bus code is written directly against the D-Bus wire protocol in
[`src/dbus.c`](src/dbus.c) rather than against `sd-bus`. The image carries no
`ExternalSensor` in `dbus-sensors` to drive, `busctl` cannot own a well-known
name, and cross-linking `libsystemd` would mean giving up the static link that
lets these binaries drop into an unmodified image. The marshaller is covered by
[`test/test_dbus.c`](test/test_dbus.c), which matters more than usual: the bus
daemon disconnects a sender that emits a malformed message and gives no
diagnostic for it.

Two things here are easy to get wrong.

The object mapper learns interface *names* from introspection but learns
property *values* only from `GetManagedObjects` on a manager it already knows
about, or from `InterfacesAdded`. A daemon that simply answers when asked is
indexed but never has its associations built, so the sensors appear under
`busctl` and are absent from Redfish. Every object is therefore announced with
`InterfacesAdded` at startup, and `cnuas_sensors_announce()` can repeat that if
the mapper restarts.

The mapper also refuses to build an association whose endpoint is not itself on
the bus; it parks it as pending instead. The sensors associate to the chassis,
so on a stock image, where nothing else publishes one, the association stays
pending forever and `/redfish/v1/Chassis` comes back empty. The RMC is the shelf
manager and so is the right owner of that inventory item; it publishes it, and
announces it before the sensors so the association resolves on the first pass.

## The bus

UART6 (`/dev/ttyS5` on the AST2600) is the RS-485 segment. Under emulation it is
a QEMU chardev wired to the TCP leg of the Renode segment; on hardware it is the
transceiver on the rack manager.

Two things about that port are worth knowing before debugging it.

A stock OpenBMC image starts `obmc-console-server` on every tty it probes,
including this one. A console server holds the port open and reads from it, so
it consumes the satellites' replies before the daemon sees them. The symptom is
a bus that answers the first request and then goes quiet, which looks exactly
like dead hardware. `systemd/cnuas-rackmond.service` declares
`Conflicts=obmc-console@ttyS5.service` for this reason; when running by hand,
stop that unit first.

Closing and reopening the port between writing a request and reading the reply
discards whatever arrived in between. Shell-level tests have to open the reader
first and keep it open.

## Framing

The master enforces Modbus inter-frame silence: a gap before each request, a
longer gap before a retry, and a line-turnaround delay after transmitting.
Requests are retried up to three times before a unit is declared absent.

Serial reads use kernel character timing (`VMIN=0`, `VTIME=1`) rather than
per-byte polling, bounded by an absolute deadline, because a reply can be split
across reads and polling per byte pegged the emulated BMC.
