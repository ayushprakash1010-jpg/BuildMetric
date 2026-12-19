"""The marks of the footings, columns, beams and slabs on a structural plan that the drawing
reader found without one (traced members of a scan too).

As with a plan's rooms and openings, the members go out twice: as drawn, and with our labels on
them, so the answer names our shapes and never a position. A mark is checked by code: its family
(F2 is a footing's), the schedules (is there such a mark, of that size?), and the text beside the
member. Accepting one marks the member on the drawing (``TagStructure``) with a review note,
which the members drafted from it carry.
"""

from __future__ import annotations

from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.client import Question
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.pictures import Shape, Tile, free_letters, plan_pictures, tiles
from buildmetric.ai.proposals import Proposal, Step
from buildmetric.ai.readers.common import (
    LOOK,
    SN,
    SYSTEM,
    B,
    Box,
    Project,
    Read,
    S,
    arr,
    blocked,
    entry_of,
    look,
    obj,
    place,
    rows,
    text_of,
    title,
)
from buildmetric.ai.readers.plan import PLAN_LINES
from buildmetric.ai.readers.structure import KINDS
from buildmetric.drawing.models import DrawingExtraction
from buildmetric.drawing.pdf import Span
from buildmetric.drawing.structural_schedule import is_mark, normal_mark
from buildmetric.geometry.models import StructureGeometry

_ATTR = {"footing": "footings", "column": "columns", "beam": "beams", "slab": "slabs"}
#: Footings and slabs are outlined dashed (a label inside), columns and beams boxed.
_OUTLINED = {"footing", "slab"}
_PROMPT = """Picture 1 is part of a structural drawing (a foundation or framing plan). Picture 2
is the same picture with marks added by our software: {legend}. The marks can be wrong: a box may
not be a member at all.
For every label give the member's mark printed beside, on or inside it in picture 1 (e.g. F1, C2,
FB3, S1), or null if none is printed. Our labels are ours: never give one as a mark. Answer for
every label: {labels}."""
_SCHEMA = obj(members=arr(obj(id=S, mark=SN, unsure=B)))


def _untagged(s: StructureGeometry) -> list[tuple[str, Any]]:
    return [(kind, m) for kind in KINDS for m in getattr(s, _ATTR[kind]) if m.tag is None]


def steps(project: Project) -> list[Step]:
    out = []
    for entry in project.drawings():
        if entry.get("kind") != "structural":
            continue
        ex = project.extraction(entry["id"])
        content = project.content(entry["id"])
        s = ex.structure
        no_scale = s is None and (ex.is_raster or ex.vector_lines >= PLAN_LINES)
        if not no_scale and (s is None or not _untagged(s)):
            continue
        step = Step(
            id=f"members:{entry['id']}",
            kind="members",
            title=f"Member marks: {title(entry)}",
            drawing=entry["id"],
        )
        if s is None:
            step.message = (
                "It has no scale yet, so its members are not known. Set the scale on the Drawings "
                "tab (on a scan: two points a known distance apart, then trace the members), and "
                "prepare again."
            )
        else:
            step.look = look(ex, content, entry)
            found = _untagged(s)
            step.questions = len(tiles(_shapes(found)))
            if step.look == "needed":
                step.message = LOOK
                step.questions = 0
            else:
                step.sends = (
                    f"{step.questions} part(s) of the plan, each as a picture and again with our "
                    f"marks: {len(found)} member(s) without a mark"
                )
        out.append(step)
    return out


def _shapes(found: list[tuple[str, Any]]) -> list[Shape]:
    return [Shape(m.id, m.bbox, kind in _OUTLINED) for kind, m in found]


def read(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    entry = entry_of(project, step.drawing)
    if entry is None:
        return Read(message="The drawing was deleted.")
    ex = project.extraction(entry["id"])
    if ex.structure is None:
        return Read(message=step.message)
    why = blocked(project, entry, ex)
    if why:
        return Read(message=why)
    found = _untagged(ex.structure)
    if not found:
        return Read(message="Every member has a mark.")
    spans = project.content(entry["id"]).spans
    kinds = {m.id: kind for kind, m in found}
    answers = _ask(found, kinds, entry, project, gateway, [s.text for s in spans])
    out = Read()
    scheduled = schedule_sizes(project, so_far)
    at = place(entry)
    for kind, member in found:
        raw = answers.get(member.id)
        if raw is None:
            out.unread.append(f"{member.id}: the AI gave no answer.")
            continue
        mark = normal_mark(text_of(raw.get("mark"), 20) or "")
        if not mark:
            out.unread.append(f"{member.id}: no {kind} mark is printed at it.")
            continue
        if not is_mark(mark):
            out.unread.append(f"{member.id}: its mark was read as '{mark}': enter it by hand.")
            continue
        beside = [
            s
            for s in spans
            if normal_mark(s.text) == mark and _gap(s, member.bbox) <= checks.NEAR_PT
        ]
        taken = _taken(ex, kind, mark, member.id, beside)
        size = _size(kind, member)
        check = checks.check_member(kind, mark, size, scheduled.get(kind), beside, taken)
        if raw.get("unsure"):
            check.plain.append("The AI marked it unsure.")
        verdict, reasons = checks.settle(check)
        x0, y0, x1, y1 = member.bbox
        out.proposals.append(
            Proposal(
                kind="structure_tag",
                text=f"{member.id} is {kind} {mark}",
                value={
                    "element": kind,
                    "at": [round((x0 + x1) / 2, 2), round((y0 + y1) / 2, 2)],
                    "tag": mark,
                },
                verdict=verdict,
                reasons=reasons,
                boxes=[member.bbox],
                targets=[member.id],
                **at,
            )
        )
    return out


def _ask(
    found: list[tuple[str, Any]],
    kinds: dict[str, str],
    entry: dict[str, Any],
    project: Project,
    gateway: Gateway,
    texts: list[str],
) -> dict[str, dict[str, Any]]:
    """Member id -> what the AI answered about it."""
    answers: dict[str, dict[str, Any]] = {}
    letter = dict(zip(KINDS, free_letters(texts, len(KINDS)), strict=True))
    with project.file(entry["id"]) as path:
        for tile in tiles(_shapes(found)):
            names = _labels(tile, kinds, letter)
            used = sorted({kinds[s.id] for s in tile.shapes}, key=KINDS.index)
            legend = "; ".join(
                f"{letter[k]} labels are {_ATTR[k]} "
                f"({'dashed outline, the label inside' if k in _OUTLINED else 'boxed'})"
                for k in used
            )
            prompt = _PROMPT.format(legend=legend, labels=", ".join(names.values()))
            pictures = plan_pictures(path, entry.get("page", 0), tile, names)
            reply = gateway.ask(Question("members", (prompt, *pictures), _SCHEMA, system=SYSTEM))
            known = {label: mid for mid, label in names.items()}
            for raw in rows(reply.answer, "members"):
                mid = known.pop(str(raw.get("id", "")).strip(" :."), None)
                if mid is not None:
                    answers[mid] = raw
    return answers


def _labels(tile: Tile, kinds: dict[str, str], letter: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for kind in KINDS:
        ordered = sorted(
            (s for s in tile.shapes if kinds[s.id] == kind),
            key=lambda s: (round(s.box[1] / 40), s.box[0], s.id),
        )
        out.update({s.id: f"{letter[kind]}{n}" for n, s in enumerate(ordered, 1)})
    return out


def _size(kind: str, member: Any) -> list[int]:
    if kind == "footing":
        return sorted((member.length_mm, member.breadth_mm))
    if kind == "column":
        if member.diameter_mm:
            return [member.diameter_mm]
        return sorted((member.width_mm, member.depth_mm)) if member.width_mm else []
    if kind == "beam":
        return [member.width_mm] if member.width_mm and not member.centreline else []
    return [member.thickness_mm] if member.thickness_mm else []


def schedule_sizes(project: Project, so_far: list[Proposal]) -> dict[str, dict[str, list[int]]]:
    """Kind -> every mark known (the schedules read, the rows just proposed, the model) -> the
    size its row gives, as a plan shows it (empty: not known). A kind with no schedule at all is
    left out."""
    out: dict[str, dict[str, list[int]]] = {}

    def add(kind: str, mark: str, sizes: dict[str, Any]) -> None:
        out.setdefault(kind, {}).setdefault(mark, checks.drawn_sizes(kind, sizes))

    for entry in project.drawings():
        for schedule in project.extraction(entry["id"]).structural_schedules:
            for row in [*schedule.footings, *schedule.columns, *schedule.beams, *schedule.slabs]:
                add(schedule.kind, row.tag, row.model_dump())
    for p in so_far:
        if p.kind == "structure_row" and p.value:
            add(p.value["schedule"], p.value["tag"], {})
    model = project.model()
    for t in model.get("footing_types") or []:
        add("footing", str(t.get("tag")), t)
    for t in model.get("column_types") or []:
        add("column", str(t.get("tag")), t)
    for b in model.get("frame_beams") or []:
        if b.get("mark"):
            add("beam", str(b["mark"]), b)
    for sl in model.get("slabs") or []:
        if sl.get("mark"):
            add("slab", str(sl["mark"]), sl)
    return out


def _taken(ex: DrawingExtraction, kind: str, mark: str, mid: str, beside: list[Span]) -> set[Box]:
    """The texts of this mark beside the member that stand nearer another member of its kind
    marked so already: that member's mark, not this one's."""
    assert ex.structure is not None
    others = [m for m in getattr(ex.structure, _ATTR[kind]) if m.id != mid and m.tag == mark]
    me = next(m for m in getattr(ex.structure, _ATTR[kind]) if m.id == mid)
    return {s.bbox for s in beside if any(_gap(s, o.bbox) < _gap(s, me.bbox) for o in others)}


def _gap(span: Span, box: Box) -> float:
    dx = max(box[0] - span.x1, span.x0 - box[2], 0.0)
    dy = max(box[1] - span.y1, span.y0 - box[3], 0.0)
    return max(dx, dy)
