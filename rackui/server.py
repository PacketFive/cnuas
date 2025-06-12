# SPDX-License-Identifier: Apache-2.0
"""Cnuas Rack UI.

A browser view of the racks Cnuas is running, assembled from the sources
that already exist rather than from a database of its own:

  ORV3 power shelf   Modbus RTU over the RS-485 segment, decoded by
                     ``cnuas_facility.orv3``. Watts, volts, efficiency
                     and battery state of charge are what the shelf
                     firmware reports.
  Fabric inventory   the Cnuas control plane, which reads the RDMA
                     devices present on the host.
  Host telemetry     ``/proc`` on each machine backing a sled.

Every number on the page is measured. Where a figure is extrapolated,
the page says so and says what it was extrapolated from.

Run:
    uvicorn rackui.server:app --host 0.0.0.0 --port 8500
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

STATIC = Path(__file__).parent / "static"

SHELF_HOST = os.environ.get("CNUAS_SHELF_HOST", "127.0.0.1")
SHELF_PORT = int(os.environ.get("CNUAS_SHELF_PORT", "3485"))
SHELF_CONTROL_PORT = int(
    os.environ.get("CNUAS_SHELF_CONTROL_PORT", "3486")
)
RACK_COUNT = int(os.environ.get("CNUAS_RACK_COUNT", "2"))

# The rating of the rack type the emulator runs, taken from the facility
# catalog entry for the Cnuas ORv3 development rack.
RACK_RATED_W = float(os.environ.get("CNUAS_RACK_RATED_W", "6000"))

# Campus figures come from the facility twin's reference campus, so the
# extrapolation on the page is against a stated design rather than a
# number invented here.
CAMPUS_RACKS = int(os.environ.get("CNUAS_CAMPUS_RACKS", "1920"))
CAMPUS_DESIGN_MW = float(os.environ.get("CNUAS_CAMPUS_MW", "291"))

app = FastAPI(title="Cnuas Rack UI", docs_url="/api/docs")


# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------


def _shelf() -> dict[str, Any]:
    """Poll every emulated rack's ORV3 power shelf over the RS-485 segment.

    Racks are separate multi-drop unit addresses on one segment, eight apart,
    so a second rack answers at 0xc8 and 0x48. Each is polled in turn rather
    than reading one rack and assuming the rest match it.
    """
    try:
        from cnuas_facility.orv3 import BBU_BASE, PSU_BASE, ShelfClient
    except Exception as exc:  # pragma: no cover - import guard
        return {"available": False, "detail": f"facility client missing: {exc}"}

    def psu_entry(reading: Any) -> dict[str, Any]:
        return {
            "unit": reading.unit,
            "slot": reading.unit & 0x07,
            "model": reading.model,
            "output_w": round(reading.output_watts, 1),
            "input_w": round(reading.input_watts, 1),
            "efficiency": round(reading.efficiency * 100.0, 1),
        }

    def bbu_entry(reading: Any) -> dict[str, Any]:
        return {
            "unit": reading.unit,
            "slot": reading.unit & 0x07,
            "model": reading.model,
            "soc": round(reading.state_of_charge, 1),
            "volts": round(reading.pack_volts, 2),
            "temp_c": round(reading.temp_c, 1),
        }

    racks: list[dict[str, Any]] = []
    try:
        client = ShelfClient(host=SHELF_HOST, port=SHELF_PORT)
        try:
            for index in range(RACK_COUNT):
                stride = index * 8
                psus, bbus = [], []
                for slot in range(6):
                    psu = client.read_psu(PSU_BASE + stride + slot)
                    if psu is not None:
                        psus.append(psu_entry(psu))
                for slot in range(6):
                    bbu = client.read_bbu(BBU_BASE + stride + slot)
                    if bbu is not None:
                        bbus.append(bbu_entry(bbu))
                if not psus and not bbus:
                    continue
                racks.append(
                    {
                        "index": index,
                        "psus": psus,
                        "bbus": bbus,
                        "output_w": round(sum(p["output_w"] for p in psus), 1),
                        "input_w": round(sum(p["input_w"] for p in psus), 1),
                    }
                )
        finally:
            client.close()
    except Exception as exc:
        return {"available": False, "detail": str(exc)}

    if not racks:
        return {"available": False, "detail": "no populated shelf slots"}

    return {
        "available": True,
        "racks": racks,
        # Flattened views, so the tables show every unit address on the
        # segment rather than one rack's worth repeated.
        "psus": [p for rack in racks for p in rack["psus"]],
        "bbus": [b for rack in racks for b in rack["bbus"]],
        "output_w": round(sum(r["output_w"] for r in racks), 1),
        "input_w": round(sum(r["input_w"] for r in racks), 1),
        "transport": f"Modbus RTU over RS-485, TCP {SHELF_HOST}:{SHELF_PORT}",
    }


def _shelf_power_state() -> dict[str, Any]:
    """Per-rack feed and shed state from the shelf's control channel.

    The RS-485 segment carries the ORV3 protocol only, so whether the rack is
    on its utility feed, riding through on batteries, or shed is asked for
    here rather than inferred from telemetry.
    """
    try:
        with socket.create_connection(
            (SHELF_HOST, SHELF_CONTROL_PORT), timeout=2.0
        ) as sock:
            sock.recv(4096)  # greeting
            sock.sendall(b"status\n")
            sock.settimeout(1.0)
            chunks = []
            try:
                while True:
                    data = sock.recv(4096)
                    if not data:
                        break
                    chunks.append(data)
            except (TimeoutError, OSError):
                pass
    except OSError as exc:
        return {"available": False, "detail": str(exc)}

    racks: dict[int, dict[str, Any]] = {}
    threshold = None
    for line in b"".join(chunks).decode("ascii", "replace").splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "shed-threshold" and len(fields) > 1:
            threshold = float(fields[1])
        elif fields[0] == "rack" and len(fields) > 2:
            record: dict[str, Any] = {}
            for field in fields[2:]:
                if "=" in field:
                    key, value = field.split("=", 1)
                    record[key] = value
            racks[int(fields[1])] = {
                "mains": record.get("mains", ""),
                "state": record.get("state", ""),
                "soc": float(record.get("soc", 0.0)),
                "bus_w": float(record.get("bus_w", 0.0)),
            }
    if not racks:
        return {"available": False, "detail": "no rack state reported"}
    return {"available": True, "racks": racks, "shed_threshold": threshold}


def _service() -> Any:
    from cnuas.config import Settings
    from cnuas.service import CnuasService

    return CnuasService(Settings.from_env())


# Per-port frame counters from the previous poll, keyed by port number, as
# (monotonic timestamp, total frames, last computed rate).
_PORT_SAMPLES: dict[Any, tuple[float, int, float]] = {}
_RATE_MIN_INTERVAL = 1.0


def _switch_ports() -> dict[str, Any]:
    """Per-port state on the emulated switch, which is what a sled attaches to.

    The rack view uses this to light a sled, so the indicator reflects an
    endpoint actually being attached rather than a rack drawing that is
    always green.
    """
    try:
        reply = _service().switch.port_status()
    except Exception as exc:
        return {"available": False, "detail": str(exc)}

    records = reply.get("ports", []) if isinstance(reply, dict) else reply
    now = time.monotonic()
    ports = []
    for record in records:
        if not isinstance(record, dict):
            continue
        stats = record.get("stats", {}) or {}
        rx = int(stats.get("rx_frames", 0) or 0)
        tx = int(stats.get("tx_frames", 0) or 0)
        port = record.get("port")

        # Frame rate is derived here rather than in the browser, so a client
        # that has just loaded, or that polls irregularly, still sees which
        # ports are carrying traffic.
        total = rx + tx
        previous = _PORT_SAMPLES.get(port)
        if previous is None:
            rate = 0.0
            _PORT_SAMPLES[port] = (now, total, rate)
        else:
            elapsed = now - previous[0]
            if elapsed >= _RATE_MIN_INTERVAL:
                rate = max(0.0, (total - previous[1]) / elapsed)
                _PORT_SAMPLES[port] = (now, total, rate)
            else:
                # Too soon to form a meaningful rate, so hold the last one
                # rather than reporting a spurious zero.
                rate = previous[2]

        ports.append(
            {
                "port": port,
                "role": str(record.get("role", "")),
                "link_state": str(record.get("link_state", "")),
                "mac": str(record.get("mac", "")),
                "rx_frames": rx,
                "tx_frames": tx,
                "frames_per_s": round(rate, 1),
            }
        )
    return {"available": True, "ports": ports}


def _fabric() -> dict[str, Any]:
    """Ask the Cnuas control plane which RDMA devices are present."""
    try:
        devices = _service().nic.list()
    except Exception as exc:
        return {"available": False, "detail": str(exc)}

    out = []
    for record in devices:
        ports = []
        link = ""
        for port in record.get("ports", []):
            ports.append(
                {
                    "port": port.get("port"),
                    "state": str(port.get("state", "")),
                    "phys_state": str(port.get("phys_state", "")),
                    "rate": str(port.get("rate", "")),
                }
            )
            # A soft-RoCE device is named by the operator, so trust the
            # link layer the kernel reports rather than the device name.
            link = str(port.get("link_layer", "") or link)
        out.append(
            {
                "name": str(record.get("device", "")),
                "link_layer": link or "unknown",
                "fw_ver": str(record.get("fw_ver", "")),
                "node_guid": str(record.get("node_guid", "")),
                "ports": ports,
            }
        )
    return {"available": True, "devices": out}


def _gpus() -> dict[str, Any]:
    """Inventory the accelerators.

    The control plane reports devices exposed by the kernel driver. On a
    host with no driver loaded the Soft-GPU still runs, entirely in
    userspace, and cnuassmi is what reports it. Both are asked, so the
    page shows whichever is present.
    """
    devices: list[dict[str, Any]] = []
    source = "none"

    try:
        devices = _service().gpu.list()
        if devices:
            source = "kernel driver"
    except Exception:
        devices = []

    if not devices:
        smi = os.environ.get("CNUAS_SMI", "cnuassmi")
        fields = (
            "index,name,sm_count,lanes_per_sm,memory.total,memory.used"
        )
        try:
            out = subprocess.run(
                [smi, f"--query-gpu={fields}", "--format=json"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if out.returncode == 0 and out.stdout.strip():
                devices = json.loads(out.stdout)
                source = "Soft-GPU, host arena"
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return {"available": False, "detail": str(exc)}

    return {"available": True, "source": source, "devices": devices}


def _health() -> dict[str, Any]:
    try:
        report = _service().health()
    except Exception as exc:
        return {"available": False, "detail": str(exc)}

    return {
        "available": True,
        "status": str(report.get("status", "unknown")),
        "components": [
            {
                "name": str(c.get("component", "")),
                "available": bool(c.get("available")),
                "detail": str(c.get("detail", "") or ""),
            }
            for c in report.get("components", [])
        ],
    }


def _host() -> dict[str, Any]:
    """Read this machine's own load straight out of /proc."""
    try:
        with open("/proc/loadavg", encoding="utf-8") as handle:
            load = handle.read().split()[:3]
        mem_total = mem_avail = 0
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1])
        cpus = os.cpu_count() or 1
        return {
            "available": True,
            "hostname": socket.gethostname(),
            "cpus": cpus,
            "load": [float(x) for x in load],
            "mem_total_gb": round(mem_total / 1024 / 1024, 1),
            "mem_used_gb": round((mem_total - mem_avail) / 1024 / 1024, 1),
        }
    except Exception as exc:
        return {"available": False, "detail": str(exc)}


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------


@app.get("/api/rack")
def rack() -> JSONResponse:
    shelf = _shelf()
    fabric = _fabric()
    switch_ports = _switch_ports()
    power_state = _shelf_power_state()
    health = _health()
    host = _host()
    gpus = _gpus()

    shelf_racks = shelf.get("racks", []) if shelf.get("available") else []
    measured_racks = len(shelf_racks) or RACK_COUNT

    # Every rack on the segment is polled, so these are sums of measurements
    # rather than one rack's reading multiplied out.
    total_w = shelf.get("input_w", 0.0) if shelf.get("available") else 0.0
    output_w = shelf.get("output_w", 0.0) if shelf.get("available") else 0.0
    per_rack_w = total_w / measured_racks if measured_racks else 0.0

    # Utilisation is measured output against the rack's rating, which is the
    # same quantity the facility model scales the campus by. Deriving the
    # projection this way keeps the rack view and `cnuas-facility live` in
    # agreement instead of letting them drift apart.
    rated_w = RACK_RATED_W * measured_racks
    utilisation = output_w / rated_w if rated_w else 0.0
    campus_mw = CAMPUS_DESIGN_MW * utilisation

    return JSONResponse(
        {
            "timestamp": time.time(),
            "racks": measured_racks,
            "shelf": shelf,
            "power_state": power_state,
            "fabric": fabric,
            "switch_ports": switch_ports,
            "gpus": gpus,
            "health": health,
            "host": host,
            "power": {
                "per_rack_w": round(per_rack_w, 1),
                "measured_total_w": round(total_w, 1),
                "rated_w": round(rated_w, 1),
                "utilisation": round(utilisation, 4),
                "campus_racks": CAMPUS_RACKS,
                "campus_projected_mw": round(campus_mw, 2),
                "campus_design_mw": CAMPUS_DESIGN_MW,
                "basis": (
                    f"measured on {measured_racks} emulated ORv3 rack(s) at "
                    f"{utilisation * 100:.0f}% of rating, scaled to "
                    f"{CAMPUS_RACKS} racks"
                ),
            },
        }
    )


ABOUT = {
    "product": "Cnuas",
    "tagline": "A virtual AI and HPC datacentre, from the silicon to the site",
    "author": {
        "name": "Weqaar Janjua",
        "email": "weqaar.janjua@packetfive.com",
    },
    "organisation": {
        "name": "PacketFive",
        "url": "https://packetfive.com",
    },
    "project": {
        "name": "Cnuas",
        "url": "https://cnuas.io",
    },
    "components": [
        {"name": "CnuasNIC", "role": "RDMA network device, emulated and soft"},
        {"name": "CnuasSwitch", "role": "RoCE and InfiniBand fabric switch"},
        {"name": "CnuasLink", "role": "Accelerator peer to peer fabric"},
        {"name": "CnuasGPU", "role": "Accelerator, emulated device and Soft-GPU"},
        {"name": "Cnuas ORv3", "role": "Open Rack v3 power shelf and firmware"},
        {"name": "Cnuas Facility", "role": "OpenUSD campus and data hall twin"},
    ],
    "built_on": [
        {"name": "QEMU", "url": "https://www.qemu.org"},
        {"name": "OpenBMC", "url": "https://www.openbmc.org"},
        {"name": "Renode", "url": "https://renode.io"},
        {"name": "OpenUSD", "url": "https://openusd.org"},
        {"name": "rdma-core", "url": "https://github.com/linux-rdma/rdma-core"},
        {"name": "Open Compute Project", "url": "https://www.opencompute.org"},
    ],
    "licence": "Apache-2.0",
}


@app.get("/api/about")
def about() -> JSONResponse:
    return JSONResponse(ABOUT)


@app.get("/api/calculator/model")
def calculator_model() -> JSONResponse:
    """Rack types and host sizing constants the calculator page works from.

    Both come from the modules the rest of the platform uses, so the
    calculator and the facility tooling cannot drift apart.
    """
    racks: list[dict[str, Any]] = []
    try:
        from cnuas_facility.catalog import RACK_TYPES

        for rack in RACK_TYPES.values():
            racks.append(
                {
                    "name": rack.name,
                    "label": rack.label,
                    "power_kw": rack.power_kw,
                    "cooling": rack.cooling,
                    "note": rack.note,
                }
            )
    except Exception:  # pragma: no cover - import guard
        racks = [
            {
                "name": "CnuasORv3_24OU",
                "label": "Cnuas ORv3 development rack, 24 OU",
                "power_kw": 6.0,
                "cooling": "air",
                "note": "",
            }
        ]

    try:
        from cnuas_facility import sizing

        model = sizing.model()
    except Exception:  # pragma: no cover - import guard
        model = {}

    return JSONResponse(
        {
            "rack_types": racks,
            "sizing": model,
            "measured": {
                "racks": RACK_COUNT,
                "rack_rated_w": RACK_RATED_W,
                "campus_racks": CAMPUS_RACKS,
                "campus_design_mw": CAMPUS_DESIGN_MW,
            },
        }
    )


@app.get("/api/calculator/power")
def calculator_power(
    halls: int = 4,
    racks_per_hall: int = 240,
    rack_type: str = "GB200_NVL72",
    utilisation: float = 0.85,
    cooling: str = "dtc",
    pue: float = 0.0,
    ancillary_kw: float = 0.0,
) -> JSONResponse:
    """Facility power for a stated rack population.

    ``utilisation`` is the fraction of the rack's design power actually
    drawn. ``pue`` overrides the figure implied by the cooling approach.
    ``ancillary_kw`` is load that is not IT and not cooling: offices, the
    telecommunications rooms, security and lighting outside the halls.
    """
    try:
        from cnuas_facility.catalog import RACK_TYPES
        from cnuas_facility.power import (
            OVERHEAD_SPLIT,
            PUE_BY_COOLING,
            LoadReport,
            cdu_count,
            cooler_count,
            generator_count,
        )
    except Exception as exc:  # pragma: no cover - import guard
        return JSONResponse({"available": False, "error": str(exc)}, status_code=503)

    rack = RACK_TYPES.get(rack_type)
    if rack is None:
        return JSONResponse(
            {"available": False, "error": f"unknown rack type {rack_type}"},
            status_code=400,
        )

    halls = max(1, halls)
    racks_per_hall = max(1, racks_per_hall)
    utilisation = min(max(utilisation, 0.0), 1.0)
    effective_pue = pue if pue > 0 else PUE_BY_COOLING.get(cooling, 1.45)

    rack_count = halls * racks_per_hall
    it_kw = rack_count * rack.power_kw * utilisation
    report = LoadReport(
        name="calculator",
        label="calculator",
        rack_count=rack_count,
        it_kw=it_kw,
        pue=effective_pue,
    )
    overhead_kw = report.overhead_kw
    total_kw = report.facility_kw + ancillary_kw

    return JSONResponse(
        {
            "available": True,
            "racks": rack_count,
            "rack_type": rack.name,
            "rack_label": rack.label,
            "rack_power_kw": rack.power_kw,
            "utilisation": round(utilisation, 3),
            "pue": round(effective_pue, 3),
            "pue_source": "given" if pue > 0 else cooling,
            # Datacentre infrastructure efficiency, the reciprocal of PUE,
            # read as the share of facility power that reaches the equipment
            # doing the work. Computed against total facility power, so the
            # ancillary load counts against it.
            "dcie": round(it_kw / total_kw, 4) if total_kw > 0 else 0.0,
            "overhead_ratio": (
                round((total_kw - it_kw) / it_kw, 4) if it_kw > 0 else 0.0
            ),
            "effective_pue": round(total_kw / it_kw, 3) if it_kw > 0 else 0.0,
            "it_mw": round(report.it_mw, 3),
            "mechanical_mw": round(overhead_kw * OVERHEAD_SPLIT["mechanical"] / 1000, 3),
            "electrical_mw": round(overhead_kw * OVERHEAD_SPLIT["electrical"] / 1000, 3),
            "other_mw": round(overhead_kw * OVERHEAD_SPLIT["other"] / 1000, 3),
            "ancillary_mw": round(ancillary_kw / 1000, 3),
            "total_mw": round(total_kw / 1000, 3),
            "heat_mw": round(report.heat_kw / 1000, 3),
            "kw_per_rack_facility": round(total_kw / rack_count, 2),
            "plant": {
                "generators": generator_count(report),
                "coolers": cooler_count(report),
                "cdus": cdu_count(report) if rack.cooling in ("dtc", "immersion") else 0,
            },
        }
    )


@app.get("/api/calculator/sizing")
def calculator_sizing(
    cores: int = 16,
    ram_gib: float = 64.0,
    disk_gib: float = 500.0,
    hosts_available: int = 1,
    sleds_per_rack: int = 8,
    guest_ram_gib: float = 4.0,
    devmem_gib: float = 0.25,
    vcpus: int = 4,
    sled_disk_gib: float = 12.0,
    sled_bmcs: bool = False,
    oversubscription: float = 4.0,
    target_racks: int = 100,
) -> JSONResponse:
    """Emulated racks a host can carry, and hosts needed for a target."""
    try:
        from cnuas_facility import sizing
    except Exception as exc:  # pragma: no cover - import guard
        return JSONResponse({"available": False, "error": str(exc)}, status_code=503)

    host = sizing.HostSpec(
        cores=max(1, cores), ram_gib=max(1.0, ram_gib), disk_gib=max(1.0, disk_gib)
    )
    shape = sizing.RackShape(
        sleds=max(1, sleds_per_rack),
        sled=sizing.SledSpec(
            guest_ram_gib=max(0.25, guest_ram_gib),
            devmem_gib=max(0.0, devmem_gib),
            vcpus=max(1, vcpus),
            disk_gib=max(0.5, sled_disk_gib),
        ),
        sled_bmcs=sled_bmcs,
    )
    ratio = max(0.25, oversubscription)
    capacity = sizing.host_capacity(host, shape, cpu_oversubscription=ratio)
    fleet = sizing.fleet_for_racks(
        max(1, target_racks), host, shape, cpu_oversubscription=ratio
    )
    hosts_available = max(1, hosts_available)

    return JSONResponse(
        {
            "available": True,
            "capacity": capacity.as_dict(),
            "fleet": fleet.as_dict(),
            "on_hand": {
                "hosts": hosts_available,
                "racks": capacity.racks * hosts_available,
                "sleds": capacity.racks * hosts_available * shape.effective_sleds(),
            },
            "per_rack": {
                "sleds": shape.effective_sleds(),
                "vcpus": shape.vcpus(),
                "ram_gib": round(shape.ram_gib(), 2),
                "disk_gib": round(shape.disk_gib(), 2),
            },
            "instance_overhead": {
                "ram_gib": round(sizing.Deployment().ram_gib(), 2),
                "disk_gib": round(sizing.Deployment().disk_gib(), 2),
                "host_reserve_gib": sizing.HOST_RESERVE_GIB,
            },
        }
    )


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/calculator")
def calculator() -> FileResponse:
    return FileResponse(STATIC / "calculator.html")


app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
