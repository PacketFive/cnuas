/* Shared register-descriptor types for the Cnuas ORV3 device models.
 *
 * The per-device tables in orv3_regmap_psu.h and orv3_regmap_bbu.h are
 * generated from the vendored Meta rackmon register maps; this header defines
 * the types those tables instantiate and the value-conversion helpers that
 * translate between engineering units and the on-the-wire Modbus encoding.
 *
 * Portable C99. No MCU or host dependencies beyond the C standard library.
 */

#ifndef CNUAS_ORV3_REGMAP_H
#define CNUAS_ORV3_REGMAP_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef enum {
    ORV3_FMT_STRING = 0,
    ORV3_FMT_INTEGER,
    ORV3_FMT_FLOAT,
    ORV3_FMT_FLAGS
} orv3_reg_format_t;

/* One entry of a rackmon register map.
 *
 * begin/length are in 16-bit Modbus holding-register units. For ORV3_FMT_FLOAT
 * the engineering value is
 *
 *     value = (raw / 2^precision) * scale + shift
 *
 * which covers both the PSU Q-format registers (scale 1, shift 0, precision
 * non-zero) and the BBU decikelvin temperatures (precision 0, scale 0.1,
 * shift -273.15).
 */
typedef struct {
    uint16_t begin;
    uint16_t length;
    orv3_reg_format_t format;
    uint8_t precision;
    double scale;
    double shift;
    bool is_signed;
    const char *name;
} orv3_reg_desc_t;

/* Encode an engineering value into its raw 16-bit register representation. */
uint16_t orv3_encode_value(const orv3_reg_desc_t *desc, double value);

/* Decode a raw 16-bit register into engineering units. */
double orv3_decode_value(const orv3_reg_desc_t *desc, uint16_t raw);

/* Look up a descriptor by its starting offset, or NULL if unmapped. */
const orv3_reg_desc_t *orv3_find_reg(const orv3_reg_desc_t *table, size_t count,
                                     uint16_t begin);

/* Write an ASCII string into a register range, big-endian two chars per word,
 * space padded, as the ORV3 FRU string registers are encoded.
 */
void orv3_store_string(uint16_t *regs, uint16_t begin, uint16_t length,
                       const char *text);

#endif /* CNUAS_ORV3_REGMAP_H */
