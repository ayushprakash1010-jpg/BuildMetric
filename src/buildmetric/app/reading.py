"""Reading a stored drawing again, with everything kept with it (its scale, layer roles, plan
region, boundary lines and edits)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from buildmetric.app.store import Store
from buildmetric.drawing import apply_extraction
from buildmetric.drawing.draft import DRAWING_PROVENANCE, Draft
from buildmetric.drawing.draft_structure import apply_structure
from buildmetric.drawing.extract import extract_drawing
from buildmetric.drawing.models import DrawingExtraction, TranscribedRow
from buildmetric.drawing.titleblock import TitleBlock
from buildmetric.geometry.models import DrawingEdit

#: Edits kept with one drawing.
MAX_EDITS = 1000
_EDIT: TypeAdapter[Any] = TypeAdapter(DrawingEdit)
_UNSET = object()

#: Model lists whose entries have an id, and lists of types (by tag): what evidence is kept for.
ENTITY_KEYS = (
    "rooms",
    "openings",
    "walls",
    "external_faces",
    "beams",
    "footings",
    "columns",
    "frame_beams",
    "slabs",
    "bar_groups",
)
TYPE_KEYS = ("opening_types", "footing_types", "column_types")
ELEVATION_APPLY = (
    "Elevation drawings provide height, step, and gable proposals only: review and apply them "
    "via the Elevation proposals panel."
)


class NotApplicable(ValueError):
    """A drawing whose reading is not applied to a level as a whole (an elevation)."""


def entity_ids(model: dict[str, Any]) -> set[str]:
    ids = {str(e.get("id")) for key in ENTITY_KEYS for e in model.get(key, [])}
    return ids | {str(t.get("tag")) for key in TYPE_KEYS for t in model.get(key, [])}


def extract_with_entry(
    path: Path,
    entry: dict[str, Any],
    page: int,
    *,
    filename: str | None = None,
    known_ratio: Any = _UNSET,
    region: Any = _UNSET,
    boundaries: Any = _UNSET,
    transcribed: Any = _UNSET,
    paper_title: Any = _UNSET,
) -> DrawingExtraction:
    """Reads the drawing with what is kept with it; an argument given replaces that (a new
    revision is read without the rows transcribed from the old one)."""
    choice = entry.get("scale") or {}
    manual = choice.get("source") in ("points", "ratio")
    how = (
        f"two points {choice['real_mm']:g} mm apart"
        if choice.get("source") == "points"
        else "typed"
    )
    ratio_val = entry.get("known_ratio") if known_ratio is _UNSET else known_ratio
    region_val = entry.get("region") if region is _UNSET else region
    bounds_val = entry.get("boundaries") if boundaries is _UNSET else boundaries
    rows_val = entry.get("ai_rows") if transcribed is _UNSET else transcribed
    paper_val = (
        (entry.get("dxf") or {}).get("title_block") if paper_title is _UNSET else paper_title
    )
    return extract_drawing(
        path,
        page,
        source=filename or entry["filename"],
        profile=entry.get("profile"),
        known_ratio=None if choice.get("source") == "dimensions" else ratio_val,
        manual_ratio=choice["ratio"] if manual else None,
        manual_note=how if manual else "",
        boundaries=[(x0, y0, x1, y1) for x0, y0, x1, y1 in bounds_val or []],
        region=tuple(region_val) if region_val else None,
        edits=[_EDIT.validate_python(e) for e in entry.get("edits") or []],
        kind=entry.get("kind", "architectural"),
        transcribed=[TranscribedRow.model_validate(r) for r in rows_val or []],
        paper_title=TitleBlock.model_validate(paper_val) if paper_val else None,
    )


def reading_fields(page: int, extraction: DrawingExtraction) -> dict[str, Any]:
    geometry = extraction.geometry
    return {
        "page": page,
        "pages": extraction.page_count,
        "schedule_rows": len(extraction.schedule_rows),
        "tags": len(extraction.tags),
        "rooms": len(extraction.rooms),
        "spaces": len(geometry.spaces) if geometry else None,
        "walls": len(geometry.walls) if geometry else None,
        "issues": len(extraction.issues),
        "title": extraction.title_block.title,
        "suggested_level": extraction.title_block.level,
        "kind": extraction.kind,
        "suggested_kind": extraction.suggested_kind,
        "raster": extraction.is_raster,
        "footings": len(extraction.structure.footings) if extraction.structure else None,
        "columns": len(extraction.structure.columns) if extraction.structure else None,
        "beams": len(extraction.structure.beams) if extraction.structure else None,
        "slabs": len(extraction.structure.slabs) if extraction.structure else None,
        "elevation_bays": len(extraction.elevation.steps) if extraction.elevation else None,
        "elevation_gables": len(extraction.elevation.gables) if extraction.elevation else None,
        "elevation_datums": len(extraction.elevation.datums) if extraction.elevation else None,
    }


def read_drawing(store: Store, pid: str, did: str, page: int) -> dict[str, Any]:
    entry = store.drawing_entry(pid, did)
    with store.drawing_file(pid, did) as path:
        extraction = extract_with_entry(path, entry, page)
    store.save_extraction(pid, did, extraction)
    store.drop_render(pid, did)
    entry = store.update_drawing(pid, did, **reading_fields(page, extraction))
    return {"entry": entry, "extraction": extraction.model_dump(mode="json")}


class NotAgain(ValueError):
    """A drawing that cannot be applied again as before by code (how it was applied is not
    recorded): a person applies it on the Drawings tab."""


def title(entry: dict[str, Any]) -> str:
    """A drawing as a person knows it: its file and page."""
    return f"{entry['filename']}, page {int(entry.get('page', 0)) + 1}"


def owners(store: Store, pid: str) -> dict[str, str]:
    """Model entry id (or type) -> the drawing of the project it was read from, by the places
    kept with the project. An elevation gives a face its place, never the face: it owns none.
    An entry that is not here was read from a drawing deleted since, or before places were
    kept."""
    drawings = {d["id"] for d in store.meta(pid)["drawings"] if d.get("kind") != "elevation"}
    return {
        entity: at["drawing"]
        for entity, at in store.evidence(pid).items()
        if isinstance(at, dict) and at.get("drawing") in drawings
    }


def needs_asking(store: Store, pid: str, did: str, levels: set[str]) -> bool:
    """Whether applying the drawing (again) to these levels is for a person to decide: an entry
    there whose drawing is not known would be replaced, or the drawing was never applied there
    and another one was (the two may show the same rooms)."""
    owner = owners(store, pid)
    found = set()
    for entries in store.model(pid).values():
        for e in entries if isinstance(entries, list) else []:
            if (
                isinstance(e, dict)
                and e.get("level") in levels
                and e.get("provenance") in DRAWING_PROVENANCE
            ):
                found.add(owner.get(str(e.get("id"))))
    return None in found or bool(found and did not in found)


def apply_again(store: Store, pid: str, did: str, level: str) -> Draft:
    """Applies a drawing to ``level`` as it was applied before (a structural drawing's columns
    level and bars as recorded): its own earlier entries are replaced, values set by hand kept as
    always, and another drawing's stay. ``DraftConflict`` where a person has to decide
    (``needs_asking``)."""
    entry = store.drawing_entry(pid, did)
    applied = entry.get("applied") or {}
    if store.extraction(pid, did).kind == "structural" and applied and "bars" not in applied:
        raise NotAgain(
            "how this structural drawing was applied is not recorded: apply it on the Drawings tab"
        )
    columns = applied.get("columns_level")
    levels = {level, *([columns] if columns else [])}
    return apply_drawing(
        store,
        pid,
        did,
        level,
        replace=not needs_asking(store, pid, did, levels),
        columns_level=columns,
        bars=applied.get("bars", True),
    )


def apply_drawing(
    store: Store,
    pid: str,
    did: str,
    level: str,
    *,
    replace: bool = False,
    columns_level: str | None = None,
    bars: bool = True,
) -> Draft:
    """Applies a stored drawing's reading to a level of the project's model (the draft entries,
    the drawing marked applied with its reading's fingerprint, and the evidence of each entry);
    saves the model and returns the draft. The entries read from this drawing before are
    replaced; those of the project's other drawings stay. Raises ``DraftConflict`` when the level
    has entries read from a drawing already (unless ``replace``: a person was asked),
    ``NotApplicable`` for an elevation."""
    entry = store.drawing_entry(pid, did)
    extraction = store.extraction(pid, did)
    if extraction.kind == "elevation":
        raise NotApplicable(ELEVATION_APPLY)
    before = {
        k: [tuple(b) for b in v.get("boxes", [])]
        for k, v in store.evidence(pid).items()
        if isinstance(v, dict) and v.get("drawing") == did
    }
    names = {d["id"]: title(d) for d in store.meta(pid)["drawings"]}
    others = {k: names[owner] for k, owner in owners(store, pid).items() if owner != did}
    if extraction.kind == "structural":
        draft = apply_structure(
            store.model(pid),
            extraction,
            level,
            replace=replace,
            previous_evidence=before,
            others=others,
            columns_level=columns_level,
            bars=bars,
        )
    else:
        draft = apply_extraction(
            store.model(pid),
            extraction,
            level,
            replace=replace,
            previous_evidence=before,
            others=others,
        )
    store.save_model(pid, draft.model, reason=f"drawing applied to {level}: {entry['filename']}")
    # What was applied: the check before issue finds a drawing read again since.
    applied = {
        "level": level,
        "revision": int(entry.get("revision", 1)),
        "reading": extraction.fingerprint(),
        "at": datetime.now().replace(microsecond=0).isoformat(timespec="seconds"),
    }
    if extraction.kind == "structural":
        # How it was applied, so that applying it again (the Check tab's fix) does the same.
        applied.update(columns_level=columns_level, bars=bars)
    store.update_drawing(pid, did, level=level, applied=applied)
    ids = entity_ids(draft.model)
    evidence = {k: v for k, v in store.evidence(pid).items() if k in ids}
    page = entry.get("page", 0)
    for key, boxes in draft.evidence.items():
        evidence[key] = {"drawing": did, "page": page, "boxes": boxes}
    store.save_evidence(pid, evidence)
    return draft
