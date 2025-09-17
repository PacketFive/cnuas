---
title: "Cnuas"
subtitle: "Cnuas Virtual AI HPC Infrastructure. A 100% software emulated virtual AI and HPC infrastructure, a full AI datacentre, switches, RDMA NICs, GPUs and GPU fabric, entirely in software."
author: "Weqaar Janjua · Packet Five Networks · cnuas.io"
date: ""
---

# The problem, and the shape of it

## A rack of AI infrastructure is out of reach

Almost nobody can touch the machinery that AI runs on.

- A single accelerator rack is a capital purchase, not a lab item
- The interesting failures are the ones that need a whole rack to reproduce
- The design decisions are made at building scale, where the grid connection
  is the binding constraint
- Teaching it is worse than researching it, because a class needs many copies
  of the same thing

The result is that the software layers get studied and the infrastructure
layers get taken on trust.

## What this presentation covers

Two halves, and the join between them.

| Part | Question |
| --- | --- |
| 1 | What is a hyperscale AI datacentre actually made of |
| 2 | What Cnuas reproduces of it, and what you can do with that |
| 3 | The facility twin, and what the simulations are for |
| 4 | Where the work goes back to the projects it came from |

Everything shown runs on one machine. The website, the documentation and the
source of every figure are at [cnuas.io](https://cnuas.io).

# Part 1. What is being reproduced

## A hyperscale site, from the fence to the chip

A hyperscale datacentre is a building whose purpose is to convert an
electrical connection into computation, and to reject the heat that follows.

- Sites are measured in megawatts before they are measured in racks
- A large AI campus is planned around a grid connection of hundreds of
  megawatts, and the connection is often the long pole, not the silicon
- Everything else, the buildings, the cooling, the fibre routes, the
  generators, follows from that number

The unit of design is the rack, and the unit of accounting is the watt.

## Anatomy of a site

\begin{center}
\includegraphics[width=0.94\textwidth]{figures/hyperscale-anatomy.pdf}
\end{center}

## Inside a data hall

White space is rows of racks, and the rows are organised around air or water,
not around floor area.

| Element | What it is for |
| --- | --- |
| Aisle containment | Keeps supply air and return air from mixing |
| Horizontal distribution area | Where cabling for the rows terminates |
| Coolant distribution unit | Separates the facility loop from the rack loop |
| Fan wall or CRAH gallery | Moves air through the hall |
| Overhead busway | Distributes power along the row, tapped per rack |
| Top of rack switch | The first hop for everything in the rack |

A hall is one power and cooling domain, sized by the density of the racks
it holds.

## The rack, as the Open Compute Project specifies it

Open Rack v3 is the open specification most hyperscale racks now follow.

- A 21 inch equipment bay, wider than the 19 inch rack it replaced
- Equipment height counted in OpenU, 48 mm, rather than 44.45 mm rack units
- A direct current bus bar down the back of the rack, so no server has a power
  cable
- A power shelf that converts alternating current once, for the whole rack
- Battery units in the same shelf, so the rack rides through a supply loss
- A rack management controller that owns the power domain

The specification is public, which is why an emulation of it can be faithful
rather than approximate.

## How power reaches a chip

\begin{center}
\includegraphics[width=0.94\textwidth]{figures/power-chain.pdf}
\end{center}

## What manages the rack

\begin{center}
\includegraphics[width=0.94\textwidth]{figures/rack-management.pdf}
\end{center}

## What a management controller is for

A baseboard management controller is a small computer whose job is to watch a
larger one.

| Function | Why it exists |
| --- | --- |
| Power and reset | The machine must be reachable when its operating system is not |
| Sensors | Temperature, voltage, current and fan speed, independent of the host |
| Console | Serial over the network, so a boot failure is visible remotely |
| Inventory and firmware | What is installed, and updating it |
| Redfish and IPMI | The interfaces a fleet manager speaks |

OpenBMC is the open source firmware stack that implements this, and it is what
runs on a large share of hyperscale service processors. Cnuas runs it
unmodified.

## Two controllers, two jobs

| Sled controller | Rack controller |
| --- | --- |
| Owns one blade | Owns the rack's power domain |
| Talks to the microserver over general purpose IO, serial and sideband buses | Talks to the power shelf over RS-485 |
| Answers for one system's power state and health | Answers for supplies, batteries and the bar |
| One per sled | One per rack |

Both are OpenBMC. The difference is what they are wired to, and that wiring is
what an emulator has to get right.

## The accelerator rack has changed the picture

NVIDIA's GB200 NVL72 is a rack that is treated as one machine.

| Quantity | Value |
| --- | --- |
| Blackwell GPUs | 72 |
| Grace CPUs | 36 |
| Compute trays | 18, each 2 CPUs and 4 GPUs |
| NVLink switch trays | 9 |
| NVLink generation | Fifth, 1.8 TB/s bidirectional per GPU |
| NVLink bandwidth in the rack | 130 TB/s |
| GPU memory | 13.4 TB HBM3E, 576 TB/s |
| Cooling | Fully liquid cooled |

Figures from NVIDIA's published specification. The point is not the numbers,
it is that the rack, not the server, is now the unit that is bought,
provisioned, cooled and managed.

## What one costs, and why nobody has a spare

Nobody publishes a rack price, so what follows is attributed estimate, not
list price.

| Figure | Source |
| --- | --- |
| GB200 NVL72, about 3.1 M USD bare, 3.9 M USD all in | SemiAnalysis, reported secondhand |
| GB300 NVL72, 3.7 to 4.0 M USD | Loop Capital |
| GB300 NVL72, 6.0 to 6.5 M USD | Tom's Hardware supply chain reporting |
| Rented instead, about 10.50 USD per GPU hour | CoreWeave published rate |

The two GB300 estimates are 1.7 times apart, which is itself the point. Add
the facility. About 120 kW per rack is the commonly reported draw, the rack
weighs roughly 1.36 tonnes, and a standard raised floor tile is rated for 250
kg, so the floor is rebuilt before the rack arrives.

## Why that matters for software

When the rack becomes the unit, the software that manages a rack becomes
infrastructure.

- Power is scheduled, not assumed, because a hall's supply is finite
- The fabric inside the rack is as important as the network between racks
- Firmware, telemetry and the control plane decide whether capacity is usable
- A fleet is managed through Redfish, not through a serial console

All of that software has to be written, ported and tested against something.
Today that something is hardware that is scarce, expensive and busy.

# Part 2. Cnuas

## The same rack, twice

\begin{center}
\includegraphics[width=0.94\textwidth]{figures/rack-mapping.pdf}
\end{center}

## What is actually running

\begin{center}
\includegraphics[width=0.94\textwidth]{figures/cnuas-stack.pdf}
\end{center}

## The components

| Component | What it is |
| --- | --- |
| CnuasSwitch | Top of rack switch, RoCEv2 and InfiniBand, with a subnet manager |
| CnuasNIC | RDMA adapter, with kernel drivers and an rdma-core provider |
| CnuasGPU | Accelerator, emulated device and host Soft-GPU |
| CnuasLink | Accelerator peer fabric between GPUs |
| Cnuas ORv3 | Power shelf firmware, six supplies and six packs on RS-485 |
| Cnuas BMC | OpenBMC rack and sled controllers, on service processors |
| Control plane | One command surface and a REST API over all of it |
| Facility twin | The campus, its power model and an OpenUSD stage |

Every component has a datasheet, in the form a vendor would publish.

## The rack, live

\begin{center}
\includegraphics[width=0.82\textwidth]{figures/rackui.png}
\end{center}

The elevation is drawn from the running system. Watts come from the power
shelf over its RS-485 segment, ports light when frames move, and the state of
charge falls when the supply is cut.

## One application, both fabrics

The same program, unchanged, runs over InfiniBand hardware and over RoCE.

```c
ibv_get_device_list();     /* pick a device      */
ibv_create_qp();           /* a queue pair       */
ibv_post_send();           /* work request       */
ibv_poll_cq();             /* completion         */
```

| InfiniBand | RoCEv2 |
| --- | --- |
| Its own link and network layer | Ethernet, IP, then UDP port 4791 |
| A subnet manager assigns addresses | The IP network is already there |
| Credit based link layer flow control | Priority flow control and congestion notification |
| Switches that only do InfiniBand | Ordinary datacentre Ethernet |

The verbs layer hides the difference, and Cnuas is where that can be shown
without owning either fabric.

## Power, as a system that can fail

The shelf is not a number generator. It is firmware, on a bus, with faults.

```bash
cnuas-rackmon status          # supplies and packs, by address
cnuas orv3 fault mains --open # cut the utility feed
```

- The supplies drop to zero output and report the loss
- The battery units take the bar and begin to discharge
- The controller sees the transfer over RS-485 and publishes it on Redfish
- At a configured state of charge, load is shed in order

The Rack UI shows this happening. So does the campus model, because the
facility figure is computed from the same readings.

## Everything is observable

| Surface | What it gives |
| --- | --- |
| `cnuas` | One command line over fabric, accelerators, guests and power |
| REST API | The same operations, for automation |
| Redfish | Real OpenBMC, on the emulated controllers |
| `cnuassmi` | Accelerator inventory and utilisation |
| Rack UI | The live elevation, and the calculators |
| Packet capture | Real frames, so RoCE really is UDP 4791 on the wire |

Nothing here is a mock that answers only its own tests.

## End to end

\begin{center}
\includegraphics[width=0.88\textwidth]{figures/end-to-end.pdf}
\end{center}

# Part 3. The facility twin

## Why simulate the building at all

Because the building is where the constraint lives.

- A rack is designed against a power and cooling envelope that the hall sets
- A hall is designed against a grid connection that the site sets
- Software that schedules work in ignorance of those limits is software that
  will be rewritten

Cnuas models the site as one artefact with the rack, so a change in what the
emulated rack is doing moves the number on the grid connection.

## The campus, as the stage carries it

\begin{center}
\includegraphics[width=0.94\textwidth]{figures/campus-stage-iso.pdf}
\end{center}

## One data hall

\begin{center}
\includegraphics[width=0.94\textwidth]{figures/datahall-stage-iso.pdf}
\end{center}

## The reference campus

| Quantity | Value |
| --- | --- |
| Site | 1,000 by 800 metres |
| Buildings | 3, in `I`, `H` and `E` forms |
| Data halls | 16 |
| Racks | 1,920 |
| IT load | 253.2 MW |
| Design PUE | 1.15 |
| Grid connection | 291.2 MW |
| White space | 23,040 m2 |
| Standby generators | 99 at 3 MW |

Each building carries the full TIA-942-B room programme, from the entrance
room and meet me room to the fan wall gallery. The building shape is the
distribution strategy made visible, with plant on the spine and halls on the
limbs.

## What the simulations are for

| Use | What the stage gives |
| --- | --- |
| Capacity planning | Racks, halls and megawatts move together, so a design change is costed immediately |
| Electrical design | Load at the utility feed, generator count, transformer sizing |
| Thermal and airflow | Heat to reject per hall, containment and coolant distribution as geometry |
| Layout and logistics | Routes from loading dock to hall, service spine, fire appliance access |
| Robotics and autonomy | A physically scaled scene for NVIDIA Isaac Sim, where inspection or handling tasks can be developed |
| Operations rehearsal | A hall that can be walked before it is built |
| Teaching | A whole site that a class can open, inspect and change |

## How the stage is used

```bash
cnuas-facility power                     # the roll-up, no USD needed
cnuas-facility rooms                     # the room programme, per building
cnuas-facility build --out campus.usda   # the OpenUSD stage
cnuas-facility live  --duration 60       # drive it from the running shelf
```

`campus.usda` is ordinary OpenUSD. It opens in NVIDIA Isaac Sim and Omniverse,
in `usdview`, in Blender, and in anything else that reads USD.

Isaac Sim is the reason the stage is metres, Z up and physically scaled. A
scene that is only a picture cannot carry a robot, a sensor or a physics step.
This one can.

## The stage carries the data, not just the shapes

Every prim holds the attributes that make it more than a box.

```
cnuas:rack:type          CnuasORv3_24OU
cnuas:power:ratedKw      6.0
cnuas:thermal:cooling    air
cnuas:rack:emulated      True
cnuas:telemetry:source   modbus-rtu://127.0.0.1:3485/0xc0
```

Select a rack in a viewer and it tells you its rating, its cooling and where
its live telemetry comes from. Two of the 1,920 racks report `emulated`, and
those two are the ones actually running.

## Ask it a different question

The calculators put the same models in a browser.

| Facility power | Emulation sizing |
| --- | --- |
| Halls, racks per hall, rack type | The machines you have |
| Utilisation and cooling approach | The shape of a rack to emulate |
| IT load, load at the feed, heat | Racks one host carries, and what limits it |
| PUE, and the same number as DCiE | The fleet a target rack count needs |
| Generators and transformers | Cores, memory and disk for that fleet |

One says what a site would draw. The other says what it takes to emulate one.

# Part 4. Use, contribution and credit

## Who this is for

| Audience | What they get |
| --- | --- |
| Infrastructure and platform companies | Port and test rack management, telemetry and fabric software before the hardware exists |
| Firmware teams | Bring up BMC and power shelf firmware against a modelled bus |
| Network and RDMA engineers | Write and debug verbs applications, both fabrics |
| Cloud and facility planners | Tie rack behaviour to megawatts and to a site |
| Academia and research | A rack and a site, as objects that can be modified |
| Students | RDMA, accelerators, firmware and rack power, on a laptop |
| Standards and open hardware work | An executable reading of a public specification |

## What goes back upstream

Cnuas is built on other people's projects. What it adds that is useful beyond
Cnuas goes back to them.

| Track | Where |
| --- | --- |
| Aspeed GPIO fix | QEMU |
| CMIS optical module model | QEMU |
| PCI device identifiers | QEMU vendor range |
| CnuasNIC and CnuasGPU devices | QEMU |
| CnuasNIC kernel drivers | Linux netdev and RDMA |
| Userspace verbs provider | rdma-core |
| `meta-cnuas` layer | OpenBMC |

The parts worth upstreaming are the parts that are not about Cnuas. A GPIO
fix, an optics model and a service processor layer are useful to people who
will never run this platform.

## Two that stand on their own

The **Aspeed GPIO fix** is a bug in an existing upstream device, found while
bringing up a sled service processor. The model did not drive a pin when
firmware set its direction to output, so the first assertion after a direction
change was lost. Firmware writes data before direction as a matter of course,
so this affects anyone emulating that part.

The **CMIS optical module** models a 5.0 module on an I2C bus: page select,
identity, thresholds, transmit disable and per lane diagnostics. Anyone
testing switch or service processor firmware that reads optics can use it.

## Being clear about what is what

| Real | Emulated | Modelled |
| --- | --- | --- |
| The machine it runs on | The rack, its devices and its firmware | The campus |
| Its network adapters | The power shelf and its bus | Power and thermal behaviour |
| The processors underneath | The accelerator | The room programme |

Two things said unprompted. The RoCE path here is a software implementation,
so its timings are not a comparison against hardware. The campus figure is an
extrapolation from the emulated racks against a stated design envelope, and is
labelled as one wherever it appears.

## Built on

| Project | Where it is used |
| --- | --- |
| [QEMU](https://www.qemu.org) | Guest machines, the emulated devices, the service processors |
| [OpenBMC](https://www.openbmc.org) | Rack and sled management firmware, unmodified |
| [Renode](https://renode.io) | The ORv3 satellites on the RS-485 segment |
| [Linux](https://kernel.org) | Guest kernel, and the drivers written for it |
| [rdma-core](https://github.com/linux-rdma/rdma-core) | The verbs stack the provider plugs into |
| [Yocto](https://www.yoctoproject.org) | The `meta-cnuas` firmware layer and its images |

## Built on, continued

| Project | Where it is used |
| --- | --- |
| [OpenUSD](https://openusd.org) | The campus stage and its interchange |
| [NVIDIA Isaac Sim](https://developer.nvidia.com/isaac/sim) | Physically scaled simulation of the site |
| [Open Compute Project](https://www.opencompute.org) | Open Rack v3, the specification the rack follows |
| [FastAPI](https://fastapi.tiangolo.com) and [Uvicorn](https://www.uvicorn.org) | The REST API and the Rack UI |
| [MkDocs](https://www.mkdocs.org) and [Material](https://squidfunk.github.io/mkdocs-material/) | The documentation site |
| [pandoc](https://pandoc.org) and [Beamer](https://ctan.org/pkg/beamer) | This deck |

Project names and marks belong to their respective owners.

## Where to start

| Thing | Where |
| --- | --- |
| The project | [cnuas.io](https://cnuas.io) |
| Documentation | [cnuas.io/docs](https://cnuas.io/docs/) |
| Source | [github.com/PacketFive/cnuas](https://github.com/PacketFive/cnuas) |
| Datasheets | One per component, with PDFs |
| Guides | Installation, user, developer, extending Cnuas |
| Roadmap | Published as a project board |

**Weqaar Janjua** · weqaar.janjua@packetfive.com
[Packet Five Networks](https://www.packetfive.com)

## What it is for

A rack of AI infrastructure, and the building around it, reduced to something
one person can run, read, change and break on purpose.

Not a picture of the machinery. The machinery, in software, with the same
interfaces, so the work done against it transfers.

[cnuas.io](https://cnuas.io)
