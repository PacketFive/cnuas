# SPDX-License-Identifier: GPL-2.0-or-later OR MIT
CC      ?= gcc
CFLAGS  ?= -O2 -Wall -Wextra -g
LDLIBS  := -libverbs

BIN     := msgstream

all: $(BIN)

$(BIN): msgstream.c
	$(CC) $(CFLAGS) -o $@ $< $(LDLIBS)

clean:
	rm -f $(BIN)

.PHONY: all clean
