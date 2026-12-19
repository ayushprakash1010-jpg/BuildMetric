"""The consultant memory (``app/memory.py``: code only, nothing is sent): the consultants, and
what a project remembers into one or takes from it."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from buildmetric.app import memory
from buildmetric.app.auth import need
from buildmetric.app.routes.common import opener
from buildmetric.app.routes.context import Context
from buildmetric.app.store import Store


class MemoryRemember(BaseModel):
    """What a person ticked to remember from a project: into a consultant's memory, or a new
    one's by ``name``."""

    model_config = ConfigDict(extra="forbid")
    keys: Annotated[list[str], Field(min_length=1, max_length=5000)]
    consultant: str | None = None
    name: Annotated[str | None, Field(max_length=120)] = None


class MemoryDecision(BaseModel):
    """What the consultant memory proposes that a person accepts, or rejects."""

    model_config = ConfigDict(extra="forbid")
    keys: Annotated[list[str], Field(min_length=1, max_length=5000)]
    accept: bool


class ConsultantChoice(BaseModel):
    """The consultant whose memory proposes to a project (None: none)."""

    model_config = ConfigDict(extra="forbid")
    consultant: str | None


class ConsultantName(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=120)]


class MemoryForget(BaseModel):
    """Conventions to take out of a consultant's memory, or everything one project gave."""

    model_config = ConfigDict(extra="forbid")
    keys: Annotated[list[str], Field(max_length=20000)] = []
    project: str | None = None


def register(app: FastAPI, ctx: Context) -> None:
    """The consultants' memories, and a project's use of one."""
    store, gate = ctx.store, ctx.gate

    @app.get("/api/memory", dependencies=[need("signed_in")])
    def memory_list() -> list[dict[str, Any]]:
        """Every consultant's memory, with how much it holds."""
        out = []
        for raw in store.consultants():
            found = memory.load(store, raw["id"])
            if found is None:
                out.append({"id": raw["id"], "name": raw.get("name"), "broken": True})
                continue
            sources = {
                s.project for c in found.conventions.values() for v in c.variants for s in v.sources
            }
            out.append(
                {
                    "id": found.id,
                    "name": found.name,
                    "created": found.created,
                    "counts": found.counts(),
                    "conventions": len(found.conventions),
                    "projects": len(sources),
                }
            )
        return out

    @app.get("/api/memory/{mid}", dependencies=[need("signed_in")])
    def memory_detail(mid: str, request: Request) -> dict[str, Any]:
        """A consultant's conventions and where they came from (a project the person may not
        open is named "another project")."""
        return memory.consultant_view(consultant_of(store, mid), opener(gate, request))

    @app.patch("/api/memory/{mid}", dependencies=[need("settings")])
    def memory_rename(mid: str, body: ConsultantName, request: Request) -> dict[str, Any]:
        consultant_of(store, mid)
        try:
            renamed = memory.rename(store, mid, body.name)
        except memory.Refused as exc:
            raise HTTPException(400, str(exc)) from exc
        return memory.consultant_view(renamed, opener(gate, request))

    @app.delete("/api/memory/{mid}", dependencies=[need("settings")])
    def memory_delete(mid: str) -> dict[str, Any]:
        """Deletes a consultant's memory. Projects that chose it keep what they accepted from it
        (with its review notes); it proposes nothing more. A record that cannot be read (edited
        by hand) can be deleted too."""
        if store.consultant(mid) is None:
            raise HTTPException(404, "No such consultant in the memory.")
        store.delete_consultant(mid)
        return {"deleted": mid}

    @app.post("/api/memory/{mid}/forget", dependencies=[need("settings")])
    def memory_forget(mid: str, body: MemoryForget, request: Request) -> dict[str, Any]:
        consultant_of(store, mid)
        gone = memory.forget(store, mid, body.keys) if body.keys else 0
        if body.project:
            gone += memory.forget_project(store, mid, body.project)
        return {
            "forgotten": gone,
            **memory.consultant_view(consultant_of(store, mid), opener(gate, request)),
        }

    # -- a project's memory ----------------------------------------------------------------

    @app.get("/api/projects/{pid}/memory", dependencies=[need("project.read")])
    def project_memory(pid: str, consultant: str | None = None) -> dict[str, Any]:
        """The project's consultant, those whose drawings look alike, what its memory proposes
        and what this project could teach. Nothing is changed and nothing is sent."""
        store.meta(pid)
        return memory.project_view(store, pid, consultant)

    @app.put("/api/projects/{pid}/memory/consultant", dependencies=[need("project.edit")])
    def project_consultant(pid: str, body: ConsultantChoice) -> dict[str, Any]:
        meta = store.meta(pid)
        if body.consultant is not None:
            chosen = consultant_of(store, body.consultant)
            store.set_consultant(pid, chosen.id)
            store.audit(pid, "consultant chosen", chosen.name)
        elif meta.get("consultant"):
            store.set_consultant(pid, None)
            store.audit(pid, "consultant no longer chosen")
        return memory.project_view(store, pid)

    @app.post("/api/projects/{pid}/memory/remember", dependencies=[need("project.edit")])
    def project_remember(pid: str, body: MemoryRemember) -> dict[str, Any]:
        """Writes what a person ticked into a consultant's memory. Nothing is sent."""
        try:
            done = memory.remember(store, pid, list(body.keys), mid=body.consultant, name=body.name)
        except memory.Refused as exc:
            raise HTTPException(409, str(exc)) from exc
        return {**memory.project_view(store, pid), "done": done.model_dump()}

    @app.post("/api/projects/{pid}/memory/decide", dependencies=[need("project.edit")])
    def project_memory_decide(pid: str, body: MemoryDecision) -> dict[str, Any]:
        """Accepts (each changed entry keeps a review note) or rejects what the memory
        proposes. Nothing is sent."""
        store.meta(pid)
        keys = list(dict.fromkeys(body.keys))
        if body.accept:
            done = memory.accept(store, pid, keys)
        else:
            done = memory.Decided(accepted=[])
            memory.reject(store, pid, keys)
        return {**memory.project_view(store, pid), "done": done.model_dump()}


def consultant_of(store: Store, mid: str) -> memory.Consultant:
    found = memory.load(store, mid)
    if found is None:
        raise HTTPException(404, "No such consultant in the memory.")
    return found
