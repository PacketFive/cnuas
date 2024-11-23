<!-- SPDX-License-Identifier: Apache-2.0 -->
# Cnuas front-panel satellite firmware

Bare-metal Cortex-M0 firmware for the UART-connected front-panel and debug-card
controller. It owns the power, identify and fault LEDs; samples the power,
identify and service buttons; and reports edge-latched button events to the
BMC. A simulation-only command injects button transitions without replacing
the firmware with a scripted responder.

Build and test it with:

```sh
make -C bmc/firmware/frontpanel test
make -C bmc/firmware/frontpanel firmware
```

The UART protocol uses CRC-8 protected binary frames:

```
A5 01 sequence command payload-length payload... crc8
```

The CRC covers every byte after `A5` except the CRC byte. Responses set bit 7
of the command and put a status byte first in the payload. Commands are:

| Code | Command | Request payload | Successful response payload |
|---|---|---|---|
| `01` | Ping | none | status, protocol version, LED mask, button mask |
| `02` | Get status | none | status, LEDs, live buttons, latched presses |
| `03` | Set LEDs | update mask, values | status, resulting LEDs |
| `04` | Inject button | button mask, pressed (0 or 1) | status, live buttons |

`Get status` clears the latched press bits after returning them. Holding a
button does not generate repeated events. `Inject button` exists for the
virtual platform; a physical target would update the same state from GPIO
sampling instead.

Run the firmware in Renode with:

```sh
renode bmc/renode/scripts/cnuas-frontpanel.resc
```

The front-panel UART listens on TCP port 3481 for a BMC serial chardev or a
protocol exerciser.
