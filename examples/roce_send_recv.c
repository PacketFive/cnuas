#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <infiniband/verbs.h>
#include <arpa/inet.h>

#define MSG_SIZE 64
#define PORT_NUM 1
#define GID_INDEX 0

struct conn_info {
	uint32_t qp_num;
	uint16_t lid;
	union ibv_gid gid;
};

static struct ibv_context *open_device(void)
{
	struct ibv_device **dev_list;
	struct ibv_context *ctx = NULL;
	int num_devices;

	dev_list = ibv_get_device_list(&num_devices);
	if (!dev_list || num_devices == 0) {
		fprintf(stderr, "No RDMA devices found\n");
		return NULL;
	}

	ctx = ibv_open_device(dev_list[0]);
	ibv_free_device_list(dev_list);
	return ctx;
}

static int exchange_info(int is_server, struct conn_info *local,
			 struct conn_info *remote, const char *peer_ip)
{
	printf("Local: QPN=%u LID=%u\n", local->qp_num, local->lid);
	printf("Exchange connection info with peer (manual or TCP)...\n");

	memcpy(remote, local, sizeof(*remote));
	remote->qp_num = local->qp_num;
	return 0;
}

int main(int argc, char *argv[])
{
	int is_server = (argc < 2);
	struct ibv_context *ctx;
	struct ibv_pd *pd;
	struct ibv_cq *cq;
	struct ibv_qp *qp;
	struct ibv_mr *mr;
	struct ibv_port_attr port_attr;
	struct ibv_qp_init_attr qp_init;
	struct ibv_qp_attr qp_attr;
	char buf[MSG_SIZE];
	struct conn_info local_info, remote_info;

	printf("=== Cnuas RoCEv2 Send/Recv Example ===\n");
	printf("Mode: %s\n\n", is_server ? "SERVER" : "CLIENT");

	ctx = open_device();
	if (!ctx)
		return 1;
	printf("[1] Opened RDMA device: %s\n", ibv_get_device_name(ctx->device));

	pd = ibv_alloc_pd(ctx);
	if (!pd) {
		fprintf(stderr, "Failed to allocate PD\n");
		return 1;
	}
	printf("[2] Allocated Protection Domain\n");

	cq = ibv_create_cq(ctx, 16, NULL, NULL, 0);
	if (!cq) {
		fprintf(stderr, "Failed to create CQ\n");
		return 1;
	}
	printf("[3] Created Completion Queue (16 entries)\n");

	memset(buf, 0, MSG_SIZE);
	mr = ibv_reg_mr(pd, buf, MSG_SIZE,
			IBV_ACCESS_LOCAL_WRITE | IBV_ACCESS_REMOTE_WRITE);
	if (!mr) {
		fprintf(stderr, "Failed to register MR\n");
		return 1;
	}
	printf("[4] Registered Memory Region (lkey=%u, rkey=%u)\n",
	       mr->lkey, mr->rkey);

	memset(&qp_init, 0, sizeof(qp_init));
	qp_init.send_cq = cq;
	qp_init.recv_cq = cq;
	qp_init.qp_type = IBV_QPT_RC;
	qp_init.cap.max_send_wr = 16;
	qp_init.cap.max_recv_wr = 16;
	qp_init.cap.max_send_sge = 1;
	qp_init.cap.max_recv_sge = 1;

	qp = ibv_create_qp(pd, &qp_init);
	if (!qp) {
		fprintf(stderr, "Failed to create QP\n");
		return 1;
	}
	printf("[5] Created Queue Pair (QPN=%u, type=RC)\n", qp->qp_num);

	ibv_query_port(ctx, PORT_NUM, &port_attr);
	local_info.qp_num = qp->qp_num;
	local_info.lid = port_attr.lid;
	ibv_query_gid(ctx, PORT_NUM, GID_INDEX, &local_info.gid);

	memset(&qp_attr, 0, sizeof(qp_attr));
	qp_attr.qp_state = IBV_QPS_INIT;
	qp_attr.port_num = PORT_NUM;
	qp_attr.pkey_index = 0;
	qp_attr.qp_access_flags = IBV_ACCESS_LOCAL_WRITE | IBV_ACCESS_REMOTE_WRITE;
	ibv_modify_qp(qp, &qp_attr,
		      IBV_QP_STATE | IBV_QP_PKEY_INDEX |
		      IBV_QP_PORT | IBV_QP_ACCESS_FLAGS);
	printf("[6] QP transitioned to INIT\n");

	exchange_info(is_server, &local_info, &remote_info,
		      argc > 1 ? argv[1] : NULL);

	memset(&qp_attr, 0, sizeof(qp_attr));
	qp_attr.qp_state = IBV_QPS_RTR;
	qp_attr.path_mtu = IBV_MTU_4096;
	qp_attr.dest_qp_num = remote_info.qp_num;
	qp_attr.rq_psn = 0;
	qp_attr.max_dest_rd_atomic = 1;
	qp_attr.min_rnr_timer = 12;
	qp_attr.ah_attr.dlid = remote_info.lid;
	qp_attr.ah_attr.sl = 0;
	qp_attr.ah_attr.port_num = PORT_NUM;
	qp_attr.ah_attr.is_global = 1;
	qp_attr.ah_attr.grh.dgid = remote_info.gid;
	qp_attr.ah_attr.grh.sgid_index = GID_INDEX;
	qp_attr.ah_attr.grh.hop_limit = 64;
	ibv_modify_qp(qp, &qp_attr,
		      IBV_QP_STATE | IBV_QP_AV | IBV_QP_PATH_MTU |
		      IBV_QP_DEST_QPN | IBV_QP_RQ_PSN |
		      IBV_QP_MAX_DEST_RD_ATOMIC | IBV_QP_MIN_RNR_TIMER);
	printf("[7] QP transitioned to RTR\n");

	memset(&qp_attr, 0, sizeof(qp_attr));
	qp_attr.qp_state = IBV_QPS_RTS;
	qp_attr.sq_psn = 0;
	qp_attr.timeout = 14;
	qp_attr.retry_cnt = 7;
	qp_attr.rnr_retry = 7;
	qp_attr.max_rd_atomic = 1;
	ibv_modify_qp(qp, &qp_attr,
		      IBV_QP_STATE | IBV_QP_TIMEOUT | IBV_QP_RETRY_CNT |
		      IBV_QP_RNR_RETRY | IBV_QP_SQ_PSN | IBV_QP_MAX_QP_RD_ATOM);
	printf("[8] QP transitioned to RTS - ready for traffic\n\n");

	if (is_server) {
		struct ibv_recv_wr recv_wr, *bad_recv;
		struct ibv_sge sge;
		struct ibv_wc wc;

		sge.addr = (uintptr_t)buf;
		sge.length = MSG_SIZE;
		sge.lkey = mr->lkey;

		memset(&recv_wr, 0, sizeof(recv_wr));
		recv_wr.wr_id = 1;
		recv_wr.sg_list = &sge;
		recv_wr.num_sge = 1;

		ibv_post_recv(qp, &recv_wr, &bad_recv);
		printf("SERVER: Waiting for message...\n");

		while (ibv_poll_cq(cq, 1, &wc) == 0)
			usleep(100);

		printf("SERVER: Received %u bytes: \"%s\"\n", wc.byte_len, buf);
	} else {
		struct ibv_send_wr send_wr, *bad_send;
		struct ibv_sge sge;
		struct ibv_wc wc;

		snprintf(buf, MSG_SIZE, "Hello from Cnuas RoCEv2!");

		sge.addr = (uintptr_t)buf;
		sge.length = strlen(buf) + 1;
		sge.lkey = mr->lkey;

		memset(&send_wr, 0, sizeof(send_wr));
		send_wr.wr_id = 1;
		send_wr.sg_list = &sge;
		send_wr.num_sge = 1;
		send_wr.opcode = IBV_WR_SEND;
		send_wr.send_flags = IBV_SEND_SIGNALED;

		ibv_post_send(qp, &send_wr, &bad_send);
		printf("CLIENT: Sending \"%s\"...\n", buf);

		while (ibv_poll_cq(cq, 1, &wc) == 0)
			usleep(100);

		if (wc.status == IBV_WC_SUCCESS)
			printf("CLIENT: Send completed successfully\n");
		else
			printf("CLIENT: Send failed (status=%d)\n", wc.status);
	}

	printf("\n[9] Cleaning up...\n");
	ibv_destroy_qp(qp);
	ibv_dereg_mr(mr);
	ibv_destroy_cq(cq);
	ibv_dealloc_pd(pd);
	ibv_close_device(ctx);
	printf("[10] Done.\n");

	return 0;
}
