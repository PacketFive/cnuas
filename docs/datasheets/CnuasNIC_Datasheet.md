---
docid: DS-CNU-003
revision: G
status: Published
subtitle: Virtual RDMA network adapter, RoCEv2 and native InfiniBand
---

# CnuasNIC, Datasheet

| Item | Value |
|---|---|
| Part | `cnuas-vnic` |
| Type | RoCEv2 + native InfiniBand virtual RDMA NIC, guest resident |
| Version | `@@VERSION:cnuasnic@@` |
| Repo | PacketFive/CnuasNIC |

> **Virtual device.** There is no CnuasNIC hardware. The QEMU `cnuas-vnic`
> device model is the device; its PCI identity comes from the QEMU range
> (`1b36`) reserved for devices that exist only in QEMU.

## 1. Overview

**CnuasNIC** is the per-VM RDMA network adapter of the Cnuas fabric. The
`cnuas-vnic` QEMU PCIe device, together with two kernel drivers and a
`libibverbs` provider, presents a fully functional RDMA NIC that speaks both
**RoCEv2** and **native InfiniBand** to the [CnuasSwitch](CnuasSwitch_Datasheet.md)
fabric. Standard verbs applications (perftest, `ibv_rc_pingpong`, MPI, NCCL,
UCX) run unmodified against it.

### Deployment modes

CnuasNIC is **the one Cnuas fabric component that requires a guest**. This is a
deliberate consequence of what it is for, and the distinction matters when
planning a deployment:

| Component | Runs on the host with no guest |
|---|---|
| [CnuasGPU](CnuasGPU_Datasheet.md) as a Soft-GPU | Yes |
| [CnuasSwitch](CnuasSwitch_Datasheet.md) | Yes |
| [CnuasLink](CnuasLink_Datasheet.md) | Yes |
| **CnuasNIC** | **No** |

The reason is structural. The value of CnuasNIC is that an **unmodified kernel
RDMA stack binds to it**, so the provider is written to the kernel `ib_uverbs`
ABI and the drivers bind to an emulated PCI function. Both of those need a
kernel with the device enumerated, which is what the guest supplies. A host-only
build would have to bypass the kernel stack, and would then no longer be
demonstrating the property the device exists to demonstrate.

Two clarifications, because both have been misread:

- The `userspace/` "standalone `libcnuas.so`" means the provider **built outside
  the rdma-core tree**. It does not mean the provider runs without the kernel
  driver.
- A host process can still speak to a switch port directly, which is how the
  fabric is tested without virtual machines. That exercises **CnuasSwitch**, not
  CnuasNIC, and it does not go through the verbs stack.

### Device forms

The PCI function is provided in one of two forms, with the same register
interface and the same guest drivers:

| Form | What provides the device | QEMU |
|---|---|---|
| QEMU device model (`cnuas-vnic`) | The PacketFive QEMU fork; the reference implementation | The fork |
| vfio-user device server (`cnuasnic-vfu`) | A host process attached through `vfio-user-pci` | Unmodified QEMU 10.1 or later, with shareable guest memory |

The server's build, options and limitations are in
`src/cnuasnic/vfio-user/README.md`. QEMU posts MMIO writes to a vfio-user
server, so the guest driver must include the posted-write flush in
`cnuas_xmit()`.

### Key features

- Requires a guest; the drivers bind an emulated PCI function and the provider uses `ib_uverbs`.
- Dual link layer: RoCEv2 (UDP/IPv4 encapsulation) and native InfiniBand (LRH+BTH).
- Reliable Connected (RC), Unreliable Datagram (UD), plus SMI/GSI management QPs.
- Full RDMA verb set: SEND/RECV, RDMA WRITE, RDMA READ, and atomics.
- Shared Receive Queue (SRQ) and InfiniBand multicast (attach/detach).
- Hardware-accurate ICRC compute on TX and validation on RX.
- MAD processing with a Subnet Management Agent (SMA) on QP0 and GSI on QP1.
- Drop-in `libibverbs` provider (`cnuas`, rdmav34 ABI), no app changes.
- Standard DMA-BUF memory-region registration for CnuasGPU BAR1 allocations.

## 2. Driver stack

```mermaid
flowchart TB
    APP["Verbs app<br/>perftest / pingpong / MPI / NCCL"]
    VERBS["libibverbs.so.1<br/>(stock rdma-core)"]
    PROV["libcnuas-rdmav34.so<br/>(CnuasNIC userspace provider)"]
    IB["cnuas_ib.ko<br/>ib_device driver (L3 / RDMA)"]
    NET["cnuas_net.ko<br/>netdev driver (L2)"]
    DEV["QEMU cnuas-vnic<br/>PCIe + MMIO + MSI"]
    SW["CnuasSwitch fabric<br/>(UDS SEQPACKET)"]

    APP --> VERBS --> PROV --> IB
    VERBS --> IB
    IB --> NET --> DEV --> SW

    classDef app fill:#fee2e2,stroke:#b91c1c,color:#7f1d1d
    classDef lib fill:#e0e7ff,stroke:#3730a3,color:#1e1b4b
    classDef k fill:#fef3c7,stroke:#92400e,color:#78350f
    classDef q fill:#dcfce7,stroke:#166534,color:#14532d
    class APP app
    class VERBS,PROV lib
    class IB,NET k
    class DEV,SW q
```

## 3. Functional specifications

| Parameter | Value |
|---|---|
| PCI vendor : device ID | `0x1B36` : `0x0017` (QEMU range) |
| Link layers | RoCEv2 (UDP dst 4791), native InfiniBand (LRH+BTH) |
| Ports per device | 1 (dual `port_immutable` personality) |
| QP types | RC, UD, SMI (QP0), GSI (QP1) |
| RDMA operations | SEND, RECV, RDMA WRITE, RDMA READ |
| Atomic operations | CMP_AND_SWP, FETCH_AND_ADD |
| Receive model | Per-QP receive queue and Shared Receive Queue (SRQ) |
| Multicast | InfiniBand multicast (`attach_mcast` / `detach_mcast`) |
| Max path MTU | Up to 4096 B |
| Integrity | Real ICRC compute on TX, validation on RX |
| Management | MAD post/recv, SMA GET/SET, directed-route SMPs |
| Multi-packet | Segmented WRITE/READ honouring negotiated path MTU |
| Peer memory | DMA-BUF MR import through `reg_user_mr_dmabuf` |

## 4. Kernel driver features

Two kernel modules make up the guest-side device.

### 4.1 `cnuas_net.ko`, netdev driver (L2)

- Implements `net_device_ops`: `ndo_open`, `ndo_stop`, `ndo_start_xmit`,
  `ndo_get_stats64`.
- Owns the PCIe device, the MMIO TX doorbell with its single transmit and
  receive slots, and the MSI (or INTx) interrupt.
- NAPI receive path; feeds RoCEv2/IB frames to/from the QEMU vNIC over UDS.

### 4.2 `cnuas_ib.ko`, InfiniBand `ib_device` driver (L3 / RDMA)

Implements the `ib_device_ops` verb set (registered against ib-core):

| Category | `ib_device_ops` entry points |
|---|---|
| Device / port | `query_device`, `query_port`, `query_gid`, `query_pkey`, `get_port_immutable`, `get_link_layer` |
| Protection domain | `alloc_pd`, `dealloc_pd` |
| User context | `alloc_ucontext`, `dealloc_ucontext` |
| Memory region | `reg_user_mr`, `reg_user_mr_dmabuf`, `dereg_mr` |
| Completion queue | `create_cq`, `destroy_cq`, `poll_cq`, `req_notify_cq` |
| Queue pair | `create_qp`, `modify_qp`, `destroy_qp` |
| Shared receive queue | `create_srq`, `modify_srq`, `query_srq`, `destroy_srq`, `post_srq_recv` |
| Address handle | `create_ah`, `create_user_ah`, `destroy_ah` |
| Data path | `post_send`, `post_recv` |
| Multicast | `attach_mcast`, `detach_mcast` |
| Management | `process_mad` (MAD/SMA on QP0/QP1) |

Additional in-driver logic: RC reliability (PSN/ACK/NAK), RDMA READ response
generation, atomics execution, ICRC compute/validate, LRH-aware RX dispatch, and
SMA attribute handlers.

Host-memory MRs use `ib_umem`; peer MRs retain a DMA-BUF and an I/O-memory
mapping. Common bounds-checked helpers service both backings across send,
receive, read, write and atomic paths. This is software-RNIC access to the
CnuasGPU BAR, not a physical PCIe peer-DMA performance claim.

## 5. Userspace provider features

- Provider name `cnuas`, against the rdma-core `rdmav34` ABI.
- Two libraries ship: `libcnuas-rdmav34.so`, a drop-in for the rdma-core tree,
  and a standalone `libcnuas.so` built without it.
- Installed to `/usr/lib/x86_64-linux-gnu/libibverbs/` and `dlopen()`ed by
  `libibverbs`.
- Implements the userspace `verbs_context_ops` mirror of the kernel verbs above
  (QP/CQ/SRQ/MR/AH create + post/poll fast paths via mapped doorbells).
- Kernel↔userspace ABI shared through `cnuas-abi.h` (command/response structs).

## 6. RDMA data flow (RoCEv2 SEND)

```mermaid
sequenceDiagram
    autonumber
    participant App_A as App (vm-a)
    participant Prov_A as libcnuas (vm-a)
    participant Kern_A as cnuas_ib+net (vm-a)
    participant CnuasSw as cnuas-vswitchd
    participant Kern_B as cnuas_ib+net (vm-b)
    participant App_B as App (vm-b)

    App_A->>Prov_A: ibv_post_send(SEND)
    Prov_A->>Kern_A: write() doorbell
    Kern_A->>Kern_A: build [eth][ip4][udp][bth][payload][icrc]
    Kern_A->>CnuasSw: SEQPACKET frame (port_0)
    CnuasSw->>CnuasSw: classify + FDB lookup + DCB
    CnuasSw->>Kern_B: SEQPACKET frame (port_1)
    Kern_B->>Kern_B: validate ICRC, parse BTH/RETH/AETH, copy payload
    Kern_B-->>CnuasSw: ACK frame
    CnuasSw-->>Kern_A: ACK frame
    Kern_A-->>Prov_A: completion CQE
    Prov_A-->>App_A: ibv_poll_cq returns
    Kern_B-->>App_B: receive CQE
```

## 7. Interfaces

| Interface | Description |
|---|---|
| Host bus | QEMU PCIe device (`cnuas-vnic`) or the `cnuasnic-vfu` vfio-user device server, advertises an emulated PCIe Gen5 x16 link |
| Fabric transport | UNIX domain socket to CnuasSwitch (shared fabric) |
| Kernel netdev | `cnuas_net.ko` (`net_device_ops`) |
| Kernel RDMA | `cnuas_ib.ko` (`ib_device`) |
| Verbs provider | `cnuas` (rdmav34), `libcnuas-rdmav34.so` |
| ABI header | `cnuas-abi.h` (kernel ↔ userspace) |

## 8. Verified consumers

`ibv_rc_pingpong`, perftest (`ib_send_bw`/`ib_write_bw`/`ib_read_bw`),
`ibstat` / `ibv_devinfo`, and NCCL/UCX build+link gates.

## 9. Typical usage

```bash
# In a guest VM with the cnuas-vnic PCIe device
sudo insmod kernel/cnuas_net.ko
sudo insmod kernel/cnuas_ib.ko
ibv_devices        # lists cnuas_0
ibv_devinfo
ib_send_bw         # perftest
```

## 10. Ordering / integration information

| Item | Value |
|---|---|
| Repo | `PacketFive/CnuasNIC` |
| Submodule path | `src/cnuasnic` (in `PacketFive/cnuas`) |
| Version | v0.1.0 |
| Language | C (GNU C, kernel + userspace) |
| License | GPL-2.0-or-later OR MIT (kernel modules GPL-only) |

## 11. Revision history

| Revision | Date | Notes |
|---|---|---|
| A | 2026-07-05 | Initial datasheet |
| B | 2026-07-05 | Added driver-stack diagram, full verbs table, kernel/userspace feature detail (through I5f) |
| C | 2026-08-12 | Recorded deployment modes and stated that a guest is required, unlike the other fabric components |
| D | 2026-08-21 | Added standard DMA-BUF MR registration and the CnuasGPU peer-memory data path |
| E | 2026-10-29 | Stated that CnuasNIC is a virtual device with no hardware, and updated the PCI device ID to the assigned `0x0017` |
| F | 2026-11-01 | Corrected the interrupt to one MSI vector and the device interface to a single TX doorbell with single transmit and receive slots |
| G | 2026-12-08 | Added the `cnuasnic-vfu` vfio-user device server as a second device form |
