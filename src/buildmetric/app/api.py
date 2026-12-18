"""Local web app: projects, drawings, model editing, review, takeoff and Excel export, and
estimates of several blocks (each block one of the app's projects).

Runs on the user's own machine (``buildmetric serve``). Sign-in, roles and who may open what
(``auth.py``) are off unless asked for (``--auth``). Nothing leaves the machine but what the
optional AI helper sends, for a project whose owner allowed it there (``ai/gateway.py``) and when
a person asks; it only proposes (``prepare.py``, ``jobs.py``). All quantities come
from the takeoff engine; this module only moves data between the store, the drawing reader, the
AI helper and the engine.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlsplit

import yaml
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from buildmetric import __version__, licences
from buildmetric.ai import (
    AIError,
    Gateway,
    GeminiClient,
    Question,
    load_settings,
    save_settings,
    suggest_boq_mapping,
    suggest_layer_roles,
    suggest_room_finishes,
)
from buildmetric.ai import copilot as copilot_ai
from buildmetric.ai.check import plan_check
from buildmetric.ai.client import Client, pacer_for
from buildmetric.ai.gateway import CLIENT_DATA_ON_FREE_TIER, blocked
from buildmetric.ai.prepare import plan_run
from buildmetric.ai.proposals import Run
from buildmetric.ai.settings import (
    ENV_REQUESTS_PER_MINUTE,
    ENV_TIER,
    MAX_REQUESTS_PER_MINUTE,
    AISettings,
)
from buildmetric.app import auth as signin
from buildmetric.app import memory
from buildmetric.app.auth import (
    COOKIE,
    LIFETIME,
    PUBLIC,
    Accounts,
    AuthError,
    Gate,
    Guard,
    Throttle,
    need,
    session_view,
    user_of,
)
from buildmetric.app.checker import readiness as check_readiness
from buildmetric.app.checker import run_checks
from buildmetric.app.checker import view as check_view
from buildmetric.app.copilot import Copilot, CopilotBusy
from buildmetric.app.fixes import FixRefused, apply_fix
from buildmetric.app.jobs import RunConflict, Runs
from buildmetric.app.measure import take_off
from buildmetric.app.prepare import Accepted, StoreBook, StoreProject, accept, view
from buildmetric.app.reading import (
    MAX_EDITS,
    NotAgain,
    NotApplicable,
    apply_again,
    extract_with_entry,
    read_drawing,
    reading_fields,
)
from buildmetric.app.reading import apply_drawing as apply_stored_drawing
from buildmetric.app.reading import entity_ids as _entity_ids
from buildmetric.app.review import apply_block_reviews, apply_review, fingerprint, record
from buildmetric.app.samples import create_sample_estimate, create_sample_project
from buildmetric.app.store import NotFound, Store
from buildmetric.boq import BoqImport, BoqRow, read_boq
from buildmetric.drawing import (
    DraftConflict,
    render_png,
)
from buildmetric.drawing.dwg import DwgError, dwg_to_pdf, is_dwg
from buildmetric.drawing.dxf import DxfError, convert_dxf
from buildmetric.drawing.layers import ROLES
from buildmetric.drawing.ocr import OcrError, read_crop
from buildmetric.drawing.pdf import open_page
from buildmetric.drawing.raster import RasterError, image_to_pdf, is_image
from buildmetric.drawing.scale import PT_TO_PAPER_MM, check_ratio, ratio_from_points
from buildmetric.excel import (
    TemplateProfile,
    estimate_block_prefixes,
    list_profiles,
    load_profile,
    write_estimate_workbook,
    write_workbook,
)
from buildmetric.geometry.edits import describe as describe_edit
from buildmetric.geometry.models import DrawingEdit
from buildmetric.inputs import describe_errors, validate_model_data
from buildmetric.model.building import ExternalFace
from buildmetric.model.changes import Baseline
from buildmetric.model.enums import Provenance, Status, Unit
from buildmetric.model.estimate import Estimate
from buildmetric.model.migrations import SchemaVersionError
from buildmetric.model.results import BlockResult, EstimateResult, Issue, TakeoffResult
from buildmetric.rules import RuleSet, list_presets, load_ruleset
from buildmetric.rules.ruleset import AmountRules
from buildmetric.takeoff import combine_blocks
from buildmetric.takeoff.amounts import amount_rules_of, imported_amount
from buildmetric.takeoff.changes import compare, freeze

STATIC = Path(__file__).parent / "static"
DEFAULT_MAX_UPLOAD_MB = 200
MAX_UPLOAD_BYTES = DEFAULT_MAX_UPLOAD_MB * 1024 * 1024
#: Multipart boundary/form overhead allowed past the raw file limit before pre-parse refusal.
_MULTIPART_HEADROOM_BYTES = 64 * 1024
ENV_MAX_UPLOAD_MB = "BUILDMETRIC_MAX_UPLOAD_MB"
ENV_DEMO_BANNER = "BUILDMETRIC_DEMO_BANNER"
ENV_AI = "BUILDMETRIC_AI"
ENV_SOURCE_URL = "BUILDMETRIC_SOURCE_URL"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_PAGES_PER_UPLOAD = 60
#: Edits kept with one drawing (each may name up to 500 shapes).
_RULESET_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,59}")

_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "style-src-attr 'unsafe-inline'; "
    "img-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)
_BASE_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"content-security-policy", _CSP.encode("ascii")),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
)
_MANAGED_SECURITY_HEADER_NAMES = frozenset(
    {*(k for k, _ in _BASE_SECURITY_HEADERS), b"strict-transport-security"}
)
_LOG_LOCK = threading.Lock()


def source_url_option(env: Mapping[str, str] = os.environ) -> str | None:
    """``BUILDMETRIC_SOURCE_URL``, the About page's source link: None when unset; ValueError when
    it is not an http(s) URL (``buildmetric serve`` and ``doctor`` report that cleanly)."""
    raw = (env.get(ENV_SOURCE_URL) or "").strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{ENV_SOURCE_URL} must be an http:// or https:// URL")
    return raw


def runtime_options(env: Mapping[str, str] = os.environ) -> tuple[int, str | None, bool]:
    """Reads ``BUILDMETRIC_MAX_UPLOAD_MB``, ``BUILDMETRIC_DEMO_BANNER`` and ``BUILDMETRIC_AI``
    from ``env``, validating values cleanly."""
    raw_mb = (env.get(ENV_MAX_UPLOAD_MB) or "").strip()
    if not raw_mb:
        max_upload_mb = DEFAULT_MAX_UPLOAD_MB
    else:
        try:
            max_upload_mb = int(raw_mb)
        except ValueError as exc:
            raise ValueError(
                f"{ENV_MAX_UPLOAD_MB} must be an integer MB count, not {raw_mb!r}"
            ) from exc
        if max_upload_mb < 1:
            raise ValueError(f"{ENV_MAX_UPLOAD_MB} must be at least 1 MB (got {max_upload_mb})")
    banner = (env.get(ENV_DEMO_BANNER) or "").strip() or None
    raw_ai = (env.get(ENV_AI) or "").strip().lower()
    if raw_ai not in ("", "on", "off"):
        raise ValueError(f"{ENV_AI} is 'on' or 'off', not {raw_ai!r}")
    ai_enabled = raw_ai != "off"
    return max_upload_mb, banner, ai_enabled


class _BodyTooLarge(HTTPException):
    """A body past the limit, found while it streams in (no Content-Length). An HTTPException so
    that FastAPI, which turns any other error raised while it parses a form into a 400 "error
    parsing the body", passes it on and the client gets the 413 it should."""

    def __init__(self, max_upload_mb: int) -> None:
        super().__init__(413, f"File larger than {max_upload_mb} MB.")


class BodyLimitMiddleware:
    """Refuses requests larger than ``max_upload_mb`` with HTTP 413 from Content-Length or streamed
    chunks before FastAPI parses multipart form data or writes temporary spool files."""

    def __init__(self, app: ASGIApp, *, max_upload_mb: int) -> None:
        self.app = app
        self.max_upload_mb = max_upload_mb
        self.max_body_bytes = max_upload_mb * 1024 * 1024 + _MULTIPART_HEADROOM_BYTES

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in ("POST", "PUT", "PATCH"):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        raw_len = headers.get("content-length")
        if raw_len is not None:
            try:
                content_len = int(raw_len)
            except ValueError:
                await JSONResponse({"detail": "Invalid Content-Length."}, 400)(scope, receive, send)
                return
            if content_len < 0:
                await JSONResponse({"detail": "Invalid Content-Length."}, 400)(scope, receive, send)
                return
            if content_len > self.max_body_bytes:
                await JSONResponse({"detail": f"File larger than {self.max_upload_mb} MB."}, 413)(
                    scope, receive, send
                )
                return
        seen = 0
        response_started = False

        async def guarded_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_body_bytes:
                    raise _BodyTooLarge(self.max_upload_mb)
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, guarded_receive, tracked_send)
        except _BodyTooLarge:
            if not response_started:
                await JSONResponse({"detail": f"File larger than {self.max_upload_mb} MB."}, 413)(
                    scope, receive, send
                )


class SecurityAndLogMiddleware:
    """Adds security headers (including HSTS over HTTPS) to every HTTP response and emits one
    structured JSON request log line without cookies, bodies or query strings."""

    def __init__(
        self, app: ASGIApp, *, on_request: Callable[[dict[str, Any]], None] | None = None
    ) -> None:
        self.app = app
        self.on_request = on_request

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        status_code: int | None = None
        is_https = scope.get("scheme") == "https"

        async def wrap_send(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                raw = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in _MANAGED_SECURITY_HEADER_NAMES
                ]
                raw.extend(_BASE_SECURITY_HEADERS)
                if is_https:
                    raw.append(
                        (
                            b"strict-transport-security",
                            b"max-age=31536000; includeSubDomains",
                        )
                    )
                message = {**message, "headers": raw}
            await send(message)

        try:
            await self.app(scope, receive, wrap_send)
        except BaseException:
            if status_code is None:
                status_code = 500
            raise
        finally:
            if self.on_request is not None:
                user = scope.get("state", {}).get("user")
                client = scope.get("client")
                self.on_request(
                    {
                        "time": datetime.now(UTC).replace(microsecond=0).isoformat(),
                        "method": scope.get("method", "-"),
                        "path": scope.get("path", "-"),
                        "status": 500 if status_code is None else status_code,
                        "ms": round((time.monotonic() - started) * 1000, 1),
                        "user": (
                            user["login"] if isinstance(user, dict) and user.get("login") else "-"
                        ),
                        "client": client[0] if client else "-",
                    }
                )


def _stdout_request_log(entry: dict[str, Any]) -> None:
    line = json.dumps(entry, separators=(",", ":"), ensure_ascii=False)
    with _LOG_LOCK:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


class NewProject(BaseModel):
    name: str
    building: str | None = None


class ApplyDrawing(BaseModel):
    level: str
    replace: bool = False
    #: Optional level id for columns shown on a framing plan ("" skips columns).
    columns_level: str | None = None
    #: Structural drawings: draft bar groups from the schedules' reinforcement.
    bars: bool = True
    #: Applied again as it was applied before (``reading.apply_again``): its own earlier entries
    #: replaced, never another drawing's (409); ``replace``, ``columns_level`` and ``bars`` unused.
    again: bool = False


class ScaleChoice(BaseModel):
    """How the scale of one drawing page is set.

    auto: the units a DXF states, else the dimension text. dimensions: the dimension text even
    when a DXF states units (the units were set wrongly in CAD). points: two points on the page
    (``paper_pt`` apart) that are ``real_mm`` apart in the building. ratio: typed by a human,
    e.g. 100 for a sheet plotted exactly at its stated 1:100.
    """

    source: Literal["auto", "dimensions", "points", "ratio"]
    paper_pt: float | None = Field(default=None, gt=0)
    real_mm: float | None = Field(default=None, gt=0)
    ratio: float | None = Field(default=None, gt=0)


_Finite = Annotated[float, Field(allow_inf_nan=False)]


class ReadOptions(BaseModel):
    #: 1-based page; None keeps the current page.
    page: int | None = None
    #: Layer -> role overrides; None keeps the stored ones.
    profile: dict[str, str] | None = None
    #: A new scale choice; None keeps the stored one.
    scale: ScaleChoice | None = None
    #: Lines a person drew across open sides of spaces (x0, y0, x1, y1 in page points); None
    #: keeps the stored ones, an empty list removes them.
    boundaries: list[tuple[_Finite, _Finite, _Finite, _Finite]] | None = Field(
        default=None, max_length=500
    )
    #: The part of the page to read (x0, y0, x1, y1 in page points): one plan cropped out of a
    #: sheet of several. An empty list reads the whole page again; None keeps the stored one.
    region: list[_Finite] | None = Field(default=None, max_length=4)
    #: How to read the drawing (architectural, structural, or elevation);
    #: None keeps the stored kind.
    kind: Literal["architectural", "structural", "elevation"] | None = None


class OcrCropRequest(BaseModel):
    model_config = {"extra": "forbid"}

    box: tuple[_Finite, _Finite, _Finite, _Finite]
    mode: Literal["text", "room", "schedule"] = "text"


class ElevationStepInput(BaseModel):
    model_config = {"extra": "forbid"}
    description: str = Field(default="Step", min_length=1, max_length=120)
    length_mm: int = Field(gt=0)
    height_mm: int = Field(gt=0)
    count: int = Field(default=1, gt=0)


class ElevationGableInput(BaseModel):
    model_config = {"extra": "forbid"}
    description: str = Field(default="Gable", min_length=1, max_length=120)
    base_mm: int = Field(gt=0)
    height_mm: int = Field(gt=0)
    count: int = Field(default=1, gt=0)


class ApplyElevationProposal(BaseModel):
    """Explicitly reviewed elevation proposals applied to an ExternalFace (and/or level height).
    Strict: a key misspelt would otherwise be dropped without a word, and this writes the model."""

    model_config = {"extra": "forbid"}

    level: str = Field(min_length=1)
    target_face_id: str | None = None
    description: str | None = None
    length_mm: int | None = Field(default=None, gt=0)
    height_mm: int | None = Field(default=None, gt=0)
    steps: list[ElevationStepInput] = Field(default_factory=list)
    gables: list[ElevationGableInput] = Field(default_factory=list)
    gable_only: bool = False
    set_level_external_height_mm: int | None = Field(default=None, gt=0)
    evidence_boxes: list[tuple[_Finite, _Finite, _Finite, _Finite]] = Field(default_factory=list)


class ConfirmRules(BaseModel):
    confirmed_by: str = Field(min_length=2, max_length=120)
    confirmed_on: date
    #: The engineer states that every rule was checked against the contract.
    checked: bool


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


class VerifyLines(BaseModel):
    fingerprints: list[str]
    verified: bool = True
    note: str = ""


class NewBaseline(BaseModel):
    """A baseline to freeze: what it is (the drawings of the tender, a revision...)."""

    model_config = {"extra": "forbid"}
    label: str = Field(min_length=1, max_length=120, pattern=r"\S")
    note: str | None = Field(None, max_length=500)


class AiItems(BaseModel):
    #: BOQ rows to map (code, unit, description); None maps the model's BOQ items.
    items: list[dict[str, Any]] | None = None


Role = Literal["owner", "estimator", "reviewer"]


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


class MemoryRemember(BaseModel):
    """What a person ticked to remember from a project: into a consultant's memory, or a new
    one's by ``name``."""

    model_config = ConfigDict(extra="forbid")
    keys: Annotated[list[str], Field(min_length=1, max_length=5000)]
    consultant: str | None = None
    name: Annotated[str | None, Field(max_length=120)] = None


class MemoryDecision(BaseModel):
    """What the consultant memory proposes that a person accepts, or rejects."""

    model_config = ConfigDict(extra="forbid")
    keys: Annotated[list[str], Field(min_length=1, max_length=5000)]
    accept: bool


class ConsultantChoice(BaseModel):
    """The consultant whose memory proposes to a project (None: none)."""

    model_config = ConfigDict(extra="forbid")
    consultant: str | None


class ConsultantName(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=120)]


class MemoryForget(BaseModel):
    """Conventions to take out of a consultant's memory, or everything one project gave."""

    model_config = ConfigDict(extra="forbid")
    keys: Annotated[list[str], Field(max_length=20000)] = []
    project: str | None = None


class SignIn(BaseModel):
    model_config = {"extra": "forbid"}
    login: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=signin.PASSWORD_MAX)


class NewPassword(BaseModel):
    model_config = {"extra": "forbid"}
    current: str = Field(min_length=1, max_length=signin.PASSWORD_MAX)
    new: str = Field(min_length=1, max_length=signin.PASSWORD_MAX)


class NewUser(BaseModel):
    model_config = {"extra": "forbid"}
    login: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=signin.NAME_MAX)
    role: Role
    password: str = Field(min_length=1, max_length=signin.PASSWORD_MAX)


class UserChange(BaseModel):
    """What an owner changes of an account; what is left out stays as it is."""

    model_config = {"extra": "forbid"}
    name: str | None = Field(None, min_length=1, max_length=signin.NAME_MAX)
    role: Role | None = None
    active: bool | None = None
    password: str | None = Field(None, min_length=1, max_length=signin.PASSWORD_MAX)


class UserAccess(BaseModel):
    """The projects and estimates a user may open: exactly these, replacing what was given."""

    model_config = {"extra": "forbid"}
    projects: list[str] = Field(max_length=5000)
    estimates: list[str] = Field(max_length=5000)


def create_app(
    data_dir: str | Path,
    *,
    store: Store | None = None,
    auth: bool = False,
    hosts: Iterable[str] | None = None,
    max_upload_mb: int | None = None,
    demo_banner: str | None = None,
    ai_enabled: bool | None = None,
    request_log: bool | Callable[[dict[str, Any]], None] | None = None,
    hosted: bool | None = None,
) -> FastAPI:
    """The app over the projects in ``data_dir``; ``store`` keeps them elsewhere (the AI
    settings, ``settings.json``, stay in ``data_dir`` on this computer either way).

    ``hosted``: the projects are on hosted stores (None: as ``BUILDMETRIC_STORE`` says), where
    ``settings.json`` is not kept: the AI settings are then read from the environment only, and
    the settings page says so instead of offering to save a key that would be lost.

    ``auth``: sign-in required (``auth.py``); otherwise the app is one person's and answers only
    this computer. ``hosts``: the Host names it answers to (``auth.LOCAL_HOSTS`` when None)."""
    data_dir = Path(data_dir)
    store = store or Store(data_dir)
    env_upload_mb, env_banner, env_ai = runtime_options()
    src_url = source_url_option()
    upload_mb = env_upload_mb if max_upload_mb is None else max_upload_mb
    if upload_mb < 1:
        raise ValueError(f"max_upload_mb must be at least 1 (got {upload_mb})")
    upload_bytes = upload_mb * 1024 * 1024
    banner = (demo_banner.strip() or None) if demo_banner is not None else env_banner
    ai_on = env_ai if ai_enabled is None else ai_enabled
    on_hosted = (
        os.environ.get("BUILDMETRIC_STORE", "").strip().lower() == "hosted"
        if hosted is None
        else hosted
    )
    log_cb: Callable[[dict[str, Any]], None] | None
    if request_log is True:
        log_cb = _stdout_request_log
    elif callable(request_log):
        log_cb = request_log
    else:
        log_cb = None

    app = FastAPI(
        title="BuildMetric",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.store = store
    #: Replaced in tests with a fake; built from the saved settings otherwise.
    app.state.ai_model = None
    app.state.max_upload_mb = upload_mb
    app.state.demo_banner = banner
    app.state.ai_enabled = ai_on
    accounts = Accounts(store.docs)
    gate = Gate(
        accounts, required=auth, estimate_projects=lambda eid: _estimate_projects(store, eid)
    )
    throttle = Throttle()
    app.state.accounts, app.state.gate, app.state.throttle = accounts, gate, throttle
    if hosts is None:
        allowed = signin.LOCAL_HOSTS
    else:
        for entry in hosts:
            bad = signin.host_pattern_problem(entry)
            if bad:
                raise ValueError(bad)
        allowed = frozenset(map(signin.normalize_allowed_host, hosts))
    app.add_middleware(BodyLimitMiddleware, max_upload_mb=upload_mb)
    app.add_middleware(Guard, gate=gate, hosts=allowed, local_clients=signin.LOCAL_CLIENTS)
    app.add_middleware(SecurityAndLogMiddleware, on_request=log_cb)

    def _session_payload(user: dict[str, Any] | None) -> dict[str, Any]:
        payload = session_view(gate, user)
        if banner is not None:
            payload["demo_banner"] = banner
        return payload

    def _read_upload(file: UploadFile) -> bytes:
        data = file.file.read(upload_bytes + 1)
        if len(data) > upload_bytes:
            raise HTTPException(413, f"File larger than {upload_mb} MB.")
        return data

    def _require_ai() -> None:
        if not ai_on:
            raise HTTPException(403, "The AI helper is turned off on this server.")

    def by(request: Request) -> str | None:
        user = user_of(request)
        return None if user is None else user["login"]

    def give(request: Request, kind: str, rid: str) -> None:
        """The person who created a project or an estimate may open it."""
        login = by(request)
        if login is not None:
            accounts.grant(kind, rid, login, by=login)

    def signin_on() -> None:
        if not gate.required:
            raise HTTPException(404, signin.SIGN_IN_OFF)

    def set_session_cookie(request: Request, response: Response, token: str) -> None:
        response.set_cookie(
            COOKIE,
            token,
            max_age=int(LIFETIME.total_seconds()),
            path="/",
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
        )

    @app.exception_handler(NotFound)
    def _not_found(_: Request, exc: NotFound) -> JSONResponse:
        return JSONResponse({"detail": f"not found: {exc}"}, status_code=404)

    @app.exception_handler(SchemaVersionError)
    def _unsupported_schema(_: Request, exc: SchemaVersionError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Without the input echoed back: a NaN in it cannot be written as JSON.
        detail = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse({"detail": detail}, status_code=422)

    # -- health & info -------------------------------------------------------------------------

    @app.get("/healthz", dependencies=[need(PUBLIC)])
    def healthz() -> dict[str, bool]:
        """Process is alive; never touches PostgreSQL or the bucket."""
        return {"ok": True}

    @app.get("/readyz", dependencies=[need(PUBLIC)])
    def readyz() -> Response:
        """Database and bucket reachable; returns bare 503 with no detail otherwise."""
        try:
            ok = store.ready()
        except Exception:
            ok = False
        if not ok:
            return Response(status_code=503)
        return JSONResponse({"ok": True})

    @app.get("/api/info", dependencies=[need("signed_in")])
    def info() -> dict[str, Any]:
        return {
            "version": __version__,
            "rulesets": list_presets(),
            "profiles": list_profiles(),
            "layer_roles": list(ROLES),
            "max_upload_mb": upload_mb,
            "ai_enabled": ai_on,
            "ai_tier": _tier(),  # the owner's statement of the key's plan, as Settings shows it
        }

    @app.get("/api/about", dependencies=[need(PUBLIC)])
    def about() -> dict[str, Any]:
        """BuildMetric's own notice and the licences of the packages it runs on (LICENSING.md,
        THIRD_PARTY_LICENSES.md), as installed in the copy that runs."""
        out: dict[str, Any] = {"version": __version__, **licences.about()}
        if src_url is not None:
            out["source_url"] = src_url
        return out

    @app.get("/api/about/licences/{name}", dependencies=[need(PUBLIC)])
    def about_licence(name: str) -> PlainTextResponse:
        """The licence texts an installed package ships (plain text, never HTML)."""
        text = licences.licence_text(name)
        if text is None:
            raise NotFound(f"package {name}")
        return PlainTextResponse(text, headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/api/profiles", dependencies=[need("signed_in")])
    def profiles() -> list[dict[str, Any]]:
        """Packaged workbook template profiles with their confirmation status."""
        out: list[dict[str, Any]] = []
        for name in list_profiles():
            prof = load_profile(name)
            out.append(
                {
                    "id": prof.id,
                    "name": prof.name,
                    "status": prof.status,
                    "source": prof.source,
                    "description": prof.description,
                }
            )
        return out

    @app.get("/api/projects", dependencies=[need("signed_in")])
    def projects(request: Request) -> list[dict[str, Any]]:
        return gate.visible(request, "projects", store.list_projects())

    @app.post("/api/projects", status_code=201, dependencies=[need("project.create")])
    def create_project(body: NewProject, request: Request) -> dict[str, Any]:
        try:
            meta = store.create_project(body.name, body.building)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        give(request, "projects", meta["id"])
        store.audit(meta["id"], "project created", meta["name"])
        return meta

    @app.post("/api/samples/project", status_code=201, dependencies=[need("project.create")])
    def sample_project(request: Request) -> dict[str, Any]:
        """A new copy of the sample project (synthetic): its plan read and applied, heights,
        finishes and BOQ items filled in. Nothing is verified and no rule set confirmed."""
        meta = create_sample_project(store)
        give(request, "projects", meta["id"])
        return meta

    @app.get("/api/projects/{pid}", dependencies=[need("project.read")])
    def project(pid: str) -> dict[str, Any]:
        model = store.model(pid)
        _, problems = validate_model_data(model)
        return {"meta": store.meta(pid), "model": model, "problems": problems}

    # -- model ---------------------------------------------------------------------------------

    @app.put("/api/projects/{pid}/model", dependencies=[need("project.edit")])
    def save_model(
        pid: str,
        model: Annotated[dict[str, Any], Body()],
        reason: Annotated[str | None, Query(max_length=80)] = None,
    ) -> dict[str, Any]:
        store.meta(pid)
        store.save_model(pid, model, reason=reason)
        _, problems = validate_model_data(model)
        return {"saved": True, "problems": problems}

    @app.get("/api/projects/{pid}/model.yaml", dependencies=[need("project.read")])
    def download_model(pid: str) -> Response:
        name = _safe_name(store.meta(pid)["name"])
        return Response(
            store.model_bytes(pid),
            media_type="application/x-yaml",
            headers={"Content-Disposition": f'attachment; filename="{name}-model.yaml"'},
        )

    @app.post("/api/projects/{pid}/model.yaml", dependencies=[need("project.edit")])
    def upload_model(pid: str, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        store.meta(pid)
        try:
            raw = yaml.safe_load(file.file.read())
        except yaml.YAMLError as exc:
            raise HTTPException(400, f"not valid YAML: {exc}") from exc
        if not isinstance(raw, dict):
            raise HTTPException(400, "expected a YAML mapping at the top level")
        store.save_model(pid, raw, reason="model file imported")
        _, problems = validate_model_data(raw)
        return {"saved": True, "model": raw, "problems": problems}

    # -- rule set ------------------------------------------------------------------------------

    @app.get("/api/projects/{pid}/ruleset", dependencies=[need("project.read")])
    def ruleset(pid: str) -> dict[str, Any]:
        rules, own = store.ruleset(pid, _preset(store, pid))
        return {
            "ref": rules.ref,
            "status": rules.status,
            "confirmed_by": rules.confirmed_by,
            "confirmed_on": rules.confirmed_on,
            "description": rules.description,
            "based_on": rules.based_on,
            "own": own,
            "rules": [
                {"ref": r, "value": rules.describe(r), "citation": rules.citations.get(r, "")}
                for r in rules.rule_refs()
            ],
            "problems": rules.citation_problems(),
        }

    @app.post("/api/projects/{pid}/ruleset/confirm", dependencies=[need("project.confirm")])
    def confirm_ruleset(pid: str, body: ConfirmRules) -> dict[str, Any]:
        if not body.checked:
            raise HTTPException(400, "confirm that every rule was checked against the contract")
        rules, _ = store.ruleset(pid, _preset(store, pid))
        problems = rules.citation_problems()
        if problems:
            raise HTTPException(400, f"every rule needs a citation first: {'; '.join(problems)}")
        done = rules.confirmed(body.confirmed_by, body.confirmed_on)
        store.save_ruleset(pid, done)
        store.audit(
            pid, "rule set confirmed", f"{done.ref} by {done.confirmed_by} on {done.confirmed_on}"
        )
        return ruleset(pid)

    @app.post("/api/projects/{pid}/ruleset/withdraw", dependencies=[need("project.confirm")])
    def withdraw_ruleset(pid: str) -> dict[str, Any]:
        """Withdraws a confirmation; the project's copy (and any edits) is kept."""
        rules, own = store.ruleset(pid, _preset(store, pid))
        if own and rules.status == "CONFIRMED":
            store.save_ruleset(pid, rules.unconfirmed())
            store.audit(pid, "rule set confirmation withdrawn", rules.ref)
        return ruleset(pid)

    @app.delete("/api/projects/{pid}/ruleset", dependencies=[need("project.edit")])
    def reset_ruleset(pid: str) -> dict[str, Any]:
        """Back to the packaged preset: the project's copy and its confirmation are dropped."""
        rules, own = store.ruleset(pid, _preset(store, pid))
        if own:
            store.save_ruleset(pid, None)
            store.audit(pid, "rule set reset to the packaged preset", rules.ref)
        return ruleset(pid)

    @app.get("/api/projects/{pid}/ruleset.yaml", dependencies=[need("project.read")])
    def download_ruleset(pid: str) -> Response:
        rules, _ = store.ruleset(pid, _preset(store, pid))
        text = yaml.safe_dump(rules.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
        return Response(
            text.encode("utf-8"),
            media_type="application/x-yaml",
            headers={"Content-Disposition": f'attachment; filename="{rules.id}.yaml"'},
        )

    @app.post("/api/projects/{pid}/ruleset.yaml", dependencies=[need("project.edit")])
    def upload_ruleset(pid: str, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        """An edited rule set for this project. It is kept unconfirmed whatever the file says:
        confirmation is given here, by name and date, after the rules are checked."""
        preset = _preset(store, pid)
        try:
            rules = RuleSet.model_validate(yaml.safe_load(file.file.read(1024 * 1024)))
        except yaml.YAMLError as exc:
            raise HTTPException(400, f"not valid YAML: {exc}") from exc
        except ValidationError as exc:
            raise HTTPException(400, f"not a valid rule set: {exc}") from exc
        packaged = load_ruleset(preset)
        if rules.id == preset:
            if not rules.same_rules(packaged):
                raise HTTPException(
                    400,
                    f"this file changes the rules of the packaged preset '{preset}' but keeps "
                    f"its id: give the edited rule set its own id (for example "
                    f"'{preset}_project'), so a workbook never names the preset for rules that "
                    "differ from it",
                )
            rules = rules.model_copy(update={"based_on": None})
        elif rules.id in list_presets():
            raise HTTPException(
                400, f"this is the packaged preset '{rules.id}'; the model uses '{preset}'"
            )
        elif not _RULESET_ID.fullmatch(rules.id):
            raise HTTPException(
                400, "a rule set id is 2-60 letters, digits, '_', '-' or '.', starting with one"
            )
        else:
            rules = rules.model_copy(update={"based_on": packaged.ref})
        problems = rules.citation_problems()
        if problems:
            raise HTTPException(400, f"every rule needs a citation: {'; '.join(problems)}")
        store.save_ruleset(pid, rules.unconfirmed())
        store.audit(pid, "rule set replaced from a file", f"{rules.ref} (unconfirmed)")
        return ruleset(pid)

    # -- history and audit ---------------------------------------------------------------------

    @app.get("/api/projects/{pid}/history", dependencies=[need("project.read")])
    def history(pid: str) -> list[dict[str, Any]]:
        return store.history(pid)

    @app.get("/api/projects/{pid}/history/{hid}", dependencies=[need("project.read")])
    def history_version(pid: str, hid: str) -> dict[str, Any]:
        return store.history_model(pid, hid)

    @app.post("/api/projects/{pid}/history/{hid}/restore", dependencies=[need("project.edit")])
    def restore(pid: str, hid: str, undo: bool = False) -> dict[str, Any]:
        """Restores a kept version; the model now is kept as a version first. ``undo``: the
        "Undo last change" button's (the newest version), said so in the audit log."""
        model = store.history_model(pid, hid)
        said = "undo: back to" if undo else "restored"
        store.save_model(pid, model, reason=f"{said} version {hid[:15]}")
        _, problems = validate_model_data(model)
        return {"model": model, "problems": problems}

    @app.get("/api/projects/{pid}/audit", dependencies=[need("project.read")])
    def audit(pid: str, limit: Annotated[int, Query(ge=1, le=2000)] = 300) -> list[dict]:
        return store.audit_log(pid, limit)

    # -- drawings ------------------------------------------------------------------------------

    @app.post("/api/projects/{pid}/drawings", status_code=201, dependencies=[need("project.edit")])
    def upload_drawing(
        pid: str,
        file: Annotated[UploadFile, File()],
        page: Annotated[int, Form()] = 1,
        pages: Annotated[str | None, Form()] = None,
    ) -> dict[str, Any]:
        """Uploads a PDF (one page, a list such as "1,3-5", or "all") or a DXF."""
        store.meta(pid)
        data = _read_upload(file)
        filename = file.filename or "drawing"
        if _is_dxf(filename, data):
            return _upload_dxf(store, pid, filename, data)
        if is_dwg(filename, data):
            return _upload_dwg(store, pid, filename, data)
        if not data.startswith(b"%PDF") and is_image(filename, data) is not None:
            return _upload_raster(store, pid, filename, data)
        if not data.startswith(b"%PDF"):
            raise HTTPException(
                400,
                "upload a PDF exported from CAD, a DXF, a DWG, or a scanned PNG/JPEG/TIFF image",
            )
        did = store.add_drawing(pid, filename, data)
        wanted = (pages or str(page)).strip().lower()
        try:
            first_page = 0 if wanted == "all" else _page_list(wanted)[0] - 1
            first = read_drawing(store, pid, did, first_page)
        except (ValueError, RuntimeError) as exc:  # pymupdf raises RuntimeError subclasses
            store.delete_drawing(pid, did)
            raise HTTPException(400, f"could not read the PDF: {exc}") from exc
        count = first["extraction"]["page_count"]
        rest = range(2, count + 1) if wanted == "all" else _page_list(wanted)[1:]
        added, failed = [first["entry"]], []
        for number in list(rest)[: MAX_PAGES_PER_UPLOAD - 1]:
            if not 1 <= number <= count:
                failed.append(f"page {number}: the PDF has {count} page(s)")
                continue
            other = store.add_drawing(pid, filename, data, shares=did)
            try:
                added.append(read_drawing(store, pid, other, number - 1)["entry"])
            except (ValueError, RuntimeError) as exc:
                store.delete_drawing(pid, other)
                failed.append(f"page {number}: {exc}")
        store.audit(pid, "drawing uploaded", f"{filename}: {len(added)} page(s)")
        return {**first, "added": added, "failed": failed}

    @app.post("/api/projects/{pid}/drawings/{did}/read", dependencies=[need("project.edit")])
    def reread_drawing(
        pid: str,
        did: str,
        page: Annotated[int | None, Query()] = None,
        options: Annotated[ReadOptions | None, Body()] = None,
    ) -> dict[str, Any]:
        entry = store.drawing_entry(pid, did)
        options = options or ReadOptions()
        number = options.page or page
        if options.profile is not None:
            bad = sorted({role for role in options.profile.values() if role not in ROLES})
            if bad:
                raise HTTPException(400, f"unknown layer role(s): {', '.join(bad)}")
            store.update_drawing(pid, did, profile=options.profile)
            store.audit(pid, "layer roles changed", f"{entry['filename']}")
        if options.kind is not None and options.kind != entry.get("kind", "architectural"):
            store.update_drawing(pid, did, kind=options.kind)
            store.audit(pid, "drawing kind set", f"{entry['filename']}: read as {options.kind}")
        if options.scale is not None:
            choice = _scale_choice(options.scale)
            store.update_drawing(pid, did, scale=choice)
            store.audit(pid, "drawing scale set", f"{entry['filename']}: {_describe(choice)}")
        target = number - 1 if number else entry.get("page", 0)
        page_changed = target != entry.get("page", 0)
        region = entry.get("region")
        if options.region is not None:
            region = _region(options.region, store, pid, did) if options.region else None
        elif page_changed:
            region = None  # a region of one page means nothing on another
        region_changed = region != entry.get("region")
        if region_changed:
            store.update_drawing(pid, did, region=region)
            what = "plan region set" if region else "plan region removed (whole page read)"
            if region:
                where = "x0, y0, x1, y1 = " + ", ".join(f"{v:.1f}" for v in region)
            else:
                where = "asked for" if options.region is not None else "page changed"
            store.audit(pid, what, f"{entry['filename']}: {where}")
        if options.boundaries is not None:
            store.update_drawing(pid, did, boundaries=[list(b) for b in options.boundaries])
            store.audit(
                pid,
                "boundary lines set",
                f"{entry['filename']}: {len(options.boundaries)} line(s)",
            )
        elif (page_changed or region_changed) and entry.get("boundaries"):
            # Lines drawn for one page or plan region mean nothing on another.
            why = "page changed" if page_changed else "plan region changed"
            store.update_drawing(pid, did, boundaries=[])
            store.audit(pid, "boundary lines removed", f"{entry['filename']}: {why}")
        if page_changed and entry.get("edits"):
            # Edits made on one page mean nothing on another (a region of the same page keeps
            # them: they are at page points).
            store.update_drawing(pid, did, edits=[])
            store.audit(pid, "drawing edits removed", f"{entry['filename']}: page changed")
        try:
            return read_drawing(store, pid, did, target)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, f"could not read the drawing: {exc}") from exc

    @app.post("/api/projects/{pid}/drawings/{did}/copy", dependencies=[need("project.edit")])
    def copy_drawing(pid: str, did: str) -> dict[str, Any]:
        """Another reading of the same page, for another plan on a sheet of several: it shares
        the file, the page, the layer roles and the scale, and starts with the whole page (crop
        it to its plan) and no boundary lines."""
        entry = store.drawing_entry(pid, did)
        keep = {k: entry[k] for k in _COPIED_FIELDS if k in entry}
        other = store.add_drawing(
            pid, entry["filename"], b"", shares=entry.get("file", did), **keep
        )
        page = entry.get("page", 0)
        try:
            result = read_drawing(store, pid, other, page)
        except (ValueError, RuntimeError) as exc:
            store.delete_drawing(pid, other)
            raise HTTPException(400, f"could not read the drawing: {exc}") from exc
        store.audit(
            pid, "drawing copied", f"{entry['filename']} page {page + 1}: another plan on it"
        )
        return result

    @app.post("/api/projects/{pid}/drawings/{did}/edits", dependencies=[need("project.edit")])
    def add_edit(pid: str, did: str, edit: Annotated[DrawingEdit, Body()]) -> dict[str, Any]:
        """Stores an edit made on the drawing (a space named, an opening tagged, a wall drawn)
        and reads the drawing again with it. Edits are kept with the drawing, at page points,
        and applied on every reading until removed."""
        entry = store.drawing_entry(pid, did)
        edits = list(entry.get("edits") or [])
        if len(edits) >= MAX_EDITS:
            raise HTTPException(400, f"a drawing keeps at most {MAX_EDITS} edits")
        numbers = [int(e["id"][1:]) for e in edits if str(e.get("id", ""))[1:].isdigit()]
        edit.id = f"E{max(numbers, default=0) + 1}"
        edits.append(edit.model_dump(mode="json"))
        store.update_drawing(pid, did, edits=edits)
        store.audit(pid, "drawing edited", f"{entry['filename']}: {edit.id}: {describe_edit(edit)}")
        try:
            return read_drawing(store, pid, did, entry.get("page", 0))
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, f"could not read the drawing: {exc}") from exc

    @app.delete(
        "/api/projects/{pid}/drawings/{did}/edits/{eid}", dependencies=[need("project.edit")]
    )
    def remove_edit(pid: str, did: str, eid: str) -> dict[str, Any]:
        entry = store.drawing_entry(pid, did)
        edits = list(entry.get("edits") or [])
        kept = [e for e in edits if e.get("id") != eid]
        if len(kept) == len(edits):
            raise NotFound(f"edit {eid}")
        store.update_drawing(pid, did, edits=kept)
        store.audit(pid, "drawing edit removed", f"{entry['filename']}: {eid}")
        try:
            return read_drawing(store, pid, did, entry.get("page", 0))
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, f"could not read the drawing: {exc}") from exc

    @app.post("/api/projects/{pid}/drawings/{did}/ocr", dependencies=[need("project.edit")])
    def ocr_crop(pid: str, did: str, body: Annotated[OcrCropRequest, Body()]) -> dict[str, Any]:
        """Runs local Tesseract OCR on one user-selected crop box and returns proposals only."""
        entry = store.drawing_entry(pid, did)
        box = (
            float(body.box[0]),
            float(body.box[1]),
            float(body.box[2]),
            float(body.box[3]),
        )
        with store.drawing_file(pid, did) as path:
            try:
                result = read_crop(path, int(entry.get("page", 0)), box, mode=body.mode)
            except (OcrError, ValueError, RuntimeError) as exc:
                raise HTTPException(400, str(exc)) from exc
        store.audit(
            pid,
            "crop ocr",
            f"{entry['filename']}: {body.mode}: {len(result.lines)} line(s) proposed",
        )
        return result.model_dump(mode="json")

    @app.delete(
        "/api/projects/{pid}/drawings/{did}", status_code=204, dependencies=[need("project.edit")]
    )
    def delete_drawing(pid: str, did: str) -> Response:
        entry = store.drawing_entry(pid, did)
        store.delete_drawing(pid, did)
        evidence = {k: v for k, v in store.evidence(pid).items() if v.get("drawing") != did}
        store.save_evidence(pid, evidence)
        store.audit(pid, "drawing deleted", entry["filename"])
        return Response(status_code=204)

    @app.get("/api/projects/{pid}/drawings/{did}", dependencies=[need("project.read")])
    def drawing(pid: str, did: str) -> dict[str, Any]:
        return {
            "entry": store.drawing_entry(pid, did),
            "extraction": store.extraction(pid, did).model_dump(mode="json"),
        }

    @app.post("/api/projects/{pid}/drawings/{did}/revision", dependencies=[need("project.edit")])
    def upload_drawing_revision(
        pid: str,
        did: str,
        file: Annotated[UploadFile, File()],
        page: Annotated[int | None, Form()] = None,
        note: Annotated[str | None, Form()] = None,
    ) -> dict[str, Any]:
        """Uploads a revised PDF or DXF for an existing drawing. Archives the previous revision
        non-destructively, carries over level, kind, layer roles, scale, region, boundaries and
        edits, reads the new file before changing anything stored (so an invalid file never drops
        the current drawing), and reports which edits no longer match."""
        entry = store.drawing_entry(pid, did)
        data = _read_upload(file)
        filename = file.filename or "drawing"
        is_dxf = _is_dxf(filename, data)
        dwg_file = (not is_dxf) and is_dwg(filename, data)
        img_file = (
            (not is_dxf)
            and (not dwg_file)
            and (not data.startswith(b"%PDF"))
            and is_image(filename, data) is not None
        )
        if not is_dxf and not dwg_file and not img_file and not data.startswith(b"%PDF"):
            raise HTTPException(
                400,
                "upload a PDF exported from CAD, a DXF, a DWG, or a scanned PNG/JPEG/TIFF image",
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_pdf = Path(tmpdir) / "revision.pdf"
            source_bytes: bytes | None = None
            extra_meta: dict[str, Any] = {}
            known_ratio: float | None = None
            if is_dxf:
                if page is not None and page != 1:
                    raise HTTPException(400, "a DXF converts to 1 page")
                try:
                    pdf_bytes, info = convert_dxf(data)
                except DxfError as exc:
                    raise HTTPException(400, str(exc)) from exc
                source_bytes = data
                known_ratio = info.ratio if info.exact else None
                extra_meta = {"format": "dxf", "known_ratio": known_ratio, "dxf": info.model_dump()}
                target_page = 0
            elif dwg_file:
                if page is not None and page != 1:
                    raise HTTPException(400, "a DWG converts to 1 page")
                try:
                    pdf_bytes, dxf_bytes, info, conv_name = dwg_to_pdf(data, filename)
                except (DwgError, DxfError) as exc:
                    raise HTTPException(400, str(exc)) from exc
                source_bytes = dxf_bytes
                known_ratio = info.ratio if info.exact else None
                extra_meta = {
                    "format": "dwg",
                    "converter": conv_name,
                    "known_ratio": known_ratio,
                    "dxf": info.model_dump(),
                }
                target_page = 0
            elif img_file:
                if page is not None and page != 1:
                    raise HTTPException(400, "a scanned image converts to 1 page")
                try:
                    pdf_bytes, img_fmt = image_to_pdf(data, filename)
                except RasterError as exc:
                    raise HTTPException(400, str(exc)) from exc
                extra_meta = {"format": "raster", "image_format": img_fmt}
                target_page = 0
            else:
                pdf_bytes = data
                target_page = -1
            tmp_pdf.write_bytes(pdf_bytes)

            try:
                doc, _ = open_page(tmp_pdf, 0)
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(400, f"could not read the PDF: {exc}") from exc
            try:
                page_count = doc.page_count
            finally:
                doc.close()

            if target_page < 0:
                if page is not None:
                    if not 1 <= page <= page_count:
                        raise HTTPException(
                            400, f"page {page} does not exist (the PDF has {page_count} page(s))"
                        )
                    target_page = page - 1
                else:
                    old_page = int(entry.get("page", 0))
                    if old_page < page_count:
                        target_page = old_page
                    elif page_count == 1:
                        target_page = 0
                    else:
                        raise HTTPException(
                            400,
                            f"page {old_page + 1} does not exist (the PDF has {page_count} "
                            "page(s)); pass page= to choose one",
                        )

            try:
                doc, pg = open_page(tmp_pdf, target_page)
                try:
                    width_pt, height_pt = pg.rect.width, pg.rect.height
                finally:
                    doc.close()
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(400, f"could not read the PDF: {exc}") from exc

            region = entry.get("region")
            boundaries = entry.get("boundaries")
            region_dropped = False
            if region is not None:
                x0, x1 = sorted(
                    (max(0.0, min(region[0], width_pt)), max(0.0, min(region[2], width_pt)))
                )
                y0, y1 = sorted(
                    (max(0.0, min(region[1], height_pt)), max(0.0, min(region[3], height_pt)))
                )
                if x1 - x0 < MIN_REGION_PT or y1 - y0 < MIN_REGION_PT:
                    region = None
                    boundaries = []
                    region_dropped = True
                else:
                    region = [round(v, 2) for v in (x0, y0, x1, y1)]

            try:
                extraction = extract_with_entry(
                    tmp_pdf,
                    entry,
                    target_page,
                    filename=filename,
                    known_ratio=known_ratio,
                    region=region,
                    boundaries=boundaries,
                    transcribed=[],
                    paper_title=(extra_meta.get("dxf") or {}).get("title_block"),
                )
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(400, f"could not read the drawing: {exc}") from exc

        updates = {**extra_meta, **reading_fields(target_page, extraction)}
        # Rows transcribed by AI from the old revision, and a look at an old scan, do not hold
        # for the new one: the schedule may have changed. Prepare again to read it.
        dropped_rows = len(entry.get("ai_rows") or [])
        updates["ai_rows"] = []
        if region_dropped:
            updates["region"] = None
            updates["boundaries"] = []
        elif region is not None:
            updates["region"] = region
        updated = store.revise_drawing(
            pid,
            did,
            filename,
            pdf_bytes,
            source=source_bytes,
            extraction=extraction,
            updates=updates,
            note=(note.strip()[:300] if note and note.strip() else None),
        )
        results = extraction.edit_results
        lost = [r.model_dump(mode="json") for r in results if r.found < r.of]
        profile = entry.get("profile") or {}
        carried = {
            "kind": extraction.kind,
            "scale": _describe(entry.get("scale")),
            "profile_layers": sum(1 for k in profile if k in extraction.layer_profile),
            "region": region is not None,
            "region_dropped": region_dropped,
            "boundaries": len(boundaries or []),
            "level": updated.get("level"),
            "edits_total": len(results),
            "edits_applied": sum(1 for r in results if r.found >= r.of),
            "lost_edits": lost,
            "ai_rows_dropped": dropped_rows,
        }
        old_rev = len(updated.get("revisions") or [])
        details = [f"rev {old_rev} -> rev {updated['revision']}: {updated['filename']}"]
        if updated.get("level"):
            details.append(f"applied before to {updated['level']} (apply again to update model)")
        if lost:
            details.append(
                f"{len(lost)} edit(s) no longer apply: {', '.join(r['id'] for r in lost)}"
            )
        if region_dropped:
            details.append("plan region dropped (outside the revised sheet size)")
        if dropped_rows:
            details.append(
                f"{dropped_rows} schedule row(s) transcribed by AI not carried (prepare again)"
            )
        store.audit(pid, "drawing revision uploaded", details)
        return {
            "entry": updated,
            "extraction": extraction.model_dump(mode="json"),
            "carried": carried,
        }

    @app.get(
        "/api/projects/{pid}/drawings/{did}/revisions/{rev}", dependencies=[need("project.read")]
    )
    def drawing_revision(pid: str, did: str, rev: int) -> dict[str, Any]:
        entry = store.drawing_entry(pid, did)
        archived = next((r for r in entry.get("revisions") or [] if r.get("revision") == rev), None)
        if archived is None:
            raise NotFound(f"revision {rev} of drawing {did}")
        return {
            "revision": archived,
            "extraction": store.revision_extraction(pid, did, rev).model_dump(mode="json"),
        }

    @app.get(
        "/api/projects/{pid}/drawings/{did}/revisions/{rev}/file",
        dependencies=[need("project.read")],
    )
    def drawing_revision_file(pid: str, did: str, rev: int) -> Response:
        entry = store.drawing_entry(pid, did)
        archived = next((r for r in entry.get("revisions") or [] if r.get("revision") == rev), None)
        if archived is None:
            raise NotFound(f"revision {rev} of drawing {did}")
        data = store.revision_bytes(pid, did, rev, ".pdf")
        return _download(data, "application/pdf", archived["filename"])

    @app.get("/api/projects/{pid}/drawings/{did}/page.png", dependencies=[need("project.read")])
    def drawing_image(pid: str, did: str) -> Response:
        png = store.render(pid, did)
        if png is None:
            entry = store.drawing_entry(pid, did)
            with store.drawing_file(pid, did) as path:
                png = render_png(path, entry.get("page", 0))
            store.save_render(pid, did, png)
        return Response(png, media_type="image/png")

    @app.post("/api/projects/{pid}/drawings/{did}/apply", dependencies=[need("project.edit")])
    def apply_drawing(pid: str, did: str, body: ApplyDrawing) -> dict[str, Any]:
        try:
            draft = (
                apply_again(store, pid, did, body.level)
                if body.again
                else apply_stored_drawing(
                    store,
                    pid,
                    did,
                    body.level,
                    replace=body.replace,
                    columns_level=body.columns_level,
                    bars=body.bars,
                )
            )
        except (DraftConflict, NotAgain) as exc:
            raise HTTPException(409, str(exc)) from exc
        except NotApplicable as exc:
            raise HTTPException(400, str(exc)) from exc
        _, problems = validate_model_data(draft.model)
        return {"model": draft.model, "notes": draft.notes, "problems": problems}

    @app.post(
        "/api/projects/{pid}/drawings/{did}/elevation/apply", dependencies=[need("project.edit")]
    )
    def apply_elevation_proposal(
        pid: str, did: str, body: ApplyElevationProposal
    ) -> dict[str, Any]:
        """Applies user-reviewed elevation proposals (uniform height, horizontal steps, gable
        triangles, or level external height) onto one ExternalFace without overwriting anything
        until explicitly confirmed."""
        entry = store.drawing_entry(pid, did)
        extraction = store.extraction(pid, did)
        if extraction.kind != "elevation":
            raise HTTPException(400, "this drawing is not read as an elevation")
        if body.steps and body.height_mm is not None:
            raise HTTPException(400, "give uniform height_mm or steps, not both")
        if body.gable_only and (body.steps or body.height_mm is not None or not body.gables):
            raise HTTPException(400, "gable_only requires gables and no height_mm or steps")

        model = copy.deepcopy(store.model(pid))
        levels = {lv["id"]: lv for lv in model.get("levels", [])}
        if body.level not in levels:
            raise HTTPException(400, f"unknown level '{body.level}'")

        faces = model.setdefault("external_faces", [])
        notes: list[str] = []
        created = body.target_face_id is None
        if body.target_face_id is not None:
            target = next((f for f in faces if f["id"] == body.target_face_id), None)
            if target is None:
                raise NotFound(f"external face '{body.target_face_id}'")
            if target["level"] != body.level:
                raise HTTPException(
                    400, f"external face {target['id']} is on {target['level']}, not {body.level}"
                )
            if body.description:
                target["description"] = body.description.strip()
            if body.length_mm is not None:
                target["length_mm"] = body.length_mm
            notes.append(f"Updated external face {target['id']}")
        else:
            length = body.length_mm
            if length is None and body.steps:
                length = sum(s.length_mm * s.count for s in body.steps)
            bases = {g.base_mm for g in body.gables}
            if length is None and len(bases) == 1:
                length = bases.pop()  # the face is as long as its gables' common base
            if length is None:
                raise HTTPException(
                    400,
                    "give length_mm or steps when creating a new external face"
                    + (" (its gables have different bases)" if bases else ""),
                )
            taken = {f["id"] for f in faces}
            n = 1
            while f"{body.level}-EL{n}" in taken:
                n += 1
            target = {
                "id": f"{body.level}-EL{n}",
                "level": body.level,
                "description": (body.description or f"{entry['filename']} elevation").strip(),
                "length_mm": length,
                "openings": [],
                # A person reviewed and applied every value: the elevation only proposed them.
                # Not a drawing provenance, so reading the plan of the level again keeps it.
                "provenance": Provenance.USER_INPUT.value,
            }
            faces.append(target)
            notes.append(f"Added external face {target['id']} on {body.level}")

        if body.steps:
            target["steps"] = [s.model_dump(mode="json") for s in body.steps]
            target.pop("height_mm", None)
            target.pop("gable_only", None)
            notes.append(f"Applied {len(body.steps)} step(s)")
        elif body.height_mm is not None:
            target["height_mm"] = body.height_mm
            target.pop("steps", None)
            target.pop("gable_only", None)
            notes.append(f"Set face height to {body.height_mm} mm")

        if body.gable_only:
            target["gable_only"] = True
            target.pop("height_mm", None)
            target.pop("steps", None)

        if body.gables:
            target["gables"] = [g.model_dump(mode="json") for g in body.gables]
            notes.append(f"Applied {len(body.gables)} gable peak(s)")

        try:
            ExternalFace.model_validate(target)
        except ValidationError as exc:
            raise HTTPException(422, describe_errors(exc)) from exc

        if body.set_level_external_height_mm is not None:
            levels[body.level]["external_height_mm"] = body.set_level_external_height_mm
            notes.append(
                f"Set {body.level} external height to {body.set_level_external_height_mm} mm"
            )

        # A face that already has evidence (read from the plan) keeps it: a revision of that
        # plan finds the face again by those boxes. Only a face created here, or one without
        # evidence, gets the elevation's boxes.
        ev = dict(store.evidence(pid))
        keep = not created and target["id"] in ev
        if body.evidence_boxes and keep:
            notes.append(
                f"Kept the evidence of {target['id']} on the drawing it was read from; the "
                "elevation's boxes are not stored over it"
            )
        store.save_model(pid, model, reason=f"elevation proposals applied from {entry['filename']}")
        store.update_drawing(pid, did, level=body.level)
        if body.evidence_boxes and not keep:
            ev[target["id"]] = {
                "drawing": did,
                "page": entry.get("page", 0),
                "boxes": [list(b) for b in body.evidence_boxes],
            }
            store.save_evidence(pid, ev)
        _, problems = validate_model_data(model)
        return {"model": model, "notes": notes, "problems": problems}

    @app.get("/api/projects/{pid}/evidence", dependencies=[need("project.read")])
    def evidence(pid: str) -> dict[str, Any]:
        ids = _entity_ids(store.model(pid))
        return {k: v for k, v in store.evidence(pid).items() if k in ids}

    # -- BOQ import ----------------------------------------------------------------------------

    @app.post("/api/projects/{pid}/boq/import", dependencies=[need("project.edit")])
    def import_boq(
        pid: str,
        file: Annotated[UploadFile, File()],
        sheets: Annotated[list[str] | None, Form()] = None,
    ) -> dict[str, Any]:
        """Reads a BOQ workbook or CSV and returns its rows (from the ``sheets`` chosen, else
        every sheet); nothing is saved until the user adds the rows they want."""
        store.meta(pid)
        data = _read_upload(file)
        try:
            found = read_boq(data, file.filename or "boq.xlsx", sheets)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return found.model_dump(mode="json")

    # -- review --------------------------------------------------------------------------------

    @app.post("/api/projects/{pid}/review", dependencies=[need("project.verify")])
    def verify(pid: str, body: VerifyLines, request: Request) -> dict[str, Any]:
        result = _run(store, pid)
        wanted = set(body.fingerprints)
        lines = [ln for ln in result.all_lines() if fingerprint(ln) in wanted]
        review = store.review(pid)
        done = record(review, lines, verified=body.verified, note=body.note[:200], by=by(request))
        store.save_review(pid, review)
        if done:
            store.audit(pid, "lines verified" if body.verified else "verification removed", done)
        return {"changed": len(done), "verified": len(review["verified"])}

    @app.get("/api/projects/{pid}/preflight", dependencies=[need("project.read")])
    def preflight(pid: str) -> dict[str, Any]:
        """What stands between the project and a workbook to issue: the check before issue's
        findings, as the Check tab lists them, counted (``checker.readiness``). Nothing is sent
        and nothing is changed."""
        checked = run_checks(store, pid, take_off(store, pid))
        run, _ = runs.latest(pid, "check")
        return check_readiness(checked, check_view(store, pid, checked, run))

    # -- takeoff -------------------------------------------------------------------------------

    @app.post("/api/projects/{pid}/takeoff", dependencies=[need("project.read")])
    def takeoff(pid: str) -> dict[str, Any]:
        review = store.review(pid)
        result, lapsed = apply_review(_run(store, pid), review)
        return _summary(result, lapsed, review)

    @app.post("/api/projects/{pid}/bbs", dependencies=[need("project.read")])
    def bbs(pid: str) -> dict[str, Any]:
        """The bar bending schedule and steel abstract of the saved model, computed by the
        engine. The Reinforcement tab asks after every save, so a model not complete yet is
        not an error here: the answer says what it still needs (``problems``)."""
        try:
            result = _run(store, pid)
        except HTTPException as e:
            if e.status_code != 422 or not isinstance(e.detail, dict):
                raise
            return {
                "bbs": None,
                "steel": None,
                "issues": [],
                "message": e.detail["message"],
                "problems": e.detail["problems"],
            }
        return {**_bbs_summary(result), "message": None, "problems": []}

    @app.get("/api/projects/{pid}/export.xlsx", dependencies=[need("project.read")])
    def export(pid: str, baseline: str | None = None, profile: str | None = None) -> Response:
        """The workbook; with ``baseline``, a Changes sheet against that baseline too."""
        prof = _packaged_profile(profile)
        result, _ = apply_review(_run(store, pid), store.review(pid))
        changes = None
        if baseline is not None:
            changes = compare(_stored_baseline(store, "project", pid, baseline), result)
        filename = f"{_safe_name(store.meta(pid)['name'])}-measurement.xlsx"
        data = _workbook_bytes(
            write_workbook,
            result,
            filename,
            where=_where(store, pid),
            changes=changes,
            profile=prof,
        )
        store.save_export(pid, filename, data)
        since = f" with the changes since baseline '{changes.baseline_label}'" if changes else ""
        prof_note = "" if prof.is_default else f" (profile {prof.id})"
        store.audit(pid, "workbook exported", f"{filename}{since}{prof_note}")
        return _download(data, XLSX_TYPE, filename)

    # -- baselines: the takeoff frozen, and what changed since -----------------------------

    @app.get("/api/projects/{pid}/baselines", dependencies=[need("project.read")])
    def project_baselines(pid: str) -> list[dict[str, Any]]:
        return store.list_baselines("project", pid)

    @app.post(
        "/api/projects/{pid}/baselines", status_code=201, dependencies=[need("project.baseline")]
    )
    def freeze_project(pid: str, body: NewBaseline, request: Request) -> dict[str, Any]:
        """Freezes the takeoff as it is now, with the lines its reviewers verified."""
        result, _ = apply_review(_run(store, pid), store.review(pid))
        frozen = freeze(
            result,
            label=body.label.strip(),
            created_at=_now(),
            note=body.note,
            created_by=by(request),
        )
        entry = store.save_baseline("project", pid, frozen)
        store.audit(pid, "baseline frozen", _baseline_detail(entry))
        return entry

    @app.get("/api/projects/{pid}/baselines/{bid}/changes", dependencies=[need("project.read")])
    def project_changes(pid: str, bid: str) -> dict[str, Any]:
        """The takeoff now (reviewed) against the baseline, computed by the engine."""
        baseline = _stored_baseline(store, "project", pid, bid)
        result, _ = apply_review(_run(store, pid), store.review(pid))
        return {"baseline": bid, **compare(baseline, result).model_dump(mode="json")}

    @app.get("/api/projects/{pid}/markup.pdf", dependencies=[need("project.read")])
    def markup(pid: str) -> Response:
        """The drawings with every entity read from them outlined and labelled with the Refs
        of the measurement lines that use it."""
        from buildmetric.drawing.markup import Highlight, markup_pdf

        result = _run(store, pid)
        refs: dict[str, list[str]] = {}
        for line in result.all_lines():
            for source in line.sources:
                refs.setdefault(source, []).append(line.id)
        model = result.model
        kinds = {r.id: "room" for r in model.rooms}
        kinds.update({w.id: "wall" for w in model.walls})
        kinds.update({o.id: "opening" for o in model.openings})
        kinds.update({f.id: "face" for f in model.external_faces})
        kinds.update({f.id: "footing" for f in model.footings})
        kinds.update({c.id: "column" for c in model.columns})
        kinds.update({b.id: "beam" for b in model.frame_beams})
        kinds.update({s.id: "slab" for s in model.slabs})
        found: dict[str, list[Highlight]] = {}
        for entity, at in store.evidence(pid).items():
            if entity in kinds and isinstance(at, dict) and at.get("drawing"):
                found.setdefault(at["drawing"], []).append(
                    Highlight(
                        page=int(at.get("page", 0)),
                        boxes=[tuple(b) for b in at.get("boxes", [])],
                        entity=entity,
                        kind=kinds[entity],
                        refs=refs.get(entity, []),
                    )
                )
        drawings = [
            (store.drawing_bytes(pid, entry["id"]), found[entry["id"]])
            for entry in store.meta(pid)["drawings"]
            if entry["id"] in found
        ]
        try:
            data = markup_pdf(drawings)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        filename = f"{_safe_name(store.meta(pid)['name'])}-markup.pdf"
        store.save_export(pid, filename, data)
        store.audit(pid, "marked-up drawing exported", filename)
        return _download(data, "application/pdf", filename)

    # -- AI helper -----------------------------------------------------------------------------

    def _settings() -> Any:
        """The AI settings: the saved ones, or on hosted stores the environment's alone (a
        settings.json left in the container's folder is not read: it would be lost anyway)."""
        if on_hosted:
            return AISettings()
        return load_settings(data_dir)

    def _settings_view(current: Any) -> dict[str, Any]:
        return {
            **current.public(),
            "enabled": ai_on,
            "saved_here": not on_hosted,
            "hosted_notice": HOSTED_SETTINGS if on_hosted else None,
        }

    @app.get("/api/settings", dependencies=[need("settings")])
    def settings() -> dict[str, Any]:
        return {"ai": _settings_view(_settings()), "data_dir": str(data_dir.resolve())}

    @app.put("/api/settings", dependencies=[need("settings")])
    def update_settings(body: SettingsUpdate) -> dict[str, Any]:
        _require_ai()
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

    def _tier() -> str:
        """The key's plan as its owner declares it: free unless they say paid."""
        return _settings().effective_tier()

    def _client() -> Client:
        """What asks the AI service: a fake in the tests, else Gemini with the saved key."""
        if app.state.ai_model is not None:
            return app.state.ai_model
        settings = _settings()
        key = settings.effective_key()
        if not key:
            where = "in the server's environment (GEMINI_API_KEY)" if on_hosted else "in Settings"
            raise AIError(
                f"No AI key set. Add a Gemini API key {where} (free from Google AI Studio)"
            )
        tier = settings.effective_tier()
        return GeminiClient(key, settings.model, pacer=pacer_for(settings.pace()), tier=tier)

    runs = Runs(store, _client, tier=_tier)
    app.state.ai_runs = runs

    def _gateway(pid: str) -> Gateway:
        """The only way a project's content is sent: nothing without its consent, and nothing of
        a project marked as holding client data on a key declared free tier."""
        _require_ai()
        book = StoreBook(store, pid)
        if not book.allowed():
            raise HTTPException(
                403, "AI is not allowed for this project: an owner allows it on its Prepare tab."
            )
        tier = _tier()
        if blocked(book.client_data(), tier):
            raise HTTPException(403, f"{CLIENT_DATA_ON_FREE_TIER}.")
        try:
            return Gateway(_client(), book, tier=tier)
        except AIError as exc:
            raise HTTPException(400, f"{exc}.") from exc

    @app.post("/api/settings/test", dependencies=[need("settings")])
    def test_settings() -> dict[str, Any]:
        """Asks one question with nothing of any project in it."""
        _require_ai()
        try:
            client = _client()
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

    @app.post("/api/projects/{pid}/ai/boq", dependencies=[need("project.ai")])
    def ai_boq(pid: str, body: AiItems | None = None) -> dict[str, Any]:
        model = _gateway(pid)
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
        model = _gateway(pid)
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
        model = _gateway(pid)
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

    @app.get("/api/projects/{pid}/ai", dependencies=[need("project.read")])
    def ai_view(pid: str) -> dict[str, Any]:
        """Whether AI is allowed here, what its latest run did, and what a person decided."""
        consent = store.ai_consent(pid)
        run, live = runs.latest(pid)
        holds, tier = store.client_data(pid), _tier()
        return {
            "enabled": ai_on,
            "consent": consent,
            "client_data": holds,
            "tier": tier,
            "blocked": CLIENT_DATA_ON_FREE_TIER if blocked(holds is not None, tier) else None,
            "model": _settings().model,
            "requests_last_day": len(store.ai_requests(pid, _now())),
            "run": None if run is None else view(store, pid, run),
            "live": live,
        }

    @app.put("/api/projects/{pid}/ai/consent", dependencies=[need("project.ai_consent")])
    def ai_consent(pid: str, body: AiConsent) -> dict[str, Any]:
        if body.allowed:
            _require_ai()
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
        if body.client_data and _tier() != "paid":
            runs.stop(pid, f"{CLIENT_DATA_ON_FREE_TIER}.")
        return ai_view(pid)

    @app.put("/api/projects/{pid}/ai/scans/{did}", dependencies=[need("project.ai")])
    def ai_scan(pid: str, did: str, body: AiLook, request: Request) -> dict[str, Any]:
        """Records that a person looked at this revision of a scan for prices. Nothing is sent."""
        entry = store.drawing_entry(pid, did)
        page = f"{entry['filename']} page {entry.get('page', 0) + 1}"
        if body.looked:
            _require_ai()
            seen = {
                "revision": int(entry.get("revision", 1)),
                "by": by(request),
                "at": _now().isoformat(timespec="seconds"),
            }
            store.update_drawing(pid, did, ai_scan=seen)
            store.audit(pid, "scan looked at before AI", f"{page}: it shows no rates or amounts")
        elif entry.get("ai_scan"):
            store.update_drawing(pid, did, ai_scan=None)
            store.audit(pid, "scan look taken back", page)
        return {"entry": store.drawing_entry(pid, did)}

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
        _gateway(pid)
        try:
            run = runs.start(pid, by(request))
        except RunConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        store.audit(
            pid, "AI run started", f"{run.model}: {sum(s.questions for s in run.steps)} question(s)"
        )
        return ai_view(pid)

    @app.post("/api/projects/{pid}/ai/resume", dependencies=[need("project.ai")])
    def ai_resume(pid: str) -> dict[str, Any]:
        _gateway(pid)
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

    # -- the check before issue ---------------------------------------------------------------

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
            "model": _settings().model,
            "requests_last_day": len(store.ai_requests(pid, _now())),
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
        _gateway(pid)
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
        _gateway(pid)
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

    # -- the copilot -------------------------------------------------------------------------------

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
                    if blocked(store.client_data(pid) is not None, _tier())
                    else None
                ),
                "model": _settings().model,
                "requests_last_day": len(store.ai_requests(pid, _now())),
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
        gateway = _gateway(pid)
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

    # -- consultant memory (``app/memory.py``: code only, nothing is sent) ---------------------

    def _consultant(mid: str) -> memory.Consultant:
        found = memory.load(store, mid)
        if found is None:
            raise HTTPException(404, "No such consultant in the memory.")
        return found

    @app.get("/api/memory", dependencies=[need("signed_in")])
    def memory_list() -> list[dict[str, Any]]:
        """Every consultant's memory, with how much it holds."""
        out = []
        for raw in store.consultants():
            found = memory.load(store, raw["id"])
            if found is None:
                out.append({"id": raw["id"], "name": raw.get("name"), "broken": True})
                continue
            sources = {
                s.project for c in found.conventions.values() for v in c.variants for s in v.sources
            }
            out.append(
                {
                    "id": found.id,
                    "name": found.name,
                    "created": found.created,
                    "counts": found.counts(),
                    "conventions": len(found.conventions),
                    "projects": len(sources),
                }
            )
        return out

    @app.get("/api/memory/{mid}", dependencies=[need("signed_in")])
    def memory_detail(mid: str, request: Request) -> dict[str, Any]:
        """A consultant's conventions and where they came from (a project the person may not
        open is named "another project")."""
        return memory.consultant_view(_consultant(mid), _opener(gate, request))

    @app.patch("/api/memory/{mid}", dependencies=[need("settings")])
    def memory_rename(mid: str, body: ConsultantName, request: Request) -> dict[str, Any]:
        _consultant(mid)
        try:
            renamed = memory.rename(store, mid, body.name)
        except memory.Refused as exc:
            raise HTTPException(400, str(exc)) from exc
        return memory.consultant_view(renamed, _opener(gate, request))

    @app.delete("/api/memory/{mid}", dependencies=[need("settings")])
    def memory_delete(mid: str) -> dict[str, Any]:
        """Deletes a consultant's memory. Projects that chose it keep what they accepted from it
        (with its review notes); it proposes nothing more. A record that cannot be read (edited
        by hand) can be deleted too."""
        if store.consultant(mid) is None:
            raise HTTPException(404, "No such consultant in the memory.")
        store.delete_consultant(mid)
        return {"deleted": mid}

    @app.post("/api/memory/{mid}/forget", dependencies=[need("settings")])
    def memory_forget(mid: str, body: MemoryForget, request: Request) -> dict[str, Any]:
        _consultant(mid)
        gone = memory.forget(store, mid, body.keys) if body.keys else 0
        if body.project:
            gone += memory.forget_project(store, mid, body.project)
        return {
            "forgotten": gone,
            **memory.consultant_view(_consultant(mid), _opener(gate, request)),
        }

    @app.get("/api/projects/{pid}/memory", dependencies=[need("project.read")])
    def project_memory(pid: str, consultant: str | None = None) -> dict[str, Any]:
        """The project's consultant, those whose drawings look alike, what its memory proposes
        and what this project could teach. Nothing is changed and nothing is sent."""
        store.meta(pid)
        return memory.project_view(store, pid, consultant)

    @app.put("/api/projects/{pid}/memory/consultant", dependencies=[need("project.edit")])
    def project_consultant(pid: str, body: ConsultantChoice) -> dict[str, Any]:
        meta = store.meta(pid)
        if body.consultant is not None:
            chosen = _consultant(body.consultant)
            store.set_consultant(pid, chosen.id)
            store.audit(pid, "consultant chosen", chosen.name)
        elif meta.get("consultant"):
            store.set_consultant(pid, None)
            store.audit(pid, "consultant no longer chosen")
        return memory.project_view(store, pid)

    @app.post("/api/projects/{pid}/memory/remember", dependencies=[need("project.edit")])
    def project_remember(pid: str, body: MemoryRemember) -> dict[str, Any]:
        """Writes what a person ticked into a consultant's memory. Nothing is sent."""
        try:
            done = memory.remember(store, pid, list(body.keys), mid=body.consultant, name=body.name)
        except memory.Refused as exc:
            raise HTTPException(409, str(exc)) from exc
        return {**memory.project_view(store, pid), "done": done.model_dump()}

    @app.post("/api/projects/{pid}/memory/decide", dependencies=[need("project.edit")])
    def project_memory_decide(pid: str, body: MemoryDecision) -> dict[str, Any]:
        """Accepts (each changed entry keeps a review note) or rejects what the memory
        proposes. Nothing is sent."""
        store.meta(pid)
        keys = list(dict.fromkeys(body.keys))
        if body.accept:
            done = memory.accept(store, pid, keys)
        else:
            done = memory.Decided(accepted=[])
            memory.reject(store, pid, keys)
        return {**memory.project_view(store, pid), "done": done.model_dump()}

    # -- AI across an estimate's blocks --------------------------------------------------------

    def _block_projects(eid: str) -> list[tuple[str, str | None]]:
        """Each block and its project (None: a block made from a model file)."""
        return [(b.id, b.project) for b in _stored_estimate(store, eid).blocks]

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
            "requests_last_day": len(store.ai_requests(pid, _now())),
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
            result = _run_estimate(store, eid)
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
            "model": _settings().model,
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
        _require_ai()
        try:
            _client()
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
                if blocked(store.client_data(pid) is not None, _tier()):
                    skipped[block_id] = (
                        "its project is marked as holding client data and the AI key is "
                        "declared free tier: nothing of it is sent"
                    )
                    continue
                basis = (
                    hashlib.sha256(store.model_bytes(pid)).hexdigest()[:16]
                    if purpose == "check"
                    else None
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
        chosen = _consultant(body.consultant) if body.consultant is not None else None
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

    # -- estimates of several blocks -----------------------------------------------------------

    @app.get("/api/estimates", dependencies=[need("signed_in")])
    def estimates(request: Request) -> list[dict[str, Any]]:
        return gate.visible(request, "estimates", store.list_estimates())

    @app.post("/api/estimates", status_code=201, dependencies=[need("estimate.create")])
    def create_estimate(raw: Annotated[dict[str, Any], Body()], request: Request) -> dict[str, Any]:
        estimate = _valid_estimate(store, raw, _opener(gate, request))
        try:
            meta = store.create_estimate(estimate)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        give(request, "estimates", meta["id"])
        store.estimate_audit(
            meta["id"],
            "estimate created",
            [meta["name"]] + [_describe_block(b) for b in estimate.blocks],
        )
        return estimate_view(meta["id"])

    @app.post("/api/samples/estimate", status_code=201, dependencies=[need("estimate.create")])
    def sample_estimate(request: Request) -> dict[str, Any]:
        """A new copy of the sample estimate (synthetic, priced): a new project for each of its
        blocks, given to the person who asked, as the estimate is."""
        meta, projects = create_sample_estimate(store)
        for pid in projects:
            give(request, "projects", pid)
        give(request, "estimates", meta["id"])
        return {**estimate_view(meta["id"]), "projects": projects}

    @app.get("/api/estimates/{eid}", dependencies=[need("estimate.read")])
    def estimate_view(eid: str) -> dict[str, Any]:
        """The estimate, and for each block what stands between it and a takeoff: its project
        missing, its model not complete, its rule set. Nothing is measured here."""
        estimate = _stored_estimate(store, eid)
        return {
            "meta": store.estimate_meta(eid),
            "estimate": estimate.model_dump(mode="json", exclude_none=True),
            "blocks": [_block_state(store, block.id, block.project) for block in estimate.blocks],
            "sheets": estimate_block_prefixes([block.id for block in estimate.blocks]),
        }

    @app.put("/api/estimates/{eid}", dependencies=[need("estimate.edit")])
    def save_estimate(
        eid: str, raw: Annotated[dict[str, Any], Body()], request: Request
    ) -> dict[str, Any]:
        """Replaces the estimate (its information and its blocks). It is checked first, strictly:
        an estimate that is not valid is not stored, and the answer says why (422)."""
        store.estimate_meta(eid)
        estimate = _valid_estimate(store, raw, _opener(gate, request))
        try:
            old: Estimate | None = store.estimate(eid)
        except (ValidationError, yaml.YAMLError):
            old = None  # the stored file had been broken by hand: replaced now
        store.save_estimate(eid, estimate)
        changes = _estimate_changes(old, estimate)
        if changes:
            store.estimate_audit(eid, "estimate changed", changes)
        return estimate_view(eid)

    @app.post("/api/estimates/{eid}/takeoff", dependencies=[need("estimate.read")])
    def estimate_takeoff(eid: str) -> dict[str, Any]:
        """Each block measured from its project, with the project's human review applied, then
        the blocks' item totals added up by the engine (``combine_blocks``)."""
        return _estimate_result_view(_run_estimate(store, eid))

    @app.get("/api/estimates/{eid}/export.xlsx", dependencies=[need("estimate.read")])
    def export_estimate(
        eid: str, baseline: str | None = None, profile: str | None = None
    ) -> Response:
        """The workbook of all blocks; with ``baseline``, a Changes sheet against it too."""
        prof = _packaged_profile(profile)
        result = _run_estimate(store, eid)
        changes = None
        if baseline is not None:
            changes = compare(_stored_baseline(store, "estimate", eid, baseline), result)
        where = {block.id: _where(store, block.project or "") for block in result.estimate.blocks}
        filename = f"{_safe_name(store.estimate_meta(eid)['name'])}-estimate.xlsx"
        data = _workbook_bytes(
            write_estimate_workbook,
            result,
            filename,
            where=where,
            changes=changes,
            profile=prof,
        )
        store.save_estimate_export(eid, filename, data)
        since = f" with the changes since baseline '{changes.baseline_label}'" if changes else ""
        prof_note = "" if prof.is_default else f" (profile {prof.id})"
        store.estimate_audit(eid, "workbook exported", f"{filename}{since}{prof_note}")
        return _download(data, XLSX_TYPE, filename)

    # -- an estimate's agreement ---------------------------------------------------------------

    @app.post("/api/estimates/{eid}/boq/import", dependencies=[need("estimate.edit")])
    def import_agreement(
        eid: str,
        file: Annotated[UploadFile, File()],
        sheets: Annotated[list[str] | None, Form()] = None,
        rows: Annotated[list[str] | None, Form()] = None,
        headings: Annotated[bool, Form()] = True,
        update: Annotated[bool, Form()] = False,
        apply: Annotated[bool, Form()] = False,
    ) -> dict[str, Any]:
        """Reads a BOQ workbook or CSV for the estimate's agreement: each item with its
        quantity, rate and amount as the file states them, whether it can be added (an item
        without a number or a known unit, or already in the agreement or the extra items,
        cannot), and, where the file states an amount, the engine's ROUND(qty x rate) to check
        it against. Nothing is stored unless ``apply``: then the ``rows`` chosen by key (every
        row that can be added, when none are named) are added to the agreement in the file's
        order, under their headings (``headings``), each with a review note where the file's
        figures need checking. With ``update``, a row whose number the agreement already has, in
        the same unit, updates that item's quantity and rate (and its note) in place: its
        description, heading and place are kept."""
        store.estimate_meta(eid)
        estimate = _stored_estimate(store, eid)
        data = _read_upload(file)
        filename = file.filename or "boq.xlsx"
        try:
            found = read_boq(data, filename, sheets)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        rules, rules_note = _estimate_amount_rules(store, estimate)
        preview = _agreement_preview(estimate, found, rules, update=update)
        out: dict[str, Any] = {
            **found.model_dump(mode="json", exclude={"rows", "notes"}),
            "rows": preview,
            "notes": found.notes + ([rules_note] if rules_note else []),
            "item_decimals": rules.item_decimals if rules else None,
        }
        if not apply:
            return out
        keys = {row["key"] for row in preview}
        if rows:
            chosen = set(rows)
        else:
            default = {"new", "update"}
            chosen = {row["key"] for row in preview if row["addable"] and row["state"] in default}
        problems = [f"row {key}: not in the file as read" for key in sorted(chosen - keys)]
        problems += [
            f"row {row['key']} ({row['code'] or 'no number'}): {row['why']}"
            for row in preview
            if row["key"] in chosen and not row["addable"]
        ]
        if not chosen:
            problems.append("no row to add")
        if problems:
            raise HTTPException(
                422, {"message": "these rows cannot be added", "problems": problems}
            )
        added: list[dict[str, Any]] = []
        updates: dict[str, dict[str, Any]] = {}
        heading: str | None = None
        count = noted = 0
        for row in preview:
            if row["key"] not in chosen:
                continue
            if row["review_note"]:
                noted += 1
            if row["state"] == "update":
                updates[row["code"]] = row
                continue
            if headings and row["heading"] and row["heading"] != heading:
                added.append({"heading": row["heading"]})
            heading = row["heading"]
            item = {k: row[k] for k in ("code", "description", "unit", "qty", "rate")}
            item["review_note"] = row["review_note"]
            added.append({k: v for k, v in item.items() if v is not None})
            count += 1
        raw = estimate.model_dump(mode="json", exclude_none=True)
        for target in raw.get("agreement", []):
            row = updates.get(target.get("code"))
            if row is None:
                continue
            for key in ("qty", "rate"):  # a figure the file does not give is kept (noted)
                if row[key] is not None:
                    target[key] = row[key]
            if row["review_note"]:
                target["review_note"] = row["review_note"]
            else:
                target.pop("review_note", None)
        raw["agreement"] = raw.get("agreement", []) + added
        new = _valid_estimate(store, raw)
        store.save_estimate(eid, new)
        details = [f"{filename}: {count} item(s), {len(added) - count} heading(s)"]
        if updates:
            details.append(
                f"{len(updates)} item(s) updated from the file: {', '.join(sorted(updates))}"
            )
        if noted:
            details.append(f"{noted} item(s) with a review note on the file's figures")
        store.estimate_audit(eid, "agreement imported from a BOQ file", details)
        out["imported"] = {
            "items": count,
            "headings": len(added) - count,
            "updated": len(updates),
            "review_notes": noted,
        }
        out["estimate"] = estimate_view(eid)
        return out

    @app.post("/api/estimates/{eid}/agreement/seed", dependencies=[need("estimate.edit")])
    def seed_agreement(eid: str) -> dict[str, Any]:
        """Starts the agreement from the blocks: each BOQ item of the blocks' projects that
        neither the agreement nor the extra items has is added with its code, description and
        unit as the first block that has it gives them, and no quantity or rate (missing, never
        0, until a person enters the agreement's figures)."""
        store.estimate_meta(eid)
        estimate = _stored_estimate(store, eid)
        have = {row.code for row in estimate.agreement if row.code is not None}
        have |= {item.code for item in estimate.extra_items}
        found: dict[str, dict[str, Any]] = {}
        skipped: list[str] = []
        for block in estimate.blocks:
            try:
                model = store.model(block.project or "")
            except NotFound:
                skipped.append(f"block {block.id}: project not found")
                continue
            for item in model.get("boq_items") or []:
                code = item.get("code")
                code = str(code).strip() if code is not None else ""
                if not code or code in have:
                    continue
                description = " ".join(str(item.get("description") or "").split())
                unit = item.get("unit")
                if not description or unit not in {u.value for u in Unit}:
                    skipped.append(f"{code} in block {block.id}: no description or unit")
                    continue
                first = found.setdefault(code, {"description": description, "unit": unit})
                if first["unit"] != unit:
                    first["unit_differs"] = True
        added = []
        for code, item in found.items():
            if item.get("unit_differs"):
                skipped.append(f"{code}: the blocks measure it in different units")
                continue
            added.append({"code": code, "description": item["description"], "unit": item["unit"]})
        if added:
            raw = estimate.model_dump(mode="json", exclude_none=True)
            raw["agreement"] = raw.get("agreement", []) + added
            store.save_estimate(eid, _valid_estimate(store, raw))
            store.estimate_audit(
                eid,
                "agreement started from the blocks' BOQ items",
                [f"{len(added)} item(s) without quantity or rate", *skipped][:30],
            )
        return {
            "added": [row["code"] for row in added],
            "skipped": skipped,
            "estimate": estimate_view(eid),
        }

    @app.post("/api/estimates/{eid}/original/import", dependencies=[need("estimate.edit")])
    def import_original(
        eid: str,
        file: Annotated[UploadFile, File()],
        sheets: Annotated[list[str] | None, Form()] = None,
        rows: Annotated[list[str] | None, Form()] = None,
        apply: Annotated[bool, Form()] = False,
    ) -> dict[str, Any]:
        """Reads Original T.S. quantities, rates and amounts for agreement items (ignoring
        agreement, work-done or revised columns when present). Updates existing ``original``
        entries in place on apply."""
        store.estimate_meta(eid)
        estimate = _stored_estimate(store, eid)
        data = _read_upload(file)
        filename = file.filename or "original_ts.xlsx"
        try:
            found = read_boq(data, filename, sheets, mode="original")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        rules, rules_note = _estimate_amount_rules(store, estimate)
        preview = _original_preview(estimate, found, rules)
        out: dict[str, Any] = {
            **found.model_dump(mode="json", exclude={"rows", "notes"}),
            "rows": preview,
            "notes": found.notes + ([rules_note] if rules_note else []),
            "item_decimals": rules.item_decimals if rules else None,
        }
        if not apply:
            return out
        keys = {row["key"] for row in preview}
        chosen = set(rows) if rows else {row["key"] for row in preview if row["addable"]}
        problems = [f"row {key}: not in the file as read" for key in sorted(chosen - keys)]
        problems += [
            f"row {row['key']} ({row['code'] or 'no number'}): {row['why']}"
            for row in preview
            if row["key"] in chosen and not row["addable"]
        ]
        chosen_rows = [row for row in preview if row["key"] in chosen and row["addable"]]
        seen_codes: set[str] = set()
        for row in chosen_rows:
            if row["code"] in seen_codes:
                problems.append(f"item {row['code']}: chosen twice in the import")
            seen_codes.add(row["code"])
        if not chosen:
            problems.append("no row to import")
        if problems:
            raise HTTPException(
                422, {"message": "these rows cannot be imported", "problems": problems}
            )
        raw = estimate.model_dump(mode="json", exclude_none=True)
        by_code = {item["code"]: dict(item) for item in raw.get("original", [])}
        order = [item["code"] for item in raw.get("original", [])]
        count = updated = noted = 0
        for row in chosen_rows:
            code = row["code"]
            if code in by_code:
                updated += 1
                entry = by_code[code]
            else:
                count += 1
                entry = {"code": code}
                order.append(code)
            for key in ("qty", "rate"):
                if row[key] is not None:
                    entry[key] = row[key]
            if row["review_note"]:
                entry["remark"] = row["review_note"]
                noted += 1
            by_code[code] = entry
        raw["original"] = [by_code[code] for code in order]
        new = _valid_estimate(store, raw)
        store.save_estimate(eid, new)
        details = [f"{filename}: {count} added, {updated} updated"]
        if noted:
            details.append(f"{noted} item(s) with a note on the file's figures")
        store.estimate_audit(eid, "original T.S. imported from a BOQ file", details)
        out["imported"] = {"items": count, "updated": updated, "review_notes": noted}
        out["estimate"] = estimate_view(eid)
        return out

    @app.get("/api/estimates/{eid}/baselines", dependencies=[need("estimate.read")])
    def estimate_baselines(eid: str) -> list[dict[str, Any]]:
        return store.list_baselines("estimate", eid)

    @app.post(
        "/api/estimates/{eid}/baselines", status_code=201, dependencies=[need("estimate.baseline")]
    )
    def freeze_estimate(eid: str, body: NewBaseline, request: Request) -> dict[str, Any]:
        """Freezes every block's takeoff as it is now, each with its project's verified lines."""
        result = _run_estimate(store, eid)
        frozen = freeze(
            result,
            label=body.label.strip(),
            created_at=_now(),
            note=body.note,
            created_by=by(request),
        )
        entry = store.save_baseline("estimate", eid, frozen)
        store.estimate_audit(eid, "baseline frozen", _baseline_detail(entry))
        return entry

    @app.get("/api/estimates/{eid}/baselines/{bid}/changes", dependencies=[need("estimate.read")])
    def estimate_changes(eid: str, bid: str) -> dict[str, Any]:
        baseline = _stored_baseline(store, "estimate", eid, bid)
        changes = compare(baseline, _run_estimate(store, eid))
        return {"baseline": bid, **changes.model_dump(mode="json")}

    @app.get("/api/estimates/{eid}/audit", dependencies=[need("estimate.read")])
    def estimate_audit(
        eid: str, limit: Annotated[int, Query(ge=1, le=2000)] = 300
    ) -> list[dict[str, Any]]:
        return store.estimate_audit_log(eid, limit)

    # -- sign-in, sessions and users (M10e) -----------------------------------------------------

    @app.get("/api/auth/session", dependencies=[need(PUBLIC)])
    def session(request: Request) -> dict[str, Any]:
        """Whether sign-in is on and who is signed in: the app asks this first."""
        return _session_payload(user_of(request))

    @app.post("/api/auth/login", dependencies=[need(PUBLIC)])
    def sign_in(body: SignIn, request: Request, response: Response) -> dict[str, Any]:
        signin_on()
        login = body.login.strip().lower()
        address = request.client.host if request.client else ""
        wait = throttle.wait(login, address)
        if wait:
            minutes = math.ceil(wait / 60)
            raise HTTPException(429, f"Too many failed sign-ins: try again in {minutes} minute(s).")
        user = accounts.sign_in(login, body.password)
        if user is None:
            throttle.failed(login, address)
            tried = login if signin.LOGIN_RE.fullmatch(login) else None
            accounts.log("sign-in failed", tried, address=address)
            raise HTTPException(401, "The login or the password is wrong.")
        throttle.succeeded(login)
        # Always a new session: a token the browser had before is never carried on.
        accounts.end_session(request.cookies.get(COOKIE))
        set_session_cookie(request, response, accounts.start_session(user["login"]))
        accounts.log("signed in", user["login"], address=address)
        return _session_payload(signin.public(user))

    @app.post("/api/auth/logout", dependencies=[need(PUBLIC)])
    def sign_out(request: Request, response: Response) -> dict[str, Any]:
        if gate.required:
            login = accounts.end_session(request.cookies.get(COOKIE))
            if login is not None:
                accounts.log("signed out", login)
        response.delete_cookie(
            COOKIE, path="/", httponly=True, samesite="lax", secure=request.url.scheme == "https"
        )
        return _session_payload(None)

    @app.post("/api/auth/password", dependencies=[need("signed_in")])
    def change_password(body: NewPassword, request: Request, response: Response) -> dict:
        """A user's own new password; every other session of theirs is signed out."""
        signin_on()
        login = user_of(request)["login"]
        address = request.client.host if request.client else ""
        if throttle.wait(login, address):
            raise HTTPException(429, "Too many failed tries: try again later.")
        if accounts.check_password(login, body.current) is None:
            throttle.failed(login, address)
            raise HTTPException(400, "The current password is wrong.")
        try:
            accounts.update_user(login, by=login, password=body.new)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc
        set_session_cookie(request, response, accounts.start_session(login))
        return {"changed": True}

    @app.get("/api/users", dependencies=[need("users")])
    def users() -> dict[str, Any]:
        """Every account (no password hashes), with the projects and estimates it may open, and
        the estimates it may not open after all because a block's project is not given."""
        signin_on()
        projects = {m["id"]: m["name"] for m in store.list_projects()}
        estimates = {m["id"]: m["name"] for m in store.list_estimates()}
        project_access, estimate_access = accounts.access("projects"), accounts.access("estimates")
        out = []
        for user in accounts.users():
            login = user["login"]
            given = {pid for pid, logins in project_access.items() if login in logins}
            mine = sorted(eid for eid, logins in estimate_access.items() if login in logins)
            mine = [eid for eid in mine if eid in estimates]
            incomplete = []
            if user["role"] != "owner":
                for eid in mine:
                    blocks = _estimate_projects(store, eid)
                    if blocks is None or not set(blocks) <= given:
                        incomplete.append(eid)
            out.append(
                {
                    **user,
                    "projects": sorted(pid for pid in given if pid in projects),
                    "estimates": mine,
                    "incomplete": incomplete,
                }
            )
        return {
            "users": out,
            "projects": [{"id": k, "name": v} for k, v in projects.items()],
            "estimates": [{"id": k, "name": v} for k, v in estimates.items()],
        }

    @app.post("/api/users", status_code=201, dependencies=[need("users")])
    def add_user(body: NewUser, request: Request) -> dict[str, Any]:
        signin_on()
        try:
            return accounts.add_user(
                body.login, name=body.name, role=body.role, password=body.password, by=by(request)
            )
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.patch("/api/users/{login}", dependencies=[need("users")])
    def change_user(login: str, body: UserChange, request: Request) -> dict[str, Any]:
        signin_on()
        try:
            return accounts.update_user(login, by=by(request), **body.model_dump(exclude_none=True))
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/users/{login}/access", dependencies=[need("users")])
    def set_access(login: str, body: UserAccess, request: Request) -> dict[str, Any]:
        """The projects and estimates a user may open, exactly (an owner opens all)."""
        signin_on()
        if accounts.user(login) is None:
            raise NotFound(f"user {login}")
        known_projects = {m["id"] for m in store.list_projects()}
        known_estimates = {m["id"] for m in store.list_estimates()}
        unknown = [f"project {pid} not found" for pid in body.projects if pid not in known_projects]
        unknown += [
            f"estimate {eid} not found" for eid in body.estimates if eid not in known_estimates
        ]
        if unknown:
            raise HTTPException(422, {"message": "access not changed", "problems": unknown})
        accounts.set_access(login, "projects", body.projects, by=by(request))
        accounts.set_access(login, "estimates", body.estimates, by=by(request))
        return users()

    @app.get("/api/users/activity", dependencies=[need("users")])
    def users_activity(
        limit: Annotated[int, Query(ge=1, le=2000)] = 300,
    ) -> list[dict[str, Any]]:
        """Sign-ins, failed sign-ins and changes to users and access, newest first."""
        signin_on()
        return accounts.audit_log(limit)

    class _NoCacheStaticFiles(StaticFiles):
        async def get_response(self, path: str, scope: Scope) -> Response:
            response = await super().get_response(path, scope)
            response.headers.setdefault("Cache-Control", "no-cache")
            return response

    app.mount("/", _NoCacheStaticFiles(directory=STATIC, html=True), name="static")
    return app


# -- helpers -----------------------------------------------------------------------------------


def _is_dxf(filename: str, data: bytes) -> bool:
    if filename.lower().endswith(".dxf"):
        return True
    head = data[:400]
    return head.startswith(b"AutoCAD Binary DXF") or (
        b"SECTION" in head and (b"HEADER" in head or b"ENTITIES" in head)
    )


def _upload_dxf(store: Store, pid: str, filename: str, data: bytes) -> dict[str, Any]:
    try:
        pdf, info = convert_dxf(data)
    except DxfError as exc:
        raise HTTPException(400, str(exc)) from exc
    did = store.add_drawing(
        pid,
        filename,
        pdf,
        source=data,
        format="dxf",
        known_ratio=info.ratio if info.exact else None,
        dxf=info.model_dump(),
    )
    try:
        first = read_drawing(store, pid, did, 0)
    except (ValueError, RuntimeError) as exc:
        store.delete_drawing(pid, did)
        raise HTTPException(400, f"could not read the converted DXF: {exc}") from exc
    store.audit(pid, "drawing uploaded", f"{filename} (DXF, drawn at 1:{info.ratio:g})")
    return {**first, "added": [first["entry"]], "failed": []}


def _upload_dwg(store: Store, pid: str, filename: str, data: bytes) -> dict[str, Any]:
    try:
        pdf, dxf_bytes, info, conv_name = dwg_to_pdf(data, filename)
    except (DwgError, DxfError) as exc:
        raise HTTPException(400, str(exc)) from exc
    did = store.add_drawing(
        pid,
        filename,
        pdf,
        source=dxf_bytes,
        format="dwg",
        converter=conv_name,
        known_ratio=info.ratio if info.exact else None,
        dxf=info.model_dump(),
    )
    try:
        first = read_drawing(store, pid, did, 0)
    except (ValueError, RuntimeError) as exc:
        store.delete_drawing(pid, did)
        raise HTTPException(400, f"could not read the converted DWG: {exc}") from exc
    store.audit(pid, "drawing uploaded", f"{filename} (DWG via {conv_name}, 1:{info.ratio:g})")
    return {**first, "added": [first["entry"]], "failed": []}


def _upload_raster(store: Store, pid: str, filename: str, data: bytes) -> dict[str, Any]:
    try:
        pdf, img_fmt = image_to_pdf(data, filename)
    except RasterError as exc:
        raise HTTPException(400, str(exc)) from exc
    did = store.add_drawing(
        pid,
        filename,
        pdf,
        format="raster",
        image_format=img_fmt,
    )
    try:
        first = read_drawing(store, pid, did, 0)
    except (ValueError, RuntimeError) as exc:
        store.delete_drawing(pid, did)
        raise HTTPException(400, f"could not read the image: {exc}") from exc
    store.audit(pid, "drawing uploaded", f"{filename} (raster {img_fmt.upper()}, assisted mode)")
    return {**first, "added": [first["entry"]], "failed": []}


#: What a copy of a drawing keeps: how to read the file, not what was drawn on it.
_COPIED_FIELDS = (
    "page",
    "pages",
    "format",
    "converter",
    "image_format",
    "known_ratio",
    "dxf",
    "profile",
    "scale",
    # Schedules are read from the whole page: the rows transcribed on it hold for a copy too.
    "ai_rows",
)
#: The smallest plan region (page points a side, about 7 mm).
MIN_REGION_PT = 20.0


def _region(values: list[float], store: Store, pid: str, did: str) -> list[float]:
    """A region checked against the page: four numbers, inside the page (cut to it), and not
    too small to hold a plan."""
    if len(values) != 4:
        raise HTTPException(400, "a plan region is four numbers: x0, y0, x1, y1 (page points)")
    try:
        page = store.extraction(pid, did)
        width, height = page.width_pt, page.height_pt
    except NotFound:
        width = height = float("inf")
    x0, y0, x1, y1 = values
    x0, x1 = sorted((max(0.0, min(x0, width)), max(0.0, min(x1, width))))
    y0, y1 = sorted((max(0.0, min(y0, height)), max(0.0, min(y1, height))))
    if x1 - x0 < MIN_REGION_PT or y1 - y0 < MIN_REGION_PT:
        raise HTTPException(
            400, f"the plan region must be at least {MIN_REGION_PT:g} points a side on the page"
        )
    return [round(v, 2) for v in (x0, y0, x1, y1)]


def _page_list(spec: str) -> list[int]:
    pages: list[int] = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError(f"pages: '{part}' is not a page number or range")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if a < 1 or b < a or b - a > MAX_PAGES_PER_UPLOAD:
            raise ValueError(f"pages: '{part}' is not a valid range")
        pages += [p for p in range(a, b + 1) if p not in pages]
    if not pages:
        raise ValueError("pages: give a page number, a list such as 1,3-5, or all")
    return pages


def _scale_choice(choice: ScaleChoice) -> dict[str, Any] | None:
    """The scale choice as stored on the drawing entry; None for auto."""
    if choice.source == "auto":
        return None
    if choice.source == "dimensions":
        return {"source": "dimensions"}
    if choice.source == "ratio":
        if choice.ratio is None:
            raise HTTPException(400, "give the scale, e.g. 100 for 1:100")
        try:
            return {"source": "ratio", "ratio": check_ratio(choice.ratio)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if choice.paper_pt is None or choice.real_mm is None:
        raise HTTPException(400, "give the distance between the two points and the known length")
    try:
        ratio = ratio_from_points(choice.paper_pt, choice.real_mm)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "source": "points",
        "ratio": ratio,
        "real_mm": choice.real_mm,
        "paper_mm": round(choice.paper_pt * PT_TO_PAPER_MM, 3),
    }


def _describe(choice: dict[str, Any] | None) -> str:
    if choice is None:
        return "automatic (DXF units, else the dimension text)"
    if choice["source"] == "dimensions":
        return "from the dimension text"
    if choice["source"] == "ratio":
        return f"1:{choice['ratio']:g} typed by hand"
    return (
        f"1:{choice['ratio']:.5g} from two points {choice['paper_mm']:g} mm apart on paper, "
        f"{choice['real_mm']:g} mm in the building"
    )


def _run(store: Store, pid: str) -> TakeoffResult:
    measured = take_off(store, pid)
    if measured.result is None:
        raise HTTPException(422, {"message": measured.message, "problems": measured.problems})
    return measured.result


def _where(store: Store, pid: str) -> dict[str, str]:
    """Model entity id -> the drawing file and page it was read from, for the Trace sheet."""
    names = {d["id"]: d.get("filename", d["id"]) for d in store.meta(pid)["drawings"]}
    return {
        entity: f"{names.get(at['drawing'], at['drawing'])} p.{int(at.get('page', 0)) + 1}"
        for entity, at in store.evidence(pid).items()
        if isinstance(at, dict) and at.get("drawing")
    }


def _preset(store: Store, pid: str) -> str:
    """The rule-set preset the model names. A model file may come from someone else: never
    let it name a file on this machine."""
    name = store.model(pid).get("ruleset") or "india_pwd_default"
    if name not in list_presets():
        raise HTTPException(
            422,
            {
                "message": f"rule set '{name}' is not a packaged preset",
                "problems": [f"ruleset: choose one of {', '.join(list_presets())}"],
            },
        )
    return str(name)


def _packaged_profile(name: str | None) -> TemplateProfile:
    """Packs only a packaged profile by id (never lets an HTTP request read a path on disk)."""
    if name is None:
        return load_profile(None)
    available = list_profiles()
    if name not in available:
        raise HTTPException(
            400, f"unknown template profile '{name}' (available: {', '.join(available)})"
        )
    return load_profile(name)


# -- estimates -----------------------------------------------------------------------------------

_NOT_A_PROJECT = (
    "in the app a block is one of its projects (project: id); a building model file "
    "(model: path) is read only by the command line"
)


def _opener(gate: Gate, request: Request) -> Callable[[str], bool]:
    """Whether the signed-in user may open a project (always, with sign-in off)."""
    user = user_of(request)
    return lambda pid: gate.can_open_project(user, pid)


def _estimate_projects(store: Store, eid: str) -> list[str] | None:
    """The projects an estimate's blocks name, read from its file without validating it (for
    who may open it); None when the file cannot be read."""
    try:
        raw = yaml.safe_load(store.estimate_bytes(eid))
    except yaml.YAMLError:
        return None
    blocks = raw.get("blocks") if isinstance(raw, dict) else None
    if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        return None
    return [str(b["project"]) for b in blocks if b.get("project") is not None]


def _valid_estimate(
    store: Store, raw: dict[str, Any], can_open: Callable[[str], bool] = lambda _: True
) -> Estimate:
    """The estimate checked strictly (``Estimate``), with every block one of this app's
    projects: a path to a model file on this machine is never followed here. A project the
    signed-in user may not open (``can_open``) is reported as one that does not exist."""
    try:
        estimate = Estimate.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(
            422, {"message": "the estimate is not valid", "problems": describe_errors(exc, raw)}
        ) from exc
    problems = []
    for block in estimate.blocks:
        if block.project is None:
            problems.append(f"block {block.id}: {_NOT_A_PROJECT}")
            continue
        try:
            if not can_open(block.project):
                raise NotFound(block.project)
            store.meta(block.project)
        except NotFound:
            problems.append(f"block {block.id}: project {block.project} not found")
    if problems:
        raise HTTPException(422, {"message": "the estimate is not valid", "problems": problems})
    return estimate


def _stored_estimate(store: Store, eid: str, data: bytes | None = None) -> Estimate:
    """The stored estimate (``data``: its file's bytes, if already read). A file broken by hand
    is a 422 that says what is wrong with it."""
    data = store.estimate_bytes(eid) if data is None else data
    try:
        raw = yaml.safe_load(data)
        return Estimate.model_validate(raw)
    except yaml.YAMLError as exc:
        problems = [f"not valid YAML: {exc}"]
    except ValidationError as exc:
        problems = describe_errors(exc, raw if isinstance(raw, dict) else {})
    raise HTTPException(
        422, {"message": f"the stored estimate {eid} is not valid", "problems": problems}
    )


def _block_state(store: Store, block_id: str, pid: str | None) -> dict[str, Any]:
    """What stands between one block and a takeoff, without measuring it: its project
    missing, its model not complete, its rule set not a packaged preset."""
    found: dict[str, Any] = {
        "id": block_id,
        "project": pid,
        "project_name": None,
        "missing": False,
        "problems": [],
        "ruleset": None,
    }
    if pid is None:
        found["problems"] = [_NOT_A_PROJECT]
        return found
    try:
        meta = store.meta(pid)
    except NotFound:
        found["missing"] = True
        found["problems"] = [f"project {pid} not found: it was deleted or moved"]
        return found
    found["project_name"] = meta["name"]
    _, found["problems"] = validate_model_data(store.model(pid))
    try:
        rules, _ = store.ruleset(pid, _preset(store, pid))
    except HTTPException as exc:
        found["problems"] += exc.detail["problems"]
    else:
        found["ruleset"] = {"ref": rules.ref, "status": rules.status}
    return found


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _stored_baseline(store: Store, owner: str, oid: str, bid: str) -> Baseline:
    """A stored baseline of this project (or estimate); a 422 when the file no longer reads
    as one (edited by hand) or is another kind's."""
    try:
        baseline = store.baseline(owner, oid, bid)
    except ValueError as exc:
        raise HTTPException(422, {"message": str(exc), "problems": [str(exc)]}) from exc
    if baseline.kind != owner:
        frozen_from = "an estimate" if baseline.kind == "estimate" else "a project"
        message = f"baseline {bid} was frozen from {frozen_from}, not this {owner}"
        raise HTTPException(422, {"message": message, "problems": [message]})
    return baseline


def _baseline_detail(entry: dict[str, Any]) -> str:
    return (
        f"{entry['label']}: {entry['items']} item(s), {entry['lines']} line(s), "
        f"{entry['verified']} verified"
    )


def _estimate_amount_rules(
    store: Store, estimate: Estimate
) -> tuple[AmountRules | None, str | None]:
    """The amount rules of the estimate's blocks (their projects' rule sets), to check an
    imported amount as the engine will price it; None, with a note saying why, when they cannot
    be read or the blocks have none or differ."""
    rule_sets = []
    for block in estimate.blocks:
        try:
            rules, _ = store.ruleset(block.project or "", _preset(store, block.project or ""))
        except (NotFound, HTTPException):
            return None, (
                f"The file's amounts were not checked: the rule set of block {block.id} cannot "
                "be read."
            )
        rule_sets.append((block.id, rules))
    issues: list[Issue] = []
    rules, _ = amount_rules_of(rule_sets, issues)
    if rules is None:
        return None, f"The file's amounts were not checked: {issues[0].message}"
    return rules, None


def _agreement_preview(
    estimate: Estimate, found: BoqImport, rules: AmountRules | None, *, update: bool = False
) -> list[dict[str, Any]]:
    """Each BOQ row read, as it would be added to the agreement (or, with ``update``, update the
    agreement's item of its number): whether it can be, why not, the engine's amount for its
    quantity and rate, and its review note."""
    agreement = {row.code: row for row in estimate.agreement if row.code is not None}
    extra = {item.code for item in estimate.extra_items}
    out = []
    for row in found.rows:
        state, why = "new", None
        current = agreement.get(row.code) if row.code else None
        negative = [
            f"the file's {name} {value} is negative: an agreement {name} is 0 or more"
            for name, value in (("quantity", row.qty), ("rate", row.rate))
            if value is not None and value < 0
        ]
        if not row.code:
            state, why = "no_code", "no item number: add the item by hand"
        elif row.unit is None:
            state, why = "unit_unknown", f"unit '{row.unit_text}' is not one the estimate knows"
        elif negative:
            state, why = "negative", "; ".join(negative)
        elif current is not None and not update:
            state, why = "in_agreement", "already in the agreement"
        elif current is not None and current.unit is not None and current.unit != row.unit:
            state = "unit_differs"
            why = f"unit {row.unit} in the file, {current.unit.value} in the agreement: not updated"
        elif current is not None and row.clash:
            state, why = "clash", "the file gives this number twice: update the item by hand"
        elif current is not None:
            state = "update"
        elif row.code in extra:
            state, why = "extra_item", "an extra item of the estimate"
        elif row.clash:
            state = "clash"  # can be added, but not with the other row of this number
        computed = None
        if rules is not None and row.qty is not None and row.rate is not None:
            computed = imported_amount(row.qty, row.rate, rules)
        kept = []
        if state == "update":
            assert current is not None
            kept = [
                f"the file gives no {name}: the agreement's {value} is kept"
                for name, value, new in (
                    ("quantity", current.qty, row.qty),
                    ("rate", current.rate, row.rate),
                )
                if new is None and value is not None
            ]
        out.append(
            {
                "key": f"{row.sheet}!{row.row}" if row.sheet else str(row.row),
                **row.model_dump(mode="json"),
                "state": state,
                "addable": why is None,
                "why": why,
                "current_qty": _text(current.qty) if current is not None else None,
                "current_rate": _text(current.rate) if current is not None else None,
                "computed_amount": None if computed is None else str(computed),
                "amount_differs": computed is not None
                and row.amount is not None
                and computed != row.amount,
                "review_note": _import_note(row, computed, rules, kept),
            }
        )
    return out


def _original_preview(
    estimate: Estimate, found: BoqImport, rules: AmountRules | None
) -> list[dict[str, Any]]:
    agreement = {row.code: row for row in estimate.agreement if row.code is not None}
    existing = {o.code: o for o in estimate.original}
    out = []
    for row in found.rows:
        state, why = "new", None
        current = existing.get(row.code) if row.code else None
        negative = [
            f"the file's {name} {value} is negative: Original T.S. {name} must be 0 or more"
            for name, value in (("quantity", row.qty), ("rate", row.rate))
            if value is not None and value < 0
        ]
        agr = agreement.get(row.code) if row.code else None
        if not row.code:
            state, why = "no_code", "no item number"
        elif negative:
            state, why = "negative", "; ".join(negative)
        elif agr is None:
            state, why = "not_in_agreement", "not in the agreement"
        elif row.unit is not None and agr.unit is not None and row.unit != agr.unit:
            state, why = (
                "unit_differs",
                f"unit {row.unit} in the file, {agr.unit.value} in the agreement",
            )
        elif current is not None:
            state = "update"
        elif row.clash:
            state = "clash"
        computed = None
        if rules is not None and row.qty is not None and row.rate is not None:
            computed = imported_amount(row.qty, row.rate, rules)
        kept = []
        if current is not None:
            kept = [
                f"the file gives no {name}: existing {value} is kept"
                for name, value, new in (
                    ("quantity", current.qty, row.qty),
                    ("rate", current.rate, row.rate),
                )
                if new is None and value is not None
            ]
        out.append(
            {
                "key": f"{row.sheet}!{row.row}" if row.sheet else str(row.row),
                **row.model_dump(mode="json"),
                "state": state,
                "addable": why is None,
                "why": why,
                "current_qty": _text(current.qty) if current is not None else None,
                "current_rate": _text(current.rate) if current is not None else None,
                "computed_amount": None if computed is None else str(computed),
                "amount_differs": computed is not None
                and row.amount is not None
                and computed != row.amount,
                "review_note": _import_note(row, computed, rules, kept),
            }
        )
    return out


def _text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _import_note(
    row: BoqRow,
    computed: Decimal | None,
    rules: AmountRules | None,
    kept: tuple[str, ...] | list[str] = (),
) -> str | None:
    """What a person should check in an imported row's figures; None when nothing."""
    parts = list(kept)
    differs = computed is not None and row.amount is not None and computed != row.amount
    if rules is not None and differs:
        parts.append(
            f"the file's amount {row.amount} is not ROUND({row.qty} x {row.rate}, "
            f"{rules.item_decimals}) = {computed}, as the estimate prices it: check the quantity "
            "and the rate"
        )
    for key, name in (("qty", "quantity"), ("rate", "rate"), ("amount", "amount")):
        text = getattr(row, f"{key}_text")
        if text:
            parts.append(f"the file's {name} '{text}' is not a number")
    if row.amount is not None and (row.qty is None or row.rate is None):
        parts.append(f"the file's amount {row.amount} could not be checked")
    if not parts:
        return None
    where = f"sheet {row.sheet}, row {row.row}" if row.sheet else f"row {row.row}"
    return f"Imported from {where}: {'; '.join(parts)}."


def _describe_block(block: Any) -> str:
    return f"block {block.id} ({block.name}): project {block.project}"


def _estimate_changes(old: Estimate | None, new: Estimate) -> list[str]:
    """What changed in an estimate, for its audit log."""
    if old is None:
        return ["the stored estimate was not valid: replaced"]
    was, now = old.info.model_dump(), new.info.model_dump()
    out = [f"{key.replace('_', ' ')} changed" for key in now if was.get(key) != now[key]]
    before = {b.project: b for b in old.blocks}
    after = {b.project: b for b in new.blocks}
    for pid, block in after.items():
        earlier = before.get(pid)
        if earlier is None:
            out.append(f"{_describe_block(block)} added")
            continue
        if earlier.id != block.id:
            out.append(f"block {earlier.id} renamed {block.id}")
        if earlier.name != block.name:
            out.append(f"block {block.id}: name changed to {block.name}")
    out += [f"{_describe_block(b)} removed" for pid, b in before.items() if pid not in after]
    kept_before = [b.project for b in old.blocks if b.project in after]
    kept_after = [b.project for b in new.blocks if b.project in before]
    if kept_before != kept_after:
        out.append("blocks reordered")
    for name, was_part, now_part in (
        ("agreement", old.agreement, new.agreement),
        ("extra items", old.extra_items, new.extra_items),
        ("charges", old.charges, new.charges),
        ("original T.S.", old.original, new.original),
        ("progress", old.progress, new.progress),
        ("adjustments", old.adjustments, new.adjustments),
        ("materials", old.materials, new.materials),
        ("materials consumption", old.consumption, new.consumption),
    ):
        if was_part != now_part:
            out.append(f"{name} changed")
    return out


def _run_estimate(store: Store, eid: str) -> EstimateResult:
    """Each block measured from its project (``_run``) with the project's stored human review
    applied to it, then the blocks combined by the engine. A block that cannot be measured yet
    (its project missing, its model not complete, its rule set not a packaged preset) stops
    the estimate: a 422 naming each such block and its problems."""
    data = store.estimate_bytes(eid)
    estimate = _stored_estimate(store, eid, data)
    blocks: list[BlockResult] = []
    failed: dict[str, dict[str, Any]] = {}
    for block in estimate.blocks:
        if block.project is None:
            failed[block.id] = {
                "project": None,
                "message": "not a project",
                "problems": [_NOT_A_PROJECT],
            }
            continue
        try:
            result = _run(store, block.project)
        except NotFound:
            failed[block.id] = {
                "project": block.project,
                "message": "project not found",
                "problems": [
                    f"project {block.project} not found: it was deleted or moved; remove the "
                    "block from the estimate"
                ],
            }
            continue
        except HTTPException as exc:
            if exc.status_code != 422 or not isinstance(exc.detail, dict):
                raise
            failed[block.id] = {"project": block.project, **exc.detail}
            continue
        blocks.append(BlockResult(id=block.id, name=block.name, result=result))
    if failed:
        raise HTTPException(
            422,
            {
                "message": f"block(s) {', '.join(failed)} cannot be measured yet",
                "problems": [
                    f"{block_id}: {problem}"
                    for block_id, why in failed.items()
                    for problem in why["problems"]
                ],
                "blocks": failed,
            },
        )
    reviews = {block.id: store.review(block.project or "") for block in estimate.blocks}
    reviewed = apply_block_reviews(blocks, reviews)
    return combine_blocks(estimate, reviewed, input_sha256=hashlib.sha256(data).hexdigest())


def _estimate_result_view(result: EstimateResult) -> dict[str, Any]:
    """The estimate as the engine computed it, for the Abstract tab: each item's block totals,
    total and status, each block's takeoff in counts, every issue with its block, and a priced
    estimate's amounts. Lines are counted by status here for display; no quantity or amount is
    computed."""
    blocks = []
    for block in result.blocks:
        lines = list(block.result.all_lines())
        statuses = [line.status for line in lines]
        rules = block.result.ruleset
        blocks.append(
            {
                "id": block.id,
                "name": block.name,
                "project": result.estimate.block(block.id).project,
                "building": block.result.model.project.building,
                "ruleset": {"ref": rules.ref, "status": rules.status, "based_on": rules.based_on},
                "items": len(block.result.items),
                "lines": len(lines),
                "verified": statuses.count(Status.VERIFIED),
                "needs_review": statuses.count(Status.NEEDS_REVIEW),
                "missing_info": statuses.count(Status.MISSING_INFO)
                + statuses.count(Status.UNSUPPORTED),
                "verifications_lapsed": block.verifications_lapsed,
            }
        )
    statuses = {
        block.id: {item.item.code: item.status.value for item in block.result.items}
        for block in result.blocks
    }
    return {
        "engine_version": result.engine_version,
        "name_of_work": result.estimate.info.name_of_work,
        "rules_confirmed": result.rules_confirmed,
        "blocks": blocks,
        "items": [
            {
                **item.model_dump(mode="json"),
                "block_status": {
                    block_id: found[item.code]
                    for block_id, found in statuses.items()
                    if item.code in found
                },
            }
            for item in result.items
        ],
        "issues": [
            {"block": block_id, **issue.model_dump(mode="json")}
            for block_id, issue in result.all_issues()
        ],
        # A priced estimate's amounts, as the engine worked them out (None: not priced).
        "amounts": None if result.amounts is None else result.amounts.model_dump(mode="json"),
        # Progress and comparative deviation statement (None until original/progress/adjustments).
        "deviation": None if result.deviation is None else result.deviation.model_dump(mode="json"),
        # Materials consumption statement (None until materials/consumption coefficients are set).
        "consumption": None
        if result.consumption is None
        else result.consumption.model_dump(mode="json"),
    }


def _summary(
    result: TakeoffResult, lapsed: int = 0, review: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The takeoff for the app; ``review``: the project's verifications, to say who verified a
    line (when it was verified with sign-in)."""
    dumped = result.model_dump(mode="json")
    verified = (review or {}).get("verified", {})
    return {
        "engine_version": result.engine_version,
        "ruleset": {
            "ref": result.ruleset.ref,
            "status": result.ruleset.status,
            "based_on": result.ruleset.based_on,
        },
        "items": [
            {
                "code": item["item"]["code"],
                "description": item["item"]["description"],
                "unit": item["item"]["unit"],
                "calculator": item["item"]["calculator"],
                "total": item["total"],
                "level_totals": item["level_totals"],
                "status": item["status"],
                "lines": [
                    _line_view(line, fingerprint(original), verified)
                    for line, original in zip(item["lines"], source.lines, strict=True)
                ],
            }
            for item, source in zip(dumped["items"], result.items, strict=True)
        ],
        "issues": dumped["issues"],
        "opening_schedule": dumped["opening_schedule"],
        "room_schedule": dumped["room_schedule"],
        "bbs": dumped["bbs"],
        "steel": dumped["steel"],
        "verifications_lapsed": lapsed,
    }


#: The issues the bar bending schedule and the steel abstract raise (takeoff/checks.py).
_BBS_ISSUE_PREFIXES = ("BAR_", "MAT_", "STEEL_", "BBS_")


def _line_view(line: dict[str, Any], mark: str, verified: dict[str, Any]) -> dict[str, Any]:
    view = {**line, "fingerprint": mark}
    by = verified.get(mark, {}).get("by") if line["status"] == Status.VERIFIED.value else None
    if by is not None:
        view["verified_by"] = by
    return view


def _bbs_summary(result: TakeoffResult) -> dict[str, Any]:
    """The bar bending schedule as the engine computed it, for the Reinforcement tab: its
    lines and totals, the steel abstract and the issues about bars. Nothing is computed here."""
    dumped = result.model_dump(mode="json", include={"bbs", "steel", "issues"})
    return {
        "bbs": dumped["bbs"],
        "steel": dumped["steel"],
        "issues": [i for i in dumped["issues"] if i["code"].startswith(_BBS_ISSUE_PREFIXES)],
    }


def _download(data: bytes, media_type: str, filename: str) -> Response:
    """Bytes to be saved as ``filename`` (the Content-Disposition Starlette sends for a file)."""
    quoted = quote(filename)
    if quoted != filename:
        disposition = f"attachment; filename*=utf-8''{quoted}"
    else:
        disposition = f'attachment; filename="{filename}"'
    return Response(data, media_type=media_type, headers={"content-disposition": disposition})


def _workbook_bytes(writer: Any, result: Any, filename: str, **options: Any) -> bytes:
    """A workbook written by ``writer`` (``write_workbook``, ``write_estimate_workbook``),
    as bytes. XlsxWriter writes to a file; the file is a temporary one, closed when written."""
    with tempfile.TemporaryDirectory(prefix="buildmetric-") as folder:
        path = writer(result, Path(folder) / filename, **options)
        return Path(path).read_bytes()


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:60] or "project"
