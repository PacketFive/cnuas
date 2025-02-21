/* Byte transport for the RS-485 segment.
 *
 * Serial for the real and emulated BMC, TCP for talking to Renode from a
 * developer's host. Both present the same read and write calls so nothing above
 * this file knows which one it has.
 */

#include "cnuas_rmc.h"

#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

struct cnuas_bus {
    int fd;
    bool is_serial;
};

/* Milliseconds on a clock that does not jump when the BMC's time is set. */
static long now_ms(void)
{
    struct timespec ts;

    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (long)ts.tv_sec * 1000L + ts.tv_nsec / 1000000L;
}

static speed_t baud_constant(int baud)
{
    switch (baud) {
    case 9600:
        return B9600;
    case 19200:
        return B19200;
    case 38400:
        return B38400;
    case 57600:
        return B57600;
    case 115200:
        return B115200;
    default:
        return 0;
    }
}

cnuas_bus_t *cnuas_bus_open_serial(const char *device, int baud)
{
    const speed_t speed = baud_constant(baud);

    if (speed == 0) {
        return NULL;
    }

    /* O_NONBLOCK only to get past the carrier detect wait on open; it is
     * cleared straight after so VMIN and VTIME take effect. */
    const int fd = open(device, O_RDWR | O_NOCTTY | O_NONBLOCK);

    if (fd < 0) {
        return NULL;
    }

    if (fcntl(fd, F_SETFL, 0) != 0) {
        close(fd);
        return NULL;
    }

    struct termios tio;

    if (tcgetattr(fd, &tio) != 0) {
        close(fd);
        return NULL;
    }

    cfmakeraw(&tio);
    cfsetispeed(&tio, speed);
    cfsetospeed(&tio, speed);

    tio.c_cflag |= (CLOCAL | CREAD);
    tio.c_cflag &= (tcflag_t) ~(PARENB | CSTOPB | CRTSCTS);
    tio.c_cflag = (tio.c_cflag & (tcflag_t)~CSIZE) | CS8;

    /* Let the kernel do the character timing. VMIN 0 with VTIME 1 returns as
     * soon as a tenth of a second passes with nothing new, which on a Modbus
     * RTU wire means the reply has ended. Doing this in the driver rather than
     * with poll in user space is what keeps a reply intact on a BMC slow
     * enough that a scheduling delay can otherwise look like the end of a
     * frame. */
    tio.c_cc[VMIN] = 0;
    tio.c_cc[VTIME] = 1;

    if (tcsetattr(fd, TCSANOW, &tio) != 0) {
        close(fd);
        return NULL;
    }

    cnuas_bus_t *bus = calloc(1, sizeof(*bus));

    if (bus == NULL) {
        close(fd);
        return NULL;
    }

    bus->fd = fd;
    bus->is_serial = true;

    /* Changing the line settings restarts the UART. Give it a moment and throw
     * away whatever the transition produced, so the first transaction is not
     * spent recovering from it. */
    const struct timespec settle = {.tv_sec = 0, .tv_nsec = 200000000L};

    (void)nanosleep(&settle, NULL);
    cnuas_bus_drain(bus);

    return bus;
}

cnuas_bus_t *cnuas_bus_open_tcp(const char *host, int port)
{
    char service[16];

    snprintf(service, sizeof(service), "%d", port);

    struct addrinfo hints;

    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;

    struct addrinfo *found = NULL;

    if (getaddrinfo(host, service, &hints, &found) != 0) {
        return NULL;
    }

    int fd = -1;

    for (struct addrinfo *it = found; it != NULL; it = it->ai_next) {
        fd = socket(it->ai_family, it->ai_socktype, it->ai_protocol);

        if (fd < 0) {
            continue;
        }

        if (connect(fd, it->ai_addr, it->ai_addrlen) == 0) {
            break;
        }

        close(fd);
        fd = -1;
    }

    freeaddrinfo(found);

    if (fd < 0) {
        return NULL;
    }

    const int one = 1;

    (void)setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    (void)fcntl(fd, F_SETFL, O_NONBLOCK);

    cnuas_bus_t *bus = calloc(1, sizeof(*bus));

    if (bus == NULL) {
        close(fd);
        return NULL;
    }

    bus->fd = fd;
    bus->is_serial = false;
    return bus;
}

cnuas_bus_t *cnuas_bus_open(const char *uri, int baud)
{
    if (strncmp(uri, "tcp:", 4) == 0) {
        const char *rest = uri + 4;
        const char *colon = strrchr(rest, ':');

        if (colon == NULL) {
            return NULL;
        }

        char host[128];
        const size_t host_len = (size_t)(colon - rest);

        if (host_len == 0u || host_len >= sizeof(host)) {
            return NULL;
        }

        memcpy(host, rest, host_len);
        host[host_len] = '\0';

        return cnuas_bus_open_tcp(host, atoi(colon + 1));
    }

    return cnuas_bus_open_serial(uri, baud);
}

void cnuas_bus_close(cnuas_bus_t *bus)
{
    if (bus == NULL) {
        return;
    }

    close(bus->fd);
    free(bus);
}

void cnuas_bus_drain(cnuas_bus_t *bus)
{
    for (;;) {
        struct pollfd pfd = {.fd = bus->fd, .events = POLLIN, .revents = 0};

        /* Poll with no wait rather than tcflush: the ioctl resets the UART,
         * and an emulated ast2600 does not always come back from that. */
        if (poll(&pfd, 1, 0) <= 0) {
            return;
        }

        uint8_t byte;

        if (read(bus->fd, &byte, 1u) <= 0) {
            return;
        }
    }
}

bool cnuas_bus_write(cnuas_bus_t *bus, const uint8_t *data, size_t len)
{
    size_t sent = 0u;
    const long deadline = now_ms() + 2000L;

    while (sent < len) {
        const ssize_t wrote = write(bus->fd, data + sent, len - sent);

        if (wrote > 0) {
            sent += (size_t)wrote;
            continue;
        }

        /* A non-blocking tty can accept nothing at all and report it either as
         * a zero-length write or as EAGAIN. Both mean the same thing: wait for
         * room rather than give up on the frame. */
        if (wrote == 0 || errno == EAGAIN || errno == EINTR) {
            const long remaining = deadline - now_ms();

            if (remaining <= 0) {
                return false;
            }

            struct pollfd pfd = {.fd = bus->fd, .events = POLLOUT, .revents = 0};

            if (poll(&pfd, 1, (int)remaining) < 0 && errno != EINTR) {
                return false;
            }

            continue;
        }

        return false;
    }

    return true;
}

int cnuas_bus_read(cnuas_bus_t *bus, uint8_t *data, size_t len, int timeout_ms)
{
    size_t got = 0u;

    /* The budget is for the whole reply, not for each poll. A tty can report
     * readable and then hand back nothing, so without an overall deadline the
     * loop would spin on that forever rather than time the device out. */
    const long deadline = now_ms() + timeout_ms;

    while (got < len) {
        const long remaining = deadline - now_ms();

        if (remaining <= 0) {
            break;
        }

        if (bus->is_serial) {
            /* A blocking read bounded by VTIME. Zero means the line went quiet,
             * which ends the frame; anything else is more of it. */
            const ssize_t chunk = read(bus->fd, data + got, len - got);

            if (chunk > 0) {
                got += (size_t)chunk;
                continue;
            }

            if (chunk == 0) {
                break;
            }

            if (errno == EINTR) {
                continue;
            }

            return -1;
        }

        struct pollfd pfd = {.fd = bus->fd, .events = POLLIN, .revents = 0};
        const int ready = poll(&pfd, 1, (int)remaining);

        if (ready < 0) {
            if (errno == EINTR) {
                continue;
            }

            return -1;
        }

        if (ready == 0) {
            break;
        }

        const ssize_t chunk = read(bus->fd, data + got, len - got);

        if (chunk > 0) {
            got += (size_t)chunk;
            continue;
        }

        if (chunk == 0) {
            /* The far end closed. On a socket that is the emulator going away;
             * on a tty it just means nothing was pending after all. */
            if (!bus->is_serial) {
                break;
            }

            continue;
        }

        if (errno == EAGAIN || errno == EINTR) {
            continue;
        }

        return -1;
    }

    return (int)got;
}
