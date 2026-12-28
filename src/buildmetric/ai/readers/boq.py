"""What measures each BOQ item that has no calculator yet. Item numbers, units and descriptions
are sent; never a quantity, a rate or an amount. What else the item's own words say (the parts of
a combined item, its levels, bar sizes, leaves, frame width, which walls are half a brick thick) is
filled in by code, with no request (``checks.item_words``)."""

from __future__ import annotations

import re
from typing import Any

from buildmetric.ai import checks
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.proposals import Proposal, Step
from buildmetric.ai.readers.common import Project, Read, remembered
from buildmetric.ai.tasks import BATCH, suggest_boq_mapping
from buildmetric.boq import normal_unit
from buildmetric.model.building import unmapped


def _open_items(project: Project) -> list[dict[str, Any]]:
    """Items without a calculator, but those the consultant memory proposes one for."""
    known = remembered(project, "boq")
    return [
        {k: i.get(k) for k in ("code", "unit", "description")}
        for i in project.model().get("boq_items") or []
        if i.get("code") and i.get("description") and unmapped(i) and str(i["code"]) not in known
    ]


#: A level whose id or name says it is the foundation or the plinth: the levels "up to plinth
#: level" measures (the others are "above plinth level").
_BELOW_PLINTH = re.compile(r"\b(?:fdn|found\w*|footings?|plinth|sub-?structure)\b", re.IGNORECASE)


def _plinth_levels(project: Project, plinth: str) -> tuple[list[str] | None, str | None]:
    """The levels an item "up to" or "above plinth level" measures, or a note why not."""
    levels = [lv for lv in project.model().get("levels") or [] if lv.get("id")]
    below = [
        str(lv["id"]) for lv in levels if _BELOW_PLINTH.search(f"{lv['id']} {lv.get('name') or ''}")
    ]
    above = [str(lv["id"]) for lv in levels if str(lv["id"]) not in below]
    words = "up to plinth level" if plinth == "up_to" else "above plinth level"
    if not below or not above:
        return None, f"Its words say {words}, but no level's name tells which: choose its levels."
    return (below if plinth == "up_to" else above), None


def _walls(project: Project) -> list[int]:
    """The different thicknesses (mm) of the project's walls: those of the model, or those the
    drawings show while the model has none."""
    walls = [w.get("thickness_mm") for w in project.model().get("walls") or []]
    if not walls:
        for entry in project.drawings():
            g = project.extraction(entry["id"]).geometry
            walls += [w.thickness_mm for w in g.walls] if g is not None else []
    return sorted({t for t in walls if isinstance(t, int) and t > 0})


def _brick_walls(project: Project, half: bool, unit: str | None) -> tuple[list[int], str | None]:
    """The wall thicknesses a brickwork item measures when its words give no number: those of
    "half brick" walls, or, for a volume beside an item for the half brick ones, the others; or
    a note for a person."""
    low, high = checks.HALF_BRICK_MM
    walls = _walls(project)
    thin = [t for t in walls if low <= t <= high]
    if half:
        if len(thin) == 1:
            return thin, None
        found = f"the walls here are {_mm(walls)}" if walls else "no wall is known yet"
        return [], f"Its words say half brick, and {found}: choose its thickness."
    others = [
        i
        for i in project.model().get("boq_items") or []
        if checks.half_brick(str(i.get("description") or ""))
        and (unmapped(i) or i.get("calculator") == "brickwork")
    ]
    if not others or (normal_unit(unit) or unit) != "Cum" or not thin:
        return [], None
    thick = [t for t in walls if t not in thin]
    if thick:
        return thick, None
    return [], (
        f"Item {others[0].get('code')} measures the half brick walls, and no thicker wall is "
        "known: choose its thickness, or those walls are measured twice."
    )


def _mm(walls: list[int]) -> str:
    return ", ".join(str(t) for t in walls) + " mm"


def _from_words(
    project: Project,
    description: str,
    unit: str | None,
    calculator: str,
    thickness: list[int] | None = None,
) -> tuple[dict[str, Any], list[str], list[str]]:
    """The fields the item's words fill in, what they are in words, and notes for a person.
    ``thickness``: what the AI read of a wall's thickness; the words fill it in only where it
    read none."""
    worded = checks.item_words(description, unit, calculator)
    value: dict[str, Any] = {}
    said: list[str] = []
    notes = list(worded.notes)
    if worded.also:
        value["also"] = [{"calculator": c} for c in worded.also]
        said.append(f"also {', '.join(worded.also)}")
    if worded.plinth:
        levels, note = _plinth_levels(project, worded.plinth)
        if levels:
            value["levels"] = levels
            said.append(f"levels {', '.join(levels)}")
        if note:
            notes.append(note)
    if worded.diameters:
        value["diameters"] = worded.diameters
        said.append(f"bars {', '.join(str(d) for d in worded.diameters)} mm")
    if worded.per_leaf:
        value["per_leaf"] = True
        said.append("per leaf")
    if worded.frame_mm:
        value["frame_mm"] = worded.frame_mm
        said.append(f"inside a {worded.frame_mm} mm frame")
    if calculator == "brickwork" and not thickness and worded.walls_mm:
        value["thickness_mm"] = worded.walls_mm
        value["walls_from_words"] = True
        said.append(f"walls of {_mm(worded.walls_mm)}")
    elif calculator == "brickwork" and not thickness:
        walls, note = _brick_walls(project, worded.half_brick, unit)
        if walls:
            value["thickness_mm"] = walls
            value["walls_from_words"] = True  # said in the review note
            said.append(
                f"half brick, walls of {_mm(walls)}"
                if worded.half_brick
                else f"walls of {_mm(walls)} (half brick walls have an item of their own)"
            )
        if note:
            notes.append(note)
    return value, said, notes


def steps(project: Project) -> list[Step]:
    items = _open_items(project)
    if not items:
        return []
    known = len(remembered(project, "boq"))
    return [
        Step(
            id="boq",
            kind="boq",
            title=f"BOQ items without a calculator ({len(items)})"
            + (f"; {known} more proposed by the consultant memory, not asked" if known else ""),
            questions=-(-len(items) // BATCH),
            sends="their item numbers, units and descriptions (no quantities, rates or amounts)",
        )
    ]


def read(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    items = _open_items(project)
    out = Read()
    if not items:
        out.message = "Every BOQ item has a calculator now."
        return out
    waiting = {str(i["code"]): i for i in items}
    elsewhere = []
    for s in suggest_boq_mapping(gateway, items):
        item = waiting.pop(s.code)
        description = str(item["description"])
        worded, said, notes = (
            _from_words(project, description, item.get("unit"), s.calculator, s.thickness_mm)
            if s.calculator
            else ({}, [], [])
        )
        also = tuple(p["calculator"] for p in worded.get("also", []))
        found = checks.check_item(s.calculator, description, item.get("unit"), also)
        if s.calculator is None:
            if not found.against:
                elsewhere.append(s.code)
                continue
            out.proposals.append(
                Proposal(
                    kind="advice",
                    text=f"Item {s.code}: the AI says BuildMetric does not measure it.",
                    verdict="conflict",
                    reasons=[*found.against, *([s.reason] if s.reason else [])],
                    targets=[s.code],
                )
            )
            continue
        found.against += s.notes
        if said:
            found.plain.append(f"Read from its words by code: {'; '.join(said)}.")
        found.plain += notes
        verdict, reasons = checks.settle(found)
        parts = [f"finish {s.finish}" if s.finish else None, s.material, *(s.kinds or [])]
        parts += [f"{t} mm" for t in s.thickness_mm or []]
        detail = ", ".join(p for p in [*parts, *said] if p)
        value = s.model_dump(
            include={"code", "calculator", "finish", "material", "thickness_mm", "kinds"}
        )
        value.update(worded)
        out.proposals.append(
            Proposal(
                kind="boq_item",
                text=f"Item {s.code}: {s.calculator}" + (f" ({detail})" if detail else ""),
                value={**value, "description": description},
                verdict=verdict,
                reasons=list(dict.fromkeys([*reasons, *([s.reason] if s.reason else [])])),
                targets=[s.code],
            )
        )
    if elsewhere:
        out.proposals.append(
            Proposal(
                kind="advice",
                text=f"Not measured by BuildMetric, says the AI: item(s) {', '.join(elsewhere)}.",
                reasons=["Measure them with extra lines, or take them off the BOQ tab."],
                targets=elsewhere,
            )
        )
    out.unread = [f"Item {code}: the AI gave no answer." for code in waiting]
    return out
