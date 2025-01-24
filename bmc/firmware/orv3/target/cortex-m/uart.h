/* Minimal NS16550 UART driver for the Cnuas ORV3 satellite firmware.
 *
 * The Renode platform exposes a byte-wide NS16550, which is the smallest
 * credible UART to drive from bare metal and keeps the firmware free of any
 * vendor HAL.
 */

#ifndef CNUAS_ORV3_UART_H
#define CNUAS_ORV3_UART_H

#include <stdbool.h>
#include <stdint.h>

void uart_init(void);

/* Non-blocking receive. Returns false when no byte is waiting. */
bool uart_getc(uint8_t *out);

/* Blocking transmit of one byte. */
void uart_putc(uint8_t value);

/* Blocking transmit of a buffer. */
void uart_write(const uint8_t *data, uint32_t len);

#endif /* CNUAS_ORV3_UART_H */
