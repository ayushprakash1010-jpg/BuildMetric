"""What the general notes state of heights and thicknesses. Only their words are sent."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.client import Question
from buildmetric.ai.gateway import Gateway, without_prices
from buildmetric.ai.proposals import Proposal, Step
from buildmetric.ai.readers.common import (
    PRICED,
    SN,
    SYSTEM,
    B,
    Box,
    Project,
    Read,
    arr,
    entry_of,
    enum,
    obj,
    place,
    priced,
    remembered,
    rows,
    text_of,
    title,
)
from buildmetric.drawing.pdf import PageContent, Span

_HEADING = re.compile(r"^\W*(?:GENERAL\s+|IMPORTANT\s+)?NOTES?\b\W*$", re.IGNORECASE)
#: A statement with one of these does not hold everywhere: a person applies it.
_EXCEPT = re.compile(
    r"\bexcept|\bunless\b|\bother than\b|\bonly\b|\bexcluding\b|\bbut\b", re.IGNORECASE
)
#: Rooms a height given for toilets is meant for, by their names.
TOILET = re.compile(r"\bTOILETS?\b|\bW\.?\s?C\b|\bBATH|\bLAVATOR|\bURINALS?\b", re.IGNORECASE)
_FIELDS = {
    "storey_height_mm": "floor to floor height",
    "skirting_height_mm": "height of skirting",
    "toilet_dado_height_mm": "height of wall tiles (dado) in toilets above the floor",
    "other_dado_height_mm": "height of wall tiles (dado) elsewhere, above the floor",
    "wall_plaster_height_mm": "height of wall plaster from the floor",
    "false_ceiling_height_mm": "height of the false ceiling above the floor",
    "external_wall_thickness_mm": "thickness of external walls",
    "internal_wall_thickness_mm": "thickness of internal partitions",
    "slab_thickness_mm": "thickness of floor slabs",
    "lintel_level_mm": "lintel bottom above floor level",
    "parapet_height_mm": "height of the parapet",
}
#: What accepting can set: on which entries, and the field of the model.
APPLIES: dict[str, tuple[str, str]] = {
    "storey_height_mm": ("levels", "storey_height_mm"),
    "wall_plaster_height_mm": ("levels", "plaster_height_mm"),
    "skirting_height_mm": ("rooms", "skirting_height_mm"),
    "toilet_dado_height_mm": ("toilets", "dado_height_mm"),
}
_WHERE = {
    "levels": "every level that has none",
    "rooms": "every room that has none",
    "toilets": "toilets and baths that have none",
}
_PROMPT = """These are the notes of a construction drawing. For each field give the value exactly as
the notes print it (value: the number as written, such as 3300, 3.3 or 10'-0"; do not convert it),
the unit printed with it (unit: mm, cm, m, or ft-in for feet and inches; null when no unit is
printed beside it), and the words of the note it comes from, copied exactly (quote). Give null
for all three where the notes do not state it.
Fields:
{fields}

Notes:
{notes}"""
#: The value is a string: as printed, never converted by the AI (BuildMetric converts it).
_SCHEMA = obj(fields=arr(obj(field=enum(*_FIELDS), value=SN, unit=SN, quote=SN, unsure=B)))


def notes_block(content: PageContent) -> tuple[Span, list[Span]] | None:
    """The notes' heading and the lines under it, down to the first wide gap."""
    for head in content.spans:
        if not head.horizontal or not _HEADING.match(head.text):
            continue
        unit = max(head.height, 1.0)
        left, right = head.x0 - 6 * unit, head.x0 + 60 * unit
        below = [
            s for s in content.spans if s.horizontal and s.y0 > head.cy and left <= s.x0 <= right
        ]
        kept: list[Span] = []
        bottom = head.y1
        for s in sorted(below, key=lambda s: (round(s.y0), s.x0)):
            if s.y0 - bottom > 4 * unit:
                break
            kept.append(s)
            bottom = max(bottom, s.y1)
        if kept:
            return head, kept[:200]
    return None


def steps(project: Project) -> list[Step]:
    out = []
    known = remembered(project, "notes")
    for entry in project.drawings():
        if entry["id"] in known:
            continue  # the consultant memory proposes what people accepted of the same notes
        found = notes_block(project.content(entry["id"]))
        if found is None:
            continue
        out.append(
            Step(
                id=f"notes:{entry['id']}",
                kind="notes",
                title=f"General notes: {title(entry)}",
                drawing=entry["id"],
                questions=1,
                sends=f"the words of the notes ({len(found[1])} line(s)), no picture",
            )
        )
    return out


@dataclass
class Stated:
    """What the AI read in a drawing's notes: its answer's rows, the notes' own words and where
    they stand on the page."""

    rows: list[dict[str, Any]]
    text: str
    box: Box


def ask(content: PageContent, gateway: Gateway) -> Stated | None:
    """One question about the notes of the page; None when it has none. Preparing and checking a
    project ask the same question, so its answer is paid for once."""
    found = notes_block(content)
    if found is None:
        return None
    head, spans = found
    text = "\n".join(s.text for s in spans)
    prompt = _PROMPT.format(
        fields="\n".join(f"- {k}: {v}" for k, v in _FIELDS.items()), notes=without_prices(text)
    )
    answer = gateway.ask(Question("notes", (prompt,), _SCHEMA, system=SYSTEM)).answer
    box = (
        min(s.x0 for s in (head, *spans)),
        head.y0,
        max(s.x1 for s in (head, *spans)),
        max(s.y1 for s in spans),
    )
    return Stated(rows(answer, "fields"), text, box)


def read(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    entry = entry_of(project, step.drawing)
    if entry is None:
        return Read(message="The drawing was deleted.")
    if entry["id"] in remembered(project, "notes"):
        return Read(message="Not asked: the consultant memory proposes the values of these notes.")
    content = project.content(entry["id"])
    if priced(content):
        return Read(message=PRICED)
    stated = ask(content, gateway)
    if stated is None:
        return Read(message="The notes are no longer there.")
    out = Read()
    for raw in stated.rows:
        proposal = _proposal(raw, stated.text, stated.box, place(entry))
        if proposal is not None and proposal.text not in {p.text for p in out.proposals}:
            out.proposals.append(proposal)
    out.message = f"{len(out.proposals)} value(s) stated in the notes."
    return out


def _proposal(
    raw: dict[str, Any], text: str, box: tuple[float, float, float, float], at: dict[str, Any]
) -> Proposal | None:
    name = raw.get("field")
    if name not in _FIELDS or raw.get("value") in (None, ""):
        return None  # not stated
    quote = text_of(raw.get("quote"), 300)
    quoted = checks.check_quote(raw.get("value"), raw.get("unit"), quote, text)
    mm, found = quoted.mm, quoted.found
    if not mm:
        return None  # no length BuildMetric can read
    if raw.get("unsure"):
        found.plain.append("The AI marked it unsure.")
    value = None
    what = f"{_FIELDS[name]}: {mm} mm"
    if name in APPLIES:
        where, model_field = APPLIES[name]
        if quote and _EXCEPT.search(quote):
            found.plain.append("The note has an exception: set the heights by hand.")
        else:
            value = {"where": where, "field": model_field, "mm": mm}
            what += f", for {_WHERE[where]}"
    verdict, reasons = checks.settle(found)
    if quote:
        reasons.append(f"Quote: {quote}")
    return Proposal(
        kind="note",
        text=what[0].upper() + what[1:],
        value=value,
        verdict=verdict,
        reasons=reasons,
        boxes=[box],
        **at,
    )
