"""The check before issue: what the general notes state against what the model has, a doubt where
they differ. It asks the question preparing asks (``notes.ask``), so a project prepared before pays
nothing for it. Only the notes' words are sent. The values are compared by code, and a value whose
quote is not in the notes is set aside."""

from __future__ import annotations

from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.proposals import Doubt, Step
from buildmetric.ai.readers import notes
from buildmetric.ai.readers.common import (
    PRICED,
    Project,
    Read,
    entry_of,
    place,
    priced,
    text_of,
    title,
)

#: A field of the notes -> where the model has it: (entries, field, which of them).
COMPARED: dict[str, list[tuple[str, str, str | None]]] = {
    "storey_height_mm": [("levels", "storey_height_mm", None)],
    "skirting_height_mm": [("rooms", "skirting_height_mm", None)],
    "toilet_dado_height_mm": [("rooms", "dado_height_mm", "toilets")],
    "other_dado_height_mm": [("rooms", "dado_height_mm", "others")],
    "wall_plaster_height_mm": [
        ("levels", "plaster_height_mm", None),
        ("rooms", "plaster_height_mm", None),
    ],
    "slab_thickness_mm": [("slabs", "thickness_mm", None)],
}
_NAMES = {"levels": "level", "rooms": "room", "slabs": "slab"}


def steps(project: Project) -> list[Step]:
    out = []
    for entry in project.drawings():
        found = notes.notes_block(project.content(entry["id"]))
        if found is None:
            continue
        out.append(
            Step(
                id=f"check_notes:{entry['id']}",
                kind="check_notes",
                title=f"General notes against the model: {title(entry)}",
                drawing=entry["id"],
                questions=1,
                sends=(
                    f"the words of the notes ({len(found[1])} line(s)), no picture: the question "
                    "preparing asks, not sent again once answered"
                ),
            )
        )
    return out


def read(step: Step, project: Project, gateway: Gateway) -> Read:
    entry = entry_of(project, step.drawing)
    if entry is None:
        return Read(message="The drawing was deleted.")
    content = project.content(entry["id"])
    if priced(content):
        return Read(message=PRICED)
    stated = notes.ask(content, gateway)
    if stated is None:
        return Read(message="The notes are no longer there.")
    model = project.model()
    out = Read()
    aside: list[str] = []
    others: list[str] = []
    for raw in stated.rows:
        name = raw.get("field")
        if name not in notes._FIELDS or raw.get("value") in (None, ""):
            continue  # not stated
        what = notes._FIELDS[name]
        quote = text_of(raw.get("quote"), 300)
        quoted = checks.check_quote(raw.get("value"), raw.get("unit"), quote, stated.text)
        mm, found = quoted.mm, quoted.found
        if not mm:
            aside.append(f"{what} ({found.against[0].rstrip('.')})")
            continue
        if found.against:
            aside.append(f"{what} ({found.against[0].rstrip('.')})")
            continue
        if name not in COMPARED:
            others.append(f"{what} {mm} mm")
            continue
        differ = _differing(model, name, mm)
        if not differ:
            continue
        reasons = [*found.agree, *found.plain]
        if quote:
            reasons.append(f"Quote: {quote}")
            if notes._EXCEPT.search(quote):
                reasons.append("The note has an exception: it may not hold for every entry.")
        if raw.get("unsure"):
            reasons.append("The AI marked it unsure.")
        out.doubts.append(
            Doubt(
                about="note",
                text=f"The notes say {what} {mm} mm; {_say(differ)}.",
                verdict="checked" if found.agree else "read_once",
                reasons=reasons,
                boxes=[stated.box],
                targets=[i for i, _, _ in differ],
                basis={"field": name, "mm": mm, "values": {i: v for i, _, v in differ}},
                **place(entry),
            )
        )
    out.message = f"{len(out.doubts)} doubt(s)."
    if others:
        out.message += f" Stated in the notes, not compared with the model: {', '.join(others)}."
    if aside:
        out.message += f" Set aside by BuildMetric's checks: {'; '.join(aside)}."
    return out


def _differing(model: dict[str, Any], name: str, mm: int) -> list[tuple[str, str, int]]:
    """(entry id, kind of entry, its value) of each entry that has the field set otherwise."""
    out = []
    for key, field, which in COMPARED[name]:
        for e in model.get(key) or []:
            value = e.get(field)
            if not isinstance(value, int) or value == mm or not e.get("id"):
                continue
            toilet = bool(notes.TOILET.search(str(e.get("name") or "")))
            if (which == "toilets" and not toilet) or (which == "others" and toilet):
                continue
            out.append((str(e["id"]), _NAMES[key], value))
    return out


def _say(differ: list[tuple[str, str, int]]) -> str:
    """'level GF has 3000 mm', '2 rooms have 1800 mm: A, B'."""
    groups: dict[tuple[str, int], list[str]] = {}
    for eid, kind, value in differ:
        groups.setdefault((kind, value), []).append(eid)
    parts = []
    for (kind, value), ids in groups.items():
        if len(ids) == 1:
            parts.append(f"{kind} {ids[0]} has {value} mm")
        else:
            shown = ", ".join(ids[:8]) + (f" and {len(ids) - 8} more" if len(ids) > 8 else "")
            parts.append(f"{len(ids)} {kind}s have {value} mm: {shown}")
    return "; ".join(parts)
