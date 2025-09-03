#!/usr/bin/env python3
"""Render the Cnuas product roadmap as an SVG, a PDF and a JSON summary.

The roadmap is drawn once, in this script, and the three outputs come from that
single drawing:

    docs/assets/roadmap/cnuas-project-plan.svg   the graphic the page embeds
    docs/assets/roadmap/cnuas-project-plan.pdf   the download
    docs/assets/roadmap/cnuas-project-plan.json  timestamp and counts

The page applies pan and zoom to the SVG rather than drawing its own chart, so
the download and the thing on screen cannot drift apart.

Task status comes from the GitHub Projects board when ``gh`` can reach it, and
from ``scripts/roadmap/roadmap.csv`` otherwise. The CSV is the checked-in source
of truth that seeds the board, so the fallback is the same data, and a
documentation build never requires network access.

Usage:
    python scripts/roadmap/export_project_plan.py [--offline] [--owner PacketFive]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CSV_PATH = REPO_ROOT / "scripts" / "roadmap" / "roadmap.csv"
OUT_DIR = REPO_ROOT / "docs" / "assets" / "roadmap"
STEM = "cnuas-project-plan"

PROJECT_NUMBER = 7
PROJECT_URL = "https://github.com/orgs/PacketFive/projects/7"

# Board Status option -> the status vocabulary the roadmap page uses.
BOARD_STATUS = {
    "Done": "Available",
    "In Progress": "In Progress",
    "Todo": "Planned",
}

STATUS_ORDER = ["Available", "In Progress", "Planned", "Blocked"]
STATUS_COLOUR = {
    "Available": "#2ea043",
    "In Progress": "#d29922",
    "Planned": "#316dca",
    "Blocked": "#cf3b3b",
}

# Layout, in user units. The SVG is drawn at its natural size and the page
# scales it, so these are proportions rather than pixels on anyone's screen.
LANE_LABEL_W = 300
CARD_W = 232
CARD_H = 46
CARD_GAP_X = 12
CARD_GAP_Y = 10
LANE_PAD = 16
LANE_GAP = 14
CARDS_PER_ROW = 5
MARGIN_X = 28
HEADER_H = 108
FOOTER_H = 54

BG = "#0d1117"
LANE_BG = "#161b22"
FG = "#e6edf3"
FG_DIM = "#9da7b3"
RULE = "#30363d"


def load_csv() -> list[dict]:
    """Every task in CSV order. Order is meaningful: it is the reading order of
    the epic tables in docs/Cnuas_Roadmap.md."""
    rows = []
    with CSV_PATH.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if not (row.get("epic") or "").strip():
                continue
            rows.append(
                {
                    "epic": row["epic"].strip(),
                    "task": (row.get("task") or "").strip(),
                    "status": (row.get("status") or "Planned").strip(),
                    "milestone": (row.get("milestone") or "").strip(),
                    "repo": (row.get("repo") or "").strip(),
                }
            )
    return rows


def load_board(owner: str) -> tuple[dict[str, str], dict[str, str]]:
    """Return (task title -> status, task title -> issue url) from the board.

    An unreachable or throttled board yields empty maps, and the caller falls
    back to the CSV rather than reporting a board state that was never read.
    """
    if not shutil.which("gh"):
        return {}, {}
    try:
        out = subprocess.run(
            [
                "gh", "project", "item-list", str(PROJECT_NUMBER),
                "--owner", owner, "--format", "json", "--limit", "1000",
            ],
            capture_output=True, text=True, timeout=120, check=True,
        ).stdout
        items = json.loads(out).get("items", [])
    except (subprocess.SubprocessError, json.JSONDecodeError, OSError) as exc:
        print(f"note: board unreachable ({exc}); using {CSV_PATH.name}", file=sys.stderr)
        return {}, {}

    status, url = {}, {}
    for item in items:
        title = (item.get("title") or "").strip()
        if not title:
            continue
        board = (item.get("status") or "").strip()
        if board in BOARD_STATUS:
            status[title] = BOARD_STATUS[board]
        content = item.get("content") or {}
        if content.get("url"):
            url[title] = content["url"]
    return status, url


def wrap(text: str, width: int, max_lines: int) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if len(candidate) <= width:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
        if len(lines) == max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    if not lines:
        return [text[:width]]
    if len(lines) == max_lines:
        used = len(" ".join(lines))
        if used < len(text):
            lines[-1] = lines[-1][: max(0, width - 1)].rstrip() + "\u2026"
    return lines


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def resolve_status(csv_status: str, board_status: str | None) -> str:
    """The board status wins, except where the board cannot express the CSV one.

    The board offers Todo, In Progress and Done, so Planned and Blocked both
    land in Todo. Taking Todo literally would silently reclassify every blocked
    task as merely planned, so a Todo card over a Blocked row keeps Blocked.
    """
    if not board_status:
        return csv_status
    if board_status == "Planned" and csv_status == "Blocked":
        return "Blocked"
    return board_status


def build_lanes(rows: list[dict], status_map: dict[str, str]) -> list[dict]:
    lanes: dict[str, dict] = {}
    for row in rows:
        lane = lanes.setdefault(row["epic"], {"epic": row["epic"], "tasks": []})
        lane["tasks"].append(
            {**row, "status": resolve_status(row["status"], status_map.get(row["task"]))}
        )
    return list(lanes.values())


def render_svg(lanes: list[dict], generated: str, source: str,
               url_map: dict[str, str]) -> tuple[str, int, int]:
    body: list[str] = []
    width = MARGIN_X * 2 + LANE_LABEL_W + CARDS_PER_ROW * (CARD_W + CARD_GAP_X) - CARD_GAP_X
    y = HEADER_H

    for lane in lanes:
        tasks = lane["tasks"]
        rows_needed = max(1, -(-len(tasks) // CARDS_PER_ROW))
        lane_h = LANE_PAD * 2 + rows_needed * (CARD_H + CARD_GAP_Y) - CARD_GAP_Y

        body.append(
            f'<rect x="{MARGIN_X}" y="{y}" width="{width - MARGIN_X * 2}" '
            f'height="{lane_h}" rx="10" fill="{LANE_BG}" stroke="{RULE}"/>'
        )

        label_x = MARGIN_X + 18
        label_lines = wrap(lane["epic"], 30, 3)
        label_y = y + LANE_PAD + 16
        for line in label_lines:
            body.append(
                f'<text x="{label_x}" y="{label_y}" fill="{FG}" font-size="15" '
                f'font-weight="600">{esc(line)}</text>'
            )
            label_y += 19
        body.append(
            f'<text x="{label_x}" y="{label_y + 4}" fill="{FG_DIM}" font-size="12">'
            f'{len(tasks)} task{"s" if len(tasks) != 1 else ""}</text>'
        )

        for index, task in enumerate(tasks):
            col, row_i = index % CARDS_PER_ROW, index // CARDS_PER_ROW
            cx = MARGIN_X + LANE_LABEL_W + col * (CARD_W + CARD_GAP_X)
            cy = y + LANE_PAD + row_i * (CARD_H + CARD_GAP_Y)
            colour = STATUS_COLOUR.get(task["status"], STATUS_COLOUR["Planned"])

            href = url_map.get(task["task"])
            if href:
                body.append(f'<a href="{esc(href)}" target="_blank">')
            body.append(
                f'<rect x="{cx}" y="{cy}" width="{CARD_W}" height="{CARD_H}" rx="6" '
                f'fill="#0d1117" stroke="{colour}" stroke-width="1.2"/>'
            )
            body.append(
                f'<rect x="{cx}" y="{cy}" width="4" height="{CARD_H}" rx="2" fill="{colour}"/>'
            )
            title = task["task"]
            if task["milestone"]:
                title = f'{title} [{task["milestone"]}]'
            ty = cy + 18
            for line in wrap(title, 33, 2):
                body.append(
                    f'<text x="{cx + 12}" y="{ty}" fill="{FG}" font-size="11.5">'
                    f"{esc(line)}</text>"
                )
                ty += 14
            body.append(
                f'<title>{esc(task["task"])} ({esc(task["status"])})'
                f'{" " + esc(task["repo"]) if task["repo"] else ""}</title>'
            )
            if href:
                body.append("</a>")

        y += lane_h + LANE_GAP

    height = y + FOOTER_H

    head = [
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="{BG}"/>',
        f'<text x="{MARGIN_X}" y="46" fill="{FG}" font-size="26" font-weight="700">'
        "Cnuas Product Roadmap</text>",
        f'<text x="{MARGIN_X}" y="70" fill="{FG_DIM}" font-size="13">'
        f"Last updated {esc(generated)}, from {esc(source)}</text>",
    ]

    legend_x = MARGIN_X
    for status in STATUS_ORDER:
        head.append(
            f'<rect x="{legend_x}" y="{HEADER_H - 26}" width="12" height="12" rx="3" '
            f'fill="{STATUS_COLOUR[status]}"/>'
        )
        head.append(
            f'<text x="{legend_x + 18}" y="{HEADER_H - 16}" fill="{FG_DIM}" '
            f'font-size="12.5">{esc(status)}</text>'
        )
        legend_x += 30 + len(status) * 7

    foot = [
        f'<text x="{MARGIN_X}" y="{height - 22}" fill="{FG_DIM}" font-size="12">'
        f"{esc(PROJECT_URL)}</text>"
    ]

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        f'font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">'
        + "".join(head + body + foot)
        + "</svg>"
    )
    return svg, width, height


def write_pdf(svg_path: Path, pdf_path: Path) -> bool:
    for cmd in (
        ["rsvg-convert", "-f", "pdf", "-o", str(pdf_path), str(svg_path)],
        ["inkscape", str(svg_path), "--export-type=pdf", f"--export-filename={pdf_path}"],
        ["cairosvg", str(svg_path), "-o", str(pdf_path)],
    ):
        if not shutil.which(cmd[0]):
            continue
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=180)
            return pdf_path.exists()
        except (subprocess.SubprocessError, OSError):
            continue
    print("warning: no SVG to PDF converter available, PDF not written", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", default="PacketFive")
    parser.add_argument("--offline", action="store_true",
                        help="skip the board and read scripts/roadmap/roadmap.csv only")
    args = parser.parse_args()

    rows = load_csv()
    status_map, url_map = ({}, {}) if args.offline else load_board(args.owner)
    source = "the GitHub project board" if status_map else "scripts/roadmap/roadmap.csv"

    lanes = build_lanes(rows, status_map)
    generated = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    svg, width, height = render_svg(lanes, generated, source, url_map)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    svg_path = OUT_DIR / f"{STEM}.svg"
    svg_path.write_text(svg, encoding="utf-8")

    pdf_path = OUT_DIR / f"{STEM}.pdf"
    has_pdf = write_pdf(svg_path, pdf_path)

    counts = {status: 0 for status in STATUS_ORDER}
    for lane in lanes:
        for task in lane["tasks"]:
            counts[task["status"]] = counts.get(task["status"], 0) + 1

    (OUT_DIR / f"{STEM}.json").write_text(
        json.dumps(
            {
                "generated": generated,
                "generated_iso": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "source": source,
                "project_url": PROJECT_URL,
                "epics": len(lanes),
                "tasks": sum(len(lane["tasks"]) for lane in lanes),
                "counts": counts,
                "width": width,
                "height": height,
                "pdf": has_pdf,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print(f"wrote {svg_path.relative_to(REPO_ROOT)} ({width}x{height}) from {source}")
    print(f"  {len(lanes)} epics, {sum(len(l['tasks']) for l in lanes)} tasks, {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
