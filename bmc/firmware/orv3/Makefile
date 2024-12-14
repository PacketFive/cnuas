# Cnuas ORV3 power-shelf satellite firmware.
#
# Two targets share one set of sources:
#
#   make test      build and run the host unit tests (no Renode, no MCU)
#   make firmware  build the Cortex-M image Renode loads onto each satellite
#
# `make test` is what CI runs, so the ORV3 register and Modbus behaviour stays
# covered even though CI carries no simulator.

CORE_SRC := src/orv3_regmap.c src/orv3_modbus.c src/orv3_psu.c src/orv3_bbu.c
TARGET_SRC := target/cortex-m/startup.c target/cortex-m/uart.c \
              target/cortex-m/nostdlib.c target/cortex-m/main.c

BUILD := build
INCLUDES := -Iinclude

# --- Host test build -------------------------------------------------------

HOST_CC ?= gcc
HOST_CFLAGS := -std=c99 -Wall -Wextra -Werror -O1 -g $(INCLUDES)
HOST_LDFLAGS := -lm

.PHONY: all test firmware shelfd clean regmap check-regmap

all: test firmware

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/test_orv3: $(CORE_SRC) test/test_orv3.c | $(BUILD)
	$(HOST_CC) $(HOST_CFLAGS) $^ -o $@ $(HOST_LDFLAGS)

test: $(BUILD)/test_orv3
	./$(BUILD)/test_orv3

# --- Host shelf daemon -----------------------------------------------------
#
# The same plant model, register map and Modbus decoder that run on the
# Cortex-M part, linked into a host process that presents the RS-485
# segment on a TCP socket. Nothing about ORv3 behaviour is reimplemented
# here, so a client cannot tell this shelf from the emulated one.

$(BUILD)/orv3_shelfd: $(CORE_SRC) host/orv3_shelfd.c | $(BUILD)
	$(HOST_CC) $(HOST_CFLAGS) -D_GNU_SOURCE $^ -o $@ $(HOST_LDFLAGS) -lpthread

shelfd: $(BUILD)/orv3_shelfd

# --- Cortex-M firmware build ----------------------------------------------

CROSS ?= arm-none-eabi-
TARGET_CC := $(CROSS)gcc
TARGET_OBJCOPY := $(CROSS)objcopy
TARGET_SIZE := $(CROSS)size

TARGET_CFLAGS := -std=c99 -Wall -Wextra -Werror -Os -g \
                 -mcpu=cortex-m3 -mthumb \
                 -ffreestanding -fno-builtin \
                 -ffunction-sections -fdata-sections \
                 $(INCLUDES) -Itarget/cortex-m

TARGET_LDFLAGS := -T target/cortex-m/link.ld -nostartfiles -nostdlib \
                  -Wl,--gc-sections -Wl,-Map=$(BUILD)/cnuas-orv3.map

# libgcc supplies the soft-float helpers the plant model needs; libm supplies
# floor() and fmin(). Neither pulls in a hosted runtime.
TARGET_LIBS := -lm -lgcc

firmware: $(BUILD)/cnuas-orv3.elf

$(BUILD)/cnuas-orv3.elf: $(CORE_SRC) $(TARGET_SRC) target/cortex-m/link.ld | $(BUILD)
	$(TARGET_CC) $(TARGET_CFLAGS) $(CORE_SRC) $(TARGET_SRC) \
	    $(TARGET_LDFLAGS) $(TARGET_LIBS) -o $@
	$(TARGET_SIZE) $@

# --- Register map generation ----------------------------------------------

regmap:
	python3 ../../../scripts/gen-orv3-regmap.py

check-regmap:
	python3 ../../../scripts/gen-orv3-regmap.py --check

clean:
	rm -rf $(BUILD)
