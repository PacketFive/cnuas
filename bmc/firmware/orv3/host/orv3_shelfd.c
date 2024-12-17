// SPDX-License-Identifier: GPL-2.0-or-later OR MIT
/*
 * orv3_shelfd - an ORV3 power shelf on the host.
 *
 * The Cnuas power shelf normally runs as Cortex-M firmware on Renode
 * satellites hanging off a simulated RS-485 segment. That needs a cross
 * compiler and a simulator. This daemon links the same firmware sources
 * (orv3_psu.c, orv3_bbu.c, orv3_modbus.c, orv3_regmap.c) into a host
 * process and presents the segment as a TCP socket instead of a UART.
 *
 * Nothing about the ORV3 behaviour is reimplemented here. The plant
 * model, the register map and the Modbus RTU decoder are the firmware's
 * own. This file supplies a transport and a clock, which is all the
 * difference between the two.
 *
 * The multi-drop property is preserved exactly: every frame is offered
 * to every satellite, and all but the addressed one stay silent. That
 * is what makes an RS-485 bus work, and it is why a single TCP stream is
 * a faithful stand-in for the wire pair.
 *
 * Any ORV3 client can talk to it, including cnuas_facility.orv3 and
 * Meta's rackmon frame format.
 *
 *   ./orv3_shelfd [--port 3485] [--racks 2] [--load-amps 90]
 */


#include <errno.h>
#include <getopt.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "orv3_bbu.h"
#include "orv3_modbus.h"
#include "orv3_psu.h"

#define PSUS_PER_RACK 6
#define BBUS_PER_RACK 6
#define MAX_RACKS 4

struct shelf {
	orv3_psu_t psu[MAX_RACKS][PSUS_PER_RACK];
	orv3_bbu_t bbu[MAX_RACKS][BBUS_PER_RACK];
	int racks;
	/* Utility feed present at the rack's input. Losing it is what starts
	 * the BBU hand-over. */
	bool mains[MAX_RACKS];
	/* The rack has been shed, either by the state-of-charge policy or by
	 * an operator, and its supplies are held off. */
	bool shed[MAX_RACKS];
	pthread_mutex_t lock;
};

static struct shelf g_shelf;
static volatile sig_atomic_t g_stop;
static bool g_track_host;
static double g_load_amps = 90.0;
/*
 * A rack of this type is rated 6 kW across its six supplies, so one supply
 * delivers a kilowatt at full load, which is close to 21 A at the shelf's
 * output voltage. Idle is the baseboard, fans and switches with the
 * accelerators quiet. Tracking between these two keeps the reported draw
 * inside the rack's rating instead of running past it.
 */
static double g_idle_amps = 6.0;
static double g_peak_amps = 19.9;
/*
 * State of charge at which a rack running on batteries is shut down. A pack
 * that is run flat is damaged and cannot support the next event, so the rack
 * is dropped while there is still charge left to close files and park work.
 */
static double g_shed_soc_pct = 70.0;
/*
 * Pack capacity in ampere-hours. A shelf can be populated with different
 * packs, and the hold-up time follows directly from this and the load, so it
 * is left configurable rather than fixed.
 */
static double g_bbu_capacity_ah = 0.0; /* zero leaves the model's own value */

/*
 * Listening sockets, so a signal can take them down. A signal may be
 * delivered to any thread, so the one sitting in accept() cannot be relied
 * on to see EINTR. Shutting the socket makes the call return regardless of
 * which thread was interrupted. shutdown() is safe to call from a handler.
 */
static volatile sig_atomic_t g_listen_fd = -1;
static volatile sig_atomic_t g_control_fd = -1;

static void on_signal(int sig)
{
	(void)sig;
	g_stop = 1;
	if (g_listen_fd >= 0)
		shutdown((int)g_listen_fd, SHUT_RDWR);
	if (g_control_fd >= 0)
		shutdown((int)g_control_fd, SHUT_RDWR);
}

static double now_s(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

/*
 * Advance every satellite's plant model on a fixed cadence, exactly as
 * the firmware's main loop does on the MCU.
 */
/*
 * Fraction of the machine's CPU capacity in use since the previous call,
 * from /proc/stat. Returns a value between 0 and 1, or a negative number
 * if the file cannot be read.
 */
static double host_cpu_utilisation(void)
{
	static unsigned long long prev_idle, prev_total;
	unsigned long long v[10] = { 0 }, idle, total = 0;
	double d_idle, d_total;
	char line[512];
	FILE *f;
	int n;

	f = fopen("/proc/stat", "re");
	if (!f)
		return -1.0;
	if (!fgets(line, sizeof(line), f)) {
		fclose(f);
		return -1.0;
	}
	fclose(f);

	n = sscanf(line, "cpu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu",
		   &v[0], &v[1], &v[2], &v[3], &v[4], &v[5], &v[6], &v[7],
		   &v[8], &v[9]);
	if (n < 4)
		return -1.0;
	for (int i = 0; i < n; i++)
		total += v[i];
	idle = v[3] + v[4]; /* idle plus iowait */

	d_idle = (double)(idle - prev_idle);
	d_total = (double)(total - prev_total);
	prev_idle = idle;
	prev_total = total;

	if (d_total <= 0.0)
		return -1.0;
	return 1.0 - (d_idle / d_total);
}

/*
 * Apply the utility feed state to a rack. The supplies see it as loss of AC,
 * which raises AC_Not_OK and collapses their output, and the batteries see it
 * as the signal to take the bus over.
 *
 * Caller holds the shelf lock.
 */
static void apply_mains(int rack, bool present)
{
	g_shelf.mains[rack] = present;
	for (int i = 0; i < PSUS_PER_RACK; i++)
		g_shelf.psu[rack][i].ac_present = present;
	for (int i = 0; i < BBUS_PER_RACK; i++)
		g_shelf.bbu[rack][i].mains_present = present;
	if (present) {
		/* The feed is back, so the rack may come up again. */
		g_shelf.shed[rack] = false;
		for (int i = 0; i < PSUS_PER_RACK; i++)
			g_shelf.psu[rack][i].output_enabled = true;
	}
}

/* Hold a rack's supplies off, or release them. Caller holds the shelf lock. */
static void apply_shed(int rack, bool shed)
{
	g_shelf.shed[rack] = shed;
	for (int i = 0; i < PSUS_PER_RACK; i++)
		g_shelf.psu[rack][i].output_enabled = !shed;
}

/* Mean state of charge across a rack's packs, 0 to 100. */
static double rack_soc_pct(int rack)
{
	double sum = 0.0;

	for (int i = 0; i < BBUS_PER_RACK; i++)
		sum += g_shelf.bbu[rack][i].soc;
	return (sum / BBUS_PER_RACK) * 100.0;
}

static void *tick_thread(void *arg)
{
	double last = now_s();

	(void)arg;
	while (!g_stop) {
		double t, dt;

		usleep(200000); /* 5 Hz */
		t = now_s();
		dt = t - last;
		last = t;

		pthread_mutex_lock(&g_shelf.lock);
		if (g_track_host) {
			/*
			 * A sled draws idle current for its baseboard and
			 * fans whatever it is doing, and rises towards its
			 * peak as the accelerators are worked. Driving that
			 * fraction from the machine actually running the
			 * emulation means the shelf reports the cost of the
			 * work the operator can see running.
			 */
			double u = host_cpu_utilisation();

			if (u >= 0.0) {
				double amps = g_idle_amps +
					      (g_peak_amps - g_idle_amps) * u;

				/* Smooth it, since a rack's thermal and
				 * electrical response is not instantaneous. */
				g_load_amps += (amps - g_load_amps) * 0.25;
				for (int r = 0; r < g_shelf.racks; r++)
					for (int i = 0; i < PSUS_PER_RACK; i++)
						g_shelf.psu[r][i].load_current =
							g_load_amps;
			}
		}
		for (int r = 0; r < g_shelf.racks; r++) {
			/*
			 * With the feed gone the batteries carry the bus, so
			 * they see the rack's load rather than a nominal one.
			 * A shed rack draws nothing, which is what stops the
			 * discharge and preserves what is left in the packs.
			 */
			double bus_amps = (g_shelf.mains[r] || g_shelf.shed[r])
					  ? 0.0
					  : g_load_amps * PSUS_PER_RACK /
						    BBUS_PER_RACK;

			for (int i = 0; i < BBUS_PER_RACK; i++)
				g_shelf.bbu[r][i].load_current = bus_amps;

			for (int i = 0; i < PSUS_PER_RACK; i++)
				orv3_psu_tick(&g_shelf.psu[r][i], dt);
			for (int i = 0; i < BBUS_PER_RACK; i++)
				orv3_bbu_tick(&g_shelf.bbu[r][i], dt);

			/*
			 * Shed the rack once the packs reach the configured
			 * floor. Running them flat would damage them and leave
			 * nothing for the next event.
			 */
			if (!g_shelf.mains[r] && !g_shelf.shed[r] &&
			    rack_soc_pct(r) <= g_shed_soc_pct) {
				apply_shed(r, true);
				printf("rack %d shed at %.1f%% state of charge\n",
				       r, rack_soc_pct(r));
			}
		}
		pthread_mutex_unlock(&g_shelf.lock);
	}
	return NULL;
}

/*
 * Offer one frame to every satellite on the segment. At most one will
 * answer; the rest keep quiet because the unit address does not match.
 */
static size_t dispatch(const uint8_t *req, size_t len, uint8_t *resp, size_t cap)
{
	size_t n = 0;

	pthread_mutex_lock(&g_shelf.lock);
	for (int r = 0; r < g_shelf.racks; r++) {
		for (int i = 0; i < PSUS_PER_RACK; i++) {
			n = orv3_modbus_handle_frame(&g_shelf.psu[r][i].slave,
						     req, len, resp, cap);
			if (n)
				goto out;
		}
		for (int i = 0; i < BBUS_PER_RACK; i++) {
			n = orv3_modbus_handle_frame(&g_shelf.bbu[r][i].slave,
						     req, len, resp, cap);
			if (n)
				goto out;
		}
	}
out:
	pthread_mutex_unlock(&g_shelf.lock);
	return n;
}

/*
 * Modbus RTU has no length field, so a reader has to know how long a
 * request is from its function code. Frame boundaries on a real bus come
 * from an idle gap; on a stream they are inferred instead.
 */
static size_t expected_request_len(const uint8_t *buf, size_t have)
{
	if (have < 2)
		return 0;
	switch (buf[1]) {
	case 0x01: case 0x02: case 0x03: case 0x04:
	case 0x05: case 0x06:
		return 8;               /* addr fc a a b b crc crc */
	case 0x0f: case 0x10:
		if (have < 7)
			return 0;
		return 9 + buf[6];      /* header + byte count + crc */
	case 0x2b:
		return 11;
	default:
		return 8;
	}
}

static void *client_thread(void *arg)
{
	int fd = (int)(intptr_t)arg;
	uint8_t buf[512];
	size_t have = 0;

	for (;;) {
		ssize_t r;

		r = read(fd, buf + have, sizeof(buf) - have);
		if (r <= 0)
			break;
		have += (size_t)r;

		for (;;) {
			uint8_t resp[512];
			size_t n, want;

			want = expected_request_len(buf, have);
			if (want == 0 || have < want)
				break;

			n = dispatch(buf, want, resp, sizeof(resp));
			if (n > 0) {
				if (write(fd, resp, n) != (ssize_t)n)
					goto done;
			}
			memmove(buf, buf + want, have - want);
			have -= want;
		}

		if (have == sizeof(buf))
			have = 0; /* resynchronise on a hopeless stream */
	}
done:
	close(fd);
	return NULL;
}

/*
 * Operator control channel.
 *
 * The RS-485 segment carries the ORV3 protocol and nothing else, so faults
 * are injected out of band instead of by inventing registers the real map
 * does not have. One command per line, a short reply per command.
 */
static int g_control_port = 3486;

static void control_status(FILE *out)
{
	pthread_mutex_lock(&g_shelf.lock);
	fprintf(out, "shed-threshold %.1f\n", g_shed_soc_pct);
	for (int r = 0; r < g_shelf.racks; r++) {
		double out_w = 0.0, in_w = 0.0;

		for (int i = 0; i < PSUS_PER_RACK; i++) {
			out_w += orv3_psu_output_power(&g_shelf.psu[r][i]);
			in_w += g_shelf.psu[r][i].ac_present
					? orv3_psu_output_power(
						  &g_shelf.psu[r][i]) /
						  0.94
					: 0.0;
		}
		/*
		 * The bus is what the rack's systems actually run on. It is
		 * held by the supplies on utility and by the packs once the
		 * feed is gone, and only falls to nothing when the rack is
		 * shed.
		 */
		double bus_w = g_shelf.shed[r]
				       ? 0.0
				       : (g_shelf.mains[r]
						  ? out_w
						  : g_load_amps *
							    PSUS_PER_RACK *
							    ORV3_PSU_VOUT_48V);

		fprintf(out,
			"rack %d mains=%s state=%s soc=%.1f output_w=%.0f input_w=%.0f bus_w=%.0f\n",
			r, g_shelf.mains[r] ? "present" : "lost",
			g_shelf.shed[r] ? "shed"
					: (g_shelf.mains[r] ? "utility"
							    : "battery"),
			rack_soc_pct(r), out_w, in_w, bus_w);
	}
	pthread_mutex_unlock(&g_shelf.lock);
}

/* Parse an optional trailing rack number. Returns -1 for every rack. */
static int parse_rack(const char *tail)
{
	int rack;

	while (*tail == ' ')
		tail++;
	if (*tail == '\0')
		return -1;
	rack = atoi(tail);
	if (rack < 0 || rack >= g_shelf.racks)
		return -2;
	return rack;
}

static void control_execute(char *line, FILE *out)
{
	char *arg;

	while (*line == ' ')
		line++;
	arg = strchr(line, ' ');
	if (arg)
		*arg++ = '\0';
	else
		arg = line + strlen(line);

	if (!strcmp(line, "status")) {
		control_status(out);
	} else if (!strcmp(line, "mains")) {
		char *state = arg;
		char *tail = strchr(state, ' ');
		bool present;
		int rack;

		if (tail)
			*tail++ = '\0';
		else
			tail = state + strlen(state);
		if (strcmp(state, "on") && strcmp(state, "off")) {
			fprintf(out, "error: mains on|off [rack]\n");
			return;
		}
		present = !strcmp(state, "on");
		rack = parse_rack(tail);
		if (rack == -2) {
			fprintf(out, "error: no such rack\n");
			return;
		}
		pthread_mutex_lock(&g_shelf.lock);
		for (int r = 0; r < g_shelf.racks; r++)
			if (rack < 0 || rack == r)
				apply_mains(r, present);
		pthread_mutex_unlock(&g_shelf.lock);
		fprintf(out, "ok: mains %s\n", present ? "restored" : "lost");
	} else if (!strcmp(line, "rack")) {
		char *tail = strchr(arg, ' ');
		int rack;
		bool on;

		if (!tail) {
			fprintf(out, "error: rack N on|off\n");
			return;
		}
		*tail++ = '\0';
		rack = atoi(arg);
		if (rack < 0 || rack >= g_shelf.racks) {
			fprintf(out, "error: no such rack\n");
			return;
		}
		while (*tail == ' ')
			tail++;
		if (strcmp(tail, "on") && strcmp(tail, "off")) {
			fprintf(out, "error: rack N on|off\n");
			return;
		}
		on = !strcmp(tail, "on");
		pthread_mutex_lock(&g_shelf.lock);
		apply_shed(rack, !on);
		pthread_mutex_unlock(&g_shelf.lock);
		fprintf(out, "ok: rack %d %s\n", rack, on ? "powered" : "shed");
	} else if (!strcmp(line, "threshold")) {
		double pct = atof(arg);

		if (pct < 0.0 || pct > 100.0) {
			fprintf(out, "error: threshold 0..100\n");
			return;
		}
		pthread_mutex_lock(&g_shelf.lock);
		g_shed_soc_pct = pct;
		pthread_mutex_unlock(&g_shelf.lock);
		fprintf(out, "ok: shed threshold %.1f%%\n", pct);
	} else if (!strcmp(line, "reset")) {
		pthread_mutex_lock(&g_shelf.lock);
		for (int r = 0; r < g_shelf.racks; r++) {
			apply_mains(r, true);
			apply_shed(r, false);
			for (int i = 0; i < BBUS_PER_RACK; i++)
				g_shelf.bbu[r][i].soc = 1.0;
		}
		pthread_mutex_unlock(&g_shelf.lock);
		fprintf(out, "ok: shelf reset\n");
	} else if (!strcmp(line, "help")) {
		fprintf(out,
			"status                 rack power state and charge\n"
			"mains on|off [rack]    utility feed at the rack input\n"
			"rack N on|off          hold a rack's supplies off\n"
			"threshold PCT          charge at which a rack sheds\n"
			"reset                  feed restored, packs full\n"
			"quit                   close this session\n");
	} else if (line[0] != '\0') {
		fprintf(out, "error: unknown command, try help\n");
	}
}

static void *control_client(void *arg)
{
	int fd = (int)(intptr_t)arg;
	FILE *io = fdopen(fd, "r+");
	char line[256];

	if (!io) {
		close(fd);
		return NULL;
	}
	setvbuf(io, NULL, _IOLBF, 0);
	fprintf(io, "cnuas orv3 shelf control, try help\n");
	while (fgets(line, sizeof(line), io)) {
		line[strcspn(line, "\r\n")] = '\0';
		if (!strcmp(line, "quit") || !strcmp(line, "exit"))
			break;
		control_execute(line, io);
	}
	fclose(io);
	return NULL;
}

static void *control_thread(void *arg)
{
	struct sockaddr_in addr;
	int fd, one = 1;

	(void)arg;
	fd = socket(AF_INET, SOCK_STREAM, 0);
	if (fd < 0)
		return NULL;
	setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	memset(&addr, 0, sizeof(addr));
	addr.sin_family = AF_INET;
	addr.sin_addr.s_addr = INADDR_ANY;
	addr.sin_port = htons((uint16_t)g_control_port);
	if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		perror("control bind");
		close(fd);
		return NULL;
	}
	listen(fd, 4);
	g_control_fd = fd;
	printf("shelf control listening on TCP %d\n", g_control_port);

	while (!g_stop) {
		pthread_t ct;
		int c = accept(fd, NULL, NULL);

		if (c < 0) {
			if (errno == EINTR && !g_stop)
				continue;
			break;
		}
		pthread_create(&ct, NULL, control_client, (void *)(intptr_t)c);
		pthread_detach(ct);
	}
	close(fd);
	return NULL;
}

int main(int argc, char **argv)
{
	int port = 3485, racks = 2, listen_fd, one = 1;
	double load_amps = 90.0;
	struct sockaddr_in addr;
	pthread_t tid, ctl_tid;

	static struct option opts[] = {
		{ "port",      required_argument, 0, 'p' },
		{ "racks",     required_argument, 0, 'r' },
		{ "load-amps", required_argument, 0, 'l' },
		{ "idle-amps", required_argument, 0, 'i' },
		{ "peak-amps", required_argument, 0, 'k' },
		{ "track-host-load", no_argument,  0, 't' },
		{ "control-port", required_argument, 0, 'c' },
		{ "shed-soc",  required_argument, 0, 's' },
		{ "bbu-capacity-ah", required_argument, 0, 'b' },
		{ "help",      no_argument,       0, 'h' },
		{ 0, 0, 0, 0 }
	};

	for (;;) {
		int ch = getopt_long(argc, argv, "p:r:l:i:k:c:s:b:th", opts, NULL);
		if (ch == -1)
			break;
		switch (ch) {
		case 'p': port = atoi(optarg); break;
		case 'r': racks = atoi(optarg); break;
		case 'l': load_amps = atof(optarg); break;
		case 'i': g_idle_amps = atof(optarg); break;
		case 'k': g_peak_amps = atof(optarg); break;
		case 't': g_track_host = true; break;
		case 'c': g_control_port = atoi(optarg); break;
		case 's': g_shed_soc_pct = atof(optarg); break;
		case 'b': g_bbu_capacity_ah = atof(optarg); break;
		default:
			printf("usage: %s [--port N] [--racks N] "
			       "[--load-amps A] [--track-host-load "
			       "[--idle-amps A] [--peak-amps A]] "
			       "[--control-port N] [--shed-soc PCT] "
			       "[--bbu-capacity-ah AH]\n", argv[0]);
			return 0;
		}
	}
	if (racks < 1)
		racks = 1;
	if (racks > MAX_RACKS)
		racks = MAX_RACKS;

	setvbuf(stdout, NULL, _IOLBF, 0);
	g_load_amps = load_amps;
	signal(SIGINT, on_signal);
	signal(SIGTERM, on_signal);
	signal(SIGPIPE, SIG_IGN);

	memset(&g_shelf, 0, sizeof(g_shelf));
	g_shelf.racks = racks;
	pthread_mutex_init(&g_shelf.lock, NULL);

	for (int r = 0; r < racks; r++) {
		for (int i = 0; i < PSUS_PER_RACK; i++) {
			orv3_psu_t *p = &g_shelf.psu[r][i];

			if (!orv3_psu_init(p, orv3_psu_address((uint8_t)r,
							       (uint8_t)i),
					   (uint8_t)i)) {
				fprintf(stderr, "PSU init failed r%d s%d\n", r, i);
				return 1;
			}
			p->ac_input_voltage = 230.0;
			p->load_current = load_amps;
			p->inlet_temp_c = 24.0;
			p->ac_present = true;
			p->output_enabled = true;
		}
		for (int i = 0; i < BBUS_PER_RACK; i++) {
			orv3_bbu_t *b = &g_shelf.bbu[r][i];

			if (!orv3_bbu_init(b, orv3_bbu_address((uint8_t)r,
							       (uint8_t)i))) {
				fprintf(stderr, "BBU init failed r%d s%d\n", r, i);
				return 1;
			}
			b->mains_present = true;
			b->cell_temp_c = 26.0;
			if (g_bbu_capacity_ah > 0.0)
				b->full_capacity_ah = g_bbu_capacity_ah;
		}
		g_shelf.mains[r] = true;
		g_shelf.shed[r] = false;
	}

	printf("ORV3 power shelf: %d rack(s), %d PSUs and %d BBUs per rack\n",
	       racks, PSUS_PER_RACK, BBUS_PER_RACK);
	for (int r = 0; r < racks; r++)
		printf("  rack %d: PSU 0x%02x-0x%02x  BBU 0x%02x-0x%02x\n", r,
		       orv3_psu_address((uint8_t)r, 0),
		       orv3_psu_address((uint8_t)r, PSUS_PER_RACK - 1),
		       orv3_bbu_address((uint8_t)r, 0),
		       orv3_bbu_address((uint8_t)r, BBUS_PER_RACK - 1));

	pthread_create(&tid, NULL, tick_thread, NULL);
	pthread_create(&ctl_tid, NULL, control_thread, NULL);
	pthread_detach(ctl_tid);

	listen_fd = socket(AF_INET, SOCK_STREAM, 0);
	if (listen_fd < 0) {
		perror("socket");
		return 1;
	}
	setsockopt(listen_fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	memset(&addr, 0, sizeof(addr));
	addr.sin_family = AF_INET;
	addr.sin_addr.s_addr = INADDR_ANY;
	addr.sin_port = htons((uint16_t)port);
	if (bind(listen_fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
		perror("bind");
		return 1;
	}
	listen(listen_fd, 8);
	g_listen_fd = listen_fd;
	printf("RS-485 segment listening on TCP %d\n", port);

	while (!g_stop) {
		pthread_t ct;
		int fd = accept(listen_fd, NULL, NULL);

		if (fd < 0) {
			/* A signal interrupts the accept, and that is the only
			 * chance this thread gets to notice it was asked to
			 * stop, so the flag is rechecked rather than looping
			 * straight back into the call. */
			if (errno == EINTR && !g_stop)
				continue;
			break;
		}
		setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
		pthread_create(&ct, NULL, client_thread, (void *)(intptr_t)fd);
		pthread_detach(ct);
	}

	close(listen_fd);
	return 0;
}
