// SPDX-License-Identifier: GPL-2.0-or-later OR MIT
/*
 * msgstream - a client/server message stream over RDMA.
 *
 * One program, one binary, three fabrics. The same executable runs over
 * native InfiniBand, over RoCEv2 on ordinary Ethernet, and over the
 * emulated CnuasNIC, because the verbs API is the same in all three
 * cases. What changes is how a queue pair is told where its peer is,
 * and that difference is printed at run time rather than described in
 * a comment.
 *
 * The program does two things that matter for AI and HPC workloads.
 *
 *   Two sided SEND/RECV. The receiver posts buffers in advance and is
 *   notified when each message lands. This is the familiar messaging
 *   model, and it is how control traffic and small collectives move.
 *
 *   One sided RDMA WRITE. The sender writes straight into memory on the
 *   far side. No receive is posted, no completion is raised there, and
 *   the remote CPU is never interrupted. This is the mechanism behind
 *   GPU to GPU parameter exchange, and the reason RDMA fabrics carry
 *   large model traffic at all.
 *
 * Usage:
 *   msgstream --server [options]
 *   msgstream --client <host> [options]
 *
 * Options:
 *   -d, --device <name>   RDMA device (default: first one found)
 *   -i, --ib-port <n>     device port (default: 1)
 *   -g, --gid-index <n>   GID index (default: auto-detect RoCEv2)
 *   -n, --count <n>       messages to send (default: 8)
 *   -p, --port <n>        TCP port for the bootstrap exchange (default: 18515)
 *   -q, --quiet           less explanation, for repeat runs
 */

#define _GNU_SOURCE
#include <arpa/inet.h>
#include <getopt.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <infiniband/verbs.h>

#define MSG_TEXT_LEN 96
#define WRITE_SLOT_LEN 256
#define DEFAULT_TCP_PORT 18515
#define DEFAULT_COUNT 8

/* A message as it appears on the wire. */
struct msg {
	uint32_t seq;
	uint32_t total;
	uint64_t t_send_ns;
	char text[MSG_TEXT_LEN];
};

/*
 * Everything the peer needs in order to address our queue pair.
 *
 * The InfiniBand fields and the RoCE fields are both present. Which of
 * them carries meaning is decided by the link layer: InfiniBand routes
 * on the LID, a 16 bit address handed out by the subnet manager, while
 * RoCE has no subnet manager and routes on the GID, which is the port
 * MAC and IP address folded into an IPv6 style identifier.
 */
struct peer_info {
	uint32_t qp_num;    /* queue pair number, both fabrics */
	uint32_t psn;       /* initial packet sequence number  */
	uint16_t lid;       /* InfiniBand only, 0 under RoCE   */
	uint8_t gid[16];    /* RoCE (and IB when routed)       */
	uint64_t write_addr;/* buffer the peer may RDMA WRITE  */
	uint32_t write_rkey;/* key authorising that write      */
} __attribute__((packed));

struct ctx {
	struct ibv_context *verbs;
	struct ibv_pd *pd;
	struct ibv_cq *cq;
	struct ibv_qp *qp;
	struct ibv_mr *msg_mr;
	struct ibv_mr *write_mr;
	struct msg *msg_buf;
	char *write_buf;

	struct ibv_port_attr port_attr;
	union ibv_gid local_gid;
	struct peer_info local;
	struct peer_info remote;

	const char *dev_name;
	int ib_port;
	int gid_index;
	int count;
	int tcp_port;
	int quiet;
	int is_server;
	const char *server_host;
};

static int g_quiet;

static void say(const char *fmt, ...)
{
	va_list ap;
	if (g_quiet)
		return;
	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
}

static void banner(const char *title)
{
	if (g_quiet)
		return;
	printf("\n\033[1;36m== %s ==\033[0m\n", title);
}

static uint64_t now_ns(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static const char *link_layer_name(uint8_t ll)
{
	switch (ll) {
	case IBV_LINK_LAYER_INFINIBAND:
		return "InfiniBand";
	case IBV_LINK_LAYER_ETHERNET:
		return "Ethernet (RoCE)";
	default:
		return "unspecified";
	}
}

static const char *mtu_name(enum ibv_mtu mtu)
{
	switch (mtu) {
	case IBV_MTU_256:  return "256";
	case IBV_MTU_512:  return "512";
	case IBV_MTU_1024: return "1024";
	case IBV_MTU_2048: return "2048";
	case IBV_MTU_4096: return "4096";
	default:           return "?";
	}
}

static void gid_to_str(const uint8_t *gid, char *out, size_t len)
{
	inet_ntop(AF_INET6, gid, out, (socklen_t)len);
}

/*
 * Pick a RoCEv2 GID.
 *
 * A RoCE port publishes several GIDs: RoCEv1 (an Ethernet framing that
 * is not routable) and RoCEv2 (UDP over IP, port 4791, which a normal
 * IP router will forward). They are distinguished only by index, and
 * the type is exposed through sysfs, so that is what is consulted here.
 * IPv4 mapped entries are preferred because they are what a real RoCE
 * deployment uses.
 */
static int detect_roce_v2_gid(const char *dev, int port)
{
	char path[512];
	int best = -1;

	for (int i = 0; i < 16; i++) {
		FILE *f;
		char type[64] = {0};

		snprintf(path, sizeof(path),
			 "/sys/class/infiniband/%s/ports/%d/gid_attrs/types/%d",
			 dev, port, i);
		f = fopen(path, "r");
		if (!f)
			continue;
		if (!fgets(type, sizeof(type), f)) {
			fclose(f);
			continue;
		}
		fclose(f);
		if (strncmp(type, "RoCE v2", 7) != 0)
			continue;

		/* Prefer an IPv4 mapped GID, otherwise take the first v2. */
		snprintf(path, sizeof(path),
			 "/sys/class/infiniband/%s/ports/%d/gids/%d",
			 dev, port, i);
		f = fopen(path, "r");
		if (f) {
			char g[64] = {0};
			if (fgets(g, sizeof(g), f) &&
			    strncmp(g, "0000:0000:0000:0000:0000:ffff:", 30) == 0) {
				fclose(f);
				return i;
			}
			fclose(f);
		}
		if (best < 0)
			best = i;
	}
	return best;
}

/* ------------------------------------------------------------------ */
/* TCP bootstrap                                                       */
/* ------------------------------------------------------------------ */

/*
 * RDMA cannot bootstrap itself: a queue pair can only be moved to the
 * ready state once it knows the peer's address, and that address has to
 * arrive by some other path. Production stacks use the RDMA connection
 * manager. A plain TCP socket is used here so the exchange is visible
 * rather than hidden behind a library.
 */
static int tcp_exchange(struct ctx *c, const struct peer_info *out,
			struct peer_info *in)
{
	int sock = -1, one = 1;
	char portstr[16];
	struct addrinfo hints, *res = NULL, *ai;

	snprintf(portstr, sizeof(portstr), "%d", c->tcp_port);
	memset(&hints, 0, sizeof(hints));
	hints.ai_family = AF_UNSPEC;   /* IPv4 or IPv6, whichever resolves */
	hints.ai_socktype = SOCK_STREAM;

	if (c->is_server) {
		int listen_fd = -1;

		hints.ai_flags = AI_PASSIVE;
		if (getaddrinfo(NULL, portstr, &hints, &res) != 0)
			return -1;

		for (ai = res; ai; ai = ai->ai_next) {
			listen_fd = socket(ai->ai_family, ai->ai_socktype,
					   ai->ai_protocol);
			if (listen_fd < 0)
				continue;
			setsockopt(listen_fd, SOL_SOCKET, SO_REUSEADDR,
				   &one, sizeof(one));
			if (bind(listen_fd, ai->ai_addr, ai->ai_addrlen) == 0)
				break;
			close(listen_fd);
			listen_fd = -1;
		}
		freeaddrinfo(res);
		if (listen_fd < 0) {
			fprintf(stderr, "cannot bind TCP %d\n", c->tcp_port);
			return -1;
		}
		listen(listen_fd, 1);
		say("  waiting for a client on TCP %d ...\n", c->tcp_port);
		sock = accept(listen_fd, NULL, NULL);
		close(listen_fd);
		if (sock < 0)
			return -1;
	} else {
		int err = getaddrinfo(c->server_host, portstr, &hints, &res);

		if (err != 0) {
			fprintf(stderr, "cannot resolve %s: %s\n",
				c->server_host, gai_strerror(err));
			return -1;
		}
		for (ai = res; ai; ai = ai->ai_next) {
			sock = socket(ai->ai_family, ai->ai_socktype,
				      ai->ai_protocol);
			if (sock < 0)
				continue;
			if (connect(sock, ai->ai_addr, ai->ai_addrlen) == 0)
				break;
			close(sock);
			sock = -1;
		}
		freeaddrinfo(res);
		if (sock < 0) {
			fprintf(stderr,
				"cannot reach %s on TCP %d\n",
				c->server_host, c->tcp_port);
			return -1;
		}
	}

	setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));

	if (write(sock, out, sizeof(*out)) != (ssize_t)sizeof(*out)) {
		close(sock);
		return -1;
	}
	{
		size_t got = 0;
		while (got < sizeof(*in)) {
			ssize_t r = read(sock, (char *)in + got, sizeof(*in) - got);
			if (r <= 0) {
				close(sock);
				return -1;
			}
			got += (size_t)r;
		}
	}

	/*
	 * Hold the socket open until the caller has finished. It doubles
	 * as the barrier that stops the client sending before the server
	 * has posted its receives.
	 */
	return sock;
}

