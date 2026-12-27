"""Elevation proposals (M7g-2) applied to an external face, each value reviewed by a person
first."""

from __future__ import annotations

import copy
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, ValidationError

from buildmetric.app.auth import need
from buildmetric.app.routes.common import Finite
from buildmetric.app.routes.context import Context
from buildmetric.app.store import NotFound
from buildmetric.inputs import describe_errors, validate_model_data
from buildmetric.model.building import ExternalFace
from buildmetric.model.enums import Provenance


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
    evidence_boxes: list[tuple[Finite, Finite, Finite, Finite]] = Field(default_factory=list)


def register(app: FastAPI, ctx: Context) -> None:
    """Applying what an elevation drawing proposes."""
    store = ctx.store

    @app.post(
        "/api/projects/{pid}/drawings/{did}/elevation/apply", dependencies=[need("project.edit")]
    )
    def apply_elevation_proposal(
        pid: str, did: str, body: ApplyElevationProposal
    ) -> dict[str, Any]:
        """Applies user-reviewed elevation proposals (uniform height, horizontal steps, gable
        triangles, or level external height) onto one ExternalFace without overwriting anything
        until explicitly confirmed."""
        with store.changing(pid):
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
                        400,
                        f"external face {target['id']} is on {target['level']}, not {body.level}",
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
                raise HTTPException(422, "; ".join(describe_errors(exc, target))) from exc

            if body.set_level_external_height_mm is not None:
                levels[body.level]["external_height_mm"] = body.set_level_external_height_mm
                notes.append(
                    f"Set {body.level} external height to {body.set_level_external_height_mm} mm"
                )

            # A face that already has evidence (read from the plan) keeps it: a revision of that
            # plan finds the face again by those boxes. Only a face created here, or one without
            # evidence, gets the elevation's boxes.
            ev = dict(store.evidence(pid))
            keep = not created and target["id"] in store.places(pid)
            if body.evidence_boxes and keep:
                notes.append(
                    f"Kept the evidence of {target['id']} on the drawing it was read from; the "
                    "elevation's boxes are not stored over it"
                )
            store.save_model(
                pid, model, reason=f"elevation proposals applied from {entry['filename']}"
            )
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
