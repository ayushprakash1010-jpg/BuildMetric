"""The check before issue: findings by code, the AI's doubts merged, setting findings aside and
the fixes they offer (``app/checker.py``); and the readiness they add up to."""

from __future__ import annotations

import hashlib
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from buildmetric.ai.check import plan_check
from buildmetric.app.auth import need
from buildmetric.app.checker import readiness as check_readiness
from buildmetric.app.checker import run_checks
from buildmetric.app.checker import view as check_view
from buildmetric.app.fixes import FixRefused, apply_fix
from buildmetric.app.jobs import RunConflict
from buildmetric.app.measure import take_off
from buildmetric.app.prepare import StoreProject
from buildmetric.app.routes.common import current_time
from buildmetric.app.routes.context import Context, by
from buildmetric.drawing import DraftConflict


class CheckFix(BaseModel):
    """One of the fixes a finding offers, chosen by a person (``checker.Fix``)."""

    model_config = ConfigDict(extra="forbid")
    key: Annotated[str, Field(min_length=1, max_length=64)]
    action: Annotated[str, Field(max_length=40)]
    value: Annotated[str | None, Field(max_length=200)] = None


class CheckSeen(BaseModel):
    """Findings of the check before issue a person sets aside (``seen``), with why; or brings
    back."""

    model_config = ConfigDict(extra="forbid")
    keys: Annotated[list[str], Field(min_length=1, max_length=2000)]
    seen: bool
    note: Annotated[str | None, Field(max_length=400)] = None


def register(app: FastAPI, ctx: Context) -> None:
    """The check before issue and the project's readiness."""
    store, runs, ai_on = ctx.store, ctx.runs, ctx.ai_on

    @app.get("/api/projects/{pid}/preflight", dependencies=[need("project.read")])
    def preflight(pid: str) -> dict[str, Any]:
        """What stands between the project and a workbook to issue: the check before issue's
        findings, as the Check tab lists them, counted (``checker.readiness``). Nothing is sent
        and nothing is changed."""
        checked = run_checks(store, pid, take_off(store, pid))
        run, _ = runs.latest(pid, "check")
        return check_readiness(checked, check_view(store, pid, checked, run))

    def _check_view(pid: str) -> dict[str, Any]:
        checked = run_checks(store, pid, take_off(store, pid))
        run, live = runs.latest(pid, "check")
        out = check_view(store, pid, checked, run)
        consent = store.ai_consent(pid)
        only_ai = (
            "BOQ descriptions against what measures them, the general notes against the "
            "model, and names and tags that no text on a drawing confirms: only the AI's "
            "check reads these"
        )
        if not ai_on:
            out["not_checked"].append(f"{only_ai}, and the AI helper is off on this server.")
        elif consent is None:
            out["not_checked"].append(f"{only_ai}, and AI is not allowed for this project.")
        elif run is None:
            out["not_checked"].append(f"{only_ai} (not asked yet).")
        elif out["no_longer"]:
            out["not_checked"].append(
                f"{len(out['no_longer'])} doubt(s) of the AI's check no longer fit the project "
                "(it changed since): check with AI again to look at it as it is now."
            )
        if run is not None:
            failed = [x.title for x in run.steps if x.status == "failed"]
            left = [x.title for x in run.steps if x.status == "todo" and not live]
            for title in failed + left:
                out["not_checked"].append(f"{title}: not read by the AI's last check.")
        out["ai"] = {
            "enabled": ai_on,
            "consent": consent,
            "model": ctx.settings().model,
            "requests_last_day": len(store.ai_requests(pid, current_time())),
            "run": None if run is None else run.model_dump(mode="json", exclude={"doubts"}),
            "live": live,
            "busy": runs.busy(pid),
        }
        return out

    @app.get("/api/projects/{pid}/check", dependencies=[need("project.read")])
    def check_project(pid: str) -> dict[str, Any]:
        """The check before issue, by code now, with the AI's latest doubts. Nothing is sent and
        nothing is changed."""
        return _check_view(pid)

    @app.get("/api/projects/{pid}/check/plan", dependencies=[need("project.read")])
    def check_plan(pid: str) -> dict[str, Any]:
        """What the AI's check would ask and send. Nothing is sent by this."""
        steps = plan_check(StoreProject(store, pid))
        return {
            "steps": [step.model_dump(mode="json") for step in steps],
            "questions": sum(step.questions for step in steps),
        }

    @app.post("/api/projects/{pid}/check/ai", dependencies=[need("project.ai")])
    def check_with_ai(pid: str, request: Request) -> dict[str, Any]:
        ctx.gateway(pid)
        basis = hashlib.sha256(store.model_bytes(pid)).hexdigest()[:16]
        try:
            run = runs.start(pid, by(request), "check", basis)
        except RunConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        asked = sum(step.questions for step in run.steps)
        store.audit(pid, "AI check started", f"{run.model}: {asked} question(s)")
        return _check_view(pid)

    @app.post("/api/projects/{pid}/check/ai/resume", dependencies=[need("project.ai")])
    def check_resume(pid: str) -> dict[str, Any]:
        ctx.gateway(pid)
        try:
            runs.resume(pid, "check")
        except RunConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        return _check_view(pid)

    @app.put("/api/projects/{pid}/check/seen", dependencies=[need("project.verify")])
    def check_seen(pid: str, body: CheckSeen) -> dict[str, Any]:
        """Sets findings aside, or brings them back. A finding that must be fixed is not set
        aside; nothing else changes."""
        shown = {f["key"]: f for f in _check_view(pid)["findings"]}
        keys = list(dict.fromkeys(body.keys))
        if not all(key in shown for key in keys):
            raise HTTPException(404, "A finding is no longer found: check again.")
        blocking = [key for key in keys if shown[key]["severity"] == "block"]
        if body.seen and blocking:
            raise HTTPException(400, "A finding that must be fixed cannot be set aside: fix it.")
        note = (body.note or "").strip() or None
        store.set_check_seen(
            pid,
            {
                key: ({"text": shown[key]["text"], "note": note} if body.seen else None)
                for key in keys
            },
        )
        texts = [shown[key]["text"] for key in keys][:50]
        if body.seen:
            store.audit(pid, "check findings set aside", [*texts, *([note] if note else [])])
        else:
            store.audit(pid, "check findings brought back", texts)
        return _check_view(pid)

    @app.post("/api/projects/{pid}/check/fix", dependencies=[need("project.edit")])
    def check_fix(pid: str, body: CheckFix) -> dict[str, Any]:
        """Does one fix a finding offers, by code, on a person's click; then checks again."""
        found = run_checks(store, pid, take_off(store, pid)).findings
        finding = next((f for f in found if f.key == body.key), None)
        if finding is None:
            raise HTTPException(404, "A finding is no longer found: check again.")
        fix = next(
            (x for x in finding.fixes if (x.action, x.value) == (body.action, body.value)), None
        )
        if fix is None:
            raise HTTPException(409, "This fix is no longer offered: check again.")
        try:
            done = apply_fix(store, pid, finding, fix)
        except (FixRefused, DraftConflict) as exc:
            raise HTTPException(409, str(exc)) from exc
        store.audit(pid, "check fix", [done, finding.text])
        return {"done": done, **_check_view(pid)}
