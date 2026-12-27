"""Drawing revisions (M7c-2): a revised file in place of a drawing's, the one before archived,
with what was set on it carried over; and the archived revisions."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from buildmetric.app.auth import need
from buildmetric.app.reading import (
    applications,
    extract_with_entry,
    owners,
    read_with,
    reading_fields,
)
from buildmetric.app.routes.common import download
from buildmetric.app.routes.context import Context
from buildmetric.app.routes.drawings import MIN_REGION_PT, describe_scale, looks_like_dxf
from buildmetric.app.store import NotFound
from buildmetric.drawing.dwg import DwgError, dwg_to_pdf, is_dwg
from buildmetric.drawing.dxf import DxfError, convert_dxf
from buildmetric.drawing.pdf import open_page
from buildmetric.drawing.raster import RasterError, image_to_pdf, is_image


def register(app: FastAPI, ctx: Context) -> None:
    """Uploading a revised drawing, and its archived revisions."""
    store = ctx.store

    @app.post("/api/projects/{pid}/drawings/{did}/revision", dependencies=[need("project.edit")])
    def upload_drawing_revision(
        pid: str,
        did: str,
        file: Annotated[UploadFile, File()],
        page: Annotated[int | None, Form()] = None,
        note: Annotated[str | None, Form()] = None,
    ) -> dict[str, Any]:
        """Uploads a revised PDF or DXF for an existing drawing. Archives the previous revision
        non-destructively, carries over level, kind, layer roles, scale, region, boundaries and
        edits, reads the new file before changing anything stored (so an invalid file never drops
        the current drawing), and reports which edits no longer match."""
        entry = store.drawing_entry(pid, did)
        data = ctx.read_upload(file)
        filename = file.filename or "drawing"
        is_dxf = looks_like_dxf(filename, data)
        dwg_file = (not is_dxf) and is_dwg(filename, data)
        img_file = (
            (not is_dxf)
            and (not dwg_file)
            and (not data.startswith(b"%PDF"))
            and is_image(filename, data) is not None
        )
        if not is_dxf and not dwg_file and not img_file and not data.startswith(b"%PDF"):
            raise HTTPException(
                400,
                "upload a PDF exported from CAD, a DXF, a DWG, or a scanned PNG/JPEG/TIFF image",
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_pdf = Path(tmpdir) / "revision.pdf"
            source_bytes: bytes | None = None
            extra_meta: dict[str, Any] = {}
            known_ratio: float | None = None
            if is_dxf:
                if page is not None and page != 1:
                    raise HTTPException(400, "a DXF converts to 1 page")
                try:
                    pdf_bytes, info = convert_dxf(data)
                except DxfError as exc:
                    raise HTTPException(400, str(exc)) from exc
                source_bytes = data
                known_ratio = info.ratio if info.exact else None
                extra_meta = {"format": "dxf", "known_ratio": known_ratio, "dxf": info.model_dump()}
                target_page = 0
            elif dwg_file:
                if page is not None and page != 1:
                    raise HTTPException(400, "a DWG converts to 1 page")
                try:
                    pdf_bytes, dxf_bytes, info, conv_name = dwg_to_pdf(data, filename)
                except (DwgError, DxfError) as exc:
                    raise HTTPException(400, str(exc)) from exc
                source_bytes = dxf_bytes
                known_ratio = info.ratio if info.exact else None
                extra_meta = {
                    "format": "dwg",
                    "converter": conv_name,
                    "known_ratio": known_ratio,
                    "dxf": info.model_dump(),
                }
                target_page = 0
            elif img_file:
                if page is not None and page != 1:
                    raise HTTPException(400, "a scanned image converts to 1 page")
                try:
                    pdf_bytes, img_fmt = image_to_pdf(data, filename)
                except RasterError as exc:
                    raise HTTPException(400, str(exc)) from exc
                extra_meta = {"format": "raster", "image_format": img_fmt}
                target_page = 0
            else:
                pdf_bytes = data
                target_page = -1
            tmp_pdf.write_bytes(pdf_bytes)

            try:
                doc, _ = open_page(tmp_pdf, 0)
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(400, f"could not read the PDF: {exc}") from exc
            try:
                page_count = doc.page_count
            finally:
                doc.close()

            if target_page < 0:
                if page is not None:
                    if not 1 <= page <= page_count:
                        raise HTTPException(
                            400, f"page {page} does not exist (the PDF has {page_count} page(s))"
                        )
                    target_page = page - 1
                else:
                    old_page = int(entry.get("page", 0))
                    if old_page < page_count:
                        target_page = old_page
                    elif page_count == 1:
                        target_page = 0
                    else:
                        raise HTTPException(
                            400,
                            f"page {old_page + 1} does not exist (the PDF has {page_count} "
                            "page(s)); pass page= to choose one",
                        )

            try:
                doc, pg = open_page(tmp_pdf, target_page)
                try:
                    width_pt, height_pt = pg.rect.width, pg.rect.height
                finally:
                    doc.close()
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(400, f"could not read the PDF: {exc}") from exc

            region = entry.get("region")
            boundaries = entry.get("boundaries")
            region_dropped = False
            if region is not None:
                x0, x1 = sorted(
                    (max(0.0, min(region[0], width_pt)), max(0.0, min(region[2], width_pt)))
                )
                y0, y1 = sorted(
                    (max(0.0, min(region[1], height_pt)), max(0.0, min(region[3], height_pt)))
                )
                if x1 - x0 < MIN_REGION_PT or y1 - y0 < MIN_REGION_PT:
                    region = None
                    boundaries = []
                    region_dropped = True
                else:
                    region = [round(v, 2) for v in (x0, y0, x1, y1)]

            try:
                extraction = extract_with_entry(
                    tmp_pdf,
                    entry,
                    target_page,
                    filename=filename,
                    known_ratio=known_ratio,
                    units=(extra_meta.get("dxf") or {}).get("units"),
                    region=region,
                    boundaries=boundaries,
                    transcribed=[],
                    paper_title=(extra_meta.get("dxf") or {}).get("title_block"),
                )
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(400, f"could not read the drawing: {exc}") from exc

        updates = {**extra_meta, **reading_fields(target_page, extraction)}
        # Rows transcribed by AI from the old revision, and a look at an old scan, do not hold
        # for the new one: the schedule may have changed. Prepare again to read it.
        dropped_rows = len(entry.get("ai_rows") or [])
        updates["ai_rows"] = []
        if region_dropped:
            updates["region"] = None
            updates["boundaries"] = []
        elif region is not None:
            updates["region"] = region
        with store.changing(pid):
            now = store.drawing_entry(pid, did)
            if read_with(now) != read_with(entry) or now.get("page") != entry.get("page"):
                raise HTTPException(
                    409,
                    "The drawing was changed while the new file was read (an edit, its scale, its "
                    "page or another revision). Nothing was replaced: upload the file again.",
                )
            updated = store.revise_drawing(
                pid,
                did,
                filename,
                pdf_bytes,
                source=source_bytes,
                extraction=extraction,
                updates=updates,
                note=(note.strip()[:300] if note and note.strip() else None),
            )
        results = extraction.edit_results
        lost = [r.model_dump(mode="json") for r in results if r.found < r.of]
        profile = entry.get("profile") or {}
        applied = applications(updated, store.model(pid), owners(store, pid))
        levels = [a["level"] for a in applied if a["left"] or not a.get("entries")]
        carried = {
            "kind": extraction.kind,
            "scale": describe_scale(entry.get("scale")),
            "profile_layers": sum(1 for k in profile if k in extraction.layer_profile),
            "region": region is not None,
            "region_dropped": region_dropped,
            "boundaries": len(boundaries or []),
            "level": updated.get("level"),
            "levels": levels,
            "edits_total": len(results),
            "edits_applied": sum(1 for r in results if r.found >= r.of),
            "lost_edits": lost,
            "ai_rows_dropped": dropped_rows,
        }
        old_rev = len(updated.get("revisions") or [])
        details = [f"rev {old_rev} -> rev {updated['revision']}: {updated['filename']}"]
        if levels:
            details.append(f"applied before to {', '.join(levels)} (apply again to update model)")
        if lost:
            details.append(
                f"{len(lost)} edit(s) no longer apply: {', '.join(r['id'] for r in lost)}"
            )
        if region_dropped:
            details.append("plan region dropped (outside the revised sheet size)")
        if dropped_rows:
            details.append(
                f"{dropped_rows} schedule row(s) transcribed by AI not carried (prepare again)"
            )
        store.audit(pid, "drawing revision uploaded", details)
        return {
            "entry": updated,
            "extraction": extraction.model_dump(mode="json"),
            "carried": carried,
        }

    @app.get(
        "/api/projects/{pid}/drawings/{did}/revisions/{rev}", dependencies=[need("project.read")]
    )
    def drawing_revision(pid: str, did: str, rev: int) -> dict[str, Any]:
        entry = store.drawing_entry(pid, did)
        archived = next((r for r in entry.get("revisions") or [] if r.get("revision") == rev), None)
        if archived is None:
            raise NotFound(f"revision {rev} of drawing {did}")
        return {
            "revision": archived,
            "extraction": store.revision_extraction(pid, did, rev).model_dump(mode="json"),
        }

    @app.get(
        "/api/projects/{pid}/drawings/{did}/revisions/{rev}/file",
        dependencies=[need("project.read")],
    )
    def drawing_revision_file(pid: str, did: str, rev: int) -> Response:
        entry = store.drawing_entry(pid, did)
        archived = next((r for r in entry.get("revisions") or [] if r.get("revision") == rev), None)
        if archived is None:
            raise NotFound(f"revision {rev} of drawing {did}")
        data = store.revision_bytes(pid, did, rev, ".pdf")
        return download(data, "application/pdf", archived["filename"])
