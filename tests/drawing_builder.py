"""Synthetic layered plan PDFs for drawing-reader tests (invented content, built at test time).

The plan is drawn at exactly 1:100: one PDF point is 25.4 / 72 * 100 = 35.2778 mm real.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pymupdf

MM_PER_PT = 25.4 / 72 * 100
#: Page points between the origins of two plans on one sheet.
PLAN_STEP = 440.0

#: Schedule rows: tag, size text, sill cell, lintel cell.
SCHEDULE = [
    ("D1", "1000 X 2100", "-", "2100"),
    ("D2", "900X2100", "-", "2100"),
    ("W1", "1500X1200", "900", "2100"),
    ("V1", "900X600", "2100", "2700"),
    ("W2", "1200X1500", None, "2400"),  # no sill: derived from the lintel, flagged
]

#: Tag -> plan positions (one opening each). G5 is not in the schedule.
TAGS = {
    "D1": [(120, 260), (220, 260)],
    "D2": [(120, 360), (220, 360), (720, 160)],  # (720, 160) sits beside the schedule header
    "W1": [(150, 420), (250, 420), (350, 420), (450, 420)],
    "V1": [(300, 600)],
    "W2": [(400, 600)],
    "G5": [(500, 600), (520, 640)],
}

#: Room labels: name lines (top to bottom), size text, x, baseline y of the size text.
ROOMS = [
    (["ROOM"], "3900X3100", 100, 220),
    (["ROOM"], "3900x3100", 200, 220),
    (["ROOM"], "3100X3900", 300, 220),
    (["TOILET"], "1700 X 1400", 100, 320),
    (["W.C."], "1400x1100", 200, 320),
    (["W.C."], "1100X1400", 300, 320),
    (["STAFF", "ROOM"], "2900X3300", 400, 320),
    ([], "2600X2100", 500, 500),  # no name above it
]

#: Dimensions drawn exactly between extension lines: value (mm), x, y of the dimension line.
DIMENSIONS = [
    (4500, 100, 720),
    (3000, 260, 720),
    (3600, 380, 720),
    (1500, 500, 720),
    (6000, 100, 760),
    (2400, 300, 760),
]
#: Dimension lines extended 5 pt past each extension line (another CAD style): never agree.
OVERSHOOT_DIMENSIONS = [(1000, 100, 790), (2000, 200, 790)]


@contextmanager
def retext(change: Callable[[str], str]) -> Iterator[None]:
    """Drawings built inside it have each text written as ``change`` gives it (D1 as D-1): the
    same drawing in another office's hand."""
    real = pymupdf.Page.insert_text

    def written(self, point, text, *args, **kwargs):
        return real(self, point, change(text) if isinstance(text, str) else text, *args, **kwargs)

    pymupdf.Page.insert_text = written
    try:
        yield
    finally:
        pymupdf.Page.insert_text = real


def build_plan(path: Path, *, with_schedule: bool = True, height_first: bool = False) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)
    text = doc.add_ocg("TEXT")
    tags = doc.add_ocg("DOOR WINDOW TAGS")
    dims = doc.add_ocg("DIMENSIONS")
    grid = doc.add_ocg("GRID")

    if with_schedule:
        page.insert_text((930, 100), "SCHEDULE OF DOORS AND WINDOWS", fontsize=9, oc=text)
        size_head = "SIZE (H X W)" if height_first else "SIZE (W X H)"
        for x, head in ((880, "S.NO."), (915, "TYPE"), (960, size_head)):
            page.insert_text((x, 128), head, fontsize=7, oc=text)
        page.insert_text((1040, 128), "SILL LEVEL", fontsize=7, oc=text)
        page.insert_text((1095, 128), "LINTEL LEVEL", fontsize=7, oc=text)
        for i, (tag, size, sill, lintel) in enumerate(SCHEDULE):
            y = 150 + 18 * i
            if height_first:
                w, hgt = size.upper().replace(" ", "").split("X")
                size = f"{hgt}X{w}"
            page.insert_text((885, y), str(i + 1), fontsize=7, oc=text)
            page.insert_text((915, y), tag, fontsize=7, oc=text)
            page.insert_text((960, y), size, fontsize=7, oc=text)
            if sill is not None:
                page.insert_text((1050, y), sill, fontsize=7, oc=text)
            page.insert_text((1103, y), lintel, fontsize=7, oc=text)
        # Plan text level with the schedule's header row, to the left of the table.
        page.insert_text((700, 128), "LOBBY", fontsize=7, oc=text)

    for tag, points in TAGS.items():
        for point in points:
            page.insert_text(point, tag, fontsize=6, oc=tags)
    for label, point in (("X1", (60, 120)), ("Y2", (90, 120)), ("D9", (60, 150))):
        page.insert_text(point, label, fontsize=8, oc=grid)  # grid layer: ignored

    for names, size, x, y in ROOMS:
        for k, name in enumerate(reversed(names)):
            page.insert_text((x, y - 9 * (k + 1)), name, fontsize=7, oc=text)
        page.insert_text((x, y), size, fontsize=7, oc=text)

    for value, x, y in DIMENSIONS:
        _dimension(page, dims, value, x, y, overshoot=0)
    for value, x, y in OVERSHOOT_DIMENSIONS:
        _dimension(page, dims, value, x, y, overshoot=5)
    page.insert_text((900, 800), "SCALE 1:100", fontsize=8, oc=text)

    path.write_bytes(doc.tobytes())
    doc.close()
    return path


def _dimension(page: pymupdf.Page, layer: int, value: int, x: float, y: float, overshoot: float):
    length = value / MM_PER_PT
    page.draw_line((x - overshoot, y), (x + length + overshoot, y), oc=layer)
    for end in (x, x + length):
        page.draw_line((end, y - 4), (end, y + 4), oc=layer)  # extension lines
    label = str(value)
    width = pymupdf.get_text_length(label, fontsize=5)
    page.insert_text((x + length / 2 - width / 2, y - 2), label, fontsize=5, oc=layer)


# -- a floor plan with real wall geometry --------------------------------------------------------
#
# 11 790 x 8 920 mm, drawn at 1:100. Three rooms above a 1 800 mm corridor and three below;
# 230 mm external and corridor walls, 115 mm partitions. All values invented.

FLOOR_WALLS = [  # x0, y0, x1, y1 (mm)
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
FLOOR_OPENINGS = [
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
#: name lines, size label, label centre (mm).
FLOOR_ROOMS = [
    (["ROOM"], "3600X3200", (2030, 1830)),
    (["ROOM"], "3200X3600", (5745, 1830)),
    (["OFFICE"], "3900X3200", (9610, 1830)),
    (["CORRIDOR"], "11330X1800", (6000, 4700)),
    (["TOILET"], "1800X3000", (1130, 7190)),
    (["ROOM"], "3600X3000", (3945, 7190)),
    (["STORE"], "5700X3000", (8710, 7190)),
]
FLOOR_SCHEDULE = [
    ("D1", "1000X2100", "-", "2100"),
    ("D2", "900X2100", "-", "2100"),
    ("D3", "750X2100", "-", "2100"),
    ("W1", "1500X1500", "900", "2400"),
    ("W2", "1200X1500", "900", "2400"),
    ("V1", "600X600", "2100", "2700"),
]
FLOOR_GRID = {  # label -> (horizontal, coordinate mm)
    "1": (False, 115),
    "2": (False, 3887.5),
    "3": (False, 7602.5),
    "4": (False, 11675),
    "A": (True, 115),
    "B": (True, 3545),
    "C": (True, 5575),
    "D": (True, 8805),
}


def floor_pt(x: float, y: float) -> tuple[float, float]:
    """A point of the ``build_floor_plan`` plan (mm) on its page (points), first plan."""
    return (150.0 + x / MM_PER_PT, 260.0 + y / MM_PER_PT)


def build_floor_plan(
    path: Path,
    *,
    title: str = "GROUND FLOOR PLAN",
    layered: bool = True,
    pages: int = 1,
    plans: int = 1,
    strokes: list[tuple[str, tuple[float, float, float, float]]] | None = None,
) -> Path:
    """The FLOOR_* plan at 1:100. ``plans`` > 1 draws the plan again below the first on a taller
    sheet (rooms named HALL instead of ROOM), each with its title under it, and one schedule
    and title block for the sheet: a sheet of several plans, for cropping. With a ``strokes``
    list, the room labels and tags are drawn as lines, the way CAD exports SHX-font text, and
    each string drawn and its page box are appended to the list."""
    from shapely import box, unary_union

    doc = pymupdf.open()
    names = [
        "A-WALL",
        "A-DOOR",
        "A-WINDOW",
        "A-DOOR-TAGS",
        "A-TEXT",
        "A-DIMS",
        "A-GRID",
        "A-FURN",
    ]
    oc = {n: (doc.add_ocg(n) if layered else 0) for n in names}
    # Without layers, the plot keeps the drafting pens that tell the lines apart: cut walls
    # heavy, everything else thin, grid lines dash-dot, doors as a leaf and a swing arc.
    wall_pen = {} if layered else {"width": 1.0}
    thin = {} if layered else {"width": 0.25}
    grid_pen = {} if layered else {"width": 0.25, "dashes": "[6 2 1 2] 0"}
    for page_no in range(pages):
        page = doc.new_page(width=1190, height=842 + PLAN_STEP * (plans - 1))
        for copy in range(plans):
            ox, oy = 150.0, 260.0 + PLAN_STEP * copy  # page position of the plan origin

            def pt(x, y, ox=ox, oy=oy):
                return (ox + x / MM_PER_PT, oy + y / MM_PER_PT)

            region = unary_union([box(*w) for w in FLOOR_WALLS]).difference(
                unary_union([box(*o[1]) for o in FLOOR_OPENINGS])
            )
            rings = []
            for poly in getattr(region, "geoms", [region]):
                rings.append(poly.exterior)
                rings.extend(poly.interiors)
            for ring in rings:
                coords = list(ring.coords)
                for a, b in itertools.pairwise(coords):
                    page.draw_line(pt(*a), pt(*b), oc=oc["A-WALL"], **wall_pen)

            for tag, (x0, y0, x1, y1), (tx, ty) in FLOOR_OPENINGS:
                horizontal_wall = (x1 - x0) > (y1 - y0)
                layer = oc["A-DOOR"] if tag.startswith("D") else oc["A-WINDOW"]
                if tag.startswith("D") and not layered:  # leaf open at 90 degrees, and its swing
                    if horizontal_wall:
                        hinge, open_end, closed_end = (x0, y1), (x0, y1 + x1 - x0), (x1, y1)
                    else:
                        hinge, open_end, closed_end = (x1, y0), (x1 + y1 - y0, y0), (x1, y1)
                    page.draw_line(pt(*hinge), pt(*open_end), oc=layer, **thin)
                    _swing(page, pt, hinge, open_end, closed_end, layer, thin)
                elif tag.startswith("D"):  # door leaf drawn across the gap
                    page.draw_line(pt(x0, y0), pt(x1, y1), oc=layer)
                elif horizontal_wall:  # window frame lines along the wall
                    for y in (y0, (y0 + y1) / 2, y1):
                        page.draw_line(pt(x0, y), pt(x1, y), oc=layer, **thin)
                else:
                    for x in (x0, (x0 + x1) / 2, x1):
                        page.draw_line(pt(x, y0), pt(x, y1), oc=layer, **thin)
                if strokes is not None:
                    x, y = pt(tx - 150, ty + 60)
                    strokes.append((tag, draw_strokes(page, tag, x, y, 3.5, oc["A-DOOR-TAGS"])))
                else:
                    page.insert_text(pt(tx - 150, ty + 60), tag, fontsize=5, oc=oc["A-DOOR-TAGS"])

            room_names = (
                FLOOR_ROOMS
                if page_no == 0 and copy == 0
                else [(["HALL"] if n == ["ROOM"] else n, s, c) for n, s, c in FLOOR_ROOMS]
            )
            for names_, size, (cx, cy) in room_names:
                x, y = pt(cx, cy)
                if strokes is not None:
                    for k, line in enumerate([size, *reversed(names_)]):
                        w = 3.0 * len(line)
                        base = y + 2 if k == 0 else y - 5 - 6 * (k - 1)
                        strokes.append(
                            (line, draw_strokes(page, line, x - w / 2, base, 3.5, oc["A-TEXT"]))
                        )
                    continue
                width = pymupdf.get_text_length(size, fontsize=5)
                page.insert_text((x - width / 2, y + 2), size, fontsize=5, oc=oc["A-TEXT"])
                for k, name in enumerate(reversed(names_)):
                    w = pymupdf.get_text_length(name, fontsize=5)
                    page.insert_text((x - w / 2, y - 5 - 6 * k), name, fontsize=5, oc=oc["A-TEXT"])
            bed = pymupdf.Rect(*pt(4800, 800), *pt(5800, 2800))
            page.draw_rect(bed, oc=oc["A-FURN"], **thin)

            # Dimension chains: three widths above the plan, three depths at its left.
            for value, (a, b) in ((3600, (230, 3830)), (3600, (3945, 7545)), (3900, (7660, 11560))):
                y = -1200
                page.draw_line(pt(a, y), pt(b, y), oc=oc["A-DIMS"], **thin)
                for x in (a, b):
                    page.draw_line(pt(x, y - 150), pt(x, y + 150), oc=oc["A-DIMS"], **thin)
                w = pymupdf.get_text_length(str(value), fontsize=4)
                x, yy = pt((a + b) / 2, y)
                page.insert_text((x - w / 2, yy - 1.5), str(value), fontsize=4, oc=oc["A-DIMS"])
            for value, (a, b) in ((3200, (230, 3430)), (1800, (3660, 5460)), (3000, (5690, 8690))):
                x = -1200
                page.draw_line(pt(x, a), pt(x, b), oc=oc["A-DIMS"], **thin)
                for y in (a, b):
                    page.draw_line(pt(x - 150, y), pt(x + 150, y), oc=oc["A-DIMS"], **thin)
                w = pymupdf.get_text_length(str(value), fontsize=4)
                xx, y = pt(x, (a + b) / 2)
                page.insert_text(
                    (xx - 1.5, y + w / 2), str(value), fontsize=4, rotate=90, oc=oc["A-DIMS"]
                )
            overall = 11790
            page.draw_line(pt(0, -1800), pt(overall, -1800), oc=oc["A-DIMS"], **thin)
            w = pymupdf.get_text_length(str(overall), fontsize=4)
            x, y = pt(overall / 2, -1800)
            page.insert_text((x - w / 2, y - 1.5), str(overall), fontsize=4, oc=oc["A-DIMS"])
            for xx in (0, overall):
                page.draw_line(pt(xx, -1950), pt(xx, -1650), oc=oc["A-DIMS"], **thin)

            for label, (horizontal, at) in FLOOR_GRID.items():
                if horizontal:
                    page.draw_line(pt(-2500, at), pt(12300, at), oc=oc["A-GRID"], **grid_pen)
                    cx, cy = pt(-2900, at)
                else:
                    page.draw_line(pt(at, -2500), pt(at, 9500), oc=oc["A-GRID"], **grid_pen)
                    cx, cy = pt(at, -2900)
                page.draw_circle((cx, cy), 6, oc=oc["A-GRID"], **thin)
                w = pymupdf.get_text_length(label, fontsize=6)
                page.insert_text((cx - w / 2, cy + 2), label, fontsize=6, oc=oc["A-GRID"])

            if plans > 1:  # each plan's title written under it
                name = "GROUND FLOOR PLAN" if copy == 0 else "FIRST FLOOR PLAN"
                x, y = pt(3000, 10600)
                page.insert_text((x, y), name, fontsize=9, oc=oc["A-TEXT"])

        page.insert_text((880, 120), "DOOR AND WINDOW SCHEDULE", fontsize=8, oc=oc["A-TEXT"])
        for x, head in (
            (880, "S.NO."),
            (915, "TYPE"),
            (960, "SIZE (W X H)"),
            (1040, "SILL LEVEL"),
            (1095, "LINTEL LEVEL"),
        ):
            page.insert_text((x, 145), head, fontsize=6, oc=oc["A-TEXT"])
        for i, (tag, size, sill, lintel) in enumerate(FLOOR_SCHEDULE):
            y = 165 + 16 * i
            for x, text in (
                (885, str(i + 1)),
                (915, tag),
                (960, size),
                (1050, sill),
                (1103, lintel),
            ):
                page.insert_text((x, y), text, fontsize=6, oc=oc["A-TEXT"])

        floor_title = title if page_no == 0 else "FIRST FLOOR PLAN"
        for y, text in (
            (740, f"DRAWING TITLE: {floor_title}"),
            (755, f"DRG. NO.: SYN/A/10{page_no + 1}"),
            (770, "REV: R0"),
            (785, "SCALE: 1:100"),
        ):
            page.insert_text((880, y), text, fontsize=7, oc=oc["A-TEXT"])
    path.write_bytes(doc.tobytes())
    doc.close()
    return path


#: A small stroke font, like the SHX fonts CAD uses: polylines in a glyph box 0.6 wide and 1 high
#: (y up). Curves are drawn as short sloping strokes, as SHX glyphs are.
STROKE_FONT: dict[str, list[list[tuple[float, float]]]] = {
    "0": [
        [
            (0.15, 0),
            (0.45, 0),
            (0.6, 0.2),
            (0.6, 0.8),
            (0.45, 1),
            (0.15, 1),
            (0, 0.8),
            (0, 0.2),
            (0.15, 0),
        ]
    ],
    "1": [[(0.15, 0.8), (0.3, 1), (0.3, 0)], [(0.1, 0), (0.5, 0)]],
    "2": [[(0, 0.8), (0.15, 1), (0.45, 1), (0.6, 0.8), (0.6, 0.6), (0, 0), (0.6, 0)]],
    "3": [
        [(0, 0.85), (0.15, 1), (0.45, 1), (0.6, 0.85), (0.6, 0.65), (0.45, 0.5), (0.2, 0.5)],
        [(0.45, 0.5), (0.6, 0.35), (0.6, 0.15), (0.45, 0), (0.15, 0), (0, 0.15)],
    ],
    "5": [
        [
            (0.6, 1),
            (0, 1),
            (0, 0.55),
            (0.45, 0.55),
            (0.6, 0.4),
            (0.6, 0.15),
            (0.45, 0),
            (0.15, 0),
            (0, 0.15),
        ]
    ],
    "6": [
        [
            (0.55, 1),
            (0.2, 1),
            (0, 0.75),
            (0, 0.15),
            (0.15, 0),
            (0.45, 0),
            (0.6, 0.15),
            (0.6, 0.4),
            (0.45, 0.55),
            (0.15, 0.55),
            (0, 0.4),
        ]
    ],
    "7": [[(0, 1), (0.6, 1), (0.2, 0)]],
    "8": [
        [
            (0.15, 0.5),
            (0, 0.65),
            (0, 0.85),
            (0.15, 1),
            (0.45, 1),
            (0.6, 0.85),
            (0.6, 0.65),
            (0.45, 0.5),
            (0.15, 0.5),
            (0, 0.35),
            (0, 0.15),
            (0.15, 0),
            (0.45, 0),
            (0.6, 0.15),
            (0.6, 0.35),
            (0.45, 0.5),
        ]
    ],
    "9": [
        [
            (0.6, 0.6),
            (0.45, 0.45),
            (0.15, 0.45),
            (0, 0.6),
            (0, 0.85),
            (0.15, 1),
            (0.45, 1),
            (0.6, 0.85),
            (0.6, 0.25),
            (0.4, 0),
            (0.05, 0),
        ]
    ],
    "X": [[(0, 0), (0.6, 1)], [(0, 1), (0.6, 0)]],
    "C": [
        [(0.6, 0.85), (0.45, 1), (0.15, 1), (0, 0.8), (0, 0.2), (0.15, 0), (0.45, 0), (0.6, 0.15)]
    ],
    "D": [[(0, 0), (0, 1), (0.4, 1), (0.6, 0.75), (0.6, 0.25), (0.4, 0), (0, 0)]],
    "E": [[(0.6, 1), (0, 1), (0, 0), (0.6, 0)], [(0, 0.5), (0.4, 0.5)]],
    "F": [[(0.6, 1), (0, 1), (0, 0)], [(0, 0.5), (0.4, 0.5)]],
    "I": [[(0.3, 0), (0.3, 1)], [(0.1, 1), (0.5, 1)], [(0.1, 0), (0.5, 0)]],
    "L": [[(0, 1), (0, 0), (0.6, 0)]],
    "M": [[(0, 0), (0, 1), (0.3, 0.5), (0.6, 1), (0.6, 0)]],
    "O": [
        [
            (0.15, 0),
            (0.45, 0),
            (0.6, 0.2),
            (0.6, 0.8),
            (0.45, 1),
            (0.15, 1),
            (0, 0.8),
            (0, 0.2),
            (0.15, 0),
        ]
    ],
    "R": [
        [(0, 0), (0, 1), (0.45, 1), (0.6, 0.85), (0.6, 0.65), (0.45, 0.5), (0, 0.5)],
        [(0.3, 0.5), (0.6, 0)],
    ],
    "S": [
        [
            (0.6, 0.85),
            (0.45, 1),
            (0.15, 1),
            (0, 0.85),
            (0, 0.65),
            (0.15, 0.5),
            (0.45, 0.5),
            (0.6, 0.35),
            (0.6, 0.15),
            (0.45, 0),
            (0.15, 0),
            (0, 0.15),
        ]
    ],
    "T": [[(0, 1), (0.6, 1)], [(0.3, 1), (0.3, 0)]],
    "V": [[(0, 1), (0.3, 0), (0.6, 1)]],
    "W": [[(0, 1), (0.15, 0), (0.3, 0.6), (0.45, 0), (0.6, 1)]],
}


def draw_strokes(
    page, text: str, x: float, y: float, height: float, oc: int = 0, *, vertical: bool = False
) -> tuple[float, float, float, float]:
    """Draws ``text`` in STROKE_FONT as thin polylines, from (x, y) on its baseline; a vertical
    string reads bottom to top. Returns the page box of the strokes."""
    advance = 0.85 * height
    points_drawn = []
    for n, char in enumerate(text):
        for line in STROKE_FONT.get(char.upper(), []):
            points = []
            for gx, gy in line:
                along, up = n * advance + gx * height, gy * height
                points.append((x - up, y - along) if vertical else (x + along, y - up))
            page.draw_polyline(points, width=0.18, oc=oc)
            points_drawn += points
    xs, ys = [p[0] for p in points_drawn], [p[1] for p in points_drawn]
    return (min(xs), min(ys), max(xs), max(ys))


def _swing(page, pt, hinge, open_end, closed_end, layer, pen) -> None:
    """A quarter circle from the open leaf's end to the closed position (one Bezier curve)."""
    kappa = 0.5523
    (hx, hy), (ox, oy), (cx, cy) = hinge, open_end, closed_end
    c1 = (ox + kappa * (cx - hx), oy + kappa * (cy - hy))
    c2 = (cx + kappa * (ox - hx), cy + kappa * (oy - hy))
    page.draw_bezier(pt(ox, oy), pt(*c1), pt(*c2), pt(cx, cy), oc=layer, **pen)


def plotted_rotated(src: Path, dest: Path) -> Path:
    """The same sheet stored as a portrait page with /Rotate 90, as many plotters write it."""
    source = pymupdf.open(src)
    doc = pymupdf.open()
    width, height = source[0].rect.width, source[0].rect.height
    page = doc.new_page(width=height, height=width)
    page.show_pdf_page(page.rect, source, 0, rotate=90)
    page.set_rotation(90)
    dest.write_bytes(doc.tobytes())
    return dest


def scanned(src: Path, dest: Path, dpi: int = 72) -> Path:
    """An image-only copy of the first page, like a scan: no text and no lines."""
    source = pymupdf.open(src)
    pixmap = source[0].get_pixmap(dpi=dpi)
    doc = pymupdf.open()
    page = doc.new_page(width=source[0].rect.width, height=source[0].rect.height)
    page.insert_image(page.rect, pixmap=pixmap)
    dest.write_bytes(doc.tobytes())
    return dest


def page_pt(x: float, y: float) -> tuple[float, float]:
    """A point of a ``build_walls`` drawing (mm) on its page (points)."""
    return (100 + x / MM_PER_PT, 100 + y / MM_PER_PT)


def build_walls(
    path: Path,
    region,
    *,
    labels: list[tuple[str, str, tuple[float, float]]] = (),
    columns: list[tuple[float, float, float, float]] = (),
    thin: list[tuple[tuple[float, float], tuple[float, float]]] = (),
    rectangles: list[tuple[float, float, float, float]] = (),
    windows: list[tuple[float, float, float, float]] = (),
    doors: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]] = (),
    edges: list[tuple[float, float, float, float]] = (),
) -> Path:
    """Draws the outline of a shapely wall ``region`` (mm) on layer WALL at 1:100 with a 1 pt
    pen, with room labels (name, size, centre) on TEXT and column rectangles on COLUMN.
    ``thin`` lines (mm) go on WALL with a 0.3 pt pen: outlines seen beyond the cut, such as a
    beam. ``rectangles`` (mm) go on WALL each as its own closed outline, overlapping wherever
    two walls meet: walls drafted one rectangle per wall, never trimmed at the junctions.
    ``windows`` (mm rectangles) go on WINDOW as a frame with a glazing line along it; ``doors``
    (hinge, open leaf end, closed leaf end) go on DOOR as the leaf and a quarter-circle swing.
    ``edges`` (mm rectangles) go on OTS CUTOUT, an edge layer: the outline of a cut-out open to
    the sky. No dimensions: read it with ``known_ratio=100``; ``page_pt`` gives page points."""
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)
    wall, text, column = doc.add_ocg("WALL"), doc.add_ocg("TEXT"), doc.add_ocg("COLUMN")
    window, door = doc.add_ocg("WINDOW"), doc.add_ocg("DOOR")
    edge = doc.add_ocg("OTS CUTOUT")
    pt = page_pt

    for poly in getattr(region, "geoms", [region]):
        for ring in [poly.exterior, *poly.interiors]:
            for a, b in itertools.pairwise(list(ring.coords)):
                page.draw_line(pt(*a), pt(*b), oc=wall, width=1.0)
    for a, b in thin:
        page.draw_line(pt(*a), pt(*b), oc=wall, width=0.3)
    for x0, y0, x1, y1 in rectangles:
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        for a, b in itertools.pairwise(corners):
            page.draw_line(pt(*a), pt(*b), oc=wall, width=1.0)
    for x0, y0, x1, y1 in edges:
        page.draw_rect(pymupdf.Rect(*pt(x0, y0), *pt(x1, y1)), oc=edge, width=0.3)
    for x0, y0, x1, y1 in windows:
        page.draw_rect(pymupdf.Rect(*pt(x0, y0), *pt(x1, y1)), oc=window, width=0.3)
        if x1 - x0 > y1 - y0:
            page.draw_line(pt(x0, (y0 + y1) / 2), pt(x1, (y0 + y1) / 2), oc=window, width=0.3)
        else:
            page.draw_line(pt((x0 + x1) / 2, y0), pt((x0 + x1) / 2, y1), oc=window, width=0.3)
    kappa = 0.5523  # quarter circle as one Bezier curve
    for hinge, open_end, closed_end in doors:
        page.draw_line(pt(*hinge), pt(*open_end), oc=door, width=0.3)
        (hx, hy), (ox, oy), (cx, cy) = hinge, open_end, closed_end
        c1 = (ox + kappa * (cx - hx), oy + kappa * (cy - hy))
        c2 = (cx + kappa * (ox - hx), cy + kappa * (oy - hy))
        page.draw_bezier(pt(ox, oy), pt(*c1), pt(*c2), pt(cx, cy), oc=door, width=0.3)
    for x0, y0, x1, y1 in columns:
        page.draw_rect(pymupdf.Rect(*pt(x0, y0), *pt(x1, y1)), oc=column)
    for name, size, (cx, cy) in labels:
        x, y = pt(cx, cy)
        page.insert_text((x - 12, y + 2), size, fontsize=5, oc=text)
        page.insert_text((x - 8, y - 5), name, fontsize=5, oc=text)
    for i in range(12):  # enough text that the page is not taken for SHX-exported text
        page.insert_text((900, 600 + 8 * i), f"NOTE {i + 1}", fontsize=5, oc=text)
    path.write_bytes(doc.tobytes())
    return path


def build_floor_dxf(path: Path, *, units: int = 4, title_in_paper: bool = False) -> Path:
    """The FLOOR_* plan as a DXF (y up, millimetres): wall outlines as closed polylines, doors as
    blocks with a TAG attribute, window tags as centred TEXT, room labels as two-line MTEXT,
    real DIMENSION entities, grid bubbles and a schedule in TEXT. ``units`` is $INSUNITS
    (4 = mm, 0 = not stated). ``title_in_paper`` draws the title block in a paper space layout
    instead: a frame of lines (on A-WALL, to show paper lines are never measured), the title as
    TEXT and MTEXT, and the drawing number as a block attribute."""
    import ezdxf
    from shapely import box, unary_union

    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = units
    for name in ("A-WALL", "A-DOOR", "A-WINDOW", "A-DOOR-TAGS", "A-TEXT", "A-DIMS", "A-GRID"):
        doc.layers.add(name)
    door = doc.blocks.new("DOOR")
    door.add_line((0, 0), (0, 1000))  # layer 0: takes the reference's layer
    door.add_arc((0, 0), 1000, 0, 90)
    tag = doc.blocks.new("DTAG")
    tag.add_circle((0, 0), 250)
    tag.add_attdef("TAG", (0, 0), dxfattribs={"height": 150}).set_placement(
        (0, 0), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER
    )
    msp = doc.modelspace()

    def xy(x, y):
        return (x, -y)  # the layout is written y down

    region = unary_union([box(*w) for w in FLOOR_WALLS]).difference(
        unary_union([box(*o[1]) for o in FLOOR_OPENINGS])
    )
    for poly in getattr(region, "geoms", [region]):
        for ring in [poly.exterior, *poly.interiors]:
            points = [xy(x, y) for x, y in list(ring.coords)[:-1]]
            msp.add_lwpolyline(points, close=True, dxfattribs={"layer": "A-WALL"})

    for name, (x0, y0, x1, y1), (tx, ty) in FLOOR_OPENINGS:
        if name.startswith("D"):
            width = max(x1 - x0, y1 - y0)
            msp.add_blockref(
                "DOOR",
                xy(x0, y1),
                dxfattribs={"layer": "A-DOOR", "xscale": width / 1000, "yscale": width / 1000},
            )
            ref = msp.add_blockref("DTAG", xy(tx, ty), dxfattribs={"layer": "A-DOOR-TAGS"})
            ref.add_auto_attribs({"TAG": name})
        else:
            for k in range(3):
                if (x1 - x0) > (y1 - y0):
                    y = y0 + (y1 - y0) * k / 2
                    msp.add_line(xy(x0, y), xy(x1, y), dxfattribs={"layer": "A-WINDOW"})
                else:
                    x = x0 + (x1 - x0) * k / 2
                    msp.add_line(xy(x, y0), xy(x, y1), dxfattribs={"layer": "A-WINDOW"})
            msp.add_text(name, height=150, dxfattribs={"layer": "A-DOOR-TAGS"}).set_placement(
                xy(tx, ty), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER
            )

    for names, size, (cx, cy) in FLOOR_ROOMS:
        text = "\\P".join([*names, size])  # MTEXT paragraph break
        msp.add_mtext(
            text, dxfattribs={"layer": "A-TEXT", "char_height": 150, "attachment_point": 5}
        ).set_location(xy(cx, cy))

    style = {"dimtxt": 120, "dimdec": 0, "dimasz": 100, "dimexe": 100, "dimexo": 100, "dimlfac": 1}
    for a, b in ((230, 3830), (3945, 7545), (7660, 11560), (0, 11790)):
        msp.add_linear_dim(
            base=xy(a, -1200 if b - a < 5000 else -1800),
            p1=xy(a, 0),
            p2=xy(b, 0),
            override=style,
            dxfattribs={"layer": "A-DIMS"},
        ).render()
    for a, b in ((230, 3430), (3660, 5460), (5690, 8690)):
        msp.add_linear_dim(
            base=xy(-1200, a),
            p1=xy(0, a),
            p2=xy(0, b),
            angle=90,
            override=style,
            dxfattribs={"layer": "A-DIMS"},
        ).render()

    for label, (horizontal, at) in FLOOR_GRID.items():
        if horizontal:
            msp.add_line(xy(-2500, at), xy(12300, at), dxfattribs={"layer": "A-GRID"})
            centre = xy(-2900, at)
        else:
            msp.add_line(xy(at, -2500), xy(at, 9500), dxfattribs={"layer": "A-GRID"})
            centre = xy(at, -2900)
        msp.add_circle(centre, 300, dxfattribs={"layer": "A-GRID"})
        msp.add_text(label, height=200, dxfattribs={"layer": "A-GRID"}).set_placement(
            centre, align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER
        )

    def note(text, x, y, height=180):
        msp.add_text(text, height=height, dxfattribs={"layer": "A-TEXT"}).set_placement(xy(x, y))

    note("DOOR AND WINDOW SCHEDULE", 14000, -3000, 250)
    for x, head in (
        (14000, "S.NO."),
        (15000, "TYPE"),
        (16300, "SIZE (W X H)"),
        (18800, "SILL LEVEL"),
        (20600, "LINTEL LEVEL"),
    ):
        note(head, x, -2300)
    for i, (name, size, sill, lintel) in enumerate(FLOOR_SCHEDULE):
        y = -1700 + 550 * i
        for x, text in (
            (14150, str(i + 1)),
            (15000, name),
            (16300, size),
            (19100, sill),
            (20900, lintel),
        ):
            note(text, x, y)
    if title_in_paper:
        paper = doc.layout("Layout1")
        for a, b in (((0, 0), (420, 0)), ((420, 0), (420, 297)), ((420, 297), (0, 297))):
            paper.add_line(a, b, dxfattribs={"layer": "A-WALL"})  # a frame, never a wall
        paper.add_text("REV: R2", height=3, dxfattribs={"layer": "A-TEXT"}).set_placement((300, 20))
        paper.add_mtext(
            "FIRST FLOOR PLAN", dxfattribs={"layer": "A-TEXT", "char_height": 5}
        ).set_location((300, 40))
        stamp = doc.blocks.new("TBLOCK")
        stamp.add_text("DRG. NO.", height=3).set_placement((0, 0))
        stamp.add_attdef("DRGNO", (25, 0), dxfattribs={"height": 3})
        ref = paper.add_blockref("TBLOCK", (300, 30), dxfattribs={"layer": "A-TEXT"})
        ref.add_auto_attribs({"DRGNO": "SYN/A/301"})
    else:
        for i, text in enumerate(
            ("DRAWING TITLE: GROUND FLOOR PLAN", "DRG. NO.: SYN/A/201", "REV: R1", "SCALE: 1:100")
        ):
            note(text, 14000, 8000 + 450 * i, 200)
    doc.saveas(path)
    return path


# -- a structural foundation plan ----------------------------------------------------------------
#
# Drawn at exactly 1:100, millimetres y down from the plan origin. Four sloped F1 footings carry
# rectangular C1 columns; two block F2 footings carry circular C2 columns. All values invented.

#: Footing mark -> (length, breadth) drawn, and their centres.
FOUNDATION_FOOTINGS = {
    "F1": ((1500, 1500), [(1500, 1500), (7500, 1500), (1500, 7500), (7500, 7500)]),
    "F2": ((2000, 1800), [(13500, 1500), (13500, 7500)]),
}
#: Column mark -> (width, depth) or diameter, at the footing centres.
FOUNDATION_COLUMNS = {"C1": ((300, 450), "F1"), "C2": (450, "F2")}


def build_foundation_plan(
    path: Path,
    *,
    column_schedule: str = "rows",
    conflict: bool = False,
    column_layer: bool = True,
    footing_heading: str = "FOOTING SCHEDULE",
    footing_strokes: bool = False,
    unmarked: tuple[str, ...] = (),
) -> Path:
    """``column_schedule``: "rows" (one row per mark) or "across" (marks across the top, floor
    ranges down the side). ``conflict`` draws F2 1900 wide (its schedule says 1800).
    ``column_layer`` False draws the columns on the wall layer instead (no column layer).
    ``footing_heading``: the footing schedule's heading; ``footing_strokes`` draws that schedule
    as lines (an SHX font, no text); the footings of the marks in ``unmarked`` have no mark."""
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)
    foot = doc.add_ocg("S-FOOT")
    cols = doc.add_ocg("S-COLS" if column_layer else "A-WALL")
    text = doc.add_ocg("S-TEXT")
    dims = doc.add_ocg("S-DIMS")

    def pt(x: float, y: float) -> tuple[float, float]:
        return 60 + x / MM_PER_PT, 120 + y / MM_PER_PT

    def rect(cx, cy, w, d, layer, **kw):
        a, b = pt(cx - w / 2, cy - d / 2), pt(cx + w / 2, cy + d / 2)
        page.draw_rect(pymupdf.Rect(*a, *b), oc=layer, **kw)

    for mark, ((length, breadth), centres) in FOUNDATION_FOOTINGS.items():
        if conflict and mark == "F2":
            breadth = 1900
        for cx, cy in centres:
            rect(cx, cy, length, breadth, foot)
            if mark == "F1":
                rect(cx, cy, length + 200, breadth + 200, foot, dashes="[3 2] 0")  # PCC, hidden
                rect(cx, cy, 500, 500, foot)  # the top of the slope
            if mark not in unmarked:
                page.insert_text(pt(cx - 650, cy + 650), mark, fontsize=6, oc=text)
    for mark, (size, footing) in FOUNDATION_COLUMNS.items():
        for cx, cy in FOUNDATION_FOOTINGS[footing][1]:
            if isinstance(size, tuple):
                rect(cx, cy, *size, cols)
            else:
                page.draw_circle(pt(cx, cy), size / 2 / MM_PER_PT, oc=cols)
            page.insert_text(pt(cx + 350, cy - 350), mark, fontsize=6, oc=text)

    for value, x, y in ((6000, 1500, 9500), (6000, 7500, 9500), (4500, 1500, 10200)):
        a = pt(x, y)
        _dimension(page, dims, value, a[0], a[1], overshoot=0)
    for value, x, y in ((6000, 0, 10800), (3000, 9000, 10800)):
        a = pt(x, y)
        _dimension(page, dims, value, a[0], a[1], overshoot=0)
    page.insert_text((60, 100), "FOUNDATION PLAN", fontsize=10, oc=text)
    page.insert_text((900, 800), "SCALE 1:100", fontsize=8, oc=text)

    # Footing schedule: MARK, SIZE (L X B), D (overall), d (edge), reinforcement.
    def write(at, cell, size):
        if footing_strokes:
            if any(c.upper() in STROKE_FONT for c in cell):  # a dash draws nothing
                draw_strokes(page, cell, at[0], at[1], size * 0.7, oc=text)
        else:
            page.insert_text(at, cell, fontsize=size, oc=text)

    write((760, 100), footing_heading, 9)
    for x, head in (
        (760, "MARK"),
        (800, "SIZE (L X B)"),
        (880, "D"),
        (910, "d"),
        (940, "REINFORCEMENT"),
    ):
        write((x, 120), head, 7)
    rows = [
        ("F1", "1500 X 1500", "550", "300", "12 @ 150 C/C"),
        ("F2", "2000 X 1800", "450", "-", "16 @ 150 C/C"),
    ]
    for i, row in enumerate(rows):
        for x, cell in zip((760, 800, 880, 910, 940), row, strict=True):
            write((x, 140 + 16 * i), cell, 7)

    page.insert_text((760, 220), "COLUMN SCHEDULE", fontsize=9, oc=text)
    if column_schedule == "rows":
        for x, head in ((760, "MARK"), (800, "SIZE"), (880, "REINFORCEMENT")):
            page.insert_text((x, 240), head, fontsize=7, oc=text)
        for i, row in enumerate([("C1", "300 X 450", "4-16 + 2-12"), ("C2", "450 DIA", "6-16")]):
            for x, cell in zip((760, 800, 880), row, strict=True):
                page.insert_text((x, 260 + 16 * i), cell, fontsize=7, oc=text)
    else:
        page.insert_text((760, 240), "COLUMN", fontsize=7, oc=text)
        for x, mark in ((860, "C1"), (930, "C2")):
            page.insert_text((x, 240), mark, fontsize=7, oc=text)
        table = [
            ("FDN TO GF", "300 X 600", "450 DIA"),
            ("GF TO FF", "300 X 450", "450 DIA"),
            ("REINF", "4-16", "6-16"),
        ]
        for i, (label, a, b) in enumerate(table):
            y = 260 + 16 * i
            page.insert_text((760, y), label, fontsize=7, oc=text)
            page.insert_text((850, y), a, fontsize=7, oc=text)
            page.insert_text((920, y), b, fontsize=7, oc=text)

    path.write_bytes(doc.tobytes())
    doc.close()
    return path


def build_foundation_dxf_imperial(path: Path) -> Path:
    """A foundation plan DXF drafted in inches ($INSUNITS 1), its schedule in feet and inches:
    F1 5'-0" x 5'-0" footings carrying 12" x 18" C1 columns. All values invented."""
    import ezdxf

    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 1
    for name in ("S-FOOT", "S-COLS", "S-TEXT"):
        doc.layers.add(name)
    msp = doc.modelspace()
    for cx, cy in ((60, 60), (300, 60), (60, -180)):
        msp.add_lwpolyline(
            [(cx - 30, cy - 30), (cx + 30, cy - 30), (cx + 30, cy + 30), (cx - 30, cy + 30)],
            close=True,
            dxfattribs={"layer": "S-FOOT"},
        )
        msp.add_lwpolyline(
            [(cx - 6, cy - 9), (cx + 6, cy - 9), (cx + 6, cy + 9), (cx - 6, cy + 9)],
            close=True,
            dxfattribs={"layer": "S-COLS"},
        )
        msp.add_text("F1", height=4, dxfattribs={"layer": "S-TEXT"}).set_placement(
            (cx - 25, cy - 25)
        )
        msp.add_text("C1", height=4, dxfattribs={"layer": "S-TEXT"}).set_placement(
            (cx + 8, cy + 10)
        )
    lines = [
        ((400, 80), "FOOTING SCHEDULE"),
        ((400, 70), "MARK"),
        ((430, 70), "SIZE"),
        ((480, 70), "DEPTH"),
        ((400, 62), "F1"),
        ((430, 62), "5'-0\" X 5'-0\""),
        ((480, 62), "1'-6\""),
        ((400, 40), "COLUMN SCHEDULE"),
        ((400, 30), "MARK"),
        ((430, 30), "SIZE"),
        ((400, 22), "C1"),
        ((430, 22), '12" X 18"'),
    ]
    for (x, y), value in lines:
        msp.add_text(value, height=3, dxfattribs={"layer": "S-TEXT"}).set_placement((x, y))
    doc.saveas(path)
    return path


def build_reinforcement_dxf(path: Path) -> Path:
    """Schedules with reinforcement on a DXF that states no units and gives no scale (so only
    the schedules are read). Diameters written %%c (Ø), # and TOR; the footing bars under a
    two-tier header (REINFORCEMENT AT BOTTOM over ALONG L / ALONG B); columns, beams and slabs
    with their bars in split columns (MAIN BARS / TIES, TOP / BOTTOM / STIRRUPS, MAIN / DIST);
    zoned stirrups, rings on a circular column, an extra bar, a "-" cell; and a second column
    schedule with the marks across and the bars of each floor range. All values invented."""
    import ezdxf

    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 0
    doc.layers.add("S-TEXT")
    msp = doc.modelspace()

    def put(x: float, y: float, value: str, height: float = 2.5) -> None:
        msp.add_text(value, height=height, dxfattribs={"layer": "S-TEXT"}).set_placement((x, y))

    put(0, 200, "FOOTING SCHEDULE", 3.5)
    for x, head in ((0, "MARK"), (20, "SIZE (L X B)"), (52, "DEPTH")):
        put(x, 192, head)
    put(78, 193, "REINFORCEMENT AT BOTTOM")
    put(78, 188, "ALONG L")
    put(105, 188, "ALONG B")
    for y, cells in (
        (181, ("F3", "2500 X 1900", "500", "%%c12 @ 150 C/C", "%%c10 @ 200 C/C")),
        (175, ("F4", "1500 X 1500", "450", "%%c10 @ 150 C/C", "%%c10 @ 150 C/C")),
    ):
        for x, cell in zip((0, 20, 52, 78, 105), cells, strict=True):
            put(x, y, cell)

    put(0, 150, "COLUMN SCHEDULE", 3.5)
    for x, head in ((0, "MARK"), (20, "SIZE"), (50, "MAIN BARS"), (85, "TIES")):
        put(x, 143, head)
    for y, cells in (
        (136, ("C3", "300 X 600", "8-%%c16", "%%c8 @ 150 C/C")),
        (130, ("C4", "450 DIA", "6 NOS 16 TOR", "%%c8 RINGS @ 150 C/C")),
    ):
        for x, cell in zip((0, 20, 50, 85), cells, strict=True):
            put(x, y, cell)

    put(0, 110, "BEAM SCHEDULE", 3.5)
    for x, head in (
        (0, "MARK"),
        (20, "SIZE (B X D)"),
        (50, "TOP"),
        (95, "BOTTOM"),
        (125, "STIRRUPS"),
    ):
        put(x, 103, head)
    for y, cells in (
        (96, ("FB3", "230 X 450", "2-%%c12", "3-%%c16", "2L-%%c8 @ 150 C/C")),
        (90, ("FB4", "230 X 600", "2-#12 + 1-#16 EXTRA", "4-%%c16", "%%c8 @ 100/150 C/C")),
    ):
        for x, cell in zip((0, 20, 50, 95, 125), cells, strict=True):
            put(x, y, cell)

    put(0, 70, "SLAB SCHEDULE", 3.5)
    for x, head in ((0, "MARK"), (20, "THICKNESS"), (55, "MAIN"), (115, "DIST")):
        put(x, 63, head)
    for y, cells in (
        (56, ("S2", "150", "%%c10 @ 150 C/C", "%%c8 @ 200 C/C")),
        (50, ("S3", "125", "T10 @ 200 C/C BOTH WAYS", "-")),
    ):
        for x, cell in zip((0, 20, 55, 115), cells, strict=True):
            put(x, y, cell)

    # Marks across, floor ranges down, the bars of each range in the rows below it.
    put(300, 200, "COLUMN SCHEDULE", 3.5)
    put(300, 193, "COLUMN")
    put(340, 193, "C5")
    put(370, 193, "C6")
    for y, (label, c5, c6) in zip(
        (187, 181, 175, 169, 163, 157),
        (
            ("FDN TO GF", "300 X 450", "300 X 300"),
            ("MAIN BARS", "6-%%c16", "4-%%c16"),
            ("TIES", "%%c8 @ 150 C/C", "%%c8 @ 150 C/C"),
            ("GF TO FF", "300 X 450", "300 X 300"),
            ("MAIN BARS", "4-%%c16", "4-%%c12"),
            ("TIES", "%%c8 @ 150 C/C", "%%c8 @ 200 C/C"),
        ),
        strict=True,
    ):
        put(300, y, label)
        put(335, y, c5)
        put(365, y, c6)
    doc.saveas(path)
    return path


def reinforcement_pdf(folder: Path) -> Path:
    """``build_reinforcement_dxf`` converted as an uploaded DXF is: the PDF that is read."""
    from buildmetric.drawing.dxf import convert_dxf

    dxf = build_reinforcement_dxf(folder / "bars.dxf")
    pdf, info = convert_dxf(dxf.read_bytes())
    assert not info.exact  # no units stated: no scale, so only the schedules are read
    path = folder / "bars.pdf"
    path.write_bytes(pdf)
    return path


def build_framing_plan(
    path: Path,
    *,
    double_line: bool = True,
    beam_conflict: bool = False,
    slab_conflict: bool = False,
    with_opening: bool = True,
) -> Path:
    """Two-bay structural framing plan (2 x 4000 x 5000 c/c, scale 1:100):
    - 6 columns 300 x 300 on S-COLS (no footings)
    - 4 horizontal FB1 spans (3700 clear) & 3 vertical FB2 spans (4700 clear, rotated labels)
    - 2 slab bays S1 (when double_line: clear 4770 x 3770; with 1000 x 800 duct opening in bay 1)
    - BEAM SCHEDULE (FB1 230 x 450 slab 125; FB2 230 x 500 slab 125) and SLAB SCHEDULE (S1 125)
    ``beam_conflict`` draws beam bands 300 wide (schedule says 230); ``slab_conflict`` writes
    "S1 150 THK" inside bay 2 (schedule says 125). All numbers invented."""
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)
    cols = doc.add_ocg("S-COLS")
    beams = doc.add_ocg("S-BEAM")
    slabs = doc.add_ocg("S-SLAB")
    text = doc.add_ocg("S-TEXT")
    dims = doc.add_ocg("S-DIMS")

    def pt(x: float, y: float) -> tuple[float, float]:
        return 80 + x / MM_PER_PT, 140 + y / MM_PER_PT

    def rect(x0: float, y0: float, x1: float, y1: float, layer: int, **kw) -> None:
        page.draw_rect(pymupdf.Rect(*pt(x0, y0), *pt(x1, y1)), oc=layer, **kw)

    def line(x0: float, y0: float, x1: float, y1: float, layer: int) -> None:
        page.draw_line(pt(x0, y0), pt(x1, y1), oc=layer)

    xs = (0.0, 4000.0, 8000.0)
    ys = (0.0, 5000.0)
    for cx in xs:
        for cy in ys:
            rect(cx - 150, cy - 150, cx + 150, cy + 150, cols)
            page.insert_text(pt(cx + 200, cy - 200), "C1", fontsize=6, oc=text)

    if double_line:
        bw = 300.0 if beam_conflict else 230.0
        hw = bw / 2
        # Beam face bands run continuously; columns trim clear spans & inner faces bound slabs.
        for cy in ys:
            line(-hw, cy - hw, 8000 + hw, cy - hw, beams)
            line(-hw, cy + hw, 8000 + hw, cy + hw, beams)
            for xmid in (2000.0, 6000.0):
                page.insert_text(pt(xmid - 150, cy - hw - 180), "FB1", fontsize=6, oc=text)
        for cx in xs:
            line(cx - hw, -hw, cx - hw, 5000 + hw, beams)
            line(cx + hw, -hw, cx + hw, 5000 + hw, beams)
            page.insert_text(pt(cx - hw - 180, 2500), "FB2", fontsize=6, rotate=90, oc=text)
    else:
        for cy in ys:
            for ax, bx in ((0.0, 4000.0), (4000.0, 8000.0)):
                line(ax, cy, bx, cy, beams)
                page.insert_text(pt((ax + bx) / 2 - 150, cy - 180), "FB1", fontsize=6, oc=text)
        for cx in xs:
            line(cx, 0.0, cx, 5000.0, beams)
            page.insert_text(pt(cx - 180, 2500), "FB2", fontsize=6, rotate=90, oc=text)

    # Bay 1 interior opening (1000 x 800 duct, crossed diagonally).
    if with_opening:
        ox0, oy0, ox1, oy1 = 1500.0, 1500.0, 2500.0, 2300.0
        rect(ox0, oy0, ox1, oy1, slabs)
        line(ox0, oy0, ox1, oy1, slabs)
        line(ox0, oy1, ox1, oy0, slabs)
        page.insert_text(pt(1750, 1950), "DUCT", fontsize=5, oc=text)
    page.insert_text(pt(1800, 3500), "S1", fontsize=7, oc=text)
    page.insert_text(pt(5800, 2500), "S1", fontsize=7, oc=text)
    if slab_conflict:
        page.insert_text(pt(5600, 2900), "150 THK", fontsize=6, oc=text)

    for value, x, y in (
        (4000, 0, 6200),
        (4000, 4000, 6200),
        (8000, 0, 6800),
        (4000, 0, 7400),
        (5000, 9000, 0),
    ):
        a = pt(x, y)
        _dimension(page, dims, value, a[0], a[1], overshoot=0)

    page.insert_text((80, 110), "FIRST FLOOR FRAMING PLAN", fontsize=10, oc=text)
    page.insert_text((900, 800), "SCALE 1:100", fontsize=8, oc=text)

    page.insert_text((760, 100), "BEAM SCHEDULE", fontsize=9, oc=text)
    for x, head in (
        (760, "MARK"),
        (810, "SIZE (B X D)"),
        (890, "SLAB"),
        (940, "REINFORCEMENT"),
    ):
        page.insert_text((x, 120), head, fontsize=7, oc=text)
    b_rows = [
        ("FB1", "230 X 450", "125", "3-16 + 2-12"),
        ("FB2", "230 X 500", "125", "4-16 + 2-12"),
    ]
    for i, row in enumerate(b_rows):
        for x, cell in zip((760, 810, 890, 940), row, strict=True):
            page.insert_text((x, 140 + 16 * i), cell, fontsize=7, oc=text)

    page.insert_text((760, 220), "SLAB SCHEDULE", fontsize=9, oc=text)
    for x, head in ((760, "MARK"), (820, "THICKNESS"), (890, "REINFORCEMENT")):
        page.insert_text((x, 240), head, fontsize=7, oc=text)
    for x, cell in zip((760, 820, 890), ("S1", "125 THK", "10 @ 150 C/C"), strict=True):
        page.insert_text((x, 260), cell, fontsize=7, oc=text)

    path.write_bytes(doc.tobytes())
    doc.close()
    return path


def build_plinth_beam_dxf_imperial(path: Path) -> Path:
    """Single-line plinth beams on S-BEAM with a PLINTH BEAM SCHEDULE in inches (PB1 9\" X 15\")
    and a slab S1 5\" THK in feet-and-inch CAD units ($INSUNITS 1). All values invented."""
    import ezdxf

    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 1
    for name in ("S-COLS", "S-BEAM", "S-TEXT"):
        doc.layers.add(name)
    msp = doc.modelspace()
    # Two 12" x 12" columns at x=0 and x=156" (clear span = 144" = 3658 mm).
    for cx in (0.0, 156.0):
        msp.add_lwpolyline(
            [(cx - 6, -6), (cx + 6, -6), (cx + 6, 6), (cx - 6, 6)],
            close=True,
            dxfattribs={"layer": "S-COLS"},
        )
    msp.add_line((0.0, 0.0), (156.0, 0.0), dxfattribs={"layer": "S-BEAM"})
    msp.add_text("PB1", height=4, dxfattribs={"layer": "S-TEXT"}).set_placement((70, 12))
    lines = [
        ((300, 80), "PLINTH BEAM SCHEDULE"),
        ((300, 70), "MARK"),
        ((340, 70), "SIZE"),
        ((300, 62), "PB1"),
        ((340, 62), '9" X 15"'),
    ]
    for (x, y), val in lines:
        msp.add_text(val, height=3, dxfattribs={"layer": "S-TEXT"}).set_placement((x, y))
    doc.saveas(path)
    return path


def build_schedule_sheet(path: Path, rows=None) -> Path:
    """A door and window schedule on a sheet of its own (no plan). ``rows``: tag, size (W X H),
    sill cell and lintel cell of each type; the sample floor plan's when not given."""
    from buildmetric.samples import plan

    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    page.insert_text((80, 60), "DOOR AND WINDOW SCHEDULE", fontsize=8)
    heads = ("S.NO.", "TYPE", "SIZE (W X H)", "SILL LEVEL", "LINTEL LEVEL")
    for x, head in zip((80, 115, 160, 240, 295), heads, strict=True):
        page.insert_text((x, 85), head, fontsize=6)
    for i, (tag, size, sill, lintel) in enumerate(rows or plan.SCHEDULE):
        cells = (str(i + 1), tag, size, sill, lintel)
        for x, cell in zip((85, 115, 160, 250, 303), cells, strict=True):
            page.insert_text((x, 105 + 16 * i), cell, fontsize=6)
    path.write_bytes(doc.tobytes())
    doc.close()
    return path
