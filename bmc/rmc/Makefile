# Cnuas rack management controller.
#
#   make test       build and run the host unit tests
#   make host       build the daemon and CLI for this machine
#   make bmc        cross build both, statically linked, for the ARM BMC
#   make install    stage the binaries and the unit under DESTDIR (Yocto)
#
# The BMC rootfs is a stock OpenBMC image with no package manager, so the
# binaries are copied in rather than installed. Static linking is what makes
# that possible without matching the image's libc.

SRC := src/transport.c src/rtu.c src/shelf.c src/dbus.c src/sensors.c
INCLUDES := -Iinclude

BUILD := build
BMC_BUILD := build/arm

CC ?= gcc

# A build driven from outside, meaning bitbake, supplies its own CFLAGS and
# LDFLAGS on the command line, and a command line assignment beats anything
# the makefile sets. The flags this code actually requires are therefore
# appended with override, and -Werror is left in the default value only: our
# warnings should not fail somebody else's build on a compiler we have not
# seen.
CFLAGS ?= -O2 -g -Werror
override CFLAGS += -std=c99 -D_GNU_SOURCE -Wall -Wextra $(INCLUDES)
override LDLIBS += -lm -lpthread

DESTDIR ?=
prefix ?= /usr
bindir ?= $(prefix)/bin
systemd_system_unitdir ?= /lib/systemd/system

CROSS ?= arm-linux-gnueabihf-
BMC_CC := $(CROSS)gcc
BMC_CFLAGS := -std=c99 -D_GNU_SOURCE -Wall -Wextra -Werror -Os $(INCLUDES)
BMC_LDFLAGS := -static -lm -lpthread

.PHONY: all test host bmc install clean

all: test host

$(BUILD):
	mkdir -p $(BUILD)

$(BMC_BUILD):
	mkdir -p $(BMC_BUILD)

# --- Host ------------------------------------------------------------------

$(BUILD)/test-rmc: $(SRC) test/test_rmc.c | $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) $^ $(LDLIBS) -o $@

$(BUILD)/test-dbus: src/dbus.c test/test_dbus.c | $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) $^ $(LDLIBS) -o $@

test: $(BUILD)/test-rmc $(BUILD)/test-dbus
	./$(BUILD)/test-rmc
	./$(BUILD)/test-dbus

$(BUILD)/cnuas-rackmond: $(SRC) src/rackmond.c | $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) $^ $(LDLIBS) -o $@

$(BUILD)/cnuas-rackmon: src/rackmoncli.c | $(BUILD)
	$(CC) $(CFLAGS) $(LDFLAGS) $^ -o $@

host: $(BUILD)/cnuas-rackmond $(BUILD)/cnuas-rackmon

# Used by the cnuas-rackmond recipe. The dev path onto a running BMC is still
# a copy of the static build, because a stock image has no package manager.
install: host
	install -d $(DESTDIR)$(bindir)
	install -m 0755 $(BUILD)/cnuas-rackmond $(DESTDIR)$(bindir)/cnuas-rackmond
	install -m 0755 $(BUILD)/cnuas-rackmon $(DESTDIR)$(bindir)/cnuas-rackmon
	install -d $(DESTDIR)$(systemd_system_unitdir)
	install -m 0644 systemd/cnuas-rackmond.service \
		$(DESTDIR)$(systemd_system_unitdir)/cnuas-rackmond.service

# --- BMC -------------------------------------------------------------------

$(BMC_BUILD)/cnuas-rackmond: $(SRC) src/rackmond.c | $(BMC_BUILD)
	$(BMC_CC) $(BMC_CFLAGS) $^ $(BMC_LDFLAGS) -o $@

$(BMC_BUILD)/cnuas-rackmon: src/rackmoncli.c | $(BMC_BUILD)
	$(BMC_CC) $(BMC_CFLAGS) $^ -static -o $@

bmc: $(BMC_BUILD)/cnuas-rackmond $(BMC_BUILD)/cnuas-rackmon

clean:
	rm -rf $(BUILD)
