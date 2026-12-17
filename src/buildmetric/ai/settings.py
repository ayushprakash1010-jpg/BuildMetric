"""AI settings, kept in the local data folder (git-ignored), never in the repository.

The GEMINI_API_KEY environment variable is used when no key is stored.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from buildmetric.ai.client import DEFAULT_MODEL

#: The default before 2026-12-18, saved by every app that had a key: its free tier allows few
#: requests a day, so a setting that still holds it means the default.
_OLD_DEFAULT = "gemini-flash-latest"


class AISettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider: str = "gemini"
    model: str = DEFAULT_MODEL
    api_key: str | None = None

    def effective_key(self) -> str | None:
        return self.api_key or os.environ.get("GEMINI_API_KEY") or None

    def public(self) -> dict[str, object]:
        """For display: the key is masked."""
        key = self.effective_key()
        return {
            "provider": self.provider,
            "model": self.model,
            "has_key": bool(key),
            "key_hint": f"{key[:5]}…{key[-3:]}" if key and len(key) > 10 else None,
            "key_source": "settings" if self.api_key else ("environment" if key else None),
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
