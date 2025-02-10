/* D-Bus wire protocol: marshalling, authentication and message dispatch.
 *
 * Only the little endian byte order is produced, and only little endian is
 * accepted. Every D-Bus implementation writes in its own native order and the
 * BMC is little endian, so the big endian path would be dead code that no test
 * on this project could reach.
 */

#include "cnuas_dbus.h"

#include <errno.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

/* --- Writer -------------------------------------------------------------- */

void cnuas_dbus_w_init(cnuas_dbus_writer_t *w, uint8_t *buf, size_t cap)
{
    w->buf = buf;
    w->cap = cap;
    w->len = 0;
    w->overflow = false;
}

static bool w_room(cnuas_dbus_writer_t *w, size_t n)
{
    if (w->overflow || w->len + n > w->cap) {
        w->overflow = true;
        return false;
    }
    return true;
}

void cnuas_dbus_w_align(cnuas_dbus_writer_t *w, unsigned align)
{
    const size_t pad = (align - (w->len % align)) % align;

    if (!w_room(w, pad)) {
        return;
    }

    memset(w->buf + w->len, 0, pad);
    w->len += pad;
}

void cnuas_dbus_w_byte(cnuas_dbus_writer_t *w, uint8_t value)
{
    if (!w_room(w, 1)) {
        return;
    }
    w->buf[w->len++] = value;
}

void cnuas_dbus_w_u32(cnuas_dbus_writer_t *w, uint32_t value)
{
    cnuas_dbus_w_align(w, 4);

    if (!w_room(w, 4)) {
        return;
    }

    w->buf[w->len++] = (uint8_t)(value & 0xFFu);
    w->buf[w->len++] = (uint8_t)((value >> 8) & 0xFFu);
    w->buf[w->len++] = (uint8_t)((value >> 16) & 0xFFu);
    w->buf[w->len++] = (uint8_t)((value >> 24) & 0xFFu);
}

void cnuas_dbus_w_bool(cnuas_dbus_writer_t *w, bool value)
{
    cnuas_dbus_w_u32(w, value ? 1u : 0u);
}

void cnuas_dbus_w_i64(cnuas_dbus_writer_t *w, int64_t value)
{
    uint64_t raw;

    memcpy(&raw, &value, sizeof(raw));
    cnuas_dbus_w_align(w, 8);

    if (!w_room(w, 8)) {
        return;
    }

    for (unsigned i = 0; i < 8u; i++) {
        w->buf[w->len++] = (uint8_t)((raw >> (8u * i)) & 0xFFu);
    }
}

void cnuas_dbus_w_double(cnuas_dbus_writer_t *w, double value)
{
    int64_t raw;

    memcpy(&raw, &value, sizeof(raw));
    cnuas_dbus_w_i64(w, raw);
}

void cnuas_dbus_w_string(cnuas_dbus_writer_t *w, const char *value)
{
    const size_t len = strlen(value);

    cnuas_dbus_w_u32(w, (uint32_t)len);

    if (!w_room(w, len + 1u)) {
        return;
    }

    memcpy(w->buf + w->len, value, len + 1u);
    w->len += len + 1u;
}

void cnuas_dbus_w_signature(cnuas_dbus_writer_t *w, const char *value)
{
    const size_t len = strlen(value);

    cnuas_dbus_w_byte(w, (uint8_t)len);

    if (!w_room(w, len + 1u)) {
        return;
    }

    memcpy(w->buf + w->len, value, len + 1u);
    w->len += len + 1u;
}

cnuas_dbus_array_t cnuas_dbus_w_array_begin(cnuas_dbus_writer_t *w,
                                            unsigned elem_align)
{
    cnuas_dbus_array_t mark;

    cnuas_dbus_w_u32(w, 0u);
    mark.length_pos = w->len - 4u;

    /* The padding that lands the first element on its own boundary sits
     * between the length word and the elements, and is not counted in the
     * length. */
    cnuas_dbus_w_align(w, elem_align);
    mark.data_pos = w->len;

    return mark;
}

void cnuas_dbus_w_array_end(cnuas_dbus_writer_t *w, cnuas_dbus_array_t mark)
{
    if (w->overflow || mark.data_pos > w->len) {
        return;
    }

    const uint32_t len = (uint32_t)(w->len - mark.data_pos);

    w->buf[mark.length_pos] = (uint8_t)(len & 0xFFu);
    w->buf[mark.length_pos + 1u] = (uint8_t)((len >> 8) & 0xFFu);
    w->buf[mark.length_pos + 2u] = (uint8_t)((len >> 16) & 0xFFu);
    w->buf[mark.length_pos + 3u] = (uint8_t)((len >> 24) & 0xFFu);
}

void cnuas_dbus_w_variant(cnuas_dbus_writer_t *w, const char *signature)
{
    cnuas_dbus_w_signature(w, signature);
}

void cnuas_dbus_w_dict_string(cnuas_dbus_writer_t *w, const char *key,
                              const char *value)
{
    cnuas_dbus_w_align(w, 8);
    cnuas_dbus_w_string(w, key);
    cnuas_dbus_w_variant(w, "s");
    cnuas_dbus_w_string(w, value);
}

void cnuas_dbus_w_dict_double(cnuas_dbus_writer_t *w, const char *key,
                              double value)
{
    cnuas_dbus_w_align(w, 8);
    cnuas_dbus_w_string(w, key);
    cnuas_dbus_w_variant(w, "d");
    cnuas_dbus_w_double(w, value);
}

void cnuas_dbus_w_dict_bool(cnuas_dbus_writer_t *w, const char *key,
                            bool value)
{
    cnuas_dbus_w_align(w, 8);
    cnuas_dbus_w_string(w, key);
    cnuas_dbus_w_variant(w, "b");
    cnuas_dbus_w_bool(w, value);
}

/* --- Reader -------------------------------------------------------------- */

void cnuas_dbus_r_init(cnuas_dbus_reader_t *r, const uint8_t *buf, size_t len)
{
    r->buf = buf;
    r->len = len;
    r->pos = 0;
    r->error = false;
}

static bool r_room(cnuas_dbus_reader_t *r, size_t n)
{
    if (r->error || r->pos + n > r->len) {
        r->error = true;
        return false;
    }
    return true;
}

void cnuas_dbus_r_align(cnuas_dbus_reader_t *r, unsigned align)
{
    const size_t pad = (align - (r->pos % align)) % align;

    if (r_room(r, pad)) {
        r->pos += pad;
    }
}

uint8_t cnuas_dbus_r_byte(cnuas_dbus_reader_t *r)
{
    if (!r_room(r, 1)) {
        return 0;
    }
    return r->buf[r->pos++];
}

uint32_t cnuas_dbus_r_u32(cnuas_dbus_reader_t *r)
{
    cnuas_dbus_r_align(r, 4);

    if (!r_room(r, 4)) {
        return 0;
    }

    const uint32_t value = (uint32_t)r->buf[r->pos] |
                           ((uint32_t)r->buf[r->pos + 1] << 8) |
                           ((uint32_t)r->buf[r->pos + 2] << 16) |
                           ((uint32_t)r->buf[r->pos + 3] << 24);

    r->pos += 4;
    return value;
}

const char *cnuas_dbus_r_string(cnuas_dbus_reader_t *r)
{
    const uint32_t len = cnuas_dbus_r_u32(r);

    if (!r_room(r, (size_t)len + 1u)) {
        return "";
    }

    const char *value = (const char *)(r->buf + r->pos);

    r->pos += (size_t)len + 1u;
    return value;
}

const char *cnuas_dbus_r_signature(cnuas_dbus_reader_t *r)
{
    const uint8_t len = cnuas_dbus_r_byte(r);

    if (!r_room(r, (size_t)len + 1u)) {
        return "";
    }

    const char *value = (const char *)(r->buf + r->pos);

    r->pos += (size_t)len + 1u;
    return value;
}

/* --- Connection ---------------------------------------------------------- */

#define HEADER_PATH 1u
#define HEADER_INTERFACE 2u
#define HEADER_MEMBER 3u
#define HEADER_ERROR_NAME 4u
#define HEADER_REPLY_SERIAL 5u
#define HEADER_DESTINATION 6u
#define HEADER_SENDER 7u
#define HEADER_SIGNATURE 8u

#define FLAG_NO_REPLY_EXPECTED 0x01u

struct cnuas_dbus {
    int fd;
    uint32_t serial;
    char unique_name[64];
    cnuas_dbus_handler_fn handler;
    void *handler_ctx;
    uint8_t in[CNUAS_DBUS_MSG_MAX];
    uint8_t out[CNUAS_DBUS_MSG_MAX];
    uint8_t body[CNUAS_DBUS_MSG_MAX];
};

static bool write_all(int fd, const void *data, size_t len)
{
    const uint8_t *p = data;
    size_t sent = 0;

    while (sent < len) {
        const ssize_t n = write(fd, p + sent, len - sent);

        if (n > 0) {
            sent += (size_t)n;
        } else if (n < 0 && (errno == EINTR || errno == EAGAIN)) {
            continue;
        } else {
            return false;
        }
    }

    return true;
}

static bool read_exact(int fd, void *data, size_t len)
{
    uint8_t *p = data;
    size_t got = 0;

    while (got < len) {
        const ssize_t n = read(fd, p + got, len - got);

        if (n > 0) {
            got += (size_t)n;
        } else if (n < 0 && errno == EINTR) {
            continue;
        } else {
            return false;
        }
    }

    return true;
}

/* Reads one line of the pre-BEGIN authentication dialogue, which is plain text
 * terminated by CRLF rather than the binary framing used afterwards. */
static bool read_auth_line(int fd, char *out, size_t cap)
{
    size_t len = 0;

    for (;;) {
        char c;

        if (!read_exact(fd, &c, 1)) {
            return false;
        }

        if (c == '\r') {
            continue;
        }

        if (c == '\n') {
            out[len] = '\0';
            return true;
        }

        if (len + 1u < cap) {
            out[len++] = c;
        }
    }
}

static bool authenticate(int fd)
{
    char line[256];
    char hex[64];
    const unsigned long uid = (unsigned long)getuid();
    char uid_text[32];

    /* The nul byte is not part of any command: it exists so that the kernel
     * delivers credentials with the first byte of the stream. */
    if (!write_all(fd, "\0", 1)) {
        return false;
    }

    snprintf(uid_text, sizeof(uid_text), "%lu", uid);

    size_t n = 0;
    for (const char *p = uid_text; *p != '\0' && n + 2u < sizeof(hex); p++) {
        snprintf(hex + n, sizeof(hex) - n, "%02x", (unsigned char)*p);
        n += 2u;
    }
    hex[n] = '\0';

    snprintf(line, sizeof(line), "AUTH EXTERNAL %s\r\n", hex);

    if (!write_all(fd, line, strlen(line))) {
        return false;
    }

    if (!read_auth_line(fd, line, sizeof(line))) {
        return false;
    }

    if (strncmp(line, "OK ", 3) != 0) {
        fprintf(stderr, "dbus: authentication rejected: %s\n", line);
        return false;
    }

    return write_all(fd, "BEGIN\r\n", 7);
}

void cnuas_dbus_msg_init(cnuas_dbus_t *bus, cnuas_dbus_msg_t *msg,
                         uint8_t type)
{
    memset(msg, 0, sizeof(*msg));
    msg->type = type;
    cnuas_dbus_w_init(&msg->body, bus->body, sizeof(bus->body));
}

void cnuas_dbus_reply_init(cnuas_dbus_t *bus, cnuas_dbus_msg_t *msg,
                           const cnuas_dbus_call_t *call)
{
    cnuas_dbus_msg_init(bus, msg, CNUAS_DBUS_METHOD_RETURN);
    msg->destination = call->sender;
    msg->reply_serial = call->serial;
    msg->has_reply_serial = true;
}

static void put_field_string(cnuas_dbus_writer_t *w, uint8_t code,
                             const char *type, const char *value)
{
    cnuas_dbus_w_align(w, 8);
    cnuas_dbus_w_byte(w, code);
    cnuas_dbus_w_variant(w, type);
    cnuas_dbus_w_string(w, value);
}

static uint32_t send_message(cnuas_dbus_t *bus, cnuas_dbus_msg_t *msg)
{
    cnuas_dbus_writer_t w;

    cnuas_dbus_w_init(&w, bus->out, sizeof(bus->out));

    cnuas_dbus_w_byte(&w, 'l');
    cnuas_dbus_w_byte(&w, msg->type);
    cnuas_dbus_w_byte(&w, 0u);
    cnuas_dbus_w_byte(&w, 1u);
    cnuas_dbus_w_u32(&w, (uint32_t)msg->body.len);

    const uint32_t serial = bus->serial++;

    cnuas_dbus_w_u32(&w, serial);

    const cnuas_dbus_array_t fields = cnuas_dbus_w_array_begin(&w, 8u);

    if (msg->path != NULL) {
        put_field_string(&w, HEADER_PATH, "o", msg->path);
    }
    if (msg->interface != NULL) {
        put_field_string(&w, HEADER_INTERFACE, "s", msg->interface);
    }
    if (msg->member != NULL) {
        put_field_string(&w, HEADER_MEMBER, "s", msg->member);
    }
    if (msg->error_name != NULL) {
        put_field_string(&w, HEADER_ERROR_NAME, "s", msg->error_name);
    }
    if (msg->has_reply_serial) {
        cnuas_dbus_w_align(&w, 8);
        cnuas_dbus_w_byte(&w, HEADER_REPLY_SERIAL);
        cnuas_dbus_w_variant(&w, "u");
        cnuas_dbus_w_u32(&w, msg->reply_serial);
    }
    if (msg->destination != NULL && msg->destination[0] != '\0') {
        put_field_string(&w, HEADER_DESTINATION, "s", msg->destination);
    }
    if (msg->signature != NULL && msg->signature[0] != '\0') {
        cnuas_dbus_w_align(&w, 8);
        cnuas_dbus_w_byte(&w, HEADER_SIGNATURE);
        cnuas_dbus_w_variant(&w, "g");
        cnuas_dbus_w_signature(&w, msg->signature);
    }

    cnuas_dbus_w_array_end(&w, fields);

    /* The body always starts on an eight byte boundary. */
    cnuas_dbus_w_align(&w, 8);

    if (w.overflow || msg->body.overflow ||
        w.len + msg->body.len > sizeof(bus->out)) {
        fprintf(stderr, "dbus: message too large to send\n");
        return 0;
    }

    memcpy(bus->out + w.len, msg->body.buf, msg->body.len);

    if (!write_all(bus->fd, bus->out, w.len + msg->body.len)) {
        fprintf(stderr, "dbus: write failed: %s\n", strerror(errno));
        return 0;
    }

    return serial;
}

bool cnuas_dbus_send(cnuas_dbus_t *bus, cnuas_dbus_msg_t *msg)
{
    return send_message(bus, msg) != 0u;
}

bool cnuas_dbus_send_error(cnuas_dbus_t *bus, const cnuas_dbus_call_t *call,
                           const char *name, const char *text)
{
    cnuas_dbus_msg_t msg;

    if (!call->expects_reply) {
        return true;
    }

    cnuas_dbus_msg_init(bus, &msg, CNUAS_DBUS_ERROR);
    msg.destination = call->sender;
    msg.reply_serial = call->serial;
    msg.has_reply_serial = true;
    msg.error_name = name;
    msg.signature = "s";
    cnuas_dbus_w_string(&msg.body, text);

    return cnuas_dbus_send(bus, &msg);
}

/* One decoded inbound message: the header fields plus where the body starts. */
typedef struct {
    uint8_t type;
    uint8_t flags;
    uint32_t serial;
    uint32_t reply_serial;
    const char *path;
    const char *interface;
    const char *member;
    const char *sender;
    const char *error_name;
    const char *signature;
    size_t body_start;
    size_t body_len;
} inbound_t;

static bool receive_message(cnuas_dbus_t *bus, inbound_t *msg)
{
    if (!read_exact(bus->fd, bus->in, 16)) {
        return false;
    }

    if (bus->in[0] != 'l') {
        fprintf(stderr, "dbus: unsupported byte order '%c'\n", bus->in[0]);
        return false;
    }

    cnuas_dbus_reader_t r;

    cnuas_dbus_r_init(&r, bus->in, 16);
    r.pos = 4;

    const uint32_t body_len = cnuas_dbus_r_u32(&r);
    const uint32_t serial = cnuas_dbus_r_u32(&r);
    const uint32_t fields_len = cnuas_dbus_r_u32(&r);

    const size_t fields_end = 16u + fields_len;
    const size_t body_start = (fields_end + 7u) & ~(size_t)7u;
    const size_t total = body_start + body_len;

    if (total > sizeof(bus->in)) {
        fprintf(stderr, "dbus: inbound message of %zu bytes is too large\n",
                total);
        return false;
    }

    if (!read_exact(bus->fd, bus->in + 16, total - 16u)) {
        return false;
    }

    memset(msg, 0, sizeof(*msg));
    msg->type = bus->in[1];
    msg->flags = bus->in[2];
    msg->serial = serial;
    msg->body_start = body_start;
    msg->body_len = body_len;
    msg->path = "";
    msg->interface = "";
    msg->member = "";
    msg->sender = "";
    msg->error_name = "";
    msg->signature = "";

    cnuas_dbus_r_init(&r, bus->in, fields_end);
    r.pos = 16;

    while (r.pos < fields_end && !r.error) {
        cnuas_dbus_r_align(&r, 8);

        if (r.pos >= fields_end) {
            break;
        }

        const uint8_t code = cnuas_dbus_r_byte(&r);
        const char *type = cnuas_dbus_r_signature(&r);

        if (strcmp(type, "u") == 0) {
            const uint32_t value = cnuas_dbus_r_u32(&r);

            if (code == HEADER_REPLY_SERIAL) {
                msg->reply_serial = value;
            }
            continue;
        }

        if (strcmp(type, "g") == 0) {
            const char *value = cnuas_dbus_r_signature(&r);

            if (code == HEADER_SIGNATURE) {
                msg->signature = value;
            }
            continue;
        }

        /* Everything else this daemon cares about is a string or path. */
        const char *value = cnuas_dbus_r_string(&r);

        switch (code) {
        case HEADER_PATH:
            msg->path = value;
            break;
        case HEADER_INTERFACE:
            msg->interface = value;
            break;
        case HEADER_MEMBER:
            msg->member = value;
            break;
        case HEADER_SENDER:
            msg->sender = value;
            break;
        case HEADER_ERROR_NAME:
            msg->error_name = value;
            break;
        default:
            break;
        }
    }

    return !r.error;
}

static void to_call(const cnuas_dbus_t *bus, const inbound_t *msg,
                    cnuas_dbus_call_t *call)
{
    call->path = msg->path;
    call->interface = msg->interface;
    call->type = msg->type;
    call->member = msg->member;
    call->sender = msg->sender;
    call->signature = msg->signature;
    call->serial = msg->serial;
    call->expects_reply = (msg->flags & FLAG_NO_REPLY_EXPECTED) == 0u;
    cnuas_dbus_r_init(&call->body, bus->in + msg->body_start, msg->body_len);
}

static void dispatch(cnuas_dbus_t *bus, const inbound_t *msg)
{
    cnuas_dbus_call_t call;

    if (msg->type != CNUAS_DBUS_METHOD_CALL && msg->type != CNUAS_DBUS_SIGNAL) {
        return;
    }

    to_call(bus, msg, &call);

    if (bus->handler != NULL && bus->handler(bus->handler_ctx, bus, &call)) {
        return;
    }

    /* An unhandled signal is ordinary: the bus delivers everything a match
     * rule selects, and a rule is never exactly the set of interest. Only an
     * unanswered call is an error. */
    if (msg->type == CNUAS_DBUS_SIGNAL) {
        return;
    }

    cnuas_dbus_send_error(bus, &call, "org.freedesktop.DBus.Error.UnknownMethod",
                          "no such method on this object");
}

/* Sends a method call and waits for its reply, dispatching anything that
 * arrives in the meantime. Used only during connection setup. */
static bool call_sync(cnuas_dbus_t *bus, cnuas_dbus_msg_t *msg,
                      inbound_t *reply)
{
    const uint32_t serial = send_message(bus, msg);

    if (serial == 0u) {
        return false;
    }

    for (;;) {
        inbound_t in;

        if (!receive_message(bus, &in)) {
            return false;
        }

        if (in.reply_serial == serial) {
            if (in.type == CNUAS_DBUS_ERROR) {
                fprintf(stderr, "dbus: %s failed: %s\n", msg->member,
                        in.error_name);
                return false;
            }

            *reply = in;
            return true;
        }

        dispatch(bus, &in);
    }
}

cnuas_dbus_t *cnuas_dbus_connect_system(void)
{
    const char *address = getenv("DBUS_SYSTEM_BUS_ADDRESS");
    const char *path = "/run/dbus/system_bus_socket";

    if (address != NULL && strncmp(address, "unix:path=", 10) == 0) {
        path = address + 10;
    }

    cnuas_dbus_t *bus = calloc(1, sizeof(*bus));

    if (bus == NULL) {
        return NULL;
    }

    bus->serial = 1;
    bus->fd = socket(AF_UNIX, SOCK_STREAM, 0);

    if (bus->fd < 0) {
        fprintf(stderr, "dbus: socket: %s\n", strerror(errno));
        free(bus);
        return NULL;
    }

    struct sockaddr_un addr;

    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", path);

    if (connect(bus->fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        fprintf(stderr, "dbus: connect %s: %s\n", path, strerror(errno));
        close(bus->fd);
        free(bus);
        return NULL;
    }

    if (!authenticate(bus->fd)) {
        close(bus->fd);
        free(bus);
        return NULL;
    }

    cnuas_dbus_msg_t hello;
    inbound_t reply;

    cnuas_dbus_msg_init(bus, &hello, CNUAS_DBUS_METHOD_CALL);
    hello.destination = "org.freedesktop.DBus";
    hello.path = "/org/freedesktop/DBus";
    hello.interface = "org.freedesktop.DBus";
    hello.member = "Hello";

    if (!call_sync(bus, &hello, &reply)) {
        close(bus->fd);
        free(bus);
        return NULL;
    }

    cnuas_dbus_reader_t r;

    cnuas_dbus_r_init(&r, bus->in + reply.body_start, reply.body_len);
    snprintf(bus->unique_name, sizeof(bus->unique_name), "%s",
             cnuas_dbus_r_string(&r));

    return bus;
}

void cnuas_dbus_close(cnuas_dbus_t *bus)
{
    if (bus == NULL) {
        return;
    }

    close(bus->fd);
    free(bus);
}

int cnuas_dbus_fd(const cnuas_dbus_t *bus)
{
    return bus->fd;
}

const char *cnuas_dbus_unique_name(const cnuas_dbus_t *bus)
{
    return bus->unique_name;
}

bool cnuas_dbus_request_name(cnuas_dbus_t *bus, const char *name)
{
    cnuas_dbus_msg_t msg;
    inbound_t reply;

    cnuas_dbus_msg_init(bus, &msg, CNUAS_DBUS_METHOD_CALL);
    msg.destination = "org.freedesktop.DBus";
    msg.path = "/org/freedesktop/DBus";
    msg.interface = "org.freedesktop.DBus";
    msg.member = "RequestName";
    msg.signature = "su";
    cnuas_dbus_w_string(&msg.body, name);
    cnuas_dbus_w_u32(&msg.body, 0u);

    if (!call_sync(bus, &msg, &reply)) {
        return false;
    }

    cnuas_dbus_reader_t r;

    cnuas_dbus_r_init(&r, bus->in + reply.body_start, reply.body_len);

    /* 1 is DBUS_REQUEST_NAME_REPLY_PRIMARY_OWNER; anything else means somebody
     * else owns the name and this daemon must not pretend otherwise. */
    const uint32_t result = cnuas_dbus_r_u32(&r);

    if (result != 1u) {
        fprintf(stderr, "dbus: could not own %s (reply %u)\n", name, result);
        return false;
    }

    return true;
}

bool cnuas_dbus_add_match(cnuas_dbus_t *bus, const char *rule)
{
    cnuas_dbus_msg_t msg;
    inbound_t reply;

    cnuas_dbus_msg_init(bus, &msg, CNUAS_DBUS_METHOD_CALL);
    msg.destination = "org.freedesktop.DBus";
    msg.path = "/org/freedesktop/DBus";
    msg.interface = "org.freedesktop.DBus";
    msg.member = "AddMatch";
    msg.signature = "s";
    cnuas_dbus_w_string(&msg.body, rule);

    return call_sync(bus, &msg, &reply);
}

void cnuas_dbus_set_handler(cnuas_dbus_t *bus, cnuas_dbus_handler_fn fn,
                            void *ctx)
{
    bus->handler = fn;
    bus->handler_ctx = ctx;
}

bool cnuas_dbus_process(cnuas_dbus_t *bus, int timeout_ms)
{
    for (;;) {
        struct pollfd pfd;

        pfd.fd = bus->fd;
        pfd.events = POLLIN;
        pfd.revents = 0;

        const int ready = poll(&pfd, 1, timeout_ms);

        if (ready < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }

        if (ready == 0) {
            return true;
        }

        inbound_t msg;

        if (!receive_message(bus, &msg)) {
            return false;
        }

        dispatch(bus, &msg);

        /* Drain whatever else is already buffered before going back to the
         * caller, so a burst of introspection calls is answered promptly. */
        timeout_ms = 0;
    }
}
