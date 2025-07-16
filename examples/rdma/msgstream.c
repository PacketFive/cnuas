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

/* ------------------------------------------------------------------ */
/* Queue pair setup                                                    */
/* ------------------------------------------------------------------ */

static int qp_to_init(struct ctx *c)
{
	struct ibv_qp_attr attr;

	memset(&attr, 0, sizeof(attr));
	attr.qp_state = IBV_QPS_INIT;
	attr.pkey_index = 0;
	attr.port_num = (uint8_t)c->ib_port;
	attr.qp_access_flags = IBV_ACCESS_LOCAL_WRITE |
			       IBV_ACCESS_REMOTE_WRITE |
			       IBV_ACCESS_REMOTE_READ;

	return ibv_modify_qp(c->qp, &attr,
			     IBV_QP_STATE | IBV_QP_PKEY_INDEX |
			     IBV_QP_PORT | IBV_QP_ACCESS_FLAGS);
}

/*
 * This function is the whole point of the demonstration.
 *
 * Moving a queue pair to Ready To Receive means telling it how to reach
 * the peer. On InfiniBand that is a LID, a small integer the subnet
 * manager assigned when it swept the fabric. On RoCE there is no subnet
 * manager and no LID, so the address is a GID carried in a Global
 * Routing Header, and the packet goes out as UDP to port 4791 over
 * ordinary IP.
 *
 * Same API, same structure, one branch.
 */
static int qp_to_rtr(struct ctx *c)
{
	struct ibv_qp_attr attr;
	int is_eth = (c->port_attr.link_layer == IBV_LINK_LAYER_ETHERNET);

	memset(&attr, 0, sizeof(attr));
	attr.qp_state = IBV_QPS_RTR;
	attr.path_mtu = c->port_attr.active_mtu;
	attr.dest_qp_num = c->remote.qp_num;
	attr.rq_psn = c->remote.psn;
	attr.max_dest_rd_atomic = 1;
	attr.min_rnr_timer = 12;

	attr.ah_attr.port_num = (uint8_t)c->ib_port;
	attr.ah_attr.sl = 0;
	attr.ah_attr.src_path_bits = 0;

	if (is_eth) {
		/* RoCE: address by GID, no LID exists. */
		attr.ah_attr.is_global = 1;
		attr.ah_attr.dlid = 0;
		memcpy(&attr.ah_attr.grh.dgid, c->remote.gid, 16);
		attr.ah_attr.grh.sgid_index = (uint8_t)c->gid_index;
		attr.ah_attr.grh.hop_limit = 255;
		attr.ah_attr.grh.traffic_class = 0;
		attr.ah_attr.grh.flow_label = 0;
	} else {
		/* InfiniBand: address by LID from the subnet manager. */
		attr.ah_attr.is_global = 0;
		attr.ah_attr.dlid = c->remote.lid;
	}

	return ibv_modify_qp(c->qp, &attr,
			     IBV_QP_STATE | IBV_QP_AV | IBV_QP_PATH_MTU |
			     IBV_QP_DEST_QPN | IBV_QP_RQ_PSN |
			     IBV_QP_MAX_DEST_RD_ATOMIC | IBV_QP_MIN_RNR_TIMER);
}

static int qp_to_rts(struct ctx *c)
{
	struct ibv_qp_attr attr;

	memset(&attr, 0, sizeof(attr));
	attr.qp_state = IBV_QPS_RTS;
	attr.timeout = 14;
	attr.retry_cnt = 7;
	attr.rnr_retry = 7;
	attr.sq_psn = c->local.psn;
	attr.max_rd_atomic = 1;

	return ibv_modify_qp(c->qp, &attr,
			     IBV_QP_STATE | IBV_QP_TIMEOUT |
			     IBV_QP_RETRY_CNT | IBV_QP_RNR_RETRY |
			     IBV_QP_SQ_PSN | IBV_QP_MAX_QP_RD_ATOMIC);
}

/* ------------------------------------------------------------------ */
/* Work request helpers                                                */
/* ------------------------------------------------------------------ */

static int post_recv(struct ctx *c, uint64_t wr_id)
{
	struct ibv_sge sge;
	struct ibv_recv_wr wr, *bad = NULL;

	memset(&sge, 0, sizeof(sge));
	sge.addr = (uintptr_t)c->msg_buf;
	sge.length = sizeof(struct msg);
	sge.lkey = c->msg_mr->lkey;

	memset(&wr, 0, sizeof(wr));
	wr.wr_id = wr_id;
	wr.sg_list = &sge;
	wr.num_sge = 1;

	return ibv_post_recv(c->qp, &wr, &bad);
}

static int post_send_msg(struct ctx *c, uint64_t wr_id)
{
	struct ibv_sge sge;
	struct ibv_send_wr wr, *bad = NULL;

	memset(&sge, 0, sizeof(sge));
	sge.addr = (uintptr_t)c->msg_buf;
	sge.length = sizeof(struct msg);
	sge.lkey = c->msg_mr->lkey;

	memset(&wr, 0, sizeof(wr));
	wr.wr_id = wr_id;
	wr.sg_list = &sge;
	wr.num_sge = 1;
	wr.opcode = IBV_WR_SEND;
	wr.send_flags = IBV_SEND_SIGNALED;

	return ibv_post_send(c->qp, &wr, &bad);
}

/* One sided: nothing is posted on the far side and nothing completes there. */
static int post_rdma_write(struct ctx *c, const char *payload, uint64_t wr_id)
{
	struct ibv_sge sge;
	struct ibv_send_wr wr, *bad = NULL;
	size_t len = strlen(payload) + 1;

	memset(c->write_buf, 0, WRITE_SLOT_LEN);
	memcpy(c->write_buf, payload, len);

	memset(&sge, 0, sizeof(sge));
	sge.addr = (uintptr_t)c->write_buf;
	sge.length = (uint32_t)len;
	sge.lkey = c->write_mr->lkey;

	memset(&wr, 0, sizeof(wr));
	wr.wr_id = wr_id;
	wr.sg_list = &sge;
	wr.num_sge = 1;
	wr.opcode = IBV_WR_RDMA_WRITE;
	wr.send_flags = IBV_SEND_SIGNALED;
	wr.wr.rdma.remote_addr = c->remote.write_addr;
	wr.wr.rdma.rkey = c->remote.write_rkey;

	return ibv_post_send(c->qp, &wr, &bad);
}

static int wait_completion(struct ctx *c, struct ibv_wc *wc, int timeout_s)
{
	uint64_t deadline = now_ns() + (uint64_t)timeout_s * 1000000000ull;

	for (;;) {
		int n = ibv_poll_cq(c->cq, 1, wc);
		if (n < 0) {
			fprintf(stderr, "ibv_poll_cq failed\n");
			return -1;
		}
		if (n > 0) {
			if (wc->status != IBV_WC_SUCCESS) {
				fprintf(stderr,
					"completion error: %s (opcode %d)\n",
					ibv_wc_status_str(wc->status),
					(int)wc->opcode);
				return -1;
			}
			return 0;
		}
		if (now_ns() > deadline) {
			fprintf(stderr, "timed out after %ds\n", timeout_s);
			return -1;
		}
	}
}

/* ------------------------------------------------------------------ */
/* Fabric report                                                       */
/* ------------------------------------------------------------------ */

static void print_fabric_report(struct ctx *c)
{
	char gidstr[64] = {0};
	int is_eth = (c->port_attr.link_layer == IBV_LINK_LAYER_ETHERNET);

	gid_to_str(c->local_gid.raw, gidstr, sizeof(gidstr));

	banner("Fabric");
	printf("  device            : %s port %d\n",
	       ibv_get_device_name(c->verbs->device), c->ib_port);
	printf("  link layer        : \033[1;33m%s\033[0m\n",
	       link_layer_name(c->port_attr.link_layer));
	printf("  active MTU        : %s bytes\n", mtu_name(c->port_attr.active_mtu));

	if (is_eth) {
		printf("  addressing        : GID index %d\n", c->gid_index);
		printf("  local GID         : %s\n", gidstr);
		printf("  LID               : not used on this fabric\n");
		printf("  transport         : RoCEv2, UDP destination port 4791 over IP\n");
		printf("  fabric management : none, the Ethernet switch forwards it\n");
		printf("  loss policy       : lossless behaviour must be configured\n"
		       "                      on the switch with PFC and ECN\n");
	} else {
		printf("  addressing        : LID 0x%04x, assigned by the subnet manager\n",
		       c->port_attr.lid);
		printf("  local GID         : %s\n", gidstr);
		printf("  transport         : native InfiniBand, no IP layer involved\n");
		printf("  fabric management : a subnet manager assigned this LID and\n"
		       "                      programmed the forwarding tables\n");
		printf("  loss policy       : credit based flow control, lossless by design\n");
	}
}

/* ------------------------------------------------------------------ */
/* Setup and teardown                                                  */
/* ------------------------------------------------------------------ */

static int setup(struct ctx *c)
{
	struct ibv_device **list;
	struct ibv_device *dev = NULL;
	int n = 0;

	list = ibv_get_device_list(&n);
	if (!list || n == 0) {
		fprintf(stderr,
			"No RDMA devices found.\n"
			"For native InfiniBand check that a subnet manager is running.\n"
			"For RoCE on plain Ethernet create a soft RoCE device:\n"
			"  sudo rdma link add roce0 type rxe netdev <iface>\n");
		return -1;
	}

	if (c->dev_name) {
		for (int i = 0; i < n; i++) {
			if (strcmp(ibv_get_device_name(list[i]), c->dev_name) == 0) {
				dev = list[i];
				break;
			}
		}
		if (!dev) {
			fprintf(stderr, "device %s not found. Available:\n", c->dev_name);
			for (int i = 0; i < n; i++)
				fprintf(stderr, "  %s\n", ibv_get_device_name(list[i]));
			ibv_free_device_list(list);
			return -1;
		}
	} else {
		dev = list[0];
	}

	c->verbs = ibv_open_device(dev);
	ibv_free_device_list(list);
	if (!c->verbs) {
		fprintf(stderr, "ibv_open_device failed\n");
		return -1;
	}

	if (ibv_query_port(c->verbs, (uint8_t)c->ib_port, &c->port_attr)) {
		fprintf(stderr, "ibv_query_port failed on port %d\n", c->ib_port);
		return -1;
	}

	if (c->port_attr.state != IBV_PORT_ACTIVE) {
		fprintf(stderr,
			"\nPort %d is %s, not ACTIVE.\n",
			c->ib_port, ibv_port_state_str(c->port_attr.state));
		if (c->port_attr.link_layer == IBV_LINK_LAYER_INFINIBAND)
			fprintf(stderr,
				"On InfiniBand a port stays in INIT until a subnet\n"
				"manager configures it. Start one with:\n"
				"  sudo systemctl start opensm\n");
		return -1;
	}

	if (c->port_attr.link_layer == IBV_LINK_LAYER_ETHERNET && c->gid_index < 0) {
		c->gid_index = detect_roce_v2_gid(
			ibv_get_device_name(c->verbs->device), c->ib_port);
		if (c->gid_index < 0) {
			fprintf(stderr, "no RoCEv2 GID found, pass --gid-index\n");
			return -1;
		}
	}
	if (c->gid_index < 0)
		c->gid_index = 0;

	if (ibv_query_gid(c->verbs, (uint8_t)c->ib_port, c->gid_index, &c->local_gid)) {
		fprintf(stderr, "ibv_query_gid failed for index %d\n", c->gid_index);
		return -1;
	}

	c->pd = ibv_alloc_pd(c->verbs);
	if (!c->pd) {
		fprintf(stderr, "ibv_alloc_pd failed\n");
		return -1;
	}

	c->cq = ibv_create_cq(c->verbs, 64, NULL, NULL, 0);
	if (!c->cq) {
		fprintf(stderr, "ibv_create_cq failed\n");
		return -1;
	}

	c->msg_buf = aligned_alloc(4096, sizeof(struct msg));
	c->write_buf = aligned_alloc(4096, WRITE_SLOT_LEN);
	if (!c->msg_buf || !c->write_buf) {
		fprintf(stderr, "buffer allocation failed\n");
		return -1;
	}
	memset(c->msg_buf, 0, sizeof(struct msg));
	memset(c->write_buf, 0, WRITE_SLOT_LEN);

	/*
	 * Registration pins the pages and hands the adapter a translation,
	 * so the card can reach this memory with no help from the kernel
	 * once traffic starts. It is what makes a zero copy data path
	 * possible, and it is why RDMA buffers are set up in advance.
	 */
	c->msg_mr = ibv_reg_mr(c->pd, c->msg_buf, sizeof(struct msg),
			       IBV_ACCESS_LOCAL_WRITE);
	c->write_mr = ibv_reg_mr(c->pd, c->write_buf, WRITE_SLOT_LEN,
				 IBV_ACCESS_LOCAL_WRITE | IBV_ACCESS_REMOTE_WRITE);
	if (!c->msg_mr || !c->write_mr) {
		fprintf(stderr, "ibv_reg_mr failed\n");
		return -1;
	}

	{
		struct ibv_qp_init_attr qia;
		memset(&qia, 0, sizeof(qia));
		qia.send_cq = c->cq;
		qia.recv_cq = c->cq;
		qia.cap.max_send_wr = 32;
		qia.cap.max_recv_wr = 32;
		qia.cap.max_send_sge = 1;
		qia.cap.max_recv_sge = 1;
		qia.qp_type = IBV_QPT_RC; /* reliable connected */

		c->qp = ibv_create_qp(c->pd, &qia);
		if (!c->qp) {
			fprintf(stderr, "ibv_create_qp failed\n");
			return -1;
		}
	}

	srand((unsigned)(now_ns() & 0xffffffff));
	c->local.qp_num = c->qp->qp_num;
	c->local.psn = (uint32_t)rand() & 0xffffff;
	c->local.lid = c->port_attr.lid;
	memcpy(c->local.gid, c->local_gid.raw, 16);
	c->local.write_addr = (uint64_t)(uintptr_t)c->write_buf;
	c->local.write_rkey = c->write_mr->rkey;

	return 0;
}

static void teardown(struct ctx *c)
{
	if (c->qp)
		ibv_destroy_qp(c->qp);
	if (c->msg_mr)
		ibv_dereg_mr(c->msg_mr);
	if (c->write_mr)
		ibv_dereg_mr(c->write_mr);
	if (c->cq)
		ibv_destroy_cq(c->cq);
	if (c->pd)
		ibv_dealloc_pd(c->pd);
	if (c->verbs)
		ibv_close_device(c->verbs);
	free(c->msg_buf);
	free(c->write_buf);
}

/* ------------------------------------------------------------------ */
/* Roles                                                               */
/* ------------------------------------------------------------------ */

static int run_server(struct ctx *c)
{
	struct ibv_wc wc;
	int sock;

	banner("Bootstrap");
	say("  queue pairs cannot find each other on their own, so the\n"
	    "  addresses are traded over an ordinary TCP socket first\n");

	sock = tcp_exchange(c, &c->local, &c->remote);
	if (sock < 0)
		return -1;

	say("  peer queue pair   : 0x%06x\n", c->remote.qp_num);
	if (c->port_attr.link_layer == IBV_LINK_LAYER_ETHERNET) {
		char g[64];
		gid_to_str(c->remote.gid, g, sizeof(g));
		say("  peer GID          : %s\n", g);
	} else {
		say("  peer LID          : 0x%04x\n", c->remote.lid);
	}

	banner("Connecting");
	if (qp_to_init(c) || qp_to_rtr(c) || qp_to_rts(c)) {
		fprintf(stderr, "queue pair transition failed\n");
		close(sock);
		return -1;
	}
	say("  queue pair is RESET -> INIT -> RTR -> RTS, connected\n");

	/* Receives must be posted before the peer is allowed to send. */
	if (post_recv(c, 0)) {
		fprintf(stderr, "ibv_post_recv failed\n");
		close(sock);
		return -1;
	}

	{
		char go = 'g';
		if (write(sock, &go, 1) != 1) {
			close(sock);
			return -1;
		}
	}

	banner("Receiving");
	/*
	 * Arrival gaps are measured with this host's own clock. A one way
	 * time cannot be quoted here, because the sender stamped its
	 * message with a different machine's clock and the two have no
	 * common epoch. What is reported is therefore local and true.
	 */
	printf("  %-5s %-14s %s\n", "seq", "gap", "payload");
	printf("  ----- -------------- ----------------------------------------\n");

	uint64_t prev_ns = 0;

	for (int i = 0; ; i++) {
		struct msg m;
		uint64_t t_now;

		if (wait_completion(c, &wc, 30))
			break;

		t_now = now_ns();
		memcpy(&m, c->msg_buf, sizeof(m));

		if (prev_ns == 0)
			printf("  %-5u %-14s %s\n", m.seq, "first", m.text);
		else
			printf("  %-5u %10.1f ms  %s\n", m.seq,
			       (double)(t_now - prev_ns) / 1e6, m.text);
		prev_ns = t_now;
		fflush(stdout);

		if (m.seq + 1 >= m.total)
			break;

		if (post_recv(c, (uint64_t)i + 1)) {
			fprintf(stderr, "ibv_post_recv failed\n");
			break;
		}
	}

	banner("One sided RDMA WRITE");
	say("  the client is now writing directly into this process's memory\n"
	    "  no receive was posted here and no completion will be raised here\n");

	{
		char go = 'w';
		if (write(sock, &go, 1) != 1) {
			close(sock);
			return -1;
		}
	}
	{
		char ack = 0;
		if (read(sock, &ack, 1) != 1) {
			close(sock);
			return -1;
		}
	}

	printf("  memory now reads  : \033[1;32m\"%s\"\033[0m\n", c->write_buf);
	say("  the CPU on this side was never interrupted to make that true\n");

	close(sock);
	banner("Done");
	return 0;
}

static int run_client(struct ctx *c)
{
	struct ibv_wc wc;
	int sock;

	banner("Bootstrap");
	say("  trading queue pair addresses with %s over TCP %d\n",
	    c->server_host, c->tcp_port);

	sock = tcp_exchange(c, &c->local, &c->remote);
	if (sock < 0)
		return -1;

	say("  peer queue pair   : 0x%06x\n", c->remote.qp_num);
	if (c->port_attr.link_layer == IBV_LINK_LAYER_ETHERNET) {
		char g[64];
		gid_to_str(c->remote.gid, g, sizeof(g));
		say("  peer GID          : %s\n", g);
	} else {
		say("  peer LID          : 0x%04x\n", c->remote.lid);
	}

	banner("Connecting");
	if (qp_to_init(c) || qp_to_rtr(c) || qp_to_rts(c)) {
		fprintf(stderr, "queue pair transition failed\n");
		close(sock);
		return -1;
	}
	say("  queue pair is RESET -> INIT -> RTR -> RTS, connected\n");

	/* Wait until the server has posted a receive. */
	{
		char go = 0;
		if (read(sock, &go, 1) != 1) {
			close(sock);
			return -1;
		}
	}

	banner("Sending");
	/*
	 * The time reported is from posting the work request to reaping
	 * its completion, measured on this host alone. For a reliable
	 * connection that completion means the far side acknowledged the
	 * message, so it is a genuine round trip through the fabric.
	 */
	printf("  %-5s %-14s %s\n", "seq", "post->ack", "payload");
	printf("  ----- -------------- ----------------------------------------\n");

	for (int i = 0; i < c->count; i++) {
		struct msg m;
		uint64_t t0, t1;

		memset(&m, 0, sizeof(m));
		m.seq = (uint32_t)i;
		m.total = (uint32_t)c->count;
		snprintf(m.text, sizeof(m.text),
			 "message %d of %d from client over %s",
			 i + 1, c->count,
			 c->port_attr.link_layer == IBV_LINK_LAYER_ETHERNET
				 ? "RoCEv2" : "InfiniBand");
		m.t_send_ns = now_ns();

		memcpy(c->msg_buf, &m, sizeof(m));

		t0 = now_ns();
		if (post_send_msg(c, (uint64_t)i)) {
			fprintf(stderr, "ibv_post_send failed\n");
			break;
		}
		if (wait_completion(c, &wc, 30))
			break;
		t1 = now_ns();

		printf("  %-5d %10.1f us  %s\n", i, (double)(t1 - t0) / 1000.0,
		       m.text);
		fflush(stdout);

		/* Let the far side re-post a receive before the next send. */
		usleep(120000);
	}

	/* Wait for the server to reach the one sided stage. */
	{
		char go = 0;
		if (read(sock, &go, 1) != 1) {
			close(sock);
			return -1;
		}
	}

	banner("One sided RDMA WRITE");
	{
		char payload[WRITE_SLOT_LEN];
		snprintf(payload, sizeof(payload),
			 "written straight into remote memory over %s",
			 c->port_attr.link_layer == IBV_LINK_LAYER_ETHERNET
				 ? "RoCEv2" : "InfiniBand");

		say("  target address    : 0x%llx\n",
		    (unsigned long long)c->remote.write_addr);
		say("  remote key        : 0x%08x\n", c->remote.write_rkey);

		if (post_rdma_write(c, payload, 9999)) {
			fprintf(stderr, "ibv_post_send (RDMA_WRITE) failed\n");
			close(sock);
			return -1;
		}
		if (wait_completion(c, &wc, 30)) {
			close(sock);
			return -1;
		}
		printf("  wrote             : \033[1;32m\"%s\"\033[0m\n", payload);
		say("  the remote CPU did no work and posted nothing\n");
	}

	{
		char ack = 'a';
		if (write(sock, &ack, 1) != 1) {
			close(sock);
			return -1;
		}
	}

	close(sock);
	banner("Done");
	return 0;
}

/* ------------------------------------------------------------------ */

static void usage(const char *p)
{
	printf("usage: %s --server [options]\n"
	       "       %s --client <host> [options]\n\n"
	       "  -d, --device <name>   RDMA device (default: first found)\n"
	       "  -i, --ib-port <n>     device port (default 1)\n"
	       "  -g, --gid-index <n>   GID index (default: auto-detect RoCEv2)\n"
	       "  -n, --count <n>       messages to send (default %d)\n"
	       "  -p, --port <n>        TCP bootstrap port (default %d)\n"
	       "  -q, --quiet           less explanatory output\n"
	       "  -l, --list            list RDMA devices and exit\n",
	       p, p, DEFAULT_COUNT, DEFAULT_TCP_PORT);
}

static void list_devices(void)
{
	struct ibv_device **list;
	int n = 0;

	list = ibv_get_device_list(&n);
	if (!list || n == 0) {
		printf("no RDMA devices found\n");
		return;
	}
	printf("%-16s %-18s %s\n", "device", "link layer", "state");
	printf("---------------- ------------------ ------------\n");
	for (int i = 0; i < n; i++) {
		struct ibv_context *ctx = ibv_open_device(list[i]);
		struct ibv_port_attr pa;

		if (!ctx)
			continue;
		if (ibv_query_port(ctx, 1, &pa) == 0)
			printf("%-16s %-18s %s\n",
			       ibv_get_device_name(list[i]),
			       link_layer_name(pa.link_layer),
			       ibv_port_state_str(pa.state));
		ibv_close_device(ctx);
	}
	ibv_free_device_list(list);
}

int main(int argc, char **argv)
{
	struct ctx c;
	int rc;

	memset(&c, 0, sizeof(c));
	c.ib_port = 1;
	c.gid_index = -1;
	c.count = DEFAULT_COUNT;
	c.tcp_port = DEFAULT_TCP_PORT;
	c.is_server = -1;

	/*
	 * Line buffer stdout so a live demonstration shows each message as
	 * it arrives, including when the output is piped to a log or a tee.
	 */
	setvbuf(stdout, NULL, _IOLBF, 0);

	static struct option opts[] = {
		{ "server",    no_argument,       0, 's' },
		{ "client",    required_argument, 0, 'c' },
		{ "device",    required_argument, 0, 'd' },
		{ "ib-port",   required_argument, 0, 'i' },
		{ "gid-index", required_argument, 0, 'g' },
		{ "count",     required_argument, 0, 'n' },
		{ "port",      required_argument, 0, 'p' },
		{ "quiet",     no_argument,       0, 'q' },
		{ "list",      no_argument,       0, 'l' },
		{ "help",      no_argument,       0, 'h' },
		{ 0, 0, 0, 0 }
	};

	for (;;) {
		int idx = 0;
		int ch = getopt_long(argc, argv, "sc:d:i:g:n:p:qlh", opts, &idx);
		if (ch == -1)
			break;
		switch (ch) {
		case 's': c.is_server = 1; break;
		case 'c': c.is_server = 0; c.server_host = optarg; break;
		case 'd': c.dev_name = optarg; break;
		case 'i': c.ib_port = atoi(optarg); break;
		case 'g': c.gid_index = atoi(optarg); break;
		case 'n': c.count = atoi(optarg); break;
		case 'p': c.tcp_port = atoi(optarg); break;
		case 'q': c.quiet = 1; g_quiet = 1; break;
		case 'l': list_devices(); return 0;
		case 'h': usage(argv[0]); return 0;
		default: usage(argv[0]); return 1;
		}
	}

	if (c.is_server < 0) {
		usage(argv[0]);
		return 1;
	}

	if (!c.quiet)
		printf("\n\033[1m""msgstream\033[0m  %s\n",
		       c.is_server ? "server" : "client");

	if (setup(&c)) {
		teardown(&c);
		return 1;
	}

	print_fabric_report(&c);

	rc = c.is_server ? run_server(&c) : run_client(&c);

	teardown(&c);
	return rc ? 1 : 0;
}
