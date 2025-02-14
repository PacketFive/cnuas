/* cnuas-rackmond: the ORV3 shelf poller.
 *
 * One process owns the RS-485 segment, because RS-485 is a shared wire and two
 * masters on it collide. Everything else asks this daemon over a UNIX socket
 * rather than opening the port itself. That is the same shape as Meta's
 * rackmond, and it is why the CLI, the Redfish publisher and any future sensor
 * bridge all speak to a socket instead of to a tty.
 *
 * The wire protocol is one line of JSON in, one line of JSON out. Requests:
 *
 *   {"cmd":"status"}   the most recent sweep
 *   {"cmd":"sweep"}    force a sweep now, then return it
 *   {"cmd":"ping"}     liveness without touching the bus
 */

#include "cnuas_rmc.h"
#include "cnuas_sensors.h"

#include <errno.h>
#include <getopt.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define JSON_CAP 8192

static volatile sig_atomic_t running = 1;

static void on_signal(int signum)
{
    (void)signum;
    running = 0;
}

typedef struct {
    cnuas_bus_t *bus;
    int timeout_ms;
    pthread_mutex_t lock;
    cnuas_shelf_reading_t shelf;
} rackmond_t;

static void sweep_locked(rackmond_t *d)
{
    pthread_mutex_lock(&d->lock);
    cnuas_rmc_sweep(d->bus, d->timeout_ms, &d->shelf);
    pthread_mutex_unlock(&d->lock);
}

static void snapshot(rackmond_t *d, cnuas_shelf_reading_t *out)
{
    pthread_mutex_lock(&d->lock);
    *out = d->shelf;
    pthread_mutex_unlock(&d->lock);
}

static int listen_on(const char *path)
{
    const int fd = socket(AF_UNIX, SOCK_STREAM, 0);

    if (fd < 0) {
        return -1;
    }

    struct sockaddr_un addr;

    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;

    if (strlen(path) >= sizeof(addr.sun_path)) {
        close(fd);
        return -1;
    }

    strcpy(addr.sun_path, path);
    (void)unlink(path);

    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        close(fd);
        return -1;
    }

    if (listen(fd, 8) != 0) {
        close(fd);
        return -1;
    }

    (void)chmod(path, 0660);
    return fd;
}

/* A short reply to a local socket still deserves a loop: a partial write is
 * legal and would otherwise hand the client half a JSON document. */
static void write_all(int fd, const char *data, size_t len)
{
    size_t sent = 0u;

    while (sent < len) {
        const ssize_t wrote = write(fd, data + sent, len - sent);

        if (wrote <= 0) {
            return;
        }

        sent += (size_t)wrote;
    }
}

/* Reads one request line, answers it, closes. Connections are short lived so a
 * stuck client cannot hold the socket against the poll loop. */
static void serve(rackmond_t *d, int fd)
{
    char request[256];
    size_t len = 0u;

    while (len + 1u < sizeof(request)) {
        const ssize_t got = read(fd, request + len, 1u);

        if (got <= 0) {
            break;
        }

        if (request[len] == '\n') {
            break;
        }

        len++;
    }

    request[len] = '\0';

    static char reply[JSON_CAP];

    if (strstr(request, "\"ping\"") != NULL) {
        const int wrote = snprintf(reply, sizeof(reply), "{\"pong\":true}\n");

        write_all(fd, reply, (size_t)wrote);
        return;
    }

    if (strstr(request, "\"sweep\"") != NULL) {
        sweep_locked(d);
    }

    cnuas_shelf_reading_t shelf;

    snapshot(d, &shelf);

    const size_t wrote = cnuas_rmc_to_json(&shelf, reply, sizeof(reply));

    if (wrote > 0u) {
        write_all(fd, reply, wrote);
    }
}

/* Copies the latest sweep onto the bus, if publishing is enabled. */
static void publish(cnuas_sensors_t *sensors, rackmond_t *d)
{
    if (sensors == NULL) {
        return;
    }

    cnuas_shelf_reading_t shelf;

    snapshot(d, &shelf);
    cnuas_sensors_update(sensors, &shelf);
}

static void usage(const char *argv0)
{
    fprintf(stderr,
            "usage: %s [--bus URI] [--baud N] [--interval SEC]\n"
            "          [--timeout MS] [--socket PATH] [--once]\n"
            "          [--dbus] [--service NAME] [--chassis PATH]\n"
            "\n"
            "  --bus       /dev/ttyS5 or tcp:127.0.0.1:3485 (default /dev/ttyS5)\n"
            "  --once      sweep once, print JSON, exit (no socket)\n"
            "  --dbus      publish the readings on the system bus as\n"
            "              xyz.openbmc_project.Sensor.Value objects\n",
            argv0);
}

int main(int argc, char **argv)
{
    const char *bus_uri = "/dev/ttyS5";
    const char *socket_path = "/run/cnuas-rackmon.sock";
    int baud = 19200;
    int interval_s = 5;
    int timeout_ms = 500;
    bool once = false;
    bool publish_dbus = false;
    const char *service = "xyz.openbmc_project.Cnuas.RackMon";
    const char *chassis = "/xyz/openbmc_project/inventory/system/chassis";

    static const struct option options[] = {
        {"bus", required_argument, NULL, 'b'},
        {"baud", required_argument, NULL, 'B'},
        {"interval", required_argument, NULL, 'i'},
        {"timeout", required_argument, NULL, 't'},
        {"socket", required_argument, NULL, 's'},
        {"once", no_argument, NULL, '1'},
        {"dbus", no_argument, NULL, 'd'},
        {"service", required_argument, NULL, 'S'},
        {"chassis", required_argument, NULL, 'C'},
        {"verbose", no_argument, NULL, 'v'},
        {"help", no_argument, NULL, 'h'},
        {NULL, 0, NULL, 0},
    };

    for (;;) {
        const int opt = getopt_long(argc, argv, "b:B:i:t:s:S:C:d1vh", options, NULL);

        if (opt == -1) {
            break;
        }

        switch (opt) {
        case 'b':
            bus_uri = optarg;
            break;
        case 'B':
            baud = atoi(optarg);
            break;
        case 'i':
            interval_s = atoi(optarg);
            break;
        case 't':
            timeout_ms = atoi(optarg);
            break;
        case 's':
            socket_path = optarg;
            break;
        case '1':
            once = true;
            break;
        case 'd':
            publish_dbus = true;
            break;
        case 'S':
            service = optarg;
            break;
        case 'C':
            chassis = optarg;
            break;
        case 'v':
            cnuas_rmc_verbose = true;
            break;
        default:
            usage(argv[0]);
            return 2;
        }
    }

    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);

    rackmond_t daemon;

    memset(&daemon, 0, sizeof(daemon));
    daemon.timeout_ms = timeout_ms;
    pthread_mutex_init(&daemon.lock, NULL);

    daemon.bus = cnuas_bus_open(bus_uri, baud);

    if (daemon.bus == NULL) {
        fprintf(stderr, "cnuas-rackmond: cannot open %s: %s\n", bus_uri,
                strerror(errno));
        return 1;
    }

    if (once) {
        static char json[JSON_CAP];

        sweep_locked(&daemon);

        cnuas_shelf_reading_t shelf;

        snapshot(&daemon, &shelf);

        const size_t wrote = cnuas_rmc_to_json(&shelf, json, sizeof(json));

        if (wrote > 0u) {
            fwrite(json, 1u, wrote, stdout);
        }

        cnuas_bus_close(daemon.bus);
        return shelf.psu_present > 0u ? 0 : 1;
    }

    cnuas_sensors_t *sensors = NULL;

    if (publish_dbus) {
        sensors = cnuas_sensors_start(service, chassis);

        if (sensors == NULL) {
            fprintf(stderr, "cnuas-rackmond: cannot publish on the system bus\n");
            cnuas_bus_close(daemon.bus);
            return 1;
        }

        fprintf(stderr, "cnuas-rackmond: publishing as %s\n", service);
    }

    const int server = listen_on(socket_path);

    if (server < 0) {
        fprintf(stderr, "cnuas-rackmond: cannot listen on %s: %s\n",
                socket_path, strerror(errno));
        cnuas_bus_close(daemon.bus);
        return 1;
    }

    fprintf(stderr, "cnuas-rackmond: %s -> %s, every %ds\n", bus_uri,
            socket_path, interval_s);

    sweep_locked(&daemon);
    publish(sensors, &daemon);

    time_t next = time(NULL) + interval_s;

    while (running) {
        const time_t now = time(NULL);
        int wait_ms = (int)(next - now) * 1000;

        if (wait_ms < 0) {
            wait_ms = 0;
        }

        /* The bus has to be served promptly or introspection and property
         * reads time out, so it shares the same wait as the control socket
         * rather than being polled only between sweeps. */
        struct pollfd pfd[2] = {
            {.fd = server, .events = POLLIN, .revents = 0},
            {.fd = -1, .events = POLLIN, .revents = 0},
        };
        nfds_t nfds = 1;

        if (sensors != NULL) {
            pfd[1].fd = cnuas_sensors_fd(sensors);
            nfds = 2;
        }

        const int ready = poll(pfd, nfds, wait_ms);

        if (ready > 0 && (pfd[0].revents & POLLIN) != 0) {
            const int client = accept(server, NULL, NULL);

            if (client >= 0) {
                serve(&daemon, client);
                close(client);
            }
        }

        if (ready > 0 && nfds == 2u && (pfd[1].revents & POLLIN) != 0) {
            if (!cnuas_sensors_process(sensors, 0)) {
                fprintf(stderr, "cnuas-rackmond: system bus connection lost\n");
                break;
            }
        }

        if (time(NULL) >= next) {
            sweep_locked(&daemon);
            publish(sensors, &daemon);
            next = time(NULL) + interval_s;
        }
    }

    close(server);
    (void)unlink(socket_path);
    cnuas_sensors_stop(sensors);
    cnuas_bus_close(daemon.bus);
    pthread_mutex_destroy(&daemon.lock);
    return 0;
}
