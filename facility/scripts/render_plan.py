#!/usr/bin/env python3
"""Draw the campus plan as an SVG, straight from the planned model.

This is not an artist's impression. Every rectangle here is read from the same
``plan_campus`` result that the USD exporter consumes, so the drawing and the
stage cannot disagree. Run it after changing the campus spec to refresh the
figures used on the website.

    python3 facility/scripts/render_plan.py --out docs/assets/facility
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from xml.sax.saxutils import escape

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from cnuas_facility import plan, spec  # noqa: E402

# Ink taken from the Cnuas site palette so the figures sit on the page without
# looking bolted on.
IN = {
    "bg": "#0d1117",
    "site": "#111a14",
    "grass": "#16241a",
    "water": "#123040",
    "water_edge": "#1d4c63",
    "road": "#232a31",
    "build": "#1b2530",
    "build_edge": "#3d5566",
    "hall": "#1d3a4d",
    "hall_edge": "#2f6a8c",
    "room": "#222c38",
    "room_edge": "#39485a",
    "plant_e": "#4a3520",
    "plant_m": "#1f3a37",
    "rack": "#2d6ea8",
    "rack_hot": "#e0704f",
    "aisle_cold": "#16394d",
    "aisle_hot": "#3a2118",
    "text": "#d8e2ec",
    "muted": "#7d8b99",
    "accent": "#4bb3fd",
    "yard": "#182028",
    "yard_edge": "#333f4c",
    "admin": "#2a2438",
}

def _r(x, y, w, d, fill, stroke=None, sw=0.6, rx=0.0, op=1.0):
    s = f' stroke="{stroke}" stroke-width="{sw}"' if stroke else ""
    r = f' rx="{rx}"' if rx else ""
    o = f' opacity="{op}"' if op != 1.0 else ""
    return f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{d:.2f}" fill="{fill}"{s}{r}{o}/>'


def _t(x, y, txt, size=9, fill=None, anchor="middle", weight="normal", ls=0.0):
    fill = fill or IN["text"]
    l = f' letter-spacing="{ls}"' if ls else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" font-family="Inter,Helvetica,Arial,sans-serif" '
            f'font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}"{l}>{escape(txt)}</text>')


def site_plan(campus: spec.CampusSpec, planned: plan.PlannedCampus) -> str:
    """Top down plan of the whole campus."""
    pad, head = 30.0, 74.0
    W, D = campus.site_w, campus.site_d
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W + 2 * pad:.0f} '
           f'{D + 2 * pad + head:.0f}" width="{W + 2 * pad:.0f}" role="img" '
           f'aria-label="Plan of the {campus.label}">']
    out.append(_r(0, 0, W + 2 * pad, D + 2 * pad + head, IN["bg"]))
    out.append(_t(pad, 30, campus.label, 20, IN["text"], "start", "600"))
    out.append(_t(pad, 48, f"{campus.rack_count:,} racks in {campus.hall_count} data halls "
                           f"across {len(campus.buildings)} buildings, "
                           f"{W:.0f} by {D:.0f} metre site", 11, IN["muted"], "start"))

    # Site coordinates are metres with y increasing north; SVG y increases down,
    # so every y is flipped once here rather than at each use.
    def fy(y, d=0.0):
        return pad + head + (D - y - d)

    g = [f'<g>']
    g.append(_r(pad, pad + head, W, D, IN["site"], "#1e2b22", 1.0))
    for grove in campus.groves:
        g.append(_r(pad + grove.x, fy(grove.y, grove.d), grove.w, grove.d,
                    IN["grass"], None, 0, 2, 0.95))
    for lake in campus.lakes:
        g.append(f'<ellipse cx="{pad + lake.cx:.2f}" cy="{fy(lake.cy):.2f}" '
                 f'rx="{lake.rx:.2f}" ry="{lake.ry:.2f}" fill="{IN["water"]}" '
                 f'stroke="{IN["water_edge"]}" stroke-width="1.2"/>')
    for road in planned.roads:
        g.append(_r(pad + road.rect.x, fy(road.rect.y, road.rect.d),
                    road.rect.w, road.rect.d, IN["road"], None, 0, 1))
    # Yard extents first, so the plant inside them reads as contents rather
    # than as marks floating on bare ground.
    for yard in campus.yards:
        col = IN["admin"] if yard.kind in ("admin", "parking") else IN["yard"]
        g.append(_r(pad + yard.x, fy(yard.y, yard.d), yard.w, yard.d,
                    col, IN["yard_edge"], 0.7, 2))
        g.append(_t(pad + yard.x + yard.w / 2, fy(yard.y, yard.d) - 5,
                    yard.label, 8, IN["muted"]))

    for item in planned.plant:
        col = IN["plant_e"] if item.item.category == "electrical" else IN["plant_m"]
        g.append(_r(pad + item.x - item.item.width_m / 2,
                    fy(item.y + item.item.depth_m / 2),
                    item.item.width_m, item.item.depth_m, col, None, 0, 0.6, 0.9))
    for b in planned.buildings:
        for wing in b.wings:
            g.append(_r(pad + wing.rect.x, fy(wing.rect.y, wing.rect.d),
                        wing.rect.w, wing.rect.d, IN["build"], IN["build_edge"], 1.1, 1.5))
        for room in b.rooms:
            g.append(_r(pad + room.rect.x, fy(room.rect.y, room.rect.d),
                        room.rect.w, room.rect.d, IN["room"], IN["room_edge"], 0.4))
        for hall in b.halls:
            g.append(_r(pad + hall.rect.x, fy(hall.rect.y, hall.rect.d),
                        hall.rect.w, hall.rect.d, IN["hall"], IN["hall_edge"], 0.9))
            if not hall.detailed:
                g.append(_t(pad + hall.rect.cx, fy(hall.rect.cy) + 3,
                            hall.name.replace("DataHall", "DH"), 7, IN["muted"]))
        for hall in b.halls:
            for rack in hall.racks:
                rt = rack.rack_type
                col = IN["rack_hot"] if rack.emulated else IN["rack"]
                g.append(_r(pad + rack.x - rt.width_m / 2, fy(rack.y + rt.depth_m / 2),
                            rt.width_m, rt.depth_m, col, None, 0))
        g.append(_t(pad + b.bounds.cx, fy(b.bounds.y1) - 6, b.spec.label,
                    12, IN["text"], "middle", "600"))
    g.append("</g>")
    out.extend(g)

    for road in planned.roads:
        if road.kind == "spine":
            g.insert(len(g) - 1, _t(pad + road.rect.cx + 12, fy(road.rect.cy),
                                    "service spine", 8, IN["muted"], "start"))

    keys = [("Data hall", IN["hall"]), ("Support room", IN["room"]),
            ("Electrical plant", IN["plant_e"]), ("Mechanical plant", IN["plant_m"]),
            ("Rack", IN["rack"]), ("Rack emulated by Cnuas", IN["rack_hot"]),
            ("Retention pond", IN["water"]), ("Planting", IN["grass"])]
    x = pad
    y = pad + head + D + 19
    for label, col in keys:
        out.append(_r(x, y - 8, 10, 10, col, "#2b3644", 0.6, 1.5))
        out.append(_t(x + 15, y, label, 9.5, IN["muted"], "start"))
        x += 15 + len(label) * 5.6 + 22
    out.append("</svg>")
    return "\n".join(out)


def hall_plan(planned: plan.PlannedCampus) -> str:
    """The one hall that is emitted rack by rack."""
    hall = next(h for h in planned.halls if h.detailed)
    pad, head = 26.0, 74.0
    r = hall.rect
    # Scale so the drawing lands near 900 units wide, which keeps the heading
    # in proportion whatever hall size the spec asks for.
    sc = 900.0 / r.w
    W, D = r.w * sc, r.d * sc
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W + 2 * pad:.0f} '
           f'{D + 2 * pad + head:.0f}" width="{W + 2 * pad:.0f}" role="img" '
           f'aria-label="Rack plan of data hall {hall.name}">']
    out.append(_r(0, 0, W + 2 * pad, D + 2 * pad + head, IN["bg"]))
    out.append(_t(pad, 28, f"{hall.building} {hall.name}, emitted rack by rack",
                  17, IN["text"], "start", "600"))
    out.append(_t(pad, 46, f"{len(hall.racks)} racks in hot and cold aisle containment, "
                           f"{r.w:.0f} by {r.d:.0f} metres. The two orange racks are the "
                           f"ORv3 racks Cnuas actually emulates.",
                  12, IN["muted"], "start"))
    out.append(_t(pad, 62, "The floor is deliberately not full. An AI hall runs out of power "
                           "and cooling long before it runs out of floor.",
                  12, IN["muted"], "start"))

    def fx(x):
        return pad + (x - r.x) * sc

    def fy(y, d=0.0):
        return pad + head + (r.d - (y - r.y) - d) * sc

    out.append(_r(pad, pad + head, W, D, IN["build"], IN["hall_edge"], 1.2))
    for a in hall.cold_aisles:
        out.append(_r(fx(a.x), fy(a.y, a.d), a.w * sc, a.d * sc, IN["aisle_cold"], None, 0, 0, 0.85))
    for a in hall.hot_aisles:
        out.append(_r(fx(a.x), fy(a.y, a.d), a.w * sc, a.d * sc, IN["aisle_hot"], None, 0, 0, 0.85))
    for cdu in hall.cdus:
        out.append(_r(fx(cdu.x - cdu.item.width_m / 2), fy(cdu.y + cdu.item.depth_m / 2),
                      cdu.item.width_m * sc, cdu.item.depth_m * sc, IN["plant_m"],
                      "#2c5c58", 0.5, 1))
    for rack in hall.racks:
        rt = rack.rack_type
        col = IN["rack_hot"] if rack.emulated else IN["rack"]
        out.append(_r(fx(rack.x - rt.width_m / 2), fy(rack.y + rt.depth_m / 2),
                      rt.width_m * sc, rt.depth_m * sc, col,
                      "#e8bda9" if rack.emulated else None,
                      0.8 if rack.emulated else 0, 0.6))
    keys = [("Rack", IN["rack"]), ("Rack emulated by Cnuas", IN["rack_hot"]),
            ("Cold aisle", IN["aisle_cold"]), ("Hot aisle", IN["aisle_hot"]),
            ("Coolant distribution unit", IN["plant_m"])]
    x = pad
    y = pad + head + D + 19
    for label, col in keys:
        out.append(_r(x, y - 8, 10, 10, col, "#2b3644", 0.6, 1.5))
        out.append(_t(x + 15, y, label, 9.5, IN["muted"], "start"))
        x += 15 + len(label) * 5.6 + 22
    out.append("</svg>")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True,
                    help="directory to write the SVG figures into")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    campus = spec.default_campus()
    planned = plan.plan_campus(campus)

    site = args.out / "cnuas-campus-plan.svg"
    site.write_text(site_plan(campus, planned), encoding="utf-8")
    hall = args.out / "cnuas-datahall-plan.svg"
    hall.write_text(hall_plan(planned), encoding="utf-8")

    print(f"wrote {site} and {hall}")
    print(f"  {campus.rack_count:,} racks, {campus.hall_count} halls, "
          f"{len(planned.plant)} pieces of plant, {len(planned.roads)} road segments")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
