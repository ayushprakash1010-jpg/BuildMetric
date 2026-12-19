"""The sample project and the sample estimate (synthetic), each a new copy of its own."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request

from buildmetric.app.auth import need
from buildmetric.app.routes.context import Context
from buildmetric.app.routes.estimates import estimate_payload
from buildmetric.app.samples import create_sample_estimate, create_sample_project


def register(app: FastAPI, ctx: Context) -> None:
    """New copies of the samples."""
    store = ctx.store

    @app.post("/api/samples/project", status_code=201, dependencies=[need("project.create")])
    def sample_project(request: Request) -> dict[str, Any]:
        """A new copy of the sample project (synthetic): its plan read and applied, heights,
        finishes and BOQ items filled in. Nothing is verified and no rule set confirmed."""
        meta = create_sample_project(store)
        ctx.give(request, "projects", meta["id"])
        return meta

    @app.post("/api/samples/estimate", status_code=201, dependencies=[need("estimate.create")])
    def sample_estimate(request: Request) -> dict[str, Any]:
        """A new copy of the sample estimate (synthetic, priced): a new project for each of its
        blocks, given to the person who asked, as the estimate is."""
        meta, projects = create_sample_estimate(store)
        for pid in projects:
            ctx.give(request, "projects", pid)
        ctx.give(request, "estimates", meta["id"])
        return {**estimate_payload(store, meta["id"]), "projects": projects}
