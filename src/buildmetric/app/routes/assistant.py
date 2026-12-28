"""The Assistant's page: where the project stands and what comes next (``app/assistant.py``). It
only reads; what its buttons do are the other areas' routes."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from buildmetric.ai.gateway import CLIENT_DATA_ON_FREE_TIER, blocked
from buildmetric.app.assistant import assistant
from buildmetric.app.auth import need
from buildmetric.app.checker import readiness, run_checks
from buildmetric.app.checker import view as check_view
from buildmetric.app.measure import take_off
from buildmetric.app.routes.common import current_time
from buildmetric.app.routes.context import Context


def register(app: FastAPI, ctx: Context) -> None:
    store, runs, ai_on = ctx.store, ctx.runs, ctx.ai_on

    @app.get("/api/projects/{pid}/assistant", dependencies=[need("project.read")])
    def assistant_view(pid: str) -> dict[str, Any]:
        """What is done, what one click can do next, and what only a person can say, one card at
        a time. Nothing is sent, applied, accepted or confirmed by this."""
        checked = run_checks(store, pid, take_off(store, pid))
        ran, _ = runs.latest(pid, "check")
        prepared, _ = runs.latest(pid)
        busy = runs.busy(pid)
        shown = check_view(store, pid, checked, ran)
        ready = readiness(checked, shown)
        consent, holds, tier = store.ai_consent(pid), store.client_data(pid), ctx.tier()
        stopped = CLIENT_DATA_ON_FREE_TIER if blocked(holds is not None, tier) else None
        may_ask = ai_on and consent is not None and stopped is None
        page = assistant(store, pid, checked, shown, ready, prepared, ran, ai=may_ask, busy=busy)
        run = ran if busy == "check" else prepared if busy == "prepare" else None
        return {
            **page.model_dump(mode="json"),
            "ready": ready,
            "ai": {
                "enabled": ai_on,
                "consent": consent,
                "client_data": holds,
                "tier": tier,
                "blocked": stopped,
                "requests_last_day": len(store.ai_requests(pid, current_time())),
                "busy": busy,
                "run": None
                if run is None
                else run.model_dump(mode="json", exclude={"proposals", "doubts", "pages"}),
                "checked": None if ran is None else {"status": ran.status, "at": ran.started},
            },
        }
