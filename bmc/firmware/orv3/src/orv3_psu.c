/* ORV3 PSU model. See include/orv3_psu.h. */

#include "orv3_psu.h"

#include <math.h>
#include <string.h>

/* Registers the master is allowed to write. Everything else is read-only
 * telemetry or FRU data, and a write to it raises an illegal-address
 * exception rather than silently succeeding. */
static bool psu_is_writable(uint16_t addr)
{
    switch (addr) {
    case ORV3_PSU_REG_PSU_SETTING_REGISTER:
    case ORV3_PSU_REG_COMMUNICATION_BAUD_RATE:
    case ORV3_PSU_REG_FAN_DUTY_CYCLE_OVERRIDE:
    case ORV3_PSU_REG_LED_OVERRIDE:
    case ORV3_PSU_REG_UNIX_TIME:
    case ORV3_PSU_REG_UNIX_TIME + 1u:
    case ORV3_PSU_REG_CONFIGURABLE_PLS_TIMING:
    case ORV3_PSU_REG_VIN_MIN:
    case ORV3_PSU_REG_VIN_MAX:
    case ORV3_PSU_REG_VOUT_SETPOINT_H:
    case ORV3_PSU_REG_VOUT_SETPOINT_L:
    case ORV3_PSU_REG_VOUT_CHANGE_TIMER:
        return true;
    default:
        return false;
    }
}

/* Setpoint writes are gated behind PSU_Write_Enable, matching the real part,
 * so a careless master cannot move the rail without arming the PSU first. */
static bool psu_needs_write_enable(uint16_t addr)
{
    switch (addr) {
    case ORV3_PSU_REG_VIN_MIN:
    case ORV3_PSU_REG_VIN_MAX:
    case ORV3_PSU_REG_VOUT_SETPOINT_H:
    case ORV3_PSU_REG_VOUT_SETPOINT_L:
    case ORV3_PSU_REG_VOUT_CHANGE_TIMER:
    case ORV3_PSU_REG_CONFIGURABLE_PLS_TIMING:
        return true;
    default:
        return false;
    }
}

static bool psu_read_reg(orv3_modbus_slave_t *slave, uint16_t addr,
                         uint16_t *out)
{
    const orv3_psu_t *psu = (const orv3_psu_t *)slave->ctx;

    if (addr >= ORV3_PSU_REG_SPAN) {
        return false;
    }
    *out = psu->regs[addr];
    return true;
}

static void psu_set_reg_float(orv3_psu_t *psu, uint16_t addr, double value)
{
    const orv3_reg_desc_t *desc =
        orv3_find_reg(orv3_psu_reg_table, ORV3_PSU_REG_COUNT, addr);

    if (desc != NULL && addr < ORV3_PSU_REG_SPAN) {
        psu->regs[addr] = orv3_encode_value(desc, value);
    }
}

static void psu_set_u32(orv3_psu_t *psu, uint16_t addr, uint32_t value)
{
    if ((uint32_t)addr + 1u < ORV3_PSU_REG_SPAN) {
        psu->regs[addr] = (uint16_t)(value >> 16);
        psu->regs[addr + 1u] = (uint16_t)(value & 0xFFFFu);
    }
}

static bool psu_write_reg(orv3_modbus_slave_t *slave, uint16_t addr,
                          uint16_t value)
{
    orv3_psu_t *psu = (orv3_psu_t *)slave->ctx;

    if (addr >= ORV3_PSU_REG_SPAN || !psu_is_writable(addr)) {
        return false;
    }

    const bool write_enabled =
        (psu->regs[ORV3_PSU_REG_PSU_SETTING_REGISTER] & 0x0001u) != 0u;

    if (psu_needs_write_enable(addr) && !write_enabled) {
        return false;
    }

    if (addr == ORV3_PSU_REG_PSU_SETTING_REGISTER) {
        /* Power_Cycle_5s, bit 15: drop the output for five seconds. The bit is
         * a command, not state, so it does not latch into the register. */
        if ((value & 0x8000u) != 0u) {
            psu->power_cycle_timer_s = 5.0;
            psu->regs[ORV3_PSU_REG_AC_POWER_CYCLE_COUNTER]++;
            value &= (uint16_t)~0x8000u;
        }
        /* Clear_Faults_Latch, bit 14: clear the alarm registers. */
        if ((value & 0x4000u) != 0u) {
            psu->regs[ORV3_PSU_REG_GENERAL_ALARM_STATUS_REGISTER] = 0u;
            psu->regs[ORV3_PSU_REG_PFC_ALARM_STATUS_REGISTER] = 0u;
            psu->regs[ORV3_PSU_REG_DCDC_ALARM_STATUS_REGISTER] = 0u;
            psu->regs[ORV3_PSU_REG_TEMPERATURE_ALARM_STATUS_REGISTER] = 0u;
            psu->regs[ORV3_PSU_REG_COMMUNICATION_ALARM_STATUS_REGISTER] = 0u;
            psu->regs[ORV3_PSU_REG_PSU_FAULT_COUNTER] = 0u;
            value &= (uint16_t)~0x4000u;
        }
    }

    psu->regs[addr] = value;
    return true;
}

uint8_t orv3_psu_address(uint8_t rack, uint8_t slot)
{
    return (uint8_t)(0xC0u | (uint8_t)((rack & 0x07u) << 3) | (slot & 0x07u));
}

bool orv3_psu_init(orv3_psu_t *psu, uint8_t unit_address, uint8_t slot)
{
    if (psu == NULL) {
        return false;
    }
    if (unit_address < ORV3_PSU_REG_ADDR_MIN ||
        unit_address > ORV3_PSU_REG_ADDR_MAX) {
        return false;
    }

    memset(psu, 0, sizeof(*psu));

    psu->slave.unit_address = unit_address;
    psu->slave.read_reg = psu_read_reg;
    psu->slave.write_reg = psu_write_reg;
    psu->slave.ctx = psu;

    psu->ac_input_voltage = 230.0;
    psu->ac_present = true;
    psu->output_enabled = true;
    psu->inlet_temp_c = 25.0;
    psu->outlet_temp_c = 30.0;
    psu->load_current = 0.0;

    /* FRU identity. The probe register rackmon uses is 8, PSU_MFR_Model, so it
     * must be populated for the device to be discovered on the segment. */
    orv3_store_string(psu->regs, ORV3_PSU_REG_PSU_FBPN, 8u, "CNUAS-PSU-ORV3");
    orv3_store_string(psu->regs, ORV3_PSU_REG_PSU_MFR_MODEL, 8u, "CNUAS PS3000");
    orv3_store_string(psu->regs, ORV3_PSU_REG_PSU_MFR_DATE, 8u, "2026-07-26");
    orv3_store_string(psu->regs, ORV3_PSU_REG_PSU_MFR_SERIAL, 16u,
                      "CNUASPSU00000000");
    orv3_store_string(psu->regs, ORV3_PSU_REG_PSU_WORKORDER, 4u, "WO-0001");
    orv3_store_string(psu->regs, ORV3_PSU_REG_PSU_HW_REVISION, 4u, "HW1.0");
    orv3_store_string(psu->regs, ORV3_PSU_REG_PSU_FW_REVISION, 4u, "FW1.0");
    orv3_store_string(psu->regs, ORV3_PSU_REG_PSU_FBL_FW_REVISION, 4u, "BL1.0");

    psu_set_u32(psu, ORV3_PSU_REG_PSU_POSITION_NUMBER, slot);
    psu->regs[ORV3_PSU_REG_COMMUNICATION_BAUD_RATE] = ORV3_PSU_REG_BAUDRATE / 100u;

    /* Rail configuration defaults: 48 V nominal with a sane AC input window. */
    psu_set_reg_float(psu, ORV3_PSU_REG_VOUT_SETPOINT_H, ORV3_PSU_VOUT_51V);
    psu_set_reg_float(psu, ORV3_PSU_REG_VOUT_SETPOINT_L, ORV3_PSU_VOUT_48V);
    psu_set_reg_float(psu, ORV3_PSU_REG_VIN_MIN, 180.0);
    psu_set_reg_float(psu, ORV3_PSU_REG_VIN_MAX, 264.0);

    orv3_psu_tick(psu, 0.0);
    return true;
}

double orv3_psu_output_power(const orv3_psu_t *psu)
{
    /* A supply with no AC at its input delivers nothing, which is the
     * condition that hands the bus to the batteries. The tick already treats
     * it that way, so the accessor has to agree or a caller reading it sees
     * output the shelf is not producing. */
    if (psu == NULL || !psu->ac_present || !psu->output_enabled ||
        psu->power_cycle_timer_s > 0.0) {
        return 0.0;
    }

    const bool high_rail =
        (psu->regs[ORV3_PSU_REG_PSU_SETTING_REGISTER] & 0x0200u) != 0u;
    const double vout = high_rail ? ORV3_PSU_VOUT_51V : ORV3_PSU_VOUT_48V;

    return vout * psu->load_current;
}

void orv3_psu_set_alarm(orv3_psu_t *psu, uint8_t alarm_bit, bool asserted)
{
    if (psu == NULL || alarm_bit > 15u) {
        return;
    }

    const uint16_t mask = (uint16_t)(1u << alarm_bit);

    if (asserted) {
        psu->regs[ORV3_PSU_REG_GENERAL_ALARM_STATUS_REGISTER] |= mask;
        psu->regs[ORV3_PSU_REG_PSU_FAULT_COUNTER]++;
    } else {
        psu->regs[ORV3_PSU_REG_GENERAL_ALARM_STATUS_REGISTER] &=
            (uint16_t)~mask;
    }
}

void orv3_psu_tick(orv3_psu_t *psu, double dt_seconds)
{
    if (psu == NULL) {
        return;
    }

    if (psu->power_cycle_timer_s > 0.0) {
        psu->power_cycle_timer_s -= dt_seconds;
        if (psu->power_cycle_timer_s < 0.0) {
            psu->power_cycle_timer_s = 0.0;
            psu->time_since_last_on_s = 0.0;
        }
    }

    const bool live =
        psu->ac_present && psu->output_enabled && psu->power_cycle_timer_s <= 0.0;

    psu->up_time_s += dt_seconds;
    if (live) {
        psu->time_since_last_on_s += dt_seconds;
    }

    const bool high_rail =
        (psu->regs[ORV3_PSU_REG_PSU_SETTING_REGISTER] & 0x0200u) != 0u;
    const double vout_nominal = high_rail ? ORV3_PSU_VOUT_51V : ORV3_PSU_VOUT_48V;

    const double iout = live ? psu->load_current : 0.0;
    /* A little droop with load, as a real current-sharing supply shows. */
    const double vout = live ? vout_nominal - 0.002 * iout : 0.0;
    const double pout = vout * iout;

    /* Efficiency peaks mid-load and falls off at the extremes. */
    const double load_fraction = (iout > 0.0) ? iout / 62.5 : 0.0;
    double efficiency = 0.96 - 0.10 * (load_fraction - 0.5) * (load_fraction - 0.5);

    if (efficiency < 0.80) {
        efficiency = 0.80;
    }

    const double vin = psu->ac_present ? psu->ac_input_voltage : 0.0;
    const double power_factor = live ? 0.99 : 0.0;
    const double pin = (live && efficiency > 0.0) ? pout / efficiency : 0.0;
    const double iin = (vin > 1.0) ? pin / (vin * power_factor) : 0.0;
    const double dissipation = pin - pout;

    /* First-order thermal lag towards an equilibrium set by dissipation. */
    const double target_outlet = psu->inlet_temp_c + dissipation * 0.15;

    if (dt_seconds > 0.0) {
        const double tau = 30.0;
        double alpha = dt_seconds / tau;

        if (alpha > 1.0) {
            alpha = 1.0;
        }
        psu->outlet_temp_c += (target_outlet - psu->outlet_temp_c) * alpha;
    } else {
        psu->outlet_temp_c = target_outlet;
    }

    /* Fans ramp with outlet temperature unless the master has overridden the
     * duty cycle through Fan_Duty_Cycle_Override. */
    const uint16_t duty_override = psu->regs[ORV3_PSU_REG_FAN_DUTY_CYCLE_OVERRIDE];
    double duty;

    if (duty_override > 0u && duty_override <= 100u) {
        duty = (double)duty_override / 100.0;
    } else {
        duty = 0.30 + (psu->outlet_temp_c - 30.0) / 100.0;
        if (duty < 0.30) {
            duty = 0.30;
        }
        if (duty > 1.0) {
            duty = 1.0;
        }
    }

    const uint16_t rpm = (uint16_t)(duty * 18000.0);

    psu->regs[ORV3_PSU_REG_PSU_RPM_FAN0] = rpm;
    psu->regs[ORV3_PSU_REG_PSU_RPM_FAN1] = (uint16_t)(rpm > 60u ? rpm - 60u : 0u);

    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_TEMP0_INLET, psu->inlet_temp_c);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_TEMP1_OUTLET, psu->outlet_temp_c);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_MAX_TEMP, psu->outlet_temp_c + 2.0);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_MIN_TEMP, psu->inlet_temp_c - 1.0);

    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_OUTPUT_VOLTAGE, vout);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_OUTPUT_CURRENT, iout);
    psu_set_reg_float(psu, ORV3_PSU_REG_I_SHARE_CURRENT_VALUE, iout);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_OUTPUT_POWER, pout);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_BULK_CAP_VOLTAGE,
                      psu->ac_present ? 400.0 : 0.0);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_INPUT_FREQUENCY_AC,
                      psu->ac_present ? 50.0 : 0.0);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_ITHD, live ? 0.05 : 0.0);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_POWER_FACTOR, power_factor);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_INPUT_POWER, pin);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_INPUT_VOLTAGE_AC, vin);
    psu_set_reg_float(psu, ORV3_PSU_REG_PSU_INPUT_CURRENT_AC, iin);

    psu_set_u32(psu, ORV3_PSU_REG_TOTAL_UP_TIME, (uint32_t)psu->up_time_s);
    psu_set_u32(psu, ORV3_PSU_REG_TIME_SINCE_LAST_ON,
                (uint32_t)psu->time_since_last_on_s);
    psu_set_u32(psu, ORV3_PSU_REG_CRC_ERROR_COUNTER, psu->slave.crc_errors);
    psu_set_u32(psu, ORV3_PSU_REG_TIMEOUT_ERROR_COUNTER, 0u);

    /* AC loss is an alarm the RMC must see, and it is what triggers the BBU
     * hand-over in a real shelf. */
    if (!psu->ac_present) {
        psu->regs[ORV3_PSU_REG_PFC_ALARM_STATUS_REGISTER] |= 0x0100u; /* AC_Not_OK */
        psu->regs[ORV3_PSU_REG_GENERAL_ALARM_STATUS_REGISTER] |= 0x0001u; /* PFC */
    }
}
