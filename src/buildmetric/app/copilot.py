"""The project copilot in the app (Phase 4 of the AI engine).

- ``StoreDesk``: a stored project as the copilot reads it, by code: the model, the takeoff with the
  reviewers' verifications, the check before issue, the rule set, the drawings as read and the
  latest baseline. Nothing of an estimate (its agreement, rates or amounts) is read. Its lookups
  are exact: a list of "rooms with no skirting" is filtered here, never by the AI;
- ``Copilot``: the conversations kept in the project (``ai/copilot/<id>.json``) and the worker
  that answers questions one at a time in the background, so a slow answer never holds a page.
  It writes only the conversation;
- ``apply_changes``: what a person's click on a proposed change does. It changes what a person
  would have changed by hand (a field of a model entry; a space's name or an opening's tag on the
  drawing), with a review note beside it, so the lines measured from it stay NEEDS_REVIEW until a
  person clears the note. A change whose entry changed since it was proposed is refused. A change
  over a filter (``set_where``) is all or nothing: refused whole when the filter now selects other
  entries, or any of them changed, else every entry it changes gets its own review note.

Nothing here computes a quantity (``take_off`` runs the engine), and nothing is marked verified.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from types import UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, TypeAdapter, ValidationError

from buildmetric.ai import copilot as ai
from buildmetric.ai.client import AIBusy, AIError, DailyLimit
from buildmetric.ai.gateway import Gateway, NotAllowed, without_prices
from buildmetric.ai.proposals import Proposal
from buildmetric.app.checker import PLAUSIBLE_MM, Checked, run_checks
from buildmetric.app.measure import preset_of, quantity_text, take_off
from buildmetric.app.prepare import accept
from buildmetric.app.reading import applied_levels
from buildmetric.app.store import NotFound, Store
from buildmetric.drawing.models import DrawingExtraction
from buildmetric.geometry.models import TagOpening
from buildmetric.inputs import plain_message
from buildmetric.model import building, notes
from buildmetric.model.enums import LineForm
from buildmetric.model.results import MeasurementLine
from buildmetric.rules.ruleset import RuleSet
from buildmetric.takeoff.changes import compare

log = logging.getLogger(__name__)

#: Turns a conversation keeps, conversations listed.
MAX_TURNS = 40
MAX_CONVERSATIONS = 30
#: Rows sent to the AI from one list, and rows of a table shown to a person.
SENT_ROWS = 80
SHOWN_ROWS = 200
#: Entries listed by id in the overview, of each kind.
OVERVIEW_ROWS = 150
#: Lines sent with an entry or an item.
SENT_LINES = 60
_NOTE_CHARS = 400

#: The model's lists, the field that names an entry of each, and how to say it.
_KEYS: dict[str, str] = {
    "levels": "id",
    "opening_types": "tag",
    "rooms": "id",
    "openings": "id",
    "walls": "id",
    "beams": "id",
    "external_faces": "id",
    "footing_types": "tag",
    "footings": "id",
    "column_types": "tag",
    "columns": "id",
    "frame_beams": "id",
    "slabs": "id",
    "staircases": "id",
    "extra_height_areas": "id",
    "bar_groups": "id",
    "boq_items": "code",
}
_WORDS: dict[str, str] = {
    "levels": "Level",
    "opening_types": "Type",
    "rooms": "Room",
    "openings": "Opening",
    "walls": "Wall",
    "beams": "Ceiling beam",
    "external_faces": "External face",
    "footing_types": "Footing type",
    "footings": "Footing",
    "column_types": "Column type",
    "columns": "Column",
    "frame_beams": "Beam",
    "slabs": "Slab",
    "staircases": "Staircase",
    "extra_height_areas": "Extra height area",
    "bar_groups": "Bar group",
    "boq_items": "Item",
}
_TABS = {
    "levels": "levels",
    "opening_types": "openings",
    "rooms": "rooms",
    "openings": "openings",
    "walls": "walls",
    "beams": "rooms",
    "external_faces": "walls",
    "bar_groups": "reinforcement",
    "boq_items": "boq",
}
_CLASSES: dict[str, type[BaseModel]] = {
    "levels": building.Level,
    "opening_types": building.OpeningType,
    "rooms": building.Room,
    "openings": building.Opening,
    "walls": building.Wall,
    "external_faces": building.ExternalFace,
    "footing_types": building.FootingType,
    "footings": building.Footing,
    "column_types": building.ColumnType,
    "columns": building.Column,
    "frame_beams": building.FrameBeam,
    "slabs": building.Slab,
    "bar_groups": building.BarGroup,
    "boq_items": building.BoqItem,
}
#: The entries that are of a type, by the types' list: a field of theirs asked of the type (the
#: sill finish of the windows W1) is a change of every entry of that type.
_OF_TYPE = {"opening_types": "openings", "footing_types": "footings", "column_types": "columns"}
#: Never changed through the copilot: what names an entry, and what says where it came from.
_FIXED = {"id", "tag", "code", "review_note", "provenance", "as_read", "copy_of", "repeats"}
#: The columns a list shows of each collection (the fields filtered on are added).
_COLUMNS: dict[str, list[str]] = {
    "levels": ["id", "name", "plaster_height_mm", "storey_height_mm"],
    "rooms": ["id", "name", "level", "length_mm", "breadth_mm", "finishes"],
    "openings": ["id", "type", "level", "wall"],
    "opening_types": ["tag", "kind", "width_mm", "height_mm", "sill_mm"],
    "walls": ["id", "level", "length_mm", "thickness_mm", "material"],
    "external_faces": ["id", "level", "length_mm", "height_mm", "finish"],
    "footing_types": ["tag", "length_mm", "breadth_mm", "depth_mm"],
    "footings": ["id", "level", "type", "count"],
    "column_types": ["tag", "width_mm", "depth_mm", "diameter_mm"],
    "columns": ["id", "level", "type", "height_mm"],
    "frame_beams": ["id", "level", "mark", "length_mm", "width_mm", "depth_mm"],
    "slabs": ["id", "level", "mark", "length_mm", "breadth_mm", "thickness_mm"],
    "bar_groups": ["id", "level", "member", "mark", "dia_mm", "shape"],
    "boq_items": ["code", "unit", "calculator", "description"],
    "lines": ["ref", "item", "level", "text", "quantity", "status"],
    "findings": ["severity", "code", "text"],
    "drawings": ["id", "file", "kind", "level", "revision"],
}
_LINE_FIELDS = {"ref", "item", "level", "text", "quantity", "status", "source", "form", "notes"}
_FINDING_FIELDS = {"severity", "code", "text", "target", "item"}
_DRAWING_FIELDS = {"id", "file", "page", "kind", "level", "revision", "applied"}
_SEVERITY = {"block": 0, "check": 1, "info": 2}
#: Rules an opening's deduction follows (sent with an opening or its type).
_OPENING_RULES = re.compile(r"bands|deduct|opening|sill|jamb|reveal")
_SHAPE = re.compile(r"^[SO]\d+$")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _compact(entry: dict[str, Any]) -> dict[str, Any]:
    """The entry without empty values, and without what is kept beside them (the drawing's own
    values, the marks of a floor repeated)."""
    out = {}
    for k, v in entry.items():
        if v is None or v == [] or v == {} or k in ("as_read", "repeats"):
            continue
        out[k] = without_prices(v) if isinstance(v, str) else v
    return out


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        return "; ".join(f"{k}: {_cell(v)}" for k, v in value.items())
    if isinstance(value, list):
        return ", ".join(_cell(v) for v in value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _get(row: dict[str, Any], path: str) -> Any:
    value: Any = row
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        return Decimal(str(value).replace(",", "").strip())
    except ArithmeticError:
        return None


def _matches(value: Any, op: str, wanted: str | None) -> bool:
    empty = value is None or value == "" or value == [] or value == {}
    if op == "missing":
        return empty
    if op == "present":
        return not empty
    if empty:
        return op == "is_not"
    text = (wanted or "").strip()
    values = value if isinstance(value, list) else [value]
    if op in ("is", "is_not"):
        want = _number(text)
        same = any(
            (want is not None and _number(v) == want) or _cell(v).lower() == text.lower()
            for v in values
        )
        return same if op == "is" else not same
    if op == "contains":
        return any(text.lower() in _cell(v).lower() for v in values)
    want, have = _number(text), _number(value)
    if want is None or have is None:
        return False
    return have > want if op == "above" else have < want


def _base(annotation: Any) -> tuple[Any, bool]:
    """The type of a field without None and Annotated, and whether it is a list of those."""
    while get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    if get_origin(annotation) in (Union, UnionType):
        options = [a for a in get_args(annotation) if a is not type(None)]
        if len(options) != 1:
            return None, False
        return _base(options[0])
    if get_origin(annotation) is list:
        inner, nested = _base(get_args(annotation)[0])
        return (inner, True) if not nested else (None, False)
    return annotation, False


def _scalar(kind: Any) -> bool:
    import enum

    if kind in (int, str, bool, Decimal):
        return True
    if get_origin(kind) is Literal:
        return True
    return isinstance(kind, type) and issubclass(kind, enum.Enum)


def _words(name: str) -> str:
    return name.removesuffix("_mm").replace("_", " ").replace(".", " ")


def _say(value: Any, name: str) -> str:
    if value is None or value == [] or value == "":
        return "not set"
    text = _cell(value)
    return f"{text} mm" if name.endswith("_mm") and not isinstance(value, list) else text


def _line(ln: MeasurementLine) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ref": ln.id,
        "item": ln.item_code,
        "level": ln.level,
        "text": ln.description or ln.location,
        "nos": str(ln.nos),
    }
    for key, value in (("L", ln.length_m), ("B", ln.breadth_m), ("H", ln.height_m)):
        if value is not None:
            out[key] = str(value)
    out["quantity"] = None if ln.quantity is None else str(ln.quantity)
    out["status"] = ln.status.value
    if ln.form != LineForm.PRODUCT:
        out["form"] = ln.form.value
    if ln.group:
        out["group"] = ln.group
    if ln.manual:
        out["manual"] = True
    if ln.derived_from is not None:
        out["derived_from"] = ln.derived_from.model_dump(mode="json", exclude_none=True)
    if ln.bar_dia_mm is not None:
        out["bar_dia_mm"] = ln.bar_dia_mm
    if ln.notes:
        out["notes"] = ln.notes[:6]
    if ln.sources:
        out["sources"] = ln.sources[:10]
    if ln.rule_refs:
        out["rules"] = ln.rule_refs
    return out


def _lines_table(lines: list[MeasurementLine]) -> ai.Table:
    rows = [
        [ln.id, ln.level, ln.description or ln.location, _cell(ln.quantity), ln.status.value]
        for ln in lines[:SHOWN_ROWS]
    ]
    return ai.Table(
        columns=["Line", "Level", "What", "Quantity", "Status"],
        rows=rows,
        opens=[ai.Ref(ref=ln.id, kind="line") for ln in lines[:SHOWN_ROWS]],
        more=max(len(lines) - SHOWN_ROWS, 0),
    )


class StoreDesk:
    """A stored project, read once when a question is asked (``ai/copilot.py:Desk``)."""

    def __init__(self, store: Store, pid: str) -> None:
        self._store, self._pid = store, pid
        self.model: dict[str, Any] = store.model(pid)
        self.meta = store.meta(pid)
        measured = take_off(store, pid)
        self.checked: Checked = run_checks(store, pid, measured)
        self.result = self.checked.result
        self.problems = (
            [] if measured.result is not None else (measured.problems or [measured.message])
        )
        self.evidence: dict[str, Any] = store.places(pid)
        self.rules: RuleSet | None = None
        if measured.result is not None:
            self.rules = measured.result.ruleset
        elif (preset := preset_of(store, pid)) is not None:
            self.rules = store.ruleset(pid, preset)[0]
        self._lines: dict[str, MeasurementLine] = (
            {ln.id: ln for ln in self.result.all_lines()} if self.result else {}
        )
        self._items = {str(i.item.code): i for i in self.result.items} if self.result else {}
        self._readings: dict[str, DrawingExtraction | None] = {}

    # -- what there is ---------------------------------------------------------------------------

    def _entries(self, collection: str) -> list[dict[str, Any]]:
        return [e for e in self.model.get(collection) or [] if isinstance(e, dict)]

    def _find(self, wanted: str, collection: str | None = None) -> tuple[str, dict] | None:
        low = wanted.strip().lower()
        for key in [collection] if collection else _KEYS:
            if key not in _KEYS:
                continue
            for e in self._entries(key):
                if str(e.get(_KEYS[key])).lower() == low:
                    return key, e
        return None

    def _drawings(self) -> list[dict[str, Any]]:
        return [d for d in self.meta.get("drawings") or [] if "page" in d]

    def _reading(self, did: str) -> DrawingExtraction | None:
        if did not in self._readings:
            try:
                self._readings[did] = self._store.extraction(self._pid, did)
            except (NotFound, ValueError):
                self._readings[did] = None
        return self._readings[did]

    def _rule(self, ref: str) -> dict[str, str] | None:
        if self.rules is None or ref.startswith("amounts"):
            return None
        try:
            value = self.rules.describe(ref)
        except AttributeError:
            return None
        return {"ref": ref, "value": value, "citation": self.rules.citations.get(ref, "")}

    def _rules_of(self, refs: list[str]) -> list[dict[str, str]]:
        return [r for ref in dict.fromkeys(refs) if (r := self._rule(ref)) is not None]

    def _findings_on(
        self, *, targets: set[str] | None = None, items: set[str] | None = None
    ) -> list[dict[str, str]]:
        targets, items = targets or set(), items or set()
        return [
            {"severity": f.severity, "code": f.code, "text": f.text}
            for f in self.checked.findings
            if targets & set(f.targets) or items & set(f.items)
        ][:20]

    def overview(self) -> tuple[str, list[ai.Ref]]:
        refs: list[ai.Ref] = []
        data: dict[str, Any] = {}
        info = self.model.get("project") or {}
        data["project"] = info.get("name") or self.meta.get("name")
        if self.rules is not None:
            data["rule_set"] = f"{self.rules.ref} ({self.rules.status})"
        if self.result is not None:
            statuses: dict[str, int] = {}
            for ln in self.result.all_lines():
                statuses[ln.status.value] = statuses.get(ln.status.value, 0) + 1
            data["takeoff"] = {"lines": sum(statuses.values()), "by_status": statuses}
        else:
            data["takeoff"] = {
                "runs": False,
                "problems": self.problems[:12],
                "more_problems": max(len(self.problems) - 12, 0),
            }
        counts: dict[str, int] = {}
        for f in self.checked.findings:
            counts[f.severity] = counts.get(f.severity, 0) + 1
        data["check_before_issue"] = {
            "must_be_fixed": counts.get("block", 0),
            "to_check": counts.get("check", 0),
            "for_information": counts.get("info", 0),
            "codes": sorted({f.code for f in self.checked.findings}),
        }
        data["levels"] = [_compact(e) for e in self._entries("levels")]
        refs += [ai.Ref(ref=str(e.get("id")), kind="level") for e in self._entries("levels")]
        items = []
        for e in self._entries("boq_items"):
            code = str(e.get("code"))
            row = {
                "code": code,
                "unit": e.get("unit"),
                "calculator": e.get("calculator"),
                "finish": e.get("finish"),
                "description": without_prices(str(e.get("description") or ""))[:160],
            }
            measured = self._items.get(code)
            if measured is not None:
                row["total"] = quantity_text(measured.total)
                row["status"] = measured.status.value
            if e.get("review_note"):
                row["review_note"] = e["review_note"]
            items.append(_compact(row))
            refs.append(ai.Ref(ref=code, kind="item"))
        data["boq_items"] = items
        data["rooms"] = [
            _compact(
                {
                    "id": e.get("id"),
                    "name": e.get("name"),
                    "level": e.get("level"),
                    "size_mm": f"{e.get('length_mm')} x {e.get('breadth_mm')}",
                    "finishes": e.get("finishes"),
                    "review_note": e.get("review_note"),
                }
            )
            for e in self._entries("rooms")[:OVERVIEW_ROWS]
        ]
        data["opening_types"] = [
            _compact({k: e.get(k) for k in ("tag", "kind", "width_mm", "height_mm", "sill_mm")})
            for e in self._entries("opening_types")[:OVERVIEW_ROWS]
        ]
        data["openings"] = [
            f"{e.get('id')} ({e.get('type') or 'no type'}, {e.get('level')})"
            for e in self._entries("openings")[:OVERVIEW_ROWS]
        ]
        listed = {"levels", "boq_items", "rooms", "opening_types", "openings"}
        for key, name in _KEYS.items():
            entries = self._entries(key)
            if key not in listed and entries:
                data[key] = [str(e.get(name)) for e in entries[:OVERVIEW_ROWS]]
            if len(entries) > OVERVIEW_ROWS:
                data[f"{key}_not_listed"] = len(entries) - OVERVIEW_ROWS
            if key not in ("levels", "boq_items"):
                refs += [ai.Ref(ref=str(e.get(name)), kind="entry") for e in entries]
        data["drawings"] = [
            _compact(
                {
                    "id": d["id"],
                    "file": f"{d.get('filename')} page {int(d.get('page', 0)) + 1}",
                    "kind": d.get("kind"),
                    "applied_to": ", ".join(applied_levels(d)) or None,
                    "revision": d.get("revision"),
                }
            )
            for d in self._drawings()
        ]
        refs += [ai.Ref(ref=d["id"], kind="drawing") for d in self._drawings()]
        text = "\n".join(f"{k}: {ai._json(v)}" for k, v in data.items())
        return text, refs

    def index(self) -> ai.Index:
        out = ai.Index()
        for key, name in _KEYS.items():
            for e in self._entries(key):
                value = str(e.get(name))
                if key == "boq_items":
                    out.items[value.lower()] = value
                else:
                    out.entries.setdefault(value.lower(), value)
                if key == "rooms" and e.get("name"):
                    out.names.setdefault(str(e["name"]).lower(), []).append(value)
        out.lines = set(self._lines)
        for d in self._drawings():
            out.drawings[d["id"].lower()] = d["id"]
            reading = self._reading(d["id"])
            geometry = reading.geometry if reading else None
            if geometry is None:
                continue
            for shape in (*geometry.spaces, *geometry.openings):
                out.shapes.setdefault(shape.id.upper(), []).append(d["id"])
        return out

    # -- lookups ---------------------------------------------------------------------------------

    def look(self, lookup: ai.Lookup) -> ai.Found:
        try:
            return getattr(self, f"_look_{lookup.lookup}")(lookup)
        except (KeyError, ValueError, TypeError) as exc:  # pragma: no cover - a reader's slip
            log.warning("copilot lookup %s failed: %s", lookup.lookup, exc)
            return ai.Found(lookup=lookup, title=lookup.words(), error="it could not be read")

    def _lines_from(self, ids: set[str]) -> list[MeasurementLine]:
        return [ln for ln in self._lines.values() if ids & set(ln.sources)]

    def _look_entry(self, lookup: ai.Lookup) -> ai.Found:
        wanted = (lookup.id or "").strip()
        found = self._find(wanted)
        if found is None:
            if _SHAPE.match(wanted.upper()):
                return self._shape(lookup, wanted.upper())
            return ai.Found(lookup=lookup, title=f"entry {wanted}", error=f"no entry {wanted}")
        collection, entry = found
        name = str(entry.get(_KEYS[collection]))
        kind: ai.RefKind = (
            "level" if collection == "levels" else "item" if collection == "boq_items" else "entry"
        )
        if collection == "boq_items":
            return self._look_item(ai.Lookup(lookup="item", id=name))
        ids = {name}
        data: dict[str, Any] = {"collection": collection, "entry": _compact(entry)}
        if collection == "opening_types":
            openings = [
                str(o.get("id")) for o in self._entries("openings") if o.get("type") == name
            ]
            data["openings"] = openings[:60]
            ids |= set(openings)
        if collection == "levels":
            data["rooms"] = [
                str(r.get("id")) for r in self._entries("rooms") if r.get("level") == name
            ][:80]
        where = self.evidence.get(name)
        if where:
            data["read_from"] = {"drawing": where.get("drawing"), "page": where.get("page")}
        lines = self._lines_from(ids)
        data["lines"] = [_line(ln) for ln in lines[:SENT_LINES]]
        if len(lines) > SENT_LINES:
            data["more_lines"] = len(lines) - SENT_LINES
        rule_refs = [r for ln in lines for r in ln.rule_refs]
        if collection in ("openings", "opening_types") and self.rules is not None:
            rule_refs += [r for r in self.rules.rule_refs() if _OPENING_RULES.search(r)]
        data["rules"] = self._rules_of(rule_refs)
        data["findings"] = self._findings_on(targets=ids)
        refs = [ai.Ref(ref=name, kind=kind)]
        refs += [ai.Ref(ref=ln.id, kind="line") for ln in lines[:SENT_LINES]]
        refs += [ai.Ref(ref=i, kind="entry") for i in ids - {name}]
        if where and where.get("drawing"):
            refs.append(ai.Ref(ref=where["drawing"], kind="drawing"))
        table = ai.Table(
            columns=["Field", "Value"],
            rows=[[k, _cell(v)] for k, v in _compact(entry).items()],
        )
        return ai.Found(
            lookup=lookup,
            title=f"{_WORDS[collection]} {name}",
            data=data,
            refs=refs,
            table=table,
        )

    def _shape(self, lookup: ai.Lookup, wanted: str) -> ai.Found:
        out = []
        refs: list[ai.Ref] = []
        for d in self._drawings():
            reading = self._reading(d["id"])
            geometry = reading.geometry if reading else None
            if geometry is None:
                continue
            for space in geometry.spaces:
                if space.id == wanted:
                    out.append(
                        {
                            "drawing": d["id"],
                            "file": f"{d.get('filename')} page {int(d.get('page', 0)) + 1}",
                            "space": space.id,
                            "name": space.name,
                            "size_mm": f"{space.length_mm} x {space.breadth_mm}",
                        }
                    )
                    refs.append(ai.Ref(ref=wanted, kind="shape", drawing=d["id"]))
            for op in geometry.openings:
                if op.id == wanted:
                    out.append(
                        _compact(
                            {
                                "drawing": d["id"],
                                "file": f"{d.get('filename')} page {int(d.get('page', 0)) + 1}",
                                "opening": op.id,
                                "tag": op.tag,
                                "width_mm": op.width_mm,
                                "wall": op.wall,
                                "spaces": op.spaces,
                            }
                        )
                    )
                    refs.append(ai.Ref(ref=wanted, kind="shape", drawing=d["id"]))
        if not out:
            return ai.Found(
                lookup=lookup, title=f"entry {wanted}", error=f"no {wanted} on a drawing"
            )
        return ai.Found(
            lookup=lookup,
            title=f"{wanted} on the drawings",
            data={"shapes": out[:4]},
            refs=refs + [ai.Ref(ref=s["drawing"], kind="drawing") for s in out[:4]],
        )

    def _look_item(self, lookup: ai.Lookup) -> ai.Found:
        code = (lookup.id or "").strip()
        found = self._find(code, "boq_items")
        if found is None:
            return ai.Found(lookup=lookup, title=f"item {code}", error=f"no BOQ item {code}")
        entry = found[1]
        code = str(entry.get("code"))
        data: dict[str, Any] = {"item": _compact(entry)}
        measured = self._items.get(code)
        lines: list[MeasurementLine] = []
        if measured is None:
            data["takeoff"] = (
                "the takeoff cannot run yet" if self.result is None else "not measured"
            )
        else:
            lines = list(measured.lines)
            data["total"] = quantity_text(measured.total)
            data["by_level"] = {k: quantity_text(v) for k, v in measured.level_totals.items()}
            if measured.group_totals:
                data["by_group"] = {k: str(v) for k, v in measured.group_totals.items()}
            data["status"] = measured.status.value
            data["lines"] = [_line(ln) for ln in lines[:SENT_LINES]]
            if len(lines) > SENT_LINES:
                data["more_lines"] = len(lines) - SENT_LINES
            data["rules"] = self._rules_of([r for ln in lines for r in ln.rule_refs])
        data["findings"] = self._findings_on(items={code})
        refs = [ai.Ref(ref=code, kind="item")]
        refs += [ai.Ref(ref=ln.id, kind="line") for ln in lines[:SENT_LINES]]
        refs += [ai.Ref(ref=s, kind="entry") for ln in lines[:SENT_LINES] for s in ln.sources]
        return ai.Found(
            lookup=lookup,
            title=f"Item {code}",
            data=data,
            refs=list({r.ref: r for r in refs}.values()),
            table=_lines_table(lines) if lines else None,
        )

    def _look_line(self, lookup: ai.Lookup) -> ai.Found:
        wanted = (lookup.id or "").strip().upper()
        m = re.fullmatch(r"ML-?(\d{1,5})", wanted)
        ln = self._lines.get(f"ML-{int(m.group(1)):05d}") if m else None
        if ln is None:
            why = "the takeoff cannot run yet" if self.result is None else f"no line {wanted}"
            return ai.Found(lookup=lookup, title=f"line {wanted}", error=why)
        item = self._find(ln.item_code, "boq_items")
        sources = []
        for s in ln.sources[:8]:
            found = self._find(s)
            if found is not None:
                sources.append({"collection": found[0], **_compact(found[1])})
        data = {
            "line": _line(ln),
            "item": _compact(
                {
                    k: (item[1].get(k) if item else None)
                    for k in ("code", "unit", "calculator", "finish")
                }
            ),
            "sources": sources,
            "rules": self._rules_of(ln.rule_refs),
            "findings": self._findings_on(targets=set(ln.sources)),
        }
        refs = [ai.Ref(ref=ln.id, kind="line"), ai.Ref(ref=ln.item_code, kind="item")]
        refs += [ai.Ref(ref=s, kind="entry") for s in ln.sources]
        table = ai.Table(
            columns=["Field", "Value"], rows=[[k, _cell(v)] for k, v in _line(ln).items()]
        )
        return ai.Found(lookup=lookup, title=f"Line {ln.id}", data=data, refs=refs, table=table)

    def _rows(self, collection: str) -> tuple[list[dict[str, Any]], list[ai.Ref | None], set[str]]:
        """The rows of a collection, what each opens, and the fields a filter may name."""
        if collection == "lines":
            rows = []
            for ln in self._lines.values():
                row = _line(ln)
                row["source"] = ln.sources
                rows.append(row)
            return rows, [ai.Ref(ref=r["ref"], kind="line") for r in rows], _LINE_FIELDS
        if collection == "findings":
            rows = [
                {
                    "severity": f.severity,
                    "code": f.code,
                    "text": f.text,
                    "target": f.targets,
                    "item": f.items,
                }
                for f in sorted(self.checked.findings, key=lambda f: _SEVERITY[f.severity])
            ]
            return rows, [None] * len(rows), _FINDING_FIELDS
        if collection == "drawings":
            rows = [
                {
                    "id": d["id"],
                    "file": f"{d.get('filename')} page {int(d.get('page', 0)) + 1}",
                    "page": int(d.get("page", 0)) + 1,
                    "kind": d.get("kind"),
                    "level": applied_levels(d),
                    "revision": d.get("revision", 1),
                    "applied": bool(applied_levels(d)),
                }
                for d in self._drawings()
            ]
            return rows, [ai.Ref(ref=r["id"], kind="drawing") for r in rows], _DRAWING_FIELDS
        key = _KEYS[collection]
        rows = [_compact(e) for e in self._entries(collection)]
        kind: ai.RefKind = (
            "level" if collection == "levels" else "item" if collection == "boq_items" else "entry"
        )
        opens: list[ai.Ref | None] = [ai.Ref(ref=str(r.get(key)), kind=kind) for r in rows]
        cls = _CLASSES.get(collection)
        fields = set(cls.model_fields) if cls is not None else {k for r in rows for k in r}
        return rows, opens, fields

    def _look_list(self, lookup: ai.Lookup) -> ai.Found:
        collection = (lookup.collection or "").strip().lower()
        title = f"List: {lookup.words()}"
        if collection not in ai.COLLECTIONS:
            return ai.Found(
                lookup=lookup,
                title=title,
                error=f"no collection {collection!r}; one of {', '.join(ai.COLLECTIONS)}",
            )
        rows, opens, fields = self._rows(collection)
        for w in lookup.where:
            head = w.field.split(".")[0]
            if head not in fields and not (collection == "rooms" and head == "finishes"):
                return ai.Found(
                    lookup=lookup,
                    title=title,
                    error=(
                        f"{collection} have no field {w.field}; fields: {', '.join(sorted(fields))}"
                    ),
                )
        kept = [
            (row, ref)
            for row, ref in zip(rows, opens, strict=True)
            if all(_matches(_get(row, w.field), w.op, w.value) for w in lookup.where)
        ]
        columns = list(_COLUMNS[collection])
        for w in lookup.where:
            if w.field not in columns:
                columns.append(w.field)
        sent = [
            {c: _get(row, c) for c in columns if _get(row, c) not in (None, "", [], {})}
            for row, _ in kept[:SENT_ROWS]
        ]
        data = {
            "collection": collection,
            "where": [w.model_dump(exclude_none=True) for w in lookup.where],
            "count": len(kept),
            "rows": sent,
        }
        if len(kept) > SENT_ROWS:
            data["rows_not_sent"] = len(kept) - SENT_ROWS
        table = ai.Table(
            columns=columns,
            rows=[[_cell(_get(row, c)) for c in columns] for row, _ in kept[:SHOWN_ROWS]],
            opens=[ref for _, ref in kept[:SHOWN_ROWS]],
            more=max(len(kept) - SHOWN_ROWS, 0),
        )
        refs = [ref for _, ref in kept[:SENT_ROWS] if ref is not None]
        return ai.Found(lookup=lookup, title=title, data=data, refs=refs, table=table)

    def _look_rules(self, lookup: ai.Lookup) -> ai.Found:
        title = f"Rules: {lookup.topic or 'all'}"
        if self.rules is None:
            return ai.Found(
                lookup=lookup, title=title, error="the model names no packaged rule set"
            )
        topic = re.sub(r"\s+", "_", (lookup.topic or "").strip().lower())
        refs = [r for r in self.rules.rule_refs() if not r.startswith("amounts")]
        wanted = [r for r in refs if not topic or topic in r or topic.rstrip("s") in r]
        rules = self._rules_of(wanted[:60])
        data = {"rule_set": self.rules.ref, "status": self.rules.status, "rules": rules}
        table = ai.Table(
            columns=["Rule", "Value", "Source"],
            rows=[[r["ref"], r["value"], r["citation"]] for r in rules],
        )
        return ai.Found(
            lookup=lookup,
            title=title,
            data=data,
            refs=[ai.Ref(ref=r["ref"], kind="rule") for r in rules],
            table=table,
        )

    def _look_findings(self, lookup: ai.Lookup) -> ai.Found:
        found = sorted(self.checked.findings, key=lambda f: _SEVERITY[f.severity])
        rows = [
            {
                "severity": f.severity,
                "code": f.code,
                "text": f.text,
                "targets": f.targets[:8],
                "items": f.items[:8],
            }
            for f in found[:SENT_ROWS]
        ]
        data = {"findings": rows, "not_checked": self.checked.not_checked[:10]}
        table = ai.Table(
            columns=["Severity", "Code", "Finding"],
            rows=[[f.severity, f.code, f.text] for f in found[:SHOWN_ROWS]],
            opens=[ai.Ref(ref=f.code, kind="finding") for f in found[:SHOWN_ROWS]],
        )
        refs = [ai.Ref(ref=f.code, kind="finding") for f in found]
        refs += [ai.Ref(ref=t, kind="entry") for f in found for t in f.targets if self._find(t)]
        refs += [ai.Ref(ref=i, kind="item") for f in found for i in f.items]
        return ai.Found(
            lookup=lookup, title="The check before issue", data=data, refs=refs, table=table
        )

    def _look_changes(self, lookup: ai.Lookup) -> ai.Found:
        title = "Changes since the latest baseline"
        if self.result is None:
            return ai.Found(lookup=lookup, title=title, error="the takeoff cannot run yet")
        frozen = next(
            (b for b in self._store.list_baselines("project", self._pid) if "broken" not in b), None
        )
        if frozen is None:
            return ai.Found(lookup=lookup, title=title, error="no baseline is frozen yet")
        changes = compare(self._store.baseline("project", self._pid, frozen["id"]), self.result)
        items = [
            _compact(
                {
                    "item": c.code,
                    "change": c.change,
                    "baseline_total": None if c.baseline_total is None else str(c.baseline_total),
                    "total": None if c.total is None else str(c.total),
                    "difference": None if c.difference is None else str(c.difference),
                    "lines_changed": c.lines_changed,
                }
            )
            for c in changes.items
            if c.change != "unchanged"
        ]
        lines = [
            _compact(
                {
                    "ref": c.ref or c.baseline_ref,
                    "item": c.item_code,
                    "level": c.level,
                    "change": c.change,
                    "baseline_quantity": None
                    if c.baseline_quantity is None
                    else str(c.baseline_quantity),
                    "quantity": None if c.quantity is None else str(c.quantity),
                    "what": c.what,
                }
            )
            for c in changes.lines[:SENT_ROWS]
        ]
        data = {
            "baseline": changes.baseline_label,
            "frozen": f"{changes.baseline_created_at:%Y-%m-%d}",
            "counts": changes.counts,
            "items": items[:SENT_ROWS],
            "lines": lines,
        }
        table = ai.Table(
            columns=["Item", "Change", "Baseline", "Now", "Difference"],
            rows=[
                [
                    i["item"],
                    i["change"],
                    i.get("baseline_total", ""),
                    i.get("total", ""),
                    i.get("difference", ""),
                ]
                for i in items[:SHOWN_ROWS]
            ],
            opens=[ai.Ref(ref=i["item"], kind="item") for i in items[:SHOWN_ROWS]],
        )
        refs = [ai.Ref(ref=i["item"], kind="item") for i in items]
        refs += [ai.Ref(ref=ln["ref"], kind="line") for ln in lines if ln.get("ref")]
        return ai.Found(lookup=lookup, title=title, data=data, refs=refs, table=table)

    def _look_drawing(self, lookup: ai.Lookup) -> ai.Found:
        wanted = (lookup.id or "").strip().lower()
        entry = next((d for d in self._drawings() if d["id"].lower() == wanted), None)
        if entry is None:
            return ai.Found(
                lookup=lookup, title=f"drawing {lookup.id}", error=f"no drawing {lookup.id}"
            )
        did = entry["id"]
        data: dict[str, Any] = {
            "id": did,
            "file": f"{entry.get('filename')} page {int(entry.get('page', 0)) + 1}",
            "kind": entry.get("kind"),
            "revision": entry.get("revision", 1),
            "applied_to": ", ".join(applied_levels(entry)) or None,
        }
        reading = self._reading(did)
        rows: list[list[str]] = []
        refs = [ai.Ref(ref=did, kind="drawing")]
        if reading is not None:
            data["title"] = (
                reading.title_block.model_dump(exclude_none=True)
                if getattr(reading, "title_block", None)
                else None
            )
            geometry = reading.geometry
            if geometry is not None:
                spaces = [
                    _compact(
                        {"id": s.id, "name": s.name, "size_mm": f"{s.length_mm} x {s.breadth_mm}"}
                    )
                    for s in geometry.spaces
                ]
                openings = [
                    _compact({"id": o.id, "tag": o.tag, "width_mm": o.width_mm, "wall": o.wall})
                    for o in geometry.openings
                ]
                data["spaces"] = spaces[:SENT_ROWS]
                data["openings"] = openings[:SENT_ROWS]
                rows = [[s["id"], s.get("name", ""), s["size_mm"]] for s in spaces]
                rows += [[o["id"], o.get("tag", ""), f"{o['width_mm']} wide"] for o in openings]
                refs += [ai.Ref(ref=s["id"], kind="shape", drawing=did) for s in spaces]
                refs += [ai.Ref(ref=o["id"], kind="shape", drawing=did) for o in openings]
        table = ai.Table(
            columns=["Shape", "Name or tag", "Size"],
            rows=rows[:SHOWN_ROWS],
            opens=[ai.Ref(ref=r[0], kind="shape", drawing=did) for r in rows[:SHOWN_ROWS]],
            more=max(len(rows) - SHOWN_ROWS, 0),
        )
        return ai.Found(
            lookup=lookup, title=f"Drawing {did}", data=_compact(data), refs=refs, table=table
        )

    # -- changes ---------------------------------------------------------------------------------

    def change(self, raw: dict[str, Any], question: str) -> ai.Change | str:
        op = str(raw.get("op") or "")
        why = str(raw.get("why") or "")[:300]
        try:
            if op == "set":
                return self._set(raw, why)
            if op == "set_where":
                return self._set_where(raw, why)
            if op in ("name_space", "tag_opening"):
                return self._on_drawing(raw, op, why)
        except (KeyError, ValueError, TypeError) as exc:  # pragma: no cover - a checker's slip
            log.warning("copilot change %s could not be checked: %s", op, exc)
            return "BuildMetric could not check it"
        return "not a change BuildMetric can make"

    def _set(self, raw: dict[str, Any], why: str) -> ai.Change | str:
        collection = str(raw.get("collection") or "").strip().lower()
        target = str(raw.get("target") or "").strip()
        name = str(raw.get("field") or "").strip()
        text = str(raw.get("value") if raw.get("value") is not None else "").strip()
        if not collection:
            found = self._find(target)
            if found is None:
                return f"{target} is not in the model"
            collection = found[0]
        if collection not in ai.EDITABLE:
            if collection in _KEYS:
                return f"{collection} are not changed through the copilot: change them on their tab"
            return f"the model has no {collection!r}"
        found = self._find(target, collection)
        if found is None:
            return f"{target} is not among the {collection}"
        entry = found[1]
        cls = _CLASSES[collection]
        if name.startswith("finishes.") and collection == "rooms":
            kind = name.split(".", 1)[1]
            if kind not in building.ROOM_CALCULATORS:
                return (
                    f"a room has no finish {kind!r}; one of {', '.join(building.ROOM_CALCULATORS)}"
                )
            before = (entry.get("finishes") or {}).get(kind)
            value: Any = None if text.lower() in ("", "none", "null", "not set") else text[:80]
        else:
            if name not in cls.model_fields:
                entries = _OF_TYPE.get(collection)
                if entries and name in _CLASSES[entries].model_fields and name not in _FIXED:
                    of_type = {"field": "type", "op": "is", "value": str(entry.get("tag"))}
                    return self._set_where(
                        {**raw, "collection": entries, "field": name, "where": [of_type]}, why
                    )
                return f"{_WORDS[collection].lower()}s have no field {name!r}{_has_it(name)}"
            if name in _FIXED:
                return f"{name} is not changed through the copilot"
            info = cls.model_fields[name]
            kind, many = _base(info.annotation)
            if kind is None or not _scalar(kind):
                return f"{name} is changed on its tab, not through the copilot"
            try:
                value = _parse(text, info, many)
            except (ValidationError, ValueError) as exc:
                return f"{text!r} is not a value {name} can take ({_first(exc)})"
            before = entry.get(name)
        if value == before:
            return f"it is {_say(value, name)} already"
        changed = _with(entry, name, value)
        try:
            cls.model_validate(entry)
        except ValidationError:
            pass  # a draft entry, still to be completed: the field alone was checked
        else:
            try:
                cls.model_validate(changed)
            except ValidationError as exc:
                return f"the {_WORDS[collection].lower()} would not be valid ({_first(exc)})"
        warnings = []
        low, high = PLAUSIBLE_MM.get(collection, {}).get(name, (None, None))
        if isinstance(value, int) and low is not None and not low <= value <= high:
            warnings.append(f"{value} mm is unusual for this ({low}-{high} mm is usual)")
        if name.startswith("finishes.") and value is not None:
            kind = name.split(".", 1)[1]
            if not any(
                i.get("calculator") == kind and i.get("finish") == value
                for i in self._entries("boq_items")
            ):
                warnings.append(f"no BOQ item measures {kind} in {value!r} yet")
        key = str(entry.get(_KEYS[collection]))
        return ai.Change(
            op="set",
            collection=collection,
            target=key,
            field=name,
            before=before,
            value=value,
            text=(
                f"{_WORDS[collection]} {key}: {_words(name)} "
                f"{_say(before, name)} -> {_say(value, name)}"
            ),
            why=why,
            warnings=warnings,
        ).keyed()

    def _set_where(self, raw: dict[str, Any], why: str) -> ai.Change | str:
        """The same field of every entry the filter selects: the filter run here, by code, and
        each entry checked as a change of its own (``_set``)."""
        collection = str(raw.get("collection") or "").strip().lower()
        name = str(raw.get("field") or "").strip()
        if collection not in ai.EDITABLE:
            if collection in _KEYS:
                return f"{collection} are not changed through the copilot: change them on their tab"
            return f"the model has no {collection!r}" if collection else "name the collection"
        given = raw.get("where")
        if not isinstance(given, list) or not given:
            return "a change of several entries needs a filter saying which ones"
        try:
            where = [ai.Where.model_validate(w) for w in given]
        except (ValidationError, TypeError):
            return "its filter is not one BuildMetric can run"
        if len(where) > 3:
            return "at most 3 filters"
        fields = set(_CLASSES[collection].model_fields)
        for w in where:
            head = w.field.split(".")[0]
            if head not in fields and not (collection == "rooms" and head == "finishes"):
                return f"{collection} have no field {w.field}"
        words = _filter_words(where)
        matched = select(self._entries(collection), where)
        plural = _plural(collection)
        if not matched:
            return f"no {plural} where {words}: nothing to change"
        if len(matched) > ai.MAX_BULK:
            return f"{len(matched)} {plural} where {words}: at most {ai.MAX_BULK} at once"
        key = _KEYS[collection]
        made: list[ai.Change] = []
        skipped: list[ai.SetAside] = []
        for entry in matched:
            target = str(entry.get(key))
            one = self._set(
                {
                    "collection": collection,
                    "target": target,
                    "field": name,
                    "value": raw.get("value"),
                },
                why,
            )
            if isinstance(one, str):
                skipped.append(ai.SetAside(text=f"{_WORDS[collection]} {target}", why=one))
            else:
                made.append(one)
        if not made:
            reasons = list(dict.fromkeys(s.why for s in skipped))
            return f"none of the {len(matched)} {plural} where {words} changes: " + "; ".join(
                reasons[:3]
            )
        warned: dict[str, list[str]] = {}
        for c in made:
            for w in c.warnings:
                warned.setdefault(w, []).append(c.target)
        warnings = [
            w
            if len(on) == len(made)
            else f"{w} ({', '.join(on[:5])}{'...' if len(on) > 5 else ''})"
            for w, on in warned.items()
        ]
        value = made[0].value
        return ai.Change(
            op="set_where",
            collection=collection,
            target=f"{plural} where {words}",
            field=name,
            value=value,
            where=where,
            matched=[str(e.get(key)) for e in matched],
            entries=[ai.BulkEntry(target=c.target, before=c.before, text=c.text) for c in made],
            skipped=skipped,
            text=(
                f"{len(made)} {plural if len(made) > 1 else _WORDS[collection].lower()} where "
                f"{words}: {_words(name)} -> {_say(value, name)}"
            ),
            why=why,
            warnings=warnings,
        ).keyed()

    def _on_drawing(self, raw: dict[str, Any], op: str, why: str) -> ai.Change | str:
        target = str(raw.get("target") or "").strip().upper()
        value = str(raw.get("value") or "").strip()
        wanted = str(raw.get("drawing") or "").strip().lower()
        has = [
            d
            for d in self._drawings()
            if (reading := self._reading(d["id"])) is not None
            and reading.geometry is not None
            and any(s.id == target for s in (*reading.geometry.spaces, *reading.geometry.openings))
        ]
        if wanted:
            has = [d for d in has if d["id"].lower() == wanted]
        if not has:
            return f"no drawing has {target}"
        if len(has) > 1:
            ids = ", ".join(d["id"] for d in has)
            return f"{target} is on {len(has)} drawings: name the drawing ({ids})"
        entry = has[0]
        geometry = self._reading(entry["id"]).geometry  # type: ignore[union-attr]
        assert geometry is not None
        where = f"{entry.get('filename')} page {int(entry.get('page', 0)) + 1}"
        if op == "name_space":
            space = next((s for s in geometry.spaces if s.id == target), None)
            if space is None:
                return f"{target} is not a space"
            if space.name:
                return f"it is named {space.name} already: rename it on the Drawings tab"
            if space.point is None:
                return "BuildMetric has no point inside it to name it at"
            if not value or len(value) > 80:
                return "a name of 1 to 80 characters"
            at = (round(space.point[0], 2), round(space.point[1], 2))
            text = f"{where}: name space {target} {value}"
        else:
            opening = next((o for o in geometry.openings if o.id == target), None)
            if opening is None:
                return f"{target} is not an opening"
            if opening.tag:
                return f"it is tagged {opening.tag} already: retag it on the Drawings tab"
            x0, y0, x1, y1 = opening.bbox
            at = (round((x0 + x1) / 2, 2), round((y0 + y1) / 2, 2))
            try:
                TagOpening(at=[at], tag=value)
            except ValidationError:
                return f"{value!r} is not a tag a drawing can hold"
            text = f"{where}: tag opening {target} {value}"
        return ai.Change(
            op=op,  # type: ignore[arg-type]
            target=target,
            value=value,
            text=text,
            why=why,
            drawing=entry["id"],
            page=int(entry.get("page", 0)),
            revision=int(entry.get("revision", 1)),
            at=at,
        ).keyed()


def select(entries: list[dict[str, Any]], where: list[ai.Where]) -> list[dict[str, Any]]:
    """The entries every filter holds for, as a list lookup filters them (``_look_list``)."""
    return [
        e
        for e in entries
        if isinstance(e, dict)
        and all(_matches(_get(_compact(e), w.field), w.op, w.value) for w in where)
    ]


def _filter_words(where: list[ai.Where]) -> str:
    return " and ".join(
        f"{w.field} {w.op.replace('_', ' ')}{f' {w.value}' if w.value else ''}" for w in where
    )


def _has_it(name: str) -> str:
    """Which entries have a field the asked ones have not; empty when none has."""
    having = [_plural(c) for c in ai.EDITABLE if name in _CLASSES[c].model_fields]
    return f": {_and(having)} have it" if having and name not in _FIXED else ""


def _and(words: list[str]) -> str:
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


def _plural(collection: str) -> str:
    word = _WORDS[collection].lower()
    return "BOQ items" if collection == "boq_items" else f"{word}s"


def _first(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return plain_message(exc.errors()[0])
    return str(exc)


def _parse(text: str, info: Any, many: bool) -> Any:
    """A value as the field takes it (sizes in mm); the field's own constraints apply."""
    kind = Annotated[(info.annotation, *info.metadata)] if info.metadata else info.annotation
    adapter: TypeAdapter[Any] = TypeAdapter(kind)
    if text.lower() in ("", "none", "null", "not set", "clear"):
        candidate: Any = None
    elif many:
        candidate = [_plain(part) for part in re.split(r"\s*,\s*|\s+and\s+", text) if part]
    else:
        candidate = _plain(text)
    return adapter.dump_python(adapter.validate_python(candidate), mode="json")


def _plain(text: str) -> Any:
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(mm)?", text.strip())
    if m:
        number = Decimal(m.group(1))
        return int(number) if number == number.to_integral_value() else str(number)
    if re.fullmatch(r"-?\d+(?:\.\d+)?\s*(m|cm|metres?|meters?)", text.strip()):
        raise ValueError("give sizes in mm")
    return text.strip()


def _with(entry: dict[str, Any], name: str, value: Any) -> dict[str, Any]:
    out = dict(entry)
    if name.startswith("finishes."):
        kind = name.split(".", 1)[1]
        finishes = dict(out.get("finishes") or {})
        if value is None:
            finishes.pop(kind, None)
        else:
            finishes[kind] = value
        out["finishes"] = finishes
    elif value is None:
        out.pop(name, None)
    else:
        out[name] = value
    return out


def _value_now(entry: dict[str, Any], name: str) -> Any:
    if name.startswith("finishes."):
        return (entry.get("finishes") or {}).get(name.split(".", 1)[1])
    return entry.get(name)


# -- applying, on a person's click ---------------------------------------------------------------


@dataclass
class Applied:
    applied: list[str] = field(default_factory=list)
    #: key -> why not
    refused: dict[str, str] = field(default_factory=dict)
    model_changed: bool = False
    drawings: list[str] = field(default_factory=list)


def _note(change: ai.Change, question: str) -> str:
    asked = " ".join(question.split())[:120]
    name = change.field or ""
    text = (
        f"Changed through the copilot: {_words(name)} {_say(change.value, name)} "
        f'(was {_say(change.before, name)}), asked "{asked}": check it'
    )
    return text.replace("|", "/")[:_NOTE_CHARS]


def _bulk_note(change: ai.Change, entry: ai.BulkEntry, question: str) -> str:
    asked = " ".join(question.split())[:120]
    name = change.field or ""
    text = (
        f"Changed through the copilot, one of {len(change.entries)} {change.target}: "
        f"{_words(name)} {_say(change.value, name)} (was {_say(entry.before, name)}), "
        f'asked "{asked}": check it'
    )
    return text.replace("|", "/")[:_NOTE_CHARS]


def _apply_where(model: dict[str, Any], c: ai.Change, question: str) -> str | None:
    """Applies a change over a filter to ``model``, whole or not at all: why not, or None."""
    assert c.collection is not None and c.field is not None
    key = _KEYS[c.collection]
    entries = model.get(c.collection) or []
    now = [str(e.get(key)) for e in select(entries, c.where)]
    if now != c.matched:
        return (
            f"the filter selects {len(now)} {_plural(c.collection)} now, not the "
            f"{len(c.matched)} proposed: ask again"
        )
    by_id = {str(e.get(key)): i for i, e in enumerate(entries) if isinstance(e, dict)}
    for one in c.entries:
        at = by_id.get(one.target)
        if at is None:
            return f"{one.target} is no longer in the model: ask again"
        value = _value_now(entries[at], c.field)
        if value != one.before:
            return (
                f"{one.target} is {_say(value, c.field)} now, not "
                f"{_say(one.before, c.field)}: ask again"
            )
    for one in c.entries:
        at = by_id[one.target]
        changed = _with(entries[at], c.field, c.value)
        notes.add(changed, _bulk_note(c, one, question))
        entries[at] = changed
    return None


def apply_changes(store: Store, pid: str, changes: list[ai.Change], question: str) -> Applied:
    """Applies the changes a person chose, each only if its entry is as it was when proposed (a
    change over a filter: only if every entry it changes is, and the filter selects the same)."""
    out = Applied()
    with store.changing(pid):
        model = store.model(pid)
        done: list[ai.Change] = []
        for c in changes:
            if c.op == "set_where" and c.collection is not None and c.field is not None:
                why = _apply_where(model, c, question)
                if why is None:
                    done.append(c)
                else:
                    out.refused[c.key] = why
                continue
            if c.op != "set" or c.collection is None or c.field is None:
                continue
            key = _KEYS[c.collection]
            entries = model.get(c.collection) or []
            at = next(
                (
                    i
                    for i, e in enumerate(entries)
                    if isinstance(e, dict) and str(e.get(key)) == c.target
                ),
                None,
            )
            if at is None:
                out.refused[c.key] = f"{c.target} is no longer in the model"
                continue
            now = _value_now(entries[at], c.field)
            if now != c.before:
                out.refused[c.key] = (
                    f"it is {_say(now, c.field)} now, not {_say(c.before, c.field)}: ask again"
                )
                continue
            changed = _with(entries[at], c.field, c.value)
            notes.add(changed, _note(c, question))
            entries[at] = changed
            done.append(c)
        if done:
            entries = sum(len(c.entries) if c.op == "set_where" else 1 for c in done)
            store.save_model(pid, model, reason=f"Copilot changes applied: {entries}")
            out.model_changed = True
            out.applied += [c.key for c in done]
    by_proposal = {
        _proposal(c).keyed().key: c for c in changes if c.op in ("name_space", "tag_opening")
    }
    if by_proposal:
        accepted = accept(
            store,
            pid,
            [_proposal(c).keyed() for c in by_proposal.values()],
            note=lambda _p, what: f"{notes.FROM_DRAWING} (asked of the copilot): check the {what}",
            reason="Copilot changes applied on a drawing",
        )
        out.applied += [by_proposal[key].key for key in accepted.accepted]
        for refused in accepted.refused:
            out.refused[by_proposal[refused.key].key] = refused.why
        out.drawings += accepted.drawings
    if out.applied:
        texts = [c.text for c in changes if c.key in out.applied]
        store.audit(pid, "Copilot changes applied", texts[:50])
    return out


def _proposal(c: ai.Change) -> Proposal:
    """A name or a tag as Prepare proposes one, to go onto the drawing the same way."""
    kind = "space_name" if c.op == "name_space" else "opening_tag"
    value = {"at": list(c.at or (0, 0)), ("name" if kind == "space_name" else "tag"): c.value}
    return Proposal(
        kind=kind,
        text=c.text,
        value=value,
        drawing=c.drawing,
        page=c.page,
        revision=c.revision,
        targets=[c.target],
    )


# -- the conversations, and the worker that answers ----------------------------------------------


class CopilotBusy(RuntimeError):
    """A question of this project is being answered already."""


@dataclass
class _Job:
    pid: str
    cid: str
    tid: str
    question: str
    history: list[ai.Turn]
    gateway: Gateway


class Copilot:
    """Answers questions one at a time, in a thread of its own, and keeps the conversations."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._changed = threading.Condition()
        self._queue: list[_Job] = []
        self._live: set[tuple[str, str, str]] = set()
        self._thread: threading.Thread | None = None

    # -- the conversations -----------------------------------------------------------------------

    def conversations(self, pid: str) -> list[dict[str, Any]]:
        return self._store.copilot_conversations(pid)[:MAX_CONVERSATIONS]

    def conversation(self, pid: str, cid: str) -> dict[str, Any]:
        found = self._store.copilot_conversation(pid, cid)
        if found is None:
            raise NotFound(f"conversation {cid}")
        for turn in found["turns"]:
            if turn.get("status") == "asking" and (pid, cid, turn["id"]) not in self._live:
                turn["status"] = "interrupted"
                turn["message"] = "BuildMetric stopped while the AI was asked: ask again."
        return found

    def asking(self, pid: str) -> bool:
        with self._changed:
            return any(job[0] == pid for job in self._live)

    def ask(
        self, pid: str, cid: str | None, question: str, by: str | None, gateway: Gateway
    ) -> dict[str, Any]:
        with self._lock:
            if self.asking(pid):
                raise CopilotBusy("The copilot is still answering a question of this project.")
            conversation = None if cid is None else self._store.copilot_conversation(pid, cid)
            if cid is not None and conversation is None:
                raise NotFound(f"conversation {cid}")
            if conversation is None:
                stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
                conversation = {
                    "id": f"{stamp}-{secrets.token_hex(3)}",
                    "started": _now(),
                    "by": by,
                    "title": " ".join(question.split())[:80],
                    "turns": [],
                }
            turns = conversation["turns"]
            if len(turns) >= MAX_TURNS:
                raise CopilotBusy("This conversation is full: start a new one.")
            history = [
                ai.Turn(question=t["question"], answer=t.get("answer") or "")
                for t in turns
                if t.get("status") == "answered"
            ]
            tid = f"t{len(turns) + 1}"
            turns.append(
                {"id": tid, "question": question, "by": by, "at": _now(), "status": "asking"}
            )
            self._store.save_copilot_conversation(pid, conversation)
            with self._changed:
                self._live.add((pid, conversation["id"], tid))
                self._queue.append(_Job(pid, conversation["id"], tid, question, history, gateway))
                if self._thread is None or not self._thread.is_alive():
                    self._thread = threading.Thread(
                        target=self._work, name="buildmetric-copilot", daemon=True
                    )
                    self._thread.start()
                self._changed.notify_all()
        return conversation

    def decide(self, pid: str, cid: str, keys: list[str], apply: bool, by: str | None) -> Applied:
        """Applies or dismisses proposed changes (a person's click)."""
        with self._lock:
            conversation = self.conversation(pid, cid)
            chosen: list[tuple[dict[str, Any], dict[str, Any]]] = []
            for turn in conversation["turns"]:
                for change in turn.get("changes") or []:
                    if change["key"] in keys:
                        chosen.append((turn, change))
            missing = set(keys) - {c["key"] for _, c in chosen}
            if missing:
                raise NotFound("a change that is not in this conversation")
            out = Applied()
            todo = [(t, c) for t, c in chosen if c.get("status") == "proposed"]
            for _, c in chosen:
                if c.get("status") != "proposed":
                    out.refused[c["key"]] = f"it was {c.get('status')} already"
            if apply:
                by_turn: dict[str, list[ai.Change]] = {}
                questions: dict[str, str] = {}
                for t, c in todo:
                    by_turn.setdefault(t["id"], []).append(ai.Change.model_validate(c))
                    questions[t["id"]] = t["question"]
                for tid, changes in by_turn.items():
                    done = apply_changes(self._store, pid, changes, questions[tid])
                    out.applied += done.applied
                    out.refused.update(done.refused)
                    out.model_changed |= done.model_changed
                    out.drawings += done.drawings
            stamp = {"at": _now(), "by": by}
            for _, c in todo:
                if not apply:
                    c["status"], c["decided"] = "dismissed", stamp
                elif c["key"] in out.applied:
                    c["status"], c["decided"] = "applied", stamp
                elif c["key"] in out.refused:
                    c["status"], c["decided"] = "refused", {**stamp, "why": out.refused[c["key"]]}
            fresh = self._store.copilot_conversation(pid, cid) or conversation
            changes_now = {
                c["key"]: c for t in conversation["turns"] for c in t.get("changes") or []
            }
            for turn in fresh["turns"]:
                for c in turn.get("changes") or []:
                    if c["key"] in changes_now:
                        c.update(changes_now[c["key"]])
            self._store.save_copilot_conversation(pid, fresh)
            if not apply and todo:
                self._store.audit(
                    pid, "Copilot changes dismissed", [c["text"] for _, c in todo][:50]
                )
        return out

    # -- the worker ------------------------------------------------------------------------------

    def wait(self, pid: str, timeout: float = 15.0) -> bool:
        """Until no question of the project is being answered (for the tests)."""
        end = datetime.now(UTC).timestamp() + timeout
        with self._changed:
            while any(job[0] == pid for job in self._live):
                left = end - datetime.now(UTC).timestamp()
                if left <= 0:
                    return False
                self._changed.wait(left)
        return True

    def _next(self) -> _Job | None:
        with self._changed:
            if not self._queue:
                self._thread = None
                return None
            return self._queue.pop(0)

    def _work(self) -> None:
        while (job := self._next()) is not None:
            record: dict[str, Any]
            try:
                desk = StoreDesk(self._store, job.pid)
                found = ai.answer(job.question, job.history, desk, job.gateway)
                record = {"status": "answered", **found.model_dump(mode="json")}
            except DailyLimit as exc:
                record = {"status": "failed", "message": f"{str(exc).capitalize()}."}
            except AIBusy:
                record = {
                    "status": "failed",
                    "message": "The AI service is busy: ask again in a few minutes.",
                }
            except NotAllowed as exc:
                record = {"status": "failed", "message": f"{exc}."}
            except AIError as exc:
                record = {"status": "failed", "message": f"{str(exc).capitalize()}."}
            except Exception:  # never let one question end the worker
                log.exception("the copilot could not answer")
                record = {"status": "failed", "message": "BuildMetric could not answer this."}
            record["answered_at"] = _now()
            with self._lock:
                try:
                    conversation = self._store.copilot_conversation(job.pid, job.cid)
                    if conversation is not None:
                        for turn in conversation["turns"]:
                            if turn["id"] == job.tid:
                                turn.update(record)
                        self._store.save_copilot_conversation(job.pid, conversation)
                except Exception:  # pragma: no cover - the store failed
                    log.exception("the copilot could not keep an answer")
            with self._changed:
                self._live.discard((job.pid, job.cid, job.tid))
                self._changed.notify_all()


__all__ = ["Applied", "Copilot", "CopilotBusy", "StoreDesk", "apply_changes"]
