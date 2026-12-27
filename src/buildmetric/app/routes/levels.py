"""The levels of a project: one renamed with everything on it."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from buildmetric.app import floors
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
