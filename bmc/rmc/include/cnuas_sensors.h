/* Publication of the power shelf on the BMC's system bus.
 *
 * OpenBMC has one way of exposing a reading: an object under
 * /xyz/openbmc_project/sensors implementing xyz.openbmc_project.Sensor.Value.
 * Everything downstream, busctl, the object mapper, phosphor tooling and the
 * Redfish front end, works from that. So the RMC publishes one such object per
 * measurement it takes off the RS-485 segment, and the shelf becomes visible to
 * the standard tools without any of them knowing what Modbus is.
 */

#ifndef CNUAS_SENSORS_H
#define CNUAS_SENSORS_H

#include "cnuas_rmc.h"

#include <stdbool.h>

typedef struct cnuas_sensors cnuas_sensors_t;

/* Connects to the system bus, claims the service name and creates the objects
 * for a full shelf. Returns NULL if the bus is unreachable or the name is
 * already owned. */
cnuas_sensors_t *cnuas_sensors_start(const char *service, const char *chassis);

void cnuas_sensors_stop(cnuas_sensors_t *sensors);

/* Copies a sweep into the published objects, emitting PropertiesChanged for
 * every value that actually moved. */
void cnuas_sensors_update(cnuas_sensors_t *sensors,
                          const cnuas_shelf_reading_t *shelf);

/* Re-announces every object with InterfacesAdded, so a mapper that started
 * after this daemon, or restarted, picks the objects and their associations
 * up again. */
void cnuas_sensors_announce(cnuas_sensors_t *sensors);

/* The bus socket, so the daemon can wait on it alongside its own socket. */
int cnuas_sensors_fd(const cnuas_sensors_t *sensors);

/* Serves bus traffic for up to timeout_ms. Returns false if the connection
 * dropped, which the daemon treats as fatal. */
bool cnuas_sensors_process(cnuas_sensors_t *sensors, int timeout_ms);

#endif /* CNUAS_SENSORS_H */
