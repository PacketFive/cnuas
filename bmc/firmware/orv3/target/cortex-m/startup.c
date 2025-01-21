/* Reset vector and C runtime bring-up for the Cnuas ORV3 satellite MCU.
 *
 * Bare-metal Cortex-M3. No libc startup, no semihosting.
 */

#include <stdint.h>

extern uint32_t _sidata, _sdata, _edata, _sbss, _ebss, _estack;

int main(void);

static void default_handler(void)
{
    for (;;) {
        /* An unexpected exception parks the core so Renode shows it stopped
         * rather than silently looping through garbage. */
    }
}

void reset_handler(void)
{
    /* Copy initialised data from flash to SRAM. */
    uint32_t *src = &_sidata;
    uint32_t *dst = &_sdata;

    while (dst < &_edata) {
        *dst++ = *src++;
    }

    /* Zero the BSS. */
    for (dst = &_sbss; dst < &_ebss; dst++) {
        *dst = 0u;
    }

    (void)main();

    for (;;) {
        /* main() must not return. */
    }
}

/* Cortex-M3 vector table. Only the entries the firmware can actually take are
 * distinguished; the rest share the parking handler. */
__attribute__((section(".isr_vector"), used))
void (*const vector_table[])(void) = {
    (void (*)(void))(&_estack),
    reset_handler,
    default_handler, /* NMI */
    default_handler, /* HardFault */
    default_handler, /* MemManage */
    default_handler, /* BusFault */
    default_handler, /* UsageFault */
    0, 0, 0, 0,
    default_handler, /* SVCall */
    default_handler, /* DebugMonitor */
    0,
    default_handler, /* PendSV */
    default_handler, /* SysTick */
};
