# SPDX-License-Identifier: Apache-2.0
CORE_SRC := src/frontpanel.c
TARGET_SRC := target/startup.c target/uart.c target/nostdlib.c target/main.c
BUILD := build
INCLUDES := -Iinclude

HOST_CC ?= gcc
HOST_CFLAGS := -std=c99 -Wall -Wextra -Werror -O1 -g $(INCLUDES)

CROSS ?= arm-none-eabi-
TARGET_CC := $(CROSS)gcc
TARGET_SIZE := $(CROSS)size
TARGET_CFLAGS := -std=c99 -Wall -Wextra -Werror -Os -g \
                 -mcpu=cortex-m0 -mthumb -ffreestanding -fno-builtin \
                 -ffunction-sections -fdata-sections $(INCLUDES) -Itarget
TARGET_LDFLAGS := -T target/link.ld -nostartfiles -nostdlib \
                  -Wl,--gc-sections -Wl,-Map=$(BUILD)/cnuas-frontpanel.map

.PHONY: all test firmware clean

all: test firmware

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/test_frontpanel: $(CORE_SRC) test/test_frontpanel.c | $(BUILD)
	$(HOST_CC) $(HOST_CFLAGS) $^ -o $@

test: $(BUILD)/test_frontpanel
	./$(BUILD)/test_frontpanel

$(BUILD)/cnuas-frontpanel.elf: $(CORE_SRC) $(TARGET_SRC) target/link.ld | $(BUILD)
	$(TARGET_CC) $(TARGET_CFLAGS) $(CORE_SRC) $(TARGET_SRC) \
	    $(TARGET_LDFLAGS) -lgcc -o $@
	$(TARGET_SIZE) $@

firmware: $(BUILD)/cnuas-frontpanel.elf

clean:
	rm -rf $(BUILD)
