"""The sample project and the sample estimate: fresh copies of the synthetic demonstration data
packaged in ``buildmetric.samples``, made the way a person would make them (a project, its
drawing uploaded, read and applied, then completed; an estimate of projects). Nothing is measured
here, no line is verified, no rule set is confirmed, and nothing is sent anywhere.
"""

from __future__ import annotations

import copy
from typing import Any

from buildmetric.app.reading import apply_drawing, read_drawing
from buildmetric.app.store import Store
from buildmetric.model.estimate import Estimate
from buildmetric.model.migrations import upgrade_estimate_data
from buildmetric.samples import sample_data
from buildmetric.samples.plan import sample_plan_pdf

SAMPLE_PROJECT = "Sample project (synthetic)"
SAMPLE_DRAWING = "sample-ground-floor-plan.pdf"
SYNTHETIC = "synthetic demonstration data"


def complete_sample(model: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """The model the sample plan was applied to, completed from ``sample_project.yaml``: the
    project's particulars, the level's heights, each room's fields by its name, the outside
    faces' finish and the BOQ items. A room whose name the file does not give is left as read
    (the check before issue then finds it)."""
    out = copy.deepcopy(model)
    out["project"] = {**out.get("project", {}), **data["project"]}
    level = data["level"]
    for entry in out.get("levels", []):
        if entry.get("id") == level["id"]:
            entry.update({k: v for k, v in level.items() if k != "id"})
    for room in out.get("rooms", []):
        fields = data["rooms"].get(room.get("name"))
        if fields:
            room.update(copy.deepcopy(fields))
    for face in out.get("external_faces", []):
        face.update(copy.deepcopy(data["external_faces"]))
    out["boq_items"] = copy.deepcopy(data["boq_items"])
    return out


def create_sample_project(store: Store) -> dict[str, Any]:
    """A new project with the sample floor plan read and applied to its level, then completed:
    ready for the Takeoff, Check and Export. Returns its meta."""
    data = sample_data("sample_project.yaml")
    meta = store.create_project(SAMPLE_PROJECT, data["project"]["building"])
    pid = meta["id"]
    store.audit(pid, "project created", [meta["name"], SYNTHETIC])
    did = store.add_drawing(pid, SAMPLE_DRAWING, sample_plan_pdf())
    store.audit(pid, "drawing uploaded", f"{SAMPLE_DRAWING}: 1 page(s)")
    read_drawing(store, pid, did, 0)
    level = data["level"]["id"]
    apply_drawing(store, pid, did, level)  # audited as "drawing applied to GF: ..."
    store.save_model(
        pid,
        complete_sample(store.model(pid), data),
        reason="sample completed: heights, finishes and BOQ items",
    )
    return store.meta(pid)


def sample_estimate_data(projects: dict[str, str]) -> dict[str, Any]:
    """The sample estimate (``sample_estimate_priced.yaml``) with each block's model file
    replaced by its project (``projects``: model file -> project id)."""
    data = sample_data("sample_estimate_priced.yaml")
    for block in data["blocks"]:
        block["project"] = projects[block.pop("model")]
    return upgrade_estimate_data(data)[0]


def create_sample_estimate(store: Store) -> tuple[dict[str, Any], list[str]]:
    """A new estimate of new projects, one for each block of the sample estimate (each with its
    block's synthetic model), priced under its synthetic agreement. Returns the estimate's meta
    and the projects made."""
    names = {b["model"]: b["name"] for b in sample_data("sample_estimate_priced.yaml")["blocks"]}
    # Checked before anything is stored: a sample that would not validate makes nothing.
    Estimate.model_validate(sample_estimate_data({f: f"sample-{i}" for i, f in enumerate(names)}))
    projects: dict[str, str] = {}
    for file, name in names.items():
        model = sample_data(file)
        meta = store.create_project(
            f"Sample estimate - {name} (synthetic)", model["project"]["building"]
        )
        store.audit(meta["id"], "project created", [meta["name"], SYNTHETIC])
        store.save_model(meta["id"], model, reason=f"sample block model: {file}")
        projects[file] = meta["id"]
    estimate = Estimate.model_validate(sample_estimate_data(projects))
    meta = store.create_estimate(estimate)
    store.estimate_audit(
        meta["id"],
        "estimate created",
        [meta["name"], SYNTHETIC, *(f"{b.id}: project {b.project}" for b in estimate.blocks)],
    )
    return meta, list(projects.values())
