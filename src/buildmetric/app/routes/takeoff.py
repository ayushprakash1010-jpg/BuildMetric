"""The takeoff: measured by the engine, verified line by line by a person, exported as a
workbook or a marked-up drawing, and frozen as baselines. Nothing is computed here."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from buildmetric.app.auth import need
from buildmetric.app.review import apply_review, fingerprint, record
from buildmetric.app.routes.common import (
    XLSX_TYPE,
    NewBaseline,
    baseline_detail,
    current_time,
    download,
    drawing_places,
    packaged_profile,
    run_takeoff,
    safe_name,
    stored_baseline,
    workbook_bytes,
)
from buildmetric.app.routes.context import Context, by
from buildmetric.excel import write_workbook
from buildmetric.model.building import BAR_MEMBER_KEYS
from buildmetric.model.enums import Status
from buildmetric.model.results import TakeoffResult
from buildmetric.takeoff.changes import compare, freeze


class VerifyLines(BaseModel):
    fingerprints: list[str]
    verified: bool = True
    note: str = ""


def register(app: FastAPI, ctx: Context) -> None:
    """Review, the takeoff, its exports and its baselines."""
    store = ctx.store

    # -- review ----------------------------------------------------------------------------

    @app.post("/api/projects/{pid}/review", dependencies=[need("project.verify")])
    def verify(pid: str, body: VerifyLines, request: Request) -> dict[str, Any]:
        result = run_takeoff(store, pid)
        wanted = set(body.fingerprints)
        lines = [ln for ln in result.all_lines() if fingerprint(ln) in wanted]
        with store.changing(pid):  # another reviewer may be verifying other lines
            review = store.review(pid)
            note = body.note[:200]
            done = record(review, lines, verified=body.verified, note=note, by=by(request))
            store.save_review(pid, review)
        if done:
            store.audit(pid, "lines verified" if body.verified else "verification removed", done)
        return {"changed": len(done), "verified": len(review["verified"])}

    # -- takeoff ---------------------------------------------------------------------------

    @app.post("/api/projects/{pid}/takeoff", dependencies=[need("project.read")])
    def takeoff(pid: str) -> dict[str, Any]:
        review = store.review(pid)
        result, lapsed = apply_review(run_takeoff(store, pid), review)
        return _summary(result, lapsed, review)

    @app.post("/api/projects/{pid}/bbs", dependencies=[need("project.read")])
    def bbs(pid: str) -> dict[str, Any]:
        """The bar bending schedule and steel abstract of the saved model, computed by the
        engine. The Reinforcement tab asks after every save, so a model not complete yet is
        not an error here: the answer says what it still needs (``problems``)."""
        try:
            result = run_takeoff(store, pid)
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
        prof = packaged_profile(profile)
        result, _ = apply_review(run_takeoff(store, pid), store.review(pid))
        changes = None
        if baseline is not None:
            changes = compare(stored_baseline(store, "project", pid, baseline), result)
        filename = f"{safe_name(store.meta(pid)['name'])}-measurement.xlsx"
        data = workbook_bytes(
            write_workbook,
            result,
            filename,
            where=drawing_places(store, pid),
            changes=changes,
            profile=prof,
        )
        store.save_export(pid, filename, data)
        since = f" with the changes since baseline '{changes.baseline_label}'" if changes else ""
        prof_note = "" if prof.is_default else f" (profile {prof.id})"
        store.audit(pid, "workbook exported", f"{filename}{since}{prof_note}")
        return download(data, XLSX_TYPE, filename)

    # -- baselines: the takeoff frozen, and what changed since -----------------------------

    @app.get("/api/projects/{pid}/baselines", dependencies=[need("project.read")])
    def project_baselines(pid: str) -> list[dict[str, Any]]:
        return store.list_baselines("project", pid)

    @app.post(
        "/api/projects/{pid}/baselines", status_code=201, dependencies=[need("project.baseline")]
    )
    def freeze_project(pid: str, body: NewBaseline, request: Request) -> dict[str, Any]:
        """Freezes the takeoff as it is now, with the lines its reviewers verified."""
        result, _ = apply_review(run_takeoff(store, pid), store.review(pid))
        frozen = freeze(
            result,
            label=body.label.strip(),
            created_at=current_time(),
            note=body.note,
            created_by=by(request),
        )
        entry = store.save_baseline("project", pid, frozen)
        store.audit(pid, "baseline frozen", baseline_detail(entry))
        return entry

    @app.get("/api/projects/{pid}/baselines/{bid}/changes", dependencies=[need("project.read")])
    def project_changes(pid: str, bid: str) -> dict[str, Any]:
        """The takeoff now (reviewed) against the baseline, computed by the engine."""
        baseline = stored_baseline(store, "project", pid, bid)
        result, _ = apply_review(run_takeoff(store, pid), store.review(pid))
        return {"baseline": bid, **compare(baseline, result).model_dump(mode="json")}

    # -- the marked-up drawings ------------------------------------------------------------

    @app.get("/api/projects/{pid}/markup.pdf", dependencies=[need("project.read")])
    def markup(pid: str) -> Response:
        """The drawings with every entity read from them outlined and labelled with the Refs
        of the measurement lines that use it."""
        from buildmetric.drawing.markup import Highlight, markup_pdf

        result = run_takeoff(store, pid)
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
        filename = f"{safe_name(store.meta(pid)['name'])}-markup.pdf"
        store.save_export(pid, filename, data)
        store.audit(pid, "marked-up drawing exported", filename)
        return download(data, "application/pdf", filename)


# -- helpers --------------------------------------------------------------------------------------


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
_BAR_KEYS = ("bar_groups", *BAR_MEMBER_KEYS, "footing_types", "column_types")


def _line_view(line: dict[str, Any], mark: str, verified: dict[str, Any]) -> dict[str, Any]:
    view = {**line, "fingerprint": mark}
    by = verified.get(mark, {}).get("by") if line["status"] == Status.VERIFIED.value else None
    if by is not None:
        view["verified_by"] = by
    return view


def _bbs_summary(result: TakeoffResult) -> dict[str, Any]:
    """The bar bending schedule as the engine computed it, for the Reinforcement tab: its
    lines and totals, the steel abstract and the issues about bars, the members and bar groups
    left out because they are not finished among them. Nothing is computed here."""
    left_out = {u.id for u in result.unfinished if u.key in _BAR_KEYS}
    dumped = result.model_dump(mode="json", include={"bbs", "steel", "issues"})
    return {
        "bbs": dumped["bbs"],
        "steel": dumped["steel"],
        "issues": [
            i
            for i in dumped["issues"]
            if i["code"].startswith(_BBS_ISSUE_PREFIXES)
            or (i["code"] == "ROW_NOT_FINISHED" and left_out.intersection(i["entities"]))
        ],
    }
