/* NS16550 driver. See uart.h. */

#include "uart.h"

#include "board.h"

/* Byte-wide NS16550 register file. */
#define UART_RBR 0x00u /* Receive buffer, read. */
#define UART_THR 0x00u /* Transmit holding, write. */
#define UART_IER 0x01u
#define UART_FCR 0x02u
#define UART_LCR 0x03u
#define UART_LSR 0x05u

#define UART_LSR_DATA_READY 0x01u
#define UART_LSR_THR_EMPTY 0x20u

static volatile uint8_t *const uart = (volatile uint8_t *)ORV3_UART_BASE;

void uart_init(void)
{
    /* 8N1, FIFOs on, interrupts off: the firmware polls, which keeps the
     * main loop trivially deterministic under Renode. */
    uart[UART_IER] = 0x00u;
    uart[UART_FCR] = 0x07u;
    uart[UART_LCR] = 0x03u;
}

bool uart_getc(uint8_t *out)
{
    if ((uart[UART_LSR] & UART_LSR_DATA_READY) == 0u) {
        return false;
    }
    *out = uart[UART_RBR];
    return true;
}

void uart_putc(uint8_t value)
{
    while ((uart[UART_LSR] & UART_LSR_THR_EMPTY) == 0u) {
        /* Spin until the holding register drains. */
    }
    uart[UART_THR] = value;
}

void uart_write(const uint8_t *data, uint32_t len)
{
    for (uint32_t i = 0; i < len; i++) {
        uart_putc(data[i]);
    }
}
