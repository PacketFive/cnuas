/* Modbus RTU master framing.
 *
 * The same wire format the ORV3 satellites implement on their side, and the
 * same CRC. Kept free of I/O so the framing can be tested on the host.
 */

#include "cnuas_rmc.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

bool cnuas_rmc_verbose = false;

static void trace(const char *what, const uint8_t *data, size_t len)
{
    if (!cnuas_rmc_verbose) {
        return;
    }

    fprintf(stderr, "%s", what);

    for (size_t i = 0u; i < len; i++) {
        fprintf(stderr, " %02x", data[i]);
    }

    fprintf(stderr, "\n");
}

static void idle_gap(int ms)
{
    const struct timespec gap = {.tv_sec = ms / 1000,
                                 .tv_nsec = (long)(ms % 1000) * 1000000L};

    (void)nanosleep(&gap, NULL);
}

uint16_t cnuas_rmc_crc16(const uint8_t *data, size_t len)
{
    uint16_t crc = 0xFFFFu;

    for (size_t i = 0u; i < len; i++) {
        crc ^= data[i];

        for (unsigned bit = 0u; bit < 8u; bit++) {
            crc = (crc & 1u) ? (uint16_t)((crc >> 1) ^ 0xA001u)
                             : (uint16_t)(crc >> 1);
        }
    }

    return crc;
}

size_t cnuas_rmc_build_read(uint8_t *out, uint8_t unit, uint16_t start,
                            uint16_t count)
{
    out[0] = unit;
    out[1] = 0x03u;
    out[2] = (uint8_t)(start >> 8);
    out[3] = (uint8_t)(start & 0xFFu);
    out[4] = (uint8_t)(count >> 8);
    out[5] = (uint8_t)(count & 0xFFu);

    const uint16_t crc = cnuas_rmc_crc16(out, 6u);

    /* Modbus sends the CRC low byte first, unlike every other field. */
    out[6] = (uint8_t)(crc & 0xFFu);
    out[7] = (uint8_t)(crc >> 8);

    return 8u;
}

bool cnuas_rmc_parse_read(const uint8_t *frame, size_t len, uint8_t unit,
                          uint16_t count, uint16_t *words)
{
    const size_t expected = 5u + (size_t)count * 2u;

    if (len != expected) {
        return false;
    }

    if (frame[0] != unit || frame[1] != 0x03u) {
        return false;
    }

    if (frame[2] != (uint8_t)(count * 2u)) {
        return false;
    }

    const uint16_t crc = cnuas_rmc_crc16(frame, len - 2u);

    if (frame[len - 2u] != (uint8_t)(crc & 0xFFu) ||
        frame[len - 1u] != (uint8_t)(crc >> 8)) {
        return false;
    }

    for (uint16_t i = 0u; i < count; i++) {
        words[i] = (uint16_t)((frame[3u + i * 2u] << 8) | frame[4u + i * 2u]);
    }

    return true;
}

bool cnuas_rmc_read_block(cnuas_bus_t *bus, uint8_t unit, uint16_t start,
                          uint16_t count, uint16_t *words, int timeout_ms)
{
    uint8_t request[8];
    uint8_t response[261];

    const size_t expected = 5u + (size_t)count * 2u;

    if (count == 0u || expected > sizeof(response)) {
        return false;
    }

    const size_t request_len = cnuas_rmc_build_read(request, unit, start, count);

    /* A shared wire loses a transaction now and then, and a Modbus master is
     * expected to retry rather than report the device gone. Two extra attempts
     * is what Meta's rackmon uses, and it is enough to tell a slot that is
     * empty from one that merely stuttered. */
    for (unsigned attempt = 0u; attempt < 3u; attempt++) {
        /* Modbus RTU delimits frames with silence, so a master may not start a
         * request the instant the previous reply ends. Three and a half
         * character times at 19200 baud is about 2 ms; five is comfortably
         * clear of that and still lets a twelve device sweep finish quickly.
         * After a failed attempt the pause is longer, so that a device which
         * answered late has finished talking before the retry goes out. */
        idle_gap(attempt == 0u ? 5 : 50);
        cnuas_bus_drain(bus);

        if (!cnuas_bus_write(bus, request, request_len)) {
            if (cnuas_rmc_verbose) {
                fprintf(stderr, "unit %02x: write failed: %s\n", unit, strerror(errno));
            }

            return false;
        }

        trace("tx", request, request_len);

        /* The reply cannot begin until the request has finished shifting out,
         * which is 4 ms of wire time for an eight byte frame at 19200 baud.
         * Turning the line around before then means listening to our own
         * transmission on a half duplex bus. */
        idle_gap(5);

        const int got = cnuas_bus_read(bus, response, expected, timeout_ms);

        trace("rx", response, got > 0 ? (size_t)got : 0u);

        if (got == (int)expected &&
            cnuas_rmc_parse_read(response, expected, unit, count, words)) {
            return true;
        }

        if (got < 0) {
            return false;
        }
    }

    return false;
}
