"""The AI helper on a project: its suggestions, the consent and the client-data mark, and
Prepare's runs and decisions. It proposes only; everything sent goes through
``Context.gateway``."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from buildmetric.ai import AIError, suggest_boq_mapping, suggest_layer_roles, suggest_room_finishes
from buildmetric.ai.gateway import CLIENT_DATA_ON_FREE_TIER, blocked
from buildmetric.ai.prepare import plan_run
from buildmetric.app import memory
from buildmetric.app.auth import need
from buildmetric.app.jobs import RunConflict
from buildmetric.app.prepare import Accepted, StoreProject, accept, sources, view
from buildmetric.app.routes.common import current_time
from buildmetric.app.routes.context import Context, by


class AiItems(BaseModel):
    #: BOQ rows to map (code, unit, description); None maps the model's BOQ items.
    items: list[dict[str, Any]] | None = None


class AiConsent(BaseModel):
    allowed: bool


class ClientData(BaseModel):
    """Whether the project holds a client's real drawings, BOQ or other data (an owner says)."""

    model_config = ConfigDict(extra="forbid")
    client_data: bool


class AiLook(BaseModel):
    """A person looked at a page without text of its own (a scan) and confirms it shows no
    rates or amounts, so it may be sent; False takes that back."""

    model_config = ConfigDict(extra="forbid")
    looked: bool


class AiDecision(BaseModel):
    keys: Annotated[list[str], Field(min_length=1, max_length=2000)]
    accept: bool


def register(app: FastAPI, ctx: Context) -> None:
    """The AI helper on one project."""
    store, runs, ai_on = ctx.store, ctx.runs, ctx.ai_on

    # -- suggestions -----------------------------------------------------------------------

    @app.post("/api/projects/{pid}/ai/boq", dependencies=[need("project.ai")])
    def ai_boq(pid: str, body: AiItems | None = None) -> dict[str, Any]:
        model = ctx.gateway(pid)
        items = (body.items if body and body.items is not None else None) or [
            {"code": i.get("code"), "unit": i.get("unit"), "description": i.get("description")}
            for i in store.model(pid).get("boq_items", [])
        ]
        try:
            found = suggest_boq_mapping(model, items)
        except AIError as exc:
            raise HTTPException(502, str(exc)) from exc
        store.audit(pid, "AI suggestions asked", f"BOQ mapping for {len(items)} item(s)")
        asked = sum(1 for i in items if i.get("code") and i.get("description"))
        return {"suggestions": [s.model_dump() for s in found], "asked": asked}

    @app.post("/api/projects/{pid}/ai/finishes", dependencies=[need("project.ai")])
    def ai_finishes(pid: str) -> dict[str, Any]:
        model = ctx.gateway(pid)
        current = store.model(pid)
        known = memory.covered(store, pid, "rooms")  # the consultant memory proposes these
        names = [
            r.get("name")
            for r in current.get("rooms", [])
            if r.get("name") and memory.room_name(r["name"]) not in known
        ]
        items = current.get("boq_items", [])
        found = []
        if names:
            try:
                found = suggest_room_finishes(model, names, items)
            except AIError as exc:
                raise HTTPException(502, str(exc)) from exc
            store.audit(pid, "AI suggestions asked", f"finishes for {len(set(names))} room name(s)")
        return {"suggestions": [s.model_dump() for s in found], "remembered": len(known)}

    @app.post("/api/projects/{pid}/drawings/{did}/ai/layers", dependencies=[need("project.ai")])
    def ai_layers(pid: str, did: str) -> dict[str, Any]:
        model = ctx.gateway(pid)
        known = memory.covered(store, pid, "layers")  # the consultant memory proposes these
        every = sorted(store.extraction(pid, did).layer_profile)
        layers = [name for name in every if memory.layer(name) not in known]
        found = []
        if layers:
            try:
                found = suggest_layer_roles(model, layers)
            except AIError as exc:
                raise HTTPException(502, str(exc)) from exc
            store.audit(pid, "AI suggestions asked", f"roles for {len(layers)} layer name(s)")
        return {
            "suggestions": [s.model_dump() for s in found],
            "remembered": len(every) - len(layers),
        }

    # -- consent, and what stands in the way -----------------------------------------------

    @app.get("/api/projects/{pid}/ai", dependencies=[need("project.read")])
    def ai_view(pid: str) -> dict[str, Any]:
        """Whether AI is allowed here, what its latest run did, and what a person decided."""
        consent = store.ai_consent(pid)
        run, live = runs.latest(pid)
        holds, tier = store.client_data(pid), ctx.tier()
        return {
            "enabled": ai_on,
            "consent": consent,
            "client_data": holds,
            "tier": tier,
            "blocked": CLIENT_DATA_ON_FREE_TIER if blocked(holds is not None, tier) else None,
            "model": ctx.settings().model,
            "requests_last_day": len(store.ai_requests(pid, current_time())),
            "run": None if run is None else view(store, pid, run),
            "live": live,
        }

    @app.put("/api/projects/{pid}/ai/consent", dependencies=[need("project.ai_consent")])
    def ai_consent(pid: str, body: AiConsent) -> dict[str, Any]:
        if body.allowed:
            ctx.require_ai()
        if body.allowed != (store.ai_consent(pid) is not None):
            store.set_ai_consent(pid, body.allowed)
        if not body.allowed:
            runs.stop(pid, "AI is no longer allowed for this project.")
        return ai_view(pid)

    @app.put("/api/projects/{pid}/ai/client-data", dependencies=[need("project.ai_consent")])
    def ai_client_data(pid: str, body: ClientData) -> dict[str, Any]:
        """Marks the project as holding a client's real data, or not (an owner's statement).
        Marked, nothing of it is sent on a key declared free tier."""
        if body.client_data != (store.client_data(pid) is not None):
            store.set_client_data(pid, body.client_data)
        if body.client_data and ctx.tier() != "paid":
            runs.stop(pid, f"{CLIENT_DATA_ON_FREE_TIER}.")
        return ai_view(pid)

    @app.put("/api/projects/{pid}/ai/scans/{did}", dependencies=[need("project.ai")])
    def ai_scan(pid: str, did: str, body: AiLook, request: Request) -> dict[str, Any]:
        """Records that a person looked at this revision of a page that BuildMetric cannot read in
        full (a scan, text drawn as lines, a picture on it) for prices. Nothing is sent."""
        entry = store.drawing_entry(pid, did)
        page = f"{entry['filename']} page {entry.get('page', 0) + 1}"
        if body.looked:
            ctx.require_ai()
            seen = {
                "revision": int(entry.get("revision", 1)),
                "by": by(request),
                "at": current_time().isoformat(timespec="seconds"),
            }
            store.update_drawing(pid, did, ai_scan=seen)
            store.audit(pid, "page looked at before AI", f"{page}: it shows no rates or amounts")
        elif entry.get("ai_scan"):
            store.update_drawing(pid, did, ai_scan=None)
            store.audit(pid, "page look taken back", page)
        return {"entry": store.drawing_entry(pid, did)}

    # -- Prepare ---------------------------------------------------------------------------

    @app.get("/api/projects/{pid}/ai/plan", dependencies=[need("project.read")])
    def ai_plan(pid: str) -> dict[str, Any]:
        """What a run would ask and send. Nothing is sent by this."""
        steps = plan_run(StoreProject(store, pid))
        return {
            "steps": [step.model_dump(mode="json") for step in steps],
            "questions": sum(step.questions for step in steps),
        }

    @app.post("/api/projects/{pid}/ai/prepare", dependencies=[need("project.ai")])
    def ai_prepare(pid: str, request: Request) -> dict[str, Any]:
        ctx.gateway(pid)
        try:
            run = runs.start(pid, by(request), basis=sources(store, pid))
        except RunConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        store.audit(
            pid, "AI run started", f"{run.model}: {sum(s.questions for s in run.steps)} question(s)"
        )
        return ai_view(pid)

    @app.post("/api/projects/{pid}/ai/resume", dependencies=[need("project.ai")])
    def ai_resume(pid: str) -> dict[str, Any]:
        ctx.gateway(pid)
        try:
            runs.resume(pid)
        except RunConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        return ai_view(pid)

    @app.post("/api/projects/{pid}/ai/stop", dependencies=[need("project.ai")])
    def ai_stop(pid: str) -> dict[str, Any]:
        store.meta(pid)
        runs.stop(pid)
        return ai_view(pid)

    @app.post("/api/projects/{pid}/ai/decide", dependencies=[need("project.ai")])
    def ai_decide(pid: str, body: AiDecision) -> dict[str, Any]:
        """Accepts or rejects proposals of the latest run. Nothing is sent by this."""
        run, _ = runs.latest(pid)
        known = {p.key: p for p in run.proposals} if run else {}
        if not all(key in known for key in body.keys):
            raise HTTPException(404, "A proposal is not in the latest run: reload the page.")
        decided = store.ai_decisions(pid)
        chosen = [
            known[key]
            for key in dict.fromkeys(body.keys)
            if (decided.get(key) or {}).get("decision") != "accepted"
        ]
        if body.accept:
            done = accept(store, pid, chosen)
            keys = done.accepted
        else:
            done = Accepted()
            keys = [p.key for p in chosen]
            store.audit(pid, "AI proposals rejected", [p.text for p in chosen][:50])
        decision = "accepted" if body.accept else "rejected"
        store.add_ai_decisions(
            pid, {key: {"decision": decision, "text": known[key].text} for key in keys}
        )
        return {**ai_view(pid), "done": done.model_dump(mode="json")}
