"""The project copilot (Phase 4): a person asks about their project in plain words and gets an
answer grounded in BuildMetric's own data, or changes to review and apply with a click.

A question takes two requests at most, often one, and none when the same question was answered
before on the same data (the gateway keeps answers):

1. code finds what the question names (a line ML-00012, item 3, a room, an opening, a level, a
   drawing's S5) and looks it up, and sends that with an overview of the project (``Desk``);
2. the AI answers from it, or names up to ``MAX_LOOKUPS`` lookups it needs: code runs them and
   asks once more, and then the AI must answer.

What the AI says is checked by code, never taken on its word:

- an entry, item or line it cites must be one BuildMetric sent; others are dropped and said so;
- a figure in its answer must stand in what was sent (or in the question), else it is listed as
  not from BuildMetric's data: the AI is told never to work a quantity out;
- a list it wants shown ("show") is run by code and shown as BuildMetric's own rows;
- a change it proposes is checked by the ``Desk`` (the entry, the field, the value, and what it is
  now) and changes nothing: a person applies it, with a review note. A change of every entry a
  filter selects (``set_where``) is expanded by code into the entries it would change, each
  checked as a change of its own, and shown before it is applied in one decision.

Nothing here computes a quantity, and nothing of an estimate (its agreement, rates or amounts) is
ever looked up. Sums of money in the question and in what is sent are blanked
(``without_prices``); no picture is sent.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from buildmetric.ai.client import AIError, Question
from buildmetric.ai.gateway import Gateway, without_prices

#: Longest question kept and sent (characters).
MAX_QUESTION = 1000
#: Lookups the AI may ask for before it answers; lists it may have shown under its answer.
MAX_LOOKUPS = 4
MAX_SHOW = 3
#: Entries code looks up from the question's own words, at most.
MAX_NAMED = 6
MAX_CHANGES = 50
#: Entries one change over a filter (``set_where``) may change at once.
MAX_BULK = 200
#: Earlier turns of the conversation sent with a question, and how much of each.
HISTORY_TURNS = 3
HISTORY_CHARS = 600
ANSWER_CHARS = 3000
#: Whole numbers up to this in an answer are counts or ordinals ("2 rooms", "Part 11"): they are
#: not checked against the data.
SMALL = 20

LookupName = Literal["entry", "item", "line", "list", "rules", "findings", "changes", "drawing"]
Op = Literal["missing", "present", "is", "is_not", "above", "below", "contains"]
ChangeOp = Literal["set", "set_where", "name_space", "tag_opening"]
RefKind = Literal["entry", "item", "line", "level", "drawing", "shape", "finding", "rule"]
LOOKUPS: tuple[str, ...] = get_args(LookupName)
OPS: tuple[str, ...] = get_args(Op)
CHANGE_OPS: tuple[str, ...] = get_args(ChangeOp)
#: What a list lookup can list.
COLLECTIONS = (
    "levels",
    "rooms",
    "openings",
    "opening_types",
    "walls",
    "external_faces",
    "footing_types",
    "footings",
    "column_types",
    "columns",
    "frame_beams",
    "slabs",
    "bar_groups",
    "boq_items",
    "lines",
    "findings",
    "drawings",
)
#: What a change may set a field of: the entries that carry a review note, so the lines measured
#: from a changed entry stay NEEDS_REVIEW until a person clears it.
EDITABLE = (
    "levels",
    "rooms",
    "openings",
    "opening_types",
    "walls",
    "external_faces",
    "footing_types",
    "footings",
    "column_types",
    "columns",
    "frame_beams",
    "slabs",
    "bar_groups",
    "boq_items",
)


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Where(_Record):
    field: str = Field(min_length=1, max_length=80)
    op: Op
    value: str | None = Field(default=None, max_length=200)


class Lookup(_Record):
    """What to look up: one of ``LOOKUPS``, with what it needs."""

    lookup: LookupName
    #: An entry's id or a type's tag, an item's code, a line's ref, a drawing's id.
    id: str | None = Field(default=None, max_length=120)
    collection: str | None = Field(default=None, max_length=40)
    where: list[Where] = Field(default_factory=list, max_length=3)
    topic: str | None = Field(default=None, max_length=60)

    def words(self) -> str:
        """The lookup in words, for the person and the log."""
        if self.lookup == "list":
            filters = " and ".join(
                f"{w.field} {w.op.replace('_', ' ')}{f' {w.value}' if w.value else ''}"
                for w in self.where
            )
            return f"{self.collection or '?'}{f' where {filters}' if filters else ''}"
        if self.lookup == "rules":
            return f"rules on {self.topic}" if self.topic else "the rule set"
        if self.lookup in ("findings", "changes"):
            return {"findings": "the check's findings", "changes": "changes since a baseline"}[
                self.lookup
            ]
        return f"{self.lookup} {self.id or '?'}"

    def same(self) -> str:
        return json.dumps(self.model_dump(exclude_none=True), sort_keys=True).lower()


class Ref(_Record):
    """Something an answer can point to, and how the app opens it."""

    ref: str
    kind: RefKind
    #: A shape's drawing (S5 on drawing d1).
    drawing: str | None = None


class Table(_Record):
    """Rows as BuildMetric holds them, shown under an answer."""

    columns: list[str]
    rows: list[list[str]]
    #: What each row opens (an entry, an item, a line), or None.
    opens: list[Ref | None] = Field(default_factory=list)
    #: Rows left out of the table.
    more: int = 0


class Found(_Record):
    """One lookup: what the AI is given (``data``) and what a person is shown."""

    lookup: Lookup
    title: str
    data: Any = None
    refs: list[Ref] = Field(default_factory=list)
    table: Table | None = None
    error: str | None = None
    #: Characters of it sent (0: only shown).
    chars: int = 0


ChangeStatus = Literal["proposed", "applied", "dismissed", "refused"]


class SetAside(_Record):
    text: str
    why: str
    #: A change the AI proposed (its answer may say so) that BuildMetric did not take: shown
    #: beside the answer. The others are lookups.
    change: bool = False


class BulkEntry(_Record):
    """One entry a change over a filter changes: its id, its value now, the change in words."""

    target: str
    before: Any = None
    text: str


class Change(_Record):
    """A change a person asked for, as the AI understood it and code checked it. Applying it is
    a person's click (``app/copilot.py:apply_changes``)."""

    key: str = ""
    op: ChangeOp
    #: For ``set``: the model's list, the entry (id, a type's tag, an item's code), the field.
    collection: str | None = None
    target: str
    field: str | None = None
    before: Any = None
    value: Any = None
    #: The change in words ("Level GF: plaster height not set -> 3000 mm").
    text: str
    #: Why, in the AI's words.
    why: str = ""
    #: What to look at before applying it (an unusual value).
    warnings: list[str] = Field(default_factory=list)
    #: For a drawing's name or tag: the drawing, its page and revision, and the point named.
    drawing: str | None = None
    page: int | None = None
    revision: int | None = None
    at: tuple[float, float] | None = None
    status: ChangeStatus = "proposed"
    #: Who applied or dismissed it, when, and why it was refused.
    decided: dict[str, Any] | None = None
    #: For ``set_where``: the filter; every entry it selected when proposed (``matched``), those
    #: it changes with their values now (``entries``), and those left as they are, and why.
    where: list[Where] = Field(default_factory=list)
    matched: list[str] = Field(default_factory=list)
    entries: list[BulkEntry] = Field(default_factory=list)
    skipped: list[SetAside] = Field(default_factory=list)

    def keyed(self) -> Change:
        content = [self.op, self.collection, self.target, self.field, self.before, self.value]
        content += [self.drawing, self.revision]
        if self.op == "set_where":  # a single change keeps the key it always had
            content += [
                [w.model_dump(exclude_none=True) for w in self.where],
                self.matched,
                [[e.target, e.before] for e in self.entries],
            ]
        raw = json.dumps(content, sort_keys=True, ensure_ascii=False, default=str)
        return self.model_copy(update={"key": hashlib.sha256(raw.encode()).hexdigest()[:16]})


class Sent(_Record):
    """One part of what was sent, in words, and its size."""

    what: str
    chars: int


class Answer(_Record):
    answer: str = ""
    #: What the AI could not tell from the data.
    unsure: str = ""
    cites: list[Ref] = Field(default_factory=list)
    #: Cited, but not in what BuildMetric sent: dropped.
    cites_dropped: list[str] = Field(default_factory=list)
    #: Figures in the answer that stand nowhere in what was sent: the AI's own.
    figures: list[str] = Field(default_factory=list)
    #: Lists shown under the answer, run by code (their rows were not sent).
    shown: list[Found] = Field(default_factory=list)
    #: What was looked up and sent for the AI to answer from (without the data itself).
    looked: list[Found] = Field(default_factory=list)
    changes: list[Change] = Field(default_factory=list)
    set_aside: list[SetAside] = Field(default_factory=list)
    sent: list[Sent] = Field(default_factory=list)
    #: Requests sent to the service (each counts in the day's limit), and questions answered
    #: from answers kept before.
    requests: int = 0
    kept: int = 0


@dataclass
class Index:
    """The project's own names, for code to find in a question (keys in lower case)."""

    #: Model entries' ids, types' tags and levels -> the id as written.
    entries: dict[str, str] = field(default_factory=dict)
    items: dict[str, str] = field(default_factory=dict)
    lines: set[str] = field(default_factory=set)
    #: A room's name -> its ids.
    names: dict[str, list[str]] = field(default_factory=dict)
    #: A drawing's shape (S5, O7) -> the drawings it is on.
    shapes: dict[str, list[str]] = field(default_factory=dict)
    drawings: dict[str, str] = field(default_factory=dict)


class Desk(Protocol):
    """BuildMetric's data of one project, read by code (``app/copilot.py:StoreDesk``)."""

    def overview(self) -> tuple[str, list[Ref]]: ...

    def index(self) -> Index: ...

    def look(self, lookup: Lookup) -> Found: ...

    def change(self, raw: dict[str, Any], question: str) -> Change | str: ...


@dataclass
class Turn:
    """An earlier question and its answer, sent with the next question."""

    question: str
    answer: str


SYSTEM = """You are the copilot of BuildMetric, a quantity takeoff program for building works \
(Indian public-works practice). An engineer asks about one project.

Answer only from BuildMetric's data given to you: the model (levels, rooms, openings, walls, \
structural members, bar groups, BOQ items), the takeoff (its lines with Nos, L, B, H, quantity, \
status and notes), the rule set, the check before issue, and the drawings as read. BuildMetric \
computes every quantity: never compute, add up, convert or estimate a quantity yourself; quote its \
figures as given. When the data does not say, say what is missing in "unsure" instead of guessing.

Line statuses: CALCULATED (worked out from complete input); NEEDS_REVIEW (worked out, but its \
notes say what a person must check); MISSING_INFO (cannot be worked out, left out of the totals \
until the input is given); VERIFIED (a reviewer checked that exact line).

Lookups. If you need more data, list up to 4 lookups in "lookups" and leave "answer" empty: you \
are asked once more with their results. You can look up:
- entry {id}: a model entry by its id (room, opening, wall, level, member, bar group), a type by \
its tag (D1, F1), or a drawing's space or opening (S5, O7), with the lines measured from it and \
the check's findings about it;
- item {id: a BOQ code}: the item, its lines, its totals by level and the rules its lines used;
- line {id: a line ref such as ML-00012}: one line in full;
- list {collection, where}: exact rows of levels, rooms, openings, opening_types, walls, \
external_faces, footing_types, footings, column_types, columns, frame_beams, slabs, bar_groups, \
boq_items, lines, findings or drawings; where: up to 3 filters {field, op, value}, field as the \
entry has it (finishes.<kind> for a room's finish, such as finishes.skirting; for lines item, \
level, status, source), op one of missing, present, is, is_not, above, below, contains;
- rules {topic}: the rules whose name has the topic (skirting, wall_plaster, dado, bands, \
rounding...), with their values and citations;
- findings: the check before issue; changes: what changed since the latest baseline;
- drawing {id}: a drawing, and its spaces (S1...) and openings (O1...) as read.

Showing. When a list answers the question (which rooms have no skirting, the lines of an item), \
put its lookup in "show": BuildMetric runs it and shows the person the exact rows under your \
answer. Then do not repeat or count the rows; say what they are.

Changes. Only when the person asks to change something, propose it in "changes": a person \
reviews each and applies it with a click, and the lines it affects stay NEEDS_REVIEW until \
checked. Ops: set {collection, target, field, value}: a field of a model entry (collection one of \
levels, rooms, openings, opening_types, walls, external_faces, footing_types, footings, \
column_types, columns, frame_beams, slabs, bar_groups, boq_items; target its id, a type's tag or \
an item's code; field as the entry has it, finishes.<kind> for a room's finish; sizes in mm); \
set_where {collection, where, field, value}: the same field of every entry of a collection that \
the filter selects, when the person asks for a group ("every toilet's dado height 2100": rooms \
where name contains Toilet); where: up to 3 filters as for a list; BuildMetric finds the entries \
and shows them before anything is changed; name_space {drawing, target: S5, value: the name}; \
tag_opening {drawing, target: O7, value: the tag}. One change for each entry, or one set_where \
for a group. Never propose a change the person did not ask for.

Cite in "cites" the ids, tags, item codes and line refs your answer rests on. Write plain text, \
no markdown, at most 6 sentences."""

_STR = {"type": "string"}
_WHERE = {
    "type": "object",
    "properties": {
        "field": _STR,
        "op": {"type": "string", "enum": list(OPS)},
        "value": _STR,
    },
    "required": ["field", "op"],
}
_LOOKUP = {
    "type": "object",
    "properties": {
        "lookup": {"type": "string", "enum": list(LOOKUPS)},
        "id": _STR,
        "collection": _STR,
        "where": {"type": "array", "items": _WHERE},
        "topic": _STR,
    },
    "required": ["lookup"],
}
_CHANGE = {
    "type": "object",
    "properties": {
        "op": {"type": "string", "enum": list(CHANGE_OPS)},
        "collection": _STR,
        "target": _STR,
        "where": {"type": "array", "items": _WHERE},
        "field": _STR,
        "value": _STR,
        "drawing": _STR,
        "why": _STR,
    },
    "required": ["op", "value"],
}


def schema(*, lookups: bool) -> dict[str, Any]:
    """The answer's JSON schema; the second question has no more lookups to ask for."""
    properties: dict[str, Any] = {
        "answer": _STR,
        "unsure": _STR,
        "cites": {"type": "array", "items": _STR},
        "show": {"type": "array", "items": _LOOKUP},
        "changes": {"type": "array", "items": _CHANGE},
    }
    if lookups:
        properties["lookups"] = {"type": "array", "items": _LOOKUP}
    return {"type": "object", "properties": properties, "required": ["answer"]}


# -- what the question names ----------------------------------------------------------------------

_LINE = re.compile(r"\bML-?(\d{1,5})\b", re.IGNORECASE)
_ITEM = re.compile(r"\bitems?\s+(?:no\.?\s*|number\s+|#\s*)?", re.IGNORECASE)
_TOKEN = re.compile(r"[A-Za-z0-9][\w./-]*")
_CONNECTOR = {"and", "or", "&", ","}


def named(question: str, index: Index) -> list[Lookup]:
    """What the question names, as lookups made by code (nothing asked of the AI)."""
    out: list[Lookup] = []

    def add(lookup: Lookup) -> None:
        if len(out) < MAX_NAMED and all(lookup.same() != x.same() for x in out):
            out.append(lookup)

    for m in _LINE.finditer(question):
        ref = f"ML-{int(m.group(1)):05d}"
        if ref in index.lines:
            add(Lookup(lookup="line", id=ref))
    for m in _ITEM.finditer(question):
        for word in re.split(r"(\s+|,)", question[m.end() : m.end() + 60]):
            token = word.strip().rstrip("?.:;!)").lower()
            if not token or token in _CONNECTOR:
                continue
            if token not in index.items:
                break
            add(Lookup(lookup="item", id=index.items[token]))
    for m in _TOKEN.finditer(question):
        token = m.group(0).rstrip("./-")
        low = token.lower()
        if low in index.entries:
            add(Lookup(lookup="entry", id=index.entries[low]))
        elif token.upper() in index.shapes:
            add(Lookup(lookup="entry", id=token.upper()))
        elif low in index.drawings:
            add(Lookup(lookup="drawing", id=index.drawings[low]))
    lowered = question.lower()
    for name, ids in index.names.items():
        if len(ids) <= 3 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", lowered):
            for eid in ids:
                add(Lookup(lookup="entry", id=eid))
    return out


# -- asking ---------------------------------------------------------------------------------------


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def _packed(found: list[Found]) -> str:
    parts = []
    for f in found:
        body = f"Not found: {f.error}" if f.error else _json(f.data)
        parts.append(f"## {f.title}\n{body}")
    return "\n\n".join(parts)


def _history(turns: list[Turn]) -> str:
    out = []
    for t in turns[-HISTORY_TURNS:]:
        asked, answered = without_prices(t.question), without_prices(t.answer)
        out.append(f"Q: {asked[:HISTORY_CHARS]}\nA: {answered[:HISTORY_CHARS]}")
    return "\n\n".join(out)


def _lookups(raw: Any, limit: int, set_aside: list[SetAside]) -> list[Lookup]:
    out: list[Lookup] = []
    for one in raw if isinstance(raw, list) else []:
        try:
            lookup = Lookup.model_validate(
                {k: v for k, v in one.items() if v not in (None, "", [])}
                if isinstance(one, dict)
                else one
            )
        except (ValidationError, TypeError):
            set_aside.append(SetAside(text=_json(one)[:200], why="not a lookup BuildMetric has"))
            continue
        if all(lookup.same() != x.same() for x in out):
            out.append(lookup)
    if len(out) > limit:
        for lookup in out[limit:]:
            set_aside.append(SetAside(text=lookup.words(), why=f"more than {limit} at a time"))
    return out[:limit]


def answer(question: str, history: list[Turn], desk: Desk, gateway: Gateway) -> Answer:
    """Answers a question about the project: at most two requests, often one."""
    asked = without_prices(" ".join(question.split()))[:MAX_QUESTION]
    out = Answer()
    overview, given = desk.overview()
    refs = list(given)
    found = [desk.look(lookup) for lookup in named(asked, desk.index())]
    parts = [f"The project, as BuildMetric holds it now:\n{overview}"]
    out.sent.append(Sent(what="An overview of the project", chars=len(overview)))
    if found:
        parts.append(f"Looked up for this question:\n{_packed(found)}")
    if history:
        earlier = _history(history)
        parts.append(f"Earlier in this conversation:\n{earlier}")
        out.sent.append(
            Sent(what="The conversation's last questions and answers", chars=len(earlier))
        )
    parts.append(f"The question:\n{asked}")
    out.sent.append(Sent(what="Your question", chars=len(asked)))
    parts = [without_prices(p) for p in parts]

    reply = _ask(gateway, "copilot", parts, lookups=True, out=out)
    wanted = _lookups(reply.get("lookups"), MAX_LOOKUPS, out.set_aside)
    done = {f.lookup.same() for f in found}
    wanted = [w for w in wanted if w.same() not in done]
    if wanted:
        more = [desk.look(lookup) for lookup in wanted]
        found += more
        parts = [
            *parts,
            without_prices(f"Looked up as you asked:\n{_packed(more)}"),
            "Answer the question now from all of the above; there are no more lookups.",
        ]
        reply = _ask(gateway, "copilot_more", parts, lookups=False, out=out)
    for f in found:
        f.chars = len(_json(f.data)) if f.error is None else 0
        out.sent.append(Sent(what=f.title, chars=f.chars))
        refs += f.refs
    sent_text = "\n".join(parts)

    out.answer = str(reply.get("answer") or "").strip()[:ANSWER_CHARS]
    out.unsure = str(reply.get("unsure") or "").strip()[:ANSWER_CHARS]
    out.looked = [f.model_copy(update={"data": None}) for f in found]
    out.cites, out.cites_dropped = _cites(reply.get("cites"), refs)
    out.figures = unsupported_figures(out.answer, sent_text, refs)
    for lookup in _lookups(reply.get("show"), MAX_SHOW, out.set_aside):
        shown = desk.look(lookup)
        out.shown.append(shown.model_copy(update={"data": None, "chars": 0}))
    out.changes, out.set_aside = _changes(reply.get("changes"), desk, asked, out.set_aside)
    return out


def _ask(
    gateway: Gateway, task: str, parts: list[str], *, lookups: bool, out: Answer
) -> dict[str, Any]:
    reply = gateway.ask(
        Question(task=task, parts=tuple(parts), schema=schema(lookups=lookups), system=SYSTEM)
    )
    if reply.usage.cached:
        out.kept += 1
    else:
        out.requests += max(reply.usage.requests, 1)
    if not isinstance(reply.answer, dict):
        raise AIError("the AI's answer was not understood")
    return reply.answer


def _cites(raw: Any, refs: list[Ref]) -> tuple[list[Ref], list[str]]:
    known: dict[str, Ref] = {}
    for r in refs:
        known.setdefault(r.ref.lower(), r)
    cites: list[Ref] = []
    dropped: list[str] = []
    for one in raw if isinstance(raw, list) else []:
        text = str(one).strip()[:120]
        if not text:
            continue
        ref = known.get(text.lower())
        if ref is None:
            dropped.append(text)
        elif ref not in cites:
            cites.append(ref)
    return cites, list(dict.fromkeys(dropped))


def _changes(
    raw: Any, desk: Desk, asked: str, set_aside: list[SetAside]
) -> tuple[list[Change], list[SetAside]]:
    changes: list[Change] = []
    for one in (raw if isinstance(raw, list) else [])[:MAX_CHANGES]:
        if not isinstance(one, dict):
            continue
        made = desk.change(one, asked)
        words = " ".join(
            str(one.get(k)) for k in ("op", "collection", "target", "field", "value") if one.get(k)
        )
        if one.get("where") and isinstance(one["where"], list):
            words += " where " + " and ".join(
                " ".join(str(w.get(k)) for k in ("field", "op", "value") if w.get(k))
                for w in one["where"]
                if isinstance(w, dict)
            )
        if isinstance(made, str):
            set_aside.append(SetAside(text=words[:200], why=made, change=True))
        elif all(made.key != c.key for c in changes):
            changes.append(made)
    if isinstance(raw, list) and len(raw) > MAX_CHANGES:
        set_aside.append(
            SetAside(
                text=f"{len(raw) - MAX_CHANGES} more change(s)",
                why=f"at most {MAX_CHANGES} at once",
                change=True,
            )
        )
    return changes, set_aside


# -- figures --------------------------------------------------------------------------------------

_NUMBER = re.compile(r"(?<![\w.-])(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\w])")


def _number(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def _canon(value: Decimal) -> str:
    return format(value.normalize(), "f")


def figures_in(text: str) -> list[Decimal]:
    return [n for m in _NUMBER.finditer(text) if (n := _number(m.group(1))) is not None]


def unsupported_figures(answer: str, sent: str, refs: list[Ref]) -> list[str]:
    """The figures of an answer that stand nowhere in what was sent (in mm or in m): the AI's
    own, which BuildMetric did not compute. Counts and ordinals up to ``SMALL`` are left out, and
    so are the ids the answer names."""
    known: set[str] = set()
    for n in figures_in(sent):
        for value in (n, n / 1000, n * 1000):
            known.add(_canon(value))
    text = answer
    for r in sorted(refs, key=lambda r: -len(r.ref)):
        if r.ref and r.ref in text:
            text = text.replace(r.ref, " ")
    out: list[str] = []
    for n in figures_in(text):
        if n == n.to_integral_value() and abs(n) <= SMALL:
            continue
        if _canon(n) not in known:
            out.append(_canon(n))
    return list(dict.fromkeys(out))


__all__ = [
    "Answer",
    "BulkEntry",
    "Change",
    "Desk",
    "Found",
    "Index",
    "Lookup",
    "Ref",
    "SetAside",
    "Table",
    "Turn",
    "Where",
    "answer",
    "named",
    "unsupported_figures",
]
