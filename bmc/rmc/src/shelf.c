/* Sweeping an ORV3 power shelf and turning it into engineering units.
 *
 * The register numbers here are the ones the Cnuas ORV3 firmware implements,
 * which are in turn taken from the Meta rackmon register maps vendored under
 * bmc/firmware/orv3/regmaps. Each device is read in as few spans as the layout
 * allows so that the values inside one span were sampled at one instant.
 */

#include "cnuas_rmc.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

/* PSU registers. */
#define PSU_MODEL_BEGIN 8u
#define PSU_MODEL_WORDS 8u
#define PSU_THERMAL_BEGIN 67u
#define PSU_THERMAL_WORDS 3u  /* fan0 at 67, inlet at 69. */
#define PSU_POWER_BEGIN 79u
#define PSU_POWER_WORDS 10u   /* volts 79, amps 80, out 82, in 87, ac 88. */

/* BBU registers. */
#define BBU_MODEL_BEGIN 8u
#define BBU_MODEL_WORDS 8u
#define BBU_BLOCK_BEGIN 122u
#define BBU_BLOCK_WORDS 7u    /* cell temp 122, charge 126, volts 128. */

void cnuas_rmc_decode_string(const uint16_t *words, size_t count, char *out,
                             size_t cap)
{
    size_t written = 0u;

    for (size_t i = 0u; i < count && written + 2u < cap; i++) {
        out[written++] = (char)(words[i] >> 8);
        out[written++] = (char)(words[i] & 0xFFu);
    }

    while (written > 0u && (out[written - 1u] == ' ' || out[written - 1u] == '\0')) {
        written--;
    }

    out[written] = '\0';
}

double cnuas_rmc_decode_value(uint16_t raw, uint8_t precision, double scale,
                              double shift, bool is_signed)
{
    double value;

    if (is_signed && (raw & 0x8000u) != 0u) {
        value = (double)((int32_t)raw - 0x10000);
    } else {
        value = (double)raw;
    }

    value /= (double)(1u << precision);

    return value * scale + shift;
}

void cnuas_rmc_read_psu(cnuas_bus_t *bus, unsigned slot, int timeout_ms,
                        cnuas_psu_reading_t *reading)
{
    memset(reading, 0, sizeof(*reading));
    reading->slot = slot;
    reading->unit = (uint8_t)(CNUAS_RMC_PSU_BASE + slot);

    uint16_t words[16];

    if (!cnuas_rmc_read_block(bus, reading->unit, PSU_MODEL_BEGIN,
                              PSU_MODEL_WORDS, words, timeout_ms)) {
        return;
    }

    cnuas_rmc_decode_string(words, PSU_MODEL_WORDS, reading->model,
                            sizeof(reading->model));

    if (!cnuas_rmc_read_block(bus, reading->unit, PSU_POWER_BEGIN,
                              PSU_POWER_WORDS, words, timeout_ms)) {
        return;
    }

    reading->volts = cnuas_rmc_decode_value(words[0], 10u, 1.0, 0.0, false);
    reading->amps = cnuas_rmc_decode_value(words[1], 6u, 1.0, 0.0, false);
    reading->output_watts = cnuas_rmc_decode_value(words[3], 3u, 1.0, 0.0, false);
    reading->input_watts = cnuas_rmc_decode_value(words[8], 3u, 1.0, 0.0, false);
    reading->input_volts_ac = cnuas_rmc_decode_value(words[9], 6u, 1.0, 0.0, false);

    if (!cnuas_rmc_read_block(bus, reading->unit, PSU_THERMAL_BEGIN,
                              PSU_THERMAL_WORDS, words, timeout_ms)) {
        return;
    }

    reading->fan_rpm = words[0];
    reading->inlet_c = cnuas_rmc_decode_value(words[2], 7u, 1.0, 0.0, true);

    reading->present = true;
}

void cnuas_rmc_read_bbu(cnuas_bus_t *bus, unsigned slot, int timeout_ms,
                        cnuas_bbu_reading_t *reading)
{
    memset(reading, 0, sizeof(*reading));
    reading->slot = slot;
    reading->unit = (uint8_t)(CNUAS_RMC_BBU_BASE + slot);

    uint16_t words[16];

    if (!cnuas_rmc_read_block(bus, reading->unit, BBU_MODEL_BEGIN,
                              BBU_MODEL_WORDS, words, timeout_ms)) {
        return;
    }

    cnuas_rmc_decode_string(words, BBU_MODEL_WORDS, reading->model,
                            sizeof(reading->model));

    if (!cnuas_rmc_read_block(bus, reading->unit, BBU_BLOCK_BEGIN,
                              BBU_BLOCK_WORDS, words, timeout_ms)) {
        return;
    }

    reading->cell_c = cnuas_rmc_decode_value(words[0], 0u, 0.1, -273.15, false);
    reading->state_of_charge = (double)words[4];
    reading->volts = cnuas_rmc_decode_value(words[6], 0u, 0.001, 0.0, false);

    reading->present = true;
}

void cnuas_rmc_sweep(cnuas_bus_t *bus, int timeout_ms,
                     cnuas_shelf_reading_t *shelf)
{
    const unsigned sweeps = shelf->sweeps;
    const unsigned timeouts = shelf->timeouts;

    memset(shelf, 0, sizeof(*shelf));
    shelf->sweeps = sweeps + 1u;
    shelf->timeouts = timeouts;

    for (unsigned slot = 0u; slot < CNUAS_RMC_SHELF_SLOTS; slot++) {
        cnuas_rmc_read_psu(bus, slot, timeout_ms, &shelf->psu[slot]);

        if (shelf->psu[slot].present) {
            shelf->psu_present++;
            shelf->total_output_watts += shelf->psu[slot].output_watts;
            shelf->total_input_watts += shelf->psu[slot].input_watts;
        } else {
            shelf->timeouts++;
        }
    }

    for (unsigned slot = 0u; slot < CNUAS_RMC_SHELF_SLOTS; slot++) {
        cnuas_rmc_read_bbu(bus, slot, timeout_ms, &shelf->bbu[slot]);

        if (shelf->bbu[slot].present) {
            shelf->bbu_present++;
        } else {
            shelf->timeouts++;
        }
    }

    if (shelf->total_input_watts > 0.0) {
        shelf->efficiency =
            100.0 * shelf->total_output_watts / shelf->total_input_watts;
    }

    shelf->swept_at = (long)time(NULL);
}

/* Appends to a bounded buffer, tracking overflow in one place. */
typedef struct {
    char *out;
    size_t cap;
    size_t len;
    bool overflowed;
} json_writer_t;

static void emit(json_writer_t *w, const char *fmt, ...)
{
    if (w->overflowed) {
        return;
    }

    va_list args;

    va_start(args, fmt);
    const int wrote = vsnprintf(w->out + w->len, w->cap - w->len, fmt, args);
    va_end(args);

    if (wrote < 0 || (size_t)wrote >= w->cap - w->len) {
        w->overflowed = true;
        return;
    }

    w->len += (size_t)wrote;
}

size_t cnuas_rmc_to_json(const cnuas_shelf_reading_t *shelf, char *out,
                         size_t cap)
{
    json_writer_t w = {.out = out, .cap = cap, .len = 0u, .overflowed = false};

    emit(&w,
         "{\"sweptAt\":%ld,\"sweeps\":%u,\"timeouts\":%u,"
         "\"psuPresent\":%u,\"bbuPresent\":%u,"
         "\"outputWatts\":%.3f,\"inputWatts\":%.3f,\"efficiencyPercent\":%.2f,"
         "\"psus\":[",
         shelf->swept_at, shelf->sweeps, shelf->timeouts, shelf->psu_present,
         shelf->bbu_present, shelf->total_output_watts,
         shelf->total_input_watts, shelf->efficiency);

    for (unsigned i = 0u; i < CNUAS_RMC_SHELF_SLOTS; i++) {
        const cnuas_psu_reading_t *p = &shelf->psu[i];

        emit(&w,
             "%s{\"slot\":%u,\"unit\":%u,\"present\":%s,\"model\":\"%s\","
             "\"voltsDc\":%.3f,\"amps\":%.3f,\"outputWatts\":%.3f,"
             "\"inputWatts\":%.3f,\"inputVoltsAc\":%.3f,\"inletC\":%.2f,"
             "\"fanRpm\":%u}",
             i == 0u ? "" : ",", p->slot, p->unit, p->present ? "true" : "false",
             p->model, p->volts, p->amps, p->output_watts, p->input_watts,
             p->input_volts_ac, p->inlet_c, p->fan_rpm);
    }

    emit(&w, "],\"bbus\":[");

    for (unsigned i = 0u; i < CNUAS_RMC_SHELF_SLOTS; i++) {
        const cnuas_bbu_reading_t *b = &shelf->bbu[i];

        emit(&w,
             "%s{\"slot\":%u,\"unit\":%u,\"present\":%s,\"model\":\"%s\","
             "\"voltsDc\":%.3f,\"cellC\":%.2f,\"stateOfChargePercent\":%.1f}",
             i == 0u ? "" : ",", b->slot, b->unit, b->present ? "true" : "false",
             b->model, b->volts, b->cell_c, b->state_of_charge);
    }

    emit(&w, "]}\n");

    return w.overflowed ? 0u : w.len;
}
