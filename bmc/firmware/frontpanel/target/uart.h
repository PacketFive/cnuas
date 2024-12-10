// SPDX-License-Identifier: Apache-2.0
#ifndef CNUAS_FRONTPANEL_UART_H
#define CNUAS_FRONTPANEL_UART_H

#include <stdbool.h>
#include <stdint.h>

void uart_init(void);
bool uart_getc(uint8_t *out);
void uart_putc(uint8_t value);
void uart_write(const uint8_t *data, uint32_t len);

#endif
