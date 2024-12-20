/* Modbus RTU slave core for the Cnuas ORV3 power-shelf satellites.
 *
 * ORV3 rack management is Modbus RTU carried on a multi-drop RS-485 segment.
 * The RMC is the sole master; PSUs and BBUs are slaves that answer only when
 * the frame carries their own unit address. This module implements the framing,
 * CRC and function-code dispatch, and is deliberately free of any transport or
 * MCU dependency so the same source runs as firmware on a Cortex-M in Renode
 * and in host unit tests.
 *
 * Portable C99.
 */

#ifndef CNUAS_ORV3_MODBUS_H
#define CNUAS_ORV3_MODBUS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Modbus RTU caps a frame at 256 bytes including address and CRC. */
#define ORV3_MODBUS_MAX_FRAME 256u

/* Function codes rackmon uses against ORV3 devices. */
#define ORV3_MB_FC_READ_HOLDING 0x03u
#define ORV3_MB_FC_WRITE_SINGLE 0x06u
#define ORV3_MB_FC_WRITE_MULTIPLE 0x10u
#define ORV3_MB_FC_READ_FILE_RECORD 0x14u

/* Modbus exception codes. */
#define ORV3_MB_EX_ILLEGAL_FUNCTION 0x01u
#define ORV3_MB_EX_ILLEGAL_ADDRESS 0x02u
#define ORV3_MB_EX_ILLEGAL_VALUE 0x03u
#define ORV3_MB_EX_SLAVE_FAILURE 0x04u

/* A read of more than 125 holding registers cannot fit one RTU response. */
#define ORV3_MB_MAX_READ_REGS 125u
#define ORV3_MB_MAX_WRITE_REGS 123u

typedef struct orv3_modbus_slave orv3_modbus_slave_t;

/* Backing store callbacks. The device model owns the register file, so the
 * Modbus core never assumes a flat array and a model may synthesise values on
 * read. Both return false to raise an illegal-data-address exception.
 */
typedef bool (*orv3_reg_read_fn)(orv3_modbus_slave_t *slave, uint16_t addr,
                                 uint16_t *out);
typedef bool (*orv3_reg_write_fn)(orv3_modbus_slave_t *slave, uint16_t addr,
                                  uint16_t value);

struct orv3_modbus_slave {
    uint8_t unit_address; /* RS-485 unit address, from the ORV3 strap pins. */
    orv3_reg_read_fn read_reg;
    orv3_reg_write_fn write_reg;
    void *ctx; /* Device model instance. */

    /* Diagnostics mirroring the counters real ORV3 devices expose. */
    uint32_t frames_received;
    uint32_t crc_errors;
    uint32_t exceptions;
    uint32_t frames_ignored; /* Not addressed to this unit. */
};

/* Modbus RTU CRC16 (polynomial 0xA001, seed 0xFFFF), transmitted low byte
 * first. Exposed because the host tests and the bus tap both need it.
 */
uint16_t orv3_modbus_crc16(const uint8_t *data, size_t len);

/* Process one received RTU frame.
 *
 * Returns the number of bytes written to `resp`, or 0 when the slave must stay
 * silent. Silence is the correct behaviour for a CRC error and for a frame
 * addressed to another unit, and it is what makes multi-drop work: every node
 * on the RS-485 segment sees every frame and all but one keep quiet.
 */
size_t orv3_modbus_handle_frame(orv3_modbus_slave_t *slave, const uint8_t *req,
                                size_t req_len, uint8_t *resp,
                                size_t resp_capacity);

#endif /* CNUAS_ORV3_MODBUS_H */
