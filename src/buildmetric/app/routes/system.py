"""The app itself: whether it is up, what it is and the licences it ships, and the packaged rule
sets and workbook templates."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from buildmetric import __version__, licences
from buildmetric.app.auth import PUBLIC, need
from buildmetric.app.routes.context import Context
from buildmetric.app.store import NotFound
from buildmetric.drawing.layers import ROLES
from buildmetric.excel import list_profiles, load_profile
from buildmetric.rules import list_presets


def register(app: FastAPI, ctx: Context) -> None:
    """Health, the app's information, the About page and the template profiles."""
    store, upload_mb, ai_on, src_url = ctx.store, ctx.upload_mb, ctx.ai_on, ctx.source_url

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
            # Where the projects are: in the data folder of the computer that runs BuildMetric, or
            # on hosted stores.
            "kept": "hosted" if ctx.on_hosted else "here",
            "ai_enabled": ai_on,
            "ai_tier": ctx.tier(),  # the owner's statement of the key's plan, as Settings shows it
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
