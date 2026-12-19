"""Asking Gemini one question (its Interactions API), within the limits of the free tier.

``GeminiClient`` sends a ``Question`` (text and pictures, with the JSON schema of the answer) and
gives back a ``Reply``. Nothing else in BuildMetric talks to an AI service.

The free tier allows few requests a minute and a fixed number a day, and a request that fails
counts too. So:

- every request of this process goes through one ``Pacer``: at most ``REQUESTS_PER_MINUTE``
  starts a minute, whatever asks (a background run, a button). A key its owner declares paid
  (``ai/settings.py``) is paced by a faster one of its own (``pacer_for``);
- "busy" answers (HTTP 503 and the like) are asked again at most ``MAX_TRIES`` times in all, then
  given up as ``AIBusy`` for the caller to resume later;
- the daily limit (HTTP 429 that says so) is never asked again: ``DailyLimit`` says when the
  service will answer again: when it says, else at the next midnight in America/Los_Angeles, when
  the free tier's day starts again (``next_pacific_midnight``).

Requests are sent with ``store: false``: the service is asked not to keep them as a conversation.
That does not change the terms of the free tier, under which Google may use what is sent to
improve its products and people may read it (``docs/USER_GUIDE.md``).
"""

from __future__ import annotations

import base64
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import cache
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
#: The one model BuildMetric asks: fast, and within the free tier's limits.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
#: Requests started a minute, all together: below the free tier's 10.
REQUESTS_PER_MINUTE = 8
#: Times one question is sent in all when the service is busy: each try counts in the day's limit.
MAX_TRIES = 3
#: Longest wait (s) before asking a busy service again; a longer one is left to the caller.
MAX_WAIT_S = 60.0
TIMEOUT_S = 120.0
_BUSY = (500, 502, 503, 504)


class AIError(RuntimeError):
    """The model could not be reached or gave no usable answer."""


class AIRefused(AIError):
    """The service refused the key or does not know the model: every question would fail."""


class AIBusy(AIError):
    """The service did not answer after every try: the same question can be asked later."""


class DailyLimit(AIError):
    """The day's free requests are used up; ``until`` is when the service answers again."""

    def __init__(self, message: str, until: datetime) -> None:
        super().__init__(message)
        self.until = until


class AIStopped(AIError):
    """Given up while waiting, because a person stopped the run."""


@dataclass(frozen=True)
class Picture:
    data: bytes
    mime_type: str = "image/png"
    #: What the picture is, for the log and the person who agrees to send it.
    what: str = "picture"


@dataclass(frozen=True)
class Question:
    """One question: its parts in order, and the JSON schema its answer must have."""

    task: str
    parts: tuple[str | Picture, ...]
    schema: dict[str, Any]
    system: str = ""
    #: "medium": the model works the answer out before it answers (fewer silent mistakes).
    thinking: str = "medium"

    def body(self, model: str) -> dict[str, Any]:
        inputs: list[dict[str, Any]] = []
        for part in self.parts:
            if isinstance(part, str):
                inputs.append({"type": "text", "text": part})
            else:
                data = base64.b64encode(part.data).decode("ascii")
                inputs.append({"type": "image", "data": data, "mime_type": part.mime_type})
        body: dict[str, Any] = {
            "model": model,
            "store": False,
            "input": inputs,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": self.schema,
            },
            "generation_config": {"thinking_level": self.thinking},
        }
        if self.system:
            body["system_instruction"] = self.system
        return body


@dataclass
class Usage:
    prompt_tokens: int = 0
    output_tokens: int = 0
    cached: bool = False
    seconds: float = 0.0
    #: Requests sent, failed ones included: each counts in the day's limit.
    requests: int = 0


@dataclass
class Reply:
    answer: Any
    usage: Usage = field(default_factory=Usage)


class Client(Protocol):
    """What asks a model (``GeminiClient``; a fake in the tests)."""

    name: str

    def ask(
        self, question: Question, *, stop: threading.Event | None = None, log: Log | None = None
    ) -> Reply: ...


#: Told of every request sent: HTTP status (0: no answer), seconds, and tokens when it answered.
Log = Callable[[int, float, Usage | None], None]


class Pacer:
    """Spaces the starts of requests evenly, across every thread that asks."""

    def __init__(
        self,
        per_minute: float = REQUESTS_PER_MINUTE,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.spacing = 60.0 / per_minute
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self, stop: threading.Event | None = None) -> None:
        with self._lock:  # each caller books its own start
            start = max(self._clock(), self._next)
            self._next = start + self.spacing
        self.pause(start - self._clock(), stop)

    def pause(self, seconds: float, stop: threading.Event | None = None) -> None:
        """Waits, but not on after a person stopped the run."""
        end = self._clock() + seconds
        while (left := end - self._clock()) > 0:
            if stop is not None and stop.is_set():
                raise AIStopped("stopped")
            self._sleep(min(left, 1.0))
        if stop is not None and stop.is_set():
            raise AIStopped("stopped")


#: Every client of this process shares it: the limits are the key's, not a client's.
PACER = Pacer()
_PACERS: dict[int, Pacer] = {REQUESTS_PER_MINUTE: PACER}
_PACERS_LOCK = threading.Lock()


def pacer_for(per_minute: int) -> Pacer:
    """The process's one pacer of this pace (the free tier's is ``PACER``)."""
    with _PACERS_LOCK:
        if per_minute not in _PACERS:
            _PACERS[per_minute] = Pacer(per_minute)
        return _PACERS[per_minute]


class GeminiClient:
    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        *,
        pacer: Pacer = PACER,
        timeout: float = TIMEOUT_S,
        max_tries: int = MAX_TRIES,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        tier: str = "free",
    ) -> None:
        if not api_key:
            raise AIError("no API key: add one in Settings")
        self._key = api_key
        self.name = model
        self.tier = tier
        self._pacer, self._timeout, self._tries, self._now = pacer, timeout, max_tries, now

    def ask(
        self,
        question: Question,
        *,
        stop: threading.Event | None = None,
        log: Log | None = None,
    ) -> Reply:
        data = json.dumps(question.body(self.name)).encode("utf-8")
        failed = "no answer"
        for attempt in range(1, self._tries + 1):
            self._pacer.wait(stop)
            started = time.monotonic()
            status, body, wait = self._send(data)
            seconds = round(time.monotonic() - started, 1)
            if status == 200:
                answer, usage = read_answer(body)
                usage.seconds, usage.requests = seconds, attempt
                if log:
                    log(status, seconds, usage)
                return Reply(answer, usage)
            if log:
                log(status, seconds, None)
            text = body.decode("utf-8", "replace")
            if status == 429 and _is_daily(text, wait):
                now = self._now()
                told = wait or _told_wait(text)
                until = now + timedelta(seconds=told) if told else next_pacific_midnight(now)
                whose = "the free tier's" if self.tier == "free" else "the key's daily"
                raise DailyLimit(
                    f"{whose} requests for today are used up; the service answers again "
                    f"after {until:%d %b %H:%M} UTC",
                    until.replace(microsecond=0),
                )
            if status in (401, 403, 404):
                raise AIRefused(http_message(status))
            if status not in (0, 429, *_BUSY):
                raise AIError(http_message(status))
            failed = http_message(status)
            pause = wait if wait is not None else 10.0 * attempt
            if attempt == self._tries or pause > MAX_WAIT_S:
                break
            self._pacer.pause(pause, stop)
        raise AIBusy(f"{failed} (asked {attempt} time(s))")

    def _send(self, data: bytes) -> tuple[int, bytes, float | None]:
        """One request: its HTTP status (0: no answer at all), body, and the wait it asks for."""
        request = urllib.request.Request(
            URL,
            data=data,
            headers={"x-goog-api-key": self._key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                return 200, response.read(), None
        except urllib.error.HTTPError as exc:
            body = exc.read()[:8000]
            try:
                wait: float | None = float(exc.headers.get("Retry-After") or "")
            except ValueError:
                wait = None
            return exc.code, body, wait
        except (OSError, http.client.HTTPException):  # unreachable, or no answer in time
            return 0, b"", None


PACIFIC = "America/Los_Angeles"


@cache
def _pacific() -> ZoneInfo | None:
    """The Pacific time zone from the time zone database; None where there is none (Windows
    without the tzdata package): then ``_pacific_offset`` applies the US rule itself."""
    try:
        return ZoneInfo(PACIFIC)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def _sunday(year: int, month: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))


def _pacific_offset(at: datetime) -> timedelta:
    """UTC-7 (PDT) from 2:00 on the second Sunday of March to 2:00 on the first Sunday of
    November (10:00 and 09:00 UTC), else UTC-8 (PST): the US rule since 2007."""
    utc = at.astimezone(UTC)
    starts = datetime.combine(_sunday(utc.year, 3, 2), datetime.min.time(), UTC) + timedelta(
        hours=10
    )
    ends = datetime.combine(_sunday(utc.year, 11, 1), datetime.min.time(), UTC) + timedelta(hours=9)
    return timedelta(hours=-7 if starts <= utc < ends else -8)


def next_pacific_midnight(now: datetime) -> datetime:
    """The next midnight in America/Los_Angeles after ``now``, in UTC: when the free tier's
    requests of the day are counted again."""
    zone = _pacific()
    if zone is not None:
        local = now.astimezone(zone)
        midnight = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), zone)
        return midnight.astimezone(UTC)
    local = now.astimezone(UTC) + _pacific_offset(now)
    tomorrow = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), UTC)
    # The offset at that midnight (a change of the clocks falls at 2:00, never at midnight).
    guess = tomorrow + timedelta(hours=8)
    return tomorrow - _pacific_offset(guess)


def _is_daily(text: str, wait: float | None) -> bool:
    low = text.lower().replace("_", " ")
    return "per day" in low or "perday" in low or (wait is not None and wait > 900)


def _told_wait(text: str) -> float | None:
    """The wait a message states in words: "Please retry in 13h6m14s"."""
    m = re.search(r"retry in (?:(\d+)h)?(?:(\d+)m)?(?:(\d+)(?:\.\d+)?s)?", text)
    if not m or not any(m.groups()):
        return None
    hours, minutes, seconds = (int(g or 0) for g in m.groups())
    return float(hours * 3600 + minutes * 60 + seconds)


def http_message(code: int) -> str:
    """What went wrong, in words. Never the service's own text: it can echo the request."""
    if code == 0:
        return "the AI service could not be reached, or did not answer in time"
    if code in (401, 403):
        return "the AI service refused the API key (check it in Settings)"
    if code == 429:
        return "the AI service's limit of requests a minute was reached"
    if code == 404:
        return "the AI model was not found (check the model name in Settings)"
    if code == 503:
        return "the AI service is busy"
    return f"the AI service returned HTTP {code}"


def read_answer(body: bytes) -> tuple[Any, Usage]:
    """The JSON the model answered, and the tokens used, from an interaction's response."""
    try:
        data = json.loads(body)
    except ValueError:
        raise AIError("the AI service's response was not valid JSON") from None
    if not isinstance(data, dict):
        raise AIError("the AI service's response was not understood")
    texts: list[str] = []
    for key in ("steps", "outputs", "output"):
        if data.get(key):
            _texts(data[key], texts)
            break
    if not texts:
        raise AIError(f"the model gave no answer ({data.get('status') or 'empty'})")
    try:
        answer = json.loads("".join(texts))
    except ValueError:
        raise AIError("the model's answer was not valid JSON") from None
    used = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    prompt, total = (int(used.get(k) or 0) for k in ("total_input_tokens", "total_tokens"))
    return answer, Usage(prompt_tokens=prompt, output_tokens=max(total - prompt, 0))


def _texts(value: Any, out: list[str]) -> None:
    """Every text part, leaving out the model's thoughts."""
    if isinstance(value, list):
        for one in value:
            _texts(one, out)
    elif isinstance(value, dict):
        if value.get("type") in ("thought", "thought_summary", "user_input"):
            return
        if value.get("type") == "text" and isinstance(value.get("text"), str):
            out.append(value["text"])
            return
        for one in value.values():
            _texts(one, out)
