/* ORV3 BBU model. See include/orv3_bbu.h. */

#include "orv3_bbu.h"

#include <math.h>
#include <string.h>

/* Design point for a Cnuas BBU: an 11S pack on the 48 V class rail. */
#define ORV3_BBU_DESIGN_CAPACITY_AH 6.0
#define ORV3_BBU_CELL_FULL_MV 4150.0
#define ORV3_BBU_CELL_EMPTY_MV 3000.0

static bool bbu_is_writable(uint16_t addr)
{
    switch (addr) {
    case ORV3_BBU_REG_BBU_MODE:
    case ORV3_BBU_REG_MANUFACTURER_ACCESS:
    case ORV3_BBU_REG_BBU_CLEAR_FAULT:
    case ORV3_BBU_REG_SYSTEM_CONTROL_MODE:
    case ORV3_BBU_REG_FORCED_DISCHARGE_TIME:
    case ORV3_BBU_REG_CONFIGURABLE_BBU_MAXIMUM_DISCHARGE_TIME:
    case ORV3_BBU_REG_LED_OVERRIDE:
    case ORV3_BBU_REG_FAN_SPEED_OVERRIDE:
    case ORV3_BBU_REG_EOL_THRESHOLD_OVERRIDE:
    /* rackmon time-syncs the pack every hour against this register pair. */
    case ORV3_BBU_REG_WALL_CLOCK_TIME:
    case ORV3_BBU_REG_WALL_CLOCK_TIME + 1u:
        return true;
    default:
        return false;
    }
}

static bool bbu_read_reg(orv3_modbus_slave_t *slave, uint16_t addr,
                         uint16_t *out)
{
    const orv3_bbu_t *bbu = (const orv3_bbu_t *)slave->ctx;

    if (addr >= ORV3_BBU_REG_SPAN) {
        return false;
    }
    *out = bbu->regs[addr];
    return true;
}

static void bbu_set_reg_float(orv3_bbu_t *bbu, uint16_t addr, double value)
{
    const orv3_reg_desc_t *desc =
        orv3_find_reg(orv3_bbu_reg_table, ORV3_BBU_REG_COUNT, addr);

    if (desc != NULL && addr < ORV3_BBU_REG_SPAN) {
        bbu->regs[addr] = orv3_encode_value(desc, value);
    }
}

static bool bbu_write_reg(orv3_modbus_slave_t *slave, uint16_t addr,
                          uint16_t value)
{
    orv3_bbu_t *bbu = (orv3_bbu_t *)slave->ctx;

    if (addr >= ORV3_BBU_REG_SPAN || !bbu_is_writable(addr)) {
        return false;
    }

    if (addr == ORV3_BBU_REG_BBU_CLEAR_FAULT && (value & 0x0001u) != 0u) {
        bbu->regs[ORV3_BBU_REG_BBU_STATUS] = 0u;
        bbu->regs[ORV3_BBU_REG_PERMANENT_FAILURES] = 0u;
        /* The clear bit is a command and does not latch. */
        bbu->regs[addr] = 0u;
        return true;
    }

    if (addr == ORV3_BBU_REG_BBU_MODE) {
        /* SoH_Test, bit 3, starts a state-of-health discharge test. */
        if ((value & (1u << ORV3_BBU_MODE_SOH_TEST)) != 0u &&
            bbu->state != ORV3_BBU_DISCHARGING) {
            bbu->state = ORV3_BBU_SOH_TEST;
            bbu->discharge_elapsed_s = 0.0;
            bbu->regs[ORV3_BBU_REG_SOH_COUNT]++;
        }
        /* Preserve the model-owned status bits the master must not forge. */
        const uint16_t master_mask = 0xFF00u | (1u << ORV3_BBU_MODE_SOH_TEST);

        bbu->regs[addr] = (uint16_t)((bbu->regs[addr] & ~master_mask) |
                                     (value & master_mask));
        return true;
    }

    bbu->regs[addr] = value;
    return true;
}

uint8_t orv3_bbu_address(uint8_t rack, uint8_t slot)
{
    return (uint8_t)(0x40u | (uint8_t)((rack & 0x07u) << 3) | (slot & 0x07u));
}

uint16_t orv3_bbu_soc_percent(const orv3_bbu_t *bbu)
{
    if (bbu == NULL) {
        return 0u;
    }
    return (uint16_t)(bbu->soc * 100.0 + 0.5);
}

bool orv3_bbu_init(orv3_bbu_t *bbu, uint8_t unit_address)
{
    if (bbu == NULL) {
        return false;
    }
    if (unit_address < ORV3_BBU_REG_ADDR_MIN ||
        unit_address > ORV3_BBU_REG_ADDR_MAX) {
        return false;
    }

    memset(bbu, 0, sizeof(*bbu));

    bbu->slave.unit_address = unit_address;
    bbu->slave.read_reg = bbu_read_reg;
    bbu->slave.write_reg = bbu_write_reg;
    bbu->slave.ctx = bbu;

    bbu->state = ORV3_BBU_IDLE;
    bbu->soc = 1.0;
    bbu->full_capacity_ah = ORV3_BBU_DESIGN_CAPACITY_AH;
    bbu->cell_temp_c = 25.0;
    bbu->charge_current = 2.0;
    bbu->load_current = 0.0;
    bbu->mains_present = true;

    orv3_store_string(bbu->regs, ORV3_BBU_REG_MANUFACTURE_NAME, 8u, "Cnuas");
    orv3_store_string(bbu->regs, ORV3_BBU_REG_MANUFACTURE_MODEL, 8u,
                      "CNUAS BBU-11S");
    orv3_store_string(bbu->regs, ORV3_BBU_REG_MANUFACTURE_DATE, 8u, "2024-12-20");
    orv3_store_string(bbu->regs, ORV3_BBU_REG_FACEBOOK_PART_NUMBER, 8u,
                      "CNUAS-BBU-ORV3");

    bbu->regs[ORV3_BBU_REG_DESIGN_CAPACITY] =
        (uint16_t)(ORV3_BBU_DESIGN_CAPACITY_AH * 1000.0);
    bbu->regs[ORV3_BBU_REG_DESIGN_VOLTAGE] = 48000u; /* Millivolts. */
    bbu->regs[ORV3_BBU_REG_SOH] = 100u;
    bbu->regs[ORV3_BBU_REG_CONFIGURABLE_BBU_MAXIMUM_DISCHARGE_TIME] = 90u;

    orv3_bbu_tick(bbu, 0.0);
    return true;
}

void orv3_bbu_tick(orv3_bbu_t *bbu, double dt_seconds)
{
    if (bbu == NULL) {
        return;
    }

    /* Automatic hand-over: losing mains puts the pack straight into discharge,
     * which is the whole point of the unit. An explicitly commanded SoH test is
     * left alone unless mains actually drops. */
    const bool was_discharging = (bbu->state == ORV3_BBU_DISCHARGING);

    if (!bbu->mains_present) {
        bbu->state = ORV3_BBU_DISCHARGING;
    } else if (was_discharging) {
        bbu->state = (bbu->soc < 0.999) ? ORV3_BBU_CHARGING : ORV3_BBU_IDLE;
    } else if (bbu->state == ORV3_BBU_CHARGING && bbu->soc >= 0.999) {
        bbu->state = ORV3_BBU_IDLE;
    }

    /* Discharge events are counted after integration, below, so that a pack
     * which transitions out of discharge by running flat is counted too. */

    double current = 0.0; /* Positive discharging, negative charging. */

    switch (bbu->state) {
    case ORV3_BBU_DISCHARGING:
        /* The pack delivers what the bus asks of it. A rack whose supplies
         * have been shed presents no load, so the pack holds its charge
         * instead of continuing to run down into an open circuit. */
        current = (bbu->load_current > 0.0) ? bbu->load_current : 0.0;
        bbu->discharge_elapsed_s += dt_seconds;
        break;
    case ORV3_BBU_SOH_TEST:
        /* A state-of-health test drives its own load if the shelf has not
         * told the pack what it is carrying. */
        current = (bbu->load_current > 0.0) ? bbu->load_current : 20.0;
        bbu->discharge_elapsed_s += dt_seconds;
        break;
    case ORV3_BBU_CHARGING:
        current = -bbu->charge_current;
        break;
    case ORV3_BBU_IDLE:
    default:
        current = 0.0;
        break;
    }

    if (dt_seconds > 0.0 && bbu->full_capacity_ah > 0.0) {
        const double delta_ah = current * (dt_seconds / 3600.0);

        bbu->soc -= delta_ah / bbu->full_capacity_ah;
        if (bbu->soc > 1.0) {
            bbu->soc = 1.0;
        }
        if (bbu->soc <= 0.0) {
            bbu->soc = 0.0;
            /* An exhausted pack stops delivering and flags under-voltage. */
            bbu->state = ORV3_BBU_IDLE;
            bbu->regs[ORV3_BBU_REG_BBU_STATUS] |= 0x0400u; /* Pack_Under_Voltage */
            current = 0.0;
        }
    }

    /* A discharge that has just ended counts as an event and consumes a little
     * cycle life. Comparing the entry and exit states catches both causes of
     * the transition: mains returning, and the pack running flat. */
    if (was_discharging && bbu->state != ORV3_BBU_DISCHARGING) {
        bbu->regs[ORV3_BBU_REG_COUNT_OF_DISCHARGE_EVENTS]++;
        bbu->regs[ORV3_BBU_REG_CYCLE_COUNT]++;
    }
    if (bbu->state != ORV3_BBU_DISCHARGING && bbu->state != ORV3_BBU_SOH_TEST) {
        bbu->discharge_elapsed_s = 0.0;
    }

    /* Cell voltage follows state of charge linearly, which is coarse but
     * monotonic and enough for balancing and under-voltage demonstrations. */
    const double cell_mv = ORV3_BBU_CELL_EMPTY_MV +
                           bbu->soc * (ORV3_BBU_CELL_FULL_MV - ORV3_BBU_CELL_EMPTY_MV);

    for (uint16_t i = 0; i < ORV3_BBU_CELL_COUNT; i++) {
        /* A small per-cell spread so cell balancing has something to act on. */
        const double spread = (double)((int)i - 5) * 3.0;

        bbu->regs[ORV3_BBU_REG_CELL_VOLTAGE1 + i] = (uint16_t)(cell_mv + spread);
    }

    const double pack_voltage = (cell_mv * (double)ORV3_BBU_CELL_COUNT) / 1000.0;

    bbu_set_reg_float(bbu, ORV3_BBU_REG_BATTERY_VOLTAGE, pack_voltage);
    bbu->regs[ORV3_BBU_REG_BATTERY_CURRENT] =
        orv3_encode_value(orv3_find_reg(orv3_bbu_reg_table, ORV3_BBU_REG_COUNT,
                                        ORV3_BBU_REG_BATTERY_CURRENT),
                          current);
    bbu->regs[ORV3_BBU_REG_AVERAGE_CURRENT] =
        bbu->regs[ORV3_BBU_REG_BATTERY_CURRENT];

    bbu->regs[ORV3_BBU_REG_RELATIVE_STATE_OF_CHARGE] = orv3_bbu_soc_percent(bbu);
    bbu->regs[ORV3_BBU_REG_ABSOLUTE_STATE_OF_CHARGE] = orv3_bbu_soc_percent(bbu);

    bbu_set_reg_float(bbu, ORV3_BBU_REG_REMAINING_CAPACITY,
                      bbu->soc * bbu->full_capacity_ah);
    bbu_set_reg_float(bbu, ORV3_BBU_REG_FULL_CHARGE_CAPACITY,
                      bbu->full_capacity_ah);

    /* Runtime to empty, in minutes, is only meaningful while discharging. */
    uint16_t minutes = 0xFFFFu;

    if (current > 0.01) {
        const double hours = (bbu->soc * bbu->full_capacity_ah) / current;

        minutes = (uint16_t)fmin(hours * 60.0, 65534.0);
    }
    bbu->regs[ORV3_BBU_REG_RUN_TIME_TO_EMPTY] = minutes;
    bbu->regs[ORV3_BBU_REG_AVERAGE_TIME_TO_EMPTY] = minutes;

    for (uint16_t addr = ORV3_BBU_REG_TEMP1; addr <= ORV3_BBU_REG_TEMP4; addr++) {
        bbu_set_reg_float(bbu, addr, bbu->cell_temp_c);
    }

    /* Reflect the state machine into BBU_Mode without disturbing the bits the
     * master owns. */
    uint16_t mode = bbu->regs[ORV3_BBU_REG_BBU_MODE] & 0xFF00u;

    if (bbu->state == ORV3_BBU_CHARGING) {
        mode |= (uint16_t)(1u << ORV3_BBU_MODE_CHARGING);
    }
    if (bbu->state == ORV3_BBU_DISCHARGING || bbu->state == ORV3_BBU_SOH_TEST) {
        mode |= (uint16_t)(1u << ORV3_BBU_MODE_DISCHARGE);
    }
    if (bbu->state == ORV3_BBU_SOH_TEST) {
        mode |= (uint16_t)(1u << ORV3_BBU_MODE_SOH_TEST);
    }
    if (bbu->state == ORV3_BBU_CHARGING && bbu->soc > 0.9) {
        mode |= (uint16_t)(1u << ORV3_BBU_MODE_CELL_BALANCING);
    }
    bbu->regs[ORV3_BBU_REG_BBU_MODE] = mode;
}
