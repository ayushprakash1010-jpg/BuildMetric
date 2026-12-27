"""Consultant memory (Phase 5 of the AI engine, though nothing here asks the AI): the conventions
of a design consultant (or a client), learnt from what people accepted on earlier projects and
proposed on the next one.

- ``candidates``: what a project could teach, found by code in what stands checked in it: an entry
  with no open review note (typed by hand, read from the drawing, or accepted from AI or memory and
  its note cleared); layer roles a person set; values of the general notes a person accepted.
  Nothing is remembered until a person ticks it (``remember``);
- ``recalls``: what the project's consultant's memory proposes for it, by code, where the project
  has nothing yet (a type without sizes, a room without a finish, an item without a calculator, a
  layer read in another role, a value its own notes state in words remembered). A recall changes
  nothing until a person accepts it (``accept``), and then it keeps a review note, so the lines
  measured from it stay NEEDS_REVIEW until a person checks it on this project. A rejected recall
  stays rejected;
- ``suggest``: the consultants whose drawings look like this project's (layer names, the letters
  drawing numbers start with). A person chooses; nothing is chosen for them;
- ``covered``: what memory proposes already, so that Prepare and the AI buttons do not ask the
  AI about it (an item, a room name, a layer, the same notes).

Nothing here computes a quantity, sends anything, or marks anything verified.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from buildmetric.ai.gateway import without_prices
from buildmetric.ai.readers import notes as notes_reader
from buildmetric.app.prepare import StoreProject
from buildmetric.app.reading import read_drawing
from buildmetric.app.store import ACTOR, NotFound, Store
from buildmetric.model import notes
from buildmetric.model.building import ROOM_CALCULATORS, unmapped
from buildmetric.model.enums import Provenance
from buildmetric.model.memory import (
    KIND_WORDS,
    MAX_CONVENTIONS,
    MAX_LAYERS,
    MAX_LOG,
    MAX_PREFIXES,
    MAX_SOURCES,
    Consultant,
    Convention,
    Kind,
    LogLine,
    Source,
    Variant,
)

#: The fields remembered of each kind of entry.
TYPE_FIELDS = ("kind", "width_mm", "height_mm", "sill_mm", "leaves")
LEVEL_FIELDS = ("plaster_height_mm", "brick_height_mm", "external_height_mm", "storey_height_mm")
ROOM_FIELDS = (
    *(f"finishes.{c}" for c in ROOM_CALCULATORS),
    "plaster_height_mm",
    "skirting_height_mm",
    "dado_height_mm",
)
BOQ_FIELDS = ("calculator", "finish", "material", "thickness_mm", "kinds")
#: A type's sizes a proposal needs before it can be remembered.
_TYPE_NEEDS = ("kind", "width_mm", "height_mm")
#: A suggested consultant: so many of the project's layer names known, at least, or a prefix.
SUGGEST_LAYERS = 5
SUGGEST_SHARE = 0.5
_PREFIX = re.compile(r"\s*([A-Za-z]{2,8})\s*[/_\-. ]")
_NOTES_WORDS = "in the general notes"
_PROVENANCE_WORDS = {
    Provenance.USER_INPUT.value: "entered by hand",
    Provenance.CAD_TEXT.value: "read from the drawing",
    Provenance.CAD_GEOMETRY.value: "read from the drawing",
    Provenance.SCHEDULE_TABLE.value: "read from the drawing's schedule",
    Provenance.AI_INFERRED.value: "accepted from AI, its review note cleared",
    Provenance.MEMORY.value: "accepted from memory, its review note cleared",
}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _digest(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# -- what is matched -----------------------------------------------------------------------------


def room_name(name: Any) -> str:
    """A room's name as matched: "Toilet-2" and "TOILET 1" are both "TOILET"."""
    words = re.sub(r"[^A-Z0-9]+", " ", str(name or "").upper()).split()
    while len(words) > 1 and words[-1].isdigit():
        words.pop()
    return " ".join(words)


def text(value: Any) -> str:
    """Words as matched: sums of money blanked, case and spacing ignored."""
    return " ".join(without_prices(str(value or "")).upper().split())


def layer(name: Any) -> str:
    return str(name or "").strip().upper()


def tag(value: Any) -> str:
    return str(value or "").strip().upper()


def _words(name: str) -> str:
    return name.removeprefix("finishes.").removesuffix("_mm").replace("_", " ")


def _say_value(name: str, value: Any) -> str:
    return f"{value} mm" if name.endswith("_mm") else str(value)


def say(kind: str, value: dict[str, Any]) -> str:
    """A remembered value in words."""
    if kind == "layer_role":
        return str(value.get("role"))
    if kind == "opening_type":
        out = f"{value.get('kind')} {value.get('width_mm')} x {value.get('height_mm')} mm"
        if value.get("sill_mm") is not None:
            out += f", sill {value['sill_mm']} mm"
        if value.get("leaves"):
            out += f", {value['leaves']} leaf/leaves"
        return out
    if kind in ("room", "level"):
        return _say_value(str(value.get("field")), value.get("value"))
    if kind == "boq_item":
        parts = [str(value.get("calculator"))]
        if value.get("finish"):
            parts.append(f"finish {value['finish']}")
        if value.get("material"):
            parts.append(str(value["material"]))
        parts += [f"{t} mm" for t in value.get("thickness_mm") or []]
        parts += [str(k) for k in value.get("kinds") or []]
        return ", ".join(parts)
    if kind == "notes":
        return "; ".join(f"{_words(v['field'])} {v['mm']} mm" for v in value.get("values") or [])
    return json.dumps(value, ensure_ascii=False)


def _open(entry: dict[str, Any]) -> bool:
    """Whether a review note waits on the entry: it is not checked yet."""
    return bool(notes.parts(entry.get("review_note")))


def _why(entry: dict[str, Any]) -> str:
    return _PROVENANCE_WORDS.get(str(entry.get("provenance")), "in the model, checked")


def _why_field(entry: dict[str, Any]) -> str:
    """A room's or a level's value: set on the project (a drawing never sets one), or accepted
    from AI or memory."""
    if entry.get("provenance") in (Provenance.AI_INFERRED.value, Provenance.MEMORY.value):
        return _why(entry)
    return "set on the project, no review note open"


def _field(entry: dict[str, Any], name: str) -> Any:
    if name.startswith("finishes."):
        return (entry.get("finishes") or {}).get(name.split(".", 1)[1])
    return entry.get(name)


def _set_field(entry: dict[str, Any], name: str, value: Any) -> None:
    if name.startswith("finishes."):
        entry["finishes"] = {**(entry.get("finishes") or {}), name.split(".", 1)[1]: value}
    else:
        entry[name] = value


def _rows(model: dict[str, Any], key: str) -> list[dict[str, Any]]:
    return [e for e in model.get(key) or [] if isinstance(e, dict)]


def _drawings(store: Store, pid: str) -> list[dict[str, Any]]:
    return [d for d in store.meta(pid)["drawings"] if "page" in d]


def _reading(store: Store, pid: str, did: str) -> Any:
    try:
        return store.extraction(pid, did)
    except (NotFound, ValueError):
        return None


def notes_text(store: Store, pid: str, did: str) -> str | None:
    """The words of a drawing's general notes, found by code (as Prepare finds them)."""
    try:
        found = notes_reader.notes_block(StoreProject(store, pid).content(did))
    except (NotFound, ValueError, RuntimeError, OSError):
        return None
    if found is None:
        return None
    return "\n".join(s.text for s in found[1])


# -- what a project could teach ------------------------------------------------------------------


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


CandidateStatus = Literal["new", "same", "differs", "here"]


class Candidate(_Record):
    """A convention a project could teach its consultant, as it stands checked in it."""

    key: str
    convention: str
    kind: Kind
    subject: str
    label: str
    value: dict[str, Any]
    text: str
    #: Where it comes from ("entered by hand", "read from the drawing's schedule").
    why: str
    #: Against the consultant's memory: not in it, the same value, another value, or
    #: remembered from this project already.
    status: CandidateStatus = "new"
    remembered: str | None = None
    projects: int = 0


@dataclass
class _Found:
    convention: str
    kind: Kind
    subject: str
    label: str
    value: dict[str, Any]
    why: str


def _harvest(store: Store, pid: str) -> list[_Found]:
    model = store.model(pid)
    out: list[_Found] = []
    # Layer roles a person set on a drawing (the reader's own guesses are not remembered).
    roles: dict[str, set[str]] = {}
    for d in _drawings(store, pid):
        for name, role in (d.get("profile") or {}).items():
            roles.setdefault(layer(name), set()).add(str(role))
    for name, found in sorted(roles.items()):
        if len(found) == 1 and name:
            (role,) = found
            out.append(
                _Found(
                    f"layer_role:{name}",
                    "layer_role",
                    name,
                    f"Layer {name}",
                    {"role": role},
                    "set by hand in a drawing's layers",
                )
            )
    for t in _rows(model, "opening_types"):
        if _open(t) or not all(t.get(k) not in (None, "") for k in _TYPE_NEEDS):
            continue
        subject = tag(t.get("tag"))
        value = {k: t[k] for k in TYPE_FIELDS if t.get(k) is not None}
        out.append(
            _Found(
                f"opening_type:{subject}",
                "opening_type",
                subject,
                f"Type {subject}",
                value,
                _why(t),
            )
        )
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in _rows(model, "rooms"):
        if r.get("name") and not _open(r) and room_name(r["name"]):
            groups.setdefault(room_name(r["name"]), []).append(r)
    for name, rooms in sorted(groups.items()):
        for f in ROOM_FIELDS:
            values = {json.dumps(_field(r, f)) for r in rooms if _field(r, f) not in (None, "")}
            if len(values) != 1:
                continue  # not set, or rooms of the same name differ in this project
            value = json.loads(values.pop())
            out.append(
                _Found(
                    f"room:{name}:{f}",
                    "room",
                    name,
                    f"Rooms named {name}: {_words(f)}",
                    {"field": f, "value": value},
                    _why_field(rooms[0]),
                )
            )
    for lv in _rows(model, "levels"):
        if _open(lv) or not lv.get("id"):
            continue
        subject = str(lv["id"]).upper()
        for f in LEVEL_FIELDS:
            if lv.get(f) is not None:
                out.append(
                    _Found(
                        f"level:{subject}:{f}",
                        "level",
                        subject,
                        f"Level {subject}: {_words(f)}",
                        {"field": f, "value": lv[f]},
                        _why_field(lv),
                    )
                )
    for item in _rows(model, "boq_items"):
        if _open(item) or unmapped(item) or not text(item.get("description")):
            continue
        subject = f"{item.get('unit')}|{text(item['description'])}"
        value = {k: item[k] for k in BOQ_FIELDS if item.get(k) not in (None, "", [])}
        out.append(
            _Found(
                f"boq_item:{_digest(subject)}",
                "boq_item",
                subject,
                f"Item ({item.get('unit')}) {text(item['description'])[:90]}",
                value,
                "chosen on the BOQ tab, checked",
            )
        )
    out += _harvest_notes(store, pid, model)
    return out


def _accepted_notes(store: Store, pid: str) -> list[tuple[str, dict[str, Any]]]:
    """Values of the general notes a person accepted (from Prepare or from memory): drawing and
    value (where, field, mm, quote)."""
    found: list[tuple[str, dict[str, Any]]] = []
    run = store.ai_run(pid, "prepare")
    decided = store.ai_decisions(pid)
    for p in (run or {}).get("proposals") or []:
        value = p.get("value")
        if p.get("kind") != "note" or not value or not p.get("drawing"):
            continue
        if (decided.get(p.get("key")) or {}).get("decision") != "accepted":
            continue
        quote = next((r[7:] for r in p.get("reasons") or [] if r.startswith("Quote: ")), None)
        if quote:
            found.append((p["drawing"], {**value, "quote": quote}))
    for record in store.memory_decisions(pid).values():
        if record.get("decision") == "accepted" and record.get("kind") == "notes":
            value = record.get("value") or {}
            if record.get("drawing") and value.get("quote"):
                found.append((record["drawing"], value))
    return found


def _harvest_notes(store: Store, pid: str, model: dict[str, Any]) -> list[_Found]:
    by_drawing: dict[str, list[dict[str, Any]]] = {}
    for did, value in _accepted_notes(store, pid):
        targets = _note_entries(model, value["where"])
        # Still in the model as accepted, and its note cleared by a person.
        if any(
            e.get(value["field"]) == value["mm"]
            and not any(_NOTES_WORDS in part for part in notes.parts(e.get("review_note")))
            for e in targets
        ):
            values = by_drawing.setdefault(did, [])
            if all(v["field"] != value["field"] for v in values):
                values.append({k: value[k] for k in ("where", "field", "mm", "quote")})
    out = []
    for did, values in by_drawing.items():
        words = notes_text(store, pid, did)
        if not words:
            continue
        subject = _digest(text(words))
        out.append(
            _Found(
                f"notes:{subject}",
                "notes",
                subject,
                f"General notes beginning {text(words)[:60]!r}",
                {"values": sorted(values, key=lambda v: v["field"])},
                "accepted from the notes, its review note cleared",
            )
        )
    return out


def candidates(store: Store, pid: str, consultant: Consultant | None) -> list[Candidate]:
    out = []
    for f in _harvest(store, pid):
        c = Candidate(
            key=_digest(f.convention, f.value),
            convention=f.convention,
            kind=f.kind,
            subject=f.subject,
            label=f.label,
            value=f.value,
            text=f"{f.label}: {say(f.kind, f.value)}",
            why=f.why,
        )
        held = consultant.conventions.get(f.convention) if consultant else None
        if held is not None:
            c.projects = held.projects()
            same = next((v for v in held.variants if v.value == f.value), None)
            if same is None:
                c.status, c.remembered = "differs", say(f.kind, held.best().value)
            elif any(s.project == pid for s in same.sources):
                c.status = "here"
            else:
                c.status = "same"
        out.append(c)
    return out


# -- consultants ---------------------------------------------------------------------------------


def load(store: Store, mid: str) -> Consultant | None:
    raw = store.consultant(mid)
    if raw is None:
        return None
    try:
        return Consultant.model_validate(raw)
    except ValidationError:
        return None  # edited by hand: it is not read


def new_consultant(name: str) -> Consultant:
    return Consultant(
        id=f"c-{secrets.token_hex(5)}",
        name=" ".join(name.split())[:120],
        created=_now(),
        by=ACTOR.get(),
    )


def _log(c: Consultant, what: str, source: Source | None = None) -> None:
    """``source``: the project the line is about, never named in ``what``."""
    line = LogLine(
        at=_now(),
        by=ACTOR.get(),
        what=what[:300],
        project=source.project if source else None,
        name=source.name if source else None,
    )
    c.log = [*c.log, line][-MAX_LOG:]


#: A line written before the project was kept apart from the words.
_NAMED_IN_WORDS = re.compile(r"(Remembered \d+) from project (.*)", re.S)


def _log_view(c: Consultant, line: LogLine, opens: Any) -> dict[str, Any]:
    """A line of the history for the person asking: the project it is about, and who did it there,
    only when they may open that project, as for the sources of a convention."""
    what, name = line.what, line.name
    about: list[str | None] = [line.project] if line.project else []
    if line.project is None and (old := _NAMED_IN_WORDS.fullmatch(what)):
        what, name = old.groups()
        sources = (s for conv in c.conventions.values() for v in conv.variants for s in v.sources)
        # Which project it was is known by its name only; when nothing is remembered from one of
        # that name any more, the line is for those who may open every project.
        about = list({s.project for s in sources if s.name == name}) or [None]
    if not about:
        return {"at": line.at, "by": line.by, "what": what}
    seen = all(opens(pid) for pid in about)
    return {
        "at": line.at,
        "by": line.by if seen else None,
        "what": f"{what} from project {name}" if seen else f"{what} from another project",
    }


def signature(store: Store, pid: str) -> tuple[set[str], set[str]]:
    """A project's layer names, and the letters its drawing numbers start with."""
    layers: set[str] = set()
    prefixes: set[str] = set()
    for d in _drawings(store, pid):
        reading = _reading(store, pid, d["id"])
        if reading is None:
            continue
        layers |= {layer(n) for n in reading.layer_profile if layer(n)}
        number = reading.title_block.drawing_no or ""
        m = _PREFIX.match(number)
        if m:
            prefixes.add(m.group(1).upper())
    return layers, prefixes


class Remembered(BaseModel):
    consultant: str
    name: str
    remembered: int
    already: int


class Refused(ValueError):
    """What a person asked cannot be done (the message says why)."""


#: A consultant's record is read, changed and written whole: one change at a time.
_WRITING = threading.RLock()


def _one_at_a_time(change: Any) -> Any:
    def changed(*args: Any, **kwargs: Any) -> Any:
        with _WRITING:
            return change(*args, **kwargs)

    changed.__name__, changed.__doc__ = change.__name__, change.__doc__
    return changed


@_one_at_a_time
def remember(
    store: Store,
    pid: str,
    keys: list[str],
    *,
    mid: str | None = None,
    name: str | None = None,
) -> Remembered:
    """Writes the candidates a person ticked into a consultant's memory (an existing one, or a
    new one by ``name``). Each keeps the project as its source; a value this project gave before
    and now gives otherwise moves to the new value."""
    if mid:
        consultant = load(store, mid)
        if consultant is None:
            raise Refused("That consultant is not in the memory any more.")
    elif name and name.strip():
        consultant = new_consultant(name)
    else:
        raise Refused("Choose a consultant, or give a new one's name.")
    found = {c.key: c for c in candidates(store, pid, consultant)}
    missing = [k for k in keys if k not in found]
    if missing:
        raise Refused("Something ticked is no longer in the project as it was: reload.")
    project = store.meta(pid)["name"]
    source = Source(project=pid, name=project, at=_now(), by=ACTOR.get())
    done = already = 0
    for key in dict.fromkeys(keys):
        c = found[key]
        if c.status == "here":
            already += 1
            continue
        conv = consultant.conventions.get(c.convention)
        if conv is None:
            if len(consultant.conventions) >= MAX_CONVENTIONS:
                raise Refused("This consultant's memory is full: forget some of it first.")
            conv = Convention(key=c.convention, kind=c.kind, subject=c.subject, label=c.label)
            consultant.conventions[c.convention] = conv
        conv.label = c.label
        for v in conv.variants:
            v.sources = [s for s in v.sources if s.project != pid]
        same = next((v for v in conv.variants if v.value == c.value), None)
        if same is None:
            same = Variant(value=c.value)
            conv.variants.append(same)
        same.sources = [*same.sources, source][-MAX_SOURCES:]
        conv.variants = [v for v in conv.variants if v.sources]
        done += 1
    layers, prefixes = signature(store, pid)
    consultant.layers = sorted(set(consultant.layers) | layers)[:MAX_LAYERS]
    consultant.prefixes = sorted(set(consultant.prefixes) | prefixes)[:MAX_PREFIXES]
    _log(consultant, f"Remembered {done}", source)
    store.save_consultant(consultant.model_dump(mode="json"))
    with store.changing(pid):
        if store.meta(pid).get("consultant") is None:
            store.set_consultant(pid, consultant.id)
    texts = [found[k].text for k in keys if found[k].status != "here"]
    store.audit(pid, f"Remembered for {consultant.name}", texts[:50] or "nothing new")
    return Remembered(
        consultant=consultant.id, name=consultant.name, remembered=done, already=already
    )


@_one_at_a_time
def forget(store: Store, mid: str, keys: list[str]) -> int:
    """Takes conventions out of a consultant's memory."""
    consultant = load(store, mid)
    if consultant is None:
        raise NotFound(f"consultant {mid}")
    gone = [k for k in dict.fromkeys(keys) if consultant.conventions.pop(k, None) is not None]
    if gone:
        _log(consultant, f"Forgot {len(gone)} convention(s)")
        store.save_consultant(consultant.model_dump(mode="json"))
    return len(gone)


@_one_at_a_time
def forget_project(store: Store, mid: str, pid: str) -> int:
    """Takes out everything remembered from one project: a value no other project gave goes."""
    consultant = load(store, mid)
    if consultant is None:
        raise NotFound(f"consultant {mid}")
    touched = 0
    for key in list(consultant.conventions):
        conv = consultant.conventions[key]
        before = sum(len(v.sources) for v in conv.variants)
        for v in conv.variants:
            v.sources = [s for s in v.sources if s.project != pid]
        conv.variants = [v for v in conv.variants if v.sources]
        if sum(len(v.sources) for v in conv.variants) != before:
            touched += 1
        if not conv.variants:
            del consultant.conventions[key]
    if touched:
        _log(consultant, f"Forgot what came from a project ({touched} convention(s))")
        store.save_consultant(consultant.model_dump(mode="json"))
    return touched


@_one_at_a_time
def rename(store: Store, mid: str, name: str) -> Consultant:
    consultant = load(store, mid)
    if consultant is None:
        raise NotFound(f"consultant {mid}")
    name = " ".join(name.split())[:120]
    if not name:
        raise Refused("A consultant needs a name.")
    _log(consultant, f"Renamed from {consultant.name}")
    consultant.name = name
    store.save_consultant(consultant.model_dump(mode="json"))
    return consultant


def suggest(store: Store, pid: str) -> list[dict[str, Any]]:
    """Consultants whose memory looks like this project's drawings, best first, with why."""
    layers, prefixes = signature(store, pid)
    out = []
    for raw in store.consultants():
        try:
            c = Consultant.model_validate(raw)
        except ValidationError:
            continue
        known = layers & set(c.layers)
        share = len(known) / len(layers) if layers else 0.0
        same = sorted(prefixes & set(c.prefixes))
        why = []
        if len(known) >= SUGGEST_LAYERS and share >= SUGGEST_SHARE:
            why.append(f"{len(known)} of this project's {len(layers)} layer names are theirs")
        if same:
            why.append(f"drawing numbers start {', '.join(same)}, as theirs do")
        if why:
            out.append({"id": c.id, "name": c.name, "why": why, "score": share + len(same)})
    return sorted(out, key=lambda s: -s["score"])


# -- what memory proposes ------------------------------------------------------------------------

RecallStatus = Literal["proposed", "rejected"]


class Recall(_Record):
    """What a consultant's memory proposes for a project, where it has nothing yet."""

    key: str
    kind: Kind
    convention: str
    text: str
    value: dict[str, Any]
    #: What it would change: rooms, levels, types' tags, items' codes, drawings.
    targets: list[str]
    drawing: str | None = None
    projects: int = 0
    #: Other values remembered for the same thing, in words.
    varies: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    status: RecallStatus = "proposed"


@dataclass
class _Ctx:
    store: Store
    pid: str
    consultant: Consultant
    model: dict[str, Any]
    decisions: dict[str, Any]
    readings: dict[str, Any] = field(default_factory=dict)
    #: Entries and fields the project's own notes give a value for (a notes recall): a room's
    #: or a level's remembered value is not proposed on them as well.
    said: set[tuple[str, str]] = field(default_factory=set)


def _note_entries(model: dict[str, Any], where: str) -> list[dict[str, Any]]:
    entries = _rows(model, "levels" if where == "levels" else "rooms")
    if where == "toilets":
        entries = [e for e in entries if notes_reader.TOILET.search(str(e.get("name") or ""))]
    return entries


def _of(conv: Convention, consultant: Consultant) -> tuple[list[str], list[str]]:
    best = conv.best()
    varies = [
        f"{say(conv.kind, v.value)} ({len({s.project for s in v.sources})} project(s))"
        for v in conv.variants
        if v is not best
    ]
    n = len({s.project for s in best.sources})
    reasons = [f"Remembered from {n} project(s) of {consultant.name}."]
    if varies:
        reasons.append("Other values remembered: " + "; ".join(varies) + ".")
    return varies, reasons


def recalls(store: Store, pid: str) -> list[Recall]:
    """What the project's consultant's memory proposes for it now, by code."""
    chosen = store.meta(pid).get("consultant") or {}
    consultant = load(store, chosen["id"]) if chosen.get("id") else None
    if consultant is None:
        return []
    ctx = _Ctx(store, pid, consultant, store.model(pid), store.memory_decisions(pid))
    out: list[Recall] = []
    by_kind: dict[str, list[Convention]] = {}
    for conv in consultant.conventions.values():
        if conv.variants:
            by_kind.setdefault(conv.kind, []).append(conv)
    made: dict[str, list[Recall]] = {}
    for kind in ("notes", *(k for k in _MAKERS if k != "notes")):  # the notes' own words first
        for conv in sorted(by_kind.get(kind, []), key=lambda c: c.label):
            made.setdefault(kind, []).extend(_MAKERS[kind](ctx, conv))
        if kind == "notes":
            ctx.said = {(t, r.value["field"]) for r in made.get(kind, []) for t in r.targets}
    out = [r for kind in _MAKERS for r in made.get(kind, [])]
    for r in out:
        if (ctx.decisions.get(r.key) or {}).get("decision") == "rejected":
            r.status = "rejected"
    return out


def _recall(
    ctx: _Ctx,
    conv: Convention,
    text_: str,
    value: dict[str, Any],
    targets: list[str],
    *,
    drawing: str | None = None,
    more: list[str] | None = None,
) -> Recall:
    varies, reasons = _of(conv, ctx.consultant)
    return Recall(
        key=_digest(conv.key, value, drawing),
        kind=conv.kind,
        convention=conv.key,
        text=text_,
        value=value,
        targets=targets,
        drawing=drawing,
        projects=conv.projects(),
        varies=varies,
        reasons=[*(more or []), *reasons],
    )


def _layer_recalls(ctx: _Ctx, conv: Convention) -> list[Recall]:
    role = conv.best().value.get("role")
    places: dict[str, list[str]] = {}
    for d in _drawings(ctx.store, ctx.pid):
        reading = ctx.readings.get(d["id"]) or _reading(ctx.store, ctx.pid, d["id"])
        ctx.readings[d["id"]] = reading
        if reading is None:
            continue
        for name, read_as in reading.layer_profile.items():
            if layer(name) != conv.subject:
                continue
            now = (d.get("profile") or {}).get(name, read_as)
            if now != role:
                places.setdefault(d["id"], []).append(name)
    if not places:
        return []
    value = {"role": role, "drawings": places}
    words = f"Layer {conv.subject}: read as {role} (on {len(places)} drawing(s))"
    return [_recall(ctx, conv, words, value, sorted(places))]


def _type_recalls(ctx: _Ctx, conv: Convention) -> list[Recall]:
    used = sorted(
        {
            str(o["type"])
            for o in _rows(ctx.model, "openings")
            if o.get("type") and tag(o["type"]) == conv.subject
        }
    )
    if not used:
        return []
    best = conv.best().value
    entry = next(
        (t for t in _rows(ctx.model, "opening_types") if tag(t.get("tag")) == conv.subject), None
    )
    if entry is not None:
        gaps = {k: v for k, v in best.items() if entry.get(k) is None}
        if not gaps or all(entry.get(k) is not None for k in _TYPE_NEEDS):
            return []  # its sizes are the project's own (its schedule, a person)
        value = {"tag": entry["tag"], **gaps}
        words = f"Type {entry['tag']}: fill in {say('opening_type', {**entry, **gaps})}"
    else:
        value = {"tag": used[0], **best}
        words = f"Type {used[0]}: {say('opening_type', best)}"
    return [_recall(ctx, conv, words, value, [value["tag"]])]


def _room_recalls(ctx: _Ctx, conv: Convention) -> list[Recall]:
    best = conv.best().value
    name = str(best["field"])
    rooms = [
        r
        for r in _rows(ctx.model, "rooms")
        if room_name(r.get("name")) == conv.subject
        and _field(r, name) in (None, "")
        and (str(r.get("id")), name) not in ctx.said
    ]
    if not rooms:
        return []
    words = (
        f"Rooms named {conv.subject} ({len(rooms)}): "
        f"{_words(name)} {_say_value(name, best['value'])}"
    )
    return [_recall(ctx, conv, words, best, [str(r["id"]) for r in rooms])]


def _level_recalls(ctx: _Ctx, conv: Convention) -> list[Recall]:
    best = conv.best().value
    name = str(best["field"])
    levels = [
        lv
        for lv in _rows(ctx.model, "levels")
        if str(lv.get("id", "")).upper() == conv.subject
        and lv.get(name) is None
        and (str(lv.get("id")), name) not in ctx.said
    ]
    if not levels:
        return []
    words = f"Level {levels[0]['id']}: {_words(name)} {_say_value(name, best['value'])}"
    return [_recall(ctx, conv, words, best, [str(lv["id"]) for lv in levels])]


def _boq_recalls(ctx: _Ctx, conv: Convention) -> list[Recall]:
    best = conv.best().value
    items = [
        i
        for i in _rows(ctx.model, "boq_items")
        if unmapped(i)
        and i.get("code")
        and f"{i.get('unit')}|{text(i.get('description'))}" == conv.subject
    ]
    if not items:
        return []
    codes = [str(i["code"]) for i in items]
    words = f"Item {', '.join(codes)}: {say('boq_item', best)}"
    return [_recall(ctx, conv, words, best, codes)]


def _notes_recalls(ctx: _Ctx, conv: Convention) -> list[Recall]:
    out = []
    for d in _drawings(ctx.store, ctx.pid):
        key = f"notes-text:{d['id']}"
        if key not in ctx.readings:
            ctx.readings[key] = notes_text(ctx.store, ctx.pid, d["id"])
        words = ctx.readings[key]
        if not words:
            continue
        here = text(words)
        for v in conv.best().value.get("values") or []:
            if text(v.get("quote")) not in here:
                continue
            entries = [e for e in _note_entries(ctx.model, v["where"]) if e.get(v["field"]) is None]
            if not entries:
                continue
            ids = [str(e.get("id")) for e in entries]
            what = f"{_words(v['field'])} {v['mm']} mm"
            out.append(
                _recall(
                    ctx,
                    conv,
                    f"General notes of {d.get('filename')}: {what} ({len(ids)} entries)",
                    {k: v[k] for k in ("where", "field", "mm", "quote")},
                    ids,
                    drawing=d["id"],
                    more=[f"The notes of this drawing say it, in words remembered: {v['quote']}"],
                )
            )
    return out


_MAKERS = {
    "layer_role": _layer_recalls,
    "opening_type": _type_recalls,
    "room": _room_recalls,
    "level": _level_recalls,
    "boq_item": _boq_recalls,
    "notes": _notes_recalls,
}


def covered(store: Store, pid: str, kind: str) -> set[str]:
    """What memory proposes already (not rejected), so the AI is not asked about it: BOQ items'
    codes, room names, layer names (every layer whose role it knows), and drawings whose notes
    are word for word notes remembered."""
    every = recalls(store, pid)
    found = [r for r in every if r.status != "rejected"]
    rejected = [r for r in every if r.status == "rejected"]
    if kind == "boq":
        return {t for r in found if r.kind == "boq_item" for t in r.targets}
    if kind == "rooms":
        model = store.model(pid)
        ids = {
            t
            for r in found
            if r.kind == "room" and r.value["field"].startswith("finishes.")
            for t in r.targets
        }
        return {room_name(x.get("name")) for x in _rows(model, "rooms") if x.get("id") in ids}
    chosen = store.meta(pid).get("consultant") or {}
    consultant = load(store, chosen["id"]) if chosen.get("id") else None
    if consultant is None:
        return set()
    if kind == "layers":
        refused = {r.convention for r in rejected if r.kind == "layer_role"}
        return {
            c.subject
            for c in consultant.conventions.values()
            if c.kind == "layer_role" and c.key not in refused
        }
    if kind == "notes":
        held = {c.subject for c in consultant.conventions.values() if c.kind == "notes"}
        refused = {r.drawing for r in rejected if r.kind == "notes"}
        out = set()
        for d in _drawings(store, pid):
            words = notes_text(store, pid, d["id"]) if held else None
            if words and _digest(text(words)) in held and d["id"] not in refused:
                out.add(d["id"])
        return out
    return set()


# -- a person's decision -------------------------------------------------------------------------


class Decided(BaseModel):
    accepted: list[str] = Field(default_factory=list)
    #: key -> why not
    refused: dict[str, str] = Field(default_factory=dict)
    model_changed: bool = False
    drawings: list[str] = Field(default_factory=list)


def _note(consultant: str, what: str) -> str:
    return f"From the consultant memory ({consultant}): check the {what} on this project".replace(
        "|", "/"
    )[:400]


def accept(store: Store, pid: str, keys: list[str]) -> Decided:
    """Applies the recalls a person accepted, where the project still has nothing; each changed
    entry keeps a review note. A recall that no longer applies is refused."""
    out = Decided()
    with store.changing(pid):
        now = {r.key: r for r in recalls(store, pid)}
        chosen = [now[k] for k in dict.fromkeys(keys) if k in now]
        for k in keys:
            if k not in now:
                out.refused[k] = "it no longer applies to the project as it is: reload"
        if not chosen:
            return out
        who = load(store, store.meta(pid)["consultant"]["id"])
        name = who.name if who else "?"
        model = store.model(pid)
        in_model: list[Recall] = []
        layers: list[Recall] = []
        for r in chosen:
            if r.kind == "layer_role":
                layers.append(r)
                continue
            why = _APPLY[r.kind](model, r, name)
            if why:
                out.refused[r.key] = why
            else:
                in_model.append(r)
        if in_model:
            store.save_model(pid, model, reason=f"Consultant memory accepted: {len(in_model)}")
            out.model_changed = True
            out.accepted += [r.key for r in in_model]
    for r in layers:
        try:
            out.drawings += _apply_layers(store, pid, r)
            out.accepted.append(r.key)
        except (NotFound, ValueError, RuntimeError) as exc:
            out.refused[r.key] = f"the drawing could not be read with it: {exc}"
    done = [r for r in chosen if r.key in out.accepted]
    if done:
        store.add_memory_decisions(
            pid,
            {
                r.key: {
                    "decision": "accepted",
                    "kind": r.kind,
                    "text": r.text,
                    "value": r.value,
                    "drawing": r.drawing,
                }
                for r in done
            },
        )
        store.audit(pid, f"Consultant memory accepted ({name})", [r.text for r in done][:50])
    return out


def reject(store: Store, pid: str, keys: list[str]) -> int:
    now = {r.key: r for r in recalls(store, pid)}
    chosen = [now[k] for k in dict.fromkeys(keys) if k in now]
    if chosen:
        store.add_memory_decisions(
            pid, {r.key: {"decision": "rejected", "kind": r.kind, "text": r.text} for r in chosen}
        )
        store.audit(pid, "Consultant memory rejected", [r.text for r in chosen][:50])
    return len(chosen)


def _apply_type(model: dict[str, Any], r: Recall, name: str) -> str | None:
    types = model.setdefault("opening_types", [])
    entry = next((t for t in types if tag(t.get("tag")) == tag(r.value["tag"])), None)
    fields = {k: v for k, v in r.value.items() if k in TYPE_FIELDS}
    if entry is None:
        entry = {"tag": r.value["tag"], **fields, "provenance": Provenance.MEMORY.value}
        types.append(entry)
    else:
        gaps = {k: v for k, v in fields.items() if entry.get(k) is None}
        if not gaps:
            return "the type has its sizes now"
        entry.update(gaps)
    notes.add(entry, _note(name, "kind and sizes of this type against the schedule"))
    return None


def _apply_fields(key: str) -> Any:
    def apply(model: dict[str, Any], r: Recall, name: str) -> str | None:
        f, value = str(r.value["field"]), r.value["value"]
        entries = [
            e
            for e in _rows(model, key)
            if str(e.get("id")) in r.targets and _field(e, f) in (None, "")
        ]
        if not entries:
            return "it is set on all of them now"
        for e in entries:
            _set_field(e, f, value)
            notes.add(e, _note(name, _words(f)))
        return None

    return apply


def _apply_item(model: dict[str, Any], r: Recall, name: str) -> str | None:
    items = [
        i for i in _rows(model, "boq_items") if str(i.get("code")) in r.targets and unmapped(i)
    ]
    if not items:
        return "the item has a calculator now"
    for item in items:
        item.update({k: v for k, v in r.value.items() if k in BOQ_FIELDS})
        notes.add(item, _note(name, f"calculator ({r.value['calculator']}) of this item"))
    return None


def _apply_note(model: dict[str, Any], r: Recall, name: str) -> str | None:
    v = r.value
    entries = [
        e
        for e in _note_entries(model, v["where"])
        if str(e.get("id")) in r.targets and e.get(v["field"]) is None
    ]
    if not entries:
        return "they have it set now"
    note = (
        f'From the consultant memory ({name}): the general notes say "{v["quote"][:160]}": '
        f"check the {_words(v['field'])} {_NOTES_WORDS}"
    )
    for e in entries:
        e[v["field"]] = v["mm"]
        notes.add(e, note.replace("|", "/")[:400])
    return None


_APPLY = {
    "opening_type": _apply_type,
    "room": _apply_fields("rooms"),
    "level": _apply_fields("levels"),
    "boq_item": _apply_item,
    "notes": _apply_note,
}


def _apply_layers(store: Store, pid: str, r: Recall) -> list[str]:
    changed = []
    for did, names in r.value["drawings"].items():
        with store.changing(pid):
            entry = store.drawing_entry(pid, did)
            profile = dict(entry.get("profile") or {})
            profile.update(dict.fromkeys(names, r.value["role"]))
            store.update_drawing(pid, did, profile=profile)
        read_drawing(store, pid, did)
        store.audit(pid, "layer roles changed", f"{entry['filename']}: from the consultant memory")
        changed.append(did)
    return changed


# -- views ---------------------------------------------------------------------------------------


def consultant_view(c: Consultant, opens: Any) -> dict[str, Any]:
    """A consultant's memory as the app shows it; ``opens(pid)``: whether the person asking may
    open that project (else it is named "another project")."""
    groups: dict[str, list[dict[str, Any]]] = {}
    projects: dict[str, str] = {}
    for conv in sorted(c.conventions.values(), key=lambda x: x.label):
        variants = []
        for v in sorted(conv.variants, key=lambda v: -len(v.sources)):
            sources = []
            for s in v.sources:
                seen = opens(s.project)
                if seen:
                    projects[s.project] = s.name
                sources.append(
                    {
                        "project": s.project if seen else None,
                        "name": s.name if seen else "another project",
                        "at": s.at,
                        "by": s.by if seen else None,
                    }
                )
            variants.append({"text": say(conv.kind, v.value), "sources": sources})
        groups.setdefault(conv.kind, []).append(
            {
                "key": conv.key,
                "label": conv.label,
                "projects": conv.projects(),
                "variants": variants,
            }
        )
    return {
        "id": c.id,
        "name": c.name,
        "created": c.created,
        "by": c.by,
        "counts": c.counts(),
        "kinds": [
            {"kind": k, "title": KIND_WORDS[k], "conventions": groups.get(k, [])}
            for k in KIND_WORDS
        ],
        "projects": [
            {"id": pid, "name": n} for pid, n in sorted(projects.items(), key=lambda x: x[1])
        ],
        "layers": len(c.layers),
        "prefixes": c.prefixes,
        "log": [_log_view(c, line, opens) for line in reversed(c.log[-50:])],
    }


def project_view(store: Store, pid: str, against: str | None = None) -> dict[str, Any]:
    """The project's consultant, the suggested ones, what memory proposes and what the project
    could teach (against ``against``, else its own consultant). Nothing changes."""
    meta = store.meta(pid)
    chosen = meta.get("consultant") or {}
    consultant = load(store, chosen["id"]) if chosen.get("id") else None
    target = load(store, against) if against else consultant
    found = recalls(store, pid)
    every = []
    for raw in store.consultants():
        with_counts = raw.get("conventions") or {}
        every.append({"id": raw["id"], "name": raw.get("name"), "conventions": len(with_counts)})
    return {
        "consultant": None
        if not chosen
        else {
            "id": chosen.get("id"),
            "name": consultant.name if consultant else None,
            "missing": consultant is None,
            "at": chosen.get("at"),
            "by": chosen.get("by"),
        },
        "consultants": every,
        "suggested": [] if consultant else suggest(store, pid),
        "recalls": [r.model_dump(mode="json") for r in found],
        "against": target.id if target else None,
        "candidates": [c.model_dump(mode="json") for c in candidates(store, pid, target)],
    }
