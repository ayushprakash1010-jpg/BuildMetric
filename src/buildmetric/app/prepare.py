"""Preparing a project with AI: its content for the readers (``ai/readers``), and what accepting a
proposal does.

Accepting changes what a person would have changed by hand, with a review note beside it, so the
lines measured from it stay NEEDS_REVIEW until a person clears the note:

- a room's name, an opening's tag or a structural member's mark: an edit on the drawing, which is
  then read again; it reaches the model when the drawing is applied to its level, as always;
- a structural schedule row (its cells as printed): kept with the drawing and parsed at every
  reading like the rows found on it, so applying the drawing drafts the types, beam and slab
  sizes and bar groups from it, with its note;
- a door/window type, a height from the notes, a BOQ item's calculator: an entry of the model;
- a sheet: another page of the same file added to the drawings.

A proposal whose place or entry has changed since it was made is refused, never applied elsewhere.
Nothing here computes a quantity, and nothing is ever marked verified.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from buildmetric.ai.proposals import Proposal, Run
from buildmetric.ai.readers.common import Measured
from buildmetric.ai.readers.notes import TOILET
from buildmetric.app.measure import quantity_text, take_off
from buildmetric.app.reading import MAX_EDITS, read_drawing
from buildmetric.app.store import NotFound, Store
from buildmetric.drawing.models import DrawingExtraction, TranscribedRow
from buildmetric.drawing.ocr import OcrError, find_reader, read_crop
from buildmetric.drawing.pdf import PageContent, read_page
from buildmetric.geometry.edits import member_at, opening_at, space_at
from buildmetric.geometry.models import NameSpace, TagOpening, TagStructure
from buildmetric.model import notes
from buildmetric.model.building import FINISH_CALCULATORS, unmapped
from buildmetric.model.enums import Provenance
from buildmetric.model.floors import rows

#: Longest note a drawing edit keeps.
_NOTE_CHARS = 400
#: Schedule rows transcribed by AI kept with one drawing.
MAX_AI_ROWS = 500
#: Schedule kind -> the model's members of it, and what names their schedule row.
_MEMBERS = {
    "footing": ("footings", "type"),
    "column": ("columns", "type"),
    "beam": ("frame_beams", "mark"),
    "slab": ("slabs", "mark"),
}
#: What else says which entries an item measures (sent with it to the AI's check).
_SELECTS = ("material", "thickness_mm", "tags", "kinds", "frame_mm", "per_leaf", "diameters")
_SELECTORS = {
    "brickwork": ("material", "thickness_mm"),
    "openings": ("tags", "kinds", "frame_mm", "per_leaf"),
}


class StoreProject:
    """A stored project as the readers see it."""

    def __init__(self, store: Store, pid: str) -> None:
        self._store, self._pid = store, pid
        self._pages: dict[tuple[str, int, int], PageContent] = {}
        self._texts: dict[tuple[str, int, Any], str | None] = {}
        self._covered: dict[str, set[str]] = {}

    def model(self) -> dict[str, Any]:
        return self._store.model(self._pid)

    def measured(self) -> Measured:
        """The BOQ items as the takeoff engine measured them (quantities as text: read, never
        made here), or the problems that keep the takeoff from running."""
        done = take_off(self._store, self._pid)
        if done.result is None:
            return Measured(problems=done.problems or [done.message])
        items = []
        for result in done.result.items:
            if result.item.calculator == "not_measured":
                continue  # nothing measures it yet: nothing to doubt
            item = result.item.model_dump(mode="json")
            statuses: dict[str, int] = {}
            for line in result.lines:
                statuses[line.status.value] = statuses.get(line.status.value, 0) + 1
            items.append(
                {
                    "code": item["code"],
                    "description": item["description"],
                    "unit": item["unit"],
                    "calculator": item["calculator"],
                    "finish": item.get("finish"),
                    "levels": item.get("levels"),
                    "selects": {k: item[k] for k in _SELECTS if item.get(k)},
                    "also": [part["calculator"] for part in item.get("also") or []],
                    "quantity": quantity_text(result.total),
                    "by_level": {k: quantity_text(v) for k, v in result.level_totals.items()},
                    "lines": statuses,
                }
            )
        return Measured(items=items)

    def drawings(self) -> list[dict[str, Any]]:
        """Those that were read (a drawing whose reading failed has nothing to ask about)."""
        return [d for d in self._store.meta(self._pid)["drawings"] if "page" in d]

    def extraction(self, did: str) -> DrawingExtraction:
        return self._store.extraction(self._pid, did)

    def content(self, did: str) -> PageContent:
        entry = self._store.drawing_entry(self._pid, did)
        key = (did, int(entry.get("page", 0)), int(entry.get("revision", 1)))
        if key not in self._pages:
            with self.file(did) as path:
                self._pages[key] = read_page(path, key[1])
        return self._pages[key]

    def file(self, did: str) -> AbstractContextManager[Path]:
        return self._store.drawing_file(self._pid, did)

    def remembered(self, kind: str) -> set[str]:
        """What the project's consultant memory proposes already: the AI is not asked about it."""
        from buildmetric.app.memory import covered  # memory imports this module

        if kind not in self._covered:
            self._covered[kind] = covered(self._store, self._pid, kind)
        return self._covered[kind]

    def local_text(self, did: str, box: tuple[float, float, float, float] | None) -> str | None:
        """Read by Tesseract on this computer, if it is installed (nothing is sent)."""
        entry = self._store.drawing_entry(self._pid, did)
        key = (did, int(entry.get("revision", 1)), box)
        if key not in self._texts:
            self._texts[key] = self._read_locally(did, int(entry.get("page", 0)), box)
        return self._texts[key]

    def _read_locally(
        self, did: str, page: int, box: tuple[float, float, float, float] | None
    ) -> str | None:
        reader = find_reader()
        if reader is None:
            return None
        content = self.content(did)
        with self.file(did) as path:
            try:
                found = read_crop(path, page, box or (0, 0, content.width, content.height), reader)
            except (OcrError, ValueError, RuntimeError, OSError):
                return None  # not read: the person's look is all there is
        return found.raw_text or "\n".join(line.text for line in found.lines) or None


class StoreBook:
    """A project's record of its AI use (``ai/gateway.py:Book``). ``shared``: other projects
    (the other blocks of an estimate) whose answers are taken for the very same question: the
    question's hash names everything sent, so an answer kept there is one this project would
    get for what it sends itself. It is then kept here too."""

    def __init__(self, store: Store, pid: str, shared: list[str] | None = None) -> None:
        self._store, self._pid = store, pid
        self._shared = [p for p in shared or [] if p != pid]

    def allowed(self) -> bool:
        return self._store.ai_consent(self._pid) is not None

    def client_data(self) -> bool:
        return self._store.client_data(self._pid) is not None

    def answer(self, key: str) -> dict[str, Any] | None:
        found = self._store.ai_answer(self._pid, key)
        if found is not None:
            return found
        for other in self._shared:
            try:
                kept = self._store.ai_answer(other, key)
            except (NotFound, ValueError):
                continue  # that project is gone
            if kept is not None and "answer" in kept:
                self._store.save_ai_answer(self._pid, key, {**kept, "from_project": other})
                return kept
        return None

    def keep(self, key: str, record: dict[str, Any]) -> None:
        self._store.save_ai_answer(self._pid, key, record)

    def log(self, entry: dict[str, Any]) -> None:
        self._store.log_ai_request(self._pid, entry)


class Refused(BaseModel):
    key: str
    text: str
    why: str


class Accepted(BaseModel):
    """What accepting did: which proposals were applied, which were not and why."""

    accepted: list[str] = Field(default_factory=list)
    refused: list[Refused] = Field(default_factory=list)
    #: Drawings changed (apply them to their levels again) or added.
    drawings: list[str] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)
    model_changed: bool = False
    #: What a person should do next, in words (members not in the model yet).
    hints: list[str] = Field(default_factory=list)


class _No(ValueError):
    """Why a proposal cannot be accepted."""


def stale(proposal: Proposal, drawings: dict[str, dict[str, Any]]) -> str | None:
    """Why a proposal no longer fits its drawing; None: it does."""
    if proposal.drawing is None:
        return None
    entry = drawings.get(proposal.drawing)
    if entry is None:
        return "its drawing was deleted"
    if int(entry.get("revision", 1)) != (proposal.revision or 1):
        return "the drawing has a new revision since"
    if proposal.kind != "sheet" and entry.get("page", 0) != proposal.page:
        return "the drawing shows another page since"
    return None


#: What a person, or the file itself, says of a drawing before the AI is asked about it. Not what
#: accepting a proposal leaves on it (its edits and schedule rows): that is not a new question.
_ASKED_OF = ("id", "file", "revision", "page", "kind", "profile", "scale", "region", "boundaries",
             "ai_scan")  # fmt: skip


def sources(store: Store, pid: str) -> str:
    """What there is for the AI to read, as a mark kept with a run (``Run.basis``): while it is the
    same, preparing again would ask nothing new."""
    drawings = [{key: entry.get(key) for key in _ASKED_OF} for entry in store.meta(pid)["drawings"]]
    boq = [
        [item.get(key) for key in ("code", "description", "unit")]
        for item in rows(store.model(pid), "boq_items")
    ]
    raw = json.dumps([drawings, boq], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def view(store: Store, pid: str, run: Run) -> dict[str, Any]:
    """A run as the app shows it: each proposal with what was decided, and what went stale."""
    drawings = {d["id"]: d for d in store.meta(pid)["drawings"]}
    decisions = store.ai_decisions(pid)
    out = run.model_dump(mode="json")
    for shown, proposal in zip(out["proposals"], run.proposals, strict=True):
        shown["decision"] = (decisions.get(proposal.key) or {}).get("decision")
        shown["stale"] = stale(proposal, drawings)
    return out


def accept(
    store: Store,
    pid: str,
    proposals: list[Proposal],
    *,
    note: Callable[[Proposal, str], str] | None = None,
    reason: str = "AI proposals accepted",
) -> Accepted:
    """Applies the proposals a person accepted. ``note`` words the review note of a name or tag
    put on a drawing (the copilot's say it was asked of it); ``reason`` is the audit line's."""
    out = Accepted()
    drawings = {d["id"]: d for d in store.meta(pid)["drawings"]}
    for_model: list[Proposal] = []
    on_drawing: dict[str, list[Proposal]] = {}
    rows_on: dict[str, list[Proposal]] = {}

    def refuse(p: Proposal, why: str) -> None:
        out.refused.append(Refused(key=p.key, text=p.text, why=why))

    for p in proposals:
        why = "there is nothing to accept in it" if p.value is None else stale(p, drawings)
        if why:
            refuse(p, why)
        elif p.kind in ("space_name", "opening_tag", "structure_tag"):
            on_drawing.setdefault(str(p.drawing), []).append(p)
        elif p.kind == "structure_row":
            rows_on.setdefault(str(p.drawing), []).append(p)
        elif p.kind == "sheet":
            try:
                out.added.append(_add_sheet(store, pid, p))
                out.accepted.append(p.key)
            except (_No, ValueError, RuntimeError) as exc:
                refuse(p, str(exc))
        else:
            for_model.append(p)
    if for_model:
        with store.changing(pid):
            model = store.model(pid)
            in_model: list[Proposal] = []
            for p in for_model:
                try:
                    _IN_MODEL[p.kind](model, p)
                    in_model.append(p)
                except _No as exc:
                    refuse(p, str(exc))
            if in_model:
                store.save_model(pid, model, reason=f"AI proposals accepted: {len(in_model)}")
                out.model_changed = True
                out.accepted += [p.key for p in in_model]
    for did, found in on_drawing.items():
        _edit_drawing(store, pid, did, found, out, refuse, note or _note)
    for did, found in rows_on.items():
        _add_rows(store, pid, did, found, out, refuse)
    if out.accepted:
        texts = [p.text for p in proposals if p.key in out.accepted]
        store.audit(pid, reason, texts[:50])
    return out


# -- on the drawing ------------------------------------------------------------------------------


def _edit_drawing(
    store: Store,
    pid: str,
    did: str,
    proposals: list[Proposal],
    out: Accepted,
    refuse: Any,
    note: Callable[[Proposal, str], str],
) -> None:
    """The names and tags as edits of the drawing, which is then read once."""
    with store.changing(pid):
        added = _add_edits(store, pid, did, proposals, refuse, note)
    if not added:
        return
    try:
        read_drawing(store, pid, did)
    except (ValueError, RuntimeError) as exc:
        with store.changing(pid):  # what others added meanwhile stays
            edits = store.drawing_entry(pid, did).get("edits") or []
            kept = [e for e in edits if e not in added.values()]
            store.update_drawing(pid, did, edits=kept)
        for p in proposals:
            if p.key in added:
                refuse(p, f"the drawing could not be read with it: {exc}")
        return
    out.drawings.append(did)
    out.accepted += list(added)


def _add_edits(
    store: Store,
    pid: str,
    did: str,
    proposals: list[Proposal],
    refuse: Any,
    note: Callable[[Proposal, str], str],
) -> dict[str, dict[str, Any]]:
    """Keeps an edit with the drawing for each proposal that still fits it: key -> the edit."""
    entry = store.drawing_entry(pid, did)
    before = list(entry.get("edits") or [])
    reading = store.extraction(pid, did)
    geometry, structure = reading.geometry, reading.structure
    numbers = [int(e["id"][1:]) for e in before if str(e.get("id", ""))[1:].isdigit()]
    last = max(numbers, default=0)
    added: dict[str, dict[str, Any]] = {}
    for p in proposals:
        value = p.value or {}
        x, y = value["at"]
        edit: NameSpace | TagOpening | TagStructure
        if len(before) + len(added) >= MAX_EDITS:
            refuse(p, f"a drawing keeps at most {MAX_EDITS} edits")
            continue
        if p.kind == "structure_tag":
            element = value["element"]
            member = member_at(structure, element, x, y) if structure else None
            if member is None or member.tag:
                refuse(p, f"it is marked {member.tag} now" if member else f"no {element} is there")
                continue
            edit = TagStructure(
                element=element, at=[(x, y)], tag=value["tag"], review_note=note(p, "mark")
            )
        elif p.kind == "space_name":
            space = space_at(geometry, x, y) if geometry else None
            if space is None or space.name:
                refuse(p, f"it is named {space.name} now" if space else "no space is there now")
                continue
            edit = NameSpace(at=[(x, y)], name=value["name"], review_note=note(p, "name"))
        else:
            opening = opening_at(geometry, x, y) if geometry else None
            if opening is None or opening.tag:
                refuse(
                    p, f"it is tagged {opening.tag} now" if opening else "no opening is there now"
                )
                continue
            edit = TagOpening(at=[(x, y)], tag=value["tag"], review_note=note(p, "tag"))
        last += 1
        edit.id = f"E{last}"
        added[p.key] = edit.model_dump(mode="json")
    if added:
        store.update_drawing(pid, did, edits=[*before, *added.values()])
    return added


def _note(p: Proposal, what: str) -> str:
    """What a person has to check: it starts as every note about the drawing's reading does, so
    applying the drawing again renews it (``model/notes.py``)."""
    doubt = f": {p.reasons[0]}" if p.verdict == "conflict" and p.reasons else ""
    text = f"{notes.FROM_DRAWING}: check the {what}{doubt}"
    return text.replace("|", "/")[:_NOTE_CHARS]


def _add_rows(
    store: Store, pid: str, did: str, proposals: list[Proposal], out: Accepted, refuse: Any
) -> None:
    """Schedule rows kept with the drawing (one for each schedule, mark and floors), which is
    then read once with them."""
    applied: list[Proposal] = []
    with store.changing(pid):
        entry = store.drawing_entry(pid, did)
        before = list(entry.get("ai_rows") or [])
        kept = _with_rows(before, proposals, applied, refuse)
        if not applied:
            return
        store.update_drawing(pid, did, ai_rows=kept)
    try:
        read_drawing(store, pid, did)
    except (ValueError, RuntimeError) as exc:
        with store.changing(pid):  # what others added meanwhile stays
            now = store.drawing_entry(pid, did).get("ai_rows") or []
            back = before if now == kept else [r for r in now if r in before or r not in kept]
            store.update_drawing(pid, did, ai_rows=back)
        for p in applied:
            refuse(p, f"the drawing could not be read with it: {exc}")
        return
    out.drawings.append(did)
    out.accepted += [p.key for p in applied]
    out.hints += _hints(store.model(pid), applied, entry)


def _with_rows(
    before: list[dict[str, Any]], proposals: list[Proposal], applied: list[Proposal], refuse: Any
) -> list[dict[str, Any]]:
    """The rows kept with a drawing once the proposals' are (``applied``: those that can be)."""
    kept = list(before)
    for p in proposals:
        value = dict(p.value or {})
        what = f"{value.get('schedule')} schedule row {value.get('tag')}"
        try:
            row = TranscribedRow.model_validate({**value, "review_note": _note(p, what)})
        except ValidationError:
            refuse(p, "its row is not one BuildMetric can keep")
            continue
        same = (row.schedule, row.tag, row.levels)
        kept = [r for r in kept if (r["schedule"], r["tag"], r.get("levels")) != same]
        if len(kept) >= MAX_AI_ROWS:
            refuse(p, f"a drawing keeps at most {MAX_AI_ROWS} transcribed rows")
            continue
        kept.append(row.model_dump(mode="json"))
        applied.append(p)
    return kept


def _hints(model: dict[str, Any], rows: list[Proposal], entry: dict[str, Any]) -> list[str]:
    """What applying the drawing will not reach yet: marks no member of the model has."""
    out = []
    missing: dict[str, list[str]] = {}
    for p in rows:
        value = p.value or {}
        key, by = _MEMBERS[value["schedule"]]
        if not any(m.get(by) == value["tag"] for m in model.get(key) or []):
            missing.setdefault(value["schedule"], []).append(value["tag"])
    for kind, marks in missing.items():
        typed = (
            "its type is drafted when it is applied, and " if kind in ("footing", "column") else ""
        )
        out.append(
            f"No {kind} marked {', '.join(sorted(set(marks)))} is in the model yet: {typed}its "
            f"bars are drafted only for {kind}s on the model. Apply the layout that shows them to "
            f"its level, then apply {entry['filename']} again."
        )
    return out


def _add_sheet(store: Store, pid: str, p: Proposal) -> str:
    value = p.value or {}
    entry = store.drawing_entry(pid, str(p.drawing))
    owner = entry.get("file", entry["id"])
    with store.changing(pid):
        for d in store.meta(pid)["drawings"]:
            if d.get("file", d["id"]) == owner and d.get("page") == value["page"]:
                raise _No("that page is in the project already")
        did = store.add_drawing(
            pid, entry["filename"], b"", shares=owner, kind=value["kind"], page=value["page"]
        )
    try:
        read_drawing(store, pid, did, value["page"])
    except (ValueError, RuntimeError) as exc:
        store.delete_drawing(pid, did)
        raise _No(f"the page could not be read: {exc}") from exc
    return did


# -- in the model --------------------------------------------------------------------------------


def _opening_type(model: dict[str, Any], p: Proposal) -> None:
    value = p.value or {}
    types = model.get("opening_types") or []
    old = next((t for t in types if str(t.get("tag")) == value["tag"]), None)
    entry = dict(old or {})
    entry.update({k: v for k, v in value.items() if v is not None or k not in entry})
    entry["provenance"] = Provenance.AI_INFERRED.value
    doubt = f": {p.reasons[0]}" if p.verdict == "conflict" and p.reasons else ""
    # Not a note "from the drawing": types are never renewed by applying a drawing.
    notes.add(entry, f"Schedule row read by AI: check its kind and sizes{doubt}".replace("|", "/"))
    if old is None:
        model["opening_types"] = [*types, entry]
    else:
        types[types.index(old)] = entry


def _height(model: dict[str, Any], p: Proposal) -> None:
    """Sets a height from the notes where none is set yet, never over a person's value."""
    value = p.value or {}
    name, mm = value["field"], value["mm"]
    entries = model.get("levels" if value["where"] == "levels" else "rooms") or []
    if value["where"] == "toilets":
        entries = [e for e in entries if TOILET.search(str(e.get("name") or ""))]
    empty = [e for e in entries if e.get(name) is None]
    if not empty:
        what = {"levels": "level", "rooms": "room"}.get(value["where"], "toilet")
        raise _No(f"every {what} has it set" if entries else f"the model has no {what} yet")
    for entry in empty:
        entry[name] = mm
        words = name.removesuffix("_mm").replace("_", " ")
        notes.add(entry, f"AI read the {words} {mm} mm in the general notes: check it")


def _boq_item(model: dict[str, Any], p: Proposal) -> None:
    value = p.value or {}
    item = next(
        (i for i in model.get("boq_items") or [] if str(i.get("code")) == value["code"]), None
    )
    if item is None:
        raise _No("the item is no longer on the BOQ tab")
    if not unmapped(item):
        raise _No(f"the item is measured by {item['calculator']} now")
    if item.get("description") != value["description"]:
        raise _No("the item's description changed since")
    calculator = value["calculator"]
    item["calculator"] = calculator
    for owner, names in _SELECTORS.items():
        if owner != calculator:  # they would make the item invalid
            for name in names:
                item.pop(name, None)
    item.pop("finish", None)
    if calculator in FINISH_CALCULATORS and value.get("finish"):
        item["finish"] = value["finish"]
    known = {str(lv.get("id")) for lv in model.get("levels") or []}
    gone = [lv for lv in value.get("levels") or [] if lv not in known]
    if gone:
        raise _No(f"level {', '.join(gone)} is no longer in the model")
    for name in ("material", "thickness_mm", "kinds"):
        if value.get(name):
            item[name] = value[name]
    # Read from the item's own words by code (readers/boq.py): set only where the words say so.
    worded = [n for n in ("also", "levels", "diameters", "per_leaf", "frame_mm") if value.get(n)]
    for name in worded:
        item[name] = value[name]
    if value.get("walls_from_words"):  # not from the AI, which gave none
        worded.append("thickness_mm")
    doubt = f": {p.reasons[0]}" if p.verdict == "conflict" and p.reasons else ""
    note = f"Calculator chosen by AI: check that {calculator} measures this item{doubt}"
    if worded:
        note += f"; {', '.join(worded)} read from its words: check them"
    notes.add(item, note.replace("|", "/"))


_IN_MODEL = {"opening_type": _opening_type, "note": _height, "boq_item": _boq_item}


__all__ = ["Accepted", "StoreBook", "StoreProject", "accept", "stale", "view"]
