"""What of a model is not finished: a row still blank, an opening without its type, a BOQ item
without its finish. The rest is measured (``buildmetric.partial`` sorts one from the other), and
the takeoff says of each what it leaves out (``takeoff/unfinished.py``)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

#: The type an opening without one is measured as: never in the schedule, so its size is unknown
#: wherever it would be deducted.
NO_TAG = "(no tag)"


class Unfinished(BaseModel):
    """An entry left out of the takeoff, wholly, or (``kept``) but for what is wrong with it."""

    #: The model's list it is in ("walls"), and its place there, from 1.
    key: str
    row: int
    id: str | None = None
    level: str | None = None
    #: What it is, in words: "Wall W3", "Wall (row 5)".
    what: str
    problems: list[str]
    kept: bool = False
    #: The BOQ item it is, or whose line it is.
    item: str | None = None
    #: A line typed for that item, or derived from others: it is left out, the item is measured.
    line: bool = False
    #: The entry it is left out with (the bars of an unfinished footing): not an error of its own.
    follows: str | None = None
    #: As it is in the model: what is known of it says which items would measure it.
    entry: dict[str, Any] = Field(default_factory=dict)


class Doubt(BaseModel):
    """What is measured otherwise than it will be once an unfinished entry is finished."""

    #: The entry (or level) whose lines need review.
    entity: str
    text: str
    #: Only the lines of these calculators; None: of all.
    calculators: tuple[str, ...] | None = None


class Partial(BaseModel):
    """What a takeoff leaves out, and what it touches."""

    unfinished: list[Unfinished] = Field(default_factory=list)
    doubts: list[Doubt] = Field(default_factory=list)
