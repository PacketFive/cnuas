// SPDX-License-Identifier: Apache-2.0
#include "frontpanel.h"

#include <stdio.h>
#include <string.h>

static unsigned checks;
static unsigned failures;

#define CHECK(condition, message)                                               \
    do {                                                                        \
        checks++;                                                               \
        if (!(condition)) {                                                     \
            failures++;                                                         \
            fprintf(stderr, "FAIL line %d: %s\n", __LINE__, message);           \
        }                                                                       \
    } while (0)

static size_t request(uint8_t sequence, uint8_t command, const uint8_t *payload,
                      uint8_t payload_len, uint8_t *out)
{
    const size_t len = 6u + payload_len;

    out[0] = CNUAS_FP_SOF;
    out[1] = CNUAS_FP_VERSION;
    out[2] = sequence;
    out[3] = command;
    out[4] = payload_len;
    memcpy(&out[5], payload, payload_len);
    out[len - 1u] = cnuas_fp_crc8(&out[1], len - 2u);
    return len;
}

static void check_response(const uint8_t *frame, size_t len, uint8_t sequence,
                           uint8_t command, uint8_t status)
{
    CHECK(len >= 7u, "response has status");
    CHECK(frame[0] == CNUAS_FP_SOF, "response SOF");
    CHECK(frame[1] == CNUAS_FP_VERSION, "response version");
    CHECK(frame[2] == sequence, "response sequence");
    CHECK(frame[3] == (uint8_t)(command | CNUAS_FP_CMD_RESPONSE),
          "response command");
    CHECK(frame[5] == status, "response status");
    CHECK(cnuas_fp_crc8(&frame[1], len - 2u) == frame[len - 1u],
          "response CRC");
}

static void test_crc_and_parser(void)
{
    static const uint8_t text[] = "123456789";
    uint8_t req[CNUAS_FP_MAX_FRAME];
    uint8_t parsed[CNUAS_FP_MAX_FRAME];
    size_t parsed_len = 0u;
    cnuas_fp_parser_t parser;

    CHECK(cnuas_fp_crc8(text, sizeof(text) - 1u) == 0xF4u,
          "CRC-8 check vector");

    const size_t req_len = request(7u, CNUAS_FP_CMD_PING, NULL, 0u, req);
    cnuas_fp_parser_init(&parser);
    CHECK(!cnuas_fp_parser_push(&parser, 0x00u, parsed, &parsed_len),
          "parser ignores noise");
    for (size_t i = 0u; i < req_len - 1u; i++) {
        CHECK(!cnuas_fp_parser_push(&parser, req[i], parsed, &parsed_len),
              "parser waits for complete frame");
    }
    CHECK(cnuas_fp_parser_push(&parser, req[req_len - 1u], parsed, &parsed_len),
          "parser accepts valid frame");
    CHECK(parsed_len == req_len, "parser length");
    CHECK(memcmp(req, parsed, req_len) == 0, "parser frame contents");

    req[req_len - 1u] ^= 1u;
    cnuas_fp_parser_init(&parser);
    for (size_t i = 0u; i < req_len; i++) {
        CHECK(!cnuas_fp_parser_push(&parser, req[i], parsed, &parsed_len),
              "parser rejects bad CRC");
    }
}

static void test_commands(void)
{
    cnuas_fp_state_t state;
    uint8_t req[CNUAS_FP_MAX_FRAME];
    uint8_t resp[CNUAS_FP_MAX_FRAME];
    size_t req_len;
    size_t resp_len;

    cnuas_fp_init(&state);
    CHECK(state.leds == 0u && state.buttons == 0u &&
              state.button_events == 0u,
          "initial state");

    req_len = request(1u, CNUAS_FP_CMD_PING, NULL, 0u, req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 1u, CNUAS_FP_CMD_PING, CNUAS_FP_OK);
    CHECK(resp[4] == 4u, "ping payload length");
    CHECK(resp[6] == CNUAS_FP_VERSION, "ping reports protocol version");
    CHECK(resp[7] == CNUAS_FP_LED_ALL, "ping reports LEDs");
    CHECK(resp[8] == CNUAS_FP_BUTTON_ALL, "ping reports buttons");

    const uint8_t leds[] = {
        CNUAS_FP_LED_POWER | CNUAS_FP_LED_IDENTIFY,
        CNUAS_FP_LED_POWER | CNUAS_FP_LED_IDENTIFY,
    };
    req_len = request(2u, CNUAS_FP_CMD_SET_LEDS, leds, sizeof(leds), req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 2u, CNUAS_FP_CMD_SET_LEDS, CNUAS_FP_OK);
    CHECK(state.leds == leds[1], "LEDs set");
    CHECK(resp[6] == leds[1], "LED response state");

    const uint8_t clear_identify[] = {CNUAS_FP_LED_IDENTIFY, 0u};
    req_len = request(3u, CNUAS_FP_CMD_SET_LEDS, clear_identify,
                      sizeof(clear_identify), req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 3u, CNUAS_FP_CMD_SET_LEDS, CNUAS_FP_OK);
    CHECK(state.leds == CNUAS_FP_LED_POWER, "masked LED update");

    const uint8_t press[] = {CNUAS_FP_BUTTON_SERVICE, 1u};
    req_len =
        request(4u, CNUAS_FP_CMD_INJECT_BUTTON, press, sizeof(press), req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 4u, CNUAS_FP_CMD_INJECT_BUTTON, CNUAS_FP_OK);
    CHECK(state.buttons == CNUAS_FP_BUTTON_SERVICE, "button level set");
    CHECK(state.button_events == CNUAS_FP_BUTTON_SERVICE, "press latched");

    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    CHECK(state.button_events == CNUAS_FP_BUTTON_SERVICE,
          "held button does not relatch");
    CHECK(resp_len != 0u, "held button response");

    req_len = request(5u, CNUAS_FP_CMD_GET_STATUS, NULL, 0u, req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 5u, CNUAS_FP_CMD_GET_STATUS, CNUAS_FP_OK);
    CHECK(resp[6] == CNUAS_FP_LED_POWER, "status LED state");
    CHECK(resp[7] == CNUAS_FP_BUTTON_SERVICE, "status button level");
    CHECK(resp[8] == CNUAS_FP_BUTTON_SERVICE, "status button event");
    CHECK(state.button_events == 0u, "status clears events");

    const uint8_t release[] = {CNUAS_FP_BUTTON_SERVICE, 0u};
    req_len =
        request(6u, CNUAS_FP_CMD_INJECT_BUTTON, release, sizeof(release), req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 6u, CNUAS_FP_CMD_INJECT_BUTTON, CNUAS_FP_OK);
    CHECK(state.buttons == 0u, "button released");
}

static void test_errors(void)
{
    cnuas_fp_state_t state;
    uint8_t req[CNUAS_FP_MAX_FRAME];
    uint8_t resp[CNUAS_FP_MAX_FRAME];
    size_t req_len;
    size_t resp_len;

    cnuas_fp_init(&state);

    req_len = request(9u, 0x40u, NULL, 0u, req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 9u, 0x40u, CNUAS_FP_BAD_COMMAND);

    const uint8_t short_led[] = {CNUAS_FP_LED_POWER};
    req_len =
        request(10u, CNUAS_FP_CMD_SET_LEDS, short_led, sizeof(short_led), req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 10u, CNUAS_FP_CMD_SET_LEDS,
                   CNUAS_FP_BAD_LENGTH);

    const uint8_t invalid_led[] = {0x80u, 0x80u};
    req_len = request(11u, CNUAS_FP_CMD_SET_LEDS, invalid_led,
                      sizeof(invalid_led), req);
    resp_len = cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp));
    check_response(resp, resp_len, 11u, CNUAS_FP_CMD_SET_LEDS,
                   CNUAS_FP_BAD_VALUE);

    req[req_len - 1u] ^= 0x80u;
    CHECK(cnuas_fp_handle(&state, req, req_len, resp, sizeof(resp)) == 0u,
          "handler rejects bad CRC");
    CHECK(cnuas_fp_handle(&state, req, req_len, resp, 2u) == 0u,
          "handler rejects invalid request before capacity");
}

int main(void)
{
    printf("Cnuas front-panel firmware tests\n\n");
    test_crc_and_parser();
    test_commands();
    test_errors();
    printf("\n%u checks, %u failures\n", checks, failures);
    return failures == 0u ? 0 : 1;
}
