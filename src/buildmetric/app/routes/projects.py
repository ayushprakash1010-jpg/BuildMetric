"""Projects: the list, the model, its rule set, its history and audit log, and the BOQ
import."""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Any

import yaml
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError

from buildmetric import yamlio
from buildmetric.app.auth import need
from buildmetric.app.routes.common import preset_of, safe_name, stored_model
from buildmetric.app.routes.context import Context
from buildmetric.app.store import Stale, version_of
from buildmetric.boq import read_boq
from buildmetric.inputs import validate_model_data
from buildmetric.rules import RuleSet, list_presets, load_ruleset

#: Edits kept with one drawing (each may name up to 500 shapes).
_RULESET_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,59}")


class NewProject(BaseModel):
    name: str
    building: str | None = None


class ConfirmRules(BaseModel):
    confirmed_by: str = Field(min_length=2, max_length=120)
    confirmed_on: date
    #: The engineer states that every rule was checked against the contract.
    checked: bool
    #: The rules as the page showed them (``version`` of GET .../ruleset).
    version: str | None = Field(None, max_length=64)


def _rules_version(rules: RuleSet) -> str:
    return version_of(rules.model_dump_json().encode("utf-8"))


def _in_their_words(reason: str | None) -> str | None:
    """A reason sent with a save, as the audit log's action: always "edit: ...", so that it never
    reads as something the server did ("rule set confirmed", "lines verified", "undo: ..."), and
    on one line of what can be seen. None: nothing was said."""
    seen = "".join(c if c.isprintable() else " " for c in reason or "")
    text = " ".join(seen.split())
    return f"edit: {text}" if text else None


def register(app: FastAPI, ctx: Context) -> None:
    """Projects, the model, the rule set, history and the BOQ import."""
    store, gate = ctx.store, ctx.gate

    @app.get("/api/projects", dependencies=[need("signed_in")])
    def projects(request: Request) -> list[dict[str, Any]]:
        return gate.visible(request, "projects", store.list_projects())

    @app.post("/api/projects", status_code=201, dependencies=[need("project.create")])
    def create_project(body: NewProject, request: Request) -> dict[str, Any]:
        try:
            meta = store.create_project(body.name, body.building)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        ctx.give(request, "projects", meta["id"])
        store.audit(meta["id"], "project created", meta["name"])
        return meta

    @app.get("/api/projects/{pid}", dependencies=[need("project.read")])
    def project(pid: str) -> dict[str, Any]:
        """The project as a window opens it. ``version``: of the model, named again by the save
        made from it."""
        with store.changing(pid):  # the drawings listed are those the model was read from
            return {"meta": store.meta(pid), **stored_model(store, pid)}

    @app.get("/api/projects/{pid}/version", dependencies=[need("project.read")])
    def model_version(pid: str) -> dict[str, str]:
        """Whether what a window shows is still the latest, asked when a person comes back to it."""
        return {"version": version_of(store.model_bytes(pid))}

    # -- model -----------------------------------------------------------------------------

    @app.put("/api/projects/{pid}/model", dependencies=[need("project.edit")])
    def save_model(
        pid: str,
        model: Annotated[dict[str, Any], Body()],
        reason: Annotated[str | None, Query(max_length=80)] = None,
        version: Annotated[str | None, Query(max_length=64)] = None,
    ) -> dict[str, Any]:
        """Saves the whole model. ``version``: the one it was made from. When another was saved
        since (a second window, another person), nothing is saved: a 409 with what differs, who
        saved it and when, and the version to name to keep this one all the same. A save that names
        no version (a script) replaces what is stored, as ever.

        ``reason``: what the person did ("BOQ imported: 12 item(s)"), for the history and the
        audit log. It is their word, not the server's: see ``_in_their_words``."""
        store.meta(pid)
        try:
            saved = store.save_model(pid, model, reason=_in_their_words(reason), version=version)
        except Stale as exc:
            raise HTTPException(409, exc.detail()) from exc
        _, problems = validate_model_data(model)
        return {"saved": True, "version": saved, "problems": problems}

    @app.get("/api/projects/{pid}/model.yaml", dependencies=[need("project.read")])
    def download_model(pid: str) -> Response:
        name = safe_name(store.meta(pid)["name"])
        return Response(
            store.model_bytes(pid),
            media_type="application/x-yaml",
            headers={"Content-Disposition": f'attachment; filename="{name}-model.yaml"'},
        )

    @app.post("/api/projects/{pid}/model.yaml", dependencies=[need("project.edit")])
    def upload_model(pid: str, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        store.meta(pid)
        try:
            raw = yamlio.load(file.file.read())
        except yaml.YAMLError as exc:
            raise HTTPException(400, f"not valid YAML: {exc}") from exc
        if not isinstance(raw, dict):
            raise HTTPException(400, "expected a YAML mapping at the top level")
        store.save_model(pid, raw, reason="model file imported")
        return {"saved": True, **stored_model(store, pid)}

    # -- rule set --------------------------------------------------------------------------

    @app.get("/api/projects/{pid}/ruleset", dependencies=[need("project.read")])
    def ruleset(pid: str) -> dict[str, Any]:
        rules, own = store.ruleset(pid, preset_of(store, pid))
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
            "version": _rules_version(rules),
        }

    @app.post("/api/projects/{pid}/ruleset/confirm", dependencies=[need("project.confirm")])
    def confirm_ruleset(pid: str, body: ConfirmRules) -> dict[str, Any]:
        if not body.checked:
            raise HTTPException(400, "confirm that every rule was checked against the contract")
        with store.changing(pid):
            rules, _ = store.ruleset(pid, preset_of(store, pid))
            if body.version is not None and body.version != _rules_version(rules):
                raise HTTPException(
                    409,
                    "The rules were changed since this page showed them: look at them again "
                    "before confirming them. Nothing was confirmed.",
                )
            problems = rules.citation_problems()
            if problems:
                raise HTTPException(
                    400, f"every rule needs a citation first: {'; '.join(problems)}"
                )
            done = rules.confirmed(body.confirmed_by, body.confirmed_on)
            store.save_ruleset(pid, done)
            store.audit(
                pid,
                "rule set confirmed",
                f"{done.ref} by {done.confirmed_by} on {done.confirmed_on}",
            )
        return ruleset(pid)

    @app.post("/api/projects/{pid}/ruleset/withdraw", dependencies=[need("project.confirm")])
    def withdraw_ruleset(pid: str) -> dict[str, Any]:
        """Withdraws a confirmation; the project's copy (and any edits) is kept."""
        with store.changing(pid):
            rules, own = store.ruleset(pid, preset_of(store, pid))
            if own and rules.status == "CONFIRMED":
                store.save_ruleset(pid, rules.unconfirmed())
                store.audit(pid, "rule set confirmation withdrawn", rules.ref)
        return ruleset(pid)

    @app.delete("/api/projects/{pid}/ruleset", dependencies=[need("project.edit")])
    def reset_ruleset(pid: str) -> dict[str, Any]:
        """Back to the packaged preset: the project's copy and its confirmation are dropped."""
        with store.changing(pid):
            rules, own = store.ruleset(pid, preset_of(store, pid))
            if own:
                store.save_ruleset(pid, None)
                store.audit(pid, "rule set reset to the packaged preset", rules.ref)
        return ruleset(pid)

    @app.get("/api/projects/{pid}/ruleset.yaml", dependencies=[need("project.read")])
    def download_ruleset(pid: str) -> Response:
        rules, _ = store.ruleset(pid, preset_of(store, pid))
        text = yamlio.dump(rules.model_dump(mode="json"))
        return Response(
            text.encode("utf-8"),
            media_type="application/x-yaml",
            headers={"Content-Disposition": f'attachment; filename="{rules.id}.yaml"'},
        )

    @app.post("/api/projects/{pid}/ruleset.yaml", dependencies=[need("project.edit")])
    def upload_ruleset(pid: str, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        """An edited rule set for this project. It is kept unconfirmed whatever the file says:
        confirmation is given here, by name and date, after the rules are checked."""
        preset = preset_of(store, pid)
        try:
            rules = RuleSet.model_validate(yamlio.load(file.file.read(1024 * 1024)))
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

    # -- history and audit -----------------------------------------------------------------

    @app.get("/api/projects/{pid}/history", dependencies=[need("project.read")])
    def history(pid: str) -> list[dict[str, Any]]:
        return store.history(pid)

    @app.get("/api/projects/{pid}/history/{hid}", dependencies=[need("project.read")])
    def history_version(pid: str, hid: str) -> dict[str, Any]:
        return store.history_model(pid, hid)

    @app.post("/api/projects/{pid}/history/{hid}/restore", dependencies=[need("project.edit")])
    def restore(
        pid: str,
        hid: str,
        undo: bool = False,
        version: Annotated[str | None, Query(max_length=64)] = None,
    ) -> dict[str, Any]:
        """Restores a kept version; the model now is kept as a version first. ``undo``: the
        "Undo last change" button's (the newest version), said so in the audit log. ``version``:
        the model the window shows; when it is not the latest, nothing is restored (409), for it
        would undo a change the person has not seen."""
        said = "undo: back to" if undo else "restored"
        try:
            store.restore_version(pid, hid, reason=f"{said} version {hid[:15]}", version=version)
        except Stale as exc:
            raise HTTPException(409, exc.detail()) from exc
        return {"meta": store.meta(pid), **stored_model(store, pid)}

    @app.get("/api/projects/{pid}/audit", dependencies=[need("project.read")])
    def audit(pid: str, limit: Annotated[int, Query(ge=1, le=2000)] = 300) -> list[dict]:
        return store.audit_log(pid, limit)

    # -- BOQ import ------------------------------------------------------------------------

    @app.post("/api/projects/{pid}/boq/import", dependencies=[need("project.edit")])
    def import_boq(
        pid: str,
        file: Annotated[UploadFile, File()],
        sheets: Annotated[list[str] | None, Form()] = None,
    ) -> dict[str, Any]:
        """Reads a BOQ workbook or CSV and returns its rows (from the ``sheets`` chosen, else
        every sheet); nothing is saved until the user adds the rows they want."""
        store.meta(pid)
        data = ctx.read_upload(file)
        try:
            found = read_boq(data, file.filename or "boq.xlsx", sheets)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return found.model_dump(mode="json")
