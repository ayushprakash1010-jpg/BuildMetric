"""Structural schedules on structural drawings: footings, columns, beams and slabs.

A footing schedule gives each mark its size (L x B in one cell, or in columns of their own) and
depth; a sloped footing has an overall depth D and an edge depth d. A column schedule gives each
mark b x d or a diameter, either one row per mark or, as many Indian sheets do, the marks across
the top and the floor ranges down the side (one size per mark and range). Beam schedules give mark
b x d (and slab thickness or ground-beam status where noted); slab schedules give mark and
thickness. Sizes may be in millimetres, metres or feet and inches. Cells under a reinforcement
header (REINFORCEMENT, MAIN BARS, TIES, TOP, BOTTOM, ALONG L, ...), and the reinforcement rows
of a schedule with the marks across, are read as bars (``rebar.py``). A value the schedule does
not give stays None: nothing is assumed here, and nothing is computed.
"""

from __future__ import annotations

import itertools
import math
import re
import statistics
from collections import defaultdict

from buildmetric.drawing.groups import RowTags, first_tag, join_wrapped, several_tags
from buildmetric.drawing.models import (
    BarCallout,
    BeamScheduleRow,
    Box,
    ColumnScheduleRow,
    FootingScheduleRow,
    SlabScheduleRow,
    StructuralSchedule,
    TranscribedRow,
)
from buildmetric.drawing.patterns import parse_imperial_mm, parse_size, plain_text
from buildmetric.drawing.pdf import Span
from buildmetric.drawing.rebar import is_imperial, is_reinforcement_header, parse_reinforcement

#: Structural marks: F1, CF2, C1A, C-3, PF4, FB1, PB1, S1, SL2.
MARK_RE = re.compile(r"[A-Z]{1,3}-?\d{1,3}[A-Z]?")
_FOOTING_HEAD = re.compile(r"FOOTING|FOUNDATION", re.I)
_COLUMN_HEAD = re.compile(r"COLUMN", re.I)
_BEAM_HEAD = re.compile(r"BEAM", re.I)
_SLAB_HEAD = re.compile(r"SLAB", re.I)
_SLAB_PREFIXES = {"S", "SL", "CS", "SS", "BS", "PS", "WS", "OS", "RS"}
#: "1500 X 1800 X 450": L x B x depth in one cell.
_THREE = re.compile(r"(\d{3,5})\s*[Xx×]\s*(\d{3,5})\s*[Xx×]\s*(\d{3,5})")
#: Inches only: 12" X 18" (sizes in feet-and-inch schedules) or 5" (slab thickness).
_INCHES = re.compile(r"""(\d{1,3}(?:\.\d+)?)\s*(?:"|'')\s*[Xx×]\s*(\d{1,3}(?:\.\d+)?)\s*(?:"|'')""")
_INCH_ONLY = re.compile(r"""(\d{1,3}(?:\.\d+)?)\s*(?:"|'')\s*""")


def _pair(text: str) -> tuple[int, int] | None:
    """A written size in mm: millimetres ("230mm X 450mm"), metres, feet and inches, or inches."""
    cleaned = re.sub(r"\s*mm\b", "", plain_text(text).strip(), flags=re.I)
    found = parse_size(cleaned)
    if found is not None:
        return found
    m = _INCHES.fullmatch(cleaned)
    if m:
        return round(float(m.group(1)) * 25.4), round(float(m.group(2)) * 25.4)
    return None


#: Diameters: "450 DIA", "DIA 450", "Ø450", "450Ø", "450 DIAMETER" (100 mm and more, so a
#: reinforcement note "16Ø" is not a column).
_DIAMETER = re.compile(
    r"(?:(?:DIA(?:METER)?\.?|[ØΦ])\s*(\d{3,4})|(\d{3,4})\s*(?:MM\s*)?(?:DIA(?:METER)?\.?|[ØΦ]))",
    re.I,
)


def normal_mark(text: str) -> str:
    """A mark as compared between plan and schedule: "C-1" and "C1" are the same mark."""
    return plain_text(text).upper().replace("-", "").replace(" ", "")


def is_mark(text: str) -> bool:
    return MARK_RE.fullmatch(plain_text(text).strip().upper()) is not None


def parse_inline_size(text: str) -> tuple[int, int] | None:
    """A written size pair in mm: millimetres, metres, feet and inches, or inches alone."""
    return _pair(text)


def mark_family(mark: str) -> str | None:
    """footing (F1, CF2), beam (B1, FB1, PB1), slab (S1, SL1), column (C1, C2A), else None."""
    prefix = re.match(r"[A-Z]+", mark)
    if prefix is None:
        return None
    letters = prefix.group(0)
    if letters.endswith("B") or letters == "BM":
        return "beam"
    if letters in _SLAB_PREFIXES:
        return "slab"
    if "F" in letters:
        return "footing"
    if letters.startswith("C") or letters in {"PC", "SC"}:
        return "column"
    return None


def find_structural_schedules(spans: list[Span]) -> list[StructuralSchedule]:
    schedules: list[StructuralSchedule] = []
    patterns = (
        ("footing", _FOOTING_HEAD),
        ("column", _COLUMN_HEAD),
        ("beam", _BEAM_HEAD),
        ("slab", _SLAB_HEAD),
    )
    for heading in spans:
        text = plain_text(heading.text).upper()
        if not heading.horizontal or "SCHEDULE" not in text:
            continue
        hits = [(m.start(), kind) for kind, pat in patterns if (m := pat.search(text)) is not None]
        if not hits:
            continue
        _, kind = min(hits, key=lambda item: item[0])
        schedule = _read(heading, spans, kind)
        if schedule is not None:
            schedules.append(schedule)
    return schedules


# ------------------------------------------------------------------------------------------


def _read(heading: Span, spans: list[Span], kind: str) -> StructuralSchedule | None:
    unit = max(heading.height, 1.0)
    reach = max(3 * heading.width, 40 * unit)
    region = [
        s
        for s in spans
        if s is not heading
        and s.horizontal
        and heading.y0 - 1 <= s.y0 <= heading.y1 + 40 * unit
        and heading.x0 - reach <= s.cx <= heading.x1 + reach
    ]
    region = join_wrapped(region)
    names = _row_marks(region, kind)
    marks = [s for s in region if s in names]
    if not marks:
        return None
    down = _nearest_group(heading, marks, key=lambda s: s.x0, tol=0.8 * unit, unit=unit)
    if any(len(names.of[id(s)]) != 1 for s in marks):
        # A centred cell for several marks lines up with the others by its middle.
        middle = _nearest_group(heading, marks, key=lambda s: s.cx, tol=0.8 * unit, unit=unit)
        down = max(down, middle, key=len)
    across = _nearest_group(heading, marks, key=lambda s: s.cy, tol=0.5 * unit, unit=unit)
    if kind == "column" and len(across) >= 2 and len(across) > len(down):
        return _read_transposed(heading, region, sorted(across, key=lambda s: s.cx), names, unit)
    if not down:
        return None
    return _read_rows(heading, region, sorted(down, key=lambda s: s.cy), names, kind, unit)


def _row_marks(region: list[Span], kind: str) -> RowTags:
    """The cells that name the mark of a row, or several (each of the schedule's kind); none for
    a cell that starts with one and goes on otherwise, with something beside it."""
    names = RowTags()
    for s in region:
        if is_mark(s.text):
            if _matches_schedule_kind(normal_mark(s.text), kind):
                names.of[id(s)] = [normal_mark(s.text)]
            continue
        first = first_tag(s.text)
        if first is None or not _matches_schedule_kind(normal_mark(first), kind):
            continue
        marks = [normal_mark(tag) for tag in several_tags(s.text) or []]
        if marks and all(_matches_schedule_kind(mark, kind) for mark in marks):
            names.of[id(s)] = marks
        elif any(o.x0 >= s.x1 and abs(o.cy - s.cy) <= 0.8 * max(s.height, 1.0) for o in region):
            names.of[id(s)] = []
    return names


def _nearest_group(heading: Span, spans: list[Span], key, tol: float, unit: float) -> list[Span]:
    """The largest group of marks aligned on ``key`` whose first mark sits just below the
    heading (marks of the plan nearby are not the table's); the nearest of equal groups."""
    ordered = sorted(spans, key=key)
    groups = [[ordered[0]]]
    for s in ordered[1:]:
        if key(s) - key(groups[-1][-1]) <= tol:
            groups[-1].append(s)
        else:
            groups.append([s])

    def gap(group: list[Span]) -> float:
        return min(s.y0 for s in group) - heading.y1

    near = [g for g in groups if -unit <= gap(g) <= 25 * unit]
    if not near:
        return []
    return max(near, key=lambda g: (len(g), -gap(g)))


def _rows_kept(heading: Span, rows: list[Span], unit: float) -> list[Span]:
    """The rows of the table: from just below the heading to the first large gap."""
    if rows[0].y0 - heading.y1 > 25 * unit:
        return []
    gaps = [b.cy - a.cy for a, b in itertools.pairwise(rows)]
    pitch = statistics.median(gaps) if gaps else 2.5 * rows[0].height
    kept = [rows[0]]
    for gap, row in zip(gaps, rows[1:], strict=False):
        if gap > 3 * pitch:
            break
        kept.append(row)
    return kept


def _read_rows(
    heading: Span, region: list[Span], rows: list[Span], names: RowTags, kind: str, unit: float
) -> StructuralSchedule | None:
    kept = _rows_kept(heading, rows, unit)
    if not kept:
        return None
    names.settle(kept)
    gaps = [b.cy - a.cy for a, b in itertools.pairwise(kept)]
    pitch = statistics.median(gaps) if gaps else 2.5 * kept[0].height
    first_top = min(s.y0 for s in kept)
    headers = [
        s
        for s in region
        if heading.y1 - 1 <= s.cy <= first_top
        and not is_mark(s.text)
        and s not in names
        and s.cx > kept[0].x1
        and "SCHEDULE" not in plain_text(s.text).upper()
    ]
    fields = {id(h): _field(h.text, kind, headers) for h in headers}
    columns = [h for h in headers if fields[id(h)] is not None]
    # A header of bars under a wider one ("ALONG L" under "BOTTOM MESH") says both.
    contexts = {
        id(h): _header_context(h, headers, unit) for h in headers if fields[id(h)] == "rebar"
    }
    # Cells go to the lowest header of bars: not to "REINFORCEMENT" over "ALONG L" / "ALONG B".
    spanning = {
        id(h)
        for h in headers
        if fields[id(h)] == "rebar"
        and any(
            fields[id(o)] == "rebar" and h is not o and id(h) in _spanned_by(o, headers, unit)
            for o in headers
        )
    }
    leaves = [h for h in headers if id(h) not in spanning]
    used = [heading, *headers, *kept]
    footings: list[FootingScheduleRow] = []
    column_rows: list[ColumnScheduleRow] = []
    beams: list[BeamScheduleRow] = []
    slabs: list[SlabScheduleRow] = []
    on_ground_heading = bool(re.search(r"PLINTH|TIE|GRADE|GROUND", plain_text(heading.text), re.I))
    # A cell starts before the last header ends (text further right is a table beside this one).
    right = max((h.x1 for h in headers), default=math.inf) + unit
    bands = {
        id(mark): [
            s
            for s in region
            if abs(s.cy - mark.cy) <= pitch / 2
            and s is not mark
            and s.cx > mark.x1
            and s.x0 <= right
        ]
        for mark in kept
    }
    imperial = any(is_imperial(s.text) for s in [*headers, *itertools.chain(*bands.values())])
    for mark in kept:
        cells: dict[str, Span] = {}
        bars: dict[int, list[Span]] = defaultdict(list)
        for s in bands[id(mark)]:
            if columns:
                # The nearest header of any kind: a cell under REINFORCEMENT is not a size.
                header = min(leaves, key=lambda h: abs(h.cx - s.cx))
                field = fields[id(header)]
                if field == "rebar":
                    bars[id(header)].append(s)
                elif field is not None and field not in cells:
                    cells[field] = s
            elif kind == "slab" and "thickness" not in cells and _length(s) is not None:
                cells["thickness"] = s
            elif "size" not in cells and _looks_like_size(s.text):
                cells["size"] = s
        bar_spans = list(itertools.chain(*bars.values()))
        used += [*cells.values(), *bar_spans]
        box = _box([mark, *cells.values(), *bar_spans])
        by_header = {id(h): h for h in headers}
        for tag in names.of[id(mark)]:
            row: FootingScheduleRow | ColumnScheduleRow | BeamScheduleRow | SlabScheduleRow
            if kind == "footing":
                row = _footing_row(tag, cells, box)
                footings.append(row)
            elif kind == "column":
                row = _column_row(tag, cells, box, None)
                column_rows.append(row)
            elif kind == "beam":
                row = _beam_row(tag, cells, box, on_ground=on_ground_heading)
                beams.append(row)
            else:
                row = _slab_row(tag, cells, box)
                slabs.append(row)
            for key in sorted(bars, key=lambda k: by_header[k].cx):
                callouts, findings = _read_bars(bars[key], contexts[key], imperial)
                row.reinforcement += callouts
                row.notes += findings
    return StructuralSchedule(
        kind=kind,  # type: ignore[arg-type]
        heading=heading.text,
        bbox=_box(used),
        footings=footings,
        columns=column_rows,
        beams=beams,
        slabs=slabs,
        grouped=names.grouped,
        unread=names.unread,
    )


def _read_transposed(
    heading: Span, region: list[Span], marks: list[Span], names: RowTags, unit: float
) -> StructuralSchedule | None:
    """Marks across the top; each row below: a floor range at the left, a size under each
    mark. A row labelled with bars (MAIN BARS, TIES, REINF) gives the bars of each mark in the
    floor range above it (of every range, when it comes before them)."""
    names.settle(marks)
    top = max(m.y1 for m in marks)
    spacing = statistics.median(b.cx - a.cx for a, b in itertools.pairwise(marks))
    below = sorted((s for s in region if s.y0 >= top - 0.5), key=lambda s: s.cy)
    bands: list[list[Span]] = []
    for s in below:
        if bands and abs(s.cy - bands[-1][0].cy) <= 0.6 * unit:
            bands[-1].append(s)
        else:
            bands.append([s])
    imperial = any(is_imperial(s.text) for s in below)
    rows: list[ColumnScheduleRow] = []
    latest: dict[str, ColumnScheduleRow] = {}  # mark -> its row of the range above
    before_ranges: dict[str, list[tuple[list[BarCallout], list[str], Box]]] = defaultdict(list)
    used = [heading, *marks]
    last_cy = top
    for band in bands:
        if band[0].cy - last_cy > 12 * unit:
            break
        left = _row_label(band, marks, spacing)
        label = " ".join(s.text for s in left).strip()
        found = False
        if label and is_reinforcement_header(label):
            for mark in marks:
                cells = [s for s in band if s not in left and abs(s.cx - mark.cx) <= spacing / 2]
                if not cells:
                    continue
                for tag in names.of[id(mark)]:
                    callouts, findings = _read_bars(cells, label, imperial)
                    if tag in latest:
                        row = latest[tag]
                        row.reinforcement += callouts
                        row.notes += findings
                        row.bbox = _box_union(row.bbox, _box(cells))
                    else:
                        before_ranges[tag].append((callouts, findings, _box(cells)))
                used += cells
                found = True
        else:
            for mark in marks:
                cell = min(band, key=lambda s: abs(s.cx - mark.cx))
                if abs(cell.cx - mark.cx) > spacing / 2 or not _looks_like_size(cell.text):
                    continue
                for tag in names.of[id(mark)]:
                    row = _column_row(tag, {"size": cell}, _box([mark, cell]), label or None)
                    if row.width_mm or row.diameter_mm:
                        rows.append(row)
                        latest[row.tag] = row
                        used.append(cell)
                        found = True
        if found:
            last_cy = band[0].cy
    for row in rows:
        for callouts, findings, box in before_ranges.get(row.tag, []):
            row.reinforcement = [*callouts, *row.reinforcement]
            row.notes += findings
            row.bbox = _box_union(row.bbox, box)
    if not rows:
        return None
    return StructuralSchedule(
        kind="column",
        heading=heading.text,
        bbox=_box(used),
        columns=rows,
        transposed=True,
        grouped=names.grouped,
        unread=names.unread,
    )


# ------------------------------------------------------------------------------------------
# Headers and cells


def _row_label(band: list[Span], marks: list[Span], spacing: float) -> list[Span]:
    """The label of a row of a schedule with the marks across: the text just left of the first
    mark's column and under none of them, not the text of a table beside it on the same line."""
    candidates = sorted(
        (
            s
            for s in band
            if s.cx < marks[0].cx and min(abs(s.cx - m.cx) for m in marks) > spacing / 2
        ),
        key=lambda s: -s.x1,
    )
    edge = marks[0].cx - spacing / 2
    left: list[Span] = []
    for s in candidates:
        if edge - s.x1 > spacing:
            break
        left.append(s)
        edge = min(edge, s.x0)
    return sorted(left, key=lambda s: s.x0)


def _matches_schedule_kind(mark: str, kind: str) -> bool:
    fam = mark_family(mark)
    if fam == kind:
        return True
    prefix = re.match(r"[A-Z]+", mark)
    letters = prefix.group(0) if prefix else ""
    if kind == "beam":
        return "B" in letters
    if kind == "slab":
        return "S" in letters and not letters.endswith("F")
    return False


_HEADER_UNIT = re.compile(r"\s*\((?:MM|M|CM|FT|IN|INCHES)\)\s*$", re.I)


def _strip_header_unit(text: str) -> str:
    return _HEADER_UNIT.sub("", plain_text(text).strip()).strip()


def _spanned_by(header: Span, headers: list[Span], unit: float) -> set[int]:
    """The headers above ``header`` that span it (ids)."""
    return {
        id(h)
        for h in headers
        if h is not header
        and h.cy < header.cy - 0.5 * unit
        and h.x0 - unit <= header.cx <= h.x1 + unit
    }


def _header_context(header: Span, headers: list[Span], unit: float) -> str:
    """A header with the wider headers above it that span it ("BOTTOM MESH" over "ALONG L")."""
    ids = _spanned_by(header, headers, unit)
    above = [h for h in headers if id(h) in ids]
    return " ".join(h.text for h in [*sorted(above, key=lambda h: h.cy), header])


def _read_bars(
    spans: list[Span], context: str, imperial: bool
) -> tuple[list[BarCallout], list[str]]:
    """The bars of one cell (its text pieces in reading order)."""
    ordered = sorted(spans, key=lambda s: (round(s.cy / max(s.height, 1.0)), s.x0))
    text = " ".join(s.text for s in ordered)
    return parse_reinforcement(text, context=context, imperial=imperial, bbox=_box(ordered))


def _field(text: str, kind: str, headers: list[Span]) -> str | None:
    raw = _strip_header_unit(text)
    t = raw.upper()
    if is_reinforcement_header(raw):
        return "rebar"
    if kind == "footing":
        if "SIZE" in t or re.fullmatch(r"L\s*[X×]\s*B", t):
            return "size"
        if "EDGE" in t or raw == "d":
            return "edge"
        if re.search(r"CENTRE|CENTER|OVERALL|TOTAL", t):
            return "total"
        if t in {"L", "LENGTH"} or t.startswith("LENGTH"):
            return "length"
        if t in {"B", "W", "BREADTH", "WIDTH"} or t.startswith(("BREADTH", "WIDTH")):
            return "breadth"
        if raw == "D":
            # D beside a d column is the overall depth; alone it is the depth.
            return "total" if any(_strip_header_unit(h.text) == "d" for h in headers) else "depth"
        if re.search(r"DEPTH|THICK", t):
            return "depth"
        return None
    if kind == "beam":
        if "SIZE" in t or re.fullmatch(r"[BW]\s*[X×]\s*D", t):
            return "size"
        if "SLAB" in t:
            return "slab_thickness"
        if t in {"B", "W", "WIDTH", "BREADTH"} or t.startswith(("WIDTH", "BREADTH")):
            return "width"
        if t in {"D", "DEPTH"} or t.startswith("DEPTH"):
            return "depth"
        if re.search(r"LOCATION|TYPE|LEVEL|REMARK", t):
            return "location"
        return None
    if kind == "slab":
        if t in {"T", "D", "THK", "THICKNESS", "DEPTH"} or re.search(r"THICK|THK|DEPTH", t):
            return "thickness"
        return None
    if "SIZE" in t:
        return "size"
    if re.search(r"DIA|Ø|Φ", t):
        return "diameter"
    if t in {"B", "W", "WIDTH", "BREADTH"} or t.startswith(("WIDTH", "BREADTH")):
        return "width"
    if t in {"D", "DEPTH"} or t.startswith("DEPTH"):
        return "depth"
    return None


def _looks_like_size(text: str) -> bool:
    t = plain_text(text)
    return bool(_pair(t) or _THREE.search(t) or _DIAMETER.search(t))


def _length(cell: Span | None) -> int | None:
    """One length in mm: "450", "125 THK", "0.45" (metres), "1'-6"" or 5" (feet/inches)."""
    if cell is None:
        return None
    t = plain_text(cell.text).strip().upper()
    t = re.sub(r"\s*(?:MM|THICKNESS|THICK|THK)\b\.?", "", t).strip()
    if re.fullmatch(r"\d{2,5}", t):
        return int(t)
    if re.fullmatch(r"\d{1,2}\.\d{1,3}\s*M?", t):
        return round(float(t.rstrip("M ")) * 1000)
    if (inch := _INCH_ONLY.fullmatch(t)) is not None:
        return round(float(inch.group(1)) * 25.4)
    return parse_imperial_mm(t)


def _footing_row(tag: str, cells: dict[str, Span], box) -> FootingScheduleRow:
    row = FootingScheduleRow(tag=tag, bbox=box)
    size = cells.get("size")
    if size is not None:
        text = plain_text(size.text)
        three = _THREE.search(text)
        if three:
            row.length_mm, row.breadth_mm, row.depth_mm = (int(g) for g in three.groups())
        elif (pair := _pair(text)) is not None:
            row.length_mm, row.breadth_mm = pair
        else:
            row.notes.append(f"Size '{size.text}' not read.")
    row.length_mm = row.length_mm or _length(cells.get("length"))
    row.breadth_mm = row.breadth_mm or _length(cells.get("breadth"))
    edge, total = _length(cells.get("edge")), _length(cells.get("total"))
    depth = _length(cells.get("depth"))
    if edge is not None:
        row.depth_mm, row.total_depth_mm = edge, total
    elif depth is not None:
        row.depth_mm = depth
    elif total is not None:
        row.depth_mm = total
    if row.length_mm is None or row.breadth_mm is None:
        row.notes.append(f"Footing {tag}: size not read from the schedule.")
    if row.depth_mm is None:
        row.notes.append(f"Footing {tag}: depth not read from the schedule.")
    return row


def _column_row(tag: str, cells: dict[str, Span], box, levels: str | None) -> ColumnScheduleRow:
    row = ColumnScheduleRow(tag=tag, bbox=box, levels=levels)
    size = cells.get("size")
    if size is not None:
        text = plain_text(size.text)
        dia = _DIAMETER.search(text)
        if dia:
            row.diameter_mm = int(dia.group(1) or dia.group(2))
        elif (pair := _pair(text)) is not None:
            row.width_mm, row.depth_mm = pair
        else:
            row.notes.append(f"Size '{size.text}' not read.")
    if "diameter" in cells and row.diameter_mm is None:
        dia = _DIAMETER.search(plain_text(cells["diameter"].text))
        row.diameter_mm = int(dia.group(1) or dia.group(2)) if dia else _length(cells["diameter"])
    row.width_mm = row.width_mm or _length(cells.get("width"))
    row.depth_mm = row.depth_mm or _length(cells.get("depth"))
    if row.diameter_mm is None and (row.width_mm is None or row.depth_mm is None):
        row.notes.append(f"Column {tag}: size not read from the schedule.")
    return row


def _beam_row(tag: str, cells: dict[str, Span], box, *, on_ground: bool) -> BeamScheduleRow:
    loc = plain_text(cells["location"].text).upper() if "location" in cells else ""
    ground = on_ground or bool(re.search(r"PLINTH|TIE|GRADE|GROUND", loc))
    row = BeamScheduleRow(tag=tag, bbox=box, on_ground=ground)
    size = cells.get("size")
    if size is not None:
        text = plain_text(size.text)
        if (pair := _pair(text)) is not None:
            row.width_mm, row.depth_mm = pair
        else:
            row.notes.append(f"Size '{size.text}' not read.")
    row.width_mm = row.width_mm or _length(cells.get("width"))
    row.depth_mm = row.depth_mm or _length(cells.get("depth"))
    slab_thk = _length(cells.get("slab_thickness"))
    if slab_thk is not None:
        row.slab_thickness_mm = slab_thk
    if row.width_mm is None or row.depth_mm is None:
        row.notes.append(f"Beam {tag}: size not read from the schedule.")
    return row


def _slab_row(tag: str, cells: dict[str, Span], box) -> SlabScheduleRow:
    row = SlabScheduleRow(tag=tag, bbox=box)
    row.thickness_mm = _length(cells.get("thickness"))
    if row.thickness_mm is None:
        row.notes.append(f"Slab {tag}: thickness not read from the schedule.")
    return row


def _box(spans: list[Span]):
    return (
        min(s.x0 for s in spans),
        min(s.y0 for s in spans),
        max(s.x1 for s in spans),
        max(s.y1 for s in spans),
    )


def _box_union(a: Box, b: Box) -> Box:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


# ------------------------------------------------------------------------------------------
# Rows transcribed by AI and accepted by a person


#: A note on every bar read from a transcribed row: the bars drafted from it carry it.
TRANSCRIBED_BARS_NOTE = "Read by AI from the schedule: check the bar notation."
_KINDS: dict[str, str] = {
    "footing": "footings",
    "column": "columns",
    "beam": "beams",
    "slab": "slabs",
}

Row = FootingScheduleRow | ColumnScheduleRow | BeamScheduleRow | SlabScheduleRow


def row_from_cells(row: TranscribedRow) -> Row:
    """A transcribed row read by the same code as a row found on the page: sizes by the size and
    length readers (millimetres, metres, feet and inches), bars by ``parse_reinforcement``. What
    does not parse is noted on the row, never guessed."""
    box = row.box
    cells = {
        field: Span(text, box[0], box[1], box[2], box[3], "", 1.0, True)
        for field, text in row.cells.items()
    }
    tag = normal_mark(row.tag)
    out: Row
    if row.schedule == "footing":
        out = _footing_row(tag, cells, box)
    elif row.schedule == "column":
        out = _column_row(tag, cells, box, row.levels)
    elif row.schedule == "beam":
        out = _beam_row(tag, cells, box, on_ground=False)
    else:
        out = _slab_row(tag, cells, box)
    imperial = row.imperial or any(is_imperial(text) for text in row.cells.values())
    for bars in row.bars:
        callouts, findings = parse_reinforcement(
            bars.text, context=bars.heading, imperial=imperial, bbox=box
        )
        for callout in callouts:
            callout.notes.append(TRANSCRIBED_BARS_NOTE)
        out.reinforcement += callouts
        out.notes += findings
    out.review_note = row.review_note
    return out


def with_transcribed(
    schedules: list[StructuralSchedule], rows: list[TranscribedRow]
) -> list[StructuralSchedule]:
    """The schedules read on the page, with the transcribed rows: a mark transcribed replaces the
    rows the reader found for that mark in a schedule of the same kind (a person accepted the
    transcription because that reading was missing or incomplete)."""
    if not rows:
        return schedules
    marks = {(r.schedule, normal_mark(r.tag)) for r in rows}
    out: list[StructuralSchedule] = []
    for schedule in schedules:
        attr = _KINDS[schedule.kind]
        kept = [r for r in getattr(schedule, attr) if (schedule.kind, r.tag) not in marks]
        out.append(schedule.model_copy(update={attr: kept}))
    by_kind: dict[str, list[TranscribedRow]] = defaultdict(list)
    for row in rows:
        by_kind[row.schedule].append(row)
    for kind, found in by_kind.items():
        parsed = [row_from_cells(r) for r in found]
        box = found[0].box
        for r in found[1:]:
            box = _box_union(box, r.box)
        out.append(
            StructuralSchedule(
                kind=kind,  # type: ignore[arg-type]
                heading=f"{kind.upper()} SCHEDULE (transcribed by AI, accepted by a person)",
                bbox=box,
                **{_KINDS[kind]: parsed},
            )
        )
    return out
