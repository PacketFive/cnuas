# Cnuas Datasheets

Product style datasheets for the Cnuas Virtual AI HPC Infrastructure platform and
its components. Every component of the platform, hardware and software, has a
datasheet here. Each one summarises features, functional specifications,
interfaces, validation and integration information on a single reference sheet.

!!! note "Emulated hardware"
    Cnuas is a **100% software-emulated** virtual AI and HPC infrastructure. Every "device" below is a
    QEMU/userspace model, not physical silicon. Specification values describe the
    *emulated* device as presented to guest software (drivers, verbs, runtimes),
    so a virtual GPU or NIC behaves like the real part it models. Performance
    figures are functional/relative, not absolute hardware throughput.

## Hardware datasheets

| Document | Datasheet | Part | Description  |
|---|---|---|--- |
| DS-CNU-001 | [Cnuas Platform](Cnuas_Platform_Datasheet.md) | Platform | Full data centre in a box: switches, adapters, accelerators, fabric, host requirements  |
| DS-CNU-002 | [CnuasSwitch](CnuasSwitch_Datasheet.md) | `cnuas-vswitchd` | 10 port soft top of rack RoCEv2 and InfiniBand switch with in switch subnet manager, runs as a host daemon  |
| DS-CNU-003 | [CnuasNIC](CnuasNIC_Datasheet.md) | `cnuas-vnic` | RoCEv2 and native InfiniBand RDMA virtual adapter, guest resident  |
| DS-CNU-004 | [CnuasGPU](CnuasGPU_Datasheet.md) | `cnuasgpu` | PCIe Gen5 x16 AI and ML accelerator with the CnuasIR instruction set and a CUDA style runtime, usable as a Soft GPU on the host or as a QEMU device  |
| DS-CNU-005 | [CnuasLink](CnuasLink_Datasheet.md) | `cnuasgpu-link-switchd` | Soft accelerator to accelerator fabric interconnect, runs as a host daemon  |

## Software datasheets

| Document | Datasheet | Part | Description  |
|---|---|---|--- |
| DS-CNU-010 | [Cnuas Software Stack](Cnuas_Software_Stack_Datasheet.md) | Software | Map of the whole software stack and what is shipped against what is planned  |
| DS-CNU-011 | [CnuasRT](CnuasRT_Datasheet.md) | `libcnuasrt.so` | Accelerator runtime, CUDA Runtime style host API  |
| DS-CNU-012 | [CnuasDev](CnuasDev_Datasheet.md) | `libcnuasdev.so` | Device access library and the compute backend ABI  |
| DS-CNU-013 | [Kernel Modules](Cnuas_Kernel_Modules_Datasheet.md) | `cnuas_net.ko`, `cnuas_ib.ko`, `cnuasgpu.ko` | Guest drivers for the emulated network, RDMA and accelerator devices  |
| DS-CNU-014 | [Verbs Provider](Cnuas_Verbs_Provider_Datasheet.md) | `libcnuas-rdmav34.so` | rdma-core user space provider  |
| DS-CNU-020 | [Control Plane](Cnuas_Control_Plane_Datasheet.md) | `cnuas`, `cnuas-api` | Unified command line and REST API over every component  |
| DS-CNU-021 | [Cnuas Tools](Cnuas_Tools_Datasheet.md) | `cnuas-tools` | Build, package, image, virtual machine, release and deployment tooling  |
| DS-CNU-022 | [Management Tools](Cnuas_Management_Tools_Datasheet.md) | `cnuassmi`, `cnuas-cli`, `cnuas-link-cli` | Per component operator clients and dashboards  |
| DS-CNU-023 | [Cnuas Peer Memory](Cnuas_Peer_Memory_Datasheet.md) | `libcnuaspeermem` | DMA-BUF export and standard RDMA registration for CnuasGPU memory  |
| DS-CNU-030 | [Facility Twin](Cnuas_Facility_Datasheet.md) | `cnuas-facility` | Campus digital twin, OpenUSD scene, power model and live telemetry  |
| DS-CNU-031 | [CnuasBMC](CnuasBMC_Datasheet.md) | `cnuas-rackmond` | Rack and sled management controllers and the ORV3 power shelf  |
| DS-CNU-032 | [Calibrated Virtual Time](Cnuas_Timing_Datasheet.md) | `cnuas-timing` | Deterministic cross-component event model, target calibration and held-out errors  |

## Preview datasheets

These components are specified but carry no implementation. Each sheet opens
with a notice saying so. They are published so that interfaces can be reviewed
early and so the boundary between plan and product stays visible.

| Document | Datasheet | Models | Blocked on  |
|---|---|---|--- |
| DS-CNU-015 | [CnuasCC](CnuasCC_Datasheet.md) | `nvcc` | CnuasIR instruction set freeze  |
| DS-CNU-016 | [CnuasIR](CnuasIR_Datasheet.md) | PTX | Instruction set freeze at version 1  |
| DS-CNU-017 | [CnuasCCL](CnuasCCL_Datasheet.md) | NCCL | CnuasCC  |
| DS-CNU-018 | [CnuasSHMEM](CnuasSHMEM_Datasheet.md) | NVSHMEM | CnuasCC  |
| DS-CNU-019 | [Math Libraries](Cnuas_Math_Libraries_Datasheet.md) | cuBLAS, cuDNN, cuFFT, cuSPARSE, cuSOLVER | CnuasCC  |

## Verification and planning

For which features are proven by which tests, and whether those tests pass, see
the [Validation Matrix](../Cnuas_Validation_Matrix.md).

For feature availability and planned work across all components, see the
[Product Roadmap](../Cnuas_Roadmap.md).

## How to read these datasheets

Each datasheet follows a consistent layout:

1. **Identification**, part, type, version and repository.
2. **Overview**, one paragraph description and key features.
3. **Functional specifications**, tabulated parameters.
4. **Interfaces**, how the component is presented and controlled.
5. **Validation**, which test proves which feature.
6. **Integration information**, package name, versions, dependencies.
7. **Revision history**.

Preview sheets replace the specification sections with the specified design and
open with a notice that nothing is implemented.

## Related design documentation

These datasheets are summaries. For architecture, protocol walk-throughs, and
implementation detail see the [Design](../Cnuas_Topology.md) and
[Reference](../Cnuas_Control_Plane.md) sections.
