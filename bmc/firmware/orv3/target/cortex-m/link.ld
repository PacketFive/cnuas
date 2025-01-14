/* Linker script for the Cnuas ORV3 satellite MCU (Cortex-M3).
 *
 * Addresses must match bmc/renode/platforms/cnuas-orv3-satellite.repl and
 * target/cortex-m/board.h.
 */

MEMORY
{
    FLASH (rx)  : ORIGIN = 0x00000000, LENGTH = 256K
    SRAM  (rwx) : ORIGIN = 0x20000000, LENGTH = 64K
}

ENTRY(reset_handler)

SECTIONS
{
    .isr_vector : {
        KEEP(*(.isr_vector))
    } > FLASH

    .text : {
        *(.text*)
        *(.rodata*)
        . = ALIGN(4);
    } > FLASH

    _sidata = LOADADDR(.data);

    .data : {
        . = ALIGN(4);
        _sdata = .;
        *(.data*)
        . = ALIGN(4);
        _edata = .;
    } > SRAM AT > FLASH

    .bss : {
        . = ALIGN(4);
        _sbss = .;
        *(.bss*)
        *(COMMON)
        . = ALIGN(4);
        _ebss = .;
    } > SRAM

    /* The heap is unused; the models are statically allocated so the firmware
     * has no dynamic allocation at all. */
    _estack = ORIGIN(SRAM) + LENGTH(SRAM);
}
