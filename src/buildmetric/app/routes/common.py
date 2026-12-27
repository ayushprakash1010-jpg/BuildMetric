"""What several areas' routes use: measuring a project, its rule set and template, baselines,
who may open a project, and sending a file."""

from __future__ import annotations

import re
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

import yaml
from fastapi import HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from buildmetric import yamlio
from buildmetric.app.auth import Gate, user_of
from buildmetric.app.measure import take_off
from buildmetric.app.store import Store
from buildmetric.excel import TemplateProfile, list_profiles, load_profile
from buildmetric.inputs import validate_model_data
from buildmetric.model.changes import Baseline
from buildmetric.model.results import TakeoffResult
from buildmetric.rules import list_presets

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

#: A number a client sends that must be one (no NaN, no infinity): page points.
Finite = Annotated[float, Field(allow_inf_nan=False)]


class NewBaseline(BaseModel):
    """A baseline to freeze: what it is (the drawings of the tender, a revision...)."""

    model_config = {"extra": "forbid"}
    label: str = Field(min_length=1, max_length=120, pattern=r"\S")
    note: str | None = Field(None, max_length=500)


def stored_model(store: Store, pid: str) -> dict[str, Any]:
    """The model as it is stored now, its version, and what is not complete in it: a window goes on
    from these, also after a change made on the server (an upload, a restore, a drawing applied)."""
    model, version = store.model_and_version(pid)
    _, problems = validate_model_data(model)
    return {"model": model, "version": version, "problems": problems}


def run_takeoff(store: Store, pid: str) -> TakeoffResult:
    measured = take_off(store, pid)
    if measured.result is None:
        raise HTTPException(422, {"message": measured.message, "problems": measured.problems})
    return measured.result


def drawing_places(store: Store, pid: str) -> dict[str, str]:
    """Model entity id -> the drawing file and page it was read from, for the Trace sheet."""
    names = {d["id"]: d.get("filename", d["id"]) for d in store.meta(pid)["drawings"]}
    deleted = store.deleted_drawings(pid)

    def said(at: dict[str, Any]) -> str:
        if at["drawing"] in deleted:
            return f"{deleted[at['drawing']]['title']} (deleted since)"
        return f"{names.get(at['drawing'], at['drawing'])} p.{int(at.get('page', 0)) + 1}"

    return {
        entity: said(at)
        for entity, at in store.evidence(pid).items()
        if isinstance(at, dict) and at.get("drawing")
    }


def preset_of(store: Store, pid: str) -> str:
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


def packaged_profile(name: str | None) -> TemplateProfile:
    """Packs only a packaged profile by id (never lets an HTTP request read a path on disk)."""
    if name is None:
        return load_profile(None)
    available = list_profiles()
    if name not in available:
        raise HTTPException(
            400, f"unknown template profile '{name}' (available: {', '.join(available)})"
        )
    return load_profile(name)


def current_time() -> datetime:
    return datetime.now().replace(microsecond=0)


def stored_baseline(store: Store, owner: str, oid: str, bid: str) -> Baseline:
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


def baseline_detail(entry: dict[str, Any]) -> str:
    return (
        f"{entry['label']}: {entry['items']} item(s), {entry['lines']} line(s), "
        f"{entry['verified']} verified"
    )


# -- who may open what ----------------------------------------------------------------------------


def opener(gate: Gate, request: Request) -> Callable[[str | None], bool]:
    """Whether the signed-in user may open a project (always, with sign-in off)."""
    user = user_of(request)
    return lambda pid: gate.can_open_project(user, pid)


def estimate_projects(store: Store, eid: str) -> list[str] | None:
    """The projects an estimate's blocks name, read from its file without validating it (for
    who may open it); None when the file cannot be read."""
    try:
        raw = yamlio.load(store.estimate_bytes(eid), stored=True)
    except yaml.YAMLError:
        return None
    blocks = raw.get("blocks") if isinstance(raw, dict) else None
    if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        return None
    return [str(b["project"]) for b in blocks if b.get("project") is not None]


# -- files sent -----------------------------------------------------------------------------------


def download(data: bytes, media_type: str, filename: str) -> Response:
    """Bytes to be saved as ``filename`` (the Content-Disposition Starlette sends for a file)."""
    quoted = quote(filename)
    if quoted != filename:
        disposition = f"attachment; filename*=utf-8''{quoted}"
    else:
        disposition = f'attachment; filename="{filename}"'
    return Response(data, media_type=media_type, headers={"content-disposition": disposition})


def workbook_bytes(writer: Any, result: Any, filename: str, **options: Any) -> bytes:
    """A workbook written by ``writer`` (``write_workbook``, ``write_estimate_workbook``),
    as bytes. XlsxWriter writes to a file; the file is a temporary one, closed when written."""
    with tempfile.TemporaryDirectory(prefix="buildmetric-") as folder:
        path = writer(result, Path(folder) / filename, **options)
        return Path(path).read_bytes()


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:60] or "project"
