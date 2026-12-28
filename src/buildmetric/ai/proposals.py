"""What the AI proposes, for a person to accept or reject (``ai/prepare.py`` makes them), and
what its check before issue doubts (``ai/check.py``): a ``Doubt`` only points, it has nothing to
accept.

Every proposal says how far it was checked, and code decides that, never the model:

- ``checked``: something on the drawing or in the BOQ says the same (the words stand in the PDF's
  own text at that place; the item's own words name that work);
- ``read_once``: only the AI read it;
- ``conflict``: something says otherwise. These come first.

A checked proposal is still a proposal. Accepting one changes the drawing or the model, with a
note to check, so its lines stay NEEDS_REVIEW until a person clears it. One without a ``value``
only tells a person where to look.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Verdict = Literal["checked", "read_once", "conflict"]
Kind = Literal[
    "sheet",
    "space_name",
    "opening_tag",
    "opening_type",
    "structure_row",
    "structure_tag",
    "note",
    "boq_item",
    "advice",
]
Box = tuple[float, float, float, float]
#: Conflicts first, then what only the AI read.
ORDER: dict[str, int] = {"conflict": 0, "read_once": 1, "checked": 2}


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Proposal(_Record):
    key: str = ""
    kind: Kind
    #: What it proposes, in words.
    text: str
    #: What accepting it does (see ``app/prepare.py:accept``); None: nothing to accept.
    value: dict[str, Any] | None = None
    verdict: Verdict = "read_once"
    reasons: list[str] = Field(default_factory=list)
    #: The drawing, its page (0-based) and revision, and where on it (page points).
    drawing: str | None = None
    page: int | None = None
    revision: int | None = None
    boxes: list[Box] = Field(default_factory=list)
    #: The app's own ids of what it is about (a space S3, an opening O4).
    targets: list[str] = Field(default_factory=list)

    def keyed(self) -> Proposal:
        """With a key that stays the same when the same thing is proposed again at the same
        place, so a rejected proposal stays rejected in a later run."""
        content = [self.kind, self.drawing, self.page, self.revision, self.value]
        content += [[[round(v) for v in b] for b in self.boxes], self.text]
        raw = json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return self.model_copy(update={"key": hashlib.sha256(raw).hexdigest()[:16]})


class Doubt(_Record):
    """Something the AI's check finds doubtful, for a person to look at. Accepting it is not
    possible: a person fixes what needs fixing. Its verdict, decided by code: ``checked`` when
    BuildMetric's own data says the same (the item's own words, the drawing's own text),
    ``read_once`` when only the AI says so. A doubt the code finds unfounded is set aside, and
    said so in its step."""

    key: str = ""
    #: A BOQ item against what measures it, the notes against the model, a name or tag on a
    #: drawing against what is printed there.
    about: Literal["item", "note", "name", "tag"]
    text: str
    verdict: Literal["checked", "read_once"] = "read_once"
    reasons: list[str] = Field(default_factory=list)
    drawing: str | None = None
    page: int | None = None
    revision: int | None = None
    boxes: list[Box] = Field(default_factory=list)
    #: The model's ids of what it is about (rooms, levels), or the drawing's (S3, O4).
    targets: list[str] = Field(default_factory=list)
    #: The BOQ items it is about.
    items: list[str] = Field(default_factory=list)
    #: What it was raised on, as it was then: once any of it changed, it no longer fits.
    basis: dict[str, Any] = Field(default_factory=dict)

    def keyed(self) -> Doubt:
        content = [self.about, self.drawing, self.revision, self.targets, self.items, self.basis]
        content.append(self.text)
        raw = json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return self.model_copy(update={"key": hashlib.sha256(raw).hexdigest()[:16]})


StepStatus = Literal["todo", "running", "done", "failed", "nothing_to_ask"]


class Step(_Record):
    """One thing to read: a file's pages, a drawing's plan, its schedule, its notes, the BOQ; a
    structural drawing's schedules (``structure``) and its members' marks (``members``). A check
    reads the BOQ items against what measures them (``check_items``), the notes against the
    model (``check_notes``) and the names and tags of a plan against the picture
    (``check_names``)."""

    id: str
    kind: Literal[
        "sheets",
        "schedule",
        "structure",
        "plan",
        "members",
        "notes",
        "boq",
        "check_items",
        "check_notes",
        "check_names",
    ]
    title: str
    drawing: str | None = None
    #: Questions it takes (each one request, when its answer is not kept already).
    questions: int = 0
    #: What is sent, in words, for the person who starts the run.
    sends: str = ""
    status: StepStatus = "todo"
    message: str = ""
    #: What was asked about and not answered: never dropped in silence.
    unread: list[str] = Field(default_factory=list)
    #: A page without text of its own (a scan) is sent only after a person looked at it and
    #: confirmed it shows no rates or amounts: "needed" until then, then "done".
    look: Literal["needed", "done"] | None = None


RunStatus = Literal["queued", "running", "waiting", "done", "stopped", "failed"]
RunPurpose = Literal["prepare", "check"]


class Run(_Record):
    id: str
    model: str
    #: Preparing the project (proposals) or checking it before issue (doubts).
    purpose: RunPurpose = "prepare"
    by: str | None = None
    started: datetime = Field(default_factory=lambda: datetime.now(UTC))
    ended: datetime | None = None
    status: RunStatus = "queued"
    message: str = ""
    #: A waiting run asks again after this (the day's limit, a busy service).
    resume_at: datetime | None = None
    steps: list[Step] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)
    doubts: list[Doubt] = Field(default_factory=list)
    #: What the project was when a check began (its model's hash): the doubts are of that. Of a
    #: Prepare run, what there was to read (``app/prepare.py:sources``).
    basis: str | None = None
    #: Drawing -> the size of its page (points), to show a proposal's place cut out of it.
    pages: dict[str, tuple[float, float]] = Field(default_factory=dict)
    #: Started for an estimate: the estimate, and the other blocks' projects whose answers are
    #: taken for the same question (the same question sends nothing a second time).
    estimate: str | None = None
    shared: list[str] = Field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running", "waiting")
