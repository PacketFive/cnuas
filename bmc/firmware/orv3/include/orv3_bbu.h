/* Cnuas ORV3 battery backup unit model.
 *
 * Presents the rackmon ORV3_BBU register map over Modbus RTU on the same
 * RS-485 segment as the PSUs, at unit addresses 0x40-0x7F. The model carries a
 * charge/discharge state machine so that an AC loss injected on the PSUs makes
 * the BBU take over, deplete, and recharge, which is the behaviour the rack
 * management lesson is built around.
 *
 * Portable C99.
 */

#ifndef CNUAS_ORV3_BBU_H
#define CNUAS_ORV3_BBU_H

#include "orv3_modbus.h"
#include "orv3_regmap.h"
#include "orv3_regmap_bbu.h"

/* ORV3 BBU packs are 11 series cells in the rackmon map. */
#define ORV3_BBU_CELL_COUNT 11u

/* BBU_Mode bit positions, from the vendored register map. */
#define ORV3_BBU_MODE_CHARGING 0u
#define ORV3_BBU_MODE_DISCHARGE 1u
#define ORV3_BBU_MODE_CELL_BALANCING 2u
#define ORV3_BBU_MODE_SOH_TEST 3u

typedef enum {
    ORV3_BBU_IDLE = 0,
    ORV3_BBU_CHARGING,
    ORV3_BBU_DISCHARGING,
    ORV3_BBU_SOH_TEST
} orv3_bbu_state_t;

typedef struct {
    uint16_t regs[ORV3_BBU_REG_SPAN];
    orv3_modbus_slave_t slave;

    /* Plant model. */
    orv3_bbu_state_t state;
    double soc;                /* State of charge, 0.0 to 1.0. */
    double full_capacity_ah;
    double load_current;       /* Discharge current demanded by the shelf. */
    double charge_current;     /* Charge current when recharging. */
    double cell_temp_c;
    double discharge_elapsed_s;
    bool mains_present;        /* Drives the automatic hand-over. */
} orv3_bbu_t;

/* Initialise a BBU at the given RS-485 unit address. Returns false if the
 * address is outside the ORV3 BBU range. */
bool orv3_bbu_init(orv3_bbu_t *bbu, uint8_t unit_address);

/* Compute the ORV3 unit address for a BBU slot.
 *
 * The ORV3 address byte is [T1 T0][R2 R1 R0][D2 D1 D0] with T=01 selecting a
 * BBU, so the address is 0x40 | (rack << 3) | slot.
 */
uint8_t orv3_bbu_address(uint8_t rack, uint8_t slot);

/* Advance the state machine and refresh telemetry registers. */
void orv3_bbu_tick(orv3_bbu_t *bbu, double dt_seconds);

/* Report state of charge as a percentage, as the master would read it. */
uint16_t orv3_bbu_soc_percent(const orv3_bbu_t *bbu);

#endif /* CNUAS_ORV3_BBU_H */
