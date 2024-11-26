// SPDX-License-Identifier: Apache-2.0
#ifndef CNUAS_FRONTPANEL_H
#define CNUAS_FRONTPANEL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define CNUAS_FP_SOF 0xA5u
#define CNUAS_FP_VERSION 1u
#define CNUAS_FP_MAX_PAYLOAD 8u
#define CNUAS_FP_MAX_FRAME (6u + CNUAS_FP_MAX_PAYLOAD)

enum cnuas_fp_command {
    CNUAS_FP_CMD_PING = 0x01u,
    CNUAS_FP_CMD_GET_STATUS = 0x02u,
    CNUAS_FP_CMD_SET_LEDS = 0x03u,
    CNUAS_FP_CMD_INJECT_BUTTON = 0x04u,
    CNUAS_FP_CMD_RESPONSE = 0x80u,
};

enum cnuas_fp_status {
    CNUAS_FP_OK = 0u,
    CNUAS_FP_BAD_COMMAND = 1u,
    CNUAS_FP_BAD_LENGTH = 2u,
    CNUAS_FP_BAD_VALUE = 3u,
};

enum cnuas_fp_led {
    CNUAS_FP_LED_POWER = 1u << 0,
    CNUAS_FP_LED_IDENTIFY = 1u << 1,
    CNUAS_FP_LED_FAULT = 1u << 2,
    CNUAS_FP_LED_ALL = CNUAS_FP_LED_POWER | CNUAS_FP_LED_IDENTIFY |
                       CNUAS_FP_LED_FAULT,
};

enum cnuas_fp_button {
    CNUAS_FP_BUTTON_POWER = 1u << 0,
    CNUAS_FP_BUTTON_IDENTIFY = 1u << 1,
    CNUAS_FP_BUTTON_SERVICE = 1u << 2,
    CNUAS_FP_BUTTON_ALL = CNUAS_FP_BUTTON_POWER |
                          CNUAS_FP_BUTTON_IDENTIFY |
                          CNUAS_FP_BUTTON_SERVICE,
};

typedef struct {
    uint8_t leds;
    uint8_t buttons;
    uint8_t button_events;
} cnuas_fp_state_t;

typedef struct {
    uint8_t data[CNUAS_FP_MAX_FRAME];
    size_t used;
    size_t expected;
} cnuas_fp_parser_t;

uint8_t cnuas_fp_crc8(const uint8_t *data, size_t len);
void cnuas_fp_init(cnuas_fp_state_t *state);
void cnuas_fp_parser_init(cnuas_fp_parser_t *parser);

/* Adds one UART byte. A complete CRC-valid frame is copied to frame and true
 * is returned; malformed input is discarded and the parser resynchronises at
 * the next start byte. */
bool cnuas_fp_parser_push(cnuas_fp_parser_t *parser, uint8_t byte,
                          uint8_t *frame, size_t *frame_len);

/* Handles one complete request and returns the response frame length. */
size_t cnuas_fp_handle(cnuas_fp_state_t *state, const uint8_t *request,
                       size_t request_len, uint8_t *response,
                       size_t response_cap);

#endif
