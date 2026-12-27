"""Estimates of several blocks, each block one of the app's projects: kept only when valid,
measured and priced by the engine, exported, and frozen as baselines."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Annotated, Any

import yaml
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import ValidationError

from buildmetric import yamlio
from buildmetric.app.auth import need
from buildmetric.app.review import apply_block_reviews
from buildmetric.app.routes.common import (
    XLSX_TYPE,
    NewBaseline,
    baseline_detail,
    current_time,
    download,
    drawing_places,
    opener,
    packaged_profile,
    preset_of,
    run_takeoff,
    safe_name,
    stored_baseline,
    workbook_bytes,
)
from buildmetric.app.routes.context import Context, by
from buildmetric.app.store import NotFound, Stale, Store, version_of
from buildmetric.excel import estimate_block_prefixes, write_estimate_workbook
from buildmetric.inputs import describe_errors, validate_model_data
from buildmetric.model.enums import Status
from buildmetric.model.estimate import Estimate
from buildmetric.model.results import BlockResult, EstimateResult
from buildmetric.takeoff import combine_blocks
from buildmetric.takeoff.changes import compare, freeze


def register(app: FastAPI, ctx: Context) -> None:
    """Estimates: kept, measured, exported and frozen."""
    store, gate = ctx.store, ctx.gate

    @app.get("/api/estimates", dependencies=[need("signed_in")])
    def estimates(request: Request) -> list[dict[str, Any]]:
        return gate.visible(request, "estimates", store.list_estimates())

    @app.post("/api/estimates", status_code=201, dependencies=[need("estimate.create")])
    def create_estimate(raw: Annotated[dict[str, Any], Body()], request: Request) -> dict[str, Any]:
        estimate = valid_estimate(store, raw, opener(gate, request))
        try:
            meta = store.create_estimate(estimate)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        ctx.give(request, "estimates", meta["id"])
        store.estimate_audit(
            meta["id"],
            "estimate created",
            [meta["name"]] + [_describe_block(b) for b in estimate.blocks],
        )
        return estimate_payload(store, meta["id"])

    @app.get("/api/estimates/{eid}", dependencies=[need("estimate.read")])
    def estimate_view(eid: str) -> dict[str, Any]:
        """The estimate, and for each block what stands between it and a takeoff: its project
        missing, its model not complete, its rule set. Nothing is measured here."""
        return estimate_payload(store, eid)

    @app.get("/api/estimates/{eid}/version", dependencies=[need("estimate.read")])
    def estimate_version(eid: str) -> dict[str, str]:
        """Whether what a window shows is still the latest."""
        return {"version": version_of(store.estimate_bytes(eid))}

    @app.put("/api/estimates/{eid}", dependencies=[need("estimate.edit")])
    def save_estimate(
        eid: str,
        raw: Annotated[dict[str, Any], Body()],
        request: Request,
        version: Annotated[str | None, Query(max_length=64)] = None,
    ) -> dict[str, Any]:
        """Replaces the estimate (its information and its blocks). It is checked first, strictly:
        an estimate that is not valid is not stored, and the answer says why (422). ``version``:
        the one it was made from; when another was saved since, nothing is stored (409), as for a
        project's model."""
        store.estimate_meta(eid)
        estimate = valid_estimate(store, raw, opener(gate, request))
        with store.changing_estimate(eid):
            stored = version_of(store.estimate_bytes(eid))
            try:
                old: Estimate | None = store.estimate(eid)
            except (ValidationError, yaml.YAMLError):
                old = None  # the stored file had been broken by hand: replaced now
            changes = _estimate_changes(old, estimate)
            if version is not None and version != stored and old != estimate:
                saved = store.estimate_meta(eid).get("saved")
                raise HTTPException(409, Stale("estimate", stored, saved, changes).detail())
            store.save_estimate(eid, estimate)
            if changes:
                store.estimate_audit(eid, "estimate changed", changes)
            return estimate_payload(store, eid)

    # -- takeoff and export ----------------------------------------------------------------

    @app.post("/api/estimates/{eid}/takeoff", dependencies=[need("estimate.read")])
    def estimate_takeoff(eid: str) -> dict[str, Any]:
        """Each block measured from its project, with the project's human review applied, then
        the blocks' item totals added up by the engine (``combine_blocks``)."""
        return _estimate_result_view(run_estimate(store, eid))

    @app.get("/api/estimates/{eid}/export.xlsx", dependencies=[need("estimate.read")])
    def export_estimate(
        eid: str, baseline: str | None = None, profile: str | None = None
    ) -> Response:
        """The workbook of all blocks; with ``baseline``, a Changes sheet against it too."""
        prof = packaged_profile(profile)
        result = run_estimate(store, eid)
        changes = None
        if baseline is not None:
            changes = compare(stored_baseline(store, "estimate", eid, baseline), result)
        where = {
            block.id: drawing_places(store, block.project or "") for block in result.estimate.blocks
        }
        filename = f"{safe_name(store.estimate_meta(eid)['name'])}-estimate.xlsx"
        data = workbook_bytes(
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
        return download(data, XLSX_TYPE, filename)

    # -- baselines and audit ---------------------------------------------------------------

    @app.get("/api/estimates/{eid}/baselines", dependencies=[need("estimate.read")])
    def estimate_baselines(eid: str) -> list[dict[str, Any]]:
        return store.list_baselines("estimate", eid)

    @app.post(
        "/api/estimates/{eid}/baselines", status_code=201, dependencies=[need("estimate.baseline")]
    )
    def freeze_estimate(eid: str, body: NewBaseline, request: Request) -> dict[str, Any]:
        """Freezes every block's takeoff as it is now, each with its project's verified lines."""
        result = run_estimate(store, eid)
        frozen = freeze(
            result,
            label=body.label.strip(),
            created_at=current_time(),
            note=body.note,
            created_by=by(request),
        )
        entry = store.save_baseline("estimate", eid, frozen)
        store.estimate_audit(eid, "baseline frozen", baseline_detail(entry))
        return entry

    @app.get("/api/estimates/{eid}/baselines/{bid}/changes", dependencies=[need("estimate.read")])
    def estimate_changes(eid: str, bid: str) -> dict[str, Any]:
        baseline = stored_baseline(store, "estimate", eid, bid)
        changes = compare(baseline, run_estimate(store, eid))
        return {"baseline": bid, **changes.model_dump(mode="json")}

    @app.get("/api/estimates/{eid}/audit", dependencies=[need("estimate.read")])
    def estimate_audit(
        eid: str, limit: Annotated[int, Query(ge=1, le=2000)] = 300
    ) -> list[dict[str, Any]]:
        return store.estimate_audit_log(eid, limit)


# -- helpers --------------------------------------------------------------------------------------

_NOT_A_PROJECT = (
    "in the app a block is one of its projects (project: id); a building model file "
    "(model: path) is read only by the command line"
)


def valid_estimate(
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


def stored_estimate(store: Store, eid: str, data: bytes | None = None) -> Estimate:
    """The stored estimate (``data``: its file's bytes, if already read). A file broken by hand
    is a 422 that says what is wrong with it."""
    data = store.estimate_bytes(eid) if data is None else data
    try:
        raw = yamlio.load(data, stored=True)
        return Estimate.model_validate(raw)
    except yaml.YAMLError as exc:
        problems = [f"not valid YAML: {exc}"]
    except ValidationError as exc:
        problems = describe_errors(exc, raw if isinstance(raw, dict) else {})
    raise HTTPException(
        422, {"message": f"the stored estimate {eid} is not valid", "problems": problems}
    )


def estimate_payload(store: Store, eid: str) -> dict[str, Any]:
    """What ``GET /api/estimates/{eid}`` answers, as the routes that change an estimate do too."""
    data = store.estimate_bytes(eid)
    estimate = stored_estimate(store, eid, data)
    return {
        "version": version_of(data),
        "meta": store.estimate_meta(eid),
        "estimate": estimate.model_dump(mode="json", exclude_none=True),
        "blocks": [_block_state(store, block.id, block.project) for block in estimate.blocks],
        "sheets": estimate_block_prefixes([block.id for block in estimate.blocks]),
    }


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
        rules, _ = store.ruleset(pid, preset_of(store, pid))
    except HTTPException as exc:
        found["problems"] += exc.detail["problems"]
    else:
        found["ruleset"] = {"ref": rules.ref, "status": rules.status}
    return found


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
        ("recoveries", old.recoveries, new.recoveries),
        ("deviation limits", old.deviation_limits, new.deviation_limits),
        ("materials", old.materials, new.materials),
        ("materials consumption", old.consumption, new.consumption),
    ):
        if was_part != now_part:
            out.append(f"{name} changed")
    return out


def run_estimate(store: Store, eid: str) -> EstimateResult:
    """Each block measured from its project (``_run``) with the project's stored human review
    applied to it, then the blocks combined by the engine. A block that cannot be measured yet
    (its project missing, its model not complete, its rule set not a packaged preset) stops
    the estimate: a 422 naming each such block and its problems."""
    data = store.estimate_bytes(eid)
    estimate = stored_estimate(store, eid, data)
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
            result = run_takeoff(store, block.project)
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
        # The latest running account bill (None until a progress bill is recorded).
        "running_bill": None
        if result.running_bill is None
        else result.running_bill.model_dump(mode="json"),
        # Materials consumption statement (None until materials/consumption coefficients are set).
        "consumption": None
        if result.consumption is None
        else result.consumption.model_dump(mode="json"),
    }
