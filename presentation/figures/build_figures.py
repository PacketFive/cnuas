#!/usr/bin/env python3
"""Draw the explanatory figures used by the Cnuas introduction deck.

The figures are written as SVG so they stay text, reviewable in a diff, and
free of any third party artwork. The deck build converts them to PDF.

    python presentation/figures/build_figures.py
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent

BG = "#0d1117"
INK = "#d8e2ec"
DIM = "#7d8b99"
LINE = "#243040"
PANEL = "#111823"
ACCENT = "#4fb3d9"
WARM = "#e0a45e"
HOT = "#d96a5b"
GOOD = "#5fbf8f"
VIOLET = "#9b8cd9"
FONT = "Inter,Helvetica,Arial,sans-serif"


class Svg:
    def __init__(self, w: int, h: int, title: str, sub: str = "") -> None:
        self.w, self.h = w, h
        self.parts: list[str] = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
            f'width="{w}" role="img" aria-label="{title}">',
            f'<rect x="0" y="0" width="{w}" height="{h}" fill="{BG}"/>',
        ]
        if title:
            self.text(28, 34, title, 20, INK, weight="600")
        if sub:
            self.text(28, 56, sub, 12, DIM)

    def text(self, x, y, s, size=12, fill=INK, anchor="start", weight="normal",
             family=FONT, style="normal"):
        s = (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        self.parts.append(
            f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" '
            f'fill="{fill}" text-anchor="{anchor}" font-weight="{weight}" '
            f'font-style="{style}">{s}</text>')

    def box(self, x, y, w, h, fill=PANEL, stroke=LINE, sw=1.2, rx=4, opacity=1.0):
        self.parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{sw}" rx="{rx}" opacity="{opacity}"/>')

    def line(self, x1, y1, x2, y2, stroke=LINE, sw=1.2, dash=""):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" '
            f'stroke-width="{sw}"{d}/>')

    def path(self, d, stroke=LINE, sw=1.2, fill="none", dash=""):
        da = f' stroke-dasharray="{dash}"' if dash else ""
        self.parts.append(
            f'<path d="{d}" stroke="{stroke}" stroke-width="{sw}" fill="{fill}"{da}/>')

    def circle(self, cx, cy, r, fill=ACCENT, stroke="none", sw=1.0):
        self.parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{sw}"/>')

    def arrow(self, x1, y1, x2, y2, stroke=ACCENT, sw=1.6):
        self.line(x1, y1, x2, y2, stroke, sw)
        import math
        a = math.atan2(y2 - y1, x2 - x1)
        for s in (2.6, -2.6):
            self.line(x2, y2, x2 - 9 * math.cos(a - s / 8 * 0.9 * 3.1),
                      y2 - 9 * math.sin(a - s / 8 * 0.9 * 3.1), stroke, sw)

    def chip(self, x, y, w, h, label, fill=PANEL, stroke=LINE, tone=INK, size=11):
        self.box(x, y, w, h, fill, stroke)
        self.text(x + w / 2, y + h / 2 + size * 0.36, label, size, tone, "middle")

    def save(self, name: str) -> Path:
        self.parts.append("</svg>")
        p = HERE / name
        p.write_text("\n".join(self.parts) + "\n", encoding="utf-8")
        print(f"wrote {p.relative_to(HERE.parent.parent)}")
        return p


def arrowhead(s: Svg, x, y, direction="right", colour=ACCENT, size=7):
    if direction == "right":
        d = f"M {x} {y} L {x - size} {y - size * 0.6} L {x - size} {y + size * 0.6} Z"
    elif direction == "down":
        d = f"M {x} {y} L {x - size * 0.6} {y - size} L {x + size * 0.6} {y - size} Z"
    else:
        d = f"M {x} {y} L {x + size} {y - size * 0.6} L {x + size} {y + size * 0.6} Z"
    s.parts.append(f'<path d="{d}" fill="{colour}"/>')


# --------------------------------------------------------------------------
# 1. What a hyperscale site is made of
# --------------------------------------------------------------------------

def anatomy() -> None:
    s = Svg(1160, 640, "Anatomy of a hyperscale site",
            "The same site drawn at four scales, and the spaces that are not white space")

    # Scale ladder
    steps = [
        ("Campus", "several buildings, a substation,\nwater and a generator yard", ACCENT),
        ("Building", "office and gray space at the front,\ndata halls behind", GOOD),
        ("Data hall", "rows of racks, contained aisles,\none power and cooling domain", WARM),
        ("Rack", "compute, fabric, power,\nand a management controller", HOT),
    ]
    x = 40
    for i, (name, note, col) in enumerate(steps):
        w = 236
        s.box(x, 92, w, 150, PANEL, col, 1.4)
        s.text(x + 14, 118, name, 15, col, weight="600")
        for j, ln in enumerate(note.split("\n")):
            s.text(x + 14, 142 + j * 16, ln, 11, DIM)
        # inner glyph
        gy = 196
        if i == 0:
            for k in range(3):
                s.box(x + 16 + k * 40, gy, 30, 30, "#16241a", "#2c4a36")
            s.parts.append(f'<ellipse cx="{x + 168}" cy="{gy + 15}" rx="26" ry="13" '
                           f'fill="#123040" stroke="#1d4c63"/>')
        elif i == 1:
            s.box(x + 16, gy, 60, 30, "#1a2230", LINE)
            for k in range(4):
                s.box(x + 82 + k * 34, gy, 28, 30, "#152033", "#2a3a52")
        elif i == 2:
            for k in range(9):
                s.box(x + 16 + k * 24, gy, 16, 30, "#1c2740", "#2f4666")
        else:
            s.box(x + 96, gy - 4, 44, 38, "#1b1f2a", LINE)
            for k in range(5):
                s.line(x + 100, gy + k * 8, x + 136, gy + k * 8, "#33455f", 2)
        if i < 3:
            arrowhead(s, x + w + 18, 167, "right", col)
            s.line(x + w + 4, 167, x + w + 12, 167, col, 1.6)
        x += w + 36

    # The spaces
    s.text(40, 300, "The spaces inside the fence", 15, INK, weight="600")
    s.text(40, 320, "White space earns the money. Everything else exists so that it can.",
           11, DIM)

    rooms = [
        ("Data hall", "White space. Rows of racks in hot and cold aisles.", GOOD),
        ("Electrical room", "Switchgear, transformers and distribution for one hall.", WARM),
        ("Battery or UPS room", "Carries the load between a utility loss and the generators.", WARM),
        ("Generator yard", "Standby sets, sized to the whole IT load and its cooling.", WARM),
        ("Chiller plant", "Rejects the heat. Every watt in becomes a watt to remove.", ACCENT),
        ("Meet me room", "Where carriers land and cross connect. The site's front door.", VIOLET),
        ("Entrance room", "Carrier fibre entry, separated for physical diversity.", VIOLET),
        ("Telecommunications room", "Distribution to halls. Structured cabling terminates here.", VIOLET),
        ("Gray space", "Everything mechanical and electrical. Not white space.", DIM),
        ("Offices and NOC", "The people, the security desk and the operations floor.", DIM),
    ]
    for i, (name, note, col) in enumerate(rooms):
        cx = 40 + (i % 2) * 560
        cy = 344 + (i // 2) * 56
        s.box(cx, cy, 540, 46, PANEL, LINE)
        s.box(cx, cy, 5, 46, col, col, 0, 2)
        s.text(cx + 16, cy + 20, name, 12, INK, weight="600")
        s.text(cx + 16, cy + 36, note, 10.5, DIM)

    s.save("hyperscale-anatomy.svg")


# --------------------------------------------------------------------------
# 2. Power from the utility to the chip
# --------------------------------------------------------------------------

def power_chain() -> None:
    s = Svg(1160, 616, "How power reaches a chip",
            "Seven transformations between the transmission line and a processor core")

    stages = [
        ("Utility substation", "transmission tapped to\nmedium voltage"),
        ("Medium voltage ring", "distributed around\nthe site"),
        ("Transformer", "stepped down to\nlow voltage"),
        ("Switchgear and UPS", "utility, generator and\nbattery decided here"),
        ("Busway or RPP", "runs above the rows,\ntapped per rack"),
        ("Rack bus bar", "a single DC bar down\nthe back of the rack"),
        ("Sled", "point of load conversion\nnext to the silicon"),
    ]
    y = 108
    x = 40
    w = 142
    for i, (name, note) in enumerate(stages):
        col = WARM if i < 4 else (ACCENT if i < 6 else GOOD)
        s.box(x, y, w, 118, PANEL, col, 1.4)
        s.text(x + w / 2, y + 26, name.split()[0], 12.5, col, "middle", "600")
        rest = " ".join(name.split()[1:])
        if rest:
            s.text(x + w / 2, y + 42, rest, 12.5, col, "middle", "600")
        for j, ln in enumerate(note.split("\n")):
            s.text(x + w / 2, y + 68 + j * 15, ln, 10, DIM, "middle")
        if i < len(stages) - 1:
            s.line(x + w, y + 59, x + w + 12, y + 59, col, 1.8)
            arrowhead(s, x + w + 20, y + 59, "right", col)
        x += w + 20

    # The rack detail
    s.text(40, 288, "Inside the rack", 15, INK, weight="600")
    s.text(40, 308, "The bus bar is the whole distribution system. Nothing is cabled to a sled.",
           11, DIM)

    bx, by = 60, 344
    s.box(bx, by, 300, 246, "#131a24", LINE)
    s.text(bx + 150, by - 8, "Open Rack v3, rear", 11, DIM, "middle")
    # bus bar
    s.box(bx + 258, by + 16, 22, 218, "#3a2c18", WARM, 1.4)
    s.text(bx + 269, by + 250, "bus bar", 10, WARM, "middle")
    # power shelf
    s.box(bx + 16, by + 168, 232, 66, "#1d2430", WARM, 1.4)
    s.text(bx + 24, by + 188, "Power shelf", 11.5, WARM, weight="600")
    for k in range(6):
        s.chip(bx + 24 + k * 37, by + 196, 32, 14, "PSU", "#241d13", WARM, WARM, 8.5)
        s.chip(bx + 24 + k * 37, by + 214, 32, 14, "BBU", "#132419", GOOD, GOOD, 8.5)
    # sleds
    for k in range(4):
        sy = by + 24 + k * 34
        s.box(bx + 16, sy, 232, 26, "#161d29", LINE)
        s.text(bx + 26, sy + 17, f"Sled {k}", 10.5, INK)
        s.text(bx + 84, sy + 17, "microservers, accelerators, NIC", 9.5, DIM)
        s.line(bx + 248, sy + 13, bx + 258, sy + 13, WARM, 2)
    s.line(bx + 248, by + 200, bx + 258, by + 200, WARM, 2.4)

    # notes
    nx = 400
    notes = [
        ("The bar carries direct current", WARM,
         "One conversion from alternating current happens in the shelf, once for the\n"
         "whole rack, instead of once inside every server."),
        ("The shelf is redundant", GOOD,
         "Supplies share the load, and the rack keeps running with one of them gone.\n"
         "The controller sees which one left."),
        ("The batteries sit on the same bar", GOOD,
         "A battery unit in the shelf carries the rack through a utility loss until the\n"
         "generators take over, or until the load is shed in an orderly way."),
        ("Nothing is plugged in", ACCENT,
         "A sled makes contact with the bar when it is pushed home. There is no power\n"
         "cable per server to route, dress, or pull out by mistake."),
        ("This is what Cnuas emulates", VIOLET,
         "Firmware, protocol and behaviour, so software that manages this rack can be\n"
         "written and tested without owning one."),
    ]
    for i, (h, col, body) in enumerate(notes):
        ny = 330 + i * 52
        s.box(nx, ny, 700, 44, PANEL, LINE)
        s.box(nx, ny, 5, 44, col, col, 0, 2)
        s.text(nx + 16, ny + 18, h, 12, col, weight="600")
        for j, ln in enumerate(body.split("\n")):
            s.text(nx + 16, ny + 32 + j * 12, ln, 9.5, DIM)

    s.save("power-chain.svg")


# --------------------------------------------------------------------------
# 3. What manages the rack
# --------------------------------------------------------------------------

def management() -> None:
    s = Svg(1160, 600, "What manages a rack",
            "Two management domains, three transports, one operator interface")

    # operator
    s.box(40, 96, 220, 92, PANEL, VIOLET, 1.4)
    s.text(150, 122, "Fleet management", 13, VIOLET, "middle", "600")
    s.text(150, 142, "inventory, power, health,", 10, DIM, "middle")
    s.text(150, 156, "firmware, telemetry", 10, DIM, "middle")
    s.text(150, 178, "Redfish over HTTPS", 10, VIOLET, "middle")

    # RMC
    s.box(340, 96, 240, 92, PANEL, ACCENT, 1.4)
    s.text(460, 122, "Rack management controller", 12.5, ACCENT, "middle", "600")
    s.text(460, 142, "owns the power domain", 10, DIM, "middle")
    s.text(460, 156, "polls the shelf, publishes sensors", 10, DIM, "middle")
    s.text(460, 178, "OpenBMC on a service processor", 10, ACCENT, "middle")

    # sled BMC
    s.box(660, 96, 240, 92, PANEL, GOOD, 1.4)
    s.text(780, 122, "Sled management controller", 12.5, GOOD, "middle", "600")
    s.text(780, 142, "owns one blade", 10, DIM, "middle")
    s.text(780, 156, "power, reset, console, sensors", 10, DIM, "middle")
    s.text(780, 178, "OpenBMC on a service processor", 10, GOOD, "middle")

    # host
    s.box(960, 96, 160, 92, PANEL, LINE, 1.4)
    s.text(1040, 122, "Microserver", 12.5, INK, "middle", "600")
    s.text(1040, 142, "the machine that", 10, DIM, "middle")
    s.text(1040, 156, "does the work", 10, DIM, "middle")

    s.line(260, 142, 328, 142, VIOLET, 1.6); arrowhead(s, 336, 142, "right", VIOLET)
    s.line(580, 142, 648, 142, VIOLET, 1.6); arrowhead(s, 656, 142, "right", VIOLET)
    s.line(900, 142, 948, 142, GOOD, 1.6); arrowhead(s, 956, 142, "right", GOOD)
    s.text(904, 132, "GPIO, serial, PECI", 9, DIM)

    # RS-485 segment
    s.text(40, 246, "The power domain, on a multi drop RS-485 segment", 14, INK, weight="600")
    s.text(40, 266, "One pair of wires, one controller, many units, each answering at its own address.",
           11, DIM)

    bus_y = 392
    s.line(120, bus_y, 1080, bus_y, WARM, 3)
    s.text(600, bus_y - 12, "RS-485, Modbus remote terminal unit", 10.5, WARM, "middle")

    s.box(40, bus_y - 38, 76, 76, PANEL, ACCENT, 1.4)
    s.text(78, bus_y - 12, "RMC", 12, ACCENT, "middle", "600")
    s.text(78, bus_y + 6, "master", 9.5, DIM, "middle")
    s.text(78, bus_y + 22, "polls", 9.5, DIM, "middle")
    s.line(116, bus_y, 120, bus_y, WARM, 3)

    units = [(f"PSU {i}", f"0xc{i}", WARM) for i in range(6)] + \
            [(f"BBU {i}", f"0x4{i}", GOOD) for i in range(6)]
    for i, (name, addr, col) in enumerate(units):
        ux = 150 + i * 78
        uy = bus_y + 40 if i % 2 else bus_y - 96
        s.line(ux + 30, bus_y, ux + 30, uy + (0 if i % 2 else 56), col, 1.4)
        s.box(ux, uy, 60, 56, PANEL, col, 1.4)
        s.text(ux + 30, uy + 24, name, 11, col, "middle", "600")
        s.text(ux + 30, uy + 42, addr, 10, DIM, "middle")

    s.text(40, 544, "Every unit answers only when it is addressed, so one pair of wires "
                    "reaches the whole shelf.", 11, DIM)
    s.text(40, 566, "This is the interface a rack management stack has to speak, and it is "
                    "the interface Cnuas implements.", 11, DIM)

    s.save("rack-management.svg")


# --------------------------------------------------------------------------
# 4. Cnuas beside the physical rack
# --------------------------------------------------------------------------

def mapping(rows: list[tuple[str, str, str]]) -> None:
    s = Svg(1160, 574, "The same rack, twice",
            "Every physical element has an emulated counterpart that speaks the same interface")

    s.box(40, 92, 520, 40, "#161d29", LINE)
    s.text(300, 118, "Open Rack v3, in a data hall", 14, WARM, "middle", "600")
    s.box(600, 92, 520, 40, "#161d29", LINE)
    s.text(860, 118, "Cnuas, on one machine", 14, ACCENT, "middle", "600")

    y = 146
    for phys, cnuas, note in rows:
        s.box(40, y, 520, 46, PANEL, LINE)
        s.text(56, y + 21, phys, 11.5, INK, weight="600")
        s.text(56, y + 37, note, 9.5, DIM)
        s.box(600, y, 520, 46, PANEL, LINE)
        s.text(616, y + 21, cnuas, 11.5, ACCENT, weight="600")
        s.line(566, y + 23, 588, y + 23, VIOLET, 1.4)
        arrowhead(s, 596, y + 23, "right", VIOLET)
        y += 52

    s.save("rack-mapping.svg")




# --------------------------------------------------------------------------
# 5. What runs on one machine
# --------------------------------------------------------------------------

def stack() -> None:
    s = Svg(1160, 640, "What is running on the machine",
            "Host daemons carry the fabric and the power domain, guests carry the "
            "workload, firmware carries the management plane")

    s.box(30, 84, 1100, 42, "#161d29", LINE)
    s.text(580, 111, "One workstation, server or laptop", 13, INK, "middle", "600")

    # Guests
    s.box(30, 140, 700, 176, PANEL, GOOD, 1.4)
    s.text(46, 164, "Guest machines, one per sled", 12.5, GOOD, weight="600")
    for i in range(4):
        gx = 46 + i * 168
        s.box(gx, 178, 156, 124, "#131c26", LINE)
        s.text(gx + 78, 198, f"Sled {i}", 11.5, INK, "middle", "600")
        for j, (name, col) in enumerate([
                ("application", ACCENT), ("libibverbs", ACCENT),
                ("verbs provider", VIOLET), ("cnuas_ib, cnuas_net", VIOLET),
                ("cnuasgpu driver", WARM), ("CnuasNIC, CnuasGPU", WARM)]):
            s.text(gx + 78, 218 + j * 14, name, 9.5, col if j > 1 else DIM, "middle")

    # Firmware
    s.box(750, 140, 380, 176, PANEL, VIOLET, 1.4)
    s.text(766, 164, "Firmware, on emulated processors", 12.5, VIOLET, weight="600")
    fw = [("OpenBMC, rack controller", "reads the shelf, serves Redfish"),
          ("OpenBMC, sled controller", "power, reset and console for a blade"),
          ("ORv3 supply firmware", "six units answering Modbus"),
          ("ORv3 battery firmware", "six units, charge and discharge")]
    for i, (a, b) in enumerate(fw):
        s.box(766, 178 + i * 33, 348, 28, "#131c26", LINE)
        s.text(778, 190 + i * 33, a, 10.5, INK, weight="600")
        s.text(778, 201 + i * 33, b, 9, DIM)

    # Host daemons
    s.box(30, 332, 1100, 128, PANEL, ACCENT, 1.4)
    s.text(46, 356, "Host daemons", 12.5, ACCENT, weight="600")
    daemons = [
        ("cnuas-vswitchd", "top of rack switch,\nRoCE and InfiniBand"),
        ("cnuasgpu-link-switchd", "accelerator peer\nfabric"),
        ("orv3_shelfd", "the RS-485 segment\nand its units"),
        ("cnuas-api", "REST surface over\nevery component"),
        ("rackui", "the live rack view\nand the calculators"),
        ("Soft-GPU", "the accelerator, as a\nhost process"),
    ]
    for i, (name, note) in enumerate(daemons):
        dx = 46 + i * 180
        s.box(dx, 370, 168, 74, "#131c26", LINE)
        s.text(dx + 84, 390, name, 10.5, ACCENT, "middle", "600")
        for j, ln in enumerate(note.split("\n")):
            s.text(dx + 84, 406 + j * 13, ln, 9, DIM, "middle")

    # Control
    s.box(30, 476, 545, 66, PANEL, LINE)
    s.text(46, 500, "cnuas", 12.5, INK, weight="600")
    s.text(96, 500, "one command surface over the fabric, the accelerators,", 10.5, DIM)
    s.text(46, 520, "the guests, the power shelf and the facility model", 10.5, DIM)

    s.box(585, 476, 545, 66, PANEL, LINE)
    s.text(601, 500, "cnuas-facility", 12.5, INK, weight="600")
    s.text(700, 500, "turns what the rack is doing into what a site", 10.5, DIM)
    s.text(601, 520, "would draw, and writes it as an OpenUSD stage", 10.5, DIM)

    s.text(30, 578, "Nothing here needs an accelerator, an RDMA adapter, a managed "
                    "switch or a service processor to be present.", 11, DIM)
    s.text(30, 600, "The interfaces above the line are the ones real software already "
                    "uses, which is what makes work done here transfer.", 11, DIM)

    s.save("cnuas-stack.svg")


# --------------------------------------------------------------------------
# 6. End to end
# --------------------------------------------------------------------------

def end_to_end() -> None:
    s = Svg(1160, 600, "End to end, in one loop",
            "A line of application code becomes a number on a grid connection, "
            "and every step between is observable")

    steps = [
        ("Write", "an ordinary libibverbs or\naccelerator program", ACCENT),
        ("Run", "on a sled, against the\nfabric and the accelerator", ACCENT),
        ("Watch", "the switch, the queues and\nthe accelerator move", VIOLET),
        ("Draw", "the sleds pull current from\nthe shelf over the bus bar", WARM),
        ("Measure", "the controller reads the shelf\nand publishes it", WARM),
        ("Project", "the facility model scales it\nto a site", GOOD),
        ("Decide", "grid connection, plant,\nefficiency, cost", GOOD),
    ]
    cx, cy, r = 580, 330, 208
    import math
    n = len(steps)
    for i, (name, note, col) in enumerate(steps):
        a = -math.pi / 2 + i * 2 * math.pi / n
        x = cx + r * math.cos(a) * 2.05
        y = cy + r * math.sin(a) * 0.86
        s.box(x - 96, y - 34, 192, 68, PANEL, col, 1.4)
        s.text(x, y - 12, name, 12.5, col, "middle", "600")
        for j, ln in enumerate(note.split("\n")):
            s.text(x, y + 4 + j * 13, ln, 9, DIM, "middle")
        a2 = -math.pi / 2 + (i + 1) * 2 * math.pi / n
        x2 = cx + r * math.cos(a2) * 2.05
        y2 = cy + r * math.sin(a2) * 0.86
        dx, dy = x2 - x, y2 - y
        d = math.hypot(dx, dy)
        ax, ay = x + dx / d * 104, y + dy / d * 44
        bx, by = x2 - dx / d * 116, y2 - dy / d * 50
        s.line(ax, ay, bx, by, "#2c3a4e", 1.6)
        mx, my = (ax + bx) / 2, (ay + by) / 2
        ang = math.degrees(math.atan2(by - ay, bx - ax))
        s.parts.append(
            f'<path d="M 0 0 L -9 -5 L -9 5 Z" fill="#41556e" '
            f'transform="translate({mx:.1f},{my:.1f}) rotate({ang:.1f})"/>')

    s.box(cx - 190, cy - 46, 380, 92, "#131c26", LINE)
    s.text(cx, cy - 18, "One machine", 15, INK, "middle", "600")
    s.text(cx, cy + 4, "No accelerator, no adapter, no switch,", 11, DIM, "middle")
    s.text(cx, cy + 22, "no service processor and no building", 11, DIM, "middle")

    s.save("end-to-end.svg")


def main() -> None:
    anatomy()
    power_chain()
    management()
    mapping([
        ("Top of rack switch", "CnuasSwitch, a virtual switch daemon",
         "RoCE and InfiniBand for the compute fabric"),
        ("Accelerator peer fabric", "CnuasLink, a peer fabric daemon",
         "The private mesh between accelerators"),
        ("Accelerator", "CnuasGPU, an emulated device and a Soft-GPU",
         "The part of the rack the workload actually runs on"),
        ("Network adapter", "CnuasNIC, with a kernel driver and a verbs provider",
         "What an application opens when it asks for a device"),
        ("Server sled", "A guest machine, with its own devices",
         "A blade carrying processors, memory and adapters"),
        ("Power shelf and batteries", "Emulated firmware on the same protocol",
         "Six supplies and six battery units on a shared bar"),
        ("Management controller", "OpenBMC, unmodified, on an emulated processor",
         "The firmware that owns power, health and console"),
        ("The building", "A campus twin in OpenUSD",
         "Halls, rooms, plant, and the grid connection they need"),
    ])
    stack()
    end_to_end()


if __name__ == "__main__":
    main()
