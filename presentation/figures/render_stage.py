#!/usr/bin/env python3
"""Draw the generated OpenUSD campus stage as isometric SVG views.

The deck needs pictures of the stage itself rather than of a separate
drawing. The stage is opened with OpenUSD, every imageable prim is reduced
to its world space bounding box, and the boxes are painted back to front in
an isometric projection. Colours come from the material bound to the prim,
so what appears here is what the stage carries.

    python presentation/figures/render_stage.py --stage build/campus.usda
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from pxr import Gf, Usd, UsdGeom, UsdShade

HERE = Path(__file__).resolve().parent
BG = "#0d1117"
INK = "#d8e2ec"
DIM = "#7d8b99"

COS30 = math.cos(math.radians(30))
SIN30 = math.sin(math.radians(30))


def material_colour(prim: Usd.Prim) -> tuple[float, float, float] | None:
    binding = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    if not binding:
        return None
    surface = binding.GetPrim().GetChild("Surface")
    if not surface:
        return None
    attr = surface.GetAttribute("inputs:diffuseColor")
    value = attr.Get() if attr else None
    return tuple(value) if value else None


def to_hex(rgb: tuple[float, float, float], scale: float = 1.0) -> str:
    return "#" + "".join(
        f"{max(0, min(255, int(round(c * scale * 255)))):02x}" for c in rgb)


class Iso:
    """Isometric painter for axis aligned boxes in a Z up stage."""

    def __init__(self, width: int, height: int, title: str, sub: str) -> None:
        self.w, self.h = width, height
        self.faces: list[tuple[float, str]] = []
        self.overlay: list[str] = []
        self.pins: list[tuple[tuple[float, float, float], str, str, str]] = []
        self.title, self.sub = title, sub

    def project(self, x: float, y: float, z: float) -> tuple[float, float]:
        return ((x - y) * COS30, (x + y) * SIN30 - z)

    def add_box(self, lo: Gf.Vec3d, hi: Gf.Vec3d, rgb, depth_bias: float = 0.0):
        x0, y0, z0 = lo
        x1, y1, z1 = hi
        top = to_hex(rgb, 1.15)
        left = to_hex(rgb, 0.78)
        right = to_hex(rgb, 0.55)
        p = self.project

        def poly(pts, fill):
            d = " ".join(f"{px:.2f},{py:.2f}" for px, py in pts)
            return f'<polygon points="{d}" fill="{fill}"/>'

        faces = [
            poly([p(x0, y0, z1), p(x1, y0, z1), p(x1, y1, z1), p(x0, y1, z1)], top),
            poly([p(x0, y1, z0), p(x0, y1, z1), p(x1, y1, z1), p(x1, y1, z0)], left),
            poly([p(x1, y0, z0), p(x1, y0, z1), p(x1, y1, z1), p(x1, y1, z0)], right),
        ]
        depth = (x0 + y0 + z0) + depth_bias
        for f in faces:
            self.faces.append((depth, f))

    def label(self, x, y, s, size=12, fill=INK, anchor="start", weight="normal"):
        s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.overlay.append(
            f'<text x="{x}" y="{y}" font-family="Inter,Helvetica,Arial,sans-serif" '
            f'font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}">{s}</text>')

    def pin(self, world, text, colour=INK, anchor="middle"):
        """Place a label at a point in stage space, resolved when saving."""
        self.pins.append((world, text, colour, anchor))

    def leader(self, x1, y1, x2, y2, colour):
        self.overlay.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{colour}" '
            f'stroke-width="1.2"/>')
        self.overlay.append(
            f'<circle cx="{x2}" cy="{y2}" r="3" fill="{colour}"/>')

    def save(self, name: str, pad: int = 40, top_pad: int = 80) -> Path:
        body = [f for _, f in sorted(self.faces, key=lambda t: t[0])]
        # Fit the painted geometry into the frame.
        import re
        xs, ys = [], []
        for f in body:
            for pt in re.findall(r"(-?\d+\.?\d*),(-?\d+\.?\d*)", f):
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
        minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
        sx = (self.w - 2 * pad) / (maxx - minx)
        sy = (self.h - pad - top_pad) / (maxy - miny)
        s = min(sx, sy)
        tx = pad - minx * s + ((self.w - 2 * pad) - (maxx - minx) * s) / 2
        ty = top_pad - miny * s

        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
            f'width="{self.w}" role="img" aria-label="{self.title}">',
            f'<rect x="0" y="0" width="{self.w}" height="{self.h}" fill="{BG}"/>',
        ]
        if self.title:
            parts.append(
                f'<text x="28" y="34" font-family="Inter,Helvetica,Arial,sans-serif" '
                f'font-size="20" fill="{INK}" font-weight="600">{self.title}</text>')
        if self.sub:
            parts.append(
                f'<text x="28" y="56" font-family="Inter,Helvetica,Arial,sans-serif" '
                f'font-size="12" fill="{DIM}">{self.sub}</text>')
        parts.append(f'<g transform="translate({tx:.2f},{ty:.2f}) scale({s:.4f})">')
        parts.extend(body)
        parts.append("</g>")
        for world, text, colour, anchor in self.pins:
            px, py = self.project(*world)
            fx, fy = px * s + tx, py * s + ty
            w = 7.4 * len(text) + 18
            parts.append(
                f'<rect x="{fx - w / 2:.1f}" y="{fy - 15:.1f}" width="{w:.1f}" '
                f'height="21" rx="10" fill="#0d1117" fill-opacity="0.82" '
                f'stroke="{colour}" stroke-width="1"/>')
            parts.append(
                f'<text x="{fx:.1f}" y="{fy:.1f}" '
                f'font-family="Inter,Helvetica,Arial,sans-serif" font-size="12" '
                f'fill="{colour}" text-anchor="{anchor}" font-weight="600">{text}</text>')
        parts.extend(self.overlay)
        parts.append("</svg>")
        p = HERE / name
        p.write_text("\n".join(parts) + "\n", encoding="utf-8")
        print(f"wrote {p.relative_to(HERE.parent.parent)} from {len(body) // 3} boxes")
        return p


def gather(stage: Usd.Stage, want_kinds: set[str], under: str | None = None):
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    out = []
    for prim in stage.Traverse():
        if under and not str(prim.GetPath()).startswith(under):
            continue
        kind = prim.GetAttribute("cnuas:kind").Get() if prim.HasAttribute("cnuas:kind") else None
        if kind not in want_kinds:
            continue
        box = cache.ComputeWorldBound(prim).ComputeAlignedRange()
        if box.IsEmpty():
            continue
        rgb = material_colour(prim)
        if rgb is None:
            for child in prim.GetChildren():
                rgb = material_colour(child)
                if rgb:
                    break
        out.append((prim, box, rgb or (0.22, 0.28, 0.36)))
    return out


def render_campus(stage: Usd.Stage) -> None:
    iso = Iso(1200, 620, "The campus, as the stage carries it",
              "Every box below is a prim in campus.usda, painted from its world "
              "bounding box and its bound material")
    ground = gather(stage, {"site"})
    for prim, box, rgb in ground:
        iso.add_box(box.GetMin(), box.GetMax(), rgb, depth_bias=-1e6)
    for prim, box, rgb in gather(stage, {"plant"}):
        iso.add_box(box.GetMin(), box.GetMax(), rgb)
    for prim, box, rgb in gather(stage, {"building"}):
        iso.add_box(box.GetMin(), box.GetMax(), rgb)
        if prim.GetParent().GetPath() != "/World/Buildings":
            continue
        lo, hi = box.GetMin(), box.GetMax()
        label = prim.GetAttribute("cnuas:label").Get() or prim.GetName()
        iso.pin(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2] + 40),
                str(label).split(",")[0], INK)
    buildings = stage.GetPrimAtPath("/World/Buildings").GetChildren()
    halls = sum(1 for prim, _, _ in gather(stage, {"room"})
                if str(prim.GetAttribute("cnuas:label").Get() or "")
                .startswith("Data hall") and "/Rooms/" in str(prim.GetPath()))
    counts = {
        "Buildings": len(buildings),
        "Data halls": halls,
        "Rooms": len(gather(stage, {"room"})),
        "Racks": stage.GetPrimAtPath("/World").GetAttribute("cnuas:rackCount").Get(),
    }
    x = 28
    for k, v in counts.items():
        iso.label(x, 596, f"{v}", 18, INK, weight="600")
        iso.label(x + 12 + 11 * len(str(v)), 596, k, 11, DIM)
        x += 160
    world = stage.GetPrimAtPath("/World")
    iso.label(1172, 596, f"{world.GetAttribute('cnuas:power:itKw').Get() / 1000:.1f} MW "
                         f"of IT load in the model", 11, DIM, anchor="end")
    iso.save("campus-stage-iso.svg")


def render_hall(stage: Usd.Stage) -> None:
    path = "/World/Buildings/DC1/Halls/DH1"
    hall = stage.GetPrimAtPath(path)
    if not hall:
        raise SystemExit("no detailed data hall in the stage")
    iso = Iso(1200, 620, "One data hall, drawn from the stage",
              f"{path}. Racks, containment, busway and coolant distribution "
              "are all prims, and each carries its own attributes")
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])

    # The floor is drawn only under the equipment, so the frame is filled by
    # the rows rather than by an empty slab.
    equip = Gf.Range3d()
    for scope in ("Racks", "Containment", "Busway", "CDUs"):
        child = hall.GetChild(scope)
        if child:
            equip.UnionWith(cache.ComputeWorldBound(child).ComputeAlignedRange())
    lo, hi = equip.GetMin(), equip.GetMax()
    m = 6.0
    iso.add_box(Gf.Vec3d(lo[0] - m, lo[1] - m, lo[2] - 0.15),
                Gf.Vec3d(hi[0] + m, hi[1] + m, lo[2]),
                (0.13, 0.15, 0.19), depth_bias=-1e6)

    for scope, tint in (("Containment", (0.20, 0.30, 0.40)),
                        ("Busway", (0.55, 0.40, 0.18)),
                        ("CDUs", (0.20, 0.42, 0.52))):
        child = hall.GetChild(scope)
        if not child:
            continue
        for prim in child.GetChildren():
            box = cache.ComputeWorldBound(prim).ComputeAlignedRange()
            if not box.IsEmpty():
                iso.add_box(box.GetMin(), box.GetMax(), tint)

    racks = gather(stage, {"rack"}, under=path + "/Racks")
    emulated = []
    for prim, rbox, _ in racks:
        is_emulated = bool(prim.GetAttribute("cnuas:rack:emulated").Get())
        rgb = (0.24, 0.78, 0.52) if is_emulated else (0.30, 0.34, 0.42)
        rlo, rhi = rbox.GetMin(), rbox.GetMax()
        if is_emulated:
            rhi = Gf.Vec3d(rhi[0], rhi[1], rhi[2] + 1.2)
        iso.add_box(rlo, rhi, rgb)
        if is_emulated:
            emulated.append((prim, rbox))

    if emulated:
        prim, rbox = emulated[0]
        lo, hi = rbox.GetMin(), rbox.GetMax()
        iso.pin(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2] + 3),
                f"the {len(emulated)} racks Cnuas emulates", "#5fbf8f")

    # Attributes carried by one rack prim.
    sample = emulated[0][0] if emulated else racks[0][0]
    rows = [
        ("cnuas:rack:type", sample.GetAttribute("cnuas:rack:type").Get()),
        ("cnuas:power:ratedKw", sample.GetAttribute("cnuas:power:ratedKw").Get()),
        ("cnuas:thermal:cooling", sample.GetAttribute("cnuas:thermal:cooling").Get()),
        ("cnuas:rack:emulated", sample.GetAttribute("cnuas:rack:emulated").Get()),
        ("cnuas:telemetry:source", sample.GetAttribute("cnuas:telemetry:source").Get()),
    ]
    iso.overlay.append(
        '<rect x="720" y="404" width="452" height="150" rx="6" fill="#111823" '
        'fill-opacity="0.94" stroke="#243040"/>')
    iso.label(738, 428, str(sample.GetPath()).split("/")[-1] + ", as the stage holds it",
              12, INK, weight="600")
    for i, (k, v) in enumerate(rows):
        iso.label(738, 452 + i * 20, k, 10.5, "#7d8b99")
        iso.label(1156, 452 + i * 20, str(v), 10.5, "#4fb3d9", anchor="end")

    iso.label(28, 598, f"{len(racks)}", 18, INK, weight="600")
    iso.label(28 + 14 + 11 * len(str(len(racks))), 598,
              "rack prims in this hall. A viewer selects one and reads its rating, its "
              "cooling and where its telemetry comes from.", 11, DIM)
    iso.save("datahall-stage-iso.svg")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stage", type=Path,
                    default=Path(__file__).resolve().parents[2] / "build/campus.usda")
    args = ap.parse_args()
    if not args.stage.exists():
        raise SystemExit(f"no stage at {args.stage}, build one with cnuas-facility build")
    stage = Usd.Stage.Open(str(args.stage))
    render_campus(stage)
    render_hall(stage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
