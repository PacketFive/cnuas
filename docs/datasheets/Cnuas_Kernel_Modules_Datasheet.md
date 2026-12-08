---
docid: DS-CNU-013
revision: E
status: Published
subtitle: Guest kernel modules for the emulated network, RDMA and accelerator devices
---

# Cnuas Kernel Modules, Datasheet

| Item | Value |
|---|---|
| Part | `cnuas_net.ko`, `cnuas_ib.ko`, `cnuasgpu.ko`, `cnuasgpu_host.ko` |
| Type | Guest and host Linux kernel drivers |
| Packages | `cnuas-nic-modules`, `cnuas-gpu-modules` |
| Version | `@@VERSION:cnuasnic@@` (NIC), `@@VERSION:cnuasgpu@@` (GPU) |
| Repos | PacketFive/CnuasNIC, PacketFive/CnuasGPU |

## 1. Overview

Three out-of-tree modules bind emulated PCI devices inside a Cnuas
guest. `cnuas_net.ko` presents a network interface, `cnuas_ib.ko` registers an
RDMA device with the kernel `ib_core` subsystem, and `cnuasgpu.ko` presents an
accelerator through a character device. Together they are the boundary between
guest software and the QEMU device models, and they are what makes unmodified
RDMA and accelerator software run against emulated parts.

The fourth module, `cnuasgpu_host.ko`, needs no PCI function or guest. It
creates a host-backed CnuasGPU character device for driver-ABI testing,
zero-copy mapping, pinned allocations, DMA-BUF sharing and asynchronous queues.
All four build against the Cnuas kernel fork; the GPU package ships both GPU
modules but only the PCI module is automatically loaded in the golden image.

### Key features

- Standard subsystem registration, so `ip`, `ethtool`, `ibv_devinfo`, `rdma` and
  `perftest` work without patches.
- Dual personality RDMA, RoCEv2 over Ethernet or native InfiniBand link layer.
- Reliable connected, unreliable datagram, shared receive queue, multicast and
  atomic operation support in the RDMA path.
- Direct mapping of accelerator device memory into user space.
- DMA-BUF export of accelerator allocations and DMA-BUF MR import by the RDMA
  module, with lifetime-safe backing and I/O-memory access.
- Sysfs attributes for inventory and telemetry collection.

## 2. Module summary

| Module | Version | Licence | Registers with | Node or interface |
|---|---|---|---|---|
| `cnuas_net` | 0.1.0 | Dual MIT/GPL | PCI, netdev, NAPI, ethtool | network interface |
| `cnuas_ib` | 0.2.0 | Dual MIT/GPL | PCI, `ib_core` | InfiniBand device |
| `cnuasgpu` | 0.1.0 | GPL | PCI, character device | `/dev/cnuasgpuN` |
| `cnuasgpu_host` | 0.1.0 | GPL | Character device, host pages, workqueues, DMA-BUF | `/dev/cnuasgpu_hostN` |

## 3. Network module, `cnuas_net.ko`

| Parameter | Value |
|---|---|
| PCI identity | Vendor `0x1b36`, device `0x0017` (QEMU range, virtual device) |
| Class | Network, other |
| Register window | BAR0, 4 KiB memory mapped |
| Maximum frame | 9216 bytes, interface MTU 9202 bytes |
| Interrupts | MSI or legacy line, one vector, receive completion and link change |
| Receive path | NAPI poll |
| Host transport | UNIX domain socket, `SOCK_SEQPACKET` |

### Network device operations

`ndo_open`, `ndo_stop`, `ndo_start_xmit`, `ndo_get_stats64`,
`ndo_set_mac_address`, `ndo_validate_addr`.

### Ethtool operations

`get_drvinfo`, `get_link`, `get_link_ksettings`, `get_strings`,
`get_sset_count`, `get_ethtool_stats`.

## 4. RDMA module, `cnuas_ib.ko`

`cnuas_ib.ko` layers on the same PCI function as `cnuas_net.ko` and registers an
InfiniBand device named `cnuas_ib` with the kernel RDMA core.

### 4.1 Reported device attributes

| Attribute | Value |
|---|---|
| Firmware version | `0x000100` |
| Hardware version | 1 |
| Maximum queue pairs | 256 |
| Maximum work requests per queue pair | 4096 |
| Maximum completion queues | 256 |
| Maximum completion queue entries | 4096 |
| Maximum memory regions | 256 |
| Maximum protection domains | 64 |
| Maximum scatter gather entries | 16 |
| Outstanding read and atomic operations | 16 |
| Atomic capability | Performed by the adapter |
| Partition keys | 1 |
| Multicast groups | 256 |
| Queue pairs per multicast group | 256 |
| GID table length | 1024 in RoCE mode, 1 in native InfiniBand mode |
| Path MTU | Up to 4096 bytes |
| Maximum message size | 2 GiB less one byte |
| Reported speed and width | EDR, 4X |

### 4.2 Verbs implemented

| Group | Operations |
|---|---|
| Device and port | `query_device`, `query_port`, `query_gid`, `query_pkey`, `get_link_layer`, `get_port_immutable` |
| Management | `process_mad` |
| Context | `alloc_ucontext`, `dealloc_ucontext` |
| Protection domain | `alloc_pd`, `dealloc_pd` |
| Address handle | `create_ah`, `create_user_ah`, `destroy_ah` |
| Queue pair | `create_qp`, `modify_qp`, `destroy_qp`, `post_send`, `post_recv` |
| Completion queue | `create_cq`, `destroy_cq`, `poll_cq`, `req_notify_cq` |
| Memory region | `reg_user_mr`, `reg_user_mr_dmabuf`, `dereg_mr` |
| Shared receive queue | `create_srq`, `modify_srq`, `query_srq`, `destroy_srq`, `post_srq_recv` |
| Multicast | `attach_mcast`, `detach_mcast` |

### 4.3 Wire protocol

The host and guest agree on the header layout declared in `cnuas_proto.h`.

| Element | Value |
|---|---|
| Headers | Local route, global route, base transport, RDMA extended, atomic extended, atomic acknowledge extended, datagram extended |
| RoCEv2 encapsulation | UDP destination port 4791 |
| Global route next header | `0x1b` |
| Base transport version | 0 |
| Default partition key | `0xffff` |
| Datagram multicast destination queue pair | `0x00ffffff` |
| Opcodes | Reliable connected send, write, read, acknowledge and atomic; unreliable datagram send |

### 4.4 Link layer selection

The link layer is chosen by module parameter. In Ethernet mode the device
reports RoCEv2 with a full GID table. In native InfiniBand mode it reports the
InfiniBand link layer, advertises subnet manager, notice and trap port
capabilities, and reduces the GID table to a single entry. A single port cannot
present both at once in this revision.

!!! warning "No user space management datagram device"
    Management datagrams are handled inside `process_mad`. There is no
    `ib_umad` character device, so user space tools that open `/dev/infiniband/umadN`,
    including a stock `opensm`, cannot attach. Native InfiniBand fabrics are
    instead managed by the subnet manager built into
    [CnuasSwitch](CnuasSwitch_Datasheet.md). Adding the character device is
    tracked work and gates kernel upstreaming.

## 5. Accelerator module, `cnuasgpu.ko`

When the module successfully probes a QEMU CnuasGPU PCI function, it allocates
a minor number, registers a `cdev`, and creates one class device named
`cnuasgpuN`. With the usual `devtmpfs`/udev setup this appears as
`/dev/cnuasgpuN`. Multiple emulated PCI functions therefore produce
`/dev/cnuasgpu0`, `/dev/cnuasgpu1`, and so on. This kernel-backed PCIe path is
separate from Soft-GPU mode, which is an in-process library backend and does
not load `cnuasgpu.ko`.

| Parameter | Value |
|---|---|
| QEMU PCI identity | Vendor `0x1b36`, device `0x0018` (QEMU range, virtual device) |
| Class | Processing accelerator, co-processor |
| Register window | BAR0, 64 KiB memory mapped |
| Device memory | BAR1 on the QEMU device model, BAR2 on the vfio-user device server; RAM backed, 256 MiB by default. The module uses BAR1 when it is implemented and BAR2 otherwise |
| Interrupts | MSI, one vector, interrupt pin 1 |
| Character device | `/dev/cnuasgpuN` |
| Sysfs class | `/sys/class/cnuasgpu/` |
| Sysfs attributes | `gpu_id`, `sm_count`, `devmem_size`, `devmem_used`, `link_up`, `link_rx_ready`, `peer_rdma`, `export_align`, `exports` |
| Allocator | Page aligned bump pointer; exports retain orphaned allocations until the last DMA-BUF closes |
| User mapping | `mmap` of the device memory BAR with write combining |

### Register map, BAR0

| Offset | Register |
|---|---|
| `0x000` | Vendor identity |
| `0x004` | Device identity |
| `0x008` | Revision |
| `0x00c` | Firmware version |
| `0x010` | Accelerator identity |
| `0x014` | Streaming multiprocessor count |
| `0x018` | Lanes per multiprocessor |
| `0x01c` | Tensor tile size |
| `0x020`, `0x024` | Device memory size, low and high halves |
| `0x100` | Interrupt status |
| `0x104` | Interrupt mask |
| `0x200` | Fabric link status |
| `0x204`, `0x208` | Fabric transmit offset, low and high halves |
| `0x20c` | Fabric transmit length |
| `0x210` | Fabric transmit doorbell |
| `0x214`, `0x218` | Fabric receive offset, low and high halves |
| `0x21c` | Fabric receive buffer size |
| `0x220` | Fabric receive length |
| `0x224` | Fabric receive consume |

The fabric registers at `0x200` and above carry
[CnuasLink](CnuasLink_Datasheet.md) traffic. The device model connects to the
link switch daemon over a UNIX domain socket given by the `cnuaslink_socket`
property.

## 6. Host accelerator module, `cnuasgpu_host.ko`

The host module owns a separate major, minor space and class from the PCI
module, so both can coexist and unload independently.

| Parameter | Default | Purpose |
|---|---:|---|
| `devices` | 1 | Number of `/dev/cnuasgpu_hostN` nodes |
| `devmem_mb` | 64 | Page-backed arena size per node |
| `pinned_max_mb` | 32 | Per-node committed pinned-memory ceiling |
| `zerocopy`, `pinned`, `dmabuf`, `async` | enabled | Independent feature controls |
| `queue_depth`, `batch_max` | 64, 32 | Per-open asynchronous limits |
| `devnode_mode` | `0600` | Node permission mask |

See [CnuasGPU Host Character Device](../CnuasGPU_Host_CharDev.md) for UAPI,
lifetime, security, installation and performance interpretation.

## 7. Validation

| Feature | Test |
|---|---|
| RoCEv2 end to end between two guests | `tests/test_rocev2_e2e.py` |
| Native InfiniBand end to end | `tests/test_ib_e2e.py` |
| Ethernet and InfiniBand forwarding | `tests/test_eth_forwarding.py`, `tests/test_ib_forwarding.py` |
| Accelerator information, allocate, copy, free | `driver/test/cnuasgpu_smoke.c` |
| Peer-memory ABI and userspace ownership/error paths | `peermem/test/peermem_abi_smoke`, `peermem/test/peermem_api_smoke` |
| GPU-memory RDMA transfer | `peermem` device smoke, gated on guest devices |
| Host-device UAPI and validators | `lib/test/cnuasgpu_host_abi_smoke.c` |
| Userspace selection, capabilities and error paths | `lib/test/cnuasdev_hostdev_fake_smoke.c` |
| Loaded host module, feature combinations, mapping, pinned limits, sharing and queues | `lib/test/cnuasgpu_host_device_smoke.c`, through `scripts/run-hostdev-vm.sh` |

Current results are recorded in the
[Validation Matrix](../Cnuas_Validation_Matrix.md).

## 8. Integration information

| Item | Value |
|---|---|
| Sources | `src/cnuasnic/kernel/`, `src/cnuasgpu/driver/` |
| Kernel | 6.19.0-cnuas, from `PacketFive/linux` |
| Build | Kbuild against `/lib/modules/$(uname -r)/build` |
| Packages | `cnuas-nic-modules`, `cnuas-gpu-modules` |
| Guest operating system | Ubuntu 24.04 |
| Emulator | `PacketFive/qemu` fork |

Module and kernel versions are coupled through the `compat.json` document that
ships with every release. See [Deployment](../Cnuas_Deployment.md).

## 9. Revision history

| Revision | Notes |
|---|---|
| A | First publication. Attributes, verbs, opcodes and register offsets read from the driver sources and headers. |
| B | Added CnuasGPU DMA-BUF export, CnuasNIC DMA-BUF MR import, peer-memory sysfs state and validation gates. |
| C | Clarified per-PCI-function `/dev/cnuasgpuN` creation and distinguished it from the node-less Soft-GPU backend. |
| D | Added packaged `cnuasgpu_host.ko`, its configurable features, node and loaded-module validation. |
| E | Recorded that `cnuasgpu.ko` finds device memory at BAR2 when BAR1 is not implemented, as on the vfio-user device server. |
