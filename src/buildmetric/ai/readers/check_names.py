"""The check before issue: the names and door/window tags on an applied plan that the drawing's own
text does not confirm (typed by hand, accepted from the AI, read from lines, traced on a scan),
looked at again in the picture. A doubt where what is printed there differs from what BuildMetric
holds; a name or tag the drawing's own text confirms is never asked about.

Sent: the parts of the plan with those shapes, as drawn and with our marks (the same pictures as
preparing sends), and the names and tags held for them. A scan only once a person looked at it for
prices (``common.blocked``)."""

from __future__ import annotations

from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.client import Question
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.pictures import Shape, letters, plan_pictures
from buildmetric.ai.proposals import Doubt, Step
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
    in_region,
    look,
    obj,
    place,
    rows,
    text_of,
    title,
)
from buildmetric.ai.readers.plan import _labels, _labels_outside, _tiles
from buildmetric.drawing import pointers
from buildmetric.drawing.models import DrawingExtraction
from buildmetric.drawing.patterns import plain_text, tag_key, written_tag
from buildmetric.drawing.pdf import Span

_PROMPT = """Picture 1 is part of a floor plan. Picture 2 is the same picture with marks added by
our software: green {z} labels are spaces (dashed outline, the label in the space's top-left
corner), magenta {q} labels are doors, windows or openings (magenta box). For each mark we hold a
room name or a door/window tag:
{held}
For every mark: is the name or tag printed at that place in picture 1 the one we hold (same), and
what is printed there, exactly as printed (printed; null when nothing is printed there). A name
belongs to the space it is printed in, never to the one beside it; a tag to the opening it stands
beside. One printed outside with a thin line running from it belongs to the mark where the line
ends. {z} and {q} labels are ours: never give one as printed."""
_SCHEMA = obj(marks=arr(obj(id=S, same=B, printed=SN, unsure=B)))


def _unconfirmed(
    ex: DrawingExtraction, spans: list[Span], outside: list[pointers.Label]
) -> list[tuple[Shape, str]]:
    """The named spaces whose name the drawing's text does not say (in them, or beside the plan
    with a line to them), and the tagged openings whose tag was not read from the drawing's text;
    with the name or tag held."""
    g = ex.geometry
    if g is None:
        return []
    inside = checks.texts_by_space(g, spans)
    out = []
    for s in g.spaces:
        if s.kind != "room" or not s.name or s.point is None:
            continue
        wanted = set(checks.words(s.name))
        here = [*inside.get(s.id, []), *pointers.names_to(outside, s.id)]
        if not (wanted and wanted <= {w for text in here for w in checks.words(text)}):
            out.append((Shape(s.id, s.bbox, True), s.name))
    out += [
        (Shape(o.id, o.bbox, False), o.tag)
        for o in g.openings
        if o.tag
        and o.tag_hit is None
        and tag_key(o.tag) not in {tag_key(t) for t in pointers.tags_to(outside, o.id)}
    ]
    return out


def steps(project: Project) -> list[Step]:
    out = []
    for entry in project.drawings():
        if entry.get("kind", "architectural") != "architectural" or not entry.get("level"):
            continue
        ex = project.extraction(entry["id"])
        if ex.geometry is None:
            continue
        step = Step(
            id=f"check_names:{entry['id']}",
            kind="check_names",
            title=f"Names and tags against the picture: {title(entry)}",
            drawing=entry["id"],
        )
        content = project.content(entry["id"])
        outside = _labels_outside(ex, content)
        held = _unconfirmed(ex, in_region(content.spans, ex.region), outside)
        if not held:
            step.message = "Every name and tag on it stands in the drawing's own text."
        else:
            step.look, step.message = look(ex, content, entry)
            if step.look != "needed":
                step.questions = len(_tiles([shape for shape, _ in held], outside))
                spaces = sum(1 for shape, _ in held if shape.space)
                step.sends = (
                    f"{step.questions} part(s) of the plan, each as a picture and again with our "
                    f"marks, and the names and tags held for {spaces} space(s) and "
                    f"{len(held) - spaces} opening(s) that no text on the drawing confirms"
                )
        out.append(step)
    return out


def read(step: Step, project: Project, gateway: Gateway) -> Read:
    entry = entry_of(project, step.drawing)
    if entry is None:
        return Read(message="The drawing was deleted.")
    ex = project.extraction(entry["id"])
    g = ex.geometry
    if g is None:
        return Read(message="Its plan is no longer read.")
    content = project.content(entry["id"])
    spans = in_region(content.spans, ex.region)
    outside = _labels_outside(ex, content)
    unconfirmed = _unconfirmed(ex, spans, outside)
    if unconfirmed and (why := blocked(project, entry, ex)):
        return Read(message=why)
    held = {shape.id: name for shape, name in unconfirmed}
    shapes = [shape for shape, _ in unconfirmed]
    out = Read(message="" if shapes else "Every name and tag on it stands in the drawing's text.")
    if not shapes:
        return out
    answers: dict[str, dict[str, Any]] = {}
    z, q = letters([s.text for s in spans])
    with project.file(entry["id"]) as path:
        for tile in _tiles(shapes, outside):
            names = _labels(tile, z, q)
            listing = "\n".join(f"{names[s.id]} = {held[s.id]}" for s in tile.shapes)
            prompt = _PROMPT.format(z=z, q=q, held=listing)
            pictures = plan_pictures(path, entry.get("page", 0), tile, names)
            reply = gateway.ask(
                Question("check_names", (prompt, *pictures), _SCHEMA, system=SYSTEM)
            )
            known = {label: sid for sid, label in names.items()}
            for raw in rows(reply.answer, "marks"):
                sid = known.pop(str(raw.get("id", "")).strip(" :."), None)
                if sid is not None:
                    answers[sid] = raw
    inside = checks.texts_by_space(g, spans)
    boxes = {s.id: s.box for s in shapes}
    agree = 0
    aside: list[str] = []
    bare: list[str] = []
    for shape in shapes:
        raw = answers.get(shape.id)
        if raw is None:
            out.unread.append(f"{shape.id}: the AI gave no answer.")
            continue
        printed = text_of(raw.get("printed"), 60)
        if shape.space:
            doubt = _space(shape.id, held[shape.id], printed, inside, bool(spans), aside)
        else:
            doubt = _opening(shape.id, held[shape.id], printed, boxes[shape.id], spans)
        if doubt is None:
            if raw.get("same") is True or (printed and _same(printed, held[shape.id])):
                agree += 1
            elif printed is None:
                bare.append(shape.id)
            continue
        if raw.get("unsure"):
            doubt.reasons.append("The AI marked it unsure.")
        out.doubts.append(
            doubt.model_copy(
                update={
                    "boxes": [boxes[shape.id]],
                    "targets": [shape.id],
                    "basis": {"held": held[shape.id], "reading": ex.fingerprint()},
                    **place(entry),
                }
            )
        )
    out.message = f"{len(out.doubts)} doubt(s); the AI reads {agree} as held."
    if bare:
        out.message += f" Nothing printed, says the AI, at {', '.join(bare)}."
    if aside:
        out.message += f" Set aside by BuildMetric's checks: {'; '.join(aside)}."
    return out


def _same(printed: str, held: str) -> bool:
    simple = plain_text(printed).upper().replace(" ", "")
    return set(checks.words(printed)) == set(checks.words(held)) or simple == held


def _space(
    sid: str,
    name: str,
    printed: str | None,
    inside: dict[str, list[str]],
    has_text: bool,
    aside: list[str],
) -> Doubt | None:
    wanted = set(checks.words(printed or ""))
    if not wanted or wanted == set(checks.words(name)):
        return None
    here = {w for text in inside.get(sid, []) for w in checks.words(text)}
    elsewhere = [
        other
        for other, texts in inside.items()
        if other != sid and wanted <= {w for t in texts for w in checks.words(t)}
    ]
    reasons = []
    verdict: Any = "read_once"
    if wanted <= here:
        verdict = "checked"
        reasons.append(f"The drawing's own text says {printed} here.")
    elif elsewhere:
        aside.append(f"{sid}: the name it reads, {printed}, is written in {elsewhere[0]}")
        return None
    elif not has_text:
        reasons.append("The drawing has no text of its own to check this against.")
    return Doubt(
        about="name",
        text=f"{sid} is named {name}; the AI reads {printed} printed in it.",
        verdict=verdict,
        reasons=reasons,
    )


def _opening(
    oid: str, tag: str, printed: str | None, box: tuple[float, float, float, float], spans: list
) -> Doubt | None:
    read = plain_text(printed or "").upper().replace(" ", "")
    if not written_tag(read) or tag_key(read) == tag_key(tag):
        return None
    beside = [s for s in spans if s.text == read and checks._gap(s, box) <= checks.NEAR_PT]
    return Doubt(
        about="tag",
        text=f"{oid} is tagged {tag}; the AI reads {read} printed beside it.",
        verdict="checked" if beside else "read_once",
        reasons=[f"The drawing's own text says {read} beside it."] if beside else [],
    )
