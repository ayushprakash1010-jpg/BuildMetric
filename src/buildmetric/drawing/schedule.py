"""Door/window schedule tables.

A schedule is found from its heading ("DOOR AND WINDOW SCHEDULE", "SCHEDULE OF OPENINGS", ...).
Its rows are the tag + size pairs that sit below the heading in one aligned column. Sill and
lintel values are read from the columns under headers containing SILL and LINTEL.
"""

from __future__ import annotations

import itertools
import re
import statistics
from collections.abc import Callable, Iterable

from buildmetric.drawing.groups import RowTags, first_tag, join_wrapped, several_tags
from buildmetric.drawing.models import Schedule, ScheduleRow
from buildmetric.drawing.patterns import (
    NONE_RE,
    kind_for_tag,
    parse_length,
    parse_size,
    written_tag,
)
from buildmetric.drawing.pdf import Span
from buildmetric.model.enums import OpeningKind

_HEADING_RE = re.compile(r"SCHEDULE", re.IGNORECASE)
_SUBJECT_RE = re.compile(r"DOOR|WINDOW|OPENING|JOINERY|VENTILATOR", re.IGNORECASE)
_H, _W = r"H(?:EIGHT|T\.?)?", r"W(?:IDTH|D\.?)?"
_HEIGHT_FIRST_RE = re.compile(rf"\b{_H}\s*[X×]\s*{_W}(?![A-Z])", re.IGNORECASE)
_WIDTH_FIRST_RE = re.compile(rf"\b{_W}\s*[X×]\s*{_H}(?![A-Z])", re.IGNORECASE)


def height_first(texts: Iterable[str]) -> bool | None:
    """Whether the size headings among ``texts`` write the height first ("H X W"): False for
    "W X H", None when no heading says (or they disagree), so that nobody has to guess."""
    texts = list(texts)
    high = any(_HEIGHT_FIRST_RE.search(t) for t in texts)
    wide = any(_WIDTH_FIRST_RE.search(t) for t in texts)
    return None if high == wide else high


def find_schedules(spans: list[Span]) -> list[Schedule]:
    schedules: list[Schedule] = []
    for heading in spans:
        if not (_HEADING_RE.search(heading.text) and _SUBJECT_RE.search(heading.text)):
            continue
        schedule = _read_schedule(heading, spans)
        if schedule is not None:
            schedules.append(schedule)
    return schedules


def _read_schedule(heading: Span, spans: list[Span]) -> Schedule | None:
    unit = max(heading.height, 1.0)
    reach = max(3 * heading.width, 40 * unit)
    region = [
        s
        for s in spans
        if s is not heading
        and s.horizontal
        and s.y0 >= heading.y0 - 1
        and heading.x0 - reach <= s.cx <= heading.x1 + reach
    ]
    region = join_wrapped(region)
    names = _row_tags(region)
    pairs: list[tuple[Span, Span | None]] = list(_tag_size_pairs(region, names))
    if not pairs:
        # Width and height in columns of their own: the rows are the tags, sizes come later.
        pairs = [(s, None) for s in region if s in names]
    if not pairs:
        return None

    # Rows share one tag column: keep the largest group of tags whose left edges line up (or
    # whose middles do, where a centred cell names several).
    largest = _column_of(pairs, lambda s: s.x0)
    if any(len(names.of[id(tag)]) != 1 for tag, _ in pairs):
        largest = max(largest, _column_of(pairs, lambda s: s.cx), key=len)
    rows = sorted(largest, key=lambda pair: pair[0].cy)
    if len(rows) < 2 and rows[0][1] is None:
        return None  # one stray tag near the heading is not a table

    # The table starts just below the heading and ends at the first large vertical gap.
    if rows[0][0].y0 - heading.y1 > 25 * unit:
        return None
    gaps = [b[0].cy - a[0].cy for a, b in itertools.pairwise(rows)]
    pitch = statistics.median(gaps) if gaps else 2.5 * rows[0][0].height
    kept = [rows[0]]
    for gap, row in zip(gaps, rows[1:], strict=False):
        if gap > 3 * pitch:
            break
        kept.append(row)

    first_top = min(t.y0 for t, _ in kept)
    band = [
        s
        for s in region
        if heading.y1 - 1 <= s.cy <= first_top and s not in names and parse_length(s.text) is None
    ]
    headers = _connected(band, kept[0][0].x0, 6 * unit)
    high_first = bool(height_first(h.text for h in headers))
    sill_col = _column(headers, "SILL")
    lintel_col = _column(headers, "LINTEL")
    separate = kept[0][1] is None
    width_col = _column(headers, "WIDTH") or _column(headers, "WIDE") if separate else None
    height_col = _column(headers, "HEIGHT", skip=("SILL", "LINTEL")) if separate else None
    if separate and (width_col is None or height_col is None):
        return None  # tags under a heading, but no size of any kind

    names.settle([tag for tag, _ in kept])
    out_rows: list[ScheduleRow] = []
    used: list[Span] = [heading, *headers]
    for tag, size in kept:
        band = (tag.cy - pitch / 2, tag.cy + pitch / 2)
        cells: list[Span] = []
        if size is not None:
            a, b = parse_size(size.text) or (0, 0)
            width, height = (b, a) if high_first else (a, b)
            cells.append(size)
        else:
            width_cell = _cell(region, headers, width_col, band)
            height_cell = _cell(region, headers, height_col, band)
            width, height = _number(width_cell) or 0, _number(height_cell) or 0
            cells += [c for c in (width_cell, height_cell) if c is not None]
        sill_cell = _cell(region, headers, sill_col, band)
        lintel_cell = _cell(region, headers, lintel_col, band)
        used += [tag, *cells, *(c for c in (sill_cell, lintel_cell) if c is not None)]
        out_rows += [
            _row(name, tag, cells, width, height, sill_col, sill_cell, lintel_cell)
            for name in names.of[id(tag)]
        ]

    x0 = min(s.x0 for s in used)
    y0 = min(s.y0 for s in used)
    x1 = max(s.x1 for s in used)
    y1 = max(s.y1 for s in used)
    return Schedule(
        heading=heading.text,
        bbox=(x0, y0, x1, y1),
        rows=out_rows,
        height_first=high_first,
        grouped=names.grouped,
        unread=names.unread,
    )


def _row_tags(region: list[Span]) -> RowTags:
    """The cells that name the tag of a row, or several; none for a cell that starts with one
    and goes on otherwise, with something beside it (a row all the same)."""
    names = RowTags()
    for s in region:
        if tag := written_tag(s.text):
            names.of[id(s)] = [tag]
        elif tags := several_tags(s.text):
            names.of[id(s)] = tags
        elif first_tag(s.text) and any(
            o.x0 - s.x1 >= 0 and abs(o.cy - s.cy) <= 0.8 * max(s.height, 1.0) for o in region
        ):
            names.of[id(s)] = []
    return names


def _column_of(
    pairs: list[tuple[Span, Span | None]], at: Callable[[Span], float]
) -> list[tuple[Span, Span | None]]:
    ordered = sorted(pairs, key=lambda pair: at(pair[0]))
    columns = [[ordered[0]]]
    for pair in ordered[1:]:
        if at(pair[0]) - at(columns[-1][-1][0]) <= 0.8 * max(pair[0].height, 1.0):
            columns[-1].append(pair)
        else:
            columns.append([pair])
    return max(columns, key=len)


def _tag_size_pairs(region: list[Span], names: RowTags) -> list[tuple[Span, Span]]:
    sizes = [s for s in region if parse_size(s.text)]
    pairs = []
    for tag in region:
        if tag not in names:
            continue
        tol = 0.8 * max(tag.height, 1.0)
        candidates = [
            s
            for s in sizes
            if abs(s.cy - tag.cy) <= tol and 0 <= s.x0 - tag.x1 <= 20 * max(tag.height, 1.0)
        ]
        if candidates:
            pairs.append((tag, min(candidates, key=lambda s: s.x0 - tag.x1)))
    return pairs


def _connected(spans: list[Span], anchor_x: float, max_gap: float) -> list[Span]:
    """The run of header cells around ``anchor_x`` whose horizontal gaps stay below
    ``max_gap``; plan text beside the table is separated from it by a wide gap."""
    groups: list[list[Span]] = []
    right = float("-inf")
    for span in sorted(spans, key=lambda s: s.x0):
        if groups and span.x0 - right <= max_gap:
            groups[-1].append(span)
        else:
            groups.append([span])
        right = max(right, span.x1) if len(groups[-1]) > 1 else span.x1
    for group in groups:
        if min(s.x0 for s in group) - max_gap <= anchor_x <= max(s.x1 for s in group) + max_gap:
            return group
    return []


def _column(headers: list[Span], word: str, skip: tuple[str, ...] = ()) -> Span | None:
    """The topmost header containing ``word`` (and none of ``skip``: "SILL HEIGHT" is not the
    opening's height)."""
    matches = [
        h for h in headers if word in h.text.upper() and not any(s in h.text.upper() for s in skip)
    ]
    return min(matches, key=lambda h: h.y0) if matches else None


def _cell(
    region: list[Span], headers: list[Span], column: Span | None, band: tuple[float, float]
) -> Span | None:
    """The value in ``column`` on this row: a length or a "none" mark nearest to that header."""
    if column is None:
        return None
    middle = (band[0] + band[1]) / 2
    cells = [
        span
        for span in region
        if band[0] <= span.cy <= band[1]
        and (parse_length(span.text) is not None or NONE_RE.fullmatch(span.text))
        and min(headers, key=lambda h: abs(h.cx - span.cx)) is column
    ]
    return min(cells, key=lambda s: abs(s.cy - middle), default=None)


def _row(
    name: str,
    tag: Span,
    cells: list[Span],
    width: int,
    height: int,
    sill_col: Span | None,
    sill_cell: Span | None,
    lintel_cell: Span | None,
) -> ScheduleRow:
    kind = kind_for_tag(name)
    notes: list[str] = []
    review = False
    if kind is None:
        notes.append(f"Kind of opening for tag {name} is not known; choose it.")
        review = True
    if not width or not height:
        notes.append(f"Width or height of {name} could not be read; enter it.")
        review = True

    sill = _number(sill_cell)
    lintel = _number(lintel_cell)
    if sill is None:
        if sill_cell is not None and kind == OpeningKind.DOOR:
            sill = 0
            notes.append(f"Sill '{sill_cell.text}' read as 0 for a door.")
        elif lintel is not None and lintel > height:
            sill = lintel - height
            notes.append(f"Sill derived as lintel {lintel} - height {height} = {sill}.")
            review = True
        elif kind == OpeningKind.DOOR:
            sill = 0
            notes.append(
                "No sill column found; 0 assumed for a door."
                if sill_col is None
                else "No sill value in the schedule; 0 assumed for a door."
            )
            review = True
        else:
            notes.append("Sill level not found in the schedule; enter it.")
            review = True
    # Feet and inches are each rounded to a whole mm: 7'-0" - 3'-0" is 4'-0", though 1 mm apart.
    feet = any("'" in c.text or '"' in c.text for c in (*cells, sill_cell, lintel_cell) if c)
    if sill is not None and lintel is not None and abs(lintel - sill - height) > int(feet):
        notes.append(
            f"Lintel {lintel} - sill {sill} = {lintel - sill}, but the height is {height}."
        )
        review = True

    x0 = min(s.x0 for s in (tag, *cells))
    y0 = min(s.y0 for s in (tag, *cells))
    x1 = max(s.x1 for s in (tag, *cells))
    y1 = max(s.y1 for s in (tag, *cells))
    return ScheduleRow(
        tag=name,
        kind=kind,
        width_mm=width,
        height_mm=height,
        sill_mm=sill,
        lintel_mm=lintel,
        bbox=(x0, y0, x1, y1),
        needs_review=review,
        notes=notes,
    )


def _number(cell: Span | None) -> int | None:
    return parse_length(cell.text) if cell is not None else None
