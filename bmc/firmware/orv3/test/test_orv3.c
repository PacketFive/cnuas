/* Host unit tests for the Cnuas ORV3 PSU and BBU models.
 *
 * These run on the build host with no Renode and no MCU, so the ORV3 register
 * and Modbus behaviour stays covered in CI even though the Renode platforms
 * need a simulator that CI does not carry.
 */

#include "orv3_bbu.h"
#include "orv3_modbus.h"
#include "orv3_psu.h"
#include "orv3_regmap.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static int failures;
static int checks;

#define CHECK(cond, ...)                                                       \
    do {                                                                       \
        checks++;                                                              \
        if (!(cond)) {                                                         \
            failures++;                                                        \
            printf("  FAIL %s:%d: ", __FILE__, __LINE__);                      \
            printf(__VA_ARGS__);                                               \
            printf("\n");                                                      \
        }                                                                      \
    } while (0)

static void put_be16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v >> 8);
    p[1] = (uint8_t)(v & 0xFFu);
}

/* Build a request frame and append a correct CRC. */
static size_t make_frame(uint8_t *buf, uint8_t addr, uint8_t func,
                         const uint8_t *payload, size_t payload_len)
{
    buf[0] = addr;
    buf[1] = func;
    if (payload_len > 0u) {
        memcpy(&buf[2], payload, payload_len);
    }

    const size_t body = 2u + payload_len;
    const uint16_t crc = orv3_modbus_crc16(buf, body);

    buf[body] = (uint8_t)(crc & 0xFFu);
    buf[body + 1u] = (uint8_t)(crc >> 8);
    return body + 2u;
}

static size_t make_read(uint8_t *buf, uint8_t addr, uint16_t start,
                        uint16_t count)
{
    uint8_t payload[4];

    put_be16(&payload[0], start);
    put_be16(&payload[2], count);
    return make_frame(buf, addr, ORV3_MB_FC_READ_HOLDING, payload, sizeof(payload));
}

static size_t make_write(uint8_t *buf, uint8_t addr, uint16_t reg,
                         uint16_t value)
{
    uint8_t payload[4];

    put_be16(&payload[0], reg);
    put_be16(&payload[2], value);
    return make_frame(buf, addr, ORV3_MB_FC_WRITE_SINGLE, payload, sizeof(payload));
}

static uint16_t resp_reg(const uint8_t *resp, size_t index)
{
    return (uint16_t)(((uint16_t)resp[3u + index * 2u] << 8) |
                      (uint16_t)resp[4u + index * 2u]);
}

static void test_crc(void)
{
    printf("test_crc\n");

    /* Reference values computed independently from the Modbus RTU definition
     * (polynomial 0xA001, seed 0xFFFF). */
    const uint8_t v1[] = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x01 };
    const uint8_t v2[] = { 0xC0, 0x03, 0x00, 0x08, 0x00, 0x08 };
    const uint8_t v3[] = { 0xF7, 0x06, 0x00, 0x5E, 0x00, 0x01 };
    const uint8_t v4[] = { 0x40, 0x03, 0x00, 0x7E, 0x00, 0x01 };

    CHECK(orv3_modbus_crc16(v1, sizeof(v1)) == 0x0A84u, "crc v1");
    CHECK(orv3_modbus_crc16(v2, sizeof(v2)) == 0x1FD5u, "crc v2");
    CHECK(orv3_modbus_crc16(v3, sizeof(v3)) == 0x4E3Du, "crc v3");
    CHECK(orv3_modbus_crc16(v4, sizeof(v4)) == 0x03EBu, "crc v4");
}

static void test_addressing(void)
{
    printf("test_addressing\n");

    /* ORV3 address byte is [T1 T0][R2 R1 R0][D2 D1 D0]: T=11 PSU, T=01 BBU. */
    CHECK(orv3_psu_address(0, 0) == 0xC0u, "psu rack0 slot0");
    CHECK(orv3_psu_address(0, 5) == 0xC5u, "psu rack0 slot5");
    CHECK(orv3_psu_address(1, 3) == 0xCBu, "psu rack1 slot3");
    CHECK(orv3_bbu_address(0, 0) == 0x40u, "bbu rack0 slot0");
    CHECK(orv3_bbu_address(0, 5) == 0x45u, "bbu rack0 slot5");
    CHECK(orv3_bbu_address(1, 3) == 0x4Bu, "bbu rack1 slot3");

    /* Every generated address must fall inside the map's declared range. */
    for (uint8_t slot = 0; slot < 8u; slot++) {
        const uint8_t pa = orv3_psu_address(0, slot);
        const uint8_t ba = orv3_bbu_address(0, slot);

        CHECK(pa >= ORV3_PSU_REG_ADDR_MIN && pa <= ORV3_PSU_REG_ADDR_MAX,
              "psu addr %u in range", pa);
        CHECK(ba >= ORV3_BBU_REG_ADDR_MIN && ba <= ORV3_BBU_REG_ADDR_MAX,
              "bbu addr %u in range", ba);
    }

    /* Out-of-range addresses must be refused outright. */
    orv3_psu_t psu;
    orv3_bbu_t bbu;

    CHECK(!orv3_psu_init(&psu, 0x40u, 0), "psu rejects bbu address");
    CHECK(!orv3_bbu_init(&bbu, 0xC0u), "bbu rejects psu address");
}

static void test_multidrop_silence(void)
{
    printf("test_multidrop_silence\n");

    orv3_psu_t psu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];

    CHECK(orv3_psu_init(&psu, orv3_psu_address(0, 0), 0), "psu init");

    /* A frame for a neighbour on the same wire must produce no response at
     * all, otherwise every node would talk over every other. */
    size_t len = make_read(req, orv3_psu_address(0, 1), ORV3_PSU_REG_PROBE, 1u);

    CHECK(orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp)) == 0u,
          "silent for other unit");
    CHECK(psu.slave.frames_ignored == 1u, "counted as ignored");
    CHECK(psu.slave.frames_received == 0u, "not counted as received");

    /* Its own address must be answered. */
    len = make_read(req, orv3_psu_address(0, 0), ORV3_PSU_REG_PROBE, 1u);
    CHECK(orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp)) > 0u,
          "answers own address");
    CHECK(psu.slave.frames_received == 1u, "counted as received");

    /* A corrupted frame is dropped silently so the master retries. */
    len = make_read(req, orv3_psu_address(0, 0), ORV3_PSU_REG_PROBE, 1u);
    req[3] ^= 0xFFu;
    CHECK(orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp)) == 0u,
          "silent on bad crc");
    CHECK(psu.slave.crc_errors == 1u, "counted crc error");
}

static void test_exceptions(void)
{
    printf("test_exceptions\n");

    orv3_psu_t psu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];
    const uint8_t addr = orv3_psu_address(0, 0);

    CHECK(orv3_psu_init(&psu, addr, 0), "psu init");

    /* Unsupported function code. */
    uint8_t payload[4] = { 0, 0, 0, 1 };
    size_t len = make_frame(req, addr, 0x2Bu, payload, sizeof(payload));
    size_t rlen = orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));

    CHECK(rlen == 5u, "exception frame length %zu", rlen);
    CHECK(resp[1] == (0x2Bu | 0x80u), "exception function bit set");
    CHECK(resp[2] == ORV3_MB_EX_ILLEGAL_FUNCTION, "illegal function code");

    /* Read past the end of the register file. */
    len = make_read(req, addr, (uint16_t)(ORV3_PSU_REG_SPAN + 10u), 1u);
    rlen = orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));
    CHECK(rlen == 5u && resp[2] == ORV3_MB_EX_ILLEGAL_ADDRESS,
          "illegal address for out-of-range read");

    /* Zero-count read is malformed. */
    len = make_read(req, addr, 0u, 0u);
    rlen = orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));
    CHECK(rlen == 5u && resp[2] == ORV3_MB_EX_ILLEGAL_VALUE,
          "illegal value for zero count");

    /* A read-only telemetry register must reject writes. */
    len = make_write(req, addr, ORV3_PSU_REG_PSU_OUTPUT_POWER, 1234u);
    rlen = orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));
    CHECK(rlen == 5u && resp[2] == ORV3_MB_EX_ILLEGAL_ADDRESS,
          "telemetry register is read-only");
}

static void test_psu_probe_and_identity(void)
{
    printf("test_psu_probe_and_identity\n");

    orv3_psu_t psu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];
    const uint8_t addr = orv3_psu_address(0, 2);

    CHECK(orv3_psu_init(&psu, addr, 2), "psu init");

    /* rackmon probes register 8 (PSU_MFR_Model) to discover the device, so it
     * must be non-empty or the PSU is invisible on the segment. */
    const size_t len = make_read(req, addr, ORV3_PSU_REG_PROBE, 8u);
    const size_t rlen =
        orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));

    CHECK(rlen == 3u + 16u + 2u, "probe response length %zu", rlen);
    CHECK(resp[0] == addr, "response carries unit address");
    CHECK(resp[2] == 16u, "byte count");

    char model[17];

    for (size_t i = 0; i < 8u; i++) {
        const uint16_t w = resp_reg(resp, i);

        model[i * 2u] = (char)(w >> 8);
        model[i * 2u + 1u] = (char)(w & 0xFFu);
    }
    model[16] = '\0';
    CHECK(strncmp(model, "CNUAS PS3000", 12) == 0, "model string '%s'", model);
}

static void test_psu_telemetry(void)
{
    printf("test_psu_telemetry\n");

    orv3_psu_t psu;

    CHECK(orv3_psu_init(&psu, orv3_psu_address(0, 0), 0), "psu init");

    psu.load_current = 30.0;
    for (int i = 0; i < 200; i++) {
        orv3_psu_tick(&psu, 1.0);
    }

    const orv3_reg_desc_t *vout_desc = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_OUTPUT_VOLTAGE);
    const orv3_reg_desc_t *pout_desc = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_OUTPUT_POWER);
    const orv3_reg_desc_t *pin_desc = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_INPUT_POWER);

    CHECK(vout_desc != NULL && pout_desc != NULL && pin_desc != NULL,
          "descriptors present");

    const double vout =
        orv3_decode_value(vout_desc, psu.regs[ORV3_PSU_REG_PSU_OUTPUT_VOLTAGE]);
    const double pout =
        orv3_decode_value(pout_desc, psu.regs[ORV3_PSU_REG_PSU_OUTPUT_POWER]);
    const double pin =
        orv3_decode_value(pin_desc, psu.regs[ORV3_PSU_REG_PSU_INPUT_POWER]);

    /* 48 V class rail under load, with a little droop. */
    CHECK(vout > 47.0 && vout < 48.1, "vout %.3f", vout);
    CHECK(fabs(pout - vout * 30.0) < 1.0, "pout %.2f tracks v*i", pout);
    /* Energy must not be created: input power exceeds output power. */
    CHECK(pin > pout, "pin %.2f > pout %.2f", pin, pout);
    CHECK(pin < pout * 1.30, "efficiency plausible pin %.2f pout %.2f", pin, pout);

    /* Dissipation must have warmed the outlet above the inlet. */
    const orv3_reg_desc_t *t_in = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_TEMP0_INLET);
    const orv3_reg_desc_t *t_out = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_TEMP1_OUTLET);
    const double inlet =
        orv3_decode_value(t_in, psu.regs[ORV3_PSU_REG_PSU_TEMP0_INLET]);
    const double outlet =
        orv3_decode_value(t_out, psu.regs[ORV3_PSU_REG_PSU_TEMP1_OUTLET]);

    CHECK(fabs(inlet - 25.0) < 0.1, "inlet %.2f", inlet);
    CHECK(outlet > inlet, "outlet %.2f warmer than inlet %.2f", outlet, inlet);

    /* Fans must be spinning. */
    CHECK(psu.regs[ORV3_PSU_REG_PSU_RPM_FAN0] > 0u, "fan0 spinning");

    /* Losing AC raises the PFC alarm the RMC watches for. */
    psu.ac_present = false;
    orv3_psu_tick(&psu, 1.0);
    CHECK((psu.regs[ORV3_PSU_REG_PFC_ALARM_STATUS_REGISTER] & 0x0100u) != 0u,
          "AC_Not_OK asserted");
    CHECK(orv3_psu_output_power(&psu) == 0.0 ||
              psu.regs[ORV3_PSU_REG_PSU_OUTPUT_POWER] == 0u,
          "no output without AC");
}

static void test_psu_load_tracking(void)
{
    printf("test_psu_load_tracking\n");

    /* The rack load is an input that moves while the shelf runs. Whatever the
     * facility twin reads back over Modbus has to follow it, or the twin is
     * reporting a number nobody measured. */
    orv3_psu_t psu;

    CHECK(orv3_psu_init(&psu, orv3_psu_address(0, 0), 0), "psu init");

    const orv3_reg_desc_t *pout_desc = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_OUTPUT_POWER);
    const orv3_reg_desc_t *iout_desc = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_OUTPUT_CURRENT);

    CHECK(pout_desc != NULL && iout_desc != NULL, "descriptors present");

    const double loads[] = {5.0, 21.0, 45.0, 12.0};
    double previous = -1.0;

    for (unsigned i = 0; i < sizeof(loads) / sizeof(loads[0]); i++) {
        psu.load_current = loads[i];
        orv3_psu_tick(&psu, 1.0);

        const double iout =
            orv3_decode_value(iout_desc, psu.regs[ORV3_PSU_REG_PSU_OUTPUT_CURRENT]);
        const double pout =
            orv3_decode_value(pout_desc, psu.regs[ORV3_PSU_REG_PSU_OUTPUT_POWER]);

        CHECK(fabs(iout - loads[i]) < 0.05, "iout %.3f follows load %.1f",
              iout, loads[i]);
        CHECK(pout > loads[i] * 45.0 && pout < loads[i] * 52.0,
              "pout %.1f consistent with %.1f A on a 48 V rail", pout, loads[i]);
        CHECK(pout != previous, "pout moved with the load");
        previous = pout;
    }

    /* A rack that stops drawing must report zero, not the last value it saw. */
    psu.load_current = 0.0;
    orv3_psu_tick(&psu, 1.0);
    CHECK(psu.regs[ORV3_PSU_REG_PSU_OUTPUT_POWER] == 0u, "idle rack reads zero");
}

static void test_psu_write_enable_gate(void)
{
    printf("test_psu_write_enable_gate\n");

    orv3_psu_t psu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];
    const uint8_t addr = orv3_psu_address(0, 0);

    CHECK(orv3_psu_init(&psu, addr, 0), "psu init");

    const uint16_t original = psu.regs[ORV3_PSU_REG_VOUT_SETPOINT_H];

    /* Without PSU_Write_Enable armed the setpoint must not move. */
    size_t len = make_write(req, addr, ORV3_PSU_REG_VOUT_SETPOINT_H, 0x4000u);
    size_t rlen = orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));

    CHECK(rlen == 5u && resp[2] == ORV3_MB_EX_ILLEGAL_ADDRESS,
          "setpoint write refused while locked");
    CHECK(psu.regs[ORV3_PSU_REG_VOUT_SETPOINT_H] == original, "setpoint unchanged");

    /* Arm write enable, then the same write must succeed and echo. */
    len = make_write(req, addr, ORV3_PSU_REG_PSU_SETTING_REGISTER, 0x0001u);
    rlen = orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));
    CHECK(rlen == 8u, "write enable echoed, len %zu", rlen);

    len = make_write(req, addr, ORV3_PSU_REG_VOUT_SETPOINT_H, 0x4000u);
    rlen = orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));
    CHECK(rlen == 8u, "setpoint write accepted while armed");
    CHECK(psu.regs[ORV3_PSU_REG_VOUT_SETPOINT_H] == 0x4000u, "setpoint applied");
}

static void test_psu_power_cycle(void)
{
    printf("test_psu_power_cycle\n");

    orv3_psu_t psu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];
    const uint8_t addr = orv3_psu_address(0, 0);

    CHECK(orv3_psu_init(&psu, addr, 0), "psu init");
    psu.load_current = 20.0;
    orv3_psu_tick(&psu, 1.0);
    CHECK(orv3_psu_output_power(&psu) > 0.0, "delivering before cycle");

    const uint16_t cycles_before = psu.regs[ORV3_PSU_REG_AC_POWER_CYCLE_COUNTER];

    /* Power_Cycle_5s is bit 15 of PSU_Setting_Register. */
    const size_t len =
        make_write(req, addr, ORV3_PSU_REG_PSU_SETTING_REGISTER, 0x8000u);

    CHECK(orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp)) == 8u,
          "power cycle accepted");
    CHECK(psu.regs[ORV3_PSU_REG_AC_POWER_CYCLE_COUNTER] == cycles_before + 1u,
          "cycle counter advanced");
    /* The command bit must not latch into the register. */
    CHECK((psu.regs[ORV3_PSU_REG_PSU_SETTING_REGISTER] & 0x8000u) == 0u,
          "command bit self-clears");

    orv3_psu_tick(&psu, 1.0);
    CHECK(orv3_psu_output_power(&psu) == 0.0, "output down during cycle");

    /* After five seconds it must come back. */
    for (int i = 0; i < 6; i++) {
        orv3_psu_tick(&psu, 1.0);
    }
    CHECK(orv3_psu_output_power(&psu) > 0.0, "output restored after cycle");
}

static void test_psu_clear_faults(void)
{
    printf("test_psu_clear_faults\n");

    orv3_psu_t psu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];
    const uint8_t addr = orv3_psu_address(0, 0);

    CHECK(orv3_psu_init(&psu, addr, 0), "psu init");

    orv3_psu_set_alarm(&psu, 11u, true); /* Fan_Alarm. */
    CHECK((psu.regs[ORV3_PSU_REG_GENERAL_ALARM_STATUS_REGISTER] & 0x0800u) != 0u,
          "fan alarm raised");

    /* Clear_Faults_Latch is bit 14. */
    const size_t len =
        make_write(req, addr, ORV3_PSU_REG_PSU_SETTING_REGISTER, 0x4000u);

    CHECK(orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp)) == 8u,
          "clear faults accepted");
    CHECK(psu.regs[ORV3_PSU_REG_GENERAL_ALARM_STATUS_REGISTER] == 0u,
          "alarms cleared");
}

static void test_bbu_handover(void)
{
    printf("test_bbu_handover\n");

    orv3_bbu_t bbu;

    CHECK(orv3_bbu_init(&bbu, orv3_bbu_address(0, 0)), "bbu init");
    CHECK(orv3_bbu_soc_percent(&bbu) == 100u, "starts fully charged");
    CHECK(bbu.state == ORV3_BBU_IDLE, "idle on mains");

    /* Losing mains must move the pack into discharge automatically. */
    bbu.mains_present = false;
    bbu.load_current = 30.0;
    orv3_bbu_tick(&bbu, 1.0);
    CHECK(bbu.state == ORV3_BBU_DISCHARGING, "discharging after mains loss");
    CHECK((bbu.regs[ORV3_BBU_REG_BBU_MODE] & (1u << ORV3_BBU_MODE_DISCHARGE)) != 0u,
          "discharge bit set in BBU_Mode");

    /* Runtime to empty must be finite and consistent with capacity/current:
     * 6 Ah at 30 A is roughly 12 minutes. */
    const uint16_t rte = bbu.regs[ORV3_BBU_REG_RUN_TIME_TO_EMPTY];

    CHECK(rte > 5u && rte < 20u, "run time to empty %u minutes", rte);

    /* Draining for two minutes must visibly consume charge. */
    for (int i = 0; i < 120; i++) {
        orv3_bbu_tick(&bbu, 1.0);
    }
    const uint16_t soc = orv3_bbu_soc_percent(&bbu);

    CHECK(soc < 100u && soc > 60u, "soc fell to %u%%", soc);

    /* Restoring mains must start a recharge and log the discharge event. */
    bbu.mains_present = true;
    orv3_bbu_tick(&bbu, 1.0);
    CHECK(bbu.state == ORV3_BBU_CHARGING, "charging after mains return");
    CHECK(bbu.regs[ORV3_BBU_REG_COUNT_OF_DISCHARGE_EVENTS] == 1u,
          "discharge event logged");
    CHECK((bbu.regs[ORV3_BBU_REG_BBU_MODE] & (1u << ORV3_BBU_MODE_CHARGING)) != 0u,
          "charging bit set");
}

static void test_bbu_full_discharge(void)
{
    printf("test_bbu_full_discharge\n");

    orv3_bbu_t bbu;

    CHECK(orv3_bbu_init(&bbu, orv3_bbu_address(0, 1)), "bbu init");
    bbu.mains_present = false;
    bbu.load_current = 60.0;

    /* Run well past the point of exhaustion. */
    for (int i = 0; i < 3600; i++) {
        orv3_bbu_tick(&bbu, 1.0);
    }

    CHECK(orv3_bbu_soc_percent(&bbu) == 0u, "pack exhausted");
    CHECK((bbu.regs[ORV3_BBU_REG_BBU_STATUS] & 0x0400u) != 0u,
          "pack under-voltage flagged");
    /* State of charge must never go negative and wrap. */
    CHECK(bbu.soc >= 0.0, "soc not negative");
    /* Running flat ends the discharge, so it must be logged as an event even
     * though mains never returned. */
    CHECK(bbu.regs[ORV3_BBU_REG_COUNT_OF_DISCHARGE_EVENTS] == 1u,
          "exhaustion logged one discharge event, got %u",
          bbu.regs[ORV3_BBU_REG_COUNT_OF_DISCHARGE_EVENTS]);
}

static void test_bbu_registers(void)
{
    printf("test_bbu_registers\n");

    orv3_bbu_t bbu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];
    const uint8_t addr = orv3_bbu_address(0, 0);

    CHECK(orv3_bbu_init(&bbu, addr), "bbu init");

    /* Read the eleven cell voltages in one transaction. */
    const size_t len =
        make_read(req, addr, ORV3_BBU_REG_CELL_VOLTAGE1, ORV3_BBU_CELL_COUNT);
    const size_t rlen =
        orv3_modbus_handle_frame(&bbu.slave, req, len, resp, sizeof(resp));

    CHECK(rlen == 3u + ORV3_BBU_CELL_COUNT * 2u + 2u, "cell read length %zu", rlen);
    for (size_t i = 0; i < ORV3_BBU_CELL_COUNT; i++) {
        const uint16_t mv = resp_reg(resp, i);

        CHECK(mv > 3000u && mv < 4200u, "cell %zu at %u mV", i, mv);
    }

    /* Pack voltage must be a 48 V class rail when full. */
    const orv3_reg_desc_t *vdesc = orv3_find_reg(
        orv3_bbu_reg_table, ORV3_BBU_REG_COUNT, ORV3_BBU_REG_BATTERY_VOLTAGE);
    const double pack =
        orv3_decode_value(vdesc, bbu.regs[ORV3_BBU_REG_BATTERY_VOLTAGE]);

    CHECK(pack > 40.0 && pack < 50.0, "pack voltage %.2f V", pack);

    /* Temperatures are decikelvin in the map and must decode to sane Celsius. */
    const orv3_reg_desc_t *tdesc =
        orv3_find_reg(orv3_bbu_reg_table, ORV3_BBU_REG_COUNT, ORV3_BBU_REG_TEMP1);
    const double temp = orv3_decode_value(tdesc, bbu.regs[ORV3_BBU_REG_TEMP1]);

    CHECK(fabs(temp - 25.0) < 0.2, "temp1 %.2f C", temp);
}

static void test_bbu_clear_fault(void)
{
    printf("test_bbu_clear_fault\n");

    orv3_bbu_t bbu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];
    const uint8_t addr = orv3_bbu_address(0, 0);

    CHECK(orv3_bbu_init(&bbu, addr), "bbu init");
    bbu.regs[ORV3_BBU_REG_BBU_STATUS] = 0x0400u;
    bbu.regs[ORV3_BBU_REG_PERMANENT_FAILURES] = 0x0001u;

    const size_t len = make_write(req, addr, ORV3_BBU_REG_BBU_CLEAR_FAULT, 0x0001u);

    CHECK(orv3_modbus_handle_frame(&bbu.slave, req, len, resp, sizeof(resp)) == 8u,
          "clear fault accepted");
    CHECK(bbu.regs[ORV3_BBU_REG_BBU_STATUS] == 0u, "status cleared");
    CHECK(bbu.regs[ORV3_BBU_REG_PERMANENT_FAILURES] == 0u, "permanent cleared");
    CHECK(bbu.regs[ORV3_BBU_REG_BBU_CLEAR_FAULT] == 0u, "command self-clears");
}

static void test_value_codec(void)
{
    printf("test_value_codec\n");

    /* PSU output voltage is Q6.10, so 48 V encodes as 48 * 1024. */
    const orv3_reg_desc_t *vout = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_OUTPUT_VOLTAGE);

    CHECK(vout != NULL && vout->precision == 10u, "vout precision");
    CHECK(orv3_encode_value(vout, 48.0) == 48u * 1024u, "48 V encodes to %u",
          orv3_encode_value(vout, 48.0));
    CHECK(fabs(orv3_decode_value(vout, 48u * 1024u) - 48.0) < 1e-9, "48 V decodes");

    /* Inlet temperature is signed Q8.7, so it must survive going below zero. */
    const orv3_reg_desc_t *tin = orv3_find_reg(
        orv3_psu_reg_table, ORV3_PSU_REG_COUNT, ORV3_PSU_REG_PSU_TEMP0_INLET);

    CHECK(tin != NULL && tin->is_signed, "inlet signed");
    const uint16_t raw_cold = orv3_encode_value(tin, -5.5);

    CHECK(fabs(orv3_decode_value(tin, raw_cold) + 5.5) < 0.01,
          "negative temp round trip %.3f", orv3_decode_value(tin, raw_cold));

    /* BBU temperature is decikelvin: 25 C is 298.15 K, which is exactly 2981.5
     * decikelvin, so the raw value may legitimately round either way. The
     * property that matters is that the round trip stays within half a step. */
    const orv3_reg_desc_t *bt =
        orv3_find_reg(orv3_bbu_reg_table, ORV3_BBU_REG_COUNT, ORV3_BBU_REG_TEMP1);
    const uint16_t raw = orv3_encode_value(bt, 25.0);

    CHECK(raw == 2981u || raw == 2982u, "25 C encodes to %u decikelvin", raw);
    CHECK(fabs(orv3_decode_value(bt, raw) - 25.0) < 0.06, "decikelvin round trip");

    /* Encoding must clamp rather than wrap on absurd input. */
    CHECK(orv3_encode_value(vout, 1.0e9) == 65535u, "clamps high");
    CHECK(orv3_encode_value(vout, -1.0e9) == 0u, "clamps low on unsigned");
}

static void test_write_multiple(void)
{
    printf("test_write_multiple\n");

    orv3_psu_t psu;
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];
    const uint8_t addr = orv3_psu_address(0, 0);

    CHECK(orv3_psu_init(&psu, addr, 0), "psu init");

    /* Write the two Unix time registers in one transaction, as rackmon does
     * for its hourly time sync. */
    uint8_t payload[11];

    put_be16(&payload[0], ORV3_PSU_REG_UNIX_TIME);
    put_be16(&payload[2], 2u);
    payload[4] = 4u;
    put_be16(&payload[5], 0x6500u);
    put_be16(&payload[7], 0x1234u);

    const size_t len =
        make_frame(req, addr, ORV3_MB_FC_WRITE_MULTIPLE, payload, 9u);
    const size_t rlen =
        orv3_modbus_handle_frame(&psu.slave, req, len, resp, sizeof(resp));

    CHECK(rlen == 8u, "write multiple response length %zu", rlen);
    CHECK(psu.regs[ORV3_PSU_REG_UNIX_TIME] == 0x6500u, "high word written");
    CHECK(psu.regs[ORV3_PSU_REG_UNIX_TIME + 1u] == 0x1234u, "low word written");

    /* A range that runs off the end must be rejected atomically, leaving the
     * in-range registers untouched. */
    const uint16_t keep = psu.regs[ORV3_PSU_REG_SPAN - 1u];

    put_be16(&payload[0], (uint16_t)(ORV3_PSU_REG_SPAN - 1u));
    put_be16(&payload[2], 2u);
    payload[4] = 4u;
    put_be16(&payload[5], 0xAAAAu);
    put_be16(&payload[7], 0xBBBBu);

    const size_t len2 =
        make_frame(req, addr, ORV3_MB_FC_WRITE_MULTIPLE, payload, 9u);
    const size_t rlen2 =
        orv3_modbus_handle_frame(&psu.slave, req, len2, resp, sizeof(resp));

    CHECK(rlen2 == 5u && resp[2] == ORV3_MB_EX_ILLEGAL_ADDRESS,
          "straddling write rejected");
    CHECK(psu.regs[ORV3_PSU_REG_SPAN - 1u] == keep,
          "no partial write side effect");
}

static void test_shelf_segment(void)
{
    printf("test_shelf_segment\n");

    /* A full shelf on one wire: six PSUs and six BBUs. Every frame is offered
     * to every node, and exactly one must answer. */
    orv3_psu_t psus[6];
    orv3_bbu_t bbus[6];
    uint8_t req[ORV3_MODBUS_MAX_FRAME];
    uint8_t resp[ORV3_MODBUS_MAX_FRAME];

    for (uint8_t i = 0; i < 6u; i++) {
        CHECK(orv3_psu_init(&psus[i], orv3_psu_address(0, i), i), "psu %u init", i);
        CHECK(orv3_bbu_init(&bbus[i], orv3_bbu_address(0, i)), "bbu %u init", i);
    }

    for (uint8_t target = 0; target < 6u; target++) {
        const size_t len =
            make_read(req, orv3_psu_address(0, target), ORV3_PSU_REG_PROBE, 1u);
        int responders = 0;

        for (uint8_t i = 0; i < 6u; i++) {
            if (orv3_modbus_handle_frame(&psus[i].slave, req, len, resp,
                                         sizeof(resp)) > 0u) {
                responders++;
                CHECK(i == target, "psu %u answered for target %u", i, target);
            }
            if (orv3_modbus_handle_frame(&bbus[i].slave, req, len, resp,
                                         sizeof(resp)) > 0u) {
                responders++;
                CHECK(0, "bbu %u answered a psu frame", i);
            }
        }
        CHECK(responders == 1, "exactly one responder for psu %u, got %d", target,
              responders);
    }

    for (uint8_t target = 0; target < 6u; target++) {
        const size_t len =
            make_read(req, orv3_bbu_address(0, target), ORV3_BBU_REG_PROBE, 1u);
        int responders = 0;

        for (uint8_t i = 0; i < 6u; i++) {
            if (orv3_modbus_handle_frame(&psus[i].slave, req, len, resp,
                                         sizeof(resp)) > 0u) {
                responders++;
                CHECK(0, "psu %u answered a bbu frame", i);
            }
            if (orv3_modbus_handle_frame(&bbus[i].slave, req, len, resp,
                                         sizeof(resp)) > 0u) {
                responders++;
                CHECK(i == target, "bbu %u answered for target %u", i, target);
            }
        }
        CHECK(responders == 1, "exactly one responder for bbu %u, got %d", target,
              responders);
    }
}

int main(void)
{
    printf("ORV3 power-shelf model tests\n\n");

    test_crc();
    test_addressing();
    test_multidrop_silence();
    test_exceptions();
    test_psu_probe_and_identity();
    test_psu_telemetry();
    test_psu_load_tracking();
    test_psu_write_enable_gate();
    test_psu_power_cycle();
    test_psu_clear_faults();
    test_bbu_handover();
    test_bbu_full_discharge();
    test_bbu_registers();
    test_bbu_clear_fault();
    test_value_codec();
    test_write_multiple();
    test_shelf_segment();

    printf("\n%d checks, %d failure(s)\n", checks, failures);
    return failures == 0 ? 0 : 1;
}
