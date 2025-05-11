"""Space planning for the Cnuas campus.

Pure geometry. Nothing here knows about USD, which keeps the hard part, where
things go and how big they are, testable without a renderer.

All rectangles are axis aligned and expressed as an origin corner plus a size,
in metres, in the coordinate frame of whatever contains them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import units


@dataclass(frozen=True)
class Rect:
    """An axis-aligned rectangle: origin corner plus size, in metres."""

    x: float
    y: float
    w: float
    d: float

    @property
    def area(self) -> float:
        return self.w * self.d

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.d / 2.0

    @property
    def x1(self) -> float:
        return self.x + self.w

    @property
    def y1(self) -> float:
        return self.y + self.d

    def inset(self, margin: float) -> "Rect":
        return Rect(self.x + margin, self.y + margin,
                    max(0.0, self.w - 2 * margin), max(0.0, self.d - 2 * margin))

    def translated(self, dx: float, dy: float) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.d)

    def overlaps(self, other: "Rect") -> bool:
        return not (self.x1 <= other.x or other.x1 <= self.x
                    or self.y1 <= other.y or other.y1 <= self.y)


def subdivide(rect: Rect, axis: str, weights: list[float]) -> list[Rect]:
    """Cut ``rect`` into slices along ``axis`` in proportion to ``weights``."""
    if not weights:
        return []
    if axis not in ("x", "y"):
        raise ValueError("axis must be 'x' or 'y'")

    total = float(sum(weights))
    if total <= 0:
        raise ValueError("weights must sum to a positive number")

    out: list[Rect] = []
    cursor = rect.x if axis == "x" else rect.y
    span = rect.w if axis == "x" else rect.d

    for weight in weights:
        length = span * (weight / total)
        if axis == "x":
            out.append(Rect(cursor, rect.y, length, rect.d))
        else:
            out.append(Rect(rect.x, cursor, rect.w, length))
        cursor += length

    return out


# --- Building footprints ---------------------------------------------------
#
# The letter shapes are not decoration. In an H or an E the central spine
# carries the electrical and mechanical plant and the data halls occupy the
# wings, so every busway run and every pipe header is short. The shape is the
# distribution strategy made visible.


@dataclass(frozen=True)
class Wing:
    """One rectangular limb of a building footprint."""

    name: str
    rect: Rect
    role: str
    """``hall`` for a data hall wing, ``spine`` for the plant spine."""
    axis: str = "x"
    """The long axis of the limb, which is the axis rooms are cut along."""


def footprint(
    shape: str,
    *,
    wing_w: float = 150.0,
    wing_d: float = 70.0,
    spine_w: float = 40.0,
    wing_gap: float = 60.0,
) -> list[Wing]:
    """Build the wing list for an ``I``, ``H`` or ``E`` shaped building.

    Wings hold the data halls; the spine holds the electrical, mechanical and
    network plant. The letter is not decoration: putting the plant on a spine
    and the halls on the limbs is what keeps every busway run and every pipe
    header short, so the shape is the distribution strategy made visible.
    """
    shape = shape.upper()

    if shape == "I":
        # A single bar with the plant gallery running along its south face.
        return [
            Wing("HallBar", Rect(0.0, spine_w, wing_w, wing_d), "hall", "x"),
            Wing("Spine", Rect(0.0, 0.0, wing_w, spine_w), "spine", "x"),
        ]

    if shape == "H":
        # Two parallel hall bars joined by a spine across the middle.
        total_d = 2 * wing_d + wing_gap
        return [
            Wing("HallBarSouth", Rect(0.0, 0.0, wing_w, wing_d), "hall", "x"),
            Wing("HallBarNorth", Rect(0.0, wing_d + wing_gap, wing_w, wing_d), "hall", "x"),
            Wing(
                "Spine",
                Rect((wing_w - spine_w) / 2.0, 0.0, spine_w, total_d),
                "spine",
                "y",
            ),
        ]

    if shape == "E":
        # A spine along the west edge with three wings reaching east.
        n = 3
        total_d = n * wing_d + (n - 1) * wing_gap
        wings = [
            Wing(
                f"HallWing{i + 1}",
                Rect(spine_w, i * (wing_d + wing_gap), wing_w, wing_d),
                "hall",
                "x",
            )
            for i in range(n)
        ]
        return wings + [Wing("Spine", Rect(0.0, 0.0, spine_w, total_d), "spine", "y")]

    raise ValueError(f"unsupported building shape: {shape!r}")


def footprint_bounds(wings: list[Wing]) -> Rect:
    """The bounding rectangle of a set of wings."""
    if not wings:
        return Rect(0.0, 0.0, 0.0, 0.0)
    x0 = min(w.rect.x for w in wings)
    y0 = min(w.rect.y for w in wings)
    x1 = max(w.rect.x1 for w in wings)
    y1 = max(w.rect.y1 for w in wings)
    return Rect(x0, y0, x1 - x0, y1 - y0)


# --- Data hall rack layout -------------------------------------------------


@dataclass(frozen=True)
class RackSlot:
    """One rack position inside a data hall, in hall-local metres."""

    row: int
    position: int
    x: float
    y: float
    facing: float
    """Yaw in degrees. Racks in a pair of rows face their shared cold aisle."""


@dataclass
class HallLayout:
    """The computed rack grid of a data hall."""

    slots: list[RackSlot] = field(default_factory=list)
    cold_aisles: list[Rect] = field(default_factory=list)
    hot_aisles: list[Rect] = field(default_factory=list)
    row_rects: list[Rect] = field(default_factory=list)

    @property
    def rack_count(self) -> int:
        return len(self.slots)


def plan_hall(
    hall: Rect,
    *,
    rows: int,
    racks_per_row: int,
    rack_width: float = units.RACK_PITCH_M,
    rack_depth: float = units.ORV3_RACK_DEPTH_M,
    perimeter_m: float = 4.0,
) -> HallLayout:
    """Lay rack rows out in hot-aisle / cold-aisle pairs.

    Rows are generated in pairs. The two rows of a pair stand back to back
    across a hot aisle and present their intakes to the cold aisles on either
    side, which is the arrangement containment is built around.
    """
    if rows < 1 or racks_per_row < 1:
        raise ValueError("a hall needs at least one row of at least one rack")

    layout = HallLayout()
    usable = hall.inset(perimeter_m)

    row_len = racks_per_row * rack_width
    if row_len > usable.w + 1e-6:
        raise ValueError(
            f"{racks_per_row} racks need {row_len:.1f} m but the hall offers {usable.w:.1f} m"
        )

    # A pair is: cold aisle, row, hot aisle, row. The trailing cold aisle of the
    # last pair is shared with the perimeter walkway.
    pair_depth = units.COLD_AISLE_WIDTH_M + 2 * rack_depth + units.HOT_AISLE_WIDTH_M
    pairs = math.ceil(rows / 2)
    needed = pairs * pair_depth + units.COLD_AISLE_WIDTH_M

    if needed > usable.d + 1e-6:
        raise ValueError(
            f"{rows} rows need {needed:.1f} m of depth but the hall offers {usable.d:.1f} m"
        )

    x0 = usable.x + (usable.w - row_len) / 2.0
    cursor = usable.y

    for pair in range(pairs):
        cold = Rect(x0, cursor, row_len, units.COLD_AISLE_WIDTH_M)
        layout.cold_aisles.append(cold)
        cursor += units.COLD_AISLE_WIDTH_M

        for side in range(2):
            row_index = pair * 2 + side
            if row_index >= rows:
                break

            rect = Rect(x0, cursor, row_len, rack_depth)
            layout.row_rects.append(rect)

            # South row faces north into the cold aisle behind it; north row
            # faces south into the next cold aisle.
            facing = 0.0 if side == 0 else 180.0
            for position in range(racks_per_row):
                layout.slots.append(
                    RackSlot(
                        row=row_index,
                        position=position,
                        x=x0 + (position + 0.5) * rack_width,
                        y=rect.cy,
                        facing=facing,
                    )
                )

            cursor += rack_depth
            if side == 0:
                hot = Rect(x0, cursor, row_len, units.HOT_AISLE_WIDTH_M)
                layout.hot_aisles.append(hot)
                cursor += units.HOT_AISLE_WIDTH_M

    layout.cold_aisles.append(Rect(x0, cursor, row_len, units.COLD_AISLE_WIDTH_M))
    return layout
