"""A door and window schedule that the drawing reader found no rows in: found by its heading,
or on a scan (no text) with our grid (``tables.py``), where it is read twice."""

from __future__ import annotations

import re
from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.client import Question
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.pictures import crop_picture
from buildmetric.ai.proposals import Proposal, Step
from buildmetric.ai.readers import tables
from buildmetric.ai.readers.common import (
    LOOK,
    NN,
    SYSTEM,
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
from buildmetric.drawing.patterns import is_tag, kind_for_tag, plain_text
from buildmetric.drawing.pdf import PageContent, Span
from buildmetric.model.enums import OpeningKind

Box = tuple[float, float, float, float]
_HEADING = re.compile(r"SCHEDULE|DETAILS? OF|LIST OF", re.IGNORECASE)
_SUBJECT = re.compile(r"\bDOORS?\b|\bWINDOWS?\b|\bOPENINGS?\b|\bJOINERY\b", re.IGNORECASE)
#: How far the table may reach from its heading, in heights of the heading's letters.
_LEFT, _RIGHT, _DOWN = 25.0, 60.0, 70.0

_PROMPT = """This picture shows a door and window schedule (there may be other things around it).
Give every row: tag; width and height as printed (use the column heading to tell which number is
the width and which the height); sill and lintel level. Where a cell holds a ditto mark or '-do-',
give the value it repeats. Where a cell is blank or a dash, give null. Give the unit the sizes are
printed in. List in unsure the names of the fields you are not certain of. If there is no such
schedule in the picture, give no rows."""
_SCHEMA = obj(
    unit=enum("mm", "cm", "m", "inch", "unknown"),
    rows=arr(obj(tag=S, width=NN, height=NN, sill=NN, lintel=NN, unsure=arr(S))),
)
_FIELDS = ("width", "height", "sill", "lintel")


def _table(content: PageContent) -> Box | None:
    """Where the schedule is, from its heading in the drawing's text; None without one."""
    for s in content.spans:
        if s.horizontal and _HEADING.search(s.text) and _SUBJECT.search(s.text):
            unit = max(s.height, 1.0)
            return (
                max(0.0, s.x0 - _LEFT * unit),
                max(0.0, s.y0 - unit),
                min(content.width, s.x1 + _RIGHT * unit),
                min(content.height, s.y1 + _DOWN * unit),
            )
    return None


def steps(project: Project) -> list[Step]:
    out = []
    for entry in project.drawings():
        if entry.get("kind", "architectural") != "architectural":
            continue
        ex = project.extraction(entry["id"])
        if ex.schedule_rows:
            continue  # read already
        content = project.content(entry["id"])
        scan = ex.is_raster and textless(ex, content)
        if not scan and _table(content) is None:
            continue
        step = Step(
            id=f"schedule:{entry['id']}",
            kind="schedule",
            title=f"Door and window schedule: {title(entry)}",
            drawing=entry["id"],
            questions=1,
            sends="a picture of the schedule on this page",
            look=look(ex, content, entry),
        )
        if step.look == "needed":
            step.questions, step.sends, step.message = 0, "", LOOK
        elif scan:
            step.questions = 1 + 2 * tables.MAX_TABLES
            step.sends = (
                "a picture of the whole sheet with our grid on it, to find a door and window "
                "schedule; then each one found, twice (a scan has no text to check it against)"
            )
        out.append(step)
    return out


def read(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    entry = entry_of(project, step.drawing)
    if entry is None:
        return Read(message="The drawing was deleted.")
    ex = project.extraction(entry["id"])
    why = blocked(project, entry, ex)
    if why:
        return Read(message=why)
    content = project.content(entry["id"])
    box = _table(content)
    out = Read()
    if box is not None:
        with project.file(entry["id"]) as path:
            picture = crop_picture(path, entry.get("page", 0), box)
        question = Question("schedule", (_PROMPT, picture), _SCHEMA, system=SYSTEM)
        _read_rows(gateway.ask(question).answer, None, box, content, project, entry, out)
        return out
    if not (ex.is_raster and textless(ex, content)):
        return Read(message="The schedule's heading is no longer there.")
    found, out.unread = tables.find(project, entry, gateway, {"door_window_schedule"})
    if not found:
        out.message = "The AI found no door and window schedule on the sheet."
    for table in found:
        first, second = tables.read(
            project, entry, gateway, ("schedule", _PROMPT, _SCHEMA), table.box, twice=True
        )
        _read_rows(first, second, table.box, content, project, entry, out)
    return out


def _read_rows(
    answer: Any,
    again: Any,
    box: Box,
    content: PageContent,
    project: Project,
    entry: dict[str, Any],
    out: Read,
) -> None:
    """The rows of one reading, checked; ``again``: a second reading to compare it with."""
    unit = str(answer.get("unit")) if isinstance(answer, dict) else ""
    existing = {str(t.get("tag")): t for t in project.model().get("opening_types") or []}
    spans = [s for s in content.spans if box[0] <= s.cx <= box[2] and box[1] <= s.cy <= box[3]]
    second = {_tag(r): _printed(r) for r in rows(again, "rows")} if again is not None else None
    seen: dict[str, dict[str, Any]] = {}
    same = 0
    for raw in rows(answer, "rows"):
        tag = _tag(raw)
        if not is_tag(tag):
            out.unread.append(f"A row whose tag was read as '{tag or '?'}': enter it by hand.")
            continue
        value, found = _row(tag, raw, unit, spans)
        if second is not None:
            differ = checks.readings_differ(_printed(raw), second.get(tag))
            if differ:
                found.against.append(f"Read twice, differently: {'; '.join(differ)}.")
            else:
                found.plain.append("Read twice, from two pictures, alike.")
        if tag in seen:
            if seen[tag] != value:
                out.unread.append(f"{tag} was read twice with different sizes: check its rows.")
            continue
        seen[tag] = value
        old = existing.get(tag)
        if old is not None:
            fields = ("kind", "width_mm", "height_mm", "sill_mm")
            if all(old.get(k) == value[k] for k in fields if value[k] is not None):
                same += 1
                continue
            found.against.append(
                f"The model has {tag} as {old.get('width_mm')} x {old.get('height_mm')}, sill "
                f"{old.get('sill_mm')}: accepting replaces that."
            )
        verdict, reasons = checks.settle(found)
        size = f"{value['width_mm'] or '?'} x {value['height_mm'] or '?'}"
        sill = "?" if value["sill_mm"] is None else value["sill_mm"]
        here = [s for s in spans if tag in s.text.upper().split()]
        out.proposals.append(
            Proposal(
                kind="opening_type",
                text=f"{tag}: {value['kind'] or 'kind not known'}, {size} mm (W x H), sill {sill}",
                value=value,
                verdict=verdict,
                reasons=reasons,
                boxes=[(s.x0, s.y0, s.x1, s.y1) for s in here[:1]] or [box],
                **place(entry),
            )
        )
    message = f"{len(seen)} row(s) read" if seen else "The AI found no rows there"
    message += f"; {same} are in the model already." if same else "."
    out.message = f"{out.message} {message}".strip()


def _tag(raw: dict[str, Any]) -> str:
    return plain_text(text_of(raw.get("tag"), 20) or "").upper().replace(" ", "")


def _printed(raw: dict[str, Any]) -> dict[str, str]:
    """A row's numbers as read, to compare two readings."""
    return {k: str(raw[k]) for k in _FIELDS if raw.get(k) is not None}


def _row(
    tag: str, raw: dict[str, Any], unit: str, spans: list[Span]
) -> tuple[dict[str, Any], checks.Findings]:
    """The type a row gives, in mm, and what speaks for and against it."""
    mm = {k: checks.to_mm(raw.get(k), unit) for k in _FIELDS}
    found = checks.check_row(
        tag,
        [raw.get(k) for k in _FIELDS],
        spans,
        sizes=(mm["width"], mm["height"]),
        sill=mm["sill"],
        lintel=mm["lintel"],
    )
    if unit not in ("mm", "cm", "m"):
        found.against.append("The unit of its sizes was not read.")
    kind = kind_for_tag(tag)
    if kind is None:
        found.against.append(f"What kind of opening {tag} is, is not known: choose it.")
    sill = mm["sill"]
    if sill is None:
        if kind == OpeningKind.DOOR:
            sill = 0
            found.plain.append("No sill printed; 0 taken for a door.")
        elif mm["lintel"] is not None and mm["height"] and mm["lintel"] >= mm["height"]:
            sill = mm["lintel"] - mm["height"]
            found.plain.append(
                f"Sill taken as lintel {mm['lintel']} - height {mm['height']} = {sill}."
            )
        else:
            found.against.append("No sill level was read: enter it.")
    unsure = [f for f in raw.get("unsure") or [] if isinstance(f, str)][:5]
    if unsure:
        found.plain.append(f"The AI marked unsure: {', '.join(unsure)}.")
    value = {
        "tag": tag,
        "kind": kind.value if kind else None,
        "width_mm": mm["width"],
        "height_mm": mm["height"],
        "sill_mm": sill,
    }
    return value, found
