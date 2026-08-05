# Cnuas Guides

Task-oriented documentation for Cnuas. The design documents and datasheets
describe what Cnuas is. These guides describe how to use it and how to change
it.

## For users

| Guide | Read it to |
|---|---|
| [Minimum System Requirements](Cnuas_System_Requirements.md) | Size a host before installing |
| [Installation Guide](Cnuas_Installation_Guide.md) | Install the host-only or rack-scale software |
| [User Guide](Cnuas_User_Guide.md) | Configure and operate Cnuas day to day |
| [Custom Data Center Simulation](Cnuas_Data_Center_Simulation_Guide.md) | Design a site, halls, racks, plant and grid model, then open it in Isaac Sim |
| [RDMA, InfiniBand and RoCE](RDMA_InfiniBand_and_RoCE.md) | Understand the fabrics Cnuas emulates |

Start with the system requirements. Cnuas can be installed in a host-only form
that needs no virtualisation, no root and no guest kernel, and knowing which
form is wanted saves most of the installation work.

## For developers

| Guide | Read it to |
|---|---|
| [Developer Guide](Cnuas_Developer_Guide.md) | Build Cnuas, use its APIs, meet its standards |
| [Extending Cnuas](Cnuas_Extending_Cnuas.md) | Add a new emulated hardware component |

The developer guide covers the build system, the C and Python interfaces, the
REST and Redfish surfaces, coding standards and continuous integration. The
extending guide walks through adding a device on the ORV3 RS-485 segment and
adding one reached over Ethernet and IP.

## Where each subject is covered

| Subject | Guide |
|---|---|
| Host sizing, GPU device memory, what is not required | System Requirements |
| Host-only install, QEMU install, ORV3 shelf, datacentre simulation | Installation |
| Environment configuration, CLI, REST, Redfish, power shelf, facility twin | User Guide |
| Custom site, halls, racks, cooling, power, grid, OpenUSD and Isaac Sim | Custom Data Center Simulation |
| Bazel and Make, C API, Python API, standards, testing, CI | Developer Guide |
| RS-485 components, Modbus register maps, network components, PCI devices | Extending Cnuas |
| Remote direct memory access, queue pairs, subnet managers, RoCEv2 | RDMA, InfiniBand and RoCE |

## Beyond the guides

| Area | Where |
|---|---|
| What each component is and does | [Datasheets](../datasheets/index.md) |
| Why each component is built as it is | The design documents in the navigation |
| Evidence for every claim | [Validation Matrix](../Cnuas_Validation_Matrix.md) |
| Planned work | [Roadmap](../Cnuas_Roadmap.md) |
