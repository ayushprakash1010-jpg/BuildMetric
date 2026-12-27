"""The levels of a project: one renamed with everything on it, a finished floor repeated on
others."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from buildmetric.app import floors, repeat
from buildmetric.app.auth import need
from buildmetric.app.routes.common import stored_model
from buildmetric.app.routes.context import Context
from buildmetric.app.store import Stale


class RenameLevel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: str = Field(max_length=200)
    to: str = Field(max_length=200)
    #: False: only says what it would do.
    apply: bool = False
    #: The version of the model the page shows (``Stale``).
    version: str | None = Field(None, max_length=64)


#: Levels a floor is repeated on at a time.
MAX_TARGETS = 60


class RepeatTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(max_length=200)
    #: The name of a level that is not in the model yet.
    name: str | None = Field(None, max_length=200)


class RepeatLevel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: str = Field(max_length=200)
    targets: list[RepeatTarget] = Field(min_length=1, max_length=MAX_TARGETS)
    #: What of the floor: its rooms, openings, walls and outside faces; its frame and bars; the
    #: lines typed for BOQ items on it.
    parts: list[Literal["floor", "frame", "lines"]] = Field(
        default_factory=lambda: list(repeat.ALL_PARTS), min_length=1
    )
    #: The items measuring only some levels that are to measure the new ones too; None: every one
    #: that measures the floor, but where another item measures the same there.
    items: list[str] | None = None
    #: What is on a level already gives way: a person was asked.
    replace: bool = False
    #: False: only says what it would do.
    apply: bool = False
    #: The version of the model the page shows (``Stale``).
    version: str | None = Field(None, max_length=64)


def register(app: FastAPI, ctx: Context) -> None:
    store = ctx.store

    @app.post("/api/projects/{pid}/levels/rename", dependencies=[need("project.edit")])
    def rename_level(pid: str, body: RenameLevel) -> dict[str, Any]:
        """Renames a level: its entries, the BOQ items that name it and what is recorded of the
        drawings applied to it name the new id, as one change (Undo takes it back whole). Without
        ``apply`` nothing changes: the answer says what goes with it, and which verifications
        and baselines name the level as it was."""
        try:
            if not body.apply:
                return floors.look_at_rename(store, pid, body.level, body.to).said()
            floors.rename_level(store, pid, body.level, body.to, version=body.version)
        except Stale as exc:
            raise HTTPException(409, exc.detail()) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"meta": store.meta(pid), **stored_model(store, pid)}

    @app.post("/api/projects/{pid}/levels/repeat", dependencies=[need("project.edit")])
    def repeat_level(pid: str, body: RepeatLevel) -> dict[str, Any]:
        """Repeats a floor on other levels, in entries of their own, as one change (Undo takes it
        back whole). Without ``apply`` nothing changes: the answer says what is copied, what is
        on each level already and what is left out. A level that is not empty is a 409, unless
        ``replace``."""
        targets = [(t.id, t.name) for t in body.targets]
        try:
            if not body.apply:
                return repeat.look_at_repeat(store, pid, body.level, targets, body.parts).said()
            repeat.repeat_level(
                store,
                pid,
                body.level,
                targets,
                body.parts,
                items=body.items,
                replace=body.replace,
                version=body.version,
            )
        except Stale as exc:
            raise HTTPException(409, exc.detail()) from exc
        except repeat.NotEmpty as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"meta": store.meta(pid), **stored_model(store, pid)}
