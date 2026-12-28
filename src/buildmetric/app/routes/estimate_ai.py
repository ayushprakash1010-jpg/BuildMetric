"""AI and the consultant memory across an estimate's blocks: each block's readiness, and a run
for every block whose project allows it."""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request

from buildmetric.ai import AIError
from buildmetric.ai.check import plan_check
from buildmetric.ai.gateway import blocked
from buildmetric.ai.prepare import plan_run
from buildmetric.ai.proposals import Run
from buildmetric.app import memory
from buildmetric.app.auth import need
from buildmetric.app.checker import run_checks
from buildmetric.app.checker import view as check_view
from buildmetric.app.jobs import RunConflict
from buildmetric.app.measure import take_off
from buildmetric.app.prepare import StoreProject, sources
from buildmetric.app.routes.common import current_time
from buildmetric.app.routes.context import Context, by
from buildmetric.app.routes.estimates import run_estimate, stored_estimate
from buildmetric.app.routes.memory import ConsultantChoice, consultant_of
from buildmetric.app.store import NotFound


def register(app: FastAPI, ctx: Context) -> None:
    """Readiness, AI runs and the consultant of an estimate's blocks."""
    store, runs, ai_on = ctx.store, ctx.runs, ctx.ai_on

    def _block_projects(eid: str) -> list[tuple[str, str | None]]:
        """Each block and its project (None: a block made from a model file)."""
        return [(b.id, b.project) for b in stored_estimate(store, eid).blocks]

    def _run_summary(pid: str, run: Run | None, live: bool) -> dict[str, Any] | None:
        if run is None:
            return None
        decided = store.ai_decisions(pid)
        return {
            "id": run.id,
            "status": "interrupted" if run.active and not live else run.status,
            "message": run.message,
            "started": run.started.isoformat(),
            "ended": run.ended.isoformat() if run.ended else None,
            "resume_at": run.resume_at.isoformat() if run.resume_at else None,
            "steps": len(run.steps),
            "done": sum(1 for x in run.steps if x.status in ("done", "nothing_to_ask")),
            "failed": sum(1 for x in run.steps if x.status == "failed"),
            "questions": sum(x.questions for x in run.steps),
            "undecided": sum(
                1 for p in run.proposals if p.value is not None and p.key not in decided
            ),
            "doubts": len(run.doubts),
            "estimate": run.estimate,
        }

    def _block_readiness(block_id: str, pid: str | None, light: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {"id": block_id, "project": pid, "name": None, "missing": False}
        if pid is None:
            return {**out, "missing": True, "why": "made from a model file: not a project"}
        try:
            meta = store.meta(pid)
        except NotFound:
            return {**out, "missing": True, "why": f"project {pid} not found"}
        prepare_run, prepare_live = runs.latest(pid)
        check_run, check_live = runs.latest(pid, "check")
        runs_now = {
            "name": meta["name"],
            "consent": store.ai_consent(pid),
            "client_data": store.client_data(pid),
            "prepare": _run_summary(pid, prepare_run, prepare_live),
            "check_run": _run_summary(pid, check_run, check_live),
            "busy": runs.busy(pid),
            "requests_last_day": len(store.ai_requests(pid, current_time())),
        }
        if light:  # while runs go on: their state only, nothing measured
            return {**out, **runs_now}
        drawings = meta["drawings"]
        read = [d for d in drawings if "page" in d]
        chosen = meta.get("consultant") or {}
        who = memory.load(store, chosen["id"]) if chosen.get("id") else None
        proposed = [r for r in memory.recalls(store, pid) if r.status == "proposed"]
        decided = store.memory_decisions(pid)
        checked = check_view(store, pid, run_checks(store, pid, take_off(store, pid)), check_run)
        return {
            **out,
            **runs_now,
            "drawings": {
                "total": len(drawings),
                "read": len(read),
                "applied": sum(1 for d in read if d.get("applied")),
            },
            "consultant": None
            if not chosen
            else {"id": chosen.get("id"), "name": who.name if who else None},
            "recalls": sum(1 for r in proposed if r.key not in decided),
            "check": {"ready": checked["ready"], "counts": checked["counts"]},
        }

    @app.get("/api/estimates/{eid}/ai", dependencies=[need("estimate.read")])
    def estimate_ai(eid: str, light: bool = False) -> dict[str, Any]:
        """Each block's readiness: AI allowed, drawings read and applied, the check by code,
        its consultant and what the memory proposes, its AI runs (``light``: the runs only, for
        following them). Nothing is sent."""
        blocks = [_block_readiness(b, p, light) for b, p in _block_projects(eid)]
        by_project = {b["project"]: b.get("requests_last_day", 0) for b in blocks if b["project"]}
        if light:
            return {"blocks": blocks, "requests_last_day": sum(by_project.values())}
        try:
            result = run_estimate(store, eid)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            estimate_state: dict[str, Any] = {
                "measured": False,
                "blocks": sorted((detail.get("blocks") or {}).keys()),
            }
        else:
            counts: dict[str, int] = {}
            for issue in result.issues:
                counts[issue.severity.value] = counts.get(issue.severity.value, 0) + 1
            estimate_state = {"measured": True, "issues": counts}
        return {
            "enabled": ai_on,
            "model": ctx.settings().model,
            "blocks": blocks,
            "estimate": estimate_state,
            "consultants": [{"id": c["id"], "name": c.get("name")} for c in store.consultants()],
            "requests_last_day": sum(by_project.values()),
        }

    @app.get("/api/estimates/{eid}/ai/plan", dependencies=[need("estimate.read")])
    def estimate_ai_plan(eid: str, purpose: Literal["prepare", "check"] = "prepare") -> dict:
        """What a run for every block would ask, block by block. Nothing is sent by this; a
        question asked already for another block is answered from its answer, not sent."""
        out = []
        for block_id, pid in _block_projects(eid):
            if pid is None or pid not in {m["id"] for m in store.list_projects()}:
                continue
            project = StoreProject(store, pid)
            steps = plan_check(project) if purpose == "check" else plan_run(project)
            out.append(
                {
                    "id": block_id,
                    "project": pid,
                    "steps": [x.model_dump(mode="json") for x in steps],
                    "questions": sum(x.questions for x in steps),
                }
            )
        return {"blocks": out, "questions": sum(b["questions"] for b in out)}

    def _start_blocks(eid: str, purpose: Literal["prepare", "check"], who: str | None) -> dict:
        ctx.require_ai()
        try:
            ctx.client()
        except AIError as exc:
            raise HTTPException(400, f"{exc}.") from exc
        blocks = _block_projects(eid)
        pids = list(dict.fromkeys(p for _, p in blocks if p is not None))
        started: list[str] = []
        skipped: dict[str, str] = {}
        done: set[str] = set()
        for block_id, pid in blocks:
            if pid is None:
                skipped[block_id] = "made from a model file: not a project"
                continue
            if pid in done:
                skipped[block_id] = "its project is another block's too: started once"
                continue
            done.add(pid)
            try:
                if store.ai_consent(pid) is None:
                    skipped[block_id] = (
                        "AI is not allowed for its project: an owner allows it on its Prepare tab"
                    )
                    continue
                if blocked(store.client_data(pid) is not None, ctx.tier()):
                    skipped[block_id] = (
                        "its project is marked as holding client data and the AI key is "
                        "declared free tier: nothing of it is sent"
                    )
                    continue
                basis = (
                    hashlib.sha256(store.model_bytes(pid)).hexdigest()[:16]
                    if purpose == "check"
                    else sources(store, pid)
                )
                run = runs.start(pid, who, purpose, basis, estimate=eid, shared=pids)
            except NotFound:
                skipped[block_id] = f"project {pid} not found"
                continue
            except RunConflict as exc:
                skipped[block_id] = str(exc)
                continue
            asked = sum(x.questions for x in run.steps)
            what = "AI check started" if purpose == "check" else "AI run started"
            store.audit(pid, what, f"{run.model}: {asked} question(s), for estimate {eid}")
            started.append(block_id)
        what = "AI checks started" if purpose == "check" else "AI runs started"
        store.estimate_audit(
            eid,
            f"{what} for the blocks",
            [f"started: {', '.join(started) or 'none'}"]
            + [f"{b}: {why}" for b, why in skipped.items()],
        )
        return {**estimate_ai(eid), "started": started, "skipped": skipped}

    @app.post("/api/estimates/{eid}/ai/prepare", dependencies=[need("estimate.edit")])
    def estimate_ai_prepare(eid: str, request: Request) -> dict[str, Any]:
        """Starts Prepare for every block whose project allows AI, one after another on the one
        worker (8 requests a minute in all), each taking the others' answers to the same
        question instead of sending it again."""
        return _start_blocks(eid, "prepare", by(request))

    @app.post("/api/estimates/{eid}/ai/check", dependencies=[need("estimate.edit")])
    def estimate_ai_check(eid: str, request: Request) -> dict[str, Any]:
        """Starts the AI's check for every block whose project allows AI (as Prepare)."""
        return _start_blocks(eid, "check", by(request))

    @app.post("/api/estimates/{eid}/ai/stop", dependencies=[need("estimate.edit")])
    def estimate_ai_stop(eid: str) -> dict[str, Any]:
        for _, pid in _block_projects(eid):
            if pid is not None:
                runs.stop(pid)
        return estimate_ai(eid)

    @app.put("/api/estimates/{eid}/consultant", dependencies=[need("estimate.edit")])
    def estimate_consultant(eid: str, body: ConsultantChoice) -> dict[str, Any]:
        """Chooses one consultant for every block's project (None: none). Nothing else
        changes: what its memory proposes waits on each block's Prepare tab."""
        chosen = consultant_of(store, body.consultant) if body.consultant is not None else None
        changed = []
        for block_id, pid in _block_projects(eid):
            if pid is None:
                continue
            try:
                meta = store.meta(pid)
            except NotFound:
                continue
            now = (meta.get("consultant") or {}).get("id")
            if now == (chosen.id if chosen else None):
                continue
            store.set_consultant(pid, chosen.id if chosen else None)
            store.audit(
                pid,
                "consultant chosen" if chosen else "consultant no longer chosen",
                f"{chosen.name if chosen else ''} (for estimate {eid})".strip(),
            )
            changed.append(block_id)
        if changed:
            store.estimate_audit(
                eid,
                "consultant chosen for the blocks",
                f"{chosen.name if chosen else 'none'}: {', '.join(changed)}",
            )
        return estimate_ai(eid)
