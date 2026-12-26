"""The part of an unfinished model that can be measured.

``inputs.validate_model_data`` says whether a model is complete, and names every problem. A model
is seldom complete while it is being made, and one blank row is no reason to measure nothing:
here each entry is checked on its own, then against the others, and those not finished are set
aside with their reasons. What is left is a valid ``ProjectModel``. Nothing is guessed: a value
is never filled in, and what refers to an entry set aside is told so (a doubt on its lines, see
``takeoff/unfinished.py``), so that no total looks complete when it is not.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, get_args

from pydantic import BaseModel, ValidationError

from buildmetric.inputs import describe_errors, validate_model_data
from buildmetric.model.building import (
    BAR_MEMBER_KEYS,
    FRAME_KEYS,
    BoqItem,
    DerivedLine,
    ItemExtraLine,
    ProjectInfo,
    ProjectModel,
    Reference,
    reference_problems,
    unmapped,
)
from buildmetric.model.migrations import SchemaVersionError, upgrade_model_data
from buildmetric.model.unfinished import NO_TAG, Doubt, Partial, Unfinished

#: The model's lists, with what an entry of each is called.
_NAMES = {
    "levels": "Level",
    "opening_types": "Opening type",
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
    "lintels": "Lintel rule",
    "staircases": "Staircase",
    "extra_height_areas": "Extra-height area",
    "bar_groups": "Bar group",
    "boq_items": "BOQ item",
}
_CLASSES: dict[str, type[BaseModel]] = {
    key: get_args(ProjectModel.model_fields[key].annotation)[0] for key in _NAMES
}
#: The lines typed under a BOQ item.
_LINES: dict[str, type[BaseModel]] = {"extra_lines": ItemExtraLine, "derived": DerivedLine}
#: What an entry is known by.
_ID = {"opening_types": "tag", "footing_types": "tag", "column_types": "tag", "boq_items": "code"}
#: The calculators an opening changes the quantities of, in the rooms and walls it is in.
OPENING_CALCULATORS = (
    "flooring",
    "skirting",
    "dado",
    "wall_plaster",
    "wall_paint",
    "external_plaster",
    "external_paint",
    "brickwork",
)
_CEILING = ("ceiling_plaster", "ceiling_paint")
#: What the project is called while its own fields are blank.
_NOT_GIVEN = "(not given)"


@dataclass
class Measurable:
    """The model to measure, with what was set aside (None: nothing, it is complete); or no
    model, when nothing of it can be measured. ``problems``: every problem of the model."""

    model: ProjectModel | None
    partial: Partial | None = None
    problems: list[str] = field(default_factory=list)


def measurable(raw: Any) -> Measurable:
    model, problems = validate_model_data(raw)
    if model is not None:
        return Measurable(model)
    if not isinstance(raw, dict):
        return Measurable(None, problems=problems)
    try:
        raw, _ = upgrade_model_data(raw)
    except SchemaVersionError:
        return Measurable(None, problems=problems)
    # A key the model does not have may be a whole list misspelt: refused, as a list that is none.
    known = set(raw) <= set(ProjectModel.model_fields)
    if not known or not all(isinstance(raw.get(key, []), list) for key in _NAMES):
        return Measurable(None, problems=problems)
    sorter = _Sorter(raw)
    found = sorter.model()
    if found is None:
        return Measurable(None, problems=problems)
    return Measurable(found, sorter.partial, problems)


@dataclass
class _Row:
    #: Its place in the model's list, from 1.
    n: int
    raw: dict[str, Any]
    entry: Any
    #: Of a BOQ item: the place each line kept had in the item as given, by list.
    places: dict[str, list[int]] = field(default_factory=dict)


class _Sorter:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.partial = Partial()
        self.rows: dict[str, list[_Row]] = {key: [] for key in _NAMES}
        #: Ids set aside, by list.
        self.gone: dict[str, set[str]] = {key: set() for key in _NAMES}
        self.info = self._info(raw.get("project"))
        for key in _NAMES:
            for n, entry in enumerate(raw.get(key, []), start=1):
                self._read(key, n, entry)

    # -- each entry on its own -----------------------------------------------------------------

    def _read(self, key: str, n: int, raw: Any) -> None:
        if not isinstance(raw, dict):
            self._note(key, n, {}, ["not an entry: expected its fields"])
            return
        if key == "boq_items":
            self._item(n, raw)
            return
        cls = _CLASSES[key]
        try:
            self.rows[key].append(_Row(n, raw, cls.model_validate(raw)))
            return
        except ValidationError as exc:
            problems, at = describe_errors(exc, raw), {err["loc"][:1] for err in exc.errors()}
        if key == "openings" and at == {("type",)} and raw.get("type") in (None, ""):
            entry = cls.model_validate({**raw, "type": NO_TAG})
            self.rows[key].append(_Row(n, raw, entry))
            self._note(key, n, raw, ["its type is not chosen: its size is not known"], kept=True)
            return
        if key == "levels" and (entry := _without(cls, raw, at)) is not None:
            # A level holds everything on it: what is wrong with it is left out, not the level.
            self.rows[key].append(_Row(n, raw, entry))
            self._note(key, n, raw, problems, kept=True)
            return
        self._set_aside(key, n, raw, problems)

    def _info(self, raw: Any) -> ProjectInfo:
        given = raw if isinstance(raw, dict) else {}
        try:
            return ProjectInfo.model_validate(given)
        except ValidationError as exc:
            self.partial.unfinished.append(
                Unfinished(
                    key="project",
                    row=1,
                    what="The project",
                    problems=describe_errors(exc, given),
                    kept=True,
                )
            )
        texts = {k: v for k, v in given.items() if k in ProjectInfo.model_fields}
        texts = {k: v for k, v in texts.items() if isinstance(v, str)}
        return ProjectInfo(**{"name_of_work": _NOT_GIVEN, "building": _NOT_GIVEN, **texts})

    def _item(self, n: int, raw: dict[str, Any]) -> None:
        """A BOQ item stays on the list whatever is wrong with it, not measured yet, as long as
        its unit is known; a line of it that is not finished is left out alone."""
        code = _text(raw.get("code")) or f"(row {n})"
        item = {**raw, "code": code}
        if unmapped(raw):
            item["calculator"] = "not_measured"
        places: dict[str, list[int]] = {}
        for name, cls in _LINES.items():
            lines = raw.get(name)
            if isinstance(lines, list):
                places[name] = [m for m, ln in enumerate(lines) if self._line(code, n, m, ln, cls)]
                item[name] = [lines[m] for m in places[name]]
        problems = [] if _text(raw.get("code")) else ["its number is not filled in"]
        try:
            entry = BoqItem.model_validate(item)
        except ValidationError as exc:
            problems += describe_errors(exc, item)
            entry = _waiting(item)
        if entry is None:
            self._set_aside("boq_items", n, raw, problems)
            return
        self.rows["boq_items"].append(_Row(n, raw, entry, places))
        if problems:
            self._note("boq_items", n, raw, problems, kept=True, item=code)

    def _line(self, code: str, n: int, m: int, raw: Any, cls: type[BaseModel]) -> bool:
        """Whether a line of an item is finished; one that is not is noted."""
        try:
            cls.model_validate(raw)
            return True
        except ValidationError as exc:
            entry = raw if isinstance(raw, dict) else {}
            self._line_out(code, n, m, entry, describe_errors(exc, entry))
            return False

    def _line_out(
        self, code: str, n: int, m: int, entry: dict[str, Any], problems: list[str]
    ) -> None:
        said = _text(entry.get("description"))
        what = f"BOQ item {code}, line {m + 1}" + (f" ({said})" if said else "")
        self.partial.unfinished.append(
            Unfinished(
                key="boq_items",
                row=n,
                level=_text(entry.get("level")),
                what=what,
                problems=problems,
                item=code,
                line=True,
                entry=entry,
            )
        )

    # -- the entries against one another -------------------------------------------------------

    def model(self) -> ProjectModel | None:
        """What is left, valid as a model; None when no level or no BOQ item is."""
        while True:
            if not self.rows["levels"] or not self.rows["boq_items"]:
                return None
            lists = {key: [row.entry for row in rows] for key, rows in self.rows.items()}
            draft = ProjectModel.model_construct(project=self.info, **lists)
            problems = reference_problems(draft)
            if not problems:
                break
            # Ids used twice first: what else names one of them would be taken for the other.
            twice = [p for p in problems if p.field == "unique"]
            if not any([self._drop_lines(problems), *(self._fit(p) for p in twice or problems)]):
                return None  # pragma: no cover - every problem is one _fit knows
        self._openings_unsized(draft)
        plain = {key: [e.model_dump() for e in entries] for key, entries in lists.items()}
        given = {k: v for k, v in self.raw.items() if k in ("schema_version", "ruleset")}
        try:
            return ProjectModel.model_validate(
                {**given, "project": self.info.model_dump(), **plain}
            )
        except ValidationError:
            return None  # the rule set's name, or anything not foreseen: nothing is measured

    def _fit(self, p: Reference) -> bool:
        """Sets aside what does not fit, or takes it out of the entry that names it. Returns
        whether anything changed."""
        if p.field == "unique":
            return any([self._twice(p.key, value) for value in p.value])
        if p.key == "boq_items":
            return self._fit_item(p)
        row = self._row(p.key, p.id)
        if row is None:
            return False
        (value, *_) = p.value
        if p.key == "openings" and p.field != "level":
            return self._fit_opening(row, p, value)
        if p.key == "external_faces" and p.field == "openings":
            face = row.entry
            steps = [_drop(step, "openings", value) for step in face.steps]
            row.entry = _drop(face, "openings", value).model_copy(update={"steps": steps})
            self._broken(row, p, "openings", value, "is not deducted here")
            return True
        follows = None
        if p.key == "beams":
            follows = value if value in self.gone["rooms"] else None
        elif p.key == "bar_groups" and p.field == "member":
            left = any(value in self.gone[key] for key in BAR_MEMBER_KEYS)
            follows = value if left else None
        self._remove(p.key, row, [p.text], follows=follows)
        return True

    def _fit_opening(self, row: _Row, p: Reference, value: str) -> bool:
        op = row.entry
        if p.field == "wall":
            row.entry = op.model_copy(update={"wall": None})
            self._broken(row, p, "walls", value, "is the wall it is in")
        elif value in op.spaces:
            spaces = list(op.spaces)
            spaces.remove(value)
            row.entry = op.model_copy(update={"spaces": spaces})
            self._broken(row, p, "rooms", value, "is on its other side")
            for space in spaces:  # measured as if nothing were on the other side
                self._doubt(space, f"{op.id}: {p.text}", OPENING_CALCULATORS)
        else:
            return False
        return True

    def _broken(self, row: _Row, p: Reference, of: str, value: str, role: str) -> None:
        """An entry that names another one no longer there: its lines need review. Named wrongly
        (nothing set aside has that id), it is itself what is to be finished."""
        if value in self.gone[of]:
            self._doubt(row.entry.id, f"{_NAMES[of]} {value} is not finished, and {role}.")
        else:
            self._doubt(row.entry.id, f"{p.who}: {p.text}")
            self._note(p.key, row.n, row.raw, [p.text], kept=True)

    def _fit_item(self, p: Reference) -> bool:
        if p.field == "circle":
            around = [self._row("boq_items", code) for code in dict.fromkeys(p.value)]
            return any([self._wait(row, [p.text], without="derived") for row in around])
        if p.field in _LINES:
            return False  # done together (``_drop_lines``)
        return self._wait(self._row("boq_items", p.id), [p.text], without="levels")

    def _drop_lines(self, problems: list[Reference]) -> bool:
        """Takes out of their items the lines that do not fit: all of an item at once, since a
        reference names a line by its place."""
        wrong: dict[tuple[str, str], dict[int, list[str]]] = {}
        for p in problems:
            if p.key == "boq_items" and p.field in _LINES and p.id is not None:
                lines = wrong.setdefault((p.id, p.field), {})
                lines.setdefault(int(p.value[0]), []).append(p.text)
        for (code, name), texts in wrong.items():
            row = self._row("boq_items", code)
            assert row is not None  # the draft the problems are of has it
            lines, places = getattr(row.entry, name), row.places[name]
            for at, said in texts.items():
                given = lines[at].model_dump(mode="json", exclude_defaults=True)
                self._line_out(code, row.n, places[at], given, said)
            left = [at for at in range(len(lines)) if at not in texts]
            row.places[name] = [places[at] for at in left]
            item = {**row.entry.model_dump(), name: [lines[at].model_dump() for at in left]}
            try:
                row.entry = BoqItem.model_validate(item)
            except ValidationError as exc:  # it had no other line
                row.entry = _waiting(item)
                self._note("boq_items", row.n, row.raw, describe_errors(exc, item), True, code)
        return bool(wrong)

    def _wait(self, row: _Row | None, problems: list[str], *, without: str) -> bool:
        """An item that cannot be measured yet, kept on the list but for one of its fields."""
        if row is None:
            return False
        before = row.entry
        row.entry = _waiting(before.model_dump(exclude={without}))
        if row.entry == before:
            return False
        self._note("boq_items", row.n, row.raw, problems, True, before.code)
        return True

    def _twice(self, key: str, value: str) -> bool:
        """An id used twice: the first keeps it, and what names it may mean the other."""
        keys = FRAME_KEYS if key in FRAME_KEYS else (key,)
        name = _ID.get(key, "id")
        found = [
            (k, row) for k in keys for row in self.rows[k] if getattr(row.entry, name) == value
        ]
        for k, row in found[1:]:
            text = f"the {'number' if key == 'boq_items' else name} {value} is used twice"
            if key != "boq_items":
                self._remove(k, row, [text], named=False)
                continue
            code = f"{value} (row {row.n})"
            for of in self.partial.unfinished:  # its own lines, noted before it was renamed
                if (of.key, of.row) == (key, row.n):
                    of.item = code
            row.entry = _waiting({**row.entry.model_dump(), "code": code})
            self._note(key, row.n, row.raw, [text], True, code)
        doubt = f"The {name} {value} is used twice: check which one is meant."
        if key == "opening_types":
            for row in self.rows["openings"]:
                if row.entry.type == value:
                    self._doubt(row.entry.id, doubt)
        elif key in ("footing_types", "column_types"):
            for row in self.rows["footings" if key == "footing_types" else "columns"]:
                if row.entry.type == value:
                    self._doubt(row.entry.id, doubt)
        elif key != "boq_items":
            self._doubt(value, doubt)
        return len(found) > 1

    def _openings_unsized(self, draft: ProjectModel) -> None:
        """A door whose size is not known adds no sill to its rooms' floors, and no line of the
        flooring says so."""
        tags = {t.tag for t in draft.opening_types}
        for op in draft.openings:
            if op.type not in tags:
                for space in op.spaces:
                    text = f"Opening {op.id} has no known size: a sill it may add is left out."
                    self._doubt(space, text, ("flooring",))

    # -- setting aside --------------------------------------------------------------------------

    def _row(self, key: str, eid: str | None) -> _Row | None:
        name = _ID.get(key, "id")
        return next((r for r in self.rows[key] if getattr(r.entry, name) == eid), None)

    def _remove(
        self,
        key: str,
        row: _Row,
        problems: list[str],
        *,
        follows: str | None = None,
        named: bool = True,
    ) -> None:
        self.rows[key].remove(row)
        self._set_aside(key, row.n, row.raw, problems, follows=follows, named=named)

    def _set_aside(
        self,
        key: str,
        n: int,
        raw: dict[str, Any],
        problems: list[str],
        *,
        follows: str | None = None,
        named: bool = True,
    ) -> None:
        """Leaves an entry out, and marks what it is part of. ``named``: its id means it (it is
        not that of another entry)."""
        eid = _text(raw.get(_ID.get(key, "id")))
        if eid and named:
            self.gone[key].add(eid)
        self._note(key, n, raw, problems, follows=follows)
        if key == "openings":
            text = f"Opening {eid or f'(row {n})'} is not finished, so it is not deducted here."
            spaces = raw.get("spaces")
            if not isinstance(spaces, list):  # it may be in any room of its level
                rooms = [row.entry for row in self.rows["rooms"]]
                spaces = [r.id for r in rooms if _text(raw.get("level")) in (None, r.level)]
            for entity in [*spaces, raw.get("wall")]:
                if _text(entity):
                    self._doubt(str(entity), text, OPENING_CALCULATORS)
        elif key == "beams" and _text(raw.get("room")):
            text = f"Ceiling beam {eid or f'(row {n})'} is not finished: its sides are left out."
            self._doubt(str(raw["room"]), text, _CEILING)

    def _note(
        self,
        key: str,
        n: int,
        raw: dict[str, Any],
        problems: Iterable[str],
        kept: bool = False,
        item: str | None = None,
        follows: str | None = None,
    ) -> None:
        eid = _text(raw.get(_ID.get(key, "id")))
        what = f"{_NAMES[key]} {eid or f'(row {n})'}"
        said = _text(raw.get("description")) or _text(raw.get("name")) or _text(raw.get("mark"))
        self.partial.unfinished.append(
            Unfinished(
                key=key,
                row=n,
                id=eid,
                level=eid if key == "levels" else _text(raw.get("level")),
                what=what + (f" ({said[:60]})" if said and said != eid else ""),
                problems=list(problems),
                kept=kept,
                item=item,
                follows=follows,
                entry=raw,
            )
        )

    def _doubt(self, entity: str, text: str, calculators: tuple[str, ...] | None = None) -> None:
        self.partial.doubts.append(Doubt(entity=entity, text=text, calculators=calculators))


def _text(value: Any) -> str | None:
    """An id, a tag or a name as text; None when there is none."""
    if value is None or isinstance(value, bool | dict | list):
        return None
    return str(value).strip() or None


def _without(cls: type[BaseModel], raw: dict[str, Any], at: set[tuple]) -> BaseModel | None:
    """A level without the values that are not right; None when its id is one of them."""
    wrong = {loc[0] for loc in at if loc}
    if "id" in wrong or not _text(raw.get("id")):
        return None
    kept = {k: v for k, v in raw.items() if k not in wrong}
    return cls.model_validate({"name": str(raw["id"]), **kept})


def _waiting(item: dict[str, Any]) -> BoqItem | None:
    """The item, not measured yet, with the lines typed for it; None without a unit."""
    kept = {k: item[k] for k in ("unit", "review_note", "levels", "extra_lines", "derived")
            if item.get(k)}  # fmt: skip
    base = {
        "code": item["code"],
        "description": _text(item.get("description")) or "(no description)",
        "calculator": "not_measured",
    }
    for left in (kept, {k: v for k, v in kept.items() if k == "unit"}):
        try:
            return BoqItem.model_validate({**base, **left})
        except ValidationError:
            continue
    return None


def _drop(entry: Any, name: str, value: str) -> Any:
    return entry.model_copy(update={name: [v for v in getattr(entry, name) if v != value]})
