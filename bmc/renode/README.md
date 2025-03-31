# Cnuas Renode satellites

Renode platforms and scripts for the sideband microcontrollers in the Cnuas
virtual OCP rack. These are the small MCUs the BMC and RMC talk to over I2C,
PMBus, RS-485, and GPIO. QEMU `ast2600` runs the BMC itself; Renode runs the
devices hanging off its sideband buses, where a small MCU plus a real bus plus
deterministic timing is the right tool.

## Satellites

| Platform | Models | Bus to BMC or RMC |
|---|---|---|
| `cnuas-bms.repl` | Battery Management System on the BBU | RS-485 / Modbus |
| `cnuas-psu.repl` | Power supply controller | PMBus over I2C |
| `cnuas-fan.repl` | Fan and thermal controller | I2C |
| `cnuas-optics.repl` | QSFP-DD optical module (CMIS) | I2C two-wire (superseded, see below) |
| `cnuas-seq.repl` | Power sequencer, hot-swap, circuit breaker | I2C and GPIO |
| `cnuas-frontpanel.repl` | Front-panel and debug-card MCU with real firmware | UART |

`scripts/cnuas-satellites.resc` starts one machine per satellite and bridges
each external bus to a TCP socket the OpenBMC image connects to.

## Scope

The power shelf and front-panel platforms run real Cortex-M firmware. The fan,
sequencer and PMBus platform files remain structural descriptions because QEMU
cannot bridge its emulated I2C controllers to an external Renode target. Run
the front panel on its own with:

```sh
make -C bmc/firmware/frontpanel firmware
renode bmc/renode/scripts/cnuas-frontpanel.resc
```

## How the bus bridge works

RS-485 is electrically multi-drop but is UART plus Modbus at the protocol
level. Renode exposes the satellite UART as a TCP server, and the OpenBMC RMC
running on QEMU connects to it:

```sh
# RMC side (QEMU ast2600)
qemu-system-arm -M ast2600-evb ... -serial tcp:127.0.0.1:3480
```

The RMC firmware then polls the BMS over what it sees as an RS-485 line, and
real BMS firmware answers from Renode.

I2C does not bridge this way. QEMU has no I2C-over-TCP transport the way it has
a serial chardev, so there is nothing for a Renode I2C satellite to connect to.
An I2C target has to be a QEMU device on the emulated bus instead. The optical
modules were the first case where this mattered, and they are now modelled in
QEMU as `hw/i2c/cmis_module.c` (`-device cmis-module`), driven by
`bmc/scripts/run-tor.sh` and readable from the switch BMC with stock
`i2c-tools`. `cnuas-optics.repl` is kept only as a description of the module's
internals; it is not what runs. The same applies to the PMBus, sequencer and fan satellites: their bus is I2C,
so they belong in QEMU, and only the RS-485 and UART satellites are a fit for
the Renode bridge. The front-panel target uses that UART path and implements a
CRC-protected command protocol for LEDs, live button state and edge-latched
button events; see `bmc/firmware/frontpanel/README.md`.

## Research and optional items

The fan-to-temperature relationship in `cnuas-fan.repl` is a placeholder rather
than a physically grounded thermal model. A thermal and airflow model, and a
DC-SCM root of trust and SPDM attestation bench, are carried in the
[Cnuas Roadmap](../../docs/Cnuas_Roadmap.md). Neither is required for the core
management plane.
