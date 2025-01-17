/* Cnuas ORV3 satellite firmware entry point.
 *
 * One image serves every node on the power shelf. At boot it reads the strap
 * block to learn whether it is a PSU or a BBU and which RS-485 unit address it
 * owns, then services Modbus RTU requests from the RMC forever.
 *
 * The RS-485 segment is half duplex and every node hears every frame, so the
 * Modbus core is responsible for staying silent unless the frame is addressed
 * to this unit. See src/orv3_modbus.c.
 */

#include "board.h"
#include "uart.h"

#include "orv3_bbu.h"
#include "orv3_modbus.h"
#include "orv3_psu.h"

/* SysTick, used for the inter-frame idle gap and the plant model clock. */
#define SYSTICK_CTRL (*(volatile uint32_t *)0xE000E010u)
#define SYSTICK_LOAD (*(volatile uint32_t *)0xE000E014u)
#define SYSTICK_VAL (*(volatile uint32_t *)0xE000E018u)

#define SYSTICK_ENABLE 0x01u
#define SYSTICK_CLKSOURCE 0x04u
#define SYSTICK_COUNTFLAG 0x10000u

/* Reload chosen so one tick is roughly a millisecond at the platform clock. */
#define SYSTICK_RELOAD 24000u

/* Modbus RTU requires 3.5 character times of silence to delimit a frame. At
 * 19200 baud that is about 2 ms, so three ticks delimits a frame whose length
 * the assembler cannot derive. */
#define IDLE_TICKS_TO_RESET 3u

/* A frame whose length is already known is a different case. On real copper the
 * remaining bytes follow within microseconds, but this firmware also runs under
 * emulation, where the wire is a TCP socket and the host scheduler can stall a
 * frame mid flight for tens of milliseconds. Applying the 3 ms gap there would
 * split one request into two fragments, the first discarded and the second
 * parsed from the wrong offset. So a partial frame of known length is held for
 * much longer before it is abandoned, and it is dropped rather than dispatched
 * because a short frame of known length is by definition truncated. */
#define PARTIAL_FRAME_TICKS_TO_DROP 20000u

/* Plant model update period. */
#define PLANT_TICK_MS 100u

/* Statically allocated: the firmware performs no dynamic allocation. */
static orv3_psu_t psu;
static orv3_bbu_t bbu;
static orv3_modbus_slave_t *slave;

static uint8_t rx_buf[ORV3_MODBUS_MAX_FRAME];
static uint8_t tx_buf[ORV3_MODBUS_MAX_FRAME];
static uint32_t rx_len;

static void systick_init(void)
{
    SYSTICK_LOAD = SYSTICK_RELOAD - 1u;
    SYSTICK_VAL = 0u;
    SYSTICK_CTRL = SYSTICK_CLKSOURCE | SYSTICK_ENABLE;
}

/* Returns the number of whole ticks elapsed since the previous call. */
static uint32_t systick_elapsed(void)
{
    return (SYSTICK_CTRL & SYSTICK_COUNTFLAG) ? 1u : 0u;
}

/* True for the function codes this firmware answers. */
static bool supported_function(uint8_t fc)
{
    return fc == ORV3_MB_FC_READ_HOLDING || fc == ORV3_MB_FC_WRITE_SINGLE ||
           fc == ORV3_MB_FC_WRITE_MULTIPLE || fc == ORV3_MB_FC_READ_FILE_RECORD;
}

/* Total length of a Modbus RTU request once enough of it has arrived to tell.
 * Returns 0 while the length is still unknown. */
static uint32_t expected_frame_len(const uint8_t *buf, uint32_t len)
{
    if (len < 2u) {
        return 0u;
    }

    switch (buf[1]) {
    case ORV3_MB_FC_READ_HOLDING:
    case ORV3_MB_FC_WRITE_SINGLE:
        return 8u;
    case ORV3_MB_FC_WRITE_MULTIPLE:
        /* addr, fc, start(2), count(2), bytecount, payload, crc(2). */
        return (len < 7u) ? 0u : 9u + (uint32_t)buf[6];
    case ORV3_MB_FC_READ_FILE_RECORD:
        /* addr, fc, bytecount, payload, crc(2). */
        return (len < 3u) ? 0u : 5u + (uint32_t)buf[2];
    default:
        /* Unknown function: length cannot be derived, so fall back to the idle
         * gap. Returning 0 keeps the assembler buffering until then. */
        return 0u;
    }
}

/* A frame is only accepted when its CRC checks out. Timing alone cannot be
 * trusted here: every node hears every reply on the segment, so a payload byte
 * that happens to equal this unit's address can start a bogus frame that then
 * swallows the front of a real request. Validating before dispatch, and
 * realigning when validation fails, makes the assembler self synchronising and
 * independent of how the transport happens to chop the bytes up. */
static bool frame_is_valid(uint32_t len)
{
    if (len < 4u) {
        return false;
    }

    const uint16_t crc = orv3_modbus_crc16(rx_buf, len - 2u);

    return rx_buf[len - 2u] == (uint8_t)(crc & 0xFFu) &&
           rx_buf[len - 1u] == (uint8_t)((crc >> 8) & 0xFFu);
}

/* Drops the leading byte of a buffer that failed validation and realigns on the
 * next byte that could plausibly start a frame for this unit. */
static void resync(void)
{
    uint32_t start = 1u;

    while (start < rx_len) {
        if (rx_buf[start] == slave->unit_address &&
            (start + 1u >= rx_len || supported_function(rx_buf[start + 1u]))) {
            break;
        }
        start++;
    }

    if (start >= rx_len) {
        rx_len = 0u;
        return;
    }

    for (uint32_t i = 0u; i + start < rx_len; i++) {
        rx_buf[i] = rx_buf[i + start];
    }

    rx_len -= start;
}

static void dispatch(uint32_t len)
{
    const uint32_t resp_len = (uint32_t)orv3_modbus_handle_frame(
        slave, rx_buf, len, tx_buf, sizeof(tx_buf));

    if (resp_len > 0u) {
        uart_write(tx_buf, resp_len);
    }
}

int main(void)
{
    const orv3_straps_t *straps = orv3_straps();
    uint8_t unit_address = 0xC0u;
    uint32_t device_type = ORV3_DEVICE_PSU;
    uint32_t slot = 0u;

    if (straps->magic == ORV3_STRAP_MAGIC) {
        device_type = straps->device_type;
        unit_address = (uint8_t)straps->unit_address;
        slot = straps->slot;
    }

    if (device_type == ORV3_DEVICE_BBU) {
        if (!orv3_bbu_init(&bbu, unit_address)) {
            /* A strap outside the ORV3 BBU range is a wiring fault; park so it
             * is visibly dead on the bus rather than answering wrongly. */
            for (;;) {
            }
        }
        slave = &bbu.slave;
    } else {
        if (!orv3_psu_init(&psu, unit_address, (uint8_t)slot)) {
            for (;;) {
            }
        }
        slave = &psu.slave;
    }

    uart_init();
    systick_init();

    uint32_t idle_ticks = 0u;
    uint32_t plant_ticks = 0u;

    for (;;) {
        uint8_t byte;
        bool got_byte = false;

        while (uart_getc(&byte)) {
            got_byte = true;
            idle_ticks = 0u;

            /* Multidrop means every byte on the wire arrives here, including
             * the replies other units send to the master. Those replies are
             * whole frames addressed to somebody else, and left in the buffer
             * they would swallow the front of the next request meant for us.
             * A slave that ignores anything not beginning with its own address
             * never accumulates them in the first place. */
            if (rx_len == 0u && byte != slave->unit_address) {
                continue;
            }

            /* A byte equal to our address can also occur inside somebody
             * else's payload. Requiring a function code we implement in the
             * second position discards almost all of those before they can
             * consume the bytes of a real request. */
            if (rx_len == 1u && !supported_function(byte)) {
                rx_len = 0u;
                continue;
            }

            if (rx_len < sizeof(rx_buf)) {
                rx_buf[rx_len++] = byte;
            } else {
                /* Overlong burst: drop it and wait for the next idle gap. */
                rx_len = 0u;
            }

            while (rx_len > 0u) {
                const uint32_t expected = expected_frame_len(rx_buf, rx_len);

                if (expected == 0u || rx_len < expected) {
                    break;
                }

                if (frame_is_valid(expected)) {
                    dispatch(expected);
                    rx_len = 0u;
                    break;
                }

                resync();
            }
        }

        const uint32_t ticks = systick_elapsed();

        if (ticks > 0u) {
            plant_ticks += ticks;

            if (!got_byte && rx_len > 0u) {
                idle_ticks += ticks;

                const uint32_t pending = expected_frame_len(rx_buf, rx_len);

                /* Only a buffer that is already long enough to be a whole frame
                 * of underivable length is delimited by the short gap. Anything
                 * shorter, and anything still waiting on a known byte count, is
                 * an incomplete frame that the gap must not tear apart. */
                const bool delimited = (pending == 0u && rx_len >= 4u);
                const uint32_t limit = delimited ? IDLE_TICKS_TO_RESET
                                                 : PARTIAL_FRAME_TICKS_TO_DROP;

                if (idle_ticks >= limit) {
                    if (delimited && frame_is_valid(rx_len)) {
                        dispatch(rx_len);
                    }
                    rx_len = 0u;
                    idle_ticks = 0u;
                }
            }

            if (plant_ticks >= PLANT_TICK_MS) {
                const double dt = (double)plant_ticks / 1000.0;

                /* The rack load is an input, re-read every tick so it can move
                 * while the shelf runs. Six PSUs share the busbar, so each one
                 * carries its share of what the sleds pull. */
                const double load_a = (double)orv3_load_milliamps() / 1000.0;

                if (device_type == ORV3_DEVICE_BBU) {
                    bbu.load_current = load_a;
                    orv3_bbu_tick(&bbu, dt);
                } else {
                    psu.load_current = load_a;
                    orv3_psu_tick(&psu, dt);
                }
                plant_ticks = 0u;
            }
        }
    }
}
