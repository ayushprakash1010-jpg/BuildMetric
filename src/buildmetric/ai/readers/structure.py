"""Structural schedules (footings, columns, beams, slabs) that the drawing reader missed or read
only in part, and the reinforcement written in them.

The AI transcribes each row as printed: the text of its cells, never a number it worked out. The
code that reads the rows the drawing reader finds itself then parses that text (sizes in mm,
metres, feet and inches; bar notation, with its IS 1786 check), and BuildMetric checks it against
the PDF's own text on the row's line, the members drawn with that mark, and the model. A page
without text is read twice, and where the two readings differ it is a conflict.

A row accepted is kept with the drawing and read with it every time (``app/prepare.py``). It
reaches the model when the drawing is applied to a level, as a row found on the page does: the
types, beam and slab sizes, and the bar groups of the members on the model, each with a review
note.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from buildmetric.ai import checks
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.proposals import Proposal, Step
from buildmetric.ai.readers import tables
from buildmetric.ai.readers.common import (
    LOOK,
    SN,
    Box,
    Project,
    Read,
    S,
    arr,
    blocked,
    entry_of,
    enum,
    look,
    obj,
    place,
    rows,
    text_of,
    textless,
    title,
)
from buildmetric.drawing.models import (
    DrawingExtraction,
    StructuralSchedule,
    TranscribedBars,
    TranscribedRow,
)
from buildmetric.drawing.pdf import PageContent, Span
from buildmetric.drawing.rebar import is_imperial
from buildmetric.drawing.structural_schedule import (
    TRANSCRIBED_BARS_NOTE,
    Row,
    is_mark,
    mark_family,
    normal_mark,
    row_from_cells,
)

KINDS = ("footing", "column", "beam", "slab")
_HEADING = re.compile(r"SCHEDULE|DETAILS?\b|\bLIST\b|\bTABLE\b", re.IGNORECASE)
_SUBJECTS = {
    "footing": re.compile(r"FOOTING|FOUNDATION", re.IGNORECASE),
    "column": re.compile(r"COLUMN", re.IGNORECASE),
    "beam": re.compile(r"\bBEAM", re.IGNORECASE),
    "slab": re.compile(r"\bSLAB", re.IGNORECASE),
}
_TABLES = {f"{kind}_schedule": kind for kind in KINDS}
#: Rows of text drawn as lines that no local OCR read: a schedule may be among them.
_STROKE_ROWS = 3
#: How far a table may reach from its heading, in heights of the heading's letters.
_DOWN = 40.0
_SIDE = 40.0
_PROMPT = """This picture shows the {what} headed "{heading}" (there may be other things around
it). Transcribe every row exactly as printed, one entry for each mark (a schedule with the floors
down its side: one entry for each mark and floor range):
- mark; levels = the floors it applies to, as printed (null if the schedule does not say);
- size as printed in one cell (e.g. '1500 X 1500', '230 X 450', '450 DIA', 5'-0" X 5'-0"), or
  the separate cells as printed: length, breadth, width, depth (D, or the overall depth),
  edge_depth (d), diameter, thickness, slab_thickness;
- location or remarks as printed (e.g. PLINTH);
- every reinforcement cell as printed, with its column heading (heading 'MAIN BARS', text
  '4-16Ø + 2-12Ø'; heading 'TIES', text '8Ø @ 150 C/C').
Copy the text: never convert a unit, never calculate, never fill a cell from another row. A ditto
mark or '-do-': give the text it repeats. A blank cell or a dash: null. Give the unit the sizes
are printed in. List in unsure the fields you are not certain of."""
_SCHEMA = obj(
    unit=enum("mm", "m", "ft_in", "inch", "unknown"),
    rows=arr(
        obj(
            mark=S,
            levels=SN,
            size=SN,
            length=SN,
            breadth=SN,
            width=SN,
            depth=SN,
            edge_depth=SN,
            diameter=SN,
            thickness=SN,
            slab_thickness=SN,
            location=SN,
            bars=arr(obj(heading=SN, text=S)),
            unsure=arr(S),
        )
    ),
)
#: Placeholder while a row is only proposed; accepting gives it its real note.
_PROPOSED = "proposed"


@dataclass(frozen=True)
class _Ask:
    kind: str
    heading: str
    box: Box
    #: The PDF has text in the table to check the numbers against (else it is read twice).
    texts: bool


def steps(project: Project) -> list[Step]:
    out = []
    for entry in project.drawings():
        if entry.get("kind") != "structural":
            continue
        ex = project.extraction(entry["id"])
        content = project.content(entry["id"])
        asks, locate = _asks(ex, content)
        if not asks and not locate:
            continue
        step = Step(
            id=f"structure:{entry['id']}",
            kind="structure",
            title=f"Structural schedules and bars: {title(entry)}",
            drawing=entry["id"],
            look=look(ex, content, entry),
        )
        if step.look == "needed":
            step.message = LOOK
        else:
            step.questions = sum(1 if a.texts else 2 for a in asks)
            sends = []
            if asks:
                heads = "; ".join(a.heading for a in asks[:4])
                sends.append(f"a picture of {len(asks)} schedule(s) not read in full: {heads}")
            if locate:
                step.questions += 1 + 2 * tables.MAX_TABLES
                sends.append(
                    "a picture of the whole sheet with our grid on it, to find schedules with no "
                    "text to read them by; then each one found, twice (there is no text to check "
                    "it against)"
                )
            step.sends = "; ".join(sends)
        out.append(step)
    return out


def _asks(ex: DrawingExtraction, content: PageContent) -> tuple[list[_Ask], bool]:
    """The schedules found by their headings that the reader did not read in full, and whether
    the page must be looked over for tables: it has no text of its own (a scan), or text drawn
    as lines that no local OCR read (an SHX schedule may be among it)."""
    headings = [h for h in content.spans if h.horizontal and _subject(h.text)]
    asks = []
    for heading in headings:
        kind = _subject(heading.text)
        assert kind is not None
        box = _reach(heading, headings, content)
        if _read_in_full(ex, kind, box):
            continue
        inside = [s for s in content.spans if s is not heading and _inside(s, box)]
        if inside:
            box = _around([heading, *inside], heading.height, content)
        asks.append(_Ask(kind, heading.text, box, bool(inside)))
    unread_strokes = sum(1 for hit in ex.stroke_text if hit.text is None) >= _STROKE_ROWS
    return asks, textless(ex, content) or unread_strokes


def _subject(text: str) -> str | None:
    if not _HEADING.search(text):
        return None
    hits = [(m.start(), kind) for kind, p in _SUBJECTS.items() if (m := p.search(text))]
    return min(hits)[1] if hits else None


def _reach(heading: Span, headings: list[Span], content: PageContent) -> Box:
    """Where a table may be, as the drawing reader looks for it, cut at the next heading below."""
    unit = max(heading.height, 1.0)
    side = max(3 * heading.width, _SIDE * unit)
    x0, x1 = max(0.0, heading.x0 - side), min(content.width, heading.x1 + side)
    y0, y1 = max(0.0, heading.y0 - unit), min(content.height, heading.y1 + _DOWN * unit)
    for other in headings:
        if other is not heading and heading.y1 < other.y0 < y1 and x0 < other.cx < x1:
            y1 = other.y0 - 0.5 * unit
    return (x0, y0, x1, y1)


def _around(spans: list[Span], unit: float, content: PageContent) -> Box:
    pad = 2 * max(unit, 1.0)
    return (
        max(0.0, min(s.x0 for s in spans) - pad),
        max(0.0, min(s.y0 for s in spans) - pad),
        min(content.width, max(s.x1 for s in spans) + pad),
        min(content.height, max(s.y1 for s in spans) + pad),
    )


def _overlap(a: Box, b: Box) -> bool:
    """Whether the smaller box lies mostly in the other (the same table found twice)."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return False
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h >= 0.5 * smaller


def _inside(span: Span, box: Box) -> bool:
    return box[0] <= span.cx <= box[2] and box[1] <= span.cy <= box[3]


def _transcribed(schedule: StructuralSchedule) -> bool:
    return any(r.review_note for r in _rows_of(schedule))


def _rows_of(schedule: StructuralSchedule) -> list[Row]:
    return [*schedule.footings, *schedule.columns, *schedule.beams, *schedule.slabs]


def _read_in_full(ex: DrawingExtraction, kind: str, box: Box) -> bool:
    """A schedule of this kind the drawing reader read there, every row without a doubt about
    what it read. Rows a person accepted from the AI do not count: the table is asked about again
    (from the answers kept, at no cost), so rows not accepted yet stay to decide."""
    for schedule in ex.structural_schedules:
        x0, y0, x1, y1 = schedule.bbox
        if schedule.kind != kind or x1 < box[0] or x0 > box[2] or y1 < box[1] or y0 > box[3]:
            continue
        if _transcribed(schedule):
            continue
        found = _rows_of(schedule)
        if found and not any(r.notes for r in found):
            return True
    return False


def read(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    entry = entry_of(project, step.drawing)
    if entry is None:
        return Read(message="The drawing was deleted.")
    ex = project.extraction(entry["id"])
    why = blocked(project, entry, ex)
    if why:
        return Read(message=why)
    content = project.content(entry["id"])
    asks, locate = _asks(ex, content)
    out = Read()
    if locate:
        found, unread = tables.find(project, entry, gateway, set(_TABLES))
        out.unread += unread
        new = [
            _Ask(_TABLES[t.kind], t.heading or "", t.box, False)
            for t in found
            if not _read_in_full(ex, _TABLES[t.kind], t.box)
            and not any(_overlap(t.box, a.box) for a in asks)
        ]
        asks += new
        if not found:
            out.message = "The AI found no structural schedule on the sheet."
    context = _Context(project, entry, content)
    for ask in asks:
        _read_table(ask, context, gateway, out)
    if asks:
        n = sum(1 for p in out.proposals if p.kind == "structure_row")
        out.message = f"{len(asks)} schedule(s) read: {n} row(s) to check."
        if context.complete:
            out.message += f" {context.complete} row(s) the drawing reader read in full."
        if context.accepted:
            out.message += f" {context.accepted} row(s) are on the drawing already."
    return out


class _Context:
    """What a row is checked against: the PDF's text, the members drawn, the model."""

    def __init__(self, project: Project, entry: dict[str, Any], content: PageContent) -> None:
        self.project, self.entry, self.content = project, entry, content
        ex = project.extraction(entry["id"])
        self.read_rows: dict[tuple[str, str], Row] = {}
        for schedule in ex.structural_schedules:
            for row in _rows_of(schedule):
                if not row.review_note:
                    self.read_rows.setdefault((schedule.kind, row.tag), row)
        self.on_drawing = [
            TranscribedRow.model_validate(r).model_dump(mode="json", exclude={"review_note"})
            for r in entry.get("ai_rows") or []
        ]
        self.drawn = drawn_members(project)
        self.model = project.model()
        self.complete = 0
        self.accepted = 0


def drawn_members(project: Project) -> dict[str, dict[str, list[tuple[list[int], str]]]]:
    """Kind -> mark -> the sizes of the members drawn with it on the structural drawings, and
    where (one entry for each size drawn)."""
    out: dict[str, dict[str, list[tuple[list[int], str]]]] = {k: {} for k in KINDS}
    for entry in project.drawings():
        if entry.get("kind") != "structural":
            continue
        s = project.extraction(entry["id"]).structure
        if s is None:
            continue
        where = title(entry)
        members: list[tuple[str, str | None, list[int]]] = []
        members += [("footing", f.tag, sorted((f.length_mm, f.breadth_mm))) for f in s.footings]
        for c in s.columns:
            size = [c.diameter_mm] if c.diameter_mm else sorted((c.width_mm or 0, c.depth_mm or 0))
            members.append(("column", c.tag, size))
        members += [
            ("beam", b.tag, [b.width_mm]) for b in s.beams if b.width_mm and not b.centreline
        ]
        members += [("slab", sl.tag, [sl.thickness_mm]) for sl in s.slabs if sl.thickness_mm]
        for kind, tag, size in members:
            if tag and 0 not in size:
                sizes = out[kind].setdefault(tag, [])
                if all(sz != size for sz, _ in sizes):
                    sizes.append((size, where))
    return out


def _read_table(ask: _Ask, context: _Context, gateway: Gateway, out: Read) -> None:
    prompt = _PROMPT.format(what=f"{ask.kind} schedule", heading=ask.heading or "(no heading)")
    first, second = tables.read(
        context.project,
        context.entry,
        gateway,
        ("structure", prompt, _SCHEMA),
        ask.box,
        twice=not ask.texts,
    )
    again: dict[tuple[str, str | None], dict[str, str]] | None = None
    if second is not None:
        again = {}
        for raw in rows(second, "rows"):
            got = transcribe(ask.kind, raw, _unit(second), ask.box)
            if not isinstance(got, str):
                again.setdefault((got[0].tag, got[0].levels), got[1])
    spans = [s for s in context.content.spans if _inside(s, ask.box)]
    seen: dict[tuple[str, str | None], dict[str, str]] = {}
    for raw in rows(first, "rows"):
        got = transcribe(ask.kind, raw, _unit(first), ask.box)
        if isinstance(got, str):
            out.unread.append(got)
            continue
        row, compared = got
        key = (row.tag, row.levels)
        if key in seen:
            if seen[key] != compared:
                out.unread.append(f"{row.tag} was read twice with different values: check it.")
            continue
        seen[key] = compared
        read = context.read_rows.get((ask.kind, row.tag))
        if read is not None and not read.notes:
            context.complete += 1
            continue
        value = row.model_dump(mode="json", exclude={"review_note"})
        if value in context.on_drawing:
            context.accepted += 1
            continue
        parsed = row_from_cells(row)
        found = _check(ask.kind, row, parsed, raw, _unit(first), spans, context, read)
        if again is not None:
            differ = checks.readings_differ(compared, again.get(key))
            if differ:
                found.against.append(f"Read twice, differently: {'; '.join(differ)}.")
            else:
                found.plain.append("Read twice, from two pictures, alike.")
        verdict, reasons = checks.settle(found)
        here = [s for s in spans if normal_mark(s.text) == row.tag]
        out.proposals.append(
            Proposal(
                kind="structure_row",
                text=_words(ask.kind, row, parsed),
                value=value,
                verdict=verdict,
                reasons=reasons,
                boxes=[here[0].bbox] if here else [ask.box],
                targets=[row.tag],
                **place(context.entry),
            )
        )
    for tag, levels in (again or {}).keys() - seen.keys():
        out.unread.append(f"{tag}{f' ({levels})' if levels else ''}: read only the second time.")


def _unit(answer: Any) -> str:
    return str(answer.get("unit")) if isinstance(answer, dict) else "unknown"


def _sizes(kind: str, parsed: Row) -> dict[str, int | None]:
    values = parsed.model_dump()
    return {name: values.get(name) for name in checks.STRUCT_RANGES[kind]}


def _check(
    kind: str,
    row: TranscribedRow,
    parsed: Row,
    raw: dict[str, Any],
    unit: str,
    spans: list[Span],
    context: _Context,
    read: Row | None,
) -> checks.Findings:
    found = checks.Findings()
    sizes = _sizes(kind, parsed)
    if spans:
        texts = [*row.cells.values(), *(b.text for b in row.bars)]
        _merge(found, checks.check_printed(row.tag, texts, spans, by_line=row.levels is None))
    found.against += parsed.notes
    found.against += [
        n for c in parsed.reinforcement for n in c.notes if n != TRANSCRIBED_BARS_NOTE
    ]
    checks.check_sizes(kind, sizes, found)
    family = mark_family(row.tag)
    if family not in (None, kind):
        found.against.append(f"{row.tag} reads as a {family} mark, in a {kind} schedule.")
    if unit in ("ft_in", "inch") and not any(is_imperial(t) for t in row.cells.values()):
        found.against.append(
            "Printed in feet and inches, but its sizes have no foot or inch marks: they were "
            "read as millimetres. Enter them by hand."
        )
    _merge(found, checks.check_drawn(kind, row.tag, sizes, context.drawn[kind].get(row.tag, [])))
    _against_model(kind, row, sizes, context.model, found)
    if read is not None and read.notes:
        found.plain.append(f"The drawing reader read {row.tag} only in part: {read.notes[0]}")
    unsure = [f for f in raw.get("unsure") or [] if isinstance(f, str)][:5]
    if unsure:
        found.plain.append(f"The AI marked unsure: {', '.join(unsure)}.")
    return found


def _merge(found: checks.Findings, other: checks.Findings) -> None:
    found.agree += other.agree
    found.against += other.against
    found.plain += other.plain


_IN_MODEL = {
    "footing": ("footing_types", "tag", ("length_mm", "breadth_mm", "depth_mm")),
    "column": ("column_types", "tag", ("width_mm", "depth_mm", "diameter_mm")),
    "beam": ("frame_beams", "mark", ("width_mm", "depth_mm")),
    "slab": ("slabs", "mark", ("thickness_mm",)),
}


def _against_model(
    kind: str,
    row: TranscribedRow,
    sizes: dict[str, int | None],
    model: dict[str, Any],
    found: checks.Findings,
) -> None:
    if row.levels:
        return  # one size of several by floor: which one the model has is not known
    key, by, fields = _IN_MODEL[kind]
    entry = next((e for e in model.get(key) or [] if e.get(by) == row.tag), None)
    if entry is None:
        return
    differ = [
        f for f in fields if sizes.get(f) is not None and entry.get(f) not in (None, sizes.get(f))
    ]
    if differ:
        has = ", ".join(f"{f.removesuffix('_mm').replace('_', ' ')} {entry[f]}" for f in differ)
        found.against.append(
            f"The model has {row.tag} with {has}: applying the drawing replaces that."
        )


def _words(kind: str, row: TranscribedRow, parsed: Row) -> str:
    v = parsed.model_dump()

    def n(name: str) -> str:
        return str(v.get(name) or "?")

    if kind == "footing":
        size = f"{n('length_mm')} x {n('breadth_mm')}, depth {n('depth_mm')}"
        size += f" (overall {v['total_depth_mm']})" if v.get("total_depth_mm") else ""
    elif kind == "column":
        size = (
            f"{v['diameter_mm']} dia"
            if v.get("diameter_mm")
            else f"{n('width_mm')} x {n('depth_mm')}"
        )
    elif kind == "beam":
        size = f"{n('width_mm')} x {n('depth_mm')}"
        size += f", slab {v['slab_thickness_mm']}" if v.get("slab_thickness_mm") else ""
    else:
        size = f"{n('thickness_mm')} thick"
    levels = f" ({row.levels})" if row.levels else ""
    bars = f"; bars {' / '.join(b.text for b in row.bars)}" if row.bars else "; no bars read"
    return f"{row.tag}{levels}: {kind} {size} mm{bars}"


def transcribe(
    kind: str, raw: dict[str, Any], unit: str, box: Box
) -> tuple[TranscribedRow, dict[str, str]] | str:
    """The row as printed, ready to be kept with the drawing, and its cells by name for
    comparing two readings; or why it cannot be taken."""
    mark = normal_mark(text_of(raw.get("mark"), 20) or "")
    if not is_mark(mark):
        return f"A row whose mark was read as '{mark or '?'}': enter it by hand."
    cells = _cells(kind, raw)
    bars = [
        TranscribedBars(heading=text_of(b.get("heading"), 80) or "", text=text)
        for b in raw.get("bars") or []
        if isinstance(b, dict) and (text := text_of(b.get("text"), 80))
    ]
    levels = text_of(raw.get("levels"), 80) if kind == "column" else None
    try:
        row = TranscribedRow(
            schedule=kind,  # type: ignore[arg-type]
            tag=mark,
            levels=levels,
            cells=cells,  # type: ignore[arg-type]
            bars=bars[:12],
            imperial=unit in ("ft_in", "inch"),
            box=box,
            review_note=_PROPOSED,
        )
    except ValidationError:
        return f"{mark}: its row could not be taken as read: enter it by hand."
    compared = {**cells, **{f"bars {n + 1}": b.text for n, b in enumerate(bars)}}
    if levels:
        compared["levels"] = levels
    return row, compared


def _cells(kind: str, raw: dict[str, Any]) -> dict[str, str]:
    """The printed cells under the names the row readers use."""
    got = {k: text_of(raw.get(k), 80) for k in _SCHEMA["properties"]["rows"]["items"]["properties"]}
    cells: dict[str, str | None] = {"size": got["size"]}
    if kind == "footing":
        cells |= {"length": got["length"], "breadth": got["breadth"] or got["width"]}
        if got["edge_depth"]:
            cells |= {"edge": got["edge_depth"], "total": got["depth"] or got["thickness"]}
        else:
            cells["depth"] = got["depth"] or got["thickness"]
    elif kind == "column":
        cells |= {"width": got["width"], "depth": got["depth"], "diameter": got["diameter"]}
    elif kind == "beam":
        cells |= {"width": got["width"], "depth": got["depth"]}
        cells |= {"slab_thickness": got["slab_thickness"], "location": got["location"]}
    else:
        cells["thickness"] = got["thickness"] or got["depth"]
    return {k: v for k, v in cells.items() if v}


__all__ = ["KINDS", "drawn_members", "mark_family", "read", "steps", "transcribe"]
