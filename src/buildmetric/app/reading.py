"""Reading a stored drawing again, with everything kept with it (its scale, layer roles, plan
region, boundary lines and edits)."""

from __future__ import annotations

from collections import Counter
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
    units: Any = _UNSET,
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
    units_val = (entry.get("dxf") or {}).get("units") if units is _UNSET else units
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
        known_units=units_val,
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


#: What a drawing is read with. A reading is kept only while these are as they were when it began.
_READ_WITH = (
    "file",
    "revision",
    "kind",
    "profile",
    "scale",
    "region",
    "boundaries",
    "edits",
    "ai_rows",
    "known_ratio",
)
#: Times a drawing is read again because it was changed while it was read.
_READ_AGAIN = 5


def read_with(entry: dict[str, Any]) -> dict[str, Any]:
    """What reading the drawing depends on, as its entry has it."""
    return {key: entry.get(key) for key in _READ_WITH}


def read_drawing(store: Store, pid: str, did: str, page: int | None = None) -> dict[str, Any]:
    """Reads a stored drawing with everything kept with it, and keeps the reading. ``page``:
    0-based; None, the page it shows. Reading takes seconds, and nobody waits for it: a drawing
    changed meanwhile (an edit of someone else) is read again, so that a reading kept is always
    one of the drawing as it stands."""
    for _ in range(_READ_AGAIN):
        entry = store.drawing_entry(pid, did)
        number = int(entry.get("page", 0)) if page is None else page
        with store.drawing_file(pid, did) as path:
            extraction = extract_with_entry(path, entry, number)
        with store.changing(pid):
            now = store.drawing_entry(pid, did)
            moved = page is None and int(now.get("page", 0)) != number
            if moved or read_with(now) != read_with(entry):
                continue
            store.save_extraction(pid, did, extraction)
            store.drop_render(pid, did)
            entry = store.update_drawing(pid, did, **reading_fields(number, extraction))
        return {"entry": entry, "extraction": extraction.model_dump(mode="json")}
    raise ValueError("it was changed again and again while it was read: read it once more")


class NotAgain(ValueError):
    """A drawing that cannot be applied again as before by code (how it was applied is not
    recorded): a person applies it on the Drawings tab."""


def title(entry: dict[str, Any]) -> str:
    """A drawing as a person knows it: its file and page."""
    return f"{entry['filename']}, page {int(entry.get('page', 0)) + 1}"


def owners(store: Store, pid: str) -> dict[str, str]:
    """Model entry id (or type) -> the drawing of the project it was read from, by the places
    kept with the project. An elevation gives a face its place, never the face: it owns none.
    An entry that is not here was read from a drawing deleted since (``deleted_drawings`` names
    it), or before places were kept."""
    drawings = {d["id"] for d in store.meta(pid)["drawings"] if d.get("kind") != "elevation"}
    return {
        entity: at["drawing"]
        for entity, at in store.evidence(pid).items()
        if isinstance(at, dict) and at.get("drawing") in drawings
    }


def shares(model: dict[str, Any], ids: set[str]) -> str:
    """Of these entries, how many are on each level, and how many are types: "29 on GF, 8 on FF
    and 6 type(s)"."""
    on: Counter[str] = Counter()
    for key in ENTITY_KEYS:
        for e in model.get(key) or []:
            if isinstance(e, dict) and str(e.get("id")) in ids:
                on[str(e.get("level"))] += 1
    order = {str(lv.get("id")): i for i, lv in enumerate(model.get("levels") or [])}
    parts = [f"{on[lv]} on {lv}" for lv in sorted(on, key=lambda x: order.get(x, len(order)))]
    types = sum(
        1
        for key in TYPE_KEYS
        for t in model.get(key) or []
        if isinstance(t, dict) and str(t.get("tag")) in ids
    )
    if types:
        parts.append(f"{types} type(s)")
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)


def given_by(store: Store, pid: str, did: str) -> set[str]:
    """The entries (ids, and tags of types) of the model whose place is on this drawing."""
    ids = entity_ids(store.model(pid))
    return {
        entity
        for entity, at in store.evidence(pid).items()
        if entity in ids and isinstance(at, dict) and at.get("drawing") == did
    }


def needs_asking(store: Store, pid: str, did: str, levels: set[str]) -> bool:
    """Whether applying the drawing (again) to these levels is for a person to decide: an entry
    there whose drawing is not known would be replaced, or the drawing was never applied there
    and another one was, or another floor was repeated there (they may show the same rooms)."""
    owner = owners(store, pid)
    found = set()
    for entries in store.model(pid).values():
        for e in entries if isinstance(entries, list) else []:
            if not isinstance(e, dict) or e.get("level") not in levels:
                continue
            if e.get("provenance") in DRAWING_PROVENANCE:
                found.add(owner.get(str(e.get("id"))))
            elif e.get("copy_of"):
                found.add("a copy of no drawing")
    return None in found or bool(found and did not in found)


#: Lists whose entries stand on the level a drawing is applied to (columns may stand on another).
_ON_LEVEL = ("rooms", "openings", "walls", "external_faces", "footings", "frame_beams", "slabs")
#: Lists of what a drawing places.
PLACED_KEYS = (*_ON_LEVEL, "columns")


def applications(
    entry: dict[str, Any], model: dict[str, Any], owner: dict[str, str]
) -> list[dict[str, Any]]:
    """How a drawing stands on every level it was applied to, in the model's order of levels: the
    record kept when it was applied there last (``applied`` for the latest level,
    ``applied_also`` for the others) and ``left``, how many entries read from it are on that level
    now (``owner``: ``owners``).

    Older projects recorded the latest level only: the others are known by the entries read from
    the drawing there. What reading those came from is not, only that it is no later than the
    latest one's (``no_later_than``)."""
    last = entry.get("applied") or ({"level": entry["level"]} if entry.get("level") else {})
    records = dict(entry.get("applied_also") or {})
    if last:
        records[last["level"]] = last
    left: Counter[tuple[str, str]] = Counter()
    for key in PLACED_KEYS:
        for e in model.get(key) or []:
            if isinstance(e, dict) and owner.get(str(e.get("id"))) == entry["id"]:
                left[("columns" if key == "columns" else "", str(e.get("level")))] += 1
    for kind, level in left:
        if not kind and level not in records:
            records[level] = {"no_later_than": last.get("reading")}
    order = {lv.get("id"): i for i, lv in enumerate(model.get("levels") or [])}
    return [
        {
            **records[level],
            "level": level,
            "left": left[("", level)]
            + left[("columns", records[level].get("columns_level") or level)],
        }
        for level in sorted(records, key=lambda x: order.get(x, len(order)))
    ]


def applied_levels(entry: dict[str, Any]) -> list[str]:
    """The levels a drawing is recorded as applied to, the latest first (``applications`` also
    finds those an older project did not record)."""
    last = (entry.get("applied") or {}).get("level") or entry.get("level")
    return [*([last] if last else []), *(entry.get("applied_also") or {})]


def apply_again(store: Store, pid: str, did: str, level: str) -> Draft:
    """Applies a drawing to ``level`` as it was applied before (a structural drawing's columns
    level and bars as recorded): its own earlier entries are replaced, values set by hand kept as
    always, and another drawing's stay. ``DraftConflict`` where a person has to decide
    (``needs_asking``)."""
    with store.changing(pid):
        return _apply_again(store, pid, did, level)


def _apply_again(store: Store, pid: str, did: str, level: str) -> Draft:
    before = applications(store.drawing_entry(pid, did), store.model(pid), owners(store, pid))
    applied: dict[str, Any] = next((a for a in before if a["level"] == level), {})
    if store.extraction(pid, did).kind == "structural" and applied and "bars" not in applied:
        raise NotAgain(
            "how this structural drawing was applied is not recorded: apply it on the Drawings tab"
        )
    columns = applied.get("columns_level")
    if columns is None and applied and _has_columns(store, pid, did, level):
        # Left to the drawing, and they went there. With columns on other levels by now, those of
        # a framing plan would be taken for the storey below's, and left as they were.
        columns = level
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


def _has_columns(store: Store, pid: str, did: str, level: str) -> bool:
    owner = owners(store, pid)
    return any(
        isinstance(c, dict) and c.get("level") == level and owner.get(str(c.get("id"))) == did
        for c in store.model(pid).get("columns") or []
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
    with store.changing(pid):
        return _apply(store, pid, did, level, replace, columns_level, bars)


def _apply(
    store: Store,
    pid: str,
    did: str,
    level: str,
    replace: bool,
    columns_level: str | None,
    bars: bool,
) -> Draft:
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
    owner = owners(store, pid)
    others = {k: names[of] for k, of in owner.items() if of != did}
    records = {a["level"]: a for a in applications(entry, store.model(pid), owner)}
    elsewhere = {
        on: {k: v for k, v in a.items() if k not in ("level", "left")}
        for on, a in records.items()
        if on != level
    }
    same_reading = records.get(level, {}).get("reading") == extraction.fingerprint()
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
            same_reading=same_reading,
        )
    else:
        draft = apply_extraction(
            store.model(pid),
            extraction,
            level,
            replace=replace,
            previous_evidence=before,
            others=others,
            same_reading=same_reading,
        )
    store.save_model(pid, draft.model, reason=f"drawing applied to {level}: {entry['filename']}")
    # What was applied: the check before issue finds a drawing read again since, on every level.
    placed = {
        e.get("id")
        for key in PLACED_KEYS
        for e in draft.model.get(key) or []
        if e.get("id") in draft.evidence
    }
    applied = {
        "level": level,
        "revision": int(entry.get("revision", 1)),
        "reading": extraction.fingerprint(),
        "at": datetime.now().replace(microsecond=0).isoformat(timespec="seconds"),
        "entries": len(placed),
    }
    if extraction.kind == "structural":
        # How it was applied, so that applying it again (the Check tab's fix) does the same.
        applied.update(columns_level=columns_level, bars=bars)
    store.update_drawing(pid, did, level=level, applied=applied, applied_also=elsewhere)
    ids = entity_ids(draft.model)
    evidence = {k: v for k, v in store.evidence(pid).items() if k in ids}
    page = entry.get("page", 0)
    for key, boxes in draft.evidence.items():
        evidence[key] = {"drawing": did, "page": page, "boxes": boxes}
    store.save_evidence(pid, evidence)
    return draft
