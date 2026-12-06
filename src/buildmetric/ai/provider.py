"""Language-model access behind one small interface.

Only short text is ever sent (BOQ descriptions, room names, layer names), never drawings or
quantities. Answers are cached so the same question is asked once, and every call is logged
without its content.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class AIError(RuntimeError):
    """The model could not be reached or gave no usable answer."""


@dataclass
class Usage:
    prompt_tokens: int = 0
    output_tokens: int = 0
    cached: bool = False


class JsonModel(Protocol):
    name: str

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> tuple[Any, Usage]: ...


class GeminiModel:
    """Google Gemini through its REST API (structured JSON output, temperature 0)."""

    def __init__(self, api_key: str, model: str = "gemini-flash-latest", timeout: float = 90):
        if not api_key:
            raise AIError("no API key: add one in Settings")
        self._key = api_key
        self.name = model
        self._timeout = timeout

    def generate_json(self, prompt: str, schema: dict[str, Any]) -> tuple[Any, Usage]:
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        request = urllib.request.Request(
            GEMINI_URL.format(model=self.name),
            data=json.dumps(body).encode("utf-8"),
            headers={"x-goog-api-key": self._key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            raise AIError(_http_message(exc.code)) from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIError(f"could not reach the AI service: {exc}") from None

        candidates = data.get("candidates") or []
        if not candidates:
            reason = data.get("promptFeedback", {}).get("blockReason", "no answer")
            raise AIError(f"the model gave no answer ({reason})")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        try:
            answer = json.loads(text)
        except json.JSONDecodeError:
            raise AIError("the model's answer was not valid JSON") from None
        meta = data.get("usageMetadata", {})
        usage = Usage(
            prompt_tokens=int(meta.get("promptTokenCount", 0)),
            output_tokens=int(meta.get("totalTokenCount", 0))
            - int(meta.get("promptTokenCount", 0)),
        )
        return answer, usage


def _http_message(code: int) -> str:
    if code in (401, 403):
        return "the AI service refused the API key (check it in Settings)"
    if code == 429:
        return "the AI service's rate limit was reached; wait a minute and try again"
    if code == 404:
        return "the AI model was not found (check the model name in Settings)"
    return f"the AI service returned HTTP {code}"


class CachedModel:
    """Wraps a model with an answer cache and a usage log (no prompt or answer text logged)."""

    def __init__(self, model: JsonModel, folder: str | Path):
        self._model = model
        self.name = model.name
        self._cache = Path(folder) / "ai_cache"
        self._log = Path(folder) / "ai_usage.jsonl"

    def generate_json(
        self, prompt: str, schema: dict[str, Any], *, task: str = "ai"
    ) -> tuple[Any, Usage]:
        key = hashlib.sha256(
            json.dumps([self.name, prompt, schema], sort_keys=True).encode("utf-8")
        ).hexdigest()
        path = self._cache / f"{key}.json"
        if path.is_file():
            answer, usage = json.loads(path.read_text(encoding="utf-8")), Usage(cached=True)
        else:
            answer, usage = self._model.generate_json(prompt, schema)
            self._cache.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(answer), encoding="utf-8")
        self._log.parent.mkdir(parents=True, exist_ok=True)
        with self._log.open("a", encoding="utf-8") as log:
            record = {
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "task": task,
                "model": self.name,
                "prompt_tokens": usage.prompt_tokens,
                "output_tokens": usage.output_tokens,
                "cached": usage.cached,
            }
            log.write(json.dumps(record) + "\n")
        return answer, usage
