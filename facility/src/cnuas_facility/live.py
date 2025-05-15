"""Drive the campus twin from live measurements off the ORV3 power shelf.

This is what separates a model of a 300 MW datacenter from a simulation of one.

The generated stage carries design figures: every rack says what it is rated to
draw. Two racks in DH1 are different. They are the ORv3 racks Cnuas actually
emulates, and each carries a ``cnuas:telemetry:source`` URI naming a real Modbus
unit on the RS-485 segment Renode is running. This module follows those URIs,
reads what the shelf reports, and writes the measurement back onto the stage as
USD time samples.

The fleet is then scaled by what was measured. If the emulated racks are running
at 60 percent of their rating, the twin says the campus is at 60 percent, and
the megawatts on the grid connection move accordingly. That is an extrapolation
from two racks to 1,920, which is an honest thing to do only if it is labelled,
so the campus prim records the sample count it was derived from.

Time is authored as USD time samples on a stage with a frame rate, so the result
scrubs in any USD viewer and plays back in Isaac Sim without a live connection.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from pxr import Usd, UsdGeom

from . import orv3, power, schema, spec


@dataclass
class RackSample:
    """One rack, measured once."""

    prim_path: str
    uri: str
    kw: float
    volts: float
    amps: float
    efficiency: float
    inlet_c: float
    populated: int
    state_of_charge: float


@dataclass
class Sample:
    """One sweep of every emulated rack on the stage."""

    index: int
    seconds: float
    racks: list[RackSample] = field(default_factory=list)

    @property
    def measured_kw(self) -> float:
        return sum(r.kw for r in self.racks)

    @property
    def rated_kw(self) -> float:
        from . import catalog

        return len(self.racks) * catalog.CNUAS_ORV3.power_kw

    @property
    def utilisation(self) -> float:
        """Measured draw as a fraction of rating, which is what scales the fleet."""
        return self.measured_kw / self.rated_kw if self.rated_kw else 0.0


def find_emulated_racks(stage: Usd.Stage) -> list[Usd.Prim]:
    """Every prim carrying a telemetry URI.

    The stage is the source of truth for which racks are real, not a list kept
    somewhere else that could disagree with it.
    """
    return [
        prim
        for prim in stage.Traverse()
        if prim.GetAttribute(schema.TELEMETRY_SOURCE).IsValid()
    ]


def sample_once(
    stage: Usd.Stage, prims: list[Usd.Prim], *, index: int, seconds: float,
    timeout: float = 2.0,
) -> Sample:
    """Poll every emulated rack once.

    One client per rack, because in a real deployment each rack's shelf is its
    own RS-485 segment. Here they happen to share a socket, and that costs
    nothing to get right.
    """
    sample = Sample(index=index, seconds=seconds)

    for prim in prims:
        uri = prim.GetAttribute(schema.TELEMETRY_SOURCE).Get()
        host, port, unit = orv3.parse_modbus_uri(uri)

        with orv3.ShelfClient(host, port, timeout=timeout) as client:
            reading = client.read_shelf()

        if not reading.psus:
            raise orv3.ShelfError(
                f"no PSU answered on {uri}. Is the shelf running?\n"
                f"    renode bmc/renode/scripts/cnuas-orv3-power-shelf.resc"
            )

        lead = reading.psus[0]
        sample.racks.append(
            RackSample(
                prim_path=prim.GetPath().pathString,
                uri=uri,
                kw=reading.rack_kw,
                volts=lead.volts,
                amps=sum(p.amps for p in reading.psus),
                efficiency=reading.efficiency,
                inlet_c=lead.inlet_c,
                populated=reading.populated,
                state_of_charge=reading.state_of_charge,
            )
        )

    return sample


# --- Writing measurements onto the stage -----------------------------------


def _ensure_attr(prim: Usd.Prim, name: str, value_type) -> Usd.Attribute:
    attr = prim.GetAttribute(name)
    if not attr.IsValid():
        attr = prim.CreateAttribute(name, value_type, custom=True)
    return attr


def apply_sample(
    stage: Usd.Stage, sample: Sample, campus: spec.CampusSpec, *, time_code: float
) -> None:
    """Write one sample onto the stage at ``time_code``.

    Measured racks get what they measured. Every other rack, hall, building and
    the campus itself get their rating scaled by the measured utilisation, which
    is the extrapolation this whole approach rests on.
    """
    from pxr import Sdf

    utilisation = sample.utilisation

    for rack in sample.racks:
        prim = stage.GetPrimAtPath(rack.prim_path)
        _ensure_attr(prim, schema.POWER_DRAW_KW, Sdf.ValueTypeNames.Float).Set(
            float(rack.kw), time_code
        )
        _ensure_attr(prim, schema.THERMAL_HEAT_KW, Sdf.ValueTypeNames.Float).Set(
            float(rack.kw), time_code
        )
        _ensure_attr(prim, schema.THERMAL_INLET_C, Sdf.ValueTypeNames.Float).Set(
            float(rack.inlet_c), time_code
        )
        _ensure_attr(prim, schema.LIVE_VOLTS_DC, Sdf.ValueTypeNames.Float).Set(
            float(rack.volts), time_code
        )
        _ensure_attr(prim, schema.LIVE_EFFICIENCY, Sdf.ValueTypeNames.Float).Set(
            float(rack.efficiency), time_code
        )
        _ensure_attr(
            prim, schema.LIVE_STATE_OF_CHARGE, Sdf.ValueTypeNames.Float
        ).Set(float(rack.state_of_charge), time_code)
        _ensure_attr(prim, schema.LIVE_POPULATED, Sdf.ValueTypeNames.Int).Set(
            int(rack.populated), time_code
        )

    report = power.campus_load(campus)
    _write_scaled(stage, "/World", report, utilisation, time_code)

    for building in report.children:
        path = f"/World/Buildings/{building.name}"
        _write_scaled(stage, path, building, utilisation, time_code)

        for hall in building.children:
            _write_scaled(
                stage,
                f"{path}/Rooms/{hall.name}",
                hall,
                utilisation,
                time_code,
            )

    world = stage.GetPrimAtPath("/World")
    _ensure_attr(world, schema.SAMPLE_COUNT, Sdf.ValueTypeNames.Int).Set(
        len(sample.racks), time_code
    )
    _ensure_attr(world, schema.UTILISATION, Sdf.ValueTypeNames.Float).Set(
        float(utilisation), time_code
    )


def _write_scaled(
    stage: Usd.Stage,
    path: str,
    report: power.LoadReport,
    utilisation: float,
    time_code: float,
) -> None:
    from pxr import Sdf

    prim = stage.GetPrimAtPath(path)
    if not prim.IsValid():
        return

    it_kw = report.it_kw * utilisation

    _ensure_attr(prim, schema.POWER_DRAW_KW, Sdf.ValueTypeNames.Float).Set(
        float(it_kw), time_code
    )
    _ensure_attr(prim, schema.POWER_IT_KW, Sdf.ValueTypeNames.Float).Set(
        float(it_kw), time_code
    )
    _ensure_attr(prim, schema.POWER_FACILITY_KW, Sdf.ValueTypeNames.Float).Set(
        float(it_kw * report.pue), time_code
    )
    _ensure_attr(prim, schema.THERMAL_HEAT_KW, Sdf.ValueTypeNames.Float).Set(
        float(it_kw), time_code
    )


def run(
    stage: Usd.Stage,
    campus: spec.CampusSpec,
    *,
    samples: int,
    interval: float,
    fps: float = 24.0,
    timeout: float = 2.0,
    deadline: float | None = None,
    on_sample=None,
) -> list[Sample]:
    """Sample the shelf and animate the stage.

    Each sample becomes one frame. Wall-clock seconds are mapped onto USD time
    codes through ``fps`` so playback runs at real speed rather than at whatever
    the poll rate happened to be.

    Sampling stops after ``samples`` sweeps, or once ``deadline`` seconds of
    wall clock have passed if that comes first. A sweep of the shelf is not
    instant, so a caller that asked for a run of a certain length gets one.
    """
    prims = find_emulated_racks(stage)
    if not prims:
        raise ValueError(
            "no prim on this stage carries cnuas:telemetry:source. "
            "Generate it with `cnuas-facility build` first."
        )

    stage.SetTimeCodesPerSecond(fps)
    stage.SetFramesPerSecond(fps)

    collected: list[Sample] = []
    started = time.monotonic()

    for index in range(samples):
        if index:
            target = started + index * interval
            delay = target - time.monotonic()
            if delay > 0:
                time.sleep(delay)

        seconds = time.monotonic() - started
        if deadline is not None and index and seconds > deadline:
            break

        sample = sample_once(
            stage, prims, index=index, seconds=seconds, timeout=timeout
        )

        apply_sample(stage, sample, campus, time_code=seconds * fps)
        collected.append(sample)

        if on_sample is not None:
            on_sample(sample)

    if collected:
        stage.SetStartTimeCode(0.0)
        stage.SetEndTimeCode(collected[-1].seconds * fps)

    return collected


def format_sample(sample: Sample, campus: spec.CampusSpec) -> str:
    """One line per sample, for watching it run."""
    report = power.campus_load(campus)
    scaled_mw = report.facility_kw * sample.utilisation / 1000.0

    measured = " ".join(f"{r.kw:6.3f}kW" for r in sample.racks)
    lead = sample.racks[0] if sample.racks else None
    detail = (
        f" {lead.volts:5.2f}V {lead.amps:6.1f}A eff={lead.efficiency:4.0%}"
        f" inlet={lead.inlet_c:4.1f}C"
        if lead
        else ""
    )

    return (
        f"t={sample.seconds:6.1f}s  {measured}{detail}"
        f"  util={sample.utilisation:5.1%}  campus={scaled_mw:6.1f} MW"
    )
