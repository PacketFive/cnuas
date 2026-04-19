# Project Plan

Day-to-day tracking lives on the public GitHub Projects board at
[github.com/orgs/PacketFive/projects/7](https://github.com/orgs/PacketFive/projects/7).
The roadmap below is rendered from that board, one lane per epic, one card per
task, coloured by status. Drag to pan, scroll to zoom, and click a card to open
its issue.

<div class="cnuas-plan"
     data-svg="../assets/roadmap/cnuas-project-plan.svg"
     data-meta="../assets/roadmap/cnuas-project-plan.json">
  <div class="cnuas-plan__bar">
    <button type="button" data-action="out" title="Zoom out">&minus;</button>
    <span class="cnuas-plan__zoom" data-role="zoom">100%</span>
    <button type="button" data-action="in" title="Zoom in">+</button>
    <button type="button" data-action="fit" title="Fit the width">Fit</button>
    <button type="button" data-action="full" title="Fullscreen">Full</button>
    <span class="cnuas-plan__spacer"></span>
    <span class="cnuas-plan__stamp">Updated <span data-role="updated">see the PDF</span></span>
    <a href="../assets/roadmap/cnuas-project-plan.pdf" title="Download the roadmap as a PDF" download>PDF</a>
  </div>
  <div class="cnuas-plan__stage">
    <div class="cnuas-plan__canvas"></div>
  </div>
  <div class="cnuas-plan__note" data-role="summary">
    Loading the roadmap graphic.
  </div>
</div>

## Planned interconnect priority

The **Interconnect Research: CXL before UALink** lane sequences planned CXL
specification/profile and QEMU/Linux reuse assessment, scoped guest enumeration
and memory-interaction prototyping, and reproducible acceptance evidence ahead
of UALink accelerator-peer attachment research. This is development priority,
not a technical dependency or a delivery-date commitment. CXL host/device
coherent-memory interconnect work and UALink are both outside the current
implemented Cnuas surface and distinct from the existing CnuasLink fabric.
See the [roadmap scope and acceptance gates](Cnuas_Roadmap.md#epic-2c-interconnect-research-cxl-before-ualink)
for the revision/profile decision and unsupported coherence/physical-fidelity
boundaries.

## Berkeley UCCL integration gates

[Berkeley UCCL](https://sky.cs.berkeley.edu/project/uccl/) is tracked in the
**CnuasNIC** lane using the existing
[P2P #25](https://github.com/PacketFive/CnuasNIC/issues/25) and
[AllReduce #26](https://github.com/PacketFive/CnuasNIC/issues/26) tasks on
[Project 7](https://github.com/orgs/PacketFive/projects/7). Both remain
**Blocked** in the roadmap and `Todo` on the board. Their initial issue records
did not specify a failure or dependency; the expanded checklists now require
a pinned upstream/provider compatibility assessment, a bounded RoCEv2 RC
host-memory P2P smoke, then host-memory AllReduce correctness and reproducible
evidence. Assessment stays within these tasks; there is no new epic or schedule.

See the [UCCL scope and acceptance gates](Cnuas_Roadmap.md#berkeley-uccl-integration-compatibility-before-capability-claims)
for the pinned assessment baseline, required verbs, GPU-oriented upstream
harness constraints and unsupported surfaces. UCCL is not implemented CnuasCCL
or CnuasLink: neither existing component proves UCCL support, GPU compatibility,
or real-hardware performance from emulation.

## Experimental FPGA design, not functional RTL

The **CnuasGPU FPGA IP: PolarFire SoC Icicle Kit** lane tracks
[experimental design and interface assessment (#60)](https://github.com/PacketFive/CnuasGPU/issues/60)
as **In Progress**. [RTL implementation and staged validation (#65)](https://github.com/PacketFive/CnuasGPU/issues/65)
and the implementation/bring-up tasks remain **Planned / Todo**.
No functional CnuasGPU FPGA RTL implementation is available; existing sketches,
source skeletons and project/test scaffolds are design aids only.

The [FPGA epic (#51)](https://github.com/PacketFive/CnuasGPU/issues/51) on
[Project 7](https://github.com/orgs/PacketFive/projects/7) orders acceptance as
**design → RTL → functional simulation → synthesis/implementation/timing →
board tests → release**, with no delivery dates. Functional simulation,
synthesis, bitstreams and board validation remain future work, not completed
implementation awaiting only release/legal review. See the
[roadmap FPGA acceptance gates](Cnuas_Roadmap.md#epic-2a-cnuasgpu-fpga-ip-polarfire-soc-icicle-kit).

The closed [historical skeleton task (#24)](https://github.com/PacketFive/CnuasGPU/issues/24)
was superseded, not evidence of functional RTL completion. Its historical
`Done` card is not included in the CSV-rendered capability tasks.

## How the graphic is produced

`scripts/roadmap/export_project_plan.py` reads the board through the `gh` CLI
for statuses and issue links, and reads `scripts/roadmap/roadmap.csv` for task
membership, epic lanes and reading order. It writes three files that the page
and the download share:

| File | Purpose |
|---|---|
| `docs/assets/roadmap/cnuas-project-plan.svg` | The graphic embedded above |
| `docs/assets/roadmap/cnuas-project-plan.pdf` | The download, converted from the same SVG |
| `docs/assets/roadmap/cnuas-project-plan.json` | Timestamp, source and per-status counts |

Because the PDF is a conversion of the embedded SVG rather than a second
drawing, the download and the graphic on screen cannot drift apart. The
timestamp is the moment the data was last exported, not the moment the site was
built, so it means what it says.

```bash
# Refresh from the board
python scripts/roadmap/export_project_plan.py --owner PacketFive

# Refresh from the checked-in CSV, no network
python scripts/roadmap/export_project_plan.py --offline
```

If the board cannot be reached, the exporter falls back to
`scripts/roadmap/roadmap.csv`, which is the checked-in source of truth that
seeds the board in the first place, and it records which of the two it used in
the JSON and in the caption on the graphic. A documentation build therefore
never requires network access, and a throttled API can never be mistaken for an
empty roadmap.

## Status vocabulary

| Board column | Roadmap status | Meaning |
|---|---|---|
| Done | Available | Implemented and exercised |
| In Progress | In Progress | Being worked on now |
| Todo | Planned | Specified, not implemented |
| Todo | Blocked | Waiting on another task |

The [Cnuas Roadmap](Cnuas_Roadmap.md) carries the same tasks as prose, with the
reasoning behind each epic and the milestones the tasks belong to.
