"""A consultant's memory: the conventions people accepted on earlier projects of the same design
consultant (or client), kept to propose them on the next one (``app/memory.py``).

A convention is one thing a person decided, with every value it had on the projects remembered
(``Variant``), each with the projects it came from. Nothing here is AI's: a convention is
written only when a person remembers it from a project where it stands checked (no open review
note), and what it proposes on a later project is a proposal a person accepts, with a review note.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["layer_role", "opening_type", "room", "level", "boq_item", "notes"]
KINDS: tuple[Kind, ...] = ("layer_role", "opening_type", "room", "level", "boq_item", "notes")
#: In words, for a person.
KIND_WORDS: dict[str, str] = {
    "layer_role": "Layer roles",
    "opening_type": "Door and window types",
    "room": "Room finishes and heights, by room name",
    "level": "Level heights",
    "boq_item": "BOQ items: what measures them",
    "notes": "General notes: values people accepted",
}
#: A consultant's id (part of a store key).
ID = re.compile(r"c-[0-9a-f]{10}")
#: Kept of each: projects a variant names, history lines, layer names and drawing-number prefixes
#: matched against a new project, conventions of a consultant.
MAX_SOURCES = 50
MAX_LOG = 300
MAX_LAYERS = 3000
MAX_PREFIXES = 50
MAX_CONVENTIONS = 20000


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_Record):
    """A project a value was remembered from."""

    project: str
    #: The project's name when it was remembered.
    name: str
    at: str
    by: str | None = None


class Variant(_Record):
    value: dict[str, Any]
    sources: list[Source] = Field(default_factory=list)


class Convention(_Record):
    key: str
    kind: Kind
    #: What it is about, as matched on a project: a layer's name, a tag, a room name, a level's
    #: id, a BOQ description, the hash of a block of notes.
    subject: str
    #: The subject in words ("Rooms named TOILET: flooring").
    label: str
    variants: list[Variant] = Field(default_factory=list)

    def projects(self) -> int:
        return len({s.project for v in self.variants for s in v.sources})

    def best(self) -> Variant:
        """The value most projects had; of two as common, the one remembered last."""
        _, best = max(
            enumerate(self.variants),
            key=lambda iv: (
                len(iv[1].sources),
                max((s.at for s in iv[1].sources), default=""),
                iv[0],
            ),
        )
        return best


class LogLine(_Record):
    """A line of a consultant's history. The project a line is about is kept apart from its words
    (``what`` does not name it), since not everybody who reads the memory may open it."""

    at: str
    by: str | None = None
    what: str
    project: str | None = None
    #: The project's name then.
    name: str | None = None


class Consultant(_Record):
    """A design consultant (or a client) whose drawings follow the same conventions."""

    id: str
    name: str = Field(min_length=1, max_length=120)
    created: str
    by: str | None = None
    #: What a new project is matched by: its drawings' layer names, the leading letters of their
    #: drawing numbers ("ABC" of "ABC/AR/101").
    layers: list[str] = Field(default_factory=list)
    prefixes: list[str] = Field(default_factory=list)
    conventions: dict[str, Convention] = Field(default_factory=dict)
    log: list[LogLine] = Field(default_factory=list)

    def counts(self) -> dict[str, int]:
        out = dict.fromkeys(KINDS, 0)
        for c in self.conventions.values():
            out[c.kind] += 1
        return out


__all__ = ["KINDS", "KIND_WORDS", "Consultant", "Convention", "Kind", "LogLine", "Source"]
