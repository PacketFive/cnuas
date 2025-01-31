/* Cnuas rack management controller: ORV3 power shelf monitoring.
 *
 * This is the BMC side of the RS-485 bus that the Renode ORV3 satellites sit
 * on. It plays the role Meta's rackmon plays on a real ORv3 rack: it is the one
 * Modbus RTU master on the segment, it sweeps the power shelf on a timer, and
 * it publishes what it read so the rest of the BMC can use it.
 *
 * Portable C99 over POSIX. It cross compiles for the ARM BMC with nothing but a
 * libc, and it builds and runs on the host so the framing and decoding are
 * covered by tests that need no emulator.
 */

#ifndef CNUAS_RMC_H
#define CNUAS_RMC_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* --- Bus addressing ------------------------------------------------------ */

#define CNUAS_RMC_PSU_BASE 0xC0u
#define CNUAS_RMC_BBU_BASE 0x40u
#define CNUAS_RMC_SHELF_SLOTS 6u

/* --- Transport ------------------------------------------------------------
 *
 * Two ways onto the same wire. A serial port is what the RMC uses in the rack
 * and on the emulated BMC, where /dev/ttyS5 is UART6 wired to the RS-485
 * transceiver. A TCP endpoint is what a developer uses to talk to the Renode
 * segment straight from the host, which makes the daemon testable without
 * booting a BMC at all.
 */

typedef struct cnuas_bus cnuas_bus_t;

/* Opens a serial port in raw mode at the given baud. Returns NULL on failure. */
cnuas_bus_t *cnuas_bus_open_serial(const char *device, int baud);

/* Connects to a TCP endpoint carrying the same byte stream. */
cnuas_bus_t *cnuas_bus_open_tcp(const char *host, int port);

/* Parses "/dev/ttyS5" or "tcp:host:port" and opens whichever it names. */
cnuas_bus_t *cnuas_bus_open(const char *uri, int baud);

void cnuas_bus_close(cnuas_bus_t *bus);

/* Drops anything already buffered, so a reply cannot be mistaken for the
 * answer to the next request. */
void cnuas_bus_drain(cnuas_bus_t *bus);

/* Writes the whole buffer. Returns false if any of it could not be sent. */
bool cnuas_bus_write(cnuas_bus_t *bus, const uint8_t *data, size_t len);

/* Reads up to len bytes, waiting at most timeout_ms in total. Returns the
 * number of bytes read, which may be short, or -1 on error. */
int cnuas_bus_read(cnuas_bus_t *bus, uint8_t *data, size_t len, int timeout_ms);

/* --- Modbus RTU master --------------------------------------------------- */

/* When set, every transaction is traced to stderr. A bus fault on an emulated
 * BMC is otherwise indistinguishable from an empty slot, and guessing between
 * the two wastes more time than the trace costs. */
extern bool cnuas_rmc_verbose;

uint16_t cnuas_rmc_crc16(const uint8_t *data, size_t len);

/* Builds a function 3 read of count holding registers from start. The buffer
 * must hold 8 bytes. Returns the frame length. */
size_t cnuas_rmc_build_read(uint8_t *out, uint8_t unit, uint16_t start,
                            uint16_t count);

/* Checks an incoming function 3 response against the unit and count that were
 * asked for and unpacks the payload into words. Returns false if the frame is
 * short, misaddressed, an exception, or fails CRC. */
bool cnuas_rmc_parse_read(const uint8_t *frame, size_t len, uint8_t unit,
                          uint16_t count, uint16_t *words);

/* One request and its reply. Returns false on timeout or a rejected frame. */
bool cnuas_rmc_read_block(cnuas_bus_t *bus, uint8_t unit, uint16_t start,
                          uint16_t count, uint16_t *words, int timeout_ms);

/* --- Readings -------------------------------------------------------------
 *
 * A sweep reads each device in as few transactions as it can. Modbus RTU is a
 * request and reply protocol on a shared wire, so a value read in one
 * transaction and a value read in the next are separated by milliseconds. On a
 * moving load that is enough to make output power and input power disagree and
 * produce an efficiency above unity. Reading a contiguous span in one
 * transaction keeps the electrical picture coherent.
 */

typedef struct {
    uint8_t unit;
    unsigned slot;
    bool present;
    char model[20];
    double volts;
    double amps;
    double output_watts;
    double input_watts;
    double input_volts_ac;
    double inlet_c;
    unsigned fan_rpm;
} cnuas_psu_reading_t;

typedef struct {
    uint8_t unit;
    unsigned slot;
    bool present;
    char model[20];
    double cell_c;
    double volts;
    double state_of_charge;
} cnuas_bbu_reading_t;

typedef struct {
    cnuas_psu_reading_t psu[CNUAS_RMC_SHELF_SLOTS];
    cnuas_bbu_reading_t bbu[CNUAS_RMC_SHELF_SLOTS];
    unsigned psu_present;
    unsigned bbu_present;
    double total_output_watts;
    double total_input_watts;
    double efficiency;
    long swept_at;      /* Unix seconds. */
    unsigned sweeps;
    unsigned timeouts;
} cnuas_shelf_reading_t;

/* Reads one PSU. Leaves reading->present false if it does not answer. */
void cnuas_rmc_read_psu(cnuas_bus_t *bus, unsigned slot, int timeout_ms,
                        cnuas_psu_reading_t *reading);

/* Reads one BBU. */
void cnuas_rmc_read_bbu(cnuas_bus_t *bus, unsigned slot, int timeout_ms,
                        cnuas_bbu_reading_t *reading);

/* Sweeps every slot and fills in the totals. */
void cnuas_rmc_sweep(cnuas_bus_t *bus, int timeout_ms,
                     cnuas_shelf_reading_t *shelf);

/* Renders a sweep as one line of JSON. Returns the length written, or 0 if the
 * buffer was too small. */
size_t cnuas_rmc_to_json(const cnuas_shelf_reading_t *shelf, char *out,
                         size_t cap);

/* --- Decoding ------------------------------------------------------------ */

/* Unpacks an ORV3 FRU string register range: big endian, two characters per
 * word, space padded. Trailing space and NUL are stripped. */
void cnuas_rmc_decode_string(const uint16_t *words, size_t count, char *out,
                             size_t cap);

/* Applies the ORV3 fixed point encoding: value = (raw / 2^precision) * scale
 * + shift, with raw taken as signed when is_signed is set. */
double cnuas_rmc_decode_value(uint16_t raw, uint8_t precision, double scale,
                              double shift, bool is_signed);

#endif /* CNUAS_RMC_H */
