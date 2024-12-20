/* Cnuas ORV3 power supply unit model.
 *
 * Presents the rackmon ORV3_PSU register map over Modbus RTU on the RS-485
 * segment. The electrical behaviour is driven from a simple load model so that
 * telemetry moves coherently: output power tracks the load the rack places on
 * the shelf, input power follows output power through an efficiency curve, and
 * temperature and fan speed follow dissipation.
 *
 * Portable C99.
 */

#ifndef CNUAS_ORV3_PSU_H
#define CNUAS_ORV3_PSU_H

#include "orv3_modbus.h"
#include "orv3_regmap.h"
#include "orv3_regmap_psu.h"

/* Nominal ORV3 shelf output. The rack runs a 48 V-class DC bus, and the map
 * carries an explicit 51 V / 48 V selection bit in PSU_Setting_Register. */
#define ORV3_PSU_VOUT_48V 48.0
#define ORV3_PSU_VOUT_51V 51.0

typedef struct {
    uint16_t regs[ORV3_PSU_REG_SPAN];
    orv3_modbus_slave_t slave;

    /* Plant model inputs, driven by the rack simulation. */
    double ac_input_voltage;  /* Volts RMS. */
    double load_current;      /* Amperes drawn from this PSU's output. */
    double inlet_temp_c;      /* Ambient at the shelf inlet. */
    bool ac_present;
    bool output_enabled;

    /* Internal plant state. */
    double outlet_temp_c;
    double up_time_s;
    double time_since_last_on_s;
    double power_cycle_timer_s; /* Non-zero while a commanded cycle runs. */
    uint32_t unix_time;
} orv3_psu_t;

/* Initialise a PSU at the given RS-485 unit address.
 *
 * `slot` is the 0-based position in the power shelf and is reported through
 * PSU_Position_Number. The address must lie in the ORV3 PSU range; returns
 * false if it does not.
 */
bool orv3_psu_init(orv3_psu_t *psu, uint8_t unit_address, uint8_t slot);

/* Compute the ORV3 unit address for a shelf slot.
 *
 * The ORV3 address byte is [T1 T0][R2 R1 R0][D2 D1 D0], with T=11 selecting a
 * PSU, so the address is 0xC0 | (rack << 3) | slot.
 */
uint8_t orv3_psu_address(uint8_t rack, uint8_t slot);

/* Advance the plant model and refresh telemetry registers. */
void orv3_psu_tick(orv3_psu_t *psu, double dt_seconds);

/* Convenience accessor for tests and for the rack telemetry bridge. */
double orv3_psu_output_power(const orv3_psu_t *psu);

/* Inject or clear a fault. `alarm_bit` is a bit position in the
 * General_Alarm_Status_Register. */
void orv3_psu_set_alarm(orv3_psu_t *psu, uint8_t alarm_bit, bool asserted);

#endif /* CNUAS_ORV3_PSU_H */
