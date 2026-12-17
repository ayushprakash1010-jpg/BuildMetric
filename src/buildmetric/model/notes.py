"""Review notes on model entries (``review_note``): plain text a person reads and clears.

One entry can carry several doubts (a room whose name and whose skirting height were both read by
AI): they are kept in one note, apart, so that reading the drawing again can renew its own and
leave the others.
"""

from __future__ import annotations

from typing import Any

#: Between two doubts of one note.
SEPARATOR = " | "
#: How a doubt about what the drawing itself says starts (a room's name, an opening's tag): it
#: comes from the reading again each time the drawing is applied. Every other doubt is kept.
FROM_DRAWING = "Read from the drawing by AI"


def parts(note: str | None) -> list[str]:
    return [p.strip() for p in (note or "").split(SEPARATOR.strip()) if p.strip()]


def join(*notes: str | None) -> str | None:
    """The doubts of every note, each once; None when there are none."""
    found = list(dict.fromkeys(p for note in notes for p in parts(note)))
    return SEPARATOR.join(found) or None


def add(entry: dict[str, Any], note: str | None) -> None:
    """Adds a doubt to a model entry (plain data), beside those it has."""
    joined = join(entry.get("review_note"), note)
    if joined is not None:
        entry["review_note"] = joined


def from_drawing(note: str | None) -> bool:
    return any(p.startswith(FROM_DRAWING) for p in parts(note))


def kept(note: str | None) -> str | None:
    """The doubts that did not come from the drawing's reading."""
    return join(*(p for p in parts(note) if not p.startswith(FROM_DRAWING)))
