"""The Assistant: where a project stands, what BuildMetric (and its AI helper) can do next on one
click, and what only a person can say, one card at a time, up to the Excel.

It adds nothing of its own. Everything here is worked out from the project as it is, each time it is
asked for: the findings of the check before issue (``app/checker.py``), the open proposals of the
last Prepare run (``app/prepare.py``), and the heights the takeoff's own lines say are missing. So
there is no progress to keep, and what a person does on any other tab counts at once. It only reads:
nothing is sent, accepted, applied, verified or confirmed by it. Each button of its page is one of
the app's own routes, pressed by a person who may press it there too.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from buildmetric.ai.check import plan_check
from buildmetric.ai.prepare import plan_run
from buildmetric.ai.proposals import Run, RunPurpose, Step
from buildmetric.app.checker import PLAUSIBLE_MM, Checked
from buildmetric.app.prepare import StoreProject, sources, view
from buildmetric.app.reading import applications, applied_levels, needs_asking, owners, title
from buildmetric.app.store import NotFound, Store
from buildmetric.drawing.titleblock import FLOORS
from buildmetric.model import notes as review_notes
from buildmetric.model.building import FINISH_CALCULATORS, ROOM_CALCULATORS, unmapped
from buildmetric.model.enums import Status
from buildmetric.model.floors import rows

Group = Literal["decide", "need", "check", "confirm"]
CardKind = Literal[
    "accept_all",  # the AI's readings BuildMetric's own checks confirm: accepted together
    "proposal",  # one the person decides, with its place on the drawing
    "advice",  # what the AI says that nothing can be accepted of
    "apply",  # a drawing whose level only a person knows
    "look",  # a page to look at for prices before it may be sent
    "name_space",
    "tag_opening",
    "values",  # sizes, or choices, typed into the model
    "finishes",
    "findings",
    "notes",  # review notes to check and clear
    "goto",
]
Box = tuple[float, float, float, float]

#: Texts listed on one card; the rest are counted.
LISTED = 12
#: Rows of one card of values.
MAX_ASKS = 20


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Ask(_Record):
    """One value a person types or chooses, and where it goes in the model."""

    collection: str
    id: str
    field: str
    label: str
    #: A size (whole mm), one of ``options``, or a word of the person's own.
    kind: Literal["mm", "choice", "word"] = "mm"
    options: list[str] = Field(default_factory=list)
    #: A word that would do: shown in the field, the person's once they save it.
    suggested: str | None = None
    #: What is usual (mm): outside it, the page asks once more. Not a rule of measurement.
    usual: tuple[int, int] | None = None


class Note(_Record):
    """An entry's review note, for a person to check and clear."""

    collection: str
    id: str
    text: str
    drawing: str | None = None
    boxes: list[Box] = Field(default_factory=list)


class Card(_Record):
    """One thing for a person: what it is about, and what the page needs to let them do it."""

    key: str = ""
    group: Group
    kind: CardKind
    title: str
    text: str = ""
    reasons: list[str] = Field(default_factory=list)
    drawing: str | None = None
    page: int | None = None
    boxes: list[Box] = Field(default_factory=list)
    #: A space or an opening on the drawing, and the point an edit of it is made at.
    target: str | None = None
    at: tuple[float, float] | None = None
    #: The proposals to decide (as the Prepare tab has them), or the findings (as the Check tab).
    proposals: list[dict[str, Any]] = Field(default_factory=list)
    findings: list[dict[str, Any]] = Field(default_factory=list)
    asks: list[Ask] = Field(default_factory=list)
    notes: list[Note] = Field(default_factory=list)
    #: Of a list cut short: how many more there are.
    more: int = 0
    #: The tab that shows it.
    tab: str | None = None
    items: list[str] = Field(default_factory=list)
    #: A finding that may be right as it is, so a person can set it aside here.
    aside: bool = False
    #: It comes before what one click does next (``Next``): a decision that goes into the same
    #: step, a name to give a drawing before it is applied again.
    before_next: bool = False

    def keyed(self) -> Card:
        """With a key that stays while the card asks the same thing (skipped for now, it stays
        skipped)."""
        about = [
            self.kind,
            self.title,
            self.drawing,
            self.target,
            [p["key"] for p in self.proposals],
            [f["key"] for f in self.findings],
            [(a.collection, a.id, a.field) for a in self.asks],
            [(n.collection, n.id, n.text) for n in self.notes],
        ]
        raw = json.dumps(about, sort_keys=True, ensure_ascii=False, default=str)
        return self.model_copy(update={"key": hashlib.sha256(raw.encode()).hexdigest()[:16]})


class Apply(_Record):
    """A drawing to apply (again) to a level, on the person's click."""

    drawing: str
    title: str
    level: str
    #: Applied there before: its own entries are replaced, values set by hand kept.
    again: bool = False
    #: The level is not in the model yet: applying adds it.
    new_level: bool = False


class Asks(_Record):
    """What a run of the AI would ask, and what it would send."""

    questions: int
    sends: list[str]


class Next(_Record):
    """What one click does next. ``hold``: the cards after it wait, since it changes what they
    ask."""

    apply: list[Apply] = Field(default_factory=list)
    prepare: Asks | None = None
    check: Asks | None = None
    hold: bool = True


class Stage(_Record):
    id: Literal["files", "read", "decide", "needs", "confirm", "excel"]
    title: str
    state: Literal["done", "now", "todo"]
    text: str


class View(_Record):
    stages: list[Stage]
    next: Next | None
    cards: list[Card]
    #: What BuildMetric has of the project so far, in words.
    filled: list[str]
    #: Findings that wait for a card before them, and may go away with it: said, never dropped.
    waiting: list[str]
    #: What the last run could not read.
    unread: list[str]
    #: Drawing -> the size of its page (points), to show a place cut out of it.
    pages: dict[str, tuple[float, float]]


# -- what the takeoff's own lines ask for --------------------------------------------------------

#: "set height_mm on wall W1 or brick_height_mm on level GF.", "set plaster_height_mm on room R1 or
#: level GF.", "set width_mm and depth_mm on beam B1.", "skirting_height_mm not given for room R1.":
#: how the calculators say what is missing.
_WANTED = re.compile(
    r"(?P<fields>[a-z_]+_mm(?: and [a-z_]+_mm)*) (?:on|not given for) "
    r"(?P<kind>level|room|wall|column|slab|external face|footing|beam|staircase) "
)
_OR_LEVEL = " or level "
_LISTS = {
    "level": "levels",
    "room": "rooms",
    "wall": "walls",
    "column": "columns",
    "slab": "slabs",
    "external face": "external_faces",
    "footing": "footings",
    "beam": "frame_beams",
    "staircase": "staircases",
}
_NOUNS = {
    "rooms": "room(s)",
    "walls": "wall(s)",
    "columns": "column(s)",
    "slabs": "slab(s)",
    "external_faces": "outside face(s)",
    "footings": "footing(s)",
    "frame_beams": "beam(s)",
    "staircases": "staircase(s)",
}
_TAB_OF = {"levels": "levels", "rooms": "rooms", "walls": "walls", "external_faces": "walls"}
#: What each height of a level is, as the Levels tab says it.
_HEIGHTS = {
    "plaster_height_mm": "Plaster height: floor to slab soffit",
    "brick_height_mm": "Brick height: floor to beam bottom",
    "external_height_mm": "External height: floor to floor (top level: to the top of the parapet)",
    "storey_height_mm": "Storey height: floor to floor",
}


def _words(field: str) -> str:
    text = field.removesuffix("_mm").replace("_", " ")
    return text[0].upper() + text[1:]


def _id_at(text: str, at: int, ids: set[str]) -> str | None:
    """The entry named there: an id may have a space in it, and one may begin like another."""
    found = [
        eid
        for eid in ids
        if text.startswith(eid, at) and (text[at + len(eid) :] + ".")[0] in " .,;"
    ]
    return max(found, key=len, default=None)


def wanted(checked: Checked, model: dict[str, Any]) -> tuple[list[tuple[str, str, str]], set[str]]:
    """The sizes the takeoff's lines without a quantity ask for: (list, id, field), on the level
    where a level's height does (one answer for the whole floor); and the BOQ items all of whose
    missing lines are answered by them. An entry the model does not have is not asked about."""
    ids = {key: {str(e.get("id")) for e in rows(model, key)} for key in _LISTS.values()}
    asked: dict[tuple[str, str, str], None] = {}
    answered: set[str] = set()
    for item in checked.result.items if checked.result is not None else []:
        missing = [ln for ln in item.lines if ln.status == Status.MISSING_INFO]
        every = bool(missing)
        for line in missing:
            found: list[tuple[str, str, list[str]]] = []
            for note in line.notes:
                for m in _WANTED.finditer(note):
                    fields, key = m["fields"].split(" and "), _LISTS[m["kind"]]
                    eid = _id_at(note, m.end(), ids[key])
                    if eid is None:
                        continue
                    found.append((key, eid, fields))
                    after = m.end() + len(eid)
                    if note.startswith(_OR_LEVEL, after):
                        level = _id_at(note, after + len(_OR_LEVEL), ids["levels"])
                        found += [("levels", level, fields)] if level else []
            if not found:
                every = False
                continue
            key, eid, fields = next((f for f in found if f[0] == "levels"), found[0])
            asked.update({(key, eid, name): None for name in fields})
        if every:
            answered.add(str(item.item.code))
    return list(asked), answered


def _value_cards(
    checked: Checked, model: dict[str, Any], elevations: list[str]
) -> tuple[list[Card], set[str]]:
    asked, answered = wanted(checked, model)
    groups: dict[tuple[str, str], list[Ask]] = defaultdict(list)
    names = {str(e.get("id")): e for key in _LISTS.values() for e in rows(model, key)}
    for collection, eid, name in asked:
        entry = names.get(eid, {})
        usual = PLAUSIBLE_MM.get(collection, {}).get(name)
        said = str(entry.get("name") or entry.get("description") or "")
        what = f"{eid} ({said})" if said and said != eid else eid
        level = collection == "levels"
        ask = Ask(
            collection=collection,
            id=eid,
            field=name,
            label=_HEIGHTS.get(name, _words(name)) if level else what,
            usual=usual,
        )
        # A level's heights are one card; another list's entries one card a field.
        groups[(collection, eid if level else name)].append(ask)
    cards = []
    for (collection, about), asks in groups.items():
        level = collection == "levels"
        known = [
            f"{_words(f)} {names[about][f]} mm"
            for f in _HEIGHTS
            if level and names.get(about, {}).get(f)
        ]
        reasons = [f"Known already: {', '.join(known)}."] if known else []
        if elevations and any(a.field == "external_height_mm" for a in asks):
            reasons.append(f"An elevation may give the external height: {', '.join(elevations)}.")
        cards.append(
            Card(
                group="need",
                kind="values",
                title=f"Heights of {about}"
                if level
                else f"{_words(about)} of {len(asks)} {_NOUNS[collection]}",
                text="It is not on the plan, or was not read. What is measured by it has no "
                "quantity until it is given.",
                reasons=reasons,
                asks=asks[:MAX_ASKS],
                more=max(len(asks) - MAX_ASKS, 0),
                tab=_TAB_OF.get(collection, "structure"),
            )
        )
    return cards, answered


# -- the AI's proposals --------------------------------------------------------------------------


def _decisions(run: dict[str, Any] | None) -> list[Card]:
    if run is None:
        return []
    open_ = [p for p in run["proposals"] if not p.get("decision") and not p.get("stale")]
    usable = [p for p in open_ if p["value"] is not None]
    checked = [p for p in usable if p["verdict"] == "checked"]
    cards = []
    if checked:
        cards.append(
            Card(
                group="decide",
                kind="accept_all",
                title=f"{len(checked)} reading(s) BuildMetric confirms",
                text="The AI read these, and the drawing's own text or the BOQ item's own words "
                "say the same. Accepted, each keeps a review note until you have checked it.",
                proposals=checked,
            )
        )
    for verdict in ("conflict", "read_once"):
        for p in usable:
            if p["verdict"] == verdict:
                cards.append(
                    Card(
                        group="decide",
                        kind="proposal",
                        title=p["text"],
                        text="Something on the drawing or in the BOQ says otherwise: look before "
                        "you decide."
                        if verdict == "conflict"
                        else "Only the AI read it: nothing confirms it or speaks against it.",
                        reasons=p["reasons"],
                        drawing=p["drawing"],
                        page=p["page"],
                        boxes=p["boxes"],
                        proposals=[p],
                    )
                )
    advice = [p for p in open_ if p["value"] is None]
    if advice:
        cards.append(
            Card(
                group="decide",
                kind="advice",
                title=f"{len(advice)} remark(s) of the AI",
                text="Nothing is changed by these: look where they point, and say you have seen "
                "them.",
                proposals=advice,
            )
        )
    return cards


# -- the drawings --------------------------------------------------------------------------------


def _to_apply(
    store: Store, pid: str, model: dict[str, Any], checked: Checked
) -> tuple[list[Apply], list[Card]]:
    """The drawings to apply (again) where the level is known and nothing has to be asked, by the
    check's own findings; and a card for each of the others: a person says the level, or whether
    it takes the place of what is there."""
    levels = {str(lv.get("id")) for lv in rows(model, "levels")}
    entries = {d["id"]: d for d in store.meta(pid)["drawings"]}
    owner = owners(store, pid)
    out: list[Apply] = []
    cards: list[Card] = []
    taken: set[str] = set()
    for f in checked.findings:
        entry = entries.get(f.drawing or "")
        if entry is None or f.code not in ("DRAWING_NOT_APPLIED", "DRAWING_CHANGED_SINCE_APPLIED"):
            continue
        name = title(entry)
        page = int(entry.get("page", 0))
        fix = next((x for x in f.fixes if x.action == "apply_drawing" and x.value), None)
        said = " ".join(str(entry.get("suggested_level") or "").split())
        first = not applied_levels(entry)
        # The first drawings of a project without levels: their title blocks name them.
        level = fix.value if fix else said if first and not levels else None
        known = bool(level) and entry.get("kind") != "structural" if first else fix is not None
        clear = level is not None and not needs_asking(store, pid, entry["id"], {level})
        if known and level and clear and (not first or level not in taken):
            if first:
                taken.add(level)
            again = not first or bool(applications(entry, model, owner))
            new = level not in levels
            out.append(
                Apply(drawing=entry["id"], title=name, level=level, again=again, new_level=new)
            )
        elif first and entry.get("kind") != "structural":
            cards.append(
                Card(
                    group="need",
                    kind="apply",
                    title=f"Which floor is {name}?",
                    text="Its rooms, walls and openings go into the model once you say which "
                    "level it shows.",
                    reasons=[f"Its title says {said}."] if said else [],
                    drawing=entry["id"],
                    page=page,
                    items=[said] if said else [],
                    tab="drawings",
                )
            )
        else:
            cards.append(
                Card(
                    group="need",
                    kind="findings",
                    title=f"Apply {name}",
                    text="How it goes into the model is for you to choose.",
                    drawing=entry["id"],
                    page=page,
                    findings=[_plain(f)],
                    tab="drawings",
                )
            )
    order = {level: n for n, level in enumerate(FLOORS)}
    out.sort(key=lambda a: order.get(a.level, len(order)) if a.new_level else 0)
    return out, cards


def _plain(f: Any) -> dict[str, Any]:
    return {**f.model_dump(mode="json"), "seen": None}


def _pages(store: Store, pid: str, steps: Iterable[Step]) -> list[Card]:
    """Pages to look at for prices before anything of them may be sent."""
    entries = {d["id"]: d for d in store.meta(pid)["drawings"]}
    cards = {}
    for step in steps:
        entry = entries.get(step.drawing or "")
        if step.look == "needed" and entry is not None and entry["id"] not in cards:
            cards[entry["id"]] = Card(
                group="need",
                kind="look",
                title=f"Look at {title(entry)} for prices",
                text="BuildMetric cannot read all of this page, so nothing of it is sent to the "
                "AI until you say it shows no rates or amounts.",
                reasons=[step.message] if step.message else [],
                drawing=entry["id"],
                page=int(entry.get("page", 0)),
            )
    return list(cards.values())


def _shapes(
    store: Store, pid: str, checked: Checked, unread: list[str]
) -> tuple[list[Card], set[str]]:
    """A card for each space without a name and each opening without a tag, on the drawing; and the
    drawings they are on."""
    cards: list[Card] = []
    on: set[str] = set()
    for f in checked.findings:
        if f.code not in ("SPACES_UNNAMED", "OPENINGS_UNTAGGED") or not f.drawing:
            continue
        try:
            g = store.extraction(pid, f.drawing).geometry
        except (NotFound, ValueError):
            continue
        if g is None:
            continue
        on.add(f.drawing)
        spaces = f.code == "SPACES_UNNAMED"
        for shape in g.spaces if spaces else g.openings:
            if shape.id not in f.targets:
                continue
            x0, y0, x1, y1 = shape.bbox
            at = getattr(shape, "point", None) or ((x0 + x1) / 2, (y0 + y1) / 2)
            size = (
                f"{shape.length_mm} x {shape.breadth_mm} mm"  # type: ignore[union-attr]
                if spaces
                else f"{shape.width_mm} mm wide"  # type: ignore[union-attr]
            )
            hints = [u.split(": ", 1)[1] for u in unread if u.startswith(f"{shape.id}: ")]
            cards.append(
                Card(
                    group="need",
                    kind="name_space" if spaces else "tag_opening",
                    title=f"What is this room? ({size})"
                    if spaces
                    else f"Which door or window is this? ({size})",
                    text="It has no name on the drawing, or it could not be read."
                    if spaces
                    else "No tag was read beside it, so its height is not known and nothing is "
                    "deducted for it.",
                    reasons=hints,
                    boxes=[shape.bbox],
                    target=shape.id,
                    at=(round(at[0], 2), round(at[1], 2)),
                    drawing=f.drawing,
                    page=f.page,
                )
            )
    return cards, on


# -- the findings --------------------------------------------------------------------------------

_TITLES = {
    "ITEMS_NOT_MEASURED": "BOQ items nothing measures yet",
    "ROW_NOT_FINISHED": "Rows not finished",
    "LINES_MISSING_INFO": "Lines without a quantity",
    "LABELS_OUTSIDE_SPACES": "Room labels outside every closed space",
    "OPENINGS_READ_TWICE": "Openings read twice at one place",
    "OPENING_ORPHAN": "Openings in no wall and no room",
    "OPENING_NOT_IN_WALL": "Openings in no wall",
    "SILL_NOT_MEASURED": "Door sills with no finish",
    "WALL_MEASURED_TWICE": "Walls measured by two items",
    "WALL_NOT_MEASURED": "Walls no item measures",
    "ITEM_SELECTS_NOTHING": "Items that measure nothing",
    "ITEM_WORDS_POINT_ELSEWHERE": "Items whose words point to another calculator",
    "SCHEDULE_SIZE_DIFFERS": "Sizes that differ from the schedule",
    "SCHEDULE_ROWS_NOT_READ": "Schedule rows not read",
    "VALUE_UNLIKELY": "Values that look like a slip of the keyboard",
    "WALL_COLUMN_OVERLAP": "Walls through columns",
    "SCALE_DOUBT": "The scale of a drawing",
    "SCALE_UNITS_DOUBT": "The units of a drawing",
    "NOT_VERIFIED": "Lines a reviewer has not verified",
    "VERIFICATIONS_LAPSED": "Verifications that no longer hold",
    "RULESET_UNCONFIRMED": "The measurement rules to confirm",
    "LINES_NEED_REVIEW": "Lines in doubt",
}
#: What to do about them, where the finding's own words do not say.
_TEXTS = {
    "ITEMS_NOT_MEASURED": "Choose what measures each one (its calculator), or type its lines by "
    "hand. Until then it is listed in the Excel without a quantity.",
    "RULESET_UNCONFIRMED": "The deductions, heights and factors used for this work: whoever is "
    "responsible for the measurements reads them once and confirms them by name.",
    "NOT_VERIFIED": "Compare the lines with the drawings and tick them as verified on the Takeoff "
    "tab. Only a person can: BuildMetric never does it by itself.",
    "LINES_NEED_REVIEW": "Each says what is doubtful about it.",
    "VERIFICATIONS_LAPSED": "They changed since they were checked: look at them once more.",
}
#: Cards whose answer is an edit on the drawing.
_ON_DRAWING = ("name_space", "tag_opening")
#: Shown by cards of their own.
_OWN = {
    "DRAWING_NOT_APPLIED",
    "DRAWING_CHANGED_SINCE_APPLIED",
    "SPACES_UNNAMED",
    "OPENINGS_UNTAGGED",
    "AI_CONFLICTS_UNDECIDED",
    "AI_PROPOSALS_UNDECIDED",
    "REVIEW_NOTES_OPEN",
    "ROOM_NOT_MEASURED",
    "FACE_NOT_MEASURED",
}
#: The model's problems while it has no level or no item at all.
_EMPTY = re.compile(r"(levels|boq_items): add at least one")
#: What a room without its finishes says of doors and items too: it goes away with them.
_AFTER_FINISHES = {"SILL_NOT_MEASURED", "ITEM_SELECTS_NOTHING"}
#: The last things, for a person to confirm once the rest is right.
_CONFIRM = ("LINES_NEED_REVIEW", "RULESET_UNCONFIRMED", "NOT_VERIFIED", "VERIFICATIONS_LAPSED")


def _missing_name(store: Store, pid: str, model: dict[str, Any], on: set[str]) -> set[str]:
    """The model's rooms without a name and openings without a type that were read from a drawing
    with cards for them: the same thing, asked once."""
    places = store.places(pid) if on else {}
    bare = [e for e in rows(model, "rooms") if not e.get("name")]
    bare += [e for e in rows(model, "openings") if not e.get("type")]
    return {
        str(e["id"])
        for e in bare
        if e.get("id") and (places.get(str(e["id"])) or {}).get("drawing") in on
    }


def _finishes(model: dict[str, Any], checked: Checked) -> list[Card]:
    """The rooms and the outside faces no item measures, while the BOQ has finishes for them."""
    items = [i for i in rows(model, "boq_items") if i.get("finish")]
    by_calculator: dict[str, list[str]] = defaultdict(list)
    for item in items:
        by_calculator[str(item.get("calculator"))].append(str(item["finish"]))
    cards = []
    bare = [t for f in checked.findings if f.code == "ROOM_NOT_MEASURED" for t in f.targets]
    if bare and any(c in ROOM_CALCULATORS for c in by_calculator):
        cards.append(
            Card(
                group="need",
                kind="finishes",
                title=f"Finishes of {len(bare)} room(s)",
                text="These rooms have no finish, so no item measures their floors, walls or "
                f"ceilings: {', '.join(bare[:LISTED])}"
                + (f" and {len(bare) - LISTED} more." if len(bare) > LISTED else "."),
                tab="rooms",
            )
        )
    asks = []
    for face in rows(model, "external_faces"):
        for field, calculator, what in (
            ("finish", "external_plaster", "plaster"),
            ("paint_finish", "external_paint", "paint"),
        ):
            options = list(dict.fromkeys(by_calculator.get(calculator, [])))
            if options and not face.get(field) and face.get("id"):
                asks.append(
                    Ask(
                        collection="external_faces",
                        id=str(face["id"]),
                        field=field,
                        label=f"{face['id']} ({face.get('description') or 'outside face'}): {what}",
                        kind="choice",
                        options=options,
                    )
                )
    if asks:
        cards.append(
            Card(
                group="need",
                kind="values",
                title="Finish of the outside walls",
                text="Choose the BOQ item's finish for each outside face; leave one empty where "
                "none is laid.",
                asks=asks[:MAX_ASKS],
                more=max(len(asks) - MAX_ASKS, 0),
                tab="walls",
            )
        )
    return cards


def _finish_keys(model: dict[str, Any]) -> tuple[list[Card], set[str]]:
    """The finish items without a finish key: the word that joins an item to the rooms or outside
    faces it measures."""
    bare = [
        i
        for i in rows(model, "boq_items")
        if i.get("calculator") in FINISH_CALCULATORS and not i.get("finish") and i.get("code")
    ]
    if not bare:
        return [], set()
    of = Counter(str(i["calculator"]) for i in bare)
    asks = [
        Ask(
            collection="boq_items",
            id=str(i["code"]),
            field="finish",
            label=f"{i['code']}: {str(i.get('description') or '')[:140]}",
            kind="word",
            suggested=str(i["calculator"])
            + (f"_{i['code']}" if of[str(i["calculator"])] > 1 else ""),
        )
        for i in bare
    ]
    card = Card(
        group="need",
        kind="values",
        title=f"Finish key of {len(bare)} BOQ item(s)",
        text="A finish item measures the rooms or outside faces that have its finish key: any "
        "short word, the same on both. Items of different work need different words.",
        asks=asks[:MAX_ASKS],
        more=max(len(asks) - MAX_ASKS, 0),
        tab="boq",
    )
    return [card], {str(i["code"]) for i in bare}


def _notes(store: Store, pid: str, model: dict[str, Any]) -> list[Card]:
    """What was accepted from the AI, the copilot or a memory, to be checked: each note is cleared
    by a person who looked."""
    found: list[Note] = []
    places = store.places(pid)
    for key in ("levels", "opening_types", "rooms", "openings", "walls", "external_faces",
                "footing_types", "footings", "column_types", "columns", "frame_beams", "slabs",
                "bar_groups", "boq_items"):  # fmt: skip
        for e in rows(model, key):
            eid = str(
                e.get("tag" if key.endswith("_types") else "code" if key == "boq_items" else "id")
            )
            text = review_notes.join(e.get("review_note"))
            if not text:
                continue
            at = places.get(eid) or {}
            said = str(e.get("description") or e.get("name") or "")
            found.append(
                Note(
                    collection=key,
                    id=eid,
                    text=f"{said[:140]}: {text}" if said else text,
                    drawing=at.get("drawing"),
                    boxes=at.get("boxes") or [],
                )
            )
    if not found:
        return []
    return [
        Card(
            group="confirm",
            kind="notes",
            title=f"{len(found)} value(s) to check and clear",
            text="These were accepted from a reading. Compare each with the drawing or the BOQ and "
            "clear its note: until then the lines measured from it need review.",
            notes=found[:LISTED],
            more=max(len(found) - LISTED, 0),
        )
    ]


def _findings(
    shown: list[dict[str, Any]], covered: set[str], later: dict[str, str], *, confirm: bool
) -> tuple[list[Card], list[str]]:
    """The other findings of the check before issue, alike ones on one card, what must be fixed
    first; and those that wait for a card before them (``later``: code -> what for)."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    waiting = []
    for f in shown:
        if f["seen"] or f["severity"] == "info" or f["code"] in _OWN or f["key"] in covered:
            continue
        if (f["code"] in _CONFIRM) is not confirm:
            continue
        if f["code"] in later:
            waiting.append(f"After {later[f['code']]}: {f['text']}")
            continue
        # The AI's doubts are looked at one by one.
        alike = f["key"] if f["source"] == "ai" else f["code"]
        groups[(f["severity"], alike)].append(f)
    cards = []
    for (severity, _), found in groups.items():
        first = found[0]
        many = len(found) > 1
        name = _TITLES.get(first["code"])
        cards.append(
            Card(
                group="confirm" if confirm else "check",
                kind="findings",
                title=(f"{name} ({len(found)})" if name and many else name or first["text"]),
                text=_TEXTS[first["code"]]
                if first["code"] in _TEXTS
                else "It must be fixed: its lines are left out of the totals until then."
                if severity == "block"
                else "The AI doubts it: look, and change it where it points if it is right."
                if first["source"] == "ai"
                else "",
                drawing=first["drawing"] if not many else None,
                page=first["page"] if not many else None,
                boxes=first["boxes"] if not many else [],
                findings=found[:LISTED],
                more=max(len(found) - LISTED, 0),
                items=list(dict.fromkeys(i for f in found for i in f["items"]))[:LISTED],
                aside=severity != "block" and not confirm,
                tab="boq" if first["code"] == "ITEMS_NOT_MEASURED" else first["tab"],
            )
        )
    order = {code: n for n, code in enumerate(_CONFIRM)}
    if confirm:
        cards.sort(key=lambda c: order.get(c.findings[0]["code"], 0))
    return cards, waiting


# -- all of it -----------------------------------------------------------------------------------


def _asks(steps: list[Step]) -> Asks | None:
    asked = [s for s in steps if s.questions]
    if not asked:
        return None
    return Asks(
        questions=sum(s.questions for s in asked), sends=[f"{s.title}: {s.sends}" for s in asked]
    )


def assistant(
    store: Store,
    pid: str,
    checked: Checked,
    shown: dict[str, Any],
    ready: dict[str, Any],
    prepared: Run | None,
    ran: Run | None,
    *,
    ai: bool,
    busy: RunPurpose | None,
) -> View:
    """The Assistant's page. ``shown`` and ``ready``: the check before issue as the Check tab and
    the export show it (``checker.view``, ``checker.readiness``); ``prepared`` and ``ran``: the last
    Prepare run and the AI's last check; ``ai``: the AI may be asked about this project; ``busy``:
    what a run of the project is doing now."""
    model = store.model(pid)
    meta = store.meta(pid)
    drawings = meta["drawings"]
    boq = rows(model, "boq_items")
    project = StoreProject(store, pid)
    run = view(store, pid, prepared) if prepared is not None else None
    unread = [u for s in (prepared.steps if prepared else []) for u in s.unread]
    not_read = [
        f"{s.title}: {s.message or 'not read'}"
        for s in (prepared.steps if prepared else [])
        if s.status == "failed" or (s.status in ("todo", "running") and busy != "prepare")
    ]
    # While a run is reading, what it will propose is not known yet. One that waits for the
    # service (the day's limit) may wait till tomorrow: what it proposed is decided meanwhile.
    reading = busy == "prepare" and prepared is not None and prepared.status != "waiting"

    # What is new since the last run (nothing is sent by planning it).
    fresh = prepared is None or prepared.basis != sources(store, pid)
    steps = plan_run(project) if ai and not busy and (drawings or boq) and fresh else []
    decide = [] if reading else _decisions(run)
    applying, apply_cards = _to_apply(store, pid, model, checked)
    pages = _pages(store, pid, steps)
    shapes, on = _shapes(store, pid, checked, unread)
    finishes = _finishes(model, checked)
    keys, no_key = _finish_keys(model)
    elevations = [title(d) for d in drawings if d.get("kind") == "elevation"]
    values, answered = _value_cards(checked, model, elevations)
    same = _missing_name(store, pid, model, on)
    files = _files(drawings, boq, model)
    levels = [] if files or applying or apply_cards else _levels(model)
    notes = _notes(store, pid, model)
    covered = {
        f["key"]
        for f in shown["findings"]
        if (f["code"] == "ROW_NOT_FINISHED" and f["targets"] and set(f["targets"]) <= same)
        or (f["code"] == "ROW_NOT_FINISHED" and f["items"] and set(f["items"]) <= no_key)
        or (f["code"] == "LINES_MISSING_INFO" and set(f["items"]) <= answered)
        # Nothing to measure yet: the cards of the files and the levels say so.
        or (f["code"] == "MODEL_INCOMPLETE" and _EMPTY.match(f["text"]))
    }
    rooms_first = any(c.kind == "finishes" for c in finishes)
    later = {
        **({code: "the finishes" for code in _AFTER_FINISHES} if rooms_first else {}),
        **({"LINES_NEED_REVIEW": "the values to check"} if notes else {}),
    }
    problems, waiting = _findings(shown["findings"], covered, later, confirm=False)
    lasts, after = _findings(shown["findings"], covered, later, confirm=True)
    blocks = [c for c in problems if c.findings[0]["severity"] == "block"]
    checks = [c for c in problems if c.findings[0]["severity"] != "block"]
    needs = [*files, *_unscaled(store, pid, drawings), *levels, *apply_cards, *pages, *shapes]
    needs += [*keys, *blocks, *finishes, *values, *checks]
    confirm = [*notes, *lasts]

    # One click at a time: read first; then, once decided, what was accepted goes into the model
    # and the AI's check looks at it all.
    offer = None
    if not reading:
        asked = _asks(steps)
        check = ai and not busy and ran is None and not asked and any(not unmapped(i) for i in boq)
        looked = _asks(plan_check(project)) if check else None
        if applying or asked or looked:
            offer = Next(apply=applying, prepare=asked, check=looked, hold=bool(applying or asked))
    decide = [c.model_copy(update={"before_next": True}) for c in decide]
    if offer is not None and offer.prepare is None and all(a.again for a in applying):
        # Names and tags left on a drawing are given first: it is then applied again once.
        needs = [c.model_copy(update={"before_next": c.kind in _ON_DRAWING}) for c in needs]

    cards = [c.keyed() for c in [*decide, *needs, *confirm]]
    sizes = _sizes(store, pid, cards)
    return View(
        stages=_stages(files, reading, offer, decide, needs, confirm, ready, _have(drawings, boq)),
        next=offer,
        cards=cards,
        filled=_filled(model, drawings, boq, run, ready),
        waiting=[*waiting, *after],
        unread=[*not_read, *unread],
        pages=sizes,
    )


def _files(
    drawings: list[dict[str, Any]], boq: list[dict[str, Any]], model: dict[str, Any]
) -> list[Card]:
    entered = any(rows(model, key) for key in ("rooms", "walls", "openings", "footings", "columns"))
    out = []
    if not drawings and not entered:
        out.append(
            Card(
                group="need",
                kind="goto",
                title="Add the drawings",
                text="Upload the floor plans (PDF from CAD, DXF, DWG or a scan), or enter the "
                "building by hand on the Model tabs.",
                tab="drawings",
            )
        )
    if not boq:
        out.append(
            Card(
                group="need",
                kind="goto",
                title="Add the BOQ",
                text="Import the bill of quantities from Excel, or paste or type its items: each "
                "is measured by what its description asks for.",
                tab="boq",
            )
        )
    return out


def _levels(model: dict[str, Any]) -> list[Card]:
    if rows(model, "levels"):
        return []
    return [
        Card(
            group="need",
            kind="goto",
            title="Add the levels (floors)",
            text="Every room, wall and opening belongs to a level, with its heights.",
            tab="levels",
        )
    ]


def _unscaled(store: Store, pid: str, drawings: list[dict[str, Any]]) -> list[Card]:
    """Plans whose rooms and walls cannot be read yet: without a scale, or a scan nothing is
    traced on."""
    out = []
    for entry in drawings:
        if "page" not in entry or entry.get("kind", "architectural") != "architectural":
            continue
        if entry.get("spaces") or applied_levels(entry):
            continue
        try:
            ex = store.extraction(pid, entry["id"])
        except (NotFound, ValueError):
            continue  # said by the check
        plan = ex.is_raster or ((ex.rooms or ex.tags) and not ex.schedule_rows)
        if not plan or (ex.scale.ratio is not None and not ex.is_raster):
            continue
        what = "Set the scale of" if ex.scale.ratio is None else "Trace the rooms and walls of"
        out.append(
            Card(
                group="need",
                kind="goto",
                title=f"{what} {title(entry)}",
                text="Its scale could not be read. Open it and click two points a known length "
                "apart, or type the scale."
                if ex.scale.ratio is None
                else "It is a scan: BuildMetric cannot read its lines. Open it and trace the "
                "walls and rooms on it.",
                drawing=entry["id"],
                tab="drawings",
            )
        )
    return out


def _sizes(store: Store, pid: str, cards: list[Card]) -> dict[str, tuple[float, float]]:
    places = [(c.drawing, c.boxes) for c in cards]
    places += [(n.drawing, n.boxes) for c in cards for n in c.notes]
    places += [(p["drawing"], p["boxes"]) for c in cards for p in c.proposals]
    places += [(f["drawing"], f["boxes"]) for c in cards for f in c.findings]
    out: dict[str, tuple[float, float]] = {}
    for did in dict.fromkeys(d for d, boxes in places if d and boxes):
        try:
            ex = store.extraction(pid, did)
        except (NotFound, ValueError):
            continue
        out[did] = (ex.width_pt, ex.height_pt)
    return out


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _filled(
    model: dict[str, Any],
    drawings: list[dict[str, Any]],
    boq: list[dict[str, Any]],
    run: dict[str, Any] | None,
    ready: dict[str, Any],
) -> list[str]:
    out = []
    if drawings:
        out.append(f"{_count(len(drawings), 'drawing')} read")
    entries = [
        _count(len(rows(model, key)), one, many)
        for key, one, many in (
            ("rooms", "room entry", "room entries"),
            ("openings", "opening entry", "opening entries"),
            ("walls", "wall", None),
            ("opening_types", "door and window type", None),
            ("footings", "footing entry", "footing entries"),
            ("columns", "column entry", "column entries"),
            ("frame_beams", "beam entry", "beam entries"),
            ("slabs", "slab entry", "slab entries"),
        )
        if rows(model, key)
    ]
    if entries:
        out.append(f"In the model: {', '.join(entries)}")
    if boq:
        mapped = sum(1 for i in boq if not unmapped(i))
        out.append(f"{mapped} of {_count(len(boq), 'BOQ item')} have something that measures them")
    finished = [r for r in rows(model, "rooms") if any((r.get("finishes") or {}).values())]
    if finished and any(i.get("calculator") in FINISH_CALCULATORS for i in boq):
        out.append(f"{_count(len(finished), 'room entry', 'room entries')} with finishes")
    accepted = sum(1 for p in (run or {}).get("proposals", []) if p.get("decision") == "accepted")
    if accepted:
        out.append(f"{_count(accepted, 'suggestion')} of the AI accepted")
    if ready["counts"].get("lines"):
        out.append(f"{_count(ready['counts']['lines'], 'measurement line')} by BuildMetric's rules")
    return out


def _have(drawings: list[dict[str, Any]], boq: list[dict[str, Any]]) -> str:
    return f"{_count(len(drawings), 'drawing')}, {_count(len(boq), 'BOQ item')}"


def _stages(
    files: list[Card],
    reading: bool,
    offer: Next | None,
    decide: list[Card],
    needs: list[Card],
    confirm: list[Card],
    ready: dict[str, Any],
    have: str,
) -> list[Stage]:
    """The six steps, and where the project stands: the first one with something left is now."""
    new = offer is not None and (offer.prepare is not None or any(not a.again for a in offer.apply))
    to_apply = offer is not None and bool(offer.apply) and not new
    open_ = sum(len(c.proposals) for c in decide)
    left = len(needs) - len(files)
    can = ready["ready"] and ready["counts"].get("lines")
    said: list[tuple[Any, str, bool, str]] = [
        (
            "files",
            "Drawings and BOQ",
            not files,
            "; ".join(c.title for c in files) if files else have,
        ),
        (
            "read",
            "Read",
            not reading and not new,
            "reading" if reading else "ready to start" if new else "done",
        ),
        (
            "decide",
            "Your decisions",
            not decide and not to_apply,
            f"{open_} to decide" if open_ else "to put in the model" if to_apply else "none open",
        ),
        ("needs", "Needed from you", not left, f"{left} left" if left else "nothing"),
        (
            "confirm",
            "Check and confirm",
            not confirm,
            f"{len(confirm)} left" if confirm else "done",
        ),
        (
            "excel",
            "Excel",
            False,
            "ready to issue" if ready["issue_ready"] else "can be exported" if can else "not yet",
        ),
    ]
    out: list[Stage] = []
    now = False
    for sid, name, done, text in said:
        # A step after the open one is not "done" yet: what is open may bring more to it.
        out.append(
            Stage(
                id=sid,
                title=name,
                state="todo" if now else "done" if done else "now",
                text="" if now and done else text,
            )
        )
        now = now or not done
    return out


__all__ = ["Card", "View", "assistant", "wanted"]
