/* Memory map of the Cnuas ORV3 satellite MCU, matching
 * bmc/renode/platforms/cnuas-orv3-satellite.repl.
 *
 * One firmware image serves every node on the shelf. Which device it becomes,
 * and at which RS-485 unit address, is read at boot from the strap block. That
 * mirrors real ORV3 hardware, where the RS485_Addr0..2 pins and the shelf
 * position select the Modbus address rather than a per-unit firmware build.
 */

#ifndef CNUAS_ORV3_BOARD_H
#define CNUAS_ORV3_BOARD_H

#include <stdint.h>

#define ORV3_FLASH_BASE 0x00000000u
#define ORV3_SRAM_BASE 0x20000000u
#define ORV3_STRAP_BASE 0x30000000u
#define ORV3_UART_BASE 0x40000000u

/* Strap block, written by the Renode script before the CPU starts. */
#define ORV3_STRAP_MAGIC 0x4F525633u /* "ORV3" */

typedef struct {
    uint32_t magic;
    uint32_t device_type; /* 0 = PSU, 1 = BBU. */
    uint32_t unit_address;
    uint32_t slot;
} orv3_straps_t;

#define ORV3_DEVICE_PSU 0u
#define ORV3_DEVICE_BBU 1u

static inline const orv3_straps_t *orv3_straps(void)
{
    return (const orv3_straps_t *)ORV3_STRAP_BASE;
}

/* Rack load input, immediately after the strap block.
 *
 * Straps are read once at boot because the wiring of a shelf does not change
 * while it runs. This word is different: it is the current the rack is drawing
 * from this node right now, so it is re-read on every plant tick and whoever
 * emulates the IT load can change it at any time.
 *
 * On real hardware there is no such register. The load is simply what the
 * sleds pull off the busbar. This word stands in for the sleds until they
 * drive it themselves, and it is deliberately an input rather than something
 * the firmware invents, so the telemetry the RMC reads back stays a
 * measurement rather than a guess.
 */
#define ORV3_LOAD_BASE (ORV3_STRAP_BASE + 0x10u)

static inline uint32_t orv3_load_milliamps(void)
{
    return *(volatile const uint32_t *)ORV3_LOAD_BASE;
}

#endif /* CNUAS_ORV3_BOARD_H */
