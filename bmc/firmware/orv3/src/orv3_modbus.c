/* Modbus RTU slave core. See include/orv3_modbus.h. */

#include "orv3_modbus.h"

#include <string.h>

uint16_t orv3_modbus_crc16(const uint8_t *data, size_t len)
{
    uint16_t crc = 0xFFFFu;

    for (size_t i = 0; i < len; i++) {
        crc ^= (uint16_t)data[i];
        for (int bit = 0; bit < 8; bit++) {
            if (crc & 1u) {
                crc = (uint16_t)((crc >> 1) ^ 0xA001u);
            } else {
                crc >>= 1;
            }
        }
    }
    return crc;
}

static size_t finish(uint8_t *resp, size_t len)
{
    const uint16_t crc = orv3_modbus_crc16(resp, len);

    resp[len] = (uint8_t)(crc & 0xFFu);
    resp[len + 1] = (uint8_t)(crc >> 8);
    return len + 2u;
}

static size_t exception(orv3_modbus_slave_t *slave, uint8_t func, uint8_t code,
                        uint8_t *resp)
{
    slave->exceptions++;
    resp[0] = slave->unit_address;
    resp[1] = (uint8_t)(func | 0x80u);
    resp[2] = code;
    return finish(resp, 3u);
}

static uint16_t be16(const uint8_t *p)
{
    return (uint16_t)(((uint16_t)p[0] << 8) | (uint16_t)p[1]);
}

static size_t handle_read_holding(orv3_modbus_slave_t *slave, const uint8_t *req,
                                  size_t req_len, uint8_t *resp,
                                  size_t resp_capacity)
{
    if (req_len != 8u) {
        return exception(slave, ORV3_MB_FC_READ_HOLDING, ORV3_MB_EX_ILLEGAL_VALUE,
                         resp);
    }

    const uint16_t start = be16(&req[2]);
    const uint16_t count = be16(&req[4]);

    if (count == 0u || count > ORV3_MB_MAX_READ_REGS) {
        return exception(slave, ORV3_MB_FC_READ_HOLDING, ORV3_MB_EX_ILLEGAL_VALUE,
                         resp);
    }
    /* Response is addr + func + bytecount + payload + CRC. */
    if ((size_t)count * 2u + 5u > resp_capacity) {
        return exception(slave, ORV3_MB_FC_READ_HOLDING, ORV3_MB_EX_ILLEGAL_VALUE,
                         resp);
    }

    resp[0] = slave->unit_address;
    resp[1] = ORV3_MB_FC_READ_HOLDING;
    resp[2] = (uint8_t)(count * 2u);

    for (uint16_t i = 0; i < count; i++) {
        uint16_t value = 0u;

        /* Guard the 16-bit address space before it wraps. */
        if ((uint32_t)start + i > 0xFFFFu ||
            !slave->read_reg(slave, (uint16_t)(start + i), &value)) {
            return exception(slave, ORV3_MB_FC_READ_HOLDING,
                             ORV3_MB_EX_ILLEGAL_ADDRESS, resp);
        }
        resp[3u + i * 2u] = (uint8_t)(value >> 8);
        resp[4u + i * 2u] = (uint8_t)(value & 0xFFu);
    }

    return finish(resp, 3u + (size_t)count * 2u);
}

static size_t handle_write_single(orv3_modbus_slave_t *slave, const uint8_t *req,
                                  size_t req_len, uint8_t *resp)
{
    if (req_len != 8u) {
        return exception(slave, ORV3_MB_FC_WRITE_SINGLE, ORV3_MB_EX_ILLEGAL_VALUE,
                         resp);
    }

    const uint16_t addr = be16(&req[2]);
    const uint16_t value = be16(&req[4]);

    if (!slave->write_reg(slave, addr, value)) {
        return exception(slave, ORV3_MB_FC_WRITE_SINGLE,
                         ORV3_MB_EX_ILLEGAL_ADDRESS, resp);
    }

    /* A successful write echoes the request. */
    memcpy(resp, req, 6u);
    resp[0] = slave->unit_address;
    return finish(resp, 6u);
}

static size_t handle_write_multiple(orv3_modbus_slave_t *slave,
                                    const uint8_t *req, size_t req_len,
                                    uint8_t *resp)
{
    if (req_len < 11u) {
        return exception(slave, ORV3_MB_FC_WRITE_MULTIPLE,
                         ORV3_MB_EX_ILLEGAL_VALUE, resp);
    }

    const uint16_t start = be16(&req[2]);
    const uint16_t count = be16(&req[4]);
    const uint8_t byte_count = req[6];

    if (count == 0u || count > ORV3_MB_MAX_WRITE_REGS ||
        byte_count != (uint8_t)(count * 2u) ||
        req_len != (size_t)byte_count + 9u) {
        return exception(slave, ORV3_MB_FC_WRITE_MULTIPLE,
                         ORV3_MB_EX_ILLEGAL_VALUE, resp);
    }

    /* Validate the whole range before mutating, so a rejected write leaves no
     * partial side effects on the device. */
    for (uint16_t i = 0; i < count; i++) {
        uint16_t probe = 0u;

        if ((uint32_t)start + i > 0xFFFFu ||
            !slave->read_reg(slave, (uint16_t)(start + i), &probe)) {
            return exception(slave, ORV3_MB_FC_WRITE_MULTIPLE,
                             ORV3_MB_EX_ILLEGAL_ADDRESS, resp);
        }
    }

    for (uint16_t i = 0; i < count; i++) {
        const uint16_t value = be16(&req[7u + i * 2u]);

        if (!slave->write_reg(slave, (uint16_t)(start + i), value)) {
            return exception(slave, ORV3_MB_FC_WRITE_MULTIPLE,
                             ORV3_MB_EX_ILLEGAL_ADDRESS, resp);
        }
    }

    resp[0] = slave->unit_address;
    resp[1] = ORV3_MB_FC_WRITE_MULTIPLE;
    resp[2] = (uint8_t)(start >> 8);
    resp[3] = (uint8_t)(start & 0xFFu);
    resp[4] = (uint8_t)(count >> 8);
    resp[5] = (uint8_t)(count & 0xFFu);
    return finish(resp, 6u);
}

/* Read File Record, function 0x14. rackmon uses this to pull the ORV3 event
 * log. Sub-request layout is reference type 6, file number, record number,
 * record length, all big endian.
 */
static size_t handle_read_file_record(orv3_modbus_slave_t *slave,
                                      const uint8_t *req, size_t req_len,
                                      uint8_t *resp, size_t resp_capacity)
{
    if (req_len < 12u) {
        return exception(slave, ORV3_MB_FC_READ_FILE_RECORD,
                         ORV3_MB_EX_ILLEGAL_VALUE, resp);
    }

    const uint8_t byte_count = req[2];

    /* One sub-request of 7 bytes is all rackmon issues. */
    if (byte_count != 7u || req_len != 12u || req[3] != 0x06u) {
        return exception(slave, ORV3_MB_FC_READ_FILE_RECORD,
                         ORV3_MB_EX_ILLEGAL_VALUE, resp);
    }

    const uint16_t file_num = be16(&req[4]);
    const uint16_t record_num = be16(&req[6]);
    const uint16_t record_len = be16(&req[8]);

    if (record_len == 0u || record_len > ORV3_MB_MAX_READ_REGS ||
        (size_t)record_len * 2u + 7u > resp_capacity) {
        return exception(slave, ORV3_MB_FC_READ_FILE_RECORD,
                         ORV3_MB_EX_ILLEGAL_VALUE, resp);
    }

    /* Records are projected onto the register file so a device model does not
     * need a second backing store: file N record M starts at register
     * N * 0x100 + M. Models that do not implement the log simply have no
     * registers there and the read raises an exception. */
    const uint32_t base = (uint32_t)file_num * 0x100u + record_num;

    resp[0] = slave->unit_address;
    resp[1] = ORV3_MB_FC_READ_FILE_RECORD;
    resp[2] = (uint8_t)(record_len * 2u + 2u); /* Whole response data length. */
    resp[3] = (uint8_t)(record_len * 2u + 1u); /* Sub-response length. */
    resp[4] = 0x06u;                           /* Reference type. */

    for (uint16_t i = 0; i < record_len; i++) {
        uint16_t value = 0u;

        if (base + i > 0xFFFFu ||
            !slave->read_reg(slave, (uint16_t)(base + i), &value)) {
            return exception(slave, ORV3_MB_FC_READ_FILE_RECORD,
                             ORV3_MB_EX_ILLEGAL_ADDRESS, resp);
        }
        resp[5u + i * 2u] = (uint8_t)(value >> 8);
        resp[6u + i * 2u] = (uint8_t)(value & 0xFFu);
    }

    return finish(resp, 5u + (size_t)record_len * 2u);
}

size_t orv3_modbus_handle_frame(orv3_modbus_slave_t *slave, const uint8_t *req,
                                size_t req_len, uint8_t *resp,
                                size_t resp_capacity)
{
    if (slave == NULL || req == NULL || resp == NULL) {
        return 0u;
    }
    /* Shortest legal RTU frame is address + function + CRC. */
    if (req_len < 4u || req_len > ORV3_MODBUS_MAX_FRAME ||
        resp_capacity < 5u) {
        return 0u;
    }

    /* Address filtering comes first. On a multi-drop segment a node must not
     * even count a frame meant for a neighbour as an error. */
    if (req[0] != slave->unit_address) {
        slave->frames_ignored++;
        return 0u;
    }

    const uint16_t received_crc =
        (uint16_t)(req[req_len - 2u] | ((uint16_t)req[req_len - 1u] << 8));

    if (received_crc != orv3_modbus_crc16(req, req_len - 2u)) {
        /* A corrupted frame is dropped silently; the master times out and
         * retries, exactly as on real RS-485. */
        slave->crc_errors++;
        return 0u;
    }

    slave->frames_received++;

    switch (req[1]) {
    case ORV3_MB_FC_READ_HOLDING:
        return handle_read_holding(slave, req, req_len, resp, resp_capacity);
    case ORV3_MB_FC_WRITE_SINGLE:
        return handle_write_single(slave, req, req_len, resp);
    case ORV3_MB_FC_WRITE_MULTIPLE:
        return handle_write_multiple(slave, req, req_len, resp);
    case ORV3_MB_FC_READ_FILE_RECORD:
        return handle_read_file_record(slave, req, req_len, resp, resp_capacity);
    default:
        return exception(slave, req[1], ORV3_MB_EX_ILLEGAL_FUNCTION, resp);
    }
}
