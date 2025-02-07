/* Host tests for the RMC.
 *
 * Everything here runs without Renode, without QEMU and without a serial port,
 * so CI keeps the framing and decoding honest even though CI carries no
 * simulator. The parts that genuinely need hardware, meaning the transport, are
 * exercised by bmc/scripts/run-rmc.sh against the emulated shelf.
 */

#include "cnuas_rmc.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static unsigned checks;
static unsigned failures;

#define CHECK(cond, what)                                                      \
    do {                                                                       \
        checks++;                                                              \
        if (!(cond)) {                                                         \
            failures++;                                                        \
            printf("  FAIL %s (%s:%d)\n", (what), __FILE__, __LINE__);         \
        }                                                                      \
    } while (0)

static bool close_to(double a, double b)
{
    return fabs(a - b) < 1e-6;
}

static void test_crc(void)
{
    printf("test_crc\n");

    /* Vectors taken from frames the ORV3 firmware answered on the wire. */
    const uint8_t probe[] = {0x01u, 0x03u, 0x00u, 0x00u, 0x00u, 0x01u};
    const uint8_t model[] = {0xC0u, 0x03u, 0x00u, 0x08u, 0x00u, 0x08u};
    const uint8_t bbu[] = {0x40u, 0x03u, 0x00u, 0x7Eu, 0x00u, 0x01u};

    CHECK(cnuas_rmc_crc16(probe, sizeof(probe)) == 0x0A84u, "probe crc");
    CHECK(cnuas_rmc_crc16(model, sizeof(model)) == 0x1FD5u, "model crc");
    CHECK(cnuas_rmc_crc16(bbu, sizeof(bbu)) == 0x03EBu, "bbu crc");
}

static void test_build_read(void)
{
    printf("test_build_read\n");

    uint8_t frame[8];
    const size_t len = cnuas_rmc_build_read(frame, 0xC0u, 8u, 8u);

    CHECK(len == 8u, "read request is eight bytes");

    /* The exact bytes the emulated BMC put on the wire when it read a model. */
    const uint8_t expected[] = {0xC0u, 0x03u, 0x00u, 0x08u,
                                0x00u, 0x08u, 0xD5u, 0x1Fu};

    CHECK(memcmp(frame, expected, sizeof(expected)) == 0, "matches the wire");
}

static void test_parse_read(void)
{
    printf("test_parse_read\n");

    /* The reply the Renode PSU sent back, captured on the segment. */
    const uint8_t reply[] = {0xC0u, 0x03u, 0x10u, 0x43u, 0x4Eu, 0x55u, 0x41u,
                             0x53u, 0x20u, 0x50u, 0x53u, 0x33u, 0x30u, 0x30u,
                             0x30u, 0x20u, 0x20u, 0x20u, 0x20u, 0x53u, 0xC7u};
    uint16_t words[8];

    CHECK(cnuas_rmc_parse_read(reply, sizeof(reply), 0xC0u, 8u, words),
          "accepts a good reply");

    char model[20];

    cnuas_rmc_decode_string(words, 8u, model, sizeof(model));
    CHECK(strcmp(model, "CNUAS PS3000") == 0, "decodes the model string");

    /* A reply from a different unit must be refused, otherwise a slow device
     * answering late would be read as the answer to the next question. */
    uint8_t wrong_unit[sizeof(reply)];

    memcpy(wrong_unit, reply, sizeof(reply));
    wrong_unit[0] = 0xC1u;
    CHECK(!cnuas_rmc_parse_read(wrong_unit, sizeof(reply), 0xC0u, 8u, words),
          "refuses another unit");

    uint8_t corrupt[sizeof(reply)];

    memcpy(corrupt, reply, sizeof(reply));
    corrupt[5] ^= 0xFFu;
    CHECK(!cnuas_rmc_parse_read(corrupt, sizeof(reply), 0xC0u, 8u, words),
          "refuses a bad crc");

    CHECK(!cnuas_rmc_parse_read(reply, sizeof(reply) - 1u, 0xC0u, 8u, words),
          "refuses a short frame");
}

static void test_decode_value(void)
{
    printf("test_decode_value\n");

    /* Q10 volts: the shelf reported 47.958 V as 0x BFD5. */
    CHECK(close_to(cnuas_rmc_decode_value(0xBFD5u, 10u, 1.0, 0.0, false),
                   49109.0 / 1024.0),
          "q10 output voltage");

    /* Q6 amps: 21.0 A. */
    CHECK(close_to(cnuas_rmc_decode_value(21u * 64u, 6u, 1.0, 0.0, false), 21.0),
          "q6 output current");

    /* Q7 signed inlet temperature, below freezing. */
    CHECK(close_to(cnuas_rmc_decode_value(0xFF80u, 7u, 1.0, 0.0, true), -1.0),
          "signed inlet temperature");

    /* BBU decikelvin to Celsius. */
    CHECK(close_to(cnuas_rmc_decode_value(2981u, 0u, 0.1, -273.15, false),
                   298.1 - 273.15),
          "decikelvin to celsius");

    /* BBU pack voltage in millivolts. */
    CHECK(close_to(cnuas_rmc_decode_value(52000u, 0u, 0.001, 0.0, false), 52.0),
          "millivolts to volts");
}

static void test_decode_string(void)
{
    printf("test_decode_string\n");

    const uint16_t words[] = {0x4142u, 0x4320u, 0x2020u};
    char out[16];

    cnuas_rmc_decode_string(words, 3u, out, sizeof(out));
    CHECK(strcmp(out, "ABC") == 0, "strips the padding");

    /* A buffer too small must still leave a terminated string. */
    char tiny[3];

    cnuas_rmc_decode_string(words, 3u, tiny, sizeof(tiny));
    CHECK(tiny[sizeof(tiny) - 1u] == '\0' || strlen(tiny) < sizeof(tiny),
          "stays inside a small buffer");
}

static void test_json(void)
{
    printf("test_json\n");

    cnuas_shelf_reading_t shelf;

    memset(&shelf, 0, sizeof(shelf));
    shelf.psu_present = 2u;
    shelf.bbu_present = 1u;
    shelf.total_output_watts = 2000.0;
    shelf.total_input_watts = 2100.0;
    shelf.efficiency = 100.0 * 2000.0 / 2100.0;
    shelf.psu[0].present = true;
    shelf.psu[0].unit = 0xC0u;
    shelf.psu[0].volts = 47.958;
    strcpy(shelf.psu[0].model, "CNUAS PS3000");
    shelf.bbu[0].present = true;
    shelf.bbu[0].unit = 0x40u;
    strcpy(shelf.bbu[0].model, "CNUAS BBU3000");

    char json[8192];
    const size_t len = cnuas_rmc_to_json(&shelf, json, sizeof(json));

    CHECK(len > 0u, "renders");
    CHECK(json[len - 1u] == '\n', "one line");
    CHECK(strstr(json, "\"psuPresent\":2") != NULL, "carries the psu count");
    CHECK(strstr(json, "\"model\":\"CNUAS PS3000\"") != NULL, "carries a model");
    CHECK(strstr(json, "\"efficiencyPercent\":95.24") != NULL, "carries efficiency");

    /* Six PSUs and six BBUs are always present in the document, whether or not
     * the slots answered, so a consumer can index by slot. */
    unsigned slots = 0u;

    for (const char *at = json; (at = strstr(at, "\"slot\":")) != NULL; at++) {
        slots++;
    }

    CHECK(slots == 12u, "every slot is reported");

    /* A buffer that cannot hold the document must report failure rather than
     * hand back a truncated one that a parser would reject. */
    char small[64];

    CHECK(cnuas_rmc_to_json(&shelf, small, sizeof(small)) == 0u,
          "refuses to truncate");
}

int main(void)
{
    test_crc();
    test_build_read();
    test_parse_read();
    test_decode_value();
    test_decode_string();
    test_json();

    printf("\n%u checks, %u failure(s)\n", checks, failures);
    return failures == 0u ? 0 : 1;
}
