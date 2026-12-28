"""The check before issue: what stands between a project and a workbook that can be issued, as
findings for a person to look at, each with where to go to see it.

The checks here are code and cost nothing: the takeoff's own lines and issues, the drawings
against the model (applied or not, read again since on each level applied to, a schedule that says
another size than the model's opening type, names, tags and marks left open, room labels
outside every space, openings read twice, the scale against printed room sizes, external
references a DXF did not bind), the same place of a level read from two drawings (a new issue
applied beside the old one), walls running through columns on the same level (from where each
was read, the drawings set over one another by a page they share or by their grid lines; the
deduction line is proposed, never added), values that look like a slip of the keyboard, BOQ
descriptions whose own words point to another calculator or unit, what the AI proposed that
nobody decided, and what changed since the latest baseline. They run without AI, and with the AI
helper turned off. What the AI's check doubts (``ai/check.py``) is merged in by ``view``, only
from a run a person started.

A finding changes nothing: not the model, not a line, not a drawing. Where a fix is certain and
done by code alone (apply a drawing again, take the schedule's size of an opening type, measure an
item by what its words name, set a door sill's finish, open the rule set), the finding offers it
(``Finding.fixes``); a person's click does it, through ``app/fixes.py``. A person may set aside one
that is to be checked or for information, with a note, while it stays the same; one that must be
fixed (it keeps lines out of the totals, or the takeoff from running) goes only when it is fixed.
Nothing here is sent anywhere, and nothing is ever marked verified.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from buildmetric.ai import checks as reading
from buildmetric.ai.proposals import Doubt, Run
from buildmetric.app.measure import Measured, quantity_text
from buildmetric.app.prepare import stale
from buildmetric.app.reading import PLACED_KEYS, applications, entity_ids, owners, shares
from buildmetric.app.reading import title as _title
from buildmetric.app.review import apply_review
from buildmetric.app.store import NotFound, Store
from buildmetric.boq import normal_unit
from buildmetric.drawing.draft import DRAWING_PROVENANCE
from buildmetric.drawing.dxf import not_drawn
from buildmetric.drawing.models import DrawingExtraction, ScheduleRow
from buildmetric.model.building import FINISH_CALCULATORS, unmapped
from buildmetric.model.enums import Severity, Status
from buildmetric.model.floors import rows
from buildmetric.model.repeat import changed_since
from buildmetric.model.results import TakeoffResult
from buildmetric.takeoff.changes import compare
from buildmetric.takeoff.engine import NOT_MEASURED

Box = tuple[float, float, float, float]
Level = Literal["block", "check", "info"]
#: Must be fixed, then to be checked, then for information.
ORDER: dict[str, int] = {"block": 0, "check": 1, "info": 2}
#: mm: what a typed or read value can plausibly be (a zero too many or too few, a value in the
#: wrong field). Not a rule of measurement: a value outside raises a doubt and changes nothing.
PLAUSIBLE_MM: dict[str, dict[str, tuple[int, int]]] = {
    "levels": {
        "plaster_height_mm": (1800, 12000),
        "brick_height_mm": (1500, 12000),
        "external_height_mm": (1800, 15000),
        "storey_height_mm": (2000, 12000),
    },
    "rooms": {
        "length_mm": (300, 60000),
        "breadth_mm": (300, 60000),
        "plaster_height_mm": (1000, 12000),
        "skirting_height_mm": (50, 300),
        "dado_height_mm": (300, 3600),
    },
    "walls": {"thickness_mm": (50, 1000), "height_mm": (300, 12000)},
    "opening_types": {"width_mm": (300, 6000), "height_mm": (300, 4500), "sill_mm": (0, 3000)},
    "slabs": {"thickness_mm": (75, 600)},
}
_ENTRY = {
    "levels": "Level",
    "rooms": "Room",
    "walls": "Wall",
    "opening_types": "Type",
    "slabs": "Slab",
}
#: The part of the model a problem is about -> the tab that shows it.
_TABS = {
    "levels": "levels",
    "rooms": "rooms",
    "beams": "rooms",
    "openings": "openings",
    "opening_types": "openings",
    "walls": "walls",
    "external_faces": "walls",
    "boq_items": "boq",
    "footing_types": "structure",
    "footings": "structure",
    "column_types": "structure",
    "columns": "structure",
    "frame_beams": "structure",
    "slabs": "structure",
    "staircases": "structure",
    "extra_height_areas": "structure",
    "lintels": "structure",
    "bar_groups": "reinforcement",
}
#: "rooms[3] R4 > name: ...", or of a whole list "levels: ...".
_PROBLEM = re.compile(r"^(?P<key>[a-z_]+)(?:\[\d+\](?: (?P<id>[^\s>:]+))?|(?=:))")
#: Problems of an incomplete model listed one by one; the rest are counted.
MAX_PROBLEMS = 40
#: Entries named in one finding's text; the rest are counted.
NAMED = 8
#: A unit stated in a description, after "per": "per cum", "per running metre".
_PER = re.compile(r"\bper\s+((?:[a-z]+\.?\s?){1,3})", re.IGNORECASE)
_MEMBERS = {"footings": "footing", "columns": "column", "beams": "beam", "slabs": "slab"}


#: Calculators an item can be switched to with no more said: none of these needs a finish or a
#: selector that the words alone cannot give.
NEEDS_MORE = frozenset(
    {*FINISH_CALCULATORS, "openings", "brickwork", "manual", "derived", "same_as"}
)
#: Sill finishes offered on one finding: the flooring finishes of the BOQ, at most.
MAX_SILL_FINISHES = 4
#: mm: a column runs into a wall when it reaches at least this far into it both along the wall
#: and across it (less is the drawing's slop where a wall stops at a column's face). A reading
#: tolerance, not a rule of measurement: an overlap raises a finding and changes nothing.
OVERLAP_MIN_MM = 20
#: Grid lines of each direction named on two drawings, needed to set one over the other ...
GRID_MIN_COMMON = 2
#: mm: ... and how closely the offsets those lines give must agree (the same grid drawn at the
#: scales read).
GRID_AGREE_MM = 50
#: Two entries read from two drawings are the same place of the building when their boxes, set over
#: one another, share at least this part of the area both cover ...
SAME_PLACE_MIN = 0.5
#: ... and where the drawings cannot be set over one another, they may show the same floor when at
#: least this part of the entries of the smaller one are written alike on the other.
SAME_ENTRIES_MIN = 0.5
#: Entries that have a place of their own on a drawing: what a person calls them, and the fields
#: that say the same of the same one.
_PLACED: dict[str, tuple[str, tuple[str, ...]]] = {
    "rooms": ("room", ("name", "length_mm", "breadth_mm")),
    "footings": ("footing", ("type", "count")),
    "columns": ("column", ("type", "count")),
    "frame_beams": ("beam", ("mark", "length_mm", "count")),
    "slabs": ("slab", ("mark", "length_mm", "breadth_mm")),
}


class Fix(BaseModel):
    """A fix done by code on a person's click (``app/fixes.py``), never by itself."""

    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "apply_drawing",
        "take_schedule_size",
        "switch_calculator",
        "set_sill_finish",
        "open_ruleset",
    ]
    label: str
    #: The level to apply to, the type to resize, the calculator to switch to, the finish to set.
    value: str | None = None


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = ""
    severity: Level
    #: Found by BuildMetric's own checks, or doubted by the AI's.
    source: Literal["code", "ai"] = "code"
    code: str
    text: str
    reasons: list[str] = Field(default_factory=list)
    #: The AI's doubts: "checked" when BuildMetric's own data says the same, else "read_once".
    verdict: Literal["checked", "read_once"] | None = None
    drawing: str | None = None
    page: int | None = None
    boxes: list[Box] = Field(default_factory=list)
    #: Model entries it is about (ids of rooms, openings, walls, members; types' tags); or, on a
    #: drawing, the shapes it is about (S3, O4).
    targets: list[str] = Field(default_factory=list)
    #: BOQ items it is about.
    items: list[str] = Field(default_factory=list)
    #: The tab that shows it, when no entry or item says so.
    tab: str | None = None
    #: What it was found on: a person's "set aside" holds while this stays the same.
    basis: Any = None
    #: Fixes a person can have done in one click (see ``Fix``).
    fixes: list[Fix] = Field(default_factory=list)

    def keyed(self) -> Finding:
        found_on = self.basis if self.basis is not None else self.text
        content = [self.code, self.source, self.drawing, self.targets, self.items, found_on]
        raw = json.dumps(content, sort_keys=True, ensure_ascii=False, default=str)
        return self.model_copy(update={"key": hashlib.sha256(raw.encode()).hexdigest()[:16]})


@dataclass
class Checked:
    findings: list[Finding] = field(default_factory=list)
    #: What was checked, and what was not (and why): "nothing found" says what it covers.
    checked: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    #: The takeoff with the reviewers' verifications, when it ran.
    result: TakeoffResult | None = None
    #: Drawing -> the fingerprint of its reading now.
    readings: dict[str, str] = field(default_factory=dict)

    def add(self, severity: Level, code: str, text: str, **where: Any) -> None:
        self.findings.append(Finding(severity=severity, code=code, text=text, **where))


def run_checks(store: Store, pid: str, measured: Measured) -> Checked:
    """Every check by code, now. Nothing is sent and nothing is changed."""
    out = Checked()
    model = store.model(pid)
    _takeoff(out, measured, store.review(pid))
    _issue_fixes(out, model)
    _drawings(out, store, pid, model)
    _drawings_gone(out, store, pid, model)
    _drawn_twice(out, store, pid, model)
    _repeated_floors(out, store, pid, model)
    _wall_columns(out, store, pid, model)
    _plausible(out, model)
    _boq_words(out, model)
    _prepared(out, store, pid)
    _baseline(out, store, pid)
    out.findings = [f.keyed() for f in out.findings]
    return out


# -- the takeoff ---------------------------------------------------------------------------------


def _problem(problem: str) -> dict[str, Any]:
    match = _PROBLEM.match(problem)
    if match is None:
        return {"tab": "project"}
    key, eid = match["key"], match["id"]
    where: dict[str, Any] = {"tab": _TABS.get(key, "project")}
    if eid and key == "boq_items":
        where["items"] = [eid]
    elif eid and key in _TABS and key != "levels":
        where["targets"] = [eid]
    return where


def _takeoff(out: Checked, measured: Measured, review: dict[str, Any]) -> None:
    if measured.result is None:
        problems = measured.problems or [measured.message]
        for problem in problems[:MAX_PROBLEMS]:
            out.add("block", "MODEL_INCOMPLETE", problem, **_problem(problem))
        if len(problems) > MAX_PROBLEMS:
            more = len(problems) - MAX_PROBLEMS
            out.add("block", "MODEL_INCOMPLETE", f"And {more} more problem(s) in the model.")
        out.not_checked.append(
            f"The quantities, the measurement lines and the takeoff's own checks: the takeoff "
            f"cannot run until the model is complete ({measured.message})."
        )
        return
    result, lapsed = apply_review(measured.result, review)
    out.result = result
    lines = 0
    unverified = 0
    for item in result.items:
        code = str(item.item.code)
        lines += len(item.lines)
        unverified += sum(
            1 for ln in item.lines if ln.status != Status.VERIFIED and ln.quantity is not None
        )
        # An item not measured yet is one of the issue ITEMS_NOT_MEASURED, which names them all.
        missing = [
            ln
            for ln in item.lines
            if ln.status in (Status.MISSING_INFO, Status.UNSUPPORTED)
            and not (item.item.calculator == "not_measured" and ln.location == NOT_MEASURED)
        ]
        if missing:
            out.add(
                "block",
                "LINES_MISSING_INFO",
                f"Item {code}: {len(missing)} line(s) have no quantity (MISSING INFO), and are "
                "left out of its total.",
                reasons=_notes_of(missing),
                items=[code],
                targets=_sources(missing),
            )
        doubtful = [ln for ln in item.lines if ln.status == Status.NEEDS_REVIEW]
        if doubtful:
            out.add(
                "check",
                "LINES_NEED_REVIEW",
                f"Item {code}: {len(doubtful)} line(s) need review.",
                reasons=_notes_of(doubtful),
                items=[code],
                targets=_sources(doubtful),
            )
    codes = {str(i.item.code) for i in result.items}
    level = {Severity.ERROR: "block", Severity.WARNING: "check", Severity.INFO: "info"}
    # The rows not finished, in the order of their issues: each opens on its own tab, by its id
    # or not (a row may have none yet).
    rows = iter([u for u in result.unfinished if u.follows is None])
    unfinished = 0
    for issue in result.issues:
        tab = "project" if issue.code == "RULESET_UNCONFIRMED" else None
        if issue.code == "ROW_NOT_FINISHED":
            tab = _TABS.get(next(rows).key, "project")
            unfinished += 1
            if unfinished > MAX_PROBLEMS:
                continue
        # An issue names a BOQ item as "boq:<code>": it is about that item (its lines open from
        # the finding), not about an entry of the model.
        about = [e for e in issue.entities if e.startswith("boq:") and e[4:] in codes]
        out.add(
            level[issue.severity],  # type: ignore[arg-type]
            issue.code,
            issue.message,
            targets=[e for e in issue.entities if e not in about][:50],
            items=list(dict.fromkeys(e[4:] for e in about)),
            tab=tab,
        )
    if unfinished > MAX_PROBLEMS:
        more = unfinished - MAX_PROBLEMS
        out.add("block", "ROW_NOT_FINISHED", f"And {more} more row(s) not finished.", tab="takeoff")
    if unverified:
        out.add(
            "check",
            "NOT_VERIFIED",
            f"{unverified} of {lines} line(s) are not verified by a reviewer.",
            tab="takeoff",
        )
    if lapsed:
        out.add(
            "check",
            "VERIFICATIONS_LAPSED",
            f"{lapsed} earlier verification(s) no longer hold: those lines changed since they "
            "were checked, or have a note that was not there then.",
            tab="takeoff",
        )
    out.checked.append(
        f"The takeoff: {lines} line(s) of {len(result.items)} BOQ item(s), their statuses and "
        f"verifications, and the takeoff's own checks ({len(result.issues)} issue(s))."
    )


def _notes_of(lines: list[Any]) -> list[str]:
    """The different reasons the lines give, a few."""
    seen: dict[str, None] = {}
    for ln in lines:
        for note in ln.notes:
            seen.setdefault(note, None)
    return list(seen)[:4]


def _sources(lines: list[Any]) -> list[str]:
    return list(dict.fromkeys(s for ln in lines for s in ln.sources))[:50]


# -- the drawings --------------------------------------------------------------------------------


def _named(ids: list[str]) -> str:
    shown = ", ".join(ids[:NAMED])
    return shown + (f" and {len(ids) - NAMED} more" if len(ids) > NAMED else "")


def _has_content(ex: DrawingExtraction) -> bool:
    if ex.kind == "structural":
        s = ex.structure
        members = bool(s and (s.footings or s.columns or s.beams or s.slabs))
        return members or bool(ex.structural_schedules)
    g = ex.geometry
    return bool((g and (g.spaces or g.openings)) or ex.rooms or ex.tags or ex.schedule_rows)


def _issue_fixes(out: Checked, model: dict[str, Any]) -> None:
    """The fixes of the takeoff's issues: the rule set to confirm, a door sill's finish."""
    floors: list[str] = []
    for item in model.get("boq_items") or []:
        for part in (item, *(item.get("also") or [])):
            if part.get("calculator") == "flooring" and part.get("finish"):
                floors.append(str(part["finish"]))
    floors = list(dict.fromkeys(floors))
    for f in out.findings:
        if f.code == "RULESET_UNCONFIRMED":
            f.fixes = [Fix(action="open_ruleset", label="Open the rule set to confirm it")]
        elif f.code == "SILL_NOT_MEASURED" and len(f.targets) == 1:
            f.fixes = [
                Fix(action="set_sill_finish", label=f"Set its sill finish: {finish}", value=finish)
                for finish in floors[:MAX_SILL_FINISHES]
            ]


def _level_named(model: dict[str, Any], text: str | None) -> str | None:
    """The one level whose id or name is ``text`` (a title block's level), ignoring case."""
    if not text:
        return None
    said = " ".join(text.split()).casefold()
    found = [
        str(lv["id"])
        for lv in model.get("levels") or []
        if lv.get("id")
        and said
        in {str(lv["id"]).casefold(), " ".join(str(lv.get("name") or "").split()).casefold()}
    ]
    return found[0] if len(found) == 1 else None


def _drawings_gone(out: Checked, store: Store, pid: str, model: dict[str, Any]) -> None:
    """Entries read from a drawing the project does not have: deleted since, or not recorded
    (deleted before that was kept, or a model file drafted elsewhere). They are measured as
    before, but nothing shows where they come from."""
    ids, deleted = entity_ids(model), store.deleted_drawings(pid)
    known = {*deleted, *(d["id"] for d in store.meta(pid)["drawings"])}
    read_from = {
        entity: at["drawing"]
        for entity, at in store.evidence(pid).items()
        if isinstance(at, dict) and at.get("drawing") in known
    }
    gone: dict[str, list[str]] = {}
    for entity, did in read_from.items():
        if entity in ids and did in deleted:
            gone.setdefault(did, []).append(entity)
    unknown = [
        str(e["id"])
        for key in PLACED_KEYS
        for e in model.get(key) or []
        if isinstance(e, dict)
        and e.get("id")
        and e.get("provenance") in DRAWING_PROVENANCE
        and str(e["id"]) not in read_from
    ]
    after = "They are measured as before, but nothing shows their place"
    for did, entries in gone.items():
        name = f"{deleted[did]['title']}, deleted on {deleted[did]['at']}"
        out.add(
            "check",
            "DRAWING_DELETED",
            f"Entries read from {name}: {shares(model, set(entries))}. {after} and they cannot "
            "be checked against it.",
            reasons=[
                "Upload the drawing again and apply it (it replaces them, after asking), or set "
                "this aside if they were checked."
            ],
            targets=entries[:50],
            basis=[did, *sorted(entries)],
            tab="drawings",
        )
    if unknown:
        out.add(
            "check",
            "DRAWING_NOT_RECORDED",
            f"Entries read from a drawing, but not from one of this project's: "
            f"{shares(model, set(unknown))}. {after}.",
            reasons=[
                "The drawing was deleted before BuildMetric kept which one it was, or the model "
                "was drafted outside this project. Upload it and apply it, or set this aside if "
                "they were checked."
            ],
            targets=unknown[:50],
            basis=sorted(unknown),
            tab="drawings",
        )


def _repeated_floors(out: Checked, store: Store, pid: str, model: dict[str, Any]) -> None:
    """Floors changed since they were repeated on other levels, where the copies are not alike. What
    a drawing gave both is the drawing's to say (``DRAWING_CHANGED_SINCE_APPLIED``)."""
    levels = [lv for lv in rows(model, "levels") if lv.get("repeats")]
    if not levels:
        return
    owner = owners(store, pid)
    drawn: dict[str, set[str]] = {}
    for entry in store.meta(pid)["drawings"]:
        given = {e for e, did in owner.items() if did == entry["id"]}
        for a in applications(entry, model, owner):
            drawn.setdefault(a["level"], set()).update(given)
    names = {str(r.get("id")): r.get("name") for r in rows(model, "rooms")}

    def named(entries: list[tuple[str, str]]) -> str:
        known = [names.get(e) if key == "rooms" else None for key, e in entries]
        return _named([f"{n} ({e})" if n else e for n, (_, e) in zip(known, entries, strict=True)])

    for floor in changed_since(model, drawn):
        if floor.gone:
            out.not_checked.append(
                f"{floor.target} was repeated from {floor.level}, which is not in the model now: "
                "whether they are still alike is not compared."
            )
            continue
        said = [
            f"{named(entries)} {what}"
            for entries, what in (
                (floor.changed, "changed"),
                (floor.removed, f"{'is' if len(floor.removed) == 1 else 'are'} not on it now"),
                (floor.added, "added"),
            )
            if entries
        ]
        if floor.heights:
            said.append("its heights changed")
        if floor.lines:
            what = f"item{'' if len(floor.lines) == 1 else 's'} {_named(floor.lines)}"
            said.append(f"the lines typed for {what} changed")
        out.add(
            "check",
            "FLOOR_CHANGED_SINCE_REPEATED",
            f"{floor.level} was changed since {floor.target} was repeated from it: "
            f"{'; '.join(said)}.",
            reasons=[
                f"{floor.target} has entries of its own and stays as it is. Make the same change "
                f"there, or repeat {floor.level} on it again (Levels & heights tab), which "
                f"replaces what is on it. Set this aside if {floor.target} is to differ."
            ],
            targets=floor.copies[:50],
            basis=[floor.target, floor.level, *sorted(floor.marks), *map(str, floor.removed)],
            tab="levels",
        )
    out.checked.append(
        f"Floors repeated on other levels ({len(levels)}): what was changed on the floor since."
    )


def _drawings(out: Checked, store: Store, pid: str, model: dict[str, Any]) -> None:
    drawings = store.meta(pid)["drawings"]
    if not drawings:
        out.not_checked.append("The drawings: none is uploaded.")
        return
    unknown: list[str] = []
    owner = owners(store, pid)
    levels = {lv.get("id") for lv in model.get("levels") or [] if isinstance(lv, dict)}
    for entry in drawings:
        title = _title(entry)
        did = entry["id"]
        if "page" not in entry:
            out.add("check", "DRAWING_NOT_READ", f"{title} could not be read.", drawing=did)
            out.not_checked.append(f"{title}: it could not be read.")
            continue
        try:
            ex = store.extraction(pid, did)
        except (NotFound, ValueError):
            out.not_checked.append(f"{title}: its reading is missing.")
            continue
        mark = ex.fingerprint()
        out.readings[did] = mark
        xrefs = (entry.get("dxf") or {}).get("xrefs") or []
        if xrefs:
            out.add(
                "check",
                "DXF_XREFS_NOT_BOUND",
                f"{len(xrefs)} external references not bound: bind them in CAD and export again "
                f"({title}: {_named(xrefs)}).",
                reasons=[
                    "An external reference that is not bound holds nothing in the DXF: what it "
                    "shows (often the walls, or a title block) was not drawn or read."
                ],
                drawing=did,
                page=entry.get("page", 0),
                tab="drawings",
            )
        left_out = not_drawn((entry.get("dxf") or {}).get("skipped") or {})
        if left_out:
            kinds = ", ".join(f"{n} {kind}" for kind, n in sorted(left_out.items()))
            out.add(
                "check",
                "DXF_NOT_DRAWN",
                f"{title} holds what is not drawn or read: {kinds}.",
                reasons=[
                    "Walls, tags or notes drawn this way are missing from the reading. In CAD, "
                    "explode them to lines and text and export again; trace an attached picture "
                    "as a scan."
                ],
                drawing=did,
                page=entry.get("page", 0),
                tab="drawings",
            )
        if ex.scale.doubt:
            out.add(
                "check",
                "SCALE_UNITS_DOUBT",
                f"{title}: {ex.scale.doubt}",
                drawing=did,
                page=entry.get("page", 0),
                tab="drawings",
            )
        if ex.kind == "elevation":
            out.not_checked.append(
                f"{title}: an elevation, applied through its proposals (Drawings tab)."
            )
            continue
        where = {"drawing": did, "page": entry.get("page", 0)}
        _rows_not_read(out, ex, title, where)
        applied = applications(entry, model, owner)
        # Applied there, but nothing of what it gave that level is left (undone, or taken out).
        gone = [
            a["level"]
            for a in applied
            if not a["left"] and (a.get("entries") or a["level"] not in levels)
        ]
        if not applied:
            if _has_content(ex):
                level = _level_named(model, entry.get("suggested_level"))
                once = ex.kind != "structural"  # a framing plan's columns level is a choice
                out.add(
                    "check",
                    "DRAWING_NOT_APPLIED",
                    f"{title} is not applied to a level: what it shows is not in the model.",
                    tab="drawings",
                    fixes=[Fix(action="apply_drawing", label=f"Apply to {level}", value=level)]
                    if level and once
                    else [],
                    **where,
                )
            continue
        if len(gone) == len(applied):
            out.add(
                "check",
                "DRAWING_NOT_APPLIED",
                f"{title} was applied to {_named(gone)}, but none of what it gave is in the model "
                "now.",
                reasons=[
                    "It was undone, taken out by hand, or its level was. Apply it again if it "
                    "should be measured."
                ],
                tab="drawings",
                **where,
            )
            continue
        if gone:
            out.not_checked.append(
                f"{title} was applied to {_named(gone)} too, but none of what it gave is there "
                "now: not compared."
            )
        since = [a for a in applied if a["level"] not in gone]
        # What an older project did not record is no later than the reading applied last.
        read = {a["level"]: a.get("reading") or a.get("no_later_than") for a in since}
        for a in since:
            level = a["level"]
            if read[level] in (None, mark):
                continue
            again = (
                f"it has revision {entry.get('revision', 1)} now"
                if a.get("revision", 1) != entry.get("revision", 1)
                else "edits, accepted names or schedule rows, or a newer reader"
            )
            # A structural drawing is applied again as it was only if that was recorded.
            same = ex.kind != "structural" or "bars" in a
            repeated = a.get("repeated_from")
            then = (
                f"{level} was repeated from {repeated}"
                if repeated
                else f"it was applied to {level}"
            )
            out.add(
                "check",
                "DRAWING_CHANGED_SINCE_APPLIED",
                f"{title} was read again since {then} ({again}): "
                "apply it again to bring that into the model.",
                tab="drawings",
                basis=[level, read[level], mark],
                fixes=[Fix(action="apply_drawing", label=f"Apply again to {level}", value=level)]
                if same
                else [],
                **where,
            )
        not_known = [
            a["level"] for a in since if not a.get("reading") and read[a["level"]] in (None, mark)
        ]
        if not_known:
            unknown.append(f"{title} on {', '.join(not_known)}")
        if ex.kind == "structural":
            _members(out, ex, title, where)
        else:
            _schedule_sizes(out, ex, title, where, model)
            _plan(out, ex, title, where)
        if ex.is_raster and not (ex.geometry and (ex.geometry.spaces or ex.geometry.openings)):
            out.not_checked.append(f"{title}: a scan with nothing traced on it.")
    if unknown:
        out.not_checked.append(
            "Whether these changed since they were applied (applied before BuildMetric kept a "
            f"record; apply them again to check): {_named(unknown)}."
        )
    out.checked.append(
        f"The drawings ({len(drawings)}): applied or not, read again since on each level, schedule "
        "sizes against the model's opening types, names, tags and marks left open, room labels "
        "outside every space, openings read twice, and the scale against printed room sizes."
    )


def _rows_not_read(out: Checked, ex: DrawingExtraction, title: str, where: dict[str, Any]) -> None:
    """Schedule rows whose tags or marks could not be told ("C1-4"): what they are for has no
    size from the drawing, or that of no row."""
    schedules = [*ex.schedules, *(ex.structural_schedules if ex.kind == "structural" else [])]
    for schedule in schedules:
        if schedule.unread:
            rows = _named([f"'{text}'" for text in schedule.unread])
            out.add(
                "check",
                "SCHEDULE_ROWS_NOT_READ",
                f"{len(schedule.unread)} row(s) of {schedule.heading} on {title} were not read: "
                f"{rows}.",
                reasons=[
                    "Which types or members these rows are for could not be told for sure. Enter "
                    "their sizes by hand."
                ],
                boxes=[schedule.bbox],
                basis=schedule.unread,
                tab="drawings",
                **where,
            )


#: What a door and window schedule says of a type, and the model's opening type holds.
SCHEDULE_FIELDS = ("kind", "width_mm", "height_mm", "sill_mm")


def schedule_row(entry: dict[str, Any], rows: list[ScheduleRow]) -> ScheduleRow | None:
    """The schedule row that says another size (kind, sill) than the model's opening type; None
    when a row says the same, or none is of this type. What a row leaves empty says nothing."""
    of_type = [r for r in rows if r.tag == entry.get("tag")]
    if not of_type or any(not _differs(entry, r) for r in of_type):
        return None
    return of_type[0]


def _differs(entry: dict[str, Any], row: ScheduleRow) -> list[str]:
    return [f for f in SCHEDULE_FIELDS if getattr(row, f) not in (None, entry.get(f))]


def size_words(said: dict[str, Any], also: list[str]) -> str:
    """An opening type's size as a person reads it; its kind and sill when ``also`` names them."""
    words = [f"{said.get('width_mm') or '?'} x {said.get('height_mm') or '?'} mm"]
    if "kind" in also:
        words.append(str(said.get("kind") or "no kind"))
    if "sill_mm" in also:
        words.append(f"sill {said['sill_mm']}" if said.get("sill_mm") is not None else "no sill")
    return ", ".join(words)


def _schedule_sizes(
    out: Checked, ex: DrawingExtraction, title: str, where: dict[str, Any], model: dict[str, Any]
) -> None:
    """Opening types whose size is not what the schedule of an applied drawing says: applying
    keeps the model's (it may be measured on site), so a person has to be told."""
    for entry in model.get("opening_types") or []:
        row = schedule_row(entry, ex.schedule_rows) if isinstance(entry, dict) else None
        if row is None:
            continue
        said, differs = row.model_dump(mode="json"), _differs(entry, row)
        size = size_words(said, differs)
        out.add(
            "check",
            "SCHEDULE_SIZE_DIFFERS",
            f"{row.tag}: the schedule on {title} says {size}; the model has "
            f"{size_words(entry, differs)}.",
            reasons=[
                "Its openings are measured and deducted at the model's size: applying a drawing "
                "never changes it. Use the schedule's if the drawing is right; set this aside if "
                "the model is (a size measured on site, say)."
            ],
            targets=[row.tag],
            boxes=[row.bbox],
            tab="openings",
            basis=[
                row.tag,
                [said[f] for f in SCHEDULE_FIELDS],
                [entry.get(f) for f in SCHEDULE_FIELDS],
            ],
            fixes=[
                Fix(
                    action="take_schedule_size",
                    label=f"Use the schedule's size: {size}",
                    value=row.tag,
                )
            ],
            **where,
        )


def _plan(out: Checked, ex: DrawingExtraction, title: str, where: dict[str, Any]) -> None:
    g = ex.geometry
    if g is None:
        if ex.rooms or ex.tags:
            out.not_checked.append(f"{title}: no walls were read, so its spaces are not known.")
        return
    unnamed = [s for s in g.spaces if s.kind == "room" and not s.name]
    if unnamed:
        out.add(
            "check",
            "SPACES_UNNAMED",
            f"{len(unnamed)} space(s) on {title} have no name: {_named([s.id for s in unnamed])}.",
            reasons=[
                "A room without a name is measured as UNNAMED: its finishes are chosen by hand. "
                "Name it on the drawing, or mark it not a room."
            ],
            boxes=[s.bbox for s in unnamed],
            targets=[s.id for s in unnamed],
            **where,
        )
    twice = reading.duplicates(g.openings)
    untagged = [o for o in g.openings if not o.tag and o.id not in twice]
    if untagged:
        out.add(
            "check",
            "OPENINGS_UNTAGGED",
            f"{len(untagged)} opening(s) on {title} have no door/window tag: "
            f"{_named([o.id for o in untagged])}.",
            reasons=["Without a type its size is unknown, and no deduction is made for it."],
            boxes=[o.bbox for o in untagged],
            targets=[o.id for o in untagged],
            **where,
        )
    if twice:
        pairs = sorted({tuple(sorted((a, b))) for a, b in twice.items()})
        out.add(
            "check",
            "OPENINGS_READ_TWICE",
            f"{len(pairs)} opening(s) on {title} were read twice at one place: "
            f"{_named([f'{a} and {b}' for a, b in pairs])}.",
            reasons=["Remove one of each pair on the drawing if it is one opening."],
            boxes=[o.bbox for o in g.openings if o.id in twice],
            targets=sorted(twice),
            **where,
        )
    placed = {i for s in g.spaces for i in s.labels}
    loose = [label for i, label in enumerate(ex.rooms) if i not in placed]
    if loose:
        names = [label.name or label.text for label in loose]
        out.add(
            "check",
            "LABELS_OUTSIDE_SPACES",
            f"{len(loose)} room label(s) on {title} stand in no closed space: {_named(names)}.",
            reasons=[
                "A room the reader did not close: draw its missing side (boundary line) or the "
                "room on the drawing. Until then it is measured from the label alone."
            ],
            boxes=[label.bbox for label in loose],
            **where,
        )
    sizes = [
        ((ex.rooms[s.label].length_mm, ex.rooms[s.label].breadth_mm), s)
        for s in g.spaces
        if s.label is not None and s.label < len(ex.rooms)
    ]
    doubt = reading.scale_doubt(sizes, ex.scale.ratio)
    if doubt:
        out.add("check", "SCALE_DOUBT", f"{title}: {doubt}", tab="drawings", **where)


def _members(out: Checked, ex: DrawingExtraction, title: str, where: dict[str, Any]) -> None:
    s = ex.structure
    if s is None:
        return
    for key, word in _MEMBERS.items():
        unmarked = [m for m in getattr(s, key) if not m.tag]
        if unmarked:
            out.add(
                "check",
                "MEMBERS_UNMARKED",
                f"{len(unmarked)} {word}(s) on {title} have no mark: "
                f"{_named([m.id for m in unmarked])}.",
                reasons=[f"A {word} without a mark gets no type, size or bars from a schedule."],
                boxes=[m.bbox for m in unmarked],
                targets=[m.id for m in unmarked],
                **where,
            )


# -- one place read from two drawings ------------------------------------------------------------


def _drawn_twice(out: Checked, store: Store, pid: str, model: dict[str, Any]) -> None:
    """Entries of one level read from two drawings at the same place of the building: a new issue
    applied as a drawing of its own is added beside the old one, and both are measured. Two wings
    of a floor stand at different places. Nothing is changed."""
    entries = {e["id"]: e for e in store.meta(pid)["drawings"]}
    evidence, owner = store.evidence(pid), owners(store, pid)
    on: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for key in _PLACED:
        for e in model.get(key) or []:
            if isinstance(e, dict) and str(e.get("id")) in owner:
                on[(key, str(e.get("level")))][owner[str(e["id"])]].append(e)
    readings: dict[str, DrawingExtraction | None] = {}

    def reading_of(did: str) -> DrawingExtraction | None:
        if did not in readings:
            try:
                readings[did] = store.extraction(pid, did)
            except (NotFound, ValueError):
                readings[did] = None
        return readings[did]

    pairs, apart = 0, set()
    for (key, level), by_drawing in on.items():
        for a, b in itertools.combinations([d for d in entries if d in by_drawing], 2):
            over = _set_over(a, b, entries, reading_of)
            both = f"both {_title(entries[a])} and {_title(entries[b])}"
            if over is not None:
                pairs += 1
                hits, boxes = _same_place(by_drawing[a], by_drawing[b], evidence, over)
                said = f"are drawn on {both}, so they are measured twice"
            else:
                hits, boxes = _alike(by_drawing[a], by_drawing[b], evidence, _PLACED[key][1])
                said = f"are written alike on {both}: are they measured twice?"
                if not hits:
                    apart.add((a, b))
            if not hits:
                continue
            ids = [new for new, _ in hits]
            out.add(
                "check",
                "DRAWN_ON_TWO_DRAWINGS",
                f"{len(ids)} {_PLACED[key][0]} entr{'y' if len(ids) == 1 else 'ies'} on {level} "
                f"{said} ({_named(ids)}).",
                reasons=[
                    f"If {_title(entries[b])} is a new issue of the other drawing, go back to the "
                    "version before it was applied (Undo last change, or the History tab) and "
                    "upload it on that drawing as a revision: applying it then replaces the old "
                    "entries. If both are right (two parts of the floor that look alike), set "
                    "this aside."
                ],
                drawing=b,
                page=entries[b].get("page", 0),
                boxes=boxes,
                targets=[*ids, *dict.fromkeys(old for _, old in hits)],
                basis=[key, level, a, b, sorted(hits)],
            )
    for a, b in sorted(apart):
        out.not_checked.append(
            f"Whether {_title(entries[a])} and {_title(entries[b])}, applied to one level, show "
            "the same place twice: they could not be set over one another by their grid lines."
        )
    if pairs:
        out.checked.append(
            "Drawings applied to the same level, set over one another: the same place read twice."
        )


def _same_place(
    first: list[dict[str, Any]],
    second: list[dict[str, Any]],
    evidence: dict[str, Any],
    over: tuple[float, float, float, float],
) -> tuple[list[tuple[str, str]], list[Box]]:
    """The entries of the second drawing at the place of an entry of the first, and their boxes."""
    ka, kb, dx, dy = over
    hits: list[tuple[str, str]] = []
    boxes: list[Box] = []
    for new in second:
        found = None
        for box in evidence[new["id"]].get("boxes") or []:
            x0, y0, x1, y1 = (v * kb + d for v, d in zip(box, (dx, dy, dx, dy), strict=True))
            for old in first:
                for other in evidence[old["id"]].get("boxes") or []:
                    u0, v0, u1, v1 = (v * ka for v in other)
                    both = max(0.0, min(x1, u1) - max(x0, u0)) * max(0.0, min(y1, v1) - max(y0, v0))
                    either = (x1 - x0) * (y1 - y0) + (u1 - u0) * (v1 - v0) - both
                    if either > 0 and both / either >= SAME_PLACE_MIN:
                        found = found or old["id"]
                        if tuple(box) not in boxes:
                            boxes.append(tuple(box))
        if found:
            hits.append((new["id"], found))
    return hits, boxes


def _alike(
    first: list[dict[str, Any]],
    second: list[dict[str, Any]],
    evidence: dict[str, Any],
    fields: tuple[str, ...],
) -> tuple[list[tuple[str, str]], list[Box]]:
    """The entries of the second drawing written like one of the first (a room of the same name
    and size, a footing type as many times), when they are a large part of the smaller drawing."""

    def said(e: dict[str, Any]) -> tuple[Any, ...]:
        return tuple(e.get(f) for f in fields)

    known = {said(e): e["id"] for e in first if e.get(fields[0])}
    same = [e for e in second if said(e) in known]
    if len(same) < SAME_ENTRIES_MIN * min(len(first), len(second)):
        return [], []
    boxes = [tuple(b) for e in same for b in evidence[e["id"]].get("boxes") or []]
    return [(e["id"], known[said(e)]) for e in same], boxes


# -- walls against columns -----------------------------------------------------------------------


def _wall_columns(out: Checked, store: Store, pid: str, model: dict[str, Any]) -> None:
    """Walls (brickwork) that run through a column on the same level, from where each was read:
    the wall's brickwork and the column's concrete would both measure the overlap. A finding
    proposes the deduction line; nothing is added to the model or the takeoff."""
    walls = [w for w in model.get("walls") or [] if isinstance(w, dict) and w.get("id")]
    columns = [c for c in model.get("columns") or [] if isinstance(c, dict) and c.get("id")]
    if not walls or not columns:
        return
    evidence = store.evidence(pid)
    entries = {e["id"]: e for e in store.meta(pid)["drawings"]}
    readings: dict[str, DrawingExtraction | None] = {}

    def reading(did: str) -> DrawingExtraction | None:
        if did not in readings:
            try:
                readings[did] = store.extraction(pid, did) if did in entries else None
            except (NotFound, ValueError):
                readings[did] = None
        return readings[did]

    def placed(entry: dict[str, Any]) -> tuple[str, list[Box]] | None:
        ev = evidence.get(str(entry["id"])) or {}
        boxes = [tuple(b) for b in ev.get("boxes") or [] if len(b) == 4]
        return (ev["drawing"], boxes) if ev.get("drawing") in entries and boxes else None

    heights = {
        lv.get("id"): lv.get("brick_height_mm")
        for lv in model.get("levels") or []
        if isinstance(lv, dict)
    }
    bricks = [
        item.get("code")
        for item in model.get("boq_items") or []
        if isinstance(item, dict)
        and "brickwork"
        in {item.get("calculator"), *(p.get("calculator") for p in item.get("also") or [])}
    ]
    unplaced = 0
    apart: set[tuple[str, str]] = set()
    pairs = 0
    for col in columns:
        at = placed(col)
        if at is None:
            unplaced += 1
            continue
        col_did, col_boxes = at
        for wall in (w for w in walls if w.get("level") == col.get("level")):
            on = placed(wall)
            if on is None:
                continue
            wall_did, wall_boxes = on
            over = _set_over(wall_did, col_did, entries, reading)
            if over is None:
                apart.add((wall_did, col_did))
                continue
            pairs += 1
            ka, kb, dx, dy = over
            hits = []
            for wb in wall_boxes:
                wx0, wy0, wx1, wy1 = (v * ka for v in wb)
                along_x = (wx1 - wx0) >= (wy1 - wy0)
                for cb in col_boxes:
                    cx0, cy0, cx1, cy1 = (
                        cb[0] * kb + dx,
                        cb[1] * kb + dy,
                        cb[2] * kb + dx,
                        cb[3] * kb + dy,
                    )
                    ix = min(wx1, cx1) - max(wx0, cx0)
                    iy = min(wy1, cy1) - max(wy0, cy0)
                    along, across = (ix, iy) if along_x else (iy, ix)
                    if along >= OVERLAP_MIN_MM and across >= OVERLAP_MIN_MM:
                        box = (max(wx0, cx0), max(wy0, cy0), min(wx1, cx1), min(wy1, cy1))
                        hits.append((round(along), tuple(round(v / ka, 2) for v in box)))
            if hits:
                _overlap_finding(out, wall, col, wall_did, entries, hits, heights, bricks)
    if unplaced:
        out.not_checked.append(
            f"Walls against columns: {unplaced} column entr(ies) have no place on a drawing "
            "(typed by hand, or read before BuildMetric kept their place)."
        )
    for wall_did, col_did in sorted(apart):
        out.not_checked.append(
            f"Walls on {_title(entries[wall_did])} against columns on "
            f"{_title(entries[col_did])}: the two drawings could not be set over one another "
            f"(at least {GRID_MIN_COMMON} grid lines of each direction named on both, agreeing "
            f"within {GRID_AGREE_MM} mm, are needed; a plan read turned has no grid)."
        )
    if pairs:
        out.checked.append(
            "Walls against columns on the same level, set over one another by the drawing "
            "they share or by their grid lines: brickwork running through a column."
        )


def _set_over(
    wall_did: str, col_did: str, entries: dict[str, dict[str, Any]], reading
) -> tuple[float, float, float, float] | None:
    """How to set the columns' drawing over the walls': (mm per point of the walls' drawing,
    of the columns', and the mm to add to the columns' x and y). The same page of one file is
    the same place; two drawings are set over one another by the grid lines both name."""
    ra, rb = reading(wall_did), reading(col_did)
    if ra is None or rb is None or not ra.scale.mm_per_pt or not rb.scale.mm_per_pt:
        return None
    ka, kb = ra.scale.mm_per_pt, rb.scale.mm_per_pt
    if ra.geometry is not None and ra.geometry.turn_deg is not None:
        return None  # its boxes are boxes round turned walls: too loose to compare
    ea, eb = entries[wall_did], entries[col_did]
    if (ea.get("file", wall_did), ea.get("page", 0)) == (
        eb.get("file", col_did),
        eb.get("page", 0),
    ):
        return (ka, ka, 0.0, 0.0)
    shifts = []
    for horizontal in (False, True):  # vertical lines give x, horizontal ones y
        a = {g.label: g.at_pt * ka for g in _grid_of(ra) if g.horizontal == horizontal}
        b = {g.label: g.at_pt * kb for g in _grid_of(rb) if g.horizontal == horizontal}
        gaps = sorted(a[label] - b[label] for label in set(a) & set(b))
        if len(gaps) < GRID_MIN_COMMON or gaps[-1] - gaps[0] > GRID_AGREE_MM:
            return None
        shifts.append(gaps[len(gaps) // 2])
    return (ka, kb, shifts[0], shifts[1])


def _grid_of(ex: DrawingExtraction) -> list[Any]:
    if ex.geometry is not None:
        return ex.geometry.grid
    return ex.structure.grid if ex.structure is not None else []


def _overlap_finding(
    out: Checked,
    wall: dict[str, Any],
    col: dict[str, Any],
    wall_did: str,
    entries: dict[str, dict[str, Any]],
    hits: list[tuple[int, Box]],
    heights: dict[Any, Any],
    bricks: list[Any],
) -> None:
    level = wall.get("level")
    height = wall.get("height_mm") or heights.get(level)
    thickness = wall.get("thickness_mm")
    by_length = Counter(along for along, _ in hits)
    lines = [
        f"Nos -{n} x L {along} x B {thickness or '(the wall thickness)'} x "
        f"H {height or '(the wall height)'}"
        for along, n in sorted(by_length.items())
    ]
    where = (
        f"the brickwork item(s) {_named([str(c) for c in bricks])}"
        if bricks
        else "the brickwork item (no BOQ item measures brickwork yet)"
    )
    out.add(
        "check",
        "WALL_COLUMN_OVERLAP",
        f"Wall {wall['id']} on {level} runs through {len(hits)} column(s) of {col['id']} "
        f"({col.get('type')}) on {_title(entries[wall_did])}: "
        f"{', '.join(str(a) for a, _ in hits)} mm along the wall.",
        reasons=[
            "The wall's brickwork is measured through the column, and the column's concrete "
            "too, unless the wall's length already stops at its face. Whether and how to deduct "
            "is for the rule set and a person; nothing was changed.",
            f"Proposed deduction line(s) for {where}, level {level}: {'; '.join(lines)} "
            "(dimensions in mm, read from the drawings), with a review note so its lines stay "
            "NEEDS_REVIEW until checked.",
        ],
        drawing=wall_did,
        page=entries[wall_did].get("page", 0),
        boxes=[box for _, box in hits],
        targets=[str(wall["id"]), str(col["id"])],
        items=[str(c) for c in bricks],
        basis=[wall.get("id"), col.get("id"), hits, thickness, height],
    )


# -- values like a slip of the keyboard ----------------------------------------------------------


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _plausible(out: Checked, model: dict[str, Any]) -> None:
    odd = 0
    for key, fields in PLAUSIBLE_MM.items():
        for e in model.get(key) or []:
            if not isinstance(e, dict):
                continue
            name = str(e.get("tag") if key == "opening_types" else e.get("id"))
            for field_name, (low, high) in fields.items():
                value = _number(e.get(field_name))
                if value is None or low <= value <= high:
                    continue
                odd += 1
                words = field_name.removesuffix("_mm").replace("_", " ")
                out.add(
                    "check",
                    "VALUE_UNLIKELY",
                    f"{_ENTRY[key]} {name}: {words} {value} mm is unlikely ({low}-{high} mm is "
                    "usual): a slip of the keyboard?",
                    targets=[name],
                    tab=None if key != "levels" else "levels",
                )
    levels = {str(lv.get("id")): lv for lv in model.get("levels") or [] if isinstance(lv, dict)}
    for room in model.get("rooms") or []:
        if not isinstance(room, dict):
            continue
        rid = str(room.get("id"))
        dado = _number(room.get("dado_height_mm"))
        skirting = _number(room.get("skirting_height_mm"))
        plaster = _number(room.get("plaster_height_mm")) or _number(
            (levels.get(str(room.get("level"))) or {}).get("plaster_height_mm")
        )
        if dado and plaster and dado >= plaster:
            out.add(
                "check",
                "VALUE_UNLIKELY",
                f"Room {rid}: its dado height {dado} mm is not below its plaster height "
                f"{plaster} mm.",
                targets=[rid],
            )
        if dado and skirting and skirting >= dado:
            out.add(
                "check",
                "VALUE_UNLIKELY",
                f"Room {rid}: its skirting height {skirting} mm is not below its dado height "
                f"{dado} mm.",
                targets=[rid],
            )
    types = {str(t.get("tag")): t for t in model.get("opening_types") or [] if isinstance(t, dict)}
    tall: dict[tuple[str, str], int] = {}
    for opening in model.get("openings") or []:
        if not isinstance(opening, dict):
            continue
        kind = types.get(str(opening.get("type")))
        level = levels.get(str(opening.get("level")))
        if kind is None or level is None:
            continue
        top = (_number(kind.get("sill_mm")) or 0) + (_number(kind.get("height_mm")) or 0)
        plaster = _number(level.get("plaster_height_mm"))
        if plaster and top > plaster:
            tall[(str(kind["tag"]), str(level["id"]))] = top
    for (tag, level_id), top in sorted(tall.items()):
        out.add(
            "check",
            "VALUE_UNLIKELY",
            f"Type {tag} reaches {top} mm above the floor, higher than the plaster height of "
            f"level {level_id} ({levels[level_id]['plaster_height_mm']} mm), where it is used.",
            targets=[tag],
        )
    out.checked.append(
        "Heights, thicknesses and sizes that look like a slip of the keyboard (dado above the "
        "plaster, skirting above the dado, a door or window above the ceiling)."
    )


# -- the BOQ's own words -------------------------------------------------------------------------


def _boq_words(out: Checked, model: dict[str, Any]) -> None:
    items = [i for i in model.get("boq_items") or [] if isinstance(i, dict)]
    if not items:
        out.not_checked.append("The BOQ: no items yet.")
        return
    by_code = {str(i.get("code")): i for i in items}
    walls = sorted(
        {t for w in rows(model, "walls") if isinstance(t := w.get("thickness_mm"), int) and t > 0}
    )
    for item in items:
        code = str(item.get("code"))
        description = str(item.get("description") or "")
        calculator = item.get("calculator")
        unit = item.get("unit")
        if unmapped(item) or not description:
            continue  # not measured yet: the takeoff says so
        measured = _measured_by(item, by_code)
        # A combined item names several members: one of them measured is enough.
        named = reading.calculators_by_words(description, unit)
        said = named[0] if named and not measured & set(named) else None
        if said:
            out.add(
                "check",
                "ITEM_WORDS_POINT_ELSEWHERE",
                f"Item {code}: its description points to {said}, and it is measured by "
                f"{calculator}.",
                reasons=["Found by BuildMetric's own check of the description's words."],
                items=[code],
                basis=[description, calculator, said],
                fixes=[]
                if said in NEEDS_MORE
                else [Fix(action="switch_calculator", label=f"Measure by {said}", value=said)],
            )
        low, high = reading.HALF_BRICK_MM
        thick = [t for t in walls if not low <= t <= high]
        whole = calculator == "brickwork" and not item.get("thickness_mm")
        if whole and thick and reading.half_brick(description):
            out.add(
                "check",
                "HALF_BRICK_ALL_WALLS",
                f"Item {code}: its description says half brick, and it measures walls of every "
                f"thickness ({', '.join(str(t) for t in walls)} mm).",
                reasons=["Choose its wall thickness on the BOQ tab."],
                items=[code],
                basis=[description, walls],
                tab="boq",
            )
        stated = _per_unit(description)
        if stated and stated != normal_unit(unit):
            out.add(
                "check",
                "ITEM_UNIT_WORDS_DIFFER",
                f"Item {code}: its description says per {stated}, and its unit is {unit}.",
                items=[code],
                basis=[description, unit],
            )
    out.checked.append(
        f"The BOQ items' own words ({len(items)} item(s)): a description that points to another "
        "calculator, states another unit, or says half brick for walls of every thickness."
    )


def _measured_by(item: dict[str, Any], by_code: dict[str, dict[str, Any]]) -> set[str]:
    """The calculators that measure an item: its own and its parts', and for a same_as item
    those of the item it measures the same as (followed as far as the chain goes)."""
    measured: set[str] = set()
    seen: set[str] = set()
    current: dict[str, Any] | None = item
    while current is not None and str(current.get("code")) not in seen:
        seen.add(str(current.get("code")))
        measured |= {
            current.get("calculator"),
            *(p.get("calculator") for p in current.get("also") or []),
        }
        target = current.get("same_as") if current.get("calculator") == "same_as" else None
        current = by_code.get(str(target)) if target is not None else None
    return {c for c in measured if c}


def _per_unit(description: str) -> str | None:
    for match in _PER.finditer(description):
        parts = match.group(1).split()
        for n in range(len(parts), 0, -1):
            unit = normal_unit(" ".join(parts[:n]))
            if unit:
                return unit
    return None


# -- what the AI proposed, and changes since the baseline ----------------------------------------


def _prepared(out: Checked, store: Store, pid: str) -> None:
    raw = store.ai_run(pid)
    if raw is None:
        return
    run = Run.model_validate(raw)
    decided = store.ai_decisions(pid)
    drawings = {d["id"]: d for d in store.meta(pid)["drawings"]}
    open_ = [
        p
        for p in run.proposals
        if p.key not in decided and stale(p, drawings) is None and p.value is not None
    ]
    conflicts = [p for p in open_ if p.verdict == "conflict"]
    if conflicts:
        out.add(
            "check",
            "AI_CONFLICTS_UNDECIDED",
            f"{len(conflicts)} proposal(s) of the AI marked Conflict are not decided.",
            tab="prepare",
            basis=sorted(p.key for p in conflicts),
        )
    if len(open_) > len(conflicts):
        out.add(
            "info",
            "AI_PROPOSALS_UNDECIDED",
            f"{len(open_) - len(conflicts)} other proposal(s) of the AI are not decided.",
            tab="prepare",
            basis=sorted(p.key for p in open_ if p.verdict != "conflict"),
        )


def _baseline(out: Checked, store: Store, pid: str) -> None:
    if out.result is None:
        return
    frozen = next((b for b in store.list_baselines("project", pid) if "broken" not in b), None)
    if frozen is None:
        out.not_checked.append("Changes since a baseline: none is frozen yet (Changes tab).")
        return
    try:
        baseline = store.baseline("project", pid, frozen["id"])
    except ValueError:
        return
    if baseline.kind != "project":
        return
    changes = compare(baseline, out.result)
    counts = changes.counts
    moved = sum(counts.get(k, 0) for k in ("added", "removed", "changed"))
    lapsed = counts.get("verifications_lapsed", 0)
    name = f"'{changes.baseline_label}' ({changes.baseline_created_at:%Y-%m-%d})"
    if moved or counts.get("items_changed", 0) or lapsed:
        text = (
            f"Since baseline {name}: {counts.get('items_changed', 0)} item(s) changed; lines "
            f"{counts.get('added', 0)} added, {counts.get('removed', 0)} removed, "
            f"{counts.get('changed', 0)} changed."
        )
        if lapsed:
            text += f" {lapsed} line(s) verified then are changed or removed."
        out.add(
            "check" if lapsed else "info",
            "CHANGED_SINCE_BASELINE",
            text,
            tab="changes",
            basis=[frozen["id"], counts],
        )
    out.checked.append(f"Changes since the latest baseline, {name}.")


# -- the view: code findings, the AI's doubts, and what a person set aside -----------------------


def doubt_stale(
    doubt: Doubt, model: dict[str, Any], checked: Checked, drawings: dict[str, Any]
) -> str | None:
    """Why an AI doubt no longer fits the project; None: it does."""
    if doubt.drawing is not None:
        entry = drawings.get(doubt.drawing)
        if entry is None:
            return "its drawing was deleted"
        if int(entry.get("revision", 1)) != (doubt.revision or 1):
            return "the drawing has a new revision since"
    basis = doubt.basis
    if doubt.about == "item":
        item = next(
            (i for i in model.get("boq_items") or [] if str(i.get("code")) == basis.get("item")),
            None,
        )
        if item is None:
            return "the item is no longer on the BOQ tab"
        description = hashlib.sha256(str(item.get("description")).encode()).hexdigest()[:16]
        now = {
            "description": description,
            "unit": item.get("unit"),
            "calculator": item.get("calculator"),
            "finish": item.get("finish"),
            "levels": item.get("levels"),
        }
        if any(basis.get(k) != v for k, v in now.items()):
            return "the item changed since"
        if "quantity" in basis and checked.result is not None:
            total = next(
                (
                    quantity_text(i.total)
                    for i in checked.result.items
                    if str(i.item.code) == basis["item"]
                ),
                None,
            )
            if total != basis["quantity"]:
                return "its quantity changed since"
    elif doubt.about == "note":
        values = {}
        for key in ("levels", "rooms", "slabs"):
            for e in model.get(key) or []:
                if str(e.get("id")) in basis.get("values", {}):
                    values[str(e["id"])] = e
        field_names = {
            "storey_height_mm": "storey_height_mm",
            "skirting_height_mm": "skirting_height_mm",
            "toilet_dado_height_mm": "dado_height_mm",
            "other_dado_height_mm": "dado_height_mm",
            "slab_thickness_mm": "thickness_mm",
        }
        for eid, was in basis.get("values", {}).items():
            e = values.get(eid)
            if e is None:
                return f"{eid} is no longer in the model"
            name = field_names.get(basis.get("field", ""))
            now_value = (
                e.get(name)
                if name
                else e.get("plaster_height_mm")  # the plaster height of a level or a room
            )
            if now_value != was:
                return f"{eid} has another value now"
    elif checked.readings.get(str(doubt.drawing)) != basis.get("reading"):
        return "the drawing was read again since"
    return None


def view(
    store: Store,
    pid: str,
    checked: Checked,
    run: Run | None,
) -> dict[str, Any]:
    """The findings as the app shows them: code's and the AI's, what a person set aside, what
    was checked and what was not."""
    model = store.model(pid)
    drawings = {d["id"]: d for d in store.meta(pid)["drawings"]}
    findings = list(checked.findings)
    gone: list[dict[str, Any]] = []
    for doubt in run.doubts if run else []:
        finding = Finding(
            severity="check",
            source="ai",
            code=f"AI_{doubt.about.upper()}",
            text=doubt.text,
            reasons=doubt.reasons,
            verdict=doubt.verdict,
            drawing=doubt.drawing,
            page=doubt.page,
            boxes=doubt.boxes,
            targets=doubt.targets,
            items=doubt.items,
            basis=doubt.key,
        ).keyed()
        why = doubt_stale(doubt, model, checked, drawings)
        if why is None:
            findings.append(finding)
        else:
            gone.append({**finding.model_dump(mode="json"), "stale": why})
    seen = store.check_seen(pid)
    shown = []
    for f in sorted(findings, key=lambda f: (ORDER[f.severity], f.source != "code")):
        record = seen.get(f.key) if f.severity != "block" else None
        shown.append({**f.model_dump(mode="json"), "seen": record})
    counts = {level: 0 for level in ORDER}
    for f in shown:
        if not f["seen"]:
            counts[f["severity"]] += 1
    counts["seen"] = sum(1 for f in shown if f["seen"])
    sizes = {}
    for f in shown:
        if f["drawing"] and f["boxes"] and f["drawing"] not in sizes:
            try:
                ex = store.extraction(pid, f["drawing"])
            except (NotFound, ValueError):
                continue
            sizes[f["drawing"]] = (ex.width_pt, ex.height_pt)
    return {
        "ready": counts["block"] == 0,
        "counts": counts,
        "findings": shown,
        "no_longer": gone,
        "checked": checked.checked,
        "not_checked": checked.not_checked,
        "pages": sizes,
    }


def readiness(checked: Checked, shown: dict[str, Any]) -> dict[str, Any]:
    """What stands between the project and a workbook to issue, from the check before issue: the
    findings ``view`` shows (the AI's doubts merged, what a person set aside left out), so the
    Export dialog and the next-step guide say what the Check tab says.

    ``ready``: nothing must be fixed, so every line is in its total and a workbook can be
    exported. ``issue_ready``: besides, every line with a quantity is verified by a reviewer, the
    rule set is confirmed and no finding is left to check. A person's "set aside" never hides an
    unverified line or an unconfirmed rule set from it. Only counts are made here."""
    open_ = [f for f in shown["findings"] if not f["seen"]]
    counts: dict[str, int] = {**shown["counts"], "lines": 0, "unverified": 0}
    ruleset: dict[str, str] | None = None
    result = checked.result
    if result is not None:
        for line in result.all_lines():
            counts["lines"] += 1
            counts[line.status.value] = counts.get(line.status.value, 0) + 1
            if line.status != Status.VERIFIED and line.quantity is not None:
                counts["unverified"] += 1
        ruleset = {"ref": result.ruleset.ref, "status": str(result.ruleset.status)}
    warnings = [f["text"] for f in open_ if f["severity"] == "check"]
    issue_ready = bool(
        shown["ready"]
        and counts["lines"]
        and not counts["unverified"]
        and ruleset is not None
        and ruleset["status"] == "CONFIRMED"
        and not warnings
    )
    return {
        "ready": shown["ready"],
        "issue_ready": issue_ready,
        "blocking": [f["text"] for f in open_ if f["severity"] == "block"],
        "warnings": warnings,
        "counts": counts,
        "ruleset": ruleset,
    }


__all__ = ["Checked", "Finding", "readiness", "run_checks", "view"]
