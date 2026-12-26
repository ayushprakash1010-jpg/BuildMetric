"""What a drawing gave a model entry (``as_read``), beside what the entry holds now.

A size, a count or a type read from a drawing can be changed by a person: measured on site,
corrected, decided otherwise. ``as_read`` keeps what the drawing said, so that a value that
differs from it is known to be by hand: the Trace says so, and applying the drawing again keeps
it, with a review note where the drawing says something else than it did.

Written only by applying a drawing (``drawing/``) and by taking a schedule's size on the Check
tab. For a value by hand it is what the drawing says now; for any other, what the drawing said
when the value was read. Entries applied before this was kept have none: which of their values
are by hand is then known only while the drawing still reads as it did (``same_reading``).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from buildmetric.model import notes
from buildmetric.model.enums import Provenance

#: What a drawing gives the entries of each list; fields that only mean something together (a
#: column is rectangular or circular, bars are counted or spaced) are one group.
FIELDS: dict[str, tuple[tuple[str, ...], ...]] = {
    "opening_types": (("kind",), ("width_mm",), ("height_mm",), ("sill_mm",)),
    "rooms": (
        ("name",),
        ("length_mm",),
        ("breadth_mm",),
        ("count",),
        ("wall_lengths_mm",),
        ("cutouts",),
    ),
    "openings": (("type",), ("count",), ("spaces",), ("wall",), ("wall_thickness_mm",)),
    "walls": (("length_mm",), ("thickness_mm",)),
    "external_faces": (("length_mm",), ("openings",)),
    "footing_types": (("length_mm",), ("breadth_mm",), ("depth_mm",), ("slope_height_mm",)),
    "column_types": (("width_mm", "depth_mm", "diameter_mm"),),
    "footings": (("type",), ("count",)),
    "columns": (("type",), ("count",)),
    "frame_beams": (
        ("length_mm",),
        ("width_mm",),
        ("depth_mm",),
        ("count",),
        ("slab_thickness_mm",),
        ("on_ground",),
    ),
    "slabs": (("length_mm",), ("breadth_mm",), ("thickness_mm",), ("count",), ("openings",)),
    "bar_groups": (("dia_mm",), ("per_member", "spacing_mm"), ("layer",), ("along",)),
}
#: Fields where nothing is an answer (no cut-outs, not on the ground), not a value left empty.
_NONE_IS_A_VALUE = {"wall_lengths_mm", "cutouts", "openings", "on_ground", "layer"}
#: Fields that name other entries: a drawing read again may give those other ids.
REFERENCES = {"openings": ("spaces", "wall"), "external_faces": ("openings",)}

_CONFLICT = "Set by hand:"
_NOT_KNOWN = "Taken from the drawing again:"


@dataclass
class Carried:
    """What became of an earlier entry's values when the drawing was read again."""

    #: By hand, kept: the drawing says what it said before.
    kept: list[str] = field(default_factory=list)
    #: By hand, kept, though the drawing says something else now.
    conflicts: list[str] = field(default_factory=list)
    #: The drawing's own values, replaced by what it says now (the old ones).
    replaced: list[str] = field(default_factory=list)
    #: Replaced too, where nobody recorded whether the old value was by hand.
    not_known: list[str] = field(default_factory=list)

    @property
    def note(self) -> str | None:
        """The review note for a person to decide by; None where nothing is to be decided."""
        return notes.join(
            f"{_CONFLICT} {'; '.join(self.conflicts)}. Keep it, or enter the drawing's; then "
            "clear this note"
            if self.conflicts
            else None,
            f"{_NOT_KNOWN} {'; '.join(self.not_known)}. If the earlier value was set by hand, "
            "enter it again; then clear this note"
            if self.not_known
            else None,
        )


def _value(entry: Any, name: str) -> Any:
    if name == "along":  # the direction of a bar that takes its length from its member
        return _field(_field(entry, "from_member"), "along")
    return _field(entry, name)


def _field(entry: Any, name: str) -> Any:
    return entry.get(name) if isinstance(entry, Mapping) else getattr(entry, name, None)


def _typed(entry: Mapping[str, Any]) -> bool:
    """Whether a person entered the entry (the model's default when it does not say)."""
    return entry.get("provenance") in (None, Provenance.USER_INPUT.value)


def _plain(value: Any) -> Any:
    """A value as it is compared: nothing is None however it is written, and lists count by what
    is in them, not by their order."""
    if value is None or value is False or value in ("", "none") or value == []:
        return None
    if isinstance(value, list | tuple):
        return tuple(sorted((_plain(v) for v in value), key=repr))
    if isinstance(value, Mapping) or hasattr(value, "length_mm"):  # a cut-out, a slab opening
        size = [_value(value, k) for k in ("length_mm", "breadth_mm")]
        return (*size, _value(value, "count") or 1)
    return getattr(value, "value", value)


def _same(a: Any, b: Any) -> bool:
    return _plain(a) == _plain(b)


def _text(value: Any) -> str:
    plain = _plain(value)
    if plain is None:
        return "none"
    if not isinstance(plain, tuple):
        return str(plain)
    each = (
        f"{v[0]} x {v[1]}" + (f" ({v[2]} nos)" if v[2] != 1 else "") if isinstance(v, tuple) else v
        for v in plain
    )
    return " + ".join(map(str, each))


def record(key: str, entry: dict[str, Any], read: Mapping[str, Any] | None = None) -> None:
    """Keeps in an entry what the drawing gave it: its values as drafted, or ``read``."""
    source = entry if read is None else read
    entry["as_read"] = {
        name: copy.deepcopy(_value(source, name)) for group in FIELDS[key] for name in group
    }


def as_drawn(entry: Mapping[str, Any], name: str) -> Any:
    """What the drawing gave for a field; the entry's own value where that is not recorded."""
    read = entry.get("as_read") or {}
    return read[name] if name in read else _value(entry, name)


def by_hand(entry: Any) -> dict[str, tuple[Any, Any]]:
    """The fields of an entry (plain data or a model) that are not what the drawing gave: field
    -> (the value now, the drawing's)."""
    found = {}
    for name, read in (_value(entry, "as_read") or {}).items():
        now = _value(entry, name)
        if name == "along" and _value(entry, "from_member") is None:
            continue  # its segments are given instead
        if not _same(now, read):
            found[name] = (now, read)
    return found


def by_hand_text(entry: Any, *, skip: tuple[str, ...] = ()) -> str:
    """What is by hand, as "length_mm 5500 (read 5700), count 3 (read 2)"; "" when nothing is."""
    return ", ".join(
        f"{name} {_text(now)} ({'not read' if _plain(read) is None else f'read {_text(read)}'})"
        for name, (now, read) in by_hand(entry).items()
        if name not in skip
    )


def carry(
    key: str, old: Mapping[str, Any], entry: dict[str, Any], *, same_reading: bool = False
) -> Carried:
    """Sets an entry read again (``as_read``: what the drawing says now) to what ``old``, the same
    entry before, holds by hand; every other value is the drawing's. What the drawing leaves
    empty keeps what the entry had.

    ``same_reading``: the drawing reads as it did when ``old`` was applied, so in an entry
    without a record whatever differs was changed by hand."""
    out = Carried()
    read, was = entry["as_read"], old.get("as_read")
    typed = _typed(old)
    references = REFERENCES.get(key, ())
    for group in FIELDS[key]:
        now = {n: read.get(n) for n in group}
        had = {n: _value(old, n) for n in group}
        changed = [n for n in group if not _same(had[n], now[n])]
        known = isinstance(was, Mapping) and all(n in was for n in group)
        before = {n: was[n] for n in group} if known and was is not None else {}
        hand = (
            any(not _same(had[n], before[n]) for n in group) if known else (same_reading or typed)
        )
        if changed and not _left_empty(group, had):
            if _left_empty(group, now):
                _set(entry, had)
                if known and not hand:
                    read.update(copy.deepcopy(before))  # its value is still an earlier reading's
                continue
            if hand:
                _set(entry, had)
                moved = (
                    any(not _same(before[n], now[n]) for n in group) if known else not same_reading
                )
                said = _difference(changed, had, now, before if known and moved else None)
                (out.conflicts if moved else out.kept).append(said)
                continue
            if known:
                out.replaced += [f"{n} {_text(had[n])}" for n in changed if had[n] is not None]
            elif group[0] not in references:
                out.not_known.append(
                    ", ".join(
                        f"{n} {_text(now[n])} (the model had {_text(had[n])})" for n in changed
                    )
                )
        # Written alike, a list keeps the words a person gave its parts (a cut-out's name).
        _set(entry, now if changed else {n: had[n] or now[n] for n in group})
    return out


def renew(
    key: str, entry: dict[str, Any], read: Mapping[str, Any], *, same_reading: bool = False
) -> None:
    """A type read again whose values stay as they are (a door or window type: the Check tab asks
    where the schedule says otherwise): only what the drawing gave is brought up to date."""
    was = entry.get("as_read")
    typed = _typed(entry)
    kept: dict[str, Any] = {}
    for name in (n for group in FIELDS[key] for n in group):
        has, says = _value(entry, name), read.get(name)
        known = isinstance(was, Mapping) and name in was
        if _same(has, says):
            kept[name] = says
        elif known and was is not None and _same(has, was[name]):
            kept[name] = was[name]  # not by hand: an earlier reading's
        elif known or typed or same_reading:
            kept[name] = says
    entry["as_read"] = kept


def rename(key: str, entry: dict[str, Any], renamed: Mapping[str, str]) -> None:
    """Names the entries that were read again under a new id by it, in ``as_read`` too."""
    for name in REFERENCES.get(key, ()):
        for holder in (entry, entry.get("as_read") or {}):
            value = holder.get(name)
            if isinstance(value, list):
                holder[name] = [renamed.get(v, v) for v in value]
            elif value:
                holder[name] = renamed.get(value, value)


def note_of(note: str | None) -> str | None:
    """The part of a review note that ``Carried.note`` wrote, still to be decided."""
    return notes.join(*(p for p in notes.parts(note) if p.startswith((_CONFLICT, _NOT_KNOWN))))


def without_note(note: str | None) -> str | None:
    """A review note without the part that ``Carried.note`` wrote."""
    return notes.join(*(p for p in notes.parts(note) if not p.startswith((_CONFLICT, _NOT_KNOWN))))


def _left_empty(group: tuple[str, ...], values: Mapping[str, Any]) -> bool:
    return all(_plain(values[n]) is None and n not in _NONE_IS_A_VALUE for n in group)


def _set(entry: dict[str, Any], values: Mapping[str, Any]) -> None:
    for name, value in values.items():
        if name == "along":
            if isinstance(entry.get("from_member"), dict):
                entry["from_member"]["along"] = value
        elif value is not None:
            entry[name] = copy.deepcopy(value)
        elif name in _NONE_IS_A_VALUE:
            entry.pop(name, None)
        elif name in entry:
            entry[name] = None


def _difference(
    changed: list[str],
    had: Mapping[str, Any],
    now: Mapping[str, Any],
    before: Mapping[str, Any] | None,
) -> str:
    return ", ".join(
        f"{n} {_text(had[n])} (the drawing says {_text(now[n])}"
        + (f" now, {_text(before[n])} before)" if before is not None else ")")
        for n in changed
    )


__all__ = [
    "FIELDS",
    "REFERENCES",
    "Carried",
    "as_drawn",
    "by_hand",
    "by_hand_text",
    "carry",
    "note_of",
    "record",
    "rename",
    "renew",
    "without_note",
]
