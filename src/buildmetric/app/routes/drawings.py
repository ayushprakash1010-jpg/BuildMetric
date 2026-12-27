"""Drawings: uploading one (PDF, DXF, DWG or a scan), reading it again with other choices, the
edits a person makes on it, and applying it to a level. Reading proposes model entries only."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from buildmetric.app.auth import need
from buildmetric.app.reading import (
    MAX_EDITS,
    NotAgain,
    NotApplicable,
    apply_again,
    given_by,
    read_drawing,
    shares,
)
from buildmetric.app.reading import apply_drawing as apply_stored_drawing
from buildmetric.app.reading import entity_ids as _entity_ids
from buildmetric.app.reading import title as drawing_title
from buildmetric.app.routes.common import Finite
from buildmetric.app.routes.context import Context
from buildmetric.app.store import NotFound, Store
from buildmetric.drawing import DraftConflict, render_png
from buildmetric.drawing.dwg import DwgError, dwg_to_pdf, is_dwg
from buildmetric.drawing.dxf import DxfError, convert_dxf
from buildmetric.drawing.layers import ROLES
from buildmetric.drawing.ocr import OcrError, read_crop
from buildmetric.drawing.raster import RasterError, image_to_pdf, is_image
from buildmetric.drawing.scale import PT_TO_PAPER_MM, check_ratio, ratio_from_points
from buildmetric.geometry.edits import describe as describe_edit
from buildmetric.geometry.models import DrawingEdit
from buildmetric.inputs import validate_model_data

MAX_PAGES_PER_UPLOAD = 60


class ApplyDrawing(BaseModel):
    level: str
    #: A person was asked (the 409 without it says what goes and what stays): the entries read
    #: from this drawing before are replaced, never those of the project's other drawings.
    replace: bool = False
    #: Optional level id for columns shown on a framing plan ("" skips columns).
    columns_level: str | None = None
    #: Structural drawings: draft bar groups from the schedules' reinforcement.
    bars: bool = True
    #: Applied again as it was applied before (``reading.apply_again``): its own earlier entries
    #: replaced, never another drawing's; a 409 where a person has to decide. ``replace``,
    #: ``columns_level`` and ``bars`` unused.
    again: bool = False


class ScaleChoice(BaseModel):
    """How the scale of one drawing page is set.

    auto: the units a DXF states, else the dimension text. dimensions: the dimension text even
    when a DXF states units (the units were set wrongly in CAD). points: two points on the page
    (``paper_pt`` apart) that are ``real_mm`` apart in the building. ratio: typed by a human,
    e.g. 100 for a sheet plotted exactly at its stated 1:100.
    """

    source: Literal["auto", "dimensions", "points", "ratio"]
    paper_pt: float | None = Field(default=None, gt=0)
    real_mm: float | None = Field(default=None, gt=0)
    ratio: float | None = Field(default=None, gt=0)


class ReadOptions(BaseModel):
    #: 1-based page; None keeps the current page.
    page: int | None = None
    #: Layer -> role overrides; None keeps the stored ones.
    profile: dict[str, str] | None = None
    #: A new scale choice; None keeps the stored one.
    scale: ScaleChoice | None = None
    #: Lines a person drew across open sides of spaces (x0, y0, x1, y1 in page points); None
    #: keeps the stored ones, an empty list removes them.
    boundaries: list[tuple[Finite, Finite, Finite, Finite]] | None = Field(
        default=None, max_length=500
    )
    #: The part of the page to read (x0, y0, x1, y1 in page points): one plan cropped out of a
    #: sheet of several. An empty list reads the whole page again; None keeps the stored one.
    region: list[Finite] | None = Field(default=None, max_length=4)
    #: How to read the drawing (architectural, structural, or elevation);
    #: None keeps the stored kind.
    kind: Literal["architectural", "structural", "elevation"] | None = None


class OcrCropRequest(BaseModel):
    model_config = {"extra": "forbid"}

    box: tuple[Finite, Finite, Finite, Finite]
    mode: Literal["text", "room", "schedule"] = "text"


def register(app: FastAPI, ctx: Context) -> None:
    """A project's drawings."""
    store = ctx.store

    @app.post("/api/projects/{pid}/drawings", status_code=201, dependencies=[need("project.edit")])
    def upload_drawing(
        pid: str,
        file: Annotated[UploadFile, File()],
        page: Annotated[int, Form()] = 1,
        pages: Annotated[str | None, Form()] = None,
    ) -> dict[str, Any]:
        """Uploads a PDF (one page, a list such as "1,3-5", or "all") or a DXF."""
        store.meta(pid)
        data = ctx.read_upload(file)
        filename = file.filename or "drawing"
        if looks_like_dxf(filename, data):
            return _upload_dxf(store, pid, filename, data)
        if is_dwg(filename, data):
            return _upload_dwg(store, pid, filename, data)
        if not data.startswith(b"%PDF") and is_image(filename, data) is not None:
            return _upload_raster(store, pid, filename, data)
        if not data.startswith(b"%PDF"):
            raise HTTPException(
                400,
                "upload a PDF exported from CAD, a DXF, a DWG, or a scanned PNG/JPEG/TIFF image",
            )
        did = store.add_drawing(pid, filename, data)
        wanted = (pages or str(page)).strip().lower()
        try:
            first_page = 0 if wanted == "all" else _page_list(wanted)[0] - 1
            first = read_drawing(store, pid, did, first_page)
        except (ValueError, RuntimeError) as exc:  # pymupdf raises RuntimeError subclasses
            store.delete_drawing(pid, did)
            raise HTTPException(400, f"could not read the PDF: {exc}") from exc
        count = first["extraction"]["page_count"]
        rest = range(2, count + 1) if wanted == "all" else _page_list(wanted)[1:]
        added, failed = [first["entry"]], []
        for number in list(rest)[: MAX_PAGES_PER_UPLOAD - 1]:
            if not 1 <= number <= count:
                failed.append(f"page {number}: the PDF has {count} page(s)")
                continue
            other = store.add_drawing(pid, filename, data, shares=did)
            try:
                added.append(read_drawing(store, pid, other, number - 1)["entry"])
            except (ValueError, RuntimeError) as exc:
                store.delete_drawing(pid, other)
                failed.append(f"page {number}: {exc}")
        store.audit(pid, "drawing uploaded", f"{filename}: {len(added)} page(s)")
        return {**first, "added": added, "failed": failed}

    @app.post("/api/projects/{pid}/drawings/{did}/read", dependencies=[need("project.edit")])
    def reread_drawing(
        pid: str,
        did: str,
        page: Annotated[int | None, Query()] = None,
        options: Annotated[ReadOptions | None, Body()] = None,
    ) -> dict[str, Any]:
        with store.changing(pid):
            entry = store.drawing_entry(pid, did)
            options = options or ReadOptions()
            number = options.page or page
            if options.profile is not None:
                bad = sorted({role for role in options.profile.values() if role not in ROLES})
                if bad:
                    raise HTTPException(400, f"unknown layer role(s): {', '.join(bad)}")
                store.update_drawing(pid, did, profile=options.profile)
                store.audit(pid, "layer roles changed", f"{entry['filename']}")
            if options.kind is not None and options.kind != entry.get("kind", "architectural"):
                store.update_drawing(pid, did, kind=options.kind)
                store.audit(pid, "drawing kind set", f"{entry['filename']}: read as {options.kind}")
            if options.scale is not None:
                choice = _scale_choice(options.scale)
                store.update_drawing(pid, did, scale=choice)
                store.audit(
                    pid, "drawing scale set", f"{entry['filename']}: {describe_scale(choice)}"
                )
            target = number - 1 if number else entry.get("page", 0)
            page_changed = target != entry.get("page", 0)
            region = entry.get("region")
            if options.region is not None:
                region = _region(options.region, store, pid, did) if options.region else None
            elif page_changed:
                region = None  # a region of one page means nothing on another
            region_changed = region != entry.get("region")
            if region_changed:
                store.update_drawing(pid, did, region=region)
                what = "plan region set" if region else "plan region removed (whole page read)"
                if region:
                    where = "x0, y0, x1, y1 = " + ", ".join(f"{v:.1f}" for v in region)
                else:
                    where = "asked for" if options.region is not None else "page changed"
                store.audit(pid, what, f"{entry['filename']}: {where}")
            if options.boundaries is not None:
                store.update_drawing(pid, did, boundaries=[list(b) for b in options.boundaries])
                store.audit(
                    pid,
                    "boundary lines set",
                    f"{entry['filename']}: {len(options.boundaries)} line(s)",
                )
            elif (page_changed or region_changed) and entry.get("boundaries"):
                # Lines drawn for one page or plan region mean nothing on another.
                why = "page changed" if page_changed else "plan region changed"
                store.update_drawing(pid, did, boundaries=[])
                store.audit(pid, "boundary lines removed", f"{entry['filename']}: {why}")
            if page_changed and entry.get("edits"):
                # Edits made on one page mean nothing on another (a region of the same page keeps
                # them: they are at page points).
                store.update_drawing(pid, did, edits=[])
                store.audit(pid, "drawing edits removed", f"{entry['filename']}: page changed")
        try:
            return read_drawing(store, pid, did, target if page_changed else None)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, f"could not read the drawing: {exc}") from exc

    @app.post("/api/projects/{pid}/drawings/{did}/copy", dependencies=[need("project.edit")])
    def copy_drawing(pid: str, did: str) -> dict[str, Any]:
        """Another reading of the same page, for another plan on a sheet of several: it shares
        the file, the page, the layer roles and the scale, and starts with the whole page (crop
        it to its plan) and no boundary lines."""
        entry = store.drawing_entry(pid, did)
        keep = {k: entry[k] for k in _COPIED_FIELDS if k in entry}
        other = store.add_drawing(
            pid, entry["filename"], b"", shares=entry.get("file", did), **keep
        )
        page = entry.get("page", 0)
        try:
            result = read_drawing(store, pid, other)
        except (ValueError, RuntimeError) as exc:
            store.delete_drawing(pid, other)
            raise HTTPException(400, f"could not read the drawing: {exc}") from exc
        store.audit(
            pid, "drawing copied", f"{entry['filename']} page {page + 1}: another plan on it"
        )
        return result

    @app.post("/api/projects/{pid}/drawings/{did}/edits", dependencies=[need("project.edit")])
    def add_edit(pid: str, did: str, edit: Annotated[DrawingEdit, Body()]) -> dict[str, Any]:
        """Stores an edit made on the drawing (a space named, an opening tagged, a wall drawn)
        and reads the drawing again with it. Edits are kept with the drawing, at page points,
        and applied on every reading until removed."""
        with store.changing(pid):
            entry = store.drawing_entry(pid, did)
            edits = list(entry.get("edits") or [])
            if len(edits) >= MAX_EDITS:
                raise HTTPException(400, f"a drawing keeps at most {MAX_EDITS} edits")
            numbers = [int(e["id"][1:]) for e in edits if str(e.get("id", ""))[1:].isdigit()]
            edit.id = f"E{max(numbers, default=0) + 1}"
            edits.append(edit.model_dump(mode="json"))
            store.update_drawing(pid, did, edits=edits)
            store.audit(
                pid, "drawing edited", f"{entry['filename']}: {edit.id}: {describe_edit(edit)}"
            )
        try:
            return read_drawing(store, pid, did)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, f"could not read the drawing: {exc}") from exc

    @app.delete(
        "/api/projects/{pid}/drawings/{did}/edits/{eid}", dependencies=[need("project.edit")]
    )
    def remove_edit(pid: str, did: str, eid: str) -> dict[str, Any]:
        with store.changing(pid):
            entry = store.drawing_entry(pid, did)
            edits = list(entry.get("edits") or [])
            kept = [e for e in edits if e.get("id") != eid]
            if len(kept) == len(edits):
                raise NotFound(f"edit {eid}")
            store.update_drawing(pid, did, edits=kept)
            store.audit(pid, "drawing edit removed", f"{entry['filename']}: {eid}")
        try:
            return read_drawing(store, pid, did)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, f"could not read the drawing: {exc}") from exc

    @app.post("/api/projects/{pid}/drawings/{did}/ocr", dependencies=[need("project.edit")])
    def ocr_crop(pid: str, did: str, body: Annotated[OcrCropRequest, Body()]) -> dict[str, Any]:
        """Runs local Tesseract OCR on one user-selected crop box and returns proposals only."""
        entry = store.drawing_entry(pid, did)
        box = (
            float(body.box[0]),
            float(body.box[1]),
            float(body.box[2]),
            float(body.box[3]),
        )
        with store.drawing_file(pid, did) as path:
            try:
                result = read_crop(path, int(entry.get("page", 0)), box, mode=body.mode)
            except (OcrError, ValueError, RuntimeError) as exc:
                raise HTTPException(400, str(exc)) from exc
        store.audit(
            pid,
            "crop ocr",
            f"{entry['filename']}: {body.mode}: {len(result.lines)} line(s) proposed",
        )
        return result.model_dump(mode="json")

    @app.delete(
        "/api/projects/{pid}/drawings/{did}", status_code=204, dependencies=[need("project.edit")]
    )
    def delete_drawing(pid: str, did: str, confirm: bool = False) -> Response:
        """A drawing that gave entries of the model is deleted with ``confirm`` only."""
        with store.changing(pid):
            entry = store.drawing_entry(pid, did)
            given = shares(store.model(pid), given_by(store, pid, did))
            if given and not confirm:
                raise HTTPException(
                    409,
                    f"{drawing_title(entry)} gave entries of the model ({given}). They stay if it "
                    "is deleted, and are measured as before, but nothing shows their place any "
                    "more and they cannot be checked against it. For a new issue of this drawing, "
                    "upload a revision instead.",
                )
            store.delete_drawing(pid, did, title=drawing_title(entry))
            left = [f"stays in the model, read from it: {given}"] if given else []
            store.audit(pid, "drawing deleted", [entry["filename"], *left])
        return Response(status_code=204)

    @app.get("/api/projects/{pid}/drawings/{did}", dependencies=[need("project.read")])
    def drawing(pid: str, did: str) -> dict[str, Any]:
        return {
            "entry": store.drawing_entry(pid, did),
            "extraction": store.extraction(pid, did).model_dump(mode="json"),
        }

    @app.get("/api/projects/{pid}/drawings/{did}/page.png", dependencies=[need("project.read")])
    def drawing_image(pid: str, did: str) -> Response:
        png = store.render(pid, did)
        if png is None:
            entry = store.drawing_entry(pid, did)
            with store.drawing_file(pid, did) as path:
                png = render_png(path, entry.get("page", 0))
            with store.changing(pid):
                now = store.drawing_entry(pid, did)
                same = all(now.get(k) == entry.get(k) for k in ("page", "revision"))
                if same:  # else a revision, or another page, came while this one was drawn
                    store.save_render(pid, did, png)
        return Response(png, media_type="image/png")

    @app.post("/api/projects/{pid}/drawings/{did}/apply", dependencies=[need("project.edit")])
    def apply_drawing(pid: str, did: str, body: ApplyDrawing) -> dict[str, Any]:
        try:
            draft = (
                apply_again(store, pid, did, body.level)
                if body.again
                else apply_stored_drawing(
                    store,
                    pid,
                    did,
                    body.level,
                    replace=body.replace,
                    columns_level=body.columns_level,
                    bars=body.bars,
                )
            )
        except (DraftConflict, NotAgain) as exc:
            raise HTTPException(409, str(exc)) from exc
        except NotApplicable as exc:
            raise HTTPException(400, str(exc)) from exc
        _, problems = validate_model_data(draft.model)
        return {"model": draft.model, "notes": draft.notes, "problems": problems}

    @app.get("/api/projects/{pid}/evidence", dependencies=[need("project.read")])
    def evidence(pid: str) -> dict[str, Any]:
        ids = _entity_ids(store.model(pid))
        return {k: v for k, v in store.places(pid).items() if k in ids}


# -- helpers --------------------------------------------------------------------------------------


def looks_like_dxf(filename: str, data: bytes) -> bool:
    if filename.lower().endswith(".dxf"):
        return True
    head = data[:400]
    return head.startswith(b"AutoCAD Binary DXF") or (
        b"SECTION" in head and (b"HEADER" in head or b"ENTITIES" in head)
    )


def _upload_dxf(store: Store, pid: str, filename: str, data: bytes) -> dict[str, Any]:
    try:
        pdf, info = convert_dxf(data)
    except DxfError as exc:
        raise HTTPException(400, str(exc)) from exc
    did = store.add_drawing(
        pid,
        filename,
        pdf,
        source=data,
        format="dxf",
        known_ratio=info.ratio if info.exact else None,
        dxf=info.model_dump(),
    )
    try:
        first = read_drawing(store, pid, did, 0)
    except (ValueError, RuntimeError) as exc:
        store.delete_drawing(pid, did)
        raise HTTPException(400, f"could not read the converted DXF: {exc}") from exc
    store.audit(pid, "drawing uploaded", f"{filename} (DXF, drawn at 1:{info.ratio:g})")
    return {**first, "added": [first["entry"]], "failed": []}


def _upload_dwg(store: Store, pid: str, filename: str, data: bytes) -> dict[str, Any]:
    try:
        pdf, dxf_bytes, info, conv_name = dwg_to_pdf(data, filename)
    except (DwgError, DxfError) as exc:
        raise HTTPException(400, str(exc)) from exc
    did = store.add_drawing(
        pid,
        filename,
        pdf,
        source=dxf_bytes,
        format="dwg",
        converter=conv_name,
        known_ratio=info.ratio if info.exact else None,
        dxf=info.model_dump(),
    )
    try:
        first = read_drawing(store, pid, did, 0)
    except (ValueError, RuntimeError) as exc:
        store.delete_drawing(pid, did)
        raise HTTPException(400, f"could not read the converted DWG: {exc}") from exc
    store.audit(pid, "drawing uploaded", f"{filename} (DWG via {conv_name}, 1:{info.ratio:g})")
    return {**first, "added": [first["entry"]], "failed": []}


def _upload_raster(store: Store, pid: str, filename: str, data: bytes) -> dict[str, Any]:
    try:
        pdf, img_fmt = image_to_pdf(data, filename)
    except RasterError as exc:
        raise HTTPException(400, str(exc)) from exc
    did = store.add_drawing(
        pid,
        filename,
        pdf,
        format="raster",
        image_format=img_fmt,
    )
    try:
        first = read_drawing(store, pid, did, 0)
    except (ValueError, RuntimeError) as exc:
        store.delete_drawing(pid, did)
        raise HTTPException(400, f"could not read the image: {exc}") from exc
    store.audit(pid, "drawing uploaded", f"{filename} (raster {img_fmt.upper()}, assisted mode)")
    return {**first, "added": [first["entry"]], "failed": []}


#: What a copy of a drawing keeps: how to read the file, not what was drawn on it.
_COPIED_FIELDS = (
    "page",
    "pages",
    "format",
    "converter",
    "image_format",
    "known_ratio",
    "dxf",
    "profile",
    "scale",
    # Schedules are read from the whole page: the rows transcribed on it hold for a copy too.
    "ai_rows",
)

#: The smallest plan region (page points a side, about 7 mm).
MIN_REGION_PT = 20.0


def _region(values: list[float], store: Store, pid: str, did: str) -> list[float]:
    """A region checked against the page: four numbers, inside the page (cut to it), and not
    too small to hold a plan."""
    if len(values) != 4:
        raise HTTPException(400, "a plan region is four numbers: x0, y0, x1, y1 (page points)")
    try:
        page = store.extraction(pid, did)
        width, height = page.width_pt, page.height_pt
    except NotFound:
        width = height = float("inf")
    x0, y0, x1, y1 = values
    x0, x1 = sorted((max(0.0, min(x0, width)), max(0.0, min(x1, width))))
    y0, y1 = sorted((max(0.0, min(y0, height)), max(0.0, min(y1, height))))
    if x1 - x0 < MIN_REGION_PT or y1 - y0 < MIN_REGION_PT:
        raise HTTPException(
            400, f"the plan region must be at least {MIN_REGION_PT:g} points a side on the page"
        )
    return [round(v, 2) for v in (x0, y0, x1, y1)]


def _page_list(spec: str) -> list[int]:
    pages: list[int] = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError(f"pages: '{part}' is not a page number or range")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if a < 1 or b < a or b - a > MAX_PAGES_PER_UPLOAD:
            raise ValueError(f"pages: '{part}' is not a valid range")
        pages += [p for p in range(a, b + 1) if p not in pages]
    if not pages:
        raise ValueError("pages: give a page number, a list such as 1,3-5, or all")
    return pages


def _scale_choice(choice: ScaleChoice) -> dict[str, Any] | None:
    """The scale choice as stored on the drawing entry; None for auto."""
    if choice.source == "auto":
        return None
    if choice.source == "dimensions":
        return {"source": "dimensions"}
    if choice.source == "ratio":
        if choice.ratio is None:
            raise HTTPException(400, "give the scale, e.g. 100 for 1:100")
        try:
            return {"source": "ratio", "ratio": check_ratio(choice.ratio)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if choice.paper_pt is None or choice.real_mm is None:
        raise HTTPException(400, "give the distance between the two points and the known length")
    try:
        ratio = ratio_from_points(choice.paper_pt, choice.real_mm)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "source": "points",
        "ratio": ratio,
        "real_mm": choice.real_mm,
        "paper_mm": round(choice.paper_pt * PT_TO_PAPER_MM, 3),
    }


def describe_scale(choice: dict[str, Any] | None) -> str:
    if choice is None:
        return "automatic (DXF units, else the dimension text)"
    if choice["source"] == "dimensions":
        return "from the dimension text"
    if choice["source"] == "ratio":
        return f"1:{choice['ratio']:g} typed by hand"
    return (
        f"1:{choice['ratio']:.5g} from two points {choice['paper_mm']:g} mm apart on paper, "
        f"{choice['real_mm']:g} mm in the building"
    )
