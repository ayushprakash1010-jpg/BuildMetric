"""Reading a stored drawing again, with everything kept with it (its scale, layer roles, plan
region, boundary lines and edits)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from buildmetric.app.store import Store
from buildmetric.drawing.extract import extract_drawing
from buildmetric.drawing.models import DrawingExtraction, TranscribedRow
from buildmetric.geometry.models import DrawingEdit

#: Edits kept with one drawing.
MAX_EDITS = 1000
_EDIT: TypeAdapter[Any] = TypeAdapter(DrawingEdit)
_UNSET = object()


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
