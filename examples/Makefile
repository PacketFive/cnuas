CC = gcc
CFLAGS = -Wall -O2
LDFLAGS = -libverbs

TARGETS = roce_send_recv ib_send_recv

all: $(TARGETS)

roce_send_recv: roce_send_recv.c
	$(CC) $(CFLAGS) -o $@ $< $(LDFLAGS)

ib_send_recv: ib_send_recv.c
	$(CC) $(CFLAGS) -o $@ $< $(LDFLAGS)

clean:
	rm -f $(TARGETS)
