/* Register value conversion helpers. See include/orv3_regmap.h. */

#include "orv3_regmap.h"

#include <math.h>
#include <string.h>

static double scale_divisor(const orv3_reg_desc_t *desc)
{
    /* precision is a count of fractional bits, so the divisor is 2^precision. */
    return (double)((uint32_t)1u << desc->precision);
}

double orv3_decode_value(const orv3_reg_desc_t *desc, uint16_t raw)
{
    if (desc == NULL) {
        return 0.0;
    }

    double base;

    if (desc->is_signed) {
        base = (double)(int16_t)raw;
    } else {
        base = (double)raw;
    }

    if (desc->format != ORV3_FMT_FLOAT) {
        return base;
    }

    return (base / scale_divisor(desc)) * desc->scale + desc->shift;
}

uint16_t orv3_encode_value(const orv3_reg_desc_t *desc, double value)
{
    if (desc == NULL) {
        return 0u;
    }

    double raw = value;

    if (desc->format == ORV3_FMT_FLOAT) {
        const double scale = (desc->scale == 0.0) ? 1.0 : desc->scale;

        raw = ((value - desc->shift) / scale) * scale_divisor(desc);
    }

    /* Round to nearest, then clamp into the representable range rather than
     * letting an out-of-range telemetry value wrap into a nonsense reading. */
    raw = (raw < 0.0) ? -floor(-raw + 0.5) : floor(raw + 0.5);

    if (desc->is_signed) {
        if (raw > 32767.0) {
            raw = 32767.0;
        }
        if (raw < -32768.0) {
            raw = -32768.0;
        }
        return (uint16_t)(int16_t)raw;
    }

    if (raw > 65535.0) {
        raw = 65535.0;
    }
    if (raw < 0.0) {
        raw = 0.0;
    }
    return (uint16_t)raw;
}

const orv3_reg_desc_t *orv3_find_reg(const orv3_reg_desc_t *table, size_t count,
                                     uint16_t begin)
{
    if (table == NULL) {
        return NULL;
    }
    for (size_t i = 0; i < count; i++) {
        if (table[i].begin == begin) {
            return &table[i];
        }
    }
    return NULL;
}

void orv3_store_string(uint16_t *regs, uint16_t begin, uint16_t length,
                       const char *text)
{
    if (regs == NULL || text == NULL) {
        return;
    }

    const size_t text_len = strlen(text);

    for (uint16_t i = 0; i < length; i++) {
        const size_t hi_idx = (size_t)i * 2u;
        const size_t lo_idx = hi_idx + 1u;
        const uint8_t hi = (hi_idx < text_len) ? (uint8_t)text[hi_idx] : (uint8_t)' ';
        const uint8_t lo = (lo_idx < text_len) ? (uint8_t)text[lo_idx] : (uint8_t)' ';

        regs[begin + i] = (uint16_t)(((uint16_t)hi << 8) | (uint16_t)lo);
    }
}
