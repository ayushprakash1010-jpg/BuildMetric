"""The names of the spaces and the tags of the openings that the drawing reader left open.

On a scan only what a person traced is asked about (at the scale a person set): its rooms and
openings are never measured from the picture, and a room's printed size is read to check the
traced one, never to replace it."""

from __future__ import annotations

from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.client import Question
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.pictures import Shape, Tile, letters, plan_pictures, tiles
from buildmetric.ai.proposals import Proposal, Step
from buildmetric.ai.readers.common import (
    SN,
    SYSTEM,
    B,
    Project,
    Read,
    S,
    arr,
    blocked,
    entry_of,
    enum,
    in_region,
    look,
    obj,
    place,
    rows,
    text_of,
    title,
)
from buildmetric.drawing import pointers
from buildmetric.drawing.models import DrawingExtraction
from buildmetric.drawing.patterns import as_scheduled, parse_size, plain_text, written_tag
from buildmetric.drawing.pdf import Mark, PageContent, Span
from buildmetric.geometry.models import OpeningGeom

#: A page with fewer lines has no plan on it.
PLAN_LINES = 30
_KINDS = {
    "door": "a door",
    "window": "a window",
    "ventilator": "a ventilator",
    "opening_without_door": "an opening without a door",
}
_PROMPT = """Picture 1 is part of a floor plan. Picture 2 is the same picture with marks added by
our software: green {z} labels are spaces it found (dashed outline, the label in the space's
top-left corner), magenta {q} labels are places where it thinks a door, window or opening is
(magenta box). The marks can be wrong: a {z} may be a piece of furniture, a {q} may be on a
dimension line.
For every {z}: is it a room or space of the building (is_room), its name exactly as printed in the
original script (name), the name in English (name_en), its size exactly as printed (size, e.g.
'3600X3000'). A name belongs to the space it is printed in, never to the one beside it.
For every {q}: what is drawn there (kind) and the door/window tag printed beside it in picture 1
(tag, e.g. D1). {z} and {q} labels are ours: never give one as a tag.
A name or tag may also be printed outside, away from what it names, with a thin line running from
it: follow the line to its end, and give the name or tag to the mark where the line ends, not to
the nearest one.
Answer for every mark: {marks}."""
_SCHEMA = obj(
    spaces=arr(obj(id=S, is_room=B, name=SN, name_en=SN, size=SN, unsure=B)),
    openings=arr(obj(id=S, kind=enum(*_KINDS, "not_an_opening"), tag=SN, unsure=B)),
)


def steps(project: Project) -> list[Step]:
    out = []
    for entry in project.drawings():
        if entry.get("kind", "architectural") != "architectural":
            continue
        ex = project.extraction(entry["id"])
        no_scale = ex.scale.ratio is None and (ex.vector_lines >= PLAN_LINES or ex.is_raster)
        if ex.geometry is None and not no_scale and not ex.is_raster:
            continue  # a page without a plan (a schedule, notes)
        step = Step(
            id=f"plan:{entry['id']}",
            kind="plan",
            title=f"Room names and door/window tags: {title(entry)}",
            drawing=entry["id"],
        )
        if no_scale and ex.is_raster:
            step.message = (
                "A scan without a scale: if it is a plan, set the scale on the Drawings tab (two "
                "points a known distance apart), trace its rooms and openings there, and prepare "
                "again. Nothing on a scan is measured from the picture."
            )
        elif ex.geometry is None and not ex.is_raster:
            step.message = (
                "It has no scale yet, so its rooms and openings are not known. If it is a plan, "
                "set the scale on the Drawings tab and prepare again."
            )
        elif ex.is_raster and not (ex.geometry and (ex.geometry.spaces or ex.geometry.openings)):
            step.message = (
                "A scan: if it is a plan, trace its rooms and openings on the Drawings tab (draw "
                "room, draw wall, draw opening) first. Only what is traced is named and tagged "
                "here."
            )
        elif not (asked := _asked(ex)):
            step.message = "Every space has a name and every opening a tag."
        else:
            content = project.content(entry["id"])
            step.look, step.message = look(ex, content, entry)
            if step.look != "needed":
                step.questions = len(_tiles(asked, _labels_outside(ex, content)))
                spaces = sum(1 for s in asked if s.space)
                step.sends = (
                    f"{step.questions} part(s) of the plan, each as a picture and again with our "
                    f"marks: {spaces} space(s) without a name, {len(asked) - spaces} opening(s) "
                    "without a tag"
                )
        out.append(step)
    return out


def _asked(ex: DrawingExtraction) -> list[Shape]:
    """The spaces without a name and the openings without a tag; an opening read twice once."""
    g = ex.geometry
    if g is None:
        return []
    twice = checks.duplicates(g.openings)
    shapes = [
        Shape(s.id, s.bbox, True)
        for s in g.spaces
        if s.kind == "room" and not s.name and s.point is not None
    ]
    return shapes + [
        Shape(o.id, o.bbox, False) for o in g.openings if o.tag is None and o.id not in twice
    ]


def _labels_outside(ex: DrawingExtraction, content: PageContent) -> list[pointers.Label]:
    return pointers.labels(ex, content, in_region(content.spans, ex.region))


def _tiles(asked: list[Shape], outside: list[pointers.Label]) -> list[Tile]:
    """The parts of the plan to send: each shape with every text whose line runs to it, and no
    text beside the plan cut in half."""
    beside = {s.id: [label.box for label in outside if s.id in label.to] for s in asked}
    return tiles(asked, beside, [label.box for label in outside])


def read(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    entry = entry_of(project, step.drawing)
    if entry is None:
        return Read(message="The drawing was deleted.")
    ex = project.extraction(entry["id"])
    g = ex.geometry
    if g is None:
        return Read(message=step.message)
    asked = _asked(ex)
    if asked and (why := blocked(project, entry, ex)):
        return Read(message=why)
    content = project.content(entry["id"])
    spans = in_region(content.spans, ex.region)
    out = Read(message=step.message if not asked else "")
    at = place(entry)
    boxes = {o.id: o.bbox for o in g.openings}
    for oid, twin in checks.duplicates(g.openings).items():
        out.proposals.append(
            Proposal(
                kind="advice",
                text=f"{oid} and {twin} were read at one place: remove one if it is one opening.",
                verdict="conflict",
                reasons=["Found by the drawing reader's own check; the AI was asked about one."],
                boxes=[boxes[oid]],
                targets=[oid, twin],
                **at,
            )
        )
    outside = _labels_outside(ex, content)
    parts = _tiles(asked, outside)
    answers = _ask(parts, entry, project, gateway, [s.text for s in spans]) if asked else {}
    _spaces(ex, spans, outside, answers, at, out)
    widths = known_widths(project, so_far)
    _openings(ex, widths, spans, outside, content.marks, answers, at, out)
    out.unread += [f"{s.id}: the AI gave no answer." for s in asked if s.id not in answers]
    return out


def _ask(
    parts: list[Tile],
    entry: dict[str, Any],
    project: Project,
    gateway: Gateway,
    texts: list[str],
) -> dict[str, dict[str, Any]]:
    """Shape id -> what the AI answered about it."""
    answers: dict[str, dict[str, Any]] = {}
    z, q = letters(texts)
    with project.file(entry["id"]) as path:
        for tile in parts:
            names = _labels(tile, z, q)
            prompt = _PROMPT.format(z=z, q=q, marks=", ".join(names.values()))
            pictures = plan_pictures(path, entry.get("page", 0), tile, names)
            reply = gateway.ask(Question("plan", (prompt, *pictures), _SCHEMA, system=SYSTEM))
            known = {label: sid for sid, label in names.items()}
            for raw in (*rows(reply.answer, "spaces"), *rows(reply.answer, "openings")):
                sid = known.pop(str(raw.get("id", "")).strip(" :."), None)
                if sid is not None:  # asked about, and answered once
                    answers[sid] = raw
    return answers


def _labels(tile: Tile, z: str, q: str) -> dict[str, str]:
    """Shape id -> the label on the picture, numbered in reading order within the tile."""
    out: dict[str, str] = {}
    for letter, space in ((z, True), (q, False)):
        ordered = sorted(
            (s for s in tile.shapes if s.space is space),
            key=lambda s: (round(s.box[1] / 40), s.box[0], s.id),
        )
        out.update({s.id: f"{letter}{n}" for n, s in enumerate(ordered, 1)})
    return out


def _spaces(
    ex: DrawingExtraction,
    spans: list[Span],
    outside: list[pointers.Label],
    answers: dict[str, dict[str, Any]],
    at: dict[str, Any],
    out: Read,
) -> None:
    g = ex.geometry
    assert g is not None
    inside = checks.texts_by_space(g, spans)
    sizes = [
        ((ex.rooms[s.label].length_mm, ex.rooms[s.label].breadth_mm), s)
        for s in g.spaces
        if s.label is not None
    ]
    doubted: list[str] = []
    for space in g.spaces:
        raw = answers.get(space.id)
        if raw is None or space.point is None:
            continue
        name = text_of(raw.get("name"))
        size = text_of(raw.get("size"), 40)
        if size and (printed := parse_size(size)):
            sizes.append((printed, space))
        elif ex.is_raster and raw.get("is_room") is not False:
            out.unread.append(
                f"{space.id}: no size is printed in it, so its traced size is not checked."
            )
        if raw.get("is_room") is False:
            # Never applied by itself: in trials real rooms were called "not a room".
            doubted.append(space.id)
        if name is None:
            pointed = " ".join(pointers.names_to(outside, space.id))
            if pointed:
                out.unread.append(
                    f"{space.id}: the AI found no name for it, but a line on the drawing runs "
                    f"from {pointed} to it: look."
                )
            elif raw.get("is_room") is not False:
                out.unread.append(f"{space.id}: the AI found no name printed in it.")
            continue
        found = checks.check_name(name, size, space, inside, bool(spans), outside)
        if raw.get("is_room") is False:
            found.plain.append("The AI doubts that this is a room.")
        if raw.get("unsure"):
            found.plain.append("The AI marked it unsure.")
        verdict, reasons = checks.settle(found)
        english = text_of(raw.get("name_en"))
        also = f" ({english})" if english and checks.words(english) != checks.words(name) else ""
        out.proposals.append(
            Proposal(
                kind="space_name",
                text=f"{space.id} is {name}{also}",
                value={"at": list(space.point), "name": name},
                verdict=verdict,
                reasons=reasons,
                boxes=[space.bbox],
                targets=[space.id],
                **at,
            )
        )
    if doubted:
        out.proposals.append(
            Proposal(
                kind="advice",
                text=f"{', '.join(doubted)} may not be rooms (a shaft, furniture, a void).",
                reasons=["Nothing is changed by this: mark them on the drawing if it is so."],
                boxes=[s.bbox for s in g.spaces if s.id in doubted],
                targets=doubted,
                **at,
            )
        )
    doubt = checks.scale_doubt(sizes, ex.scale.ratio)
    if doubt:
        out.proposals.append(Proposal(kind="advice", text=doubt, verdict="conflict", **at))


def known_widths(project: Project, so_far: list[Proposal]) -> dict[str, int | None]:
    """Every door/window type known: the model's, the schedules', and those just proposed."""
    out: dict[str, int | None] = {}
    for p in so_far:
        if p.kind == "opening_type" and p.value:
            out[p.value["tag"]] = p.value["width_mm"]
    for entry in project.drawings():
        for row in project.extraction(entry["id"]).schedule_rows:
            out[row.tag] = row.width_mm or None
    for t in project.model().get("opening_types") or []:
        if t.get("tag"):
            out[str(t["tag"])] = t.get("width_mm")
    return out


def _openings(
    ex: DrawingExtraction,
    widths: dict[str, int | None],
    spans: list[Span],
    outside: list[pointers.Label],
    marks: list[Mark],
    answers: dict[str, dict[str, Any]],
    at: dict[str, Any],
    out: Read,
) -> None:
    g = ex.geometry
    assert g is not None
    taken = {ex.tags[o.tag_hit].bbox for o in g.openings if o.tag_hit is not None}
    untagged: dict[str, list[OpeningGeom]] = {}
    for op in g.openings:
        raw = answers.get(op.id)
        if raw is None:
            continue
        kind = raw.get("kind")
        tag = plain_text(text_of(raw.get("tag"), 20) or "").upper().replace(" ", "")
        if not written_tag(tag):
            if pointed := pointers.tags_to(outside, op.id):
                out.unread.append(
                    f"{op.id}: the AI read no tag, but a line on the drawing runs from "
                    f"{', '.join(pointed)} to it: look."
                )
            untagged.setdefault(str(kind), []).append(op)
            continue
        tag = as_scheduled(tag, widths)
        swing = checks.swing_at(op, marks, g.mm_per_pt)
        found = checks.check_tag(tag, op, widths, spans, taken, swing, outside)
        if kind == "not_an_opening":
            found.against.append("The AI doubts that this is an opening at all.")
        if raw.get("unsure"):
            found.plain.append("The AI marked it unsure.")
        verdict, reasons = checks.settle(found)
        x0, y0, x1, y1 = op.bbox
        out.proposals.append(
            Proposal(
                kind="opening_tag",
                text=f"{op.id} is {tag}",
                value={"at": [round((x0 + x1) / 2, 2), round((y0 + y1) / 2, 2)], "tag": tag},
                verdict=verdict,
                reasons=reasons,
                boxes=[op.bbox],
                targets=[op.id],
                **at,
            )
        )
    for kind, found_ops in untagged.items():
        ids = [o.id for o in found_ops]
        if kind not in (*_KINDS, "not_an_opening"):
            out.unread += [f"{i}: no tag was read." for i in ids]
            continue
        arcs = [o.id for o in found_ops if checks.swing_at(o, marks, g.mm_per_pt)]
        odd = bool(arcs) and kind != "door"
        if kind == "not_an_opening":
            text = f"May not be an opening: {', '.join(ids)}. Look, and remove it if so."
        else:
            text = f"Looks like {_KINDS[kind]}, with no tag printed beside it: {', '.join(ids)}."
        reasons = ["Nothing is changed by this: choose the type on the drawing."]
        if odd:
            reasons.insert(0, f"A door swing is drawn at {', '.join(arcs)}.")
        out.proposals.append(
            Proposal(
                kind="advice",
                text=text,
                verdict="conflict" if odd else "read_once",
                reasons=reasons,
                boxes=[o.bbox for o in found_ops],
                targets=ids,
                **at,
            )
        )
