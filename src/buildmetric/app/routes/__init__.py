"""The app's routes, one module an area, each with a ``register(app, ctx)``.

``register`` puts an area's routes straight onto the app: ``FastAPI.include_router`` would nest them
in a router of their own, and ``app.routes`` (which ``tests/test_auth.py`` reads to check that
every route declares ``need(action)``) would no longer list them. ``context.py`` holds what the
areas share of one app, ``common.py`` the helpers several of them use.
"""

from fastapi import FastAPI

from buildmetric.app.routes import (
    agreement,
    ai,
    assistant,
    auth,
    check,
    copilot,
    drawings,
    elevations,
    estimate_ai,
    estimates,
    levels,
    memory,
    projects,
    revisions,
    samples,
    settings,
    system,
    takeoff,
)
from buildmetric.app.routes.context import Context

#: Every area, in the order its routes are registered. A path that two areas could both answer
#: would go to the first of them; none is shared today.
AREAS = (
    system,
    projects,
    levels,
    samples,
    drawings,
    revisions,
    elevations,
    takeoff,
    settings,
    ai,
    assistant,
    check,
    copilot,
    memory,
    estimate_ai,
    estimates,
    agreement,
    auth,
)


def register(app: FastAPI, ctx: Context) -> None:
    for area in AREAS:
        area.register(app, ctx)
