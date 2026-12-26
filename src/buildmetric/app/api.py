"""Local web app: projects, drawings, model editing, review, takeoff and Excel export, and
estimates of several blocks (each block one of the app's projects).

Runs on the user's own machine (``buildmetric serve``). Sign-in, roles and who may open what
(``auth.py``) are off unless asked for (``--auth``). Nothing leaves the machine but what the
optional AI helper sends, for a project whose owner allowed it there (``ai/gateway.py``) and when
a person asks; it only proposes (``prepare.py``, ``jobs.py``). All quantities come
from the takeoff engine; the app only moves data between the store, the drawing reader, the
AI helper and the engine.

This module puts the app together: its options, the middleware, the errors every route answers
alike, and the static files. The routes are in ``routes/``, one module an area.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from buildmetric import __version__
from buildmetric.app import auth as signin
from buildmetric.app import routes
from buildmetric.app.auth import Accounts, Gate, Guard, Throttle
from buildmetric.app.routes.common import estimate_projects
from buildmetric.app.routes.context import Context
from buildmetric.app.routes.settings import HOSTED_SETTINGS
from buildmetric.app.store import NotFound, Store
from buildmetric.inputs import plain_message
from buildmetric.model.migrations import SchemaVersionError

__all__ = [
    "DEFAULT_MAX_UPLOAD_MB",
    "HOSTED_SETTINGS",
    "MAX_UPLOAD_BYTES",
    "BodyLimitMiddleware",
    "SecurityAndLogMiddleware",
    "create_app",
    "runtime_options",
    "source_url_option",
]

STATIC = Path(__file__).parent / "static"
DEFAULT_MAX_UPLOAD_MB = 200
MAX_UPLOAD_BYTES = DEFAULT_MAX_UPLOAD_MB * 1024 * 1024
#: Multipart boundary/form overhead allowed past the raw file limit before pre-parse refusal.
_MULTIPART_HEADROOM_BYTES = 64 * 1024
ENV_MAX_UPLOAD_MB = "BUILDMETRIC_MAX_UPLOAD_MB"
ENV_DEMO_BANNER = "BUILDMETRIC_DEMO_BANNER"
ENV_AI = "BUILDMETRIC_AI"
ENV_SOURCE_URL = "BUILDMETRIC_SOURCE_URL"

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
        accounts, required=auth, estimate_projects=lambda eid: estimate_projects(store, eid)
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

    @app.exception_handler(NotFound)
    def _not_found(_: Request, exc: NotFound) -> JSONResponse:
        return JSONResponse({"detail": f"not found: {exc}"}, status_code=404)

    @app.exception_handler(SchemaVersionError)
    def _unsupported_schema(_: Request, exc: SchemaVersionError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Without the input echoed back: a NaN in it cannot be written as JSON.
        detail = [
            {"loc": e["loc"], "msg": plain_message(e), "type": e["type"]} for e in exc.errors()
        ]
        return JSONResponse({"detail": detail}, status_code=422)

    ctx = Context(
        state=app.state,
        data_dir=data_dir,
        store=store,
        accounts=accounts,
        gate=gate,
        throttle=throttle,
        upload_mb=upload_mb,
        ai_on=ai_on,
        on_hosted=on_hosted,
        banner=banner,
        source_url=src_url,
    )
    app.state.ai_runs = ctx.runs
    routes.register(app, ctx)

    class _NoCacheStaticFiles(StaticFiles):
        async def get_response(self, path: str, scope: Scope) -> Response:
            response = await super().get_response(path, scope)
            response.headers.setdefault("Cache-Control", "no-cache")
            return response

    app.mount("/", _NoCacheStaticFiles(directory=STATIC, html=True), name="static")
    return app
