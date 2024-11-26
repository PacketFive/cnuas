// SPDX-License-Identifier: Apache-2.0
#include "frontpanel.h"

#include <string.h>

uint8_t cnuas_fp_crc8(const uint8_t *data, size_t len)
{
    uint8_t crc = 0u;

    for (size_t i = 0u; i < len; i++) {
        crc ^= data[i];
        for (unsigned bit = 0u; bit < 8u; bit++) {
            crc = (crc & 0x80u) != 0u ? (uint8_t)((crc << 1) ^ 0x07u)
                                      : (uint8_t)(crc << 1);
        }
    }

    return crc;
}

void cnuas_fp_init(cnuas_fp_state_t *state)
{
    memset(state, 0, sizeof(*state));
}

void cnuas_fp_parser_init(cnuas_fp_parser_t *parser)
{
    memset(parser, 0, sizeof(*parser));
}

static void parser_restart(cnuas_fp_parser_t *parser, uint8_t byte)
{
    parser->used = 0u;
    parser->expected = 0u;
    if (byte == CNUAS_FP_SOF) {
        parser->data[parser->used++] = byte;
    }
}

bool cnuas_fp_parser_push(cnuas_fp_parser_t *parser, uint8_t byte,
                          uint8_t *frame, size_t *frame_len)
{
    if (parser->used == 0u) {
        parser_restart(parser, byte);
        return false;
    }

    if (parser->used >= sizeof(parser->data)) {
        parser_restart(parser, byte);
        return false;
    }

    parser->data[parser->used++] = byte;

    if (parser->used == 5u) {
        const uint8_t payload_len = parser->data[4];

        if (parser->data[1] != CNUAS_FP_VERSION ||
            payload_len > CNUAS_FP_MAX_PAYLOAD) {
            parser_restart(parser, byte);
            return false;
        }
        parser->expected = 6u + payload_len;
    }

    if (parser->expected == 0u || parser->used < parser->expected) {
        return false;
    }

    const bool valid =
        cnuas_fp_crc8(&parser->data[1], parser->expected - 2u) ==
        parser->data[parser->expected - 1u];

    if (valid) {
        memcpy(frame, parser->data, parser->expected);
        *frame_len = parser->expected;
    }

    parser->used = 0u;
    parser->expected = 0u;
    return valid;
}

static size_t response(uint8_t sequence, uint8_t command,
                       const uint8_t *payload, uint8_t payload_len,
                       uint8_t *out, size_t cap)
{
    const size_t frame_len = 6u + payload_len;

    if (cap < frame_len || payload_len > CNUAS_FP_MAX_PAYLOAD) {
        return 0u;
    }

    out[0] = CNUAS_FP_SOF;
    out[1] = CNUAS_FP_VERSION;
    out[2] = sequence;
    out[3] = command | CNUAS_FP_CMD_RESPONSE;
    out[4] = payload_len;
    memcpy(&out[5], payload, payload_len);
    out[frame_len - 1u] = cnuas_fp_crc8(&out[1], frame_len - 2u);
    return frame_len;
}

size_t cnuas_fp_handle(cnuas_fp_state_t *state, const uint8_t *request,
                       size_t request_len, uint8_t *out, size_t cap)
{
    uint8_t payload[1u + CNUAS_FP_MAX_PAYLOAD] = {CNUAS_FP_OK};

    if (request_len < 6u || request[0] != CNUAS_FP_SOF ||
        request[1] != CNUAS_FP_VERSION ||
        request_len != (size_t)(6u + request[4]) ||
        cnuas_fp_crc8(&request[1], request_len - 2u) !=
            request[request_len - 1u]) {
        return 0u;
    }

    const uint8_t command = request[3];
    const uint8_t len = request[4];
    uint8_t response_len = 1u;

    switch (command) {
    case CNUAS_FP_CMD_PING:
        if (len != 0u) {
            payload[0] = CNUAS_FP_BAD_LENGTH;
            break;
        }
        payload[1] = CNUAS_FP_VERSION;
        payload[2] = CNUAS_FP_LED_ALL;
        payload[3] = CNUAS_FP_BUTTON_ALL;
        response_len = 4u;
        break;

    case CNUAS_FP_CMD_GET_STATUS:
        if (len != 0u) {
            payload[0] = CNUAS_FP_BAD_LENGTH;
            break;
        }
        payload[1] = state->leds;
        payload[2] = state->buttons;
        payload[3] = state->button_events;
        state->button_events = 0u;
        response_len = 4u;
        break;

    case CNUAS_FP_CMD_SET_LEDS:
        if (len != 2u) {
            payload[0] = CNUAS_FP_BAD_LENGTH;
            break;
        }
        if ((request[5] & ~CNUAS_FP_LED_ALL) != 0u ||
            (request[6] & ~CNUAS_FP_LED_ALL) != 0u) {
            payload[0] = CNUAS_FP_BAD_VALUE;
            break;
        }
        state->leds =
            (uint8_t)((state->leds & ~request[5]) | (request[6] & request[5]));
        payload[1] = state->leds;
        response_len = 2u;
        break;

    case CNUAS_FP_CMD_INJECT_BUTTON:
        if (len != 2u) {
            payload[0] = CNUAS_FP_BAD_LENGTH;
            break;
        }
        if (request[5] == 0u ||
            (request[5] & ~CNUAS_FP_BUTTON_ALL) != 0u ||
            request[6] > 1u) {
            payload[0] = CNUAS_FP_BAD_VALUE;
            break;
        }
        if (request[6] != 0u) {
            state->button_events |= (uint8_t)(request[5] & ~state->buttons);
            state->buttons |= request[5];
        } else {
            state->buttons &= (uint8_t)~request[5];
        }
        payload[1] = state->buttons;
        response_len = 2u;
        break;

    default:
        payload[0] = CNUAS_FP_BAD_COMMAND;
        break;
    }

    return response(request[2], command, payload, response_len, out, cap);
}
