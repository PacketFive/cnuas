<!-- SPDX-License-Identifier: Apache-2.0 -->

# Cnuas Calibrated Virtual-time and Performance Model

`cnuas-timing` is the common deterministic timing layer for CnuasNIC,
CnuasSwitch, CnuasGPU, CnuasLink, CnuasBMC, and facility simulations. It
combines:

1. QEMU `icount` virtual time for guest instruction execution.
2. Versioned component profiles for latency, bandwidth, packet rate, clock
   cycles, operation rate, and parallel lanes.
3. An integer-picosecond event scheduler for queues and shared resources.
4. Target-specific calibration against physical measurements.
5. Held-out MAE, RMSE, MAPE, and maximum-error reporting.

The supplied profile is explicitly **analytic and uncalibrated**. Its results
are deterministic virtual-time estimates, not predictions of physical
hardware. A result becomes a calibrated prediction only after fitting a named
target and reporting error on measurements that were not used for fitting.

## Documentation

The MkDocs site has a dedicated [Calibrated Virtual Time](../docs/timing/index.md)
section:

- [concepts and evidence](../docs/timing/concepts.md);
- [installation and quick start](../docs/timing/quickstart.md);
- [architecture and algorithm](../docs/Cnuas_Timing_Model.md);
- [profiles and pipelines](../docs/timing/profiles.md);
- [calibration and validation](../docs/timing/calibration.md);
- [CLI and Python reference](../docs/timing/reference.md);
- [worked examples](../docs/timing/examples.md);
- [limits and interpretation](../docs/timing/limitations.md);
- [product datasheet](../docs/datasheets/Cnuas_Timing_Datasheet.md).

## Run

```sh
cd timing
python3 -m pip install -e .

cnuas-timing predict profiles/cnuas-analytic-v0.json cnuasnic \
  --bytes 4096 --packets 4

cnuas-timing simulate profiles/cnuas-analytic-v0.json \
  examples/rdma-gpu-pipeline.json --jobs 100

cnuas-timing qemu-args --shift 0
```

The last command emits a TCG-only QEMU configuration using `-icount`,
single-threaded translation, and the virtual RTC. `icount` is not enabled on
the normal KVM launch path because KVM execution and deterministic
instruction-counted time are different modes.

## Calibration files

Observations use nanoseconds and must state the precise workload represented
by each row:

```json
{
  "observations": [
    {"predicted_ns": 1000, "measured_ns": 1170, "label": "4 KiB, one queue"},
    {"predicted_ns": 2000, "measured_ns": 2270, "label": "8 KiB, one queue"}
  ]
}
```

Fit on a training set and redirect the JSON result:

```sh
cnuas-timing calibrate cnuasnic "NIC target, firmware, link, queue config" \
  training.json > cnuasnic-calibration.json
cnuas-timing validate cnuasnic-calibration.json held-out.json
```

A valid physical-target claim must name at least the hardware revision,
firmware, clock and link configuration, packet or tensor shape, queue count,
flow count, and software versions. A single PPS ratio is not portable across
those conditions.

## Model boundary

The model predicts only resources represented in a profile and workload.
QEMU `icount` does not itself supply PCIe, DMA, device, memory, interrupt,
fabric, accelerator, queue, or contention timing. Those costs enter through
component profiles and must be calibrated separately when used for physical
prediction.
