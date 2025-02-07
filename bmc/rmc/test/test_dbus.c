/* Host tests for the D-Bus marshaller.
 *
 * The wire format is entirely a matter of alignment and length prefixes, and
 * getting either wrong produces a message the bus daemon disconnects the
 * sender over, with no useful diagnostic. These vectors are derived by hand
 * from the specification's alignment rules, so a mistake in the encoder shows
 * up here rather than as a dropped connection on a BMC.
 */

#include "cnuas_dbus.h"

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

static void test_string(void)
{
    printf("test_string\n");

    uint8_t buf[64];
    cnuas_dbus_writer_t w;

    cnuas_dbus_w_init(&w, buf, sizeof(buf));
    cnuas_dbus_w_string(&w, "foo");

    /* Length word, the characters, and the terminating nul that is part of the
     * encoding but not of the length. */
    const uint8_t expect[] = {0x03u, 0x00u, 0x00u, 0x00u,
                              'f',   'o',   'o',   0x00u};

    CHECK(w.len == sizeof(expect), "string length");
    CHECK(memcmp(buf, expect, sizeof(expect)) == 0, "string bytes");
    CHECK(!w.overflow, "string did not overflow");
}

static void test_alignment(void)
{
    printf("test_alignment\n");

    uint8_t buf[64];
    cnuas_dbus_writer_t w;

    cnuas_dbus_w_init(&w, buf, sizeof(buf));
    cnuas_dbus_w_byte(&w, 0x2Au);
    cnuas_dbus_w_u32(&w, 0x11223344u);

    CHECK(w.len == 8u, "byte then u32 occupies eight bytes");
    CHECK(buf[1] == 0u && buf[2] == 0u && buf[3] == 0u, "padding is zeroed");
    CHECK(buf[4] == 0x44u && buf[7] == 0x11u, "u32 is little endian");

    cnuas_dbus_w_init(&w, buf, sizeof(buf));
    cnuas_dbus_w_byte(&w, 1u);
    cnuas_dbus_w_double(&w, 1.0);

    CHECK(w.len == 16u, "byte then double occupies sixteen bytes");
}

static void test_array_of_strings(void)
{
    printf("test_array_of_strings\n");

    uint8_t buf[64];
    cnuas_dbus_writer_t w;

    cnuas_dbus_w_init(&w, buf, sizeof(buf));

    const cnuas_dbus_array_t array = cnuas_dbus_w_array_begin(&w, 4u);

    cnuas_dbus_w_string(&w, "a");
    cnuas_dbus_w_string(&w, "bc");
    cnuas_dbus_w_array_end(&w, array);

    /* "a" is six bytes from offset four; "bc" realigns to offset twelve and
     * runs seven bytes, so the elements span fifteen bytes in total. */
    CHECK(w.len == 19u, "array total length");
    CHECK(buf[0] == 15u && buf[1] == 0u, "array length counts elements only");
}

static void test_dict_of_variants(void)
{
    printf("test_dict_of_variants\n");

    uint8_t buf[64];
    cnuas_dbus_writer_t w;

    cnuas_dbus_w_init(&w, buf, sizeof(buf));

    const cnuas_dbus_array_t array = cnuas_dbus_w_array_begin(&w, 8u);

    cnuas_dbus_w_dict_double(&w, "Value", 1.5);
    cnuas_dbus_w_array_end(&w, array);

    /* The entry starts at eight, the key runs to eighteen, the variant
     * signature to twenty one, and the double realigns to twenty four. */
    CHECK(w.len == 32u, "a{sv} with one double is thirty two bytes");
    CHECK(buf[0] == 24u, "dictionary length excludes leading padding");
    CHECK(buf[18] == 1u && buf[19] == 'd', "variant carries its signature");
}

static void test_overflow_is_sticky(void)
{
    printf("test_overflow_is_sticky\n");

    uint8_t buf[8];
    cnuas_dbus_writer_t w;

    cnuas_dbus_w_init(&w, buf, sizeof(buf));
    cnuas_dbus_w_string(&w, "far too long for the buffer");

    CHECK(w.overflow, "overflow is reported");

    cnuas_dbus_w_byte(&w, 1u);

    CHECK(w.overflow, "overflow stays set");
    CHECK(w.len <= sizeof(buf), "nothing was written past the end");
}

static void test_reader_round_trip(void)
{
    printf("test_reader_round_trip\n");

    uint8_t buf[64];
    cnuas_dbus_writer_t w;

    cnuas_dbus_w_init(&w, buf, sizeof(buf));
    cnuas_dbus_w_string(&w, "xyz.openbmc_project.Sensor.Value");
    cnuas_dbus_w_string(&w, "Value");
    cnuas_dbus_w_signature(&w, "a{sv}");
    cnuas_dbus_w_u32(&w, 0xDEADBEEFu);

    cnuas_dbus_reader_t r;

    cnuas_dbus_r_init(&r, buf, w.len);

    CHECK(strcmp(cnuas_dbus_r_string(&r), "xyz.openbmc_project.Sensor.Value") ==
              0,
          "first string round trips");
    CHECK(strcmp(cnuas_dbus_r_string(&r), "Value") == 0,
          "second string round trips");
    CHECK(strcmp(cnuas_dbus_r_signature(&r), "a{sv}") == 0,
          "signature round trips");
    CHECK(cnuas_dbus_r_u32(&r) == 0xDEADBEEFu, "u32 round trips");
    CHECK(!r.error, "reader stayed in bounds");
}

static void test_reader_rejects_truncation(void)
{
    printf("test_reader_rejects_truncation\n");

    const uint8_t truncated[] = {0x10u, 0x00u, 0x00u, 0x00u, 'a', 'b'};

    cnuas_dbus_reader_t r;

    cnuas_dbus_r_init(&r, truncated, sizeof(truncated));
    (void)cnuas_dbus_r_string(&r);

    CHECK(r.error, "a string longer than the buffer is an error");
}

int main(void)
{
    test_string();
    test_alignment();
    test_array_of_strings();
    test_dict_of_variants();
    test_overflow_is_sticky();
    test_reader_round_trip();
    test_reader_rejects_truncation();

    printf("\n%u checks, %u failure(s)\n", checks, failures);
    return failures == 0u ? 0 : 1;
}
