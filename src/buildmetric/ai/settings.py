"""AI settings, kept in the local data folder (git-ignored), never in the repository.

The GEMINI_API_KEY environment variable is used when no key is stored; likewise
``BUILDMETRIC_AI_TIER`` and ``BUILDMETRIC_AI_REQUESTS_PER_MINUTE`` when no tier or pace is stored
(on hosted stores, where ``settings.json`` is not kept, they are the only way to set them).

``tier`` is the owner's statement of the key's Gemini plan: ``free`` (the default) or ``paid``
(billing enabled on the key's Google Cloud project). BuildMetric cannot see Google's billing, so
it takes the owner's word: on the free tier, Google may use what is sent to improve its products
and people may read it, so a project marked as holding a client's real data is never sent on it
(``ai/gateway.py``). A paid key may also be paced faster; the model stays the same.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from buildmetric.ai.client import DEFAULT_MODEL, REQUESTS_PER_MINUTE

Tier = Literal["free", "paid"]
TIERS: tuple[str, ...] = get_args(Tier)
ENV_TIER = "BUILDMETRIC_AI_TIER"
ENV_REQUESTS_PER_MINUTE = "BUILDMETRIC_AI_REQUESTS_PER_MINUTE"
#: A paid key's pace when none is set: well within a billed key's limits, faster than the free 8.
PAID_REQUESTS_PER_MINUTE = 60
MAX_REQUESTS_PER_MINUTE = 1000

#: The default before 2026-12-18, saved by every app that had a key: its free tier allows few
#: requests a day, so a setting that still holds it means the default.
_OLD_DEFAULT = "gemini-flash-latest"


class AISettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider: str = "gemini"
    model: str = DEFAULT_MODEL
    api_key: str | None = None
    #: The key's plan as the owner declares it; None: as the environment says, else free.
    tier: Tier | None = None
    #: A paid key's requests a minute; None: the environment's, else PAID_REQUESTS_PER_MINUTE.
    requests_per_minute: int | None = Field(None, ge=1, le=MAX_REQUESTS_PER_MINUTE)

    def effective_key(self) -> str | None:
        return self.api_key or os.environ.get("GEMINI_API_KEY") or None

    def effective_tier(self) -> Tier:
        """The declared tier; free unless an owner says paid (a value not understood: free)."""
        if self.tier is not None:
            return self.tier
        env = os.environ.get(ENV_TIER, "").strip().lower()
        return "paid" if env == "paid" else "free"

    def tier_source(self) -> str:
        if self.tier is not None:
            return "settings"
        return "environment" if os.environ.get(ENV_TIER, "").strip() else "default"

    def pace(self) -> int:
        """Requests started a minute: the free tier's always; a paid key's as set."""
        if self.effective_tier() == "free":
            return REQUESTS_PER_MINUTE
        if self.requests_per_minute is not None:
            return self.requests_per_minute
        try:
            env = int(os.environ.get(ENV_REQUESTS_PER_MINUTE, "").strip())
        except ValueError:
            env = 0
        return env if 1 <= env <= MAX_REQUESTS_PER_MINUTE else PAID_REQUESTS_PER_MINUTE

    def public(self) -> dict[str, object]:
        """For display: the key is masked."""
        key = self.effective_key()
        return {
            "provider": self.provider,
            "model": self.model,
            "has_key": bool(key),
            "key_hint": f"{key[:5]}…{key[-3:]}" if key and len(key) > 10 else None,
            "key_source": "settings" if self.api_key else ("environment" if key else None),
            "tier": self.effective_tier(),
            "tier_source": self.tier_source(),
            "requests_per_minute": self.pace(),
        }


def settings_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "settings.json"


def load_settings(data_dir: str | Path) -> AISettings:
    path = settings_path(data_dir)
    if not path.is_file():
        return AISettings()
    raw = json.loads(path.read_text(encoding="utf-8"))
    settings = AISettings.model_validate(raw.get("ai", {}))
    if settings.model == _OLD_DEFAULT:
        settings.model = DEFAULT_MODEL
    return settings


def save_settings(data_dir: str | Path, settings: AISettings) -> None:
    path = settings_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    raw["ai"] = settings.model_dump()
    path.write_text(json.dumps(raw, indent=1), encoding="utf-8")
