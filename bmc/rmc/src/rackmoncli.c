/* cnuas-rackmon: the operator's view of the shelf.
 *
 * Asks the daemon for its latest sweep and prints it, either as the JSON the
 * daemon returned or as a table an operator can read at a glance. This is the
 * counterpart of Meta's rackmoncli.
 */

#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#define REPLY_CAP 16384

static int ask(const char *path, const char *request, char *reply, size_t cap)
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

    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        close(fd);
        return -1;
    }

    const size_t len = strlen(request);

    if (write(fd, request, len) != (ssize_t)len) {
        close(fd);
        return -1;
    }

    size_t got = 0u;

    while (got + 1u < cap) {
        const ssize_t chunk = read(fd, reply + got, cap - got - 1u);

        if (chunk <= 0) {
            break;
        }

        got += (size_t)chunk;
    }

    reply[got] = '\0';
    close(fd);
    return (int)got;
}

/* A deliberately small JSON reader: the only producer is the daemon in this
 * repository, so scanning for a key and reading the scalar after it is enough,
 * and it keeps the CLI free of a JSON library on a BMC rootfs. */
static bool field(const char *json, const char *key, double *out)
{
    char needle[64];

    snprintf(needle, sizeof(needle), "\"%s\":", key);

    const char *at = strstr(json, needle);

    if (at == NULL) {
        return false;
    }

    *out = strtod(at + strlen(needle), NULL);
    return true;
}

static void copy_string_field(const char *entry, const char *key, char *out,
                              size_t cap)
{
    char needle[32];

    snprintf(needle, sizeof(needle), "\"%s\":\"", key);
    out[0] = '\0';

    const char *at = strstr(entry, needle);

    if (at == NULL) {
        return;
    }

    at += strlen(needle);

    const char *close = strchr(at, '"');

    if (close == NULL) {
        return;
    }

    size_t n = (size_t)(close - at);

    if (n >= cap) {
        n = cap - 1u;
    }

    memcpy(out, at, n);
    out[n] = '\0';
}

/* Walks the objects of one JSON array, calling back with each. */
static void for_each_entry(const char *json, const char *array_key,
                           void (*visit)(const char *entry))
{
    char needle[32];

    snprintf(needle, sizeof(needle), "\"%s\":[", array_key);

    const char *at = strstr(json, needle);

    if (at == NULL) {
        return;
    }

    at += strlen(needle);

    const char *array_end = strchr(at, ']');

    for (const char *entry = at; entry != NULL && entry < array_end;) {
        const char *open = strchr(entry, '{');

        if (open == NULL || open > array_end) {
            return;
        }

        const char *close = strchr(open, '}');

        if (close == NULL || close > array_end) {
            return;
        }

        char buffer[512];
        size_t n = (size_t)(close - open) + 1u;

        if (n >= sizeof(buffer)) {
            n = sizeof(buffer) - 1u;
        }

        memcpy(buffer, open, n);
        buffer[n] = '\0';

        visit(buffer);
        entry = close + 1;
    }
}

static void print_psu(const char *entry)
{
    double slot = 0.0;
    double unit = 0.0;
    double volts = 0.0;
    double amps = 0.0;
    double out_w = 0.0;
    double in_w = 0.0;
    double inlet = 0.0;
    double fan = 0.0;
    char model[24];

    (void)field(entry, "slot", &slot);
    (void)field(entry, "unit", &unit);
    (void)field(entry, "voltsDc", &volts);
    (void)field(entry, "amps", &amps);
    (void)field(entry, "outputWatts", &out_w);
    (void)field(entry, "inputWatts", &in_w);
    (void)field(entry, "inletC", &inlet);
    (void)field(entry, "fanRpm", &fan);
    copy_string_field(entry, "model", model, sizeof(model));

    if (strstr(entry, "\"present\":true") == NULL) {
        printf("  %4.0f  0x%02X  %-14s %s\n", slot, (unsigned)unit, "absent", "");
        return;
    }

    printf("  %4.0f  0x%02X  %-14s %6.2f %7.2f %8.1f %8.1f %8.2f %8.0f\n", slot,
           (unsigned)unit, model, volts, amps, out_w, in_w, inlet, fan);
}

static void print_bbu(const char *entry)
{
    double slot = 0.0;
    double unit = 0.0;
    double volts = 0.0;
    double cell = 0.0;
    double charge = 0.0;
    char model[24];

    (void)field(entry, "slot", &slot);
    (void)field(entry, "unit", &unit);
    (void)field(entry, "voltsDc", &volts);
    (void)field(entry, "cellC", &cell);
    (void)field(entry, "stateOfChargePercent", &charge);
    copy_string_field(entry, "model", model, sizeof(model));

    if (strstr(entry, "\"present\":true") == NULL) {
        printf("  %4.0f  0x%02X  %-14s\n", slot, (unsigned)unit, "absent");
        return;
    }

    printf("  %4.0f  0x%02X  %-14s %6.2f %8.2f %8.1f\n", slot, (unsigned)unit,
           model, volts, cell, charge);
}

static void print_table(const char *json)
{
    double value = 0.0;

    printf("ORV3 power shelf\n");

    if (field(json, "psuPresent", &value)) {
        printf("  PSUs present      %.0f of 6\n", value);
    }

    if (field(json, "bbuPresent", &value)) {
        printf("  BBUs present      %.0f of 6\n", value);
    }

    if (field(json, "outputWatts", &value)) {
        printf("  Output            %.1f W\n", value);
    }

    if (field(json, "inputWatts", &value)) {
        printf("  Input             %.1f W\n", value);
    }

    if (field(json, "efficiencyPercent", &value)) {
        printf("  Efficiency        %.1f %%\n", value);
    }

    if (field(json, "timeouts", &value)) {
        printf("  Timeouts          %.0f\n", value);
    }

    printf("\n  slot  unit  model            volts    amps    out W     in W  inlet C  fan rpm\n");
    for_each_entry(json, "psus", print_psu);

    printf("\n  slot  unit  model            volts   cell C  charge %%\n");
    for_each_entry(json, "bbus", print_bbu);
}

int main(int argc, char **argv)
{
    const char *path = "/run/cnuas-rackmon.sock";
    const char *command = "status";
    bool as_json = false;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--socket") == 0 && i + 1 < argc) {
            path = argv[++i];
        } else if (strcmp(argv[i], "--json") == 0) {
            as_json = true;
        } else if (argv[i][0] != '-') {
            command = argv[i];
        } else {
            fprintf(stderr,
                    "usage: cnuas-rackmon [--socket PATH] [--json] "
                    "[status|sweep|ping]\n");
            return 2;
        }
    }

    char request[64];

    snprintf(request, sizeof(request), "{\"cmd\":\"%s\"}\n", command);

    static char reply[REPLY_CAP];

    if (ask(path, request, reply, sizeof(reply)) < 0) {
        fprintf(stderr, "cnuas-rackmon: no daemon at %s: %s\n", path,
                strerror(errno));
        return 1;
    }

    if (as_json || strcmp(command, "ping") == 0) {
        fputs(reply, stdout);
        return 0;
    }

    print_table(reply);
    return 0;
}
