"""The sample project's floor plan: a synthetic layered PDF drawn at 1:100 (invented values).

11 790 x 8 920 mm: three rooms above a 1 800 mm corridor and three below; 230 mm external and
corridor walls, 115 mm partitions; doors and windows on their own layers, tagged, with a door
and window schedule and a title block. One PDF point is 25.4 / 72 * 100 = 35.2778 mm real.
Drawn the same way every time (no dates, no random ids), so every sample reads alike.
"""

from __future__ import annotations

import itertools

import pymupdf
from shapely import box, unary_union

MM_PER_PT = 25.4 / 72 * 100
#: Page position (points) of the plan's origin.
ORIGIN = (150.0, 260.0)

WALLS = [  # x0, y0, x1, y1 (mm)
    (0, 0, 11790, 230),  # top external
    (0, 8690, 11790, 8920),  # bottom external
    (0, 0, 230, 8920),  # left external
    (11560, 0, 11790, 8920),  # right external
    (0, 3430, 11790, 3660),  # corridor, top side
    (0, 5460, 11790, 5690),  # corridor, bottom side
    (3830, 230, 3945, 3430),  # partitions above
    (7545, 230, 7660, 3430),
    (2030, 5690, 2145, 8690),  # partitions below
    (5745, 5690, 5860, 8690),
]
#: tag, gap rectangle (mm), where its tag is written (mm).
OPENINGS = [
    ("D2", (1000, 3430, 1900, 3660), (1450, 2930)),
    ("D2", (4800, 3430, 5700, 3660), (5250, 2930)),
    ("D1", (8500, 3430, 9500, 3660), (9000, 2930)),
    ("D3", (800, 5460, 1550, 5690), (1175, 6190)),
    ("D2", (3000, 5460, 3900, 5690), (3450, 6190)),
    ("D1", (7000, 5460, 8000, 5690), (7500, 6190)),
    ("D1", (0, 4060, 230, 5060), (730, 4560)),  # corridor entrance
    ("W1", (1300, 0, 2800, 230), (2050, -500)),
    ("W1", (5000, 0, 6500, 230), (5750, -500)),
    ("W1", (8900, 0, 10400, 230), (9650, -500)),
    ("W1", (3200, 8690, 4700, 8920), (3950, 9420)),
    ("W1", (7900, 8690, 9400, 8920), (8650, 9420)),
    ("V1", (800, 8690, 1400, 8920), (1100, 9420)),
    ("W2", (11560, 3960, 11790, 5160), (12290, 4560)),
]
#: name, size label, label centre (mm).
ROOMS = [
    ("BEDROOM", "3600X3200", (2030, 1830)),
    ("BEDROOM", "3200X3600", (5745, 1830)),
    ("OFFICE", "3900X3200", (9610, 1830)),
    ("CORRIDOR", "11330X1800", (6000, 4700)),
    ("TOILET", "1800X3000", (1130, 7190)),
    ("BEDROOM", "3600X3000", (3945, 7190)),
    ("STORE", "5700X3000", (8710, 7190)),
]
#: tag, size (W X H), sill cell, lintel cell.
SCHEDULE = [
    ("D1", "1000X2100", "-", "2100"),
    ("D2", "900X2100", "-", "2100"),
    ("D3", "750X2100", "-", "2100"),
    ("W1", "1500X1500", "900", "2400"),
    ("W2", "1200X1500", "900", "2400"),
    ("V1", "600X600", "2100", "2700"),
]
#: Dimension chains: value, (from, to) along the top (widths) and the left (depths).
WIDTHS = ((3600, (230, 3830)), (3600, (3945, 7545)), (3900, (7660, 11560)))
DEPTHS = ((3200, (230, 3430)), (1800, (3660, 5460)), (3000, (5690, 8690)))
GRID = {  # label -> (horizontal, coordinate mm)
    "1": (False, 115),
    "2": (False, 3887.5),
    "3": (False, 7602.5),
    "4": (False, 11675),
    "A": (True, 115),
    "B": (True, 3545),
    "C": (True, 5575),
    "D": (True, 8805),
}
TITLE = "GROUND FLOOR PLAN"
DRAWING_NO = "SAMPLE/A/101"
LAYERS = ("A-WALL", "A-DOOR", "A-WINDOW", "A-DOOR-TAGS", "A-TEXT", "A-DIMS", "A-GRID")


def pt(x: float, y: float) -> tuple[float, float]:
    """A point of the plan (mm) on the page (points)."""
    return (ORIGIN[0] + x / MM_PER_PT, ORIGIN[1] + y / MM_PER_PT)


def sample_plan_pdf() -> bytes:
    """The sample floor plan as PDF bytes (one A3-landscape page, layers named as CAD does)."""
    doc = pymupdf.open()
    oc = {name: doc.add_ocg(name) for name in LAYERS}
    page = doc.new_page(width=1190, height=842)

    # Walls: the outline of the wall bodies, broken at the openings.
    region = unary_union([box(*w) for w in WALLS]).difference(
        unary_union([box(*o[1]) for o in OPENINGS])
    )
    for poly in getattr(region, "geoms", [region]):
        for ring in (poly.exterior, *poly.interiors):
            for a, b in itertools.pairwise(list(ring.coords)):
                page.draw_line(pt(*a), pt(*b), oc=oc["A-WALL"])

    # Openings: a door leaf across the gap, window frame lines along the wall; their tags.
    for tag, (x0, y0, x1, y1), (tx, ty) in OPENINGS:
        if tag.startswith("D"):
            page.draw_line(pt(x0, y0), pt(x1, y1), oc=oc["A-DOOR"])
        elif (x1 - x0) > (y1 - y0):
            for y in (y0, (y0 + y1) / 2, y1):
                page.draw_line(pt(x0, y), pt(x1, y), oc=oc["A-WINDOW"])
        else:
            for x in (x0, (x0 + x1) / 2, x1):
                page.draw_line(pt(x, y0), pt(x, y1), oc=oc["A-WINDOW"])
        page.insert_text(pt(tx - 150, ty + 60), tag, fontsize=5, oc=oc["A-DOOR-TAGS"])

    # Room labels: the name above its size.
    for name, size, (cx, cy) in ROOMS:
        x, y = pt(cx, cy)
        width = pymupdf.get_text_length(size, fontsize=5)
        page.insert_text((x - width / 2, y + 2), size, fontsize=5, oc=oc["A-TEXT"])
        width = pymupdf.get_text_length(name, fontsize=5)
        page.insert_text((x - width / 2, y - 5), name, fontsize=5, oc=oc["A-TEXT"])

    # Dimension chains above and at the left of the plan, and the overall length.
    for value, (a, b) in WIDTHS:
        _dimension(page, oc["A-DIMS"], value, pt(a, -1200), pt(b, -1200), horizontal=True)
    for value, (a, b) in DEPTHS:
        _dimension(page, oc["A-DIMS"], value, pt(-1200, a), pt(-1200, b), horizontal=False)
    _dimension(page, oc["A-DIMS"], 11790, pt(0, -1800), pt(11790, -1800), horizontal=True)

    # Grid lines and their bubbles.
    for label, (horizontal, at) in GRID.items():
        if horizontal:
            page.draw_line(pt(-2500, at), pt(12300, at), oc=oc["A-GRID"])
            cx, cy = pt(-2900, at)
        else:
            page.draw_line(pt(at, -2500), pt(at, 9500), oc=oc["A-GRID"])
            cx, cy = pt(at, -2900)
        page.draw_circle((cx, cy), 6, oc=oc["A-GRID"])
        width = pymupdf.get_text_length(label, fontsize=6)
        page.insert_text((cx - width / 2, cy + 2), label, fontsize=6, oc=oc["A-GRID"])

    # The door and window schedule, and the title block.
    page.insert_text((880, 120), "DOOR AND WINDOW SCHEDULE", fontsize=8, oc=oc["A-TEXT"])
    heads = ((880, "S.NO."), (915, "TYPE"), (960, "SIZE (W X H)"), (1040, "SILL LEVEL"))
    for x, head in (*heads, (1095, "LINTEL LEVEL")):
        page.insert_text((x, 145), head, fontsize=6, oc=oc["A-TEXT"])
    for i, (tag, size, sill, lintel) in enumerate(SCHEDULE):
        y = 165 + 16 * i
        cells = ((885, str(i + 1)), (915, tag), (960, size), (1050, sill), (1103, lintel))
        for x, text in cells:
            page.insert_text((x, y), text, fontsize=6, oc=oc["A-TEXT"])
    for y, text in (
        (725, "SAMPLE PROJECT - SYNTHETIC DEMONSTRATION DRAWING"),
        (740, f"DRAWING TITLE: {TITLE}"),
        (755, f"DRG. NO.: {DRAWING_NO}"),
        (770, "REV: R0"),
        (785, "SCALE: 1:100"),
    ):
        page.insert_text((880, y), text, fontsize=7, oc=oc["A-TEXT"])
    data = doc.tobytes(garbage=3, deflate=True, no_new_id=True)
    doc.close()
    return data


def _dimension(
    page: pymupdf.Page,
    layer: int,
    value: int,
    a: tuple[float, float],
    b: tuple[float, float],
    *,
    horizontal: bool,
) -> None:
    """A dimension line from ``a`` to ``b`` (page points), its end ticks and its value."""
    page.draw_line(a, b, oc=layer)
    tick = 150 / MM_PER_PT
    for x, y in (a, b):
        if horizontal:
            page.draw_line((x, y - tick), (x, y + tick), oc=layer)
        else:
            page.draw_line((x - tick, y), (x + tick, y), oc=layer)
    width = pymupdf.get_text_length(str(value), fontsize=4)
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    if horizontal:
        page.insert_text((mid[0] - width / 2, mid[1] - 1.5), str(value), fontsize=4, oc=layer)
    else:
        page.insert_text(
            (mid[0] - 1.5, mid[1] + width / 2), str(value), fontsize=4, rotate=90, oc=layer
        )
