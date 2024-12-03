// SPDX-License-Identifier: Apache-2.0
#include "frontpanel.h"
#include "uart.h"

#include <stddef.h>
#include <stdint.h>

int main(void)
{
    cnuas_fp_state_t state;
    cnuas_fp_parser_t parser;
    uint8_t frame[CNUAS_FP_MAX_FRAME];
    uint8_t response[CNUAS_FP_MAX_FRAME];
    size_t frame_len = 0u;

    cnuas_fp_init(&state);
    cnuas_fp_parser_init(&parser);
    uart_init();

    for (;;) {
        uint8_t byte;

        if (!uart_getc(&byte)) {
            continue;
        }
        if (!cnuas_fp_parser_push(&parser, byte, frame, &frame_len)) {
            continue;
        }

        const size_t response_len = cnuas_fp_handle(
            &state, frame, frame_len, response, sizeof(response));
        if (response_len != 0u) {
            uart_write(response, (uint32_t)response_len);
        }
    }
}
