#include "cnuas_sensors.h"

#include "cnuas_dbus.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SENSOR_ROOT "/xyz/openbmc_project/sensors"

#define IFACE_VALUE "xyz.openbmc_project.Sensor.Value"
#define IFACE_AVAILABILITY "xyz.openbmc_project.State.Decorator.Availability"
#define IFACE_OPERATIONAL "xyz.openbmc_project.State.Decorator.OperationalStatus"
#define IFACE_ASSOCIATIONS "xyz.openbmc_project.Association.Definitions"

/* The RMC is the shelf manager, so it is also the thing that knows the power
 * shelf exists. Publishing the inventory item is not decoration: the object
 * mapper refuses to build an association whose endpoint is not on the bus, so
 * without this object every sensor's chassis association stays pending and
 * Redfish has nothing to hang the readings off. */
#define INVENTORY_ROOT "/xyz/openbmc_project/inventory"

#define IFACE_INV_ITEM "xyz.openbmc_project.Inventory.Item"
#define IFACE_INV_CHASSIS "xyz.openbmc_project.Inventory.Item.Chassis"
#define IFACE_INV_ASSET "xyz.openbmc_project.Inventory.Decorator.Asset"

#define CHASSIS_TYPE_RACKMOUNT \
    "xyz.openbmc_project.Inventory.Item.Chassis.ChassisType.RackMount"

#define UNIT_WATTS "xyz.openbmc_project.Sensor.Value.Unit.Watts"
#define UNIT_VOLTS "xyz.openbmc_project.Sensor.Value.Unit.Volts"
#define UNIT_AMPERES "xyz.openbmc_project.Sensor.Value.Unit.Amperes"
#define UNIT_DEGREES_C "xyz.openbmc_project.Sensor.Value.Unit.DegreesC"
#define UNIT_RPMS "xyz.openbmc_project.Sensor.Value.Unit.RPMS"
#define UNIT_PERCENT "xyz.openbmc_project.Sensor.Value.Unit.Percent"

/* Six measurements per PSU, three per BBU, plus the two rack totals. */
#define MAX_SENSORS (CNUAS_RMC_SHELF_SLOTS * 9u + 2u)

typedef struct {
    char path[128];
    const char *unit;
    double value;
    double min_value;
    double max_value;
    bool available;
    bool functional;
} sensor_t;

struct cnuas_sensors {
    cnuas_dbus_t *bus;
    char chassis[128];
    sensor_t sensor[MAX_SENSORS];
    unsigned count;
};

static sensor_t *add_sensor(cnuas_sensors_t *s, const char *category,
                            const char *name, const char *unit, double min_value,
                            double max_value)
{
    if (s->count >= MAX_SENSORS) {
        return NULL;
    }

    sensor_t *sensor = &s->sensor[s->count++];

    memset(sensor, 0, sizeof(*sensor));
    snprintf(sensor->path, sizeof(sensor->path), SENSOR_ROOT "/%s/%s", category,
             name);
    sensor->unit = unit;
    sensor->min_value = min_value;
    sensor->max_value = max_value;
    sensor->value = 0.0;
    sensor->available = false;
    sensor->functional = true;

    return sensor;
}

static sensor_t *find_sensor(cnuas_sensors_t *s, const char *path)
{
    for (unsigned i = 0; i < s->count; i++) {
        if (strcmp(s->sensor[i].path, path) == 0) {
            return &s->sensor[i];
        }
    }

    return NULL;
}

/* The object layout mirrors the shelf: six PSU slots, six BBU slots, and the
 * two rack totals that the facility twin and the power model consume. */
static void build_objects(cnuas_sensors_t *s)
{
    char name[64];

    for (unsigned slot = 0; slot < CNUAS_RMC_SHELF_SLOTS; slot++) {
        snprintf(name, sizeof(name), "psu%u_output_power", slot);
        add_sensor(s, "power", name, UNIT_WATTS, 0.0, 3300.0);

        snprintf(name, sizeof(name), "psu%u_input_power", slot);
        add_sensor(s, "power", name, UNIT_WATTS, 0.0, 3600.0);

        snprintf(name, sizeof(name), "psu%u_output_voltage", slot);
        add_sensor(s, "voltage", name, UNIT_VOLTS, 0.0, 60.0);

        snprintf(name, sizeof(name), "psu%u_output_current", slot);
        add_sensor(s, "current", name, UNIT_AMPERES, 0.0, 80.0);

        snprintf(name, sizeof(name), "psu%u_inlet", slot);
        add_sensor(s, "temperature", name, UNIT_DEGREES_C, -40.0, 125.0);

        snprintf(name, sizeof(name), "psu%u_fan", slot);
        add_sensor(s, "fan_tach", name, UNIT_RPMS, 0.0, 25000.0);
    }

    for (unsigned slot = 0; slot < CNUAS_RMC_SHELF_SLOTS; slot++) {
        snprintf(name, sizeof(name), "bbu%u_voltage", slot);
        add_sensor(s, "voltage", name, UNIT_VOLTS, 0.0, 60.0);

        snprintf(name, sizeof(name), "bbu%u_cell", slot);
        add_sensor(s, "temperature", name, UNIT_DEGREES_C, -40.0, 125.0);

        snprintf(name, sizeof(name), "bbu%u_charge", slot);
        add_sensor(s, "utilization", name, UNIT_PERCENT, 0.0, 100.0);
    }

    add_sensor(s, "power", "rack_output_power", UNIT_WATTS, 0.0, 20000.0);
    add_sensor(s, "power", "rack_input_power", UNIT_WATTS, 0.0, 22000.0);
}

/* --- Property marshalling ------------------------------------------------ */

/* Every object this daemon serves: the sensors, then the chassis. */
static unsigned object_count(const cnuas_sensors_t *s)
{
    return s->count + 1u;
}

static const char *object_path(const cnuas_sensors_t *s, unsigned index)
{
    return index < s->count ? s->sensor[index].path : s->chassis;
}

static bool is_chassis(const cnuas_sensors_t *s, const char *path)
{
    return strcmp(path, s->chassis) == 0;
}

static void write_associations(cnuas_dbus_writer_t *w, const char *chassis)
{
    cnuas_dbus_w_variant(w, "a(sss)");

    const cnuas_dbus_array_t array = cnuas_dbus_w_array_begin(w, 8u);

    cnuas_dbus_w_align(w, 8);
    cnuas_dbus_w_string(w, "chassis");
    cnuas_dbus_w_string(w, "all_sensors");
    cnuas_dbus_w_string(w, chassis);

    cnuas_dbus_w_array_end(w, array);
}

/* Writes one property as a variant. Returns false if the interface does not
 * have a property by that name, which is an error the caller must report. */
static bool write_property(cnuas_sensors_t *s, cnuas_dbus_writer_t *w,
                           const sensor_t *sensor, const char *interface,
                           const char *name)
{
    if (strcmp(interface, IFACE_VALUE) == 0) {
        if (strcmp(name, "Value") == 0) {
            cnuas_dbus_w_variant(w, "d");
            cnuas_dbus_w_double(w, sensor->value);
            return true;
        }
        if (strcmp(name, "MaxValue") == 0) {
            cnuas_dbus_w_variant(w, "d");
            cnuas_dbus_w_double(w, sensor->max_value);
            return true;
        }
        if (strcmp(name, "MinValue") == 0) {
            cnuas_dbus_w_variant(w, "d");
            cnuas_dbus_w_double(w, sensor->min_value);
            return true;
        }
        if (strcmp(name, "Unit") == 0) {
            cnuas_dbus_w_variant(w, "s");
            cnuas_dbus_w_string(w, sensor->unit);
            return true;
        }
        return false;
    }

    if (strcmp(interface, IFACE_AVAILABILITY) == 0 &&
        strcmp(name, "Available") == 0) {
        cnuas_dbus_w_variant(w, "b");
        cnuas_dbus_w_bool(w, sensor->available);
        return true;
    }

    if (strcmp(interface, IFACE_OPERATIONAL) == 0 &&
        strcmp(name, "Functional") == 0) {
        cnuas_dbus_w_variant(w, "b");
        cnuas_dbus_w_bool(w, sensor->functional);
        return true;
    }

    if (strcmp(interface, IFACE_ASSOCIATIONS) == 0 &&
        strcmp(name, "Associations") == 0) {
        write_associations(w, s->chassis);
        return true;
    }

    return false;
}

static void write_interface_properties(cnuas_sensors_t *s,
                                       cnuas_dbus_writer_t *w,
                                       const sensor_t *sensor,
                                       const char *interface)
{
    if (strcmp(interface, IFACE_VALUE) == 0) {
        cnuas_dbus_w_dict_double(w, "Value", sensor->value);
        cnuas_dbus_w_dict_double(w, "MaxValue", sensor->max_value);
        cnuas_dbus_w_dict_double(w, "MinValue", sensor->min_value);
        cnuas_dbus_w_dict_string(w, "Unit", sensor->unit);
    } else if (strcmp(interface, IFACE_AVAILABILITY) == 0) {
        cnuas_dbus_w_dict_bool(w, "Available", sensor->available);
    } else if (strcmp(interface, IFACE_OPERATIONAL) == 0) {
        cnuas_dbus_w_dict_bool(w, "Functional", sensor->functional);
    } else if (strcmp(interface, IFACE_ASSOCIATIONS) == 0) {
        cnuas_dbus_w_align(w, 8);
        cnuas_dbus_w_string(w, "Associations");
        write_associations(w, s->chassis);
    }
}

static bool write_chassis_property(cnuas_sensors_t *s, cnuas_dbus_writer_t *w,
                                   const char *interface, const char *name)
{
    (void)s;

    if (strcmp(interface, IFACE_INV_ITEM) == 0) {
        if (strcmp(name, "Present") == 0) {
            cnuas_dbus_w_variant(w, "b");
            cnuas_dbus_w_bool(w, true);
            return true;
        }
        if (strcmp(name, "PrettyName") == 0) {
            cnuas_dbus_w_variant(w, "s");
            cnuas_dbus_w_string(w, "Cnuas ORV3 Power Shelf");
            return true;
        }
        return false;
    }

    if (strcmp(interface, IFACE_INV_CHASSIS) == 0 &&
        strcmp(name, "Type") == 0) {
        cnuas_dbus_w_variant(w, "s");
        cnuas_dbus_w_string(w, CHASSIS_TYPE_RACKMOUNT);
        return true;
    }

    if (strcmp(interface, IFACE_INV_ASSET) == 0) {
        const char *value = NULL;

        if (strcmp(name, "Manufacturer") == 0) {
            value = "Cnuas";
        } else if (strcmp(name, "Model") == 0) {
            value = "ORV3 Power Shelf";
        } else if (strcmp(name, "PartNumber") == 0) {
            value = "CNUAS-ORV3-PWRSHLF";
        } else if (strcmp(name, "SerialNumber") == 0) {
            value = "CNUAS-VIRTUAL-0001";
        } else if (strcmp(name, "BuildDate") == 0 ||
                   strcmp(name, "SubModel") == 0 ||
                   strcmp(name, "SparePartNumber") == 0) {
            value = "";
        }

        if (value == NULL) {
            return false;
        }

        cnuas_dbus_w_variant(w, "s");
        cnuas_dbus_w_string(w, value);
        return true;
    }

    return false;
}

static void write_chassis_interface_properties(cnuas_sensors_t *s,
                                               cnuas_dbus_writer_t *w,
                                               const char *interface)
{
    (void)s;

    if (strcmp(interface, IFACE_INV_ITEM) == 0) {
        cnuas_dbus_w_dict_bool(w, "Present", true);
        cnuas_dbus_w_dict_string(w, "PrettyName", "Cnuas ORV3 Power Shelf");
    } else if (strcmp(interface, IFACE_INV_CHASSIS) == 0) {
        cnuas_dbus_w_dict_string(w, "Type", CHASSIS_TYPE_RACKMOUNT);
    } else if (strcmp(interface, IFACE_INV_ASSET) == 0) {
        cnuas_dbus_w_dict_string(w, "Manufacturer", "Cnuas");
        cnuas_dbus_w_dict_string(w, "Model", "ORV3 Power Shelf");
        cnuas_dbus_w_dict_string(w, "PartNumber", "CNUAS-ORV3-PWRSHLF");
        cnuas_dbus_w_dict_string(w, "SerialNumber", "CNUAS-VIRTUAL-0001");
        cnuas_dbus_w_dict_string(w, "BuildDate", "");
        cnuas_dbus_w_dict_string(w, "SubModel", "");
        cnuas_dbus_w_dict_string(w, "SparePartNumber", "");
    }
}

static const char *const CHASSIS_INTERFACES[] = {
    IFACE_INV_ITEM,
    IFACE_INV_CHASSIS,
    IFACE_INV_ASSET,
};

#define CHASSIS_INTERFACE_COUNT \
    (sizeof(CHASSIS_INTERFACES) / sizeof(CHASSIS_INTERFACES[0]))

static const char *const SENSOR_INTERFACES[] = {
    IFACE_VALUE,
    IFACE_AVAILABILITY,
    IFACE_OPERATIONAL,
    IFACE_ASSOCIATIONS,
};

#define SENSOR_INTERFACE_COUNT \
    (sizeof(SENSOR_INTERFACES) / sizeof(SENSOR_INTERFACES[0]))

/* --- Introspection ------------------------------------------------------- */

static const char INTROSPECT_HEADER[] =
    "<!DOCTYPE node PUBLIC \"-//freedesktop//DTD D-BUS Object Introspection "
    "1.0//EN\" \"http://www.freedesktop.org/standards/dbus/1.0/"
    "introspect.dtd\">\n<node>\n";

static void append(char *out, size_t cap, size_t *len, const char *text)
{
    const size_t n = strlen(text);

    if (*len + n + 1u > cap) {
        return;
    }

    memcpy(out + *len, text, n + 1u);
    *len += n;
}

/* Emits the XML for one node: the interfaces it implements, if it is a sensor,
 * and the immediate children of its path, so busctl tree can walk down. */
static void introspect(cnuas_sensors_t *s, const char *path, char *out,
                       size_t cap)
{
    size_t len = 0;

    out[0] = '\0';
    append(out, cap, &len, INTROSPECT_HEADER);
    append(out, cap, &len,
           "  <interface name=\"org.freedesktop.DBus.Peer\">\n"
           "    <method name=\"Ping\"/>\n"
           "  </interface>\n"
           "  <interface name=\"org.freedesktop.DBus.Introspectable\">\n"
           "    <method name=\"Introspect\">\n"
           "      <arg name=\"data\" type=\"s\" direction=\"out\"/>\n"
           "    </method>\n"
           "  </interface>\n");

    if (find_sensor(s, path) != NULL || is_chassis(s, path)) {
        append(out, cap, &len,
               "  <interface name=\"org.freedesktop.DBus.Properties\">\n"
               "    <method name=\"Get\">\n"
               "      <arg name=\"interface\" type=\"s\" direction=\"in\"/>\n"
               "      <arg name=\"property\" type=\"s\" direction=\"in\"/>\n"
               "      <arg name=\"value\" type=\"v\" direction=\"out\"/>\n"
               "    </method>\n"
               "    <method name=\"GetAll\">\n"
               "      <arg name=\"interface\" type=\"s\" direction=\"in\"/>\n"
               "      <arg name=\"properties\" type=\"a{sv}\" "
               "direction=\"out\"/>\n"
               "    </method>\n"
               "    <signal name=\"PropertiesChanged\">\n"
               "      <arg name=\"interface\" type=\"s\"/>\n"
               "      <arg name=\"changed\" type=\"a{sv}\"/>\n"
               "      <arg name=\"invalidated\" type=\"as\"/>\n"
               "    </signal>\n"
               "  </interface>\n");
    }

    if (is_chassis(s, path)) {
        append(out, cap, &len,
               "  <interface name=\"" IFACE_INV_ITEM "\">\n"
               "    <property name=\"Present\" type=\"b\" access=\"read\"/>\n"
               "    <property name=\"PrettyName\" type=\"s\" "
               "access=\"read\"/>\n"
               "  </interface>\n"
               "  <interface name=\"" IFACE_INV_CHASSIS "\">\n"
               "    <property name=\"Type\" type=\"s\" access=\"read\"/>\n"
               "  </interface>\n"
               "  <interface name=\"" IFACE_INV_ASSET "\">\n"
               "    <property name=\"Manufacturer\" type=\"s\" "
               "access=\"read\"/>\n"
               "    <property name=\"Model\" type=\"s\" access=\"read\"/>\n"
               "    <property name=\"PartNumber\" type=\"s\" "
               "access=\"read\"/>\n"
               "    <property name=\"SerialNumber\" type=\"s\" "
               "access=\"read\"/>\n"
               "    <property name=\"BuildDate\" type=\"s\" "
               "access=\"read\"/>\n"
               "    <property name=\"SubModel\" type=\"s\" "
               "access=\"read\"/>\n"
               "    <property name=\"SparePartNumber\" type=\"s\" "
               "access=\"read\"/>\n"
               "  </interface>\n");
    }

    if (find_sensor(s, path) != NULL) {
        append(out, cap, &len,
               "  <interface name=\"" IFACE_VALUE "\">\n"
               "    <property name=\"Value\" type=\"d\" access=\"read\"/>\n"
               "    <property name=\"MaxValue\" type=\"d\" access=\"read\"/>\n"
               "    <property name=\"MinValue\" type=\"d\" access=\"read\"/>\n"
               "    <property name=\"Unit\" type=\"s\" access=\"read\"/>\n"
               "  </interface>\n"
               "  <interface name=\"" IFACE_AVAILABILITY "\">\n"
               "    <property name=\"Available\" type=\"b\" access=\"read\"/>\n"
               "  </interface>\n"
               "  <interface name=\"" IFACE_OPERATIONAL "\">\n"
               "    <property name=\"Functional\" type=\"b\" "
               "access=\"read\"/>\n"
               "  </interface>\n"
               "  <interface name=\"" IFACE_ASSOCIATIONS "\">\n"
               "    <property name=\"Associations\" type=\"a(sss)\" "
               "access=\"read\"/>\n"
               "  </interface>\n");
    }

    if (strcmp(path, SENSOR_ROOT) == 0 || strcmp(path, INVENTORY_ROOT) == 0) {
        append(out, cap, &len,
               "  <interface name=\"org.freedesktop.DBus.ObjectManager\">\n"
               "    <method name=\"GetManagedObjects\">\n"
               "      <arg name=\"objects\" type=\"a{oa{sa{sv}}}\" "
               "direction=\"out\"/>\n"
               "    </method>\n"
               "  </interface>\n");
    }

    /* Children are whatever distinct next path segment appears below this
     * node. The table is small enough that a quadratic scan is cheaper than
     * maintaining a tree. */
    const size_t prefix = strcmp(path, "/") == 0 ? 0u : strlen(path);
    char seen[MAX_SENSORS + 1u][64];
    unsigned seen_count = 0;

    for (unsigned i = 0; i < object_count(s); i++) {
        const char *p = object_path(s, i);

        if (strncmp(p, path, prefix) != 0 || p[prefix] != '/') {
            continue;
        }

        const char *segment = p + prefix + 1u;
        const char *slash = strchr(segment, '/');
        const size_t seg_len =
            slash != NULL ? (size_t)(slash - segment) : strlen(segment);

        if (seg_len == 0u || seg_len >= sizeof(seen[0])) {
            continue;
        }

        bool duplicate = false;

        for (unsigned j = 0; j < seen_count; j++) {
            if (strlen(seen[j]) == seg_len &&
                strncmp(seen[j], segment, seg_len) == 0) {
                duplicate = true;
                break;
            }
        }

        if (duplicate || seen_count > MAX_SENSORS) {
            continue;
        }

        memcpy(seen[seen_count], segment, seg_len);
        seen[seen_count][seg_len] = '\0';
        seen_count++;

        append(out, cap, &len, "  <node name=\"");
        append(out, cap, &len, seen[seen_count - 1u]);
        append(out, cap, &len, "\"/>\n");
    }

    append(out, cap, &len, "</node>\n");
}

/* True when the path is one this daemon serves: a sensor, or one of the
 * directories above it. */
static bool path_exists(cnuas_sensors_t *s, const char *path)
{
    if (strcmp(path, "/") == 0) {
        return true;
    }

    const size_t len = strlen(path);

    for (unsigned i = 0; i < object_count(s); i++) {
        const char *p = object_path(s, i);

        if (strncmp(p, path, len) == 0 && (p[len] == '\0' || p[len] == '/')) {
            return true;
        }
    }

    return false;
}

/* --- Method dispatch ----------------------------------------------------- */

/* Writes the a{sa{sv}} an object contributes to GetManagedObjects and to
 * InterfacesAdded, which carry the same shape. */
static void write_object_interfaces(cnuas_sensors_t *s, cnuas_dbus_writer_t *w,
                                    const char *path)
{
    const sensor_t *sensor = find_sensor(s, path);
    const char *const *interfaces =
        sensor != NULL ? SENSOR_INTERFACES : CHASSIS_INTERFACES;
    const unsigned n = sensor != NULL ? (unsigned)SENSOR_INTERFACE_COUNT
                                      : (unsigned)CHASSIS_INTERFACE_COUNT;

    const cnuas_dbus_array_t list = cnuas_dbus_w_array_begin(w, 8u);

    for (unsigned k = 0; k < n; k++) {
        cnuas_dbus_w_align(w, 8);
        cnuas_dbus_w_string(w, interfaces[k]);

        const cnuas_dbus_array_t props = cnuas_dbus_w_array_begin(w, 8u);

        if (sensor != NULL) {
            write_interface_properties(s, w, sensor, interfaces[k]);
        } else {
            write_chassis_interface_properties(s, w, interfaces[k]);
        }

        cnuas_dbus_w_array_end(w, props);
    }

    cnuas_dbus_w_array_end(w, list);
}

static bool handle_get_managed_objects(cnuas_sensors_t *s, cnuas_dbus_t *bus,
                                       const cnuas_dbus_call_t *call)
{
    cnuas_dbus_msg_t reply;

    cnuas_dbus_reply_init(bus, &reply, call);
    reply.signature = "a{oa{sa{sv}}}";

    cnuas_dbus_writer_t *w = &reply.body;
    const cnuas_dbus_array_t objects = cnuas_dbus_w_array_begin(w, 8u);

    const size_t root = strlen(call->path);

    for (unsigned i = 0; i < object_count(s); i++) {
        const char *path = object_path(s, i);

        if (strncmp(path, call->path, root) != 0 || path[root] != '/') {
            continue;
        }

        cnuas_dbus_w_align(w, 8);
        cnuas_dbus_w_string(w, path);
        write_object_interfaces(s, w, path);
    }

    cnuas_dbus_w_array_end(w, objects);

    return cnuas_dbus_send(bus, &reply);
}

static bool handle_properties(cnuas_sensors_t *s, cnuas_dbus_t *bus,
                              const cnuas_dbus_call_t *call)
{
    sensor_t *sensor = find_sensor(s, call->path);
    const bool chassis = sensor == NULL && is_chassis(s, call->path);

    if (sensor == NULL && !chassis) {
        cnuas_dbus_send_error(bus, call,
                              "org.freedesktop.DBus.Error.UnknownObject",
                              "no sensor at this path");
        return true;
    }

    cnuas_dbus_reader_t body = call->body;

    if (strcmp(call->member, "Get") == 0) {
        const char *interface = cnuas_dbus_r_string(&body);
        const char *name = cnuas_dbus_r_string(&body);

        cnuas_dbus_msg_t reply;

        cnuas_dbus_reply_init(bus, &reply, call);
        reply.signature = "v";

        const bool written =
            chassis ? write_chassis_property(s, &reply.body, interface, name)
                    : write_property(s, &reply.body, sensor, interface, name);

        if (!written) {
            cnuas_dbus_send_error(bus, call,
                                  "org.freedesktop.DBus.Error.UnknownProperty",
                                  "no such property");
            return true;
        }

        return cnuas_dbus_send(bus, &reply);
    }

    if (strcmp(call->member, "GetAll") == 0) {
        const char *interface = cnuas_dbus_r_string(&body);

        cnuas_dbus_msg_t reply;

        cnuas_dbus_reply_init(bus, &reply, call);
        reply.signature = "a{sv}";

        const cnuas_dbus_array_t props =
            cnuas_dbus_w_array_begin(&reply.body, 8u);

        if (chassis) {
            if (interface[0] == '\0') {
                for (unsigned k = 0; k < CHASSIS_INTERFACE_COUNT; k++) {
                    write_chassis_interface_properties(s, &reply.body,
                                                       CHASSIS_INTERFACES[k]);
                }
            } else {
                write_chassis_interface_properties(s, &reply.body, interface);
            }
        } else if (interface[0] == '\0') {
            for (unsigned k = 0; k < SENSOR_INTERFACE_COUNT; k++) {
                write_interface_properties(s, &reply.body, sensor,
                                           SENSOR_INTERFACES[k]);
            }
        } else {
            write_interface_properties(s, &reply.body, sensor, interface);
        }

        cnuas_dbus_w_array_end(&reply.body, props);

        return cnuas_dbus_send(bus, &reply);
    }

    if (strcmp(call->member, "Set") == 0) {
        /* The shelf is the authority on these values; nothing on the bus gets
         * to overwrite what was read off the wire. */
        cnuas_dbus_send_error(bus, call,
                              "org.freedesktop.DBus.Error.PropertyReadOnly",
                              "sensor values come from the power shelf");
        return true;
    }

    return false;
}

#define MAPPER_NAME "xyz.openbmc_project.ObjectMapper"

/* The mapper holds its index in memory, so if it restarts it knows nothing
 * about objects that were announced before it came back, and the sensors
 * silently disappear from Redfish. Re-announcing when it takes its name again
 * puts them back. */
static bool on_name_owner_changed(cnuas_sensors_t *s,
                                  const cnuas_dbus_call_t *call)
{
    cnuas_dbus_reader_t body = call->body;
    const char *name = cnuas_dbus_r_string(&body);
    const char *old_owner = cnuas_dbus_r_string(&body);
    const char *new_owner = cnuas_dbus_r_string(&body);

    (void)old_owner;

    if (body.error || name == NULL || new_owner == NULL) {
        return true;
    }

    if (strcmp(name, MAPPER_NAME) == 0 && new_owner[0] != '\0') {
        cnuas_sensors_announce(s);
    }

    return true;
}

static bool on_method_call(void *ctx, cnuas_dbus_t *bus,
                           const cnuas_dbus_call_t *call)
{
    cnuas_sensors_t *s = ctx;

    if (call->type == CNUAS_DBUS_SIGNAL) {
        if (strcmp(call->interface, "org.freedesktop.DBus") == 0 &&
            strcmp(call->member, "NameOwnerChanged") == 0) {
            return on_name_owner_changed(s, call);
        }
        return false;
    }

    if (strcmp(call->interface, "org.freedesktop.DBus.Peer") == 0) {
        if (strcmp(call->member, "Ping") == 0) {
            cnuas_dbus_msg_t reply;

            cnuas_dbus_reply_init(bus, &reply, call);
            return cnuas_dbus_send(bus, &reply);
        }
        return false;
    }

    if (strcmp(call->interface, "org.freedesktop.DBus.Introspectable") == 0 &&
        strcmp(call->member, "Introspect") == 0) {
        static char xml[16384];

        if (!path_exists(s, call->path)) {
            cnuas_dbus_send_error(bus, call,
                                  "org.freedesktop.DBus.Error.UnknownObject",
                                  "no such object");
            return true;
        }

        introspect(s, call->path, xml, sizeof(xml));

        cnuas_dbus_msg_t reply;

        cnuas_dbus_reply_init(bus, &reply, call);
        reply.signature = "s";
        cnuas_dbus_w_string(&reply.body, xml);

        return cnuas_dbus_send(bus, &reply);
    }

    if (strcmp(call->interface, "org.freedesktop.DBus.ObjectManager") == 0 &&
        strcmp(call->member, "GetManagedObjects") == 0) {
        return handle_get_managed_objects(s, bus, call);
    }

    if (strcmp(call->interface, "org.freedesktop.DBus.Properties") == 0) {
        return handle_properties(s, bus, call);
    }

    return false;
}

/* --- Lifecycle ----------------------------------------------------------- */

cnuas_sensors_t *cnuas_sensors_start(const char *service, const char *chassis)
{
    cnuas_sensors_t *s = calloc(1, sizeof(*s));

    if (s == NULL) {
        return NULL;
    }

    snprintf(s->chassis, sizeof(s->chassis), "%s", chassis);
    build_objects(s);

    s->bus = cnuas_dbus_connect_system();

    if (s->bus == NULL) {
        free(s);
        return NULL;
    }

    if (!cnuas_dbus_request_name(s->bus, service)) {
        cnuas_dbus_close(s->bus);
        free(s);
        return NULL;
    }

    cnuas_dbus_set_handler(s->bus, on_method_call, s);
    cnuas_dbus_add_match(s->bus,
                         "type='signal',sender='org.freedesktop.DBus',"
                         "interface='org.freedesktop.DBus',"
                         "member='NameOwnerChanged',arg0='" MAPPER_NAME "'");
    cnuas_sensors_announce(s);

    return s;
}

void cnuas_sensors_stop(cnuas_sensors_t *sensors)
{
    if (sensors == NULL) {
        return;
    }

    cnuas_dbus_close(sensors->bus);
    free(sensors);
}

/* The object mapper learns interfaces from introspection but learns property
 * values, and therefore associations, only from InterfacesAdded or from
 * GetManagedObjects on a manager it already knows about. Announcing every
 * object at startup is what an ordinary OpenBMC daemon does when it creates
 * its objects, and it is what makes the chassis association appear. */
static void announce(cnuas_sensors_t *s, const char *path)
{
    cnuas_dbus_msg_t signal;

    cnuas_dbus_msg_init(s->bus, &signal, CNUAS_DBUS_SIGNAL);
    signal.path = find_sensor(s, path) != NULL ? SENSOR_ROOT : INVENTORY_ROOT;
    signal.interface = "org.freedesktop.DBus.ObjectManager";
    signal.member = "InterfacesAdded";
    signal.signature = "oa{sa{sv}}";

    cnuas_dbus_w_string(&signal.body, path);
    write_object_interfaces(s, &signal.body, path);

    cnuas_dbus_send(s->bus, &signal);
}

void cnuas_sensors_announce(cnuas_sensors_t *sensors)
{
    /* The chassis goes first: the mapper parks any association whose endpoint
     * it has not seen yet, so announcing the sensors first would leave every
     * one of them pending until something else happened to trigger a
     * re-check. */
    announce(sensors, sensors->chassis);

    for (unsigned i = 0; i < sensors->count; i++) {
        announce(sensors, sensors->sensor[i].path);
    }
}

static void emit_changed(cnuas_sensors_t *s, const sensor_t *sensor,
                         const char *interface, bool value_changed,
                         bool available_changed)
{
    cnuas_dbus_msg_t signal;

    cnuas_dbus_msg_init(s->bus, &signal, CNUAS_DBUS_SIGNAL);
    signal.path = sensor->path;
    signal.interface = "org.freedesktop.DBus.Properties";
    signal.member = "PropertiesChanged";
    signal.signature = "sa{sv}as";

    cnuas_dbus_w_string(&signal.body, interface);

    const cnuas_dbus_array_t changed =
        cnuas_dbus_w_array_begin(&signal.body, 8u);

    if (value_changed) {
        cnuas_dbus_w_dict_double(&signal.body, "Value", sensor->value);
    }
    if (available_changed) {
        cnuas_dbus_w_dict_bool(&signal.body, "Available", sensor->available);
    }

    cnuas_dbus_w_array_end(&signal.body, changed);

    const cnuas_dbus_array_t invalidated =
        cnuas_dbus_w_array_begin(&signal.body, 4u);

    cnuas_dbus_w_array_end(&signal.body, invalidated);

    cnuas_dbus_send(s->bus, &signal);
}

static void set_reading(cnuas_sensors_t *s, unsigned index, double value,
                        bool present)
{
    if (index >= s->count) {
        return;
    }

    sensor_t *sensor = &s->sensor[index];
    const bool value_changed = present && fabs(value - sensor->value) > 1e-9;
    const bool available_changed = present != sensor->available;

    if (present) {
        sensor->value = value;
    }

    sensor->available = present;

    if (value_changed) {
        emit_changed(s, sensor, IFACE_VALUE, true, false);
    }

    if (available_changed) {
        emit_changed(s, sensor, IFACE_AVAILABILITY, false, true);
    }
}

void cnuas_sensors_update(cnuas_sensors_t *sensors,
                          const cnuas_shelf_reading_t *shelf)
{
    unsigned index = 0;

    for (unsigned slot = 0; slot < CNUAS_RMC_SHELF_SLOTS; slot++) {
        const cnuas_psu_reading_t *psu = &shelf->psu[slot];

        set_reading(sensors, index++, psu->output_watts, psu->present);
        set_reading(sensors, index++, psu->input_watts, psu->present);
        set_reading(sensors, index++, psu->volts, psu->present);
        set_reading(sensors, index++, psu->amps, psu->present);
        set_reading(sensors, index++, psu->inlet_c, psu->present);
        set_reading(sensors, index++, (double)psu->fan_rpm, psu->present);
    }

    for (unsigned slot = 0; slot < CNUAS_RMC_SHELF_SLOTS; slot++) {
        const cnuas_bbu_reading_t *bbu = &shelf->bbu[slot];

        set_reading(sensors, index++, bbu->volts, bbu->present);
        set_reading(sensors, index++, bbu->cell_c, bbu->present);
        set_reading(sensors, index++, bbu->state_of_charge, bbu->present);
    }

    const bool any = shelf->psu_present > 0u;

    set_reading(sensors, index++, shelf->total_output_watts, any);
    set_reading(sensors, index++, shelf->total_input_watts, any);
}

int cnuas_sensors_fd(const cnuas_sensors_t *sensors)
{
    return cnuas_dbus_fd(sensors->bus);
}

bool cnuas_sensors_process(cnuas_sensors_t *sensors, int timeout_ms)
{
    return cnuas_dbus_process(sensors->bus, timeout_ms);
}
