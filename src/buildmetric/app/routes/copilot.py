"""The project copilot: asking it, its conversations, and applying what it proposed on a
person's click (``app/copilot.py``)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from buildmetric.ai import copilot as copilot_ai
from buildmetric.ai.gateway import CLIENT_DATA_ON_FREE_TIER, blocked
from buildmetric.app.auth import need
from buildmetric.app.copilot import Copilot, CopilotBusy
from buildmetric.app.routes.common import current_time
from buildmetric.app.routes.context import Context, by
from buildmetric.app.store import NotFound


class CopilotAsk(BaseModel):
    """A question to the copilot, in a conversation or to start one."""

    model_config = ConfigDict(extra="forbid")
    question: Annotated[str, Field(min_length=1, max_length=copilot_ai.MAX_QUESTION)]
    conversation: Annotated[str | None, Field(max_length=60)] = None


class CopilotDecision(BaseModel):
    """Changes the copilot proposed that a person applies, or dismisses."""

    model_config = ConfigDict(extra="forbid")
    keys: Annotated[list[str], Field(min_length=1, max_length=copilot_ai.MAX_CHANGES * 4)]
    apply: bool


def register(app: FastAPI, ctx: Context) -> None:
    """The copilot's conversations and decisions."""
    store, ai_on = ctx.store, ctx.ai_on
    copilot = Copilot(store)
    app.state.copilot = copilot

    def _copilot_view(pid: str, cid: str | None = None) -> dict[str, Any]:
        """The conversations, the one asked for, and what the AI helper may do here."""
        conversation = None
        if cid is not None:
            try:
                conversation = copilot.conversation(pid, cid)
            except NotFound as exc:
                raise HTTPException(404, "No such conversation.") from exc
        return {
            "ai": {
                "enabled": ai_on,
                "consent": store.ai_consent(pid),
                "blocked": (
                    CLIENT_DATA_ON_FREE_TIER
                    if blocked(store.client_data(pid) is not None, ctx.tier())
                    else None
                ),
                "model": ctx.settings().model,
                "requests_last_day": len(store.ai_requests(pid, current_time())),
            },
            "asking": copilot.asking(pid),
            "conversations": copilot.conversations(pid),
            "conversation": conversation,
        }

    @app.get("/api/projects/{pid}/copilot", dependencies=[need("project.read")])
    def copilot_list(pid: str) -> dict[str, Any]:
        """The project's conversations with the copilot. Nothing is sent by this."""
        store.meta(pid)
        return _copilot_view(pid)

    @app.get("/api/projects/{pid}/copilot/{cid}", dependencies=[need("project.read")])
    def copilot_open(pid: str, cid: str) -> dict[str, Any]:
        store.meta(pid)
        return _copilot_view(pid, cid)

    @app.post("/api/projects/{pid}/copilot", dependencies=[need("project.ai")])
    def copilot_ask(pid: str, body: CopilotAsk, request: Request) -> dict[str, Any]:
        """Asks the copilot; it answers in the background (poll the conversation). What it
        proposes changes nothing until a person applies it."""
        gateway = ctx.gateway(pid)
        question = " ".join(body.question.split())
        if not question:
            raise HTTPException(400, "Ask a question.")
        try:
            conversation = copilot.ask(pid, body.conversation, question, by(request), gateway)
        except CopilotBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        except NotFound as exc:
            raise HTTPException(404, "No such conversation.") from exc
        store.audit(pid, "Copilot asked", question[:200])
        return _copilot_view(pid, conversation["id"])

    @app.post("/api/projects/{pid}/copilot/{cid}/decide", dependencies=[need("project.edit")])
    def copilot_decide(
        pid: str, cid: str, body: CopilotDecision, request: Request
    ) -> dict[str, Any]:
        """Applies or dismisses changes the copilot proposed (a person's click). Nothing is
        sent by this."""
        store.meta(pid)
        try:
            done = copilot.decide(pid, cid, list(dict.fromkeys(body.keys)), body.apply, by(request))
        except NotFound as exc:
            raise HTTPException(404, "A change is not in this conversation: reload.") from exc
        return {
            **_copilot_view(pid, cid),
            "done": {
                "applied": done.applied,
                "refused": done.refused,
                "model_changed": done.model_changed,
                "drawings": done.drawings,
            },
        }
