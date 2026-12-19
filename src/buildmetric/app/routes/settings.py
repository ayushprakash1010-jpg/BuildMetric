"""The AI helper's settings: the key, its declared tier and the model; on hosted stores, where
they are set instead (M16)."""

from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from buildmetric.ai import AIError, Question, load_settings, save_settings
from buildmetric.ai.settings import ENV_REQUESTS_PER_MINUTE, ENV_TIER, MAX_REQUESTS_PER_MINUTE
from buildmetric.app.auth import need
from buildmetric.app.routes.context import Context


class SettingsUpdate(BaseModel):
    model: str | None = None
    api_key: str | None = None
    clear_key: bool = False
    #: The key's Gemini plan as the owner declares it (BuildMetric cannot see Google's billing).
    tier: Literal["free", "paid"] | None = None
    #: A paid key's pace; 0 goes back to the default.
    requests_per_minute: int | None = Field(None, ge=0, le=MAX_REQUESTS_PER_MINUTE)


#: Where the AI settings are given on hosted stores, which do not keep ``settings.json``.
HOSTED_SETTINGS = (
    "On hosted stores the AI settings are not kept here: settings.json lives in the server's "
    "own folder, which a container loses when it restarts. Set GEMINI_API_KEY (and, for a key "
    f"on a paid Gemini plan, {ENV_TIER}=paid and optionally {ENV_REQUESTS_PER_MINUTE}) in the "
    "server's environment instead, and restart it."
)


def register(app: FastAPI, ctx: Context) -> None:
    """Reading, saving and testing the AI settings."""
    data_dir, ai_on, on_hosted = ctx.data_dir, ctx.ai_on, ctx.on_hosted

    def _settings_view(current: Any) -> dict[str, Any]:
        return {
            **current.public(),
            "enabled": ai_on,
            "saved_here": not on_hosted,
            "hosted_notice": HOSTED_SETTINGS if on_hosted else None,
        }

    @app.get("/api/settings", dependencies=[need("settings")])
    def settings() -> dict[str, Any]:
        return {"ai": _settings_view(ctx.settings()), "data_dir": str(data_dir.resolve())}

    @app.put("/api/settings", dependencies=[need("settings")])
    def update_settings(body: SettingsUpdate) -> dict[str, Any]:
        ctx.require_ai()
        if on_hosted:
            raise HTTPException(409, HOSTED_SETTINGS)
        current = load_settings(data_dir)
        if body.tier is not None:
            current.tier = body.tier
        if body.requests_per_minute is not None:
            current.requests_per_minute = body.requests_per_minute or None
        if body.model is not None:
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", body.model):
                raise HTTPException(400, "model name: letters, digits, '.', '_' or '-'")
            current.model = body.model
        if body.clear_key:
            current.api_key = None
        elif body.api_key is not None:
            key = body.api_key.strip()
            if not re.fullmatch(r"[A-Za-z0-9._-]{20,200}", key):
                raise HTTPException(400, "that does not look like an API key")
            current.api_key = key
        save_settings(data_dir, current)
        return {"ai": _settings_view(current)}

    @app.post("/api/settings/test", dependencies=[need("settings")])
    def test_settings() -> dict[str, Any]:
        """Asks one question with nothing of any project in it."""
        ctx.require_ai()
        try:
            client = ctx.client()
        except AIError as exc:
            raise HTTPException(400, f"{exc}.") from exc
        question = Question(
            task="connection_test",
            parts=("Reply with ok = true.",),
            schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
        )
        try:
            answer = client.ask(question).answer
        except AIError as exc:
            raise HTTPException(502, str(exc)) from exc
        return {"ok": bool(isinstance(answer, dict) and answer.get("ok"))}
