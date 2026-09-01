<p align="center">
  <img src="assets/logo/cnuas-logo-mark.png" alt="Cnuas" width="150" />
</p>

# Cnuas Virtual AI HPC Infrastructure

**Cnuas** (pronounced *Knoo-us*, from the Irish *Gaeilge* word for "cluster") is a 100% software-emulated virtual AI and HPC infrastructure. It reproduces a full AI datacenter, switches, RDMA NICs, GPUs, and GPU fabric, entirely in software, so teams can teach and explore HPC, AI, and Networking (RDMA, RoCEv2, InfiniBand) without physical GPU clusters or InfiniBand switches.

Cnuas is built for Education and Research & Development, and lives at [cnuas.io](https://cnuas.io). It is developed under the internal **Cnuas** (High-performance Computing AI and Networking) engineering programme at [Packet Five Networks](https://www.packetfive.com).

## Vertically open full-stack co-design

Physical AI and HPC testbeds provide real hardware and are indispensable for
measuring timing, power and compatibility. Their installed accelerators are
normally fixed vendor products, however: a testbed user can change applications
and system software but generally cannot modify proprietary accelerator RTL,
internal firmware, math blocks or fabric logic.

Cnuas provides a different research surface. The implementation is inspectable
and modifiable from device and experimental RTL models through the ISA,
compiler, kernels, drivers, runtime and communication libraries, and onward
through the network, rack-management firmware and facility twin. A cross-layer
experiment can therefore change both sides of an interface and validate the
result on one workstation.

| Layer | Modifiable Cnuas surface | Starting point | Validation |
|---|---|---|---|
| Device and experimental RTL | QEMU device model, host device backend, functional FPGA RTL | [CnuasGPU Design](CnuasGPU_Design.md) | `make -C src/cnuasgpu check`; FPGA `make lint && make sim` |
| ISA and compiler | CnuasIR objects, interpreter and CnuasCC | [Software-stack guides](https://github.com/PacketFive/CnuasGPU/tree/main/docs/guides) | `make -C src/cnuasgpu/tools check` |
| Runtime and math | CnuasDev, CnuasRT, compute backends and CnuasBLAS | [Host Character Device](CnuasGPU_Host_CharDev.md) | `make -C src/cnuasgpu/examples check` |
| Collective and peer communication | CnuasCCL, peer memory and CnuasLink | [CnuasLink Switch Design](CnuasLink_Switch_Design.md) | `make -C src/cnuasgpu check` |
| Network and rack management | NIC, switch, OpenBMC, PSU and BBU firmware | [OCP Rack Management](Cnuas_OCP_Rack_Management_Design.md) | Named component and integration tests |
| Facility | OpenUSD campus, power and cooling model | [Facility Twin Design](Cnuas_Facility_Twin_Design.md) | Named component and integration tests |

The FPGA path is experimental and in progress. Current evidence is functional
RTL simulation of an eight-lane FP32 descriptor engine; it is not a
timing-accurate FPGA result, and no released bitstream, timing closure, resource
report or board validation is claimed.

Cnuas peer memory is also experimental and in progress. The CnuasGPU DMA-BUF
exporter, `libcnuaspeermem`, standard verbs registration, and CnuasNIC importer
are implemented, and the host ABI and ownership tests pass. Live allocation
lifetime and GPU-to-RDMA transfer validation remains gated on a guest exposing
both devices, so end-to-end operation is not yet claimed.

<div class="cnuas-rack" markdown="1">
<div class="cnuas-rack__figure" markdown="1">
<img src="assets/cnuas-rack-single.svg" alt="Cnuas reference rack, front view modelled on OCP Open Rack v3" />
<div class="cnuas-rack__caption">Cnuas reference rack, modelled on OCP Open Rack v3</div>
</div>
<div class="cnuas-rack__body" markdown="1">
The reference deployment maps 1:1 to a real Open Compute Project Open Rack v3.
Two 1OU top-of-rack switches (CnuasSwitch for the RoCE and InfiniBand fabric,
CnuasLink for the GPU peer fabric), a management host running the daemons, and
eight 2OU VM blades acting as GPU compute nodes. Every blade is a QEMU guest
with a virtual CnuasNIC and CnuasGPU, and the whole rack runs on a single workstation.

See the [System Topology](Cnuas_Topology.md) for the two-rack view, the animated
traffic-flow diagram, and the full component walk.
</div>
</div>

## Drive the whole rack from one tool

`cnuas` is the unified control plane. One command surface drives the switch
fabric, the GPU fabric, GPUs, RDMA NICs, and VM lifecycle, and the same service
layer is exposed as a REST API for automation.

<div class="cnuas-terminal" markdown="0">
  <div class="cnuas-terminal__bar">
    <span class="cnuas-terminal__dot cnuas-terminal__dot-red"></span>
    <span class="cnuas-terminal__dot cnuas-terminal__dot-yellow"></span>
    <span class="cnuas-terminal__dot cnuas-terminal__dot-green"></span>
    <span class="cnuas-terminal__title">cnuas - unified control plane</span>
  </div>
  <pre class="cnuas-terminal__code"><span class="c-prompt">$</span> <span class="c-cmd">cnuas system health</span>
<span class="c-out">┏━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━┓</span>
<span class="c-out">┃ Component ┃ Available ┃ Detail  ┃</span>
<span class="c-out">┡━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━┩</span>
<span class="c-out">│ cnuasswitch  │</span> <span class="c-ok">yes</span>       <span class="c-out">│         │</span>
<span class="c-out">│ cnuaslink    │</span> <span class="c-ok">yes</span>       <span class="c-out">│         │</span>
<span class="c-out">│ cnuasgpu     │</span> <span class="c-ok">yes</span>       <span class="c-out">│         │</span>
<span class="c-out">│ cnuasnic     │</span> <span class="c-ok">yes</span>       <span class="c-out">│         │</span>
<span class="c-out">│ vm        │</span> <span class="c-ok">yes</span>       <span class="c-out">│         │</span>
<span class="c-out">└───────────┴───────────┴─────────┘</span>

<span class="c-prompt">$</span> <span class="c-cmd">cnuas switch set-mode</span> 2 STRICT_IB
<span class="c-out">{ "status": "ok", "port": 2, "mode": "STRICT_IB" }</span>

<span class="c-prompt">$</span> <span class="c-cmd">cnuas gpu list</span> <span class="c-flag">--json</span>
<span class="c-out">[ { "gpu_id": 0, "sm_count": 32, "link_up": 1, "source": "ioctl" } ]</span>

<span class="c-prompt">$</span> <span class="c-cmd">cnuas vm up</span> vm-a <span class="c-flag">--gpus</span> 1
<span class="c-ok">✓</span> <span class="c-out">vm-a is up  (ssh :2222, gpu 1, fabric /run/cnuas/port_0.sock)</span>

<span class="c-prompt">$</span> <span class="c-cmd">cnuas api</span> <span class="c-flag">--host</span> 0.0.0.0 <span class="c-flag">--port</span> 8080
<span class="c-comment"># REST API live at http://0.0.0.0:8080  (Swagger UI at /docs)</span></pre>
</div>

Full command and endpoint reference is in
[Programmability (CLI & REST API)](Cnuas_Programmability.md), with an interactive
[Swagger UI](api/index.md) and [ReDoc](api/redoc.md) API browser.

## Documentation

| Document | Description |
|---|---|
| [System Topology](Cnuas_Topology.md) | End-to-end map of host daemons, QEMU devices, guest stack, and fabric walks |
| [Virtual Switch Design](Cnuas_Virtual_Switch_Design.md) | NIC fabric, RoCEv2 and InfiniBand, DCB (PFC/ETS/ECN) |
| [CnuasLink Switch Design](CnuasLink_Switch_Design.md) | GPU fabric, CnuasLink protocol, ivshmem fast-path |
| [CnuasGPU Design](CnuasGPU_Design.md) | Virtual GPU, CnuasIR ISA, runtime, libraries, and tools |
| [CnuasGPU Host Character Device](CnuasGPU_Host_CharDev.md) | Host `/dev/cnuasgpu_hostN`, zero-copy, pinned memory, DMA-BUF sharing and asynchronous queues |
| [Cnuas Peer Memory](Cnuas_Peer_Memory.md) | DMA-BUF export of CnuasGPU memory and CnuasNIC RDMA registration |
| [Custom Data Center Simulation](guides/Cnuas_Data_Center_Simulation_Guide.md) | Beginner-to-Isaac workflow for custom sites, halls, racks, power, cooling, grid, and live telemetry |
| [Driver & Userspace Design](Cnuas_Driver_Design.md) | Kernel drivers, libibverbs provider, RDMA stack |
| [OCP Rack Management Design](Cnuas_OCP_Rack_Management_Design.md) | OpenBMC, Redfish, and the ORV3 power shelf on RS-485 |
| [Facility Twin Design](Cnuas_Facility_Twin_Design.md) | Procedural OpenUSD campus, TIA-942 rooms, and the campus power model |
| [Calibrated Virtual Time](timing/index.md) | Deterministic cross-component timing, profiles, queueing, calibration, CLI and Python tools |
| [Control Plane Reference](Cnuas_Control_Plane.md) | Management API, CLI commands, and Web UI REST API |
| [Programmability (CLI & REST API)](Cnuas_Programmability.md) | The `cnuas` CLI and REST API for end-to-end control |
| [Product Roadmap](Cnuas_Roadmap.md) | Feature availability today versus planned, Epics, Tasks, GitHub Projects board |
| [Validation Matrix](Cnuas_Validation_Matrix.md) | Which test proves which feature, and whether it passes |

## Datasheets

Product-style datasheets summarise each emulated device's specifications on a
single reference page.

| Datasheet | Description |
|---|---|
| [Cnuas Platform](datasheets/Cnuas_Platform_Datasheet.md) | The full virtual AI and HPC infrastructure, switches, NICs, GPUs, host requirements |
| [CnuasSwitch](datasheets/CnuasSwitch_Datasheet.md) | 10-port virtual TOR RoCEv2 and InfiniBand switch with in-switch Subnet Manager |
| [CnuasNIC](datasheets/CnuasNIC_Datasheet.md) | RoCEv2 and native InfiniBand RDMA virtual NIC |
| [CnuasGPU](datasheets/CnuasGPU_Datasheet.md) | SIMT virtual GPU with CnuasIR ISA and CUDA-style runtime |
| [CnuasLink](datasheets/CnuasLink_Datasheet.md) | GPU-to-GPU fabric interconnect |
| [Cnuas Software Stack](datasheets/Cnuas_Software_Stack_Datasheet.md) | GPU runtime, compute backends, verbs provider, daemons, control plane, tooling |
| [Cnuas Peer Memory](datasheets/Cnuas_Peer_Memory_Datasheet.md) | Experimental DMA-BUF export and CnuasNIC RDMA registration path |
| [Calibrated Virtual Time](datasheets/Cnuas_Timing_Datasheet.md) | Deterministic event model, target calibration and held-out error reporting |

## Components

| Component | Language | Description |
|---|---|---|
| **cnuas-vswitchd** | C (GNU C) | Soft TOR switch daemon, 10-port RoCEv2 and InfiniBand fabric, runs on the host with no guest |
| **cnuasgpu-link-switchd** | C (GNU C) | CnuasLink soft GPU fabric switch, runs on the host with no guest |
| **CnuasGPU** | C (GNU C) + LLVM | SIMT accelerator, usable as a Soft-GPU in a host process or as a QEMU PCIe device |
| **libcnuaspeermem** | C (GNU C) | Experimental CnuasGPU DMA-BUF export and CnuasNIC RDMA registration library |
| **cnuas / cnuas-cli / cnuaslink-cli** | Python | Unified and per-component management CLIs |
| **cnuas-api** | Python (FastAPI) | Unified REST API service for end-to-end control |
| **cnuas-webui** | Python + Next.js | Browser-based dashboard |
| **RoCE-IB-vNIC** | C (QEMU) | Custom PCIe virtual NIC |
| **cnuas_net.ko / cnuas_ib.ko** | C (kernel) | NIC and RDMA kernel drivers |

## Quick Start

### Prerequisites

- **GCC** (GNU C compiler)
- **Make**
- **Python 3.10+** with `pytest`

### Build & Test (one command)

```bash
./build_and_test.sh
```

### Step by step

```bash
# Build the switch daemon
cd src/cnuasswitch/switch && make

# Run the switch daemon
./build/cnuas-vswitchd --run-dir /var/run/cnuas --foreground

# Run endpoint tests (separate terminal)
cd ../..
python3 -m pytest tests/ -v
```

### Check port status (once CLI is built)

```bash
cnuas-cli port status

# Open Web UI (once WebUI is built)
cnuas-webui   # → http://localhost:8080
```

## Building the Documentation

```bash
pip install mkdocs-material
mkdocs serve        # Live preview at http://localhost:8000
mkdocs build        # Static HTML output in site/
```
