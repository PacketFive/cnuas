/* A small D-Bus client, written from scratch.
 *
 * The RMC has to appear on the BMC's system bus, because that is how the rest
 * of OpenBMC finds anything: busctl, the object mapper, phosphor tooling and
 * bmcweb all speak D-Bus and nothing else. The obvious way to do that is
 * libsystemd's sd-bus, but this daemon is cross built and linked statically
 * into a stock image with no package manager, and there is no armhf sd-bus to
 * link against on the build host. Rather than vendor a binary library or give
 * up the static link, the wire protocol is implemented here directly. It is a
 * well specified, stable protocol and the subset a sensor publisher needs is
 * small: authenticate, claim a name, answer property reads, emit signals.
 *
 * The marshalling rules are the fiddly part and they are covered by host unit
 * tests, so a change here fails in CI rather than on a BMC.
 *
 * See https://dbus.freedesktop.org/doc/dbus-specification.html
 */

#ifndef CNUAS_DBUS_H
#define CNUAS_DBUS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* Generous enough for GetManagedObjects over the whole power shelf, which is
 * the largest message this daemon ever produces. */
#define CNUAS_DBUS_MSG_MAX (128u * 1024u)

/* --- Marshalling --------------------------------------------------------- */

/* Every D-Bus value is aligned to its own natural boundary relative to the
 * start of the message, so the writer tracks an absolute offset rather than
 * just a cursor. */
typedef struct {
    uint8_t *buf;
    size_t cap;
    size_t len;
    bool overflow;
} cnuas_dbus_writer_t;

void cnuas_dbus_w_init(cnuas_dbus_writer_t *w, uint8_t *buf, size_t cap);
void cnuas_dbus_w_align(cnuas_dbus_writer_t *w, unsigned align);
void cnuas_dbus_w_byte(cnuas_dbus_writer_t *w, uint8_t value);
void cnuas_dbus_w_bool(cnuas_dbus_writer_t *w, bool value);
void cnuas_dbus_w_u32(cnuas_dbus_writer_t *w, uint32_t value);
void cnuas_dbus_w_i64(cnuas_dbus_writer_t *w, int64_t value);
void cnuas_dbus_w_double(cnuas_dbus_writer_t *w, double value);
void cnuas_dbus_w_string(cnuas_dbus_writer_t *w, const char *value);
void cnuas_dbus_w_signature(cnuas_dbus_writer_t *w, const char *value);

/* An array is length prefixed, and the length counts only the elements, not the
 * padding between the length word and the first of them. Both offsets are
 * therefore needed to patch the length once the elements have been written. */
typedef struct {
    size_t length_pos;
    size_t data_pos;
} cnuas_dbus_array_t;

cnuas_dbus_array_t cnuas_dbus_w_array_begin(cnuas_dbus_writer_t *w,
                                            unsigned elem_align);
void cnuas_dbus_w_array_end(cnuas_dbus_writer_t *w, cnuas_dbus_array_t mark);

/* Writes the signature of a variant; the caller then writes the value. */
void cnuas_dbus_w_variant(cnuas_dbus_writer_t *w, const char *signature);

/* Shorthands for the dictionary entries that make up a{sv}. */
void cnuas_dbus_w_dict_string(cnuas_dbus_writer_t *w, const char *key,
                              const char *value);
void cnuas_dbus_w_dict_double(cnuas_dbus_writer_t *w, const char *key,
                              double value);
void cnuas_dbus_w_dict_bool(cnuas_dbus_writer_t *w, const char *key,
                            bool value);

typedef struct {
    const uint8_t *buf;
    size_t len;
    size_t pos;
    bool error;
} cnuas_dbus_reader_t;

void cnuas_dbus_r_init(cnuas_dbus_reader_t *r, const uint8_t *buf, size_t len);
void cnuas_dbus_r_align(cnuas_dbus_reader_t *r, unsigned align);
uint8_t cnuas_dbus_r_byte(cnuas_dbus_reader_t *r);
uint32_t cnuas_dbus_r_u32(cnuas_dbus_reader_t *r);
/* Strings are NUL terminated on the wire, so these point into the buffer. */
const char *cnuas_dbus_r_string(cnuas_dbus_reader_t *r);
const char *cnuas_dbus_r_signature(cnuas_dbus_reader_t *r);

/* --- Connection ---------------------------------------------------------- */

#define CNUAS_DBUS_METHOD_CALL 1u
#define CNUAS_DBUS_METHOD_RETURN 2u
#define CNUAS_DBUS_ERROR 3u
#define CNUAS_DBUS_SIGNAL 4u

typedef struct cnuas_dbus cnuas_dbus_t;

/* One inbound method call or signal, already parsed out of its header. */
typedef struct {
    uint8_t type;
    const char *path;
    const char *interface;
    const char *member;
    const char *sender;
    const char *signature;
    uint32_t serial;
    bool expects_reply;
    cnuas_dbus_reader_t body;
} cnuas_dbus_call_t;

/* An outbound message under construction. */
typedef struct {
    uint8_t type;
    const char *path;
    const char *interface;
    const char *member;
    const char *destination;
    const char *error_name;
    uint32_t reply_serial;
    bool has_reply_serial;
    const char *signature;
    cnuas_dbus_writer_t body;
} cnuas_dbus_msg_t;

/* Returns true when the call handled the message. */
typedef bool (*cnuas_dbus_handler_fn)(void *ctx, cnuas_dbus_t *bus,
                                      const cnuas_dbus_call_t *call);

/* Connects to the system bus, authenticates and says Hello. Returns NULL on
 * failure; the reason is written to stderr. */
cnuas_dbus_t *cnuas_dbus_connect_system(void);

void cnuas_dbus_close(cnuas_dbus_t *bus);

int cnuas_dbus_fd(const cnuas_dbus_t *bus);

/* The unique name the bus assigned, for diagnostics. */
const char *cnuas_dbus_unique_name(const cnuas_dbus_t *bus);

/* Claims a well known name. Returns false unless this connection became the
 * primary owner. */
bool cnuas_dbus_request_name(cnuas_dbus_t *bus, const char *name);

/* Asks the bus to deliver the signals a match rule selects. Without this the
 * daemon sees only the messages addressed to it. */
bool cnuas_dbus_add_match(cnuas_dbus_t *bus, const char *rule);

void cnuas_dbus_set_handler(cnuas_dbus_t *bus, cnuas_dbus_handler_fn fn,
                            void *ctx);

/* Reads and dispatches whatever has arrived, waiting up to timeout_ms for the
 * first message. Returns false if the connection is gone. */
bool cnuas_dbus_process(cnuas_dbus_t *bus, int timeout_ms);

/* Starts a message. The body writer is valid until the next message is
 * started on the same connection. */
void cnuas_dbus_msg_init(cnuas_dbus_t *bus, cnuas_dbus_msg_t *msg,
                         uint8_t type);

/* Starts a reply to a call, filling in the destination and reply serial. */
void cnuas_dbus_reply_init(cnuas_dbus_t *bus, cnuas_dbus_msg_t *msg,
                           const cnuas_dbus_call_t *call);

bool cnuas_dbus_send(cnuas_dbus_t *bus, cnuas_dbus_msg_t *msg);

/* Sends an error reply, the correct answer to an unknown path or property. */
bool cnuas_dbus_send_error(cnuas_dbus_t *bus, const cnuas_dbus_call_t *call,
                           const char *name, const char *text);

#endif /* CNUAS_DBUS_H */
