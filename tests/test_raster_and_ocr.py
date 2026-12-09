"""Assisted raster/scanned drawings and on-demand local crop OCR (M10i)."""

from __future__ import annotations

import pymupdf
import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.app.store import starter_model
from buildmetric.cli import main
from buildmetric.drawing import apply_extraction, extract_drawing, ocr, raster
from buildmetric.geometry.models import AddColumn, AddFooting, AddRoom, AddWall
from tests.drawing_builder import build_plan, scanned


def _png_bytes(width: int = 400, height: int = 300) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pix.clear_with(245)
    return pix.tobytes("png")


def _jpg_bytes(width: int = 320, height: int = 240) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pix.clear_with(240)
    return pix.tobytes("jpg")


def test_raster_image_wrapping_and_corrupt_refusal():
    png = _png_bytes()
    pdf_png, fmt_png = raster.image_to_pdf(png, "scan.png")
    assert fmt_png == "png" and pdf_png.startswith(b"%PDF")

    jpg = _jpg_bytes()
    pdf_jpg, fmt_jpg = raster.image_to_pdf(jpg, "photo.jpeg")
    assert fmt_jpg == "jpeg" and pdf_jpg.startswith(b"%PDF")

    with pytest.raises(raster.RasterError, match="unsupported or corrupted"):
        raster.image_to_pdf(b"not-a-real-png", "bad.png")


def test_scanned_pdf_assisted_tracing_without_automatic_takeoff(tmp_path):
    vector = build_plan(tmp_path / "vector.pdf", with_schedule=False)
    scan = scanned(vector, tmp_path / "scanned.pdf", dpi=72)

    uncalibrated = extract_drawing(scan, 0)
    assert uncalibrated.is_raster is True
    assert uncalibrated.vector_lines == 0
    assert uncalibrated.text_spans == 0
    assert uncalibrated.geometry is None
    assert any("like a scan or an image" in msg for msg in uncalibrated.issues)
    assert any("Calibrate the scale" in msg for msg in uncalibrated.issues)

    # Without geometry edits, even calibrating scale does NOT fabricate rooms or walls.
    calibrated_empty = extract_drawing(scan, 0, manual_ratio=100.0, manual_note="1:100")
    assert calibrated_empty.geometry is None
    assert calibrated_empty.is_raster is True
    assert any("Draw tools" in msg for msg in calibrated_empty.issues)

    # Human calibrates scale AND draws room & wall edits -> deterministic FloorGeometry + draft.
    box_w = 3600.0 / (100.0 * (25.4 / 72.0))
    box_h = 3000.0 / (100.0 * (25.4 / 72.0))
    edits = [
        AddRoom(
            id="E1", box=(40.0, 40.0, round(40.0 + box_w, 2), round(40.0 + box_h, 2)), name="STORE"
        ),
        AddWall(id="E2", a=(40.0, 200.0), b=(140.0, 200.0), thickness_mm=115),
    ]
    traced = extract_drawing(scan, 0, manual_ratio=100.0, manual_note="1:100", edits=edits)
    assert traced.is_raster is True
    assert traced.geometry is not None
    assert len(traced.geometry.spaces) == 1
    assert traced.geometry.spaces[0].name == "STORE"
    assert abs(traced.geometry.spaces[0].length_mm - 3600) <= 5
    assert len(traced.geometry.walls) == 1
    assert not any("No lines found on the wall layers" in msg for msg in traced.issues)

    draft = apply_extraction(starter_model("Scan Test"), traced, "GF")
    assert len(draft.model["rooms"]) == 1
    assert draft.model["rooms"][0]["name"] == "STORE"
    assert len(draft.model["walls"]) == 1
    # Unknown finish / wall height stay unset (never silently invented).
    assert draft.model["walls"][0].get("height_mm") is None


def test_scanned_structural_assisted_edits(tmp_path):
    pdf, _ = raster.image_to_pdf(_png_bytes(500, 400), "footings.png")
    scan_pdf = tmp_path / "footings.pdf"
    scan_pdf.write_bytes(pdf)
    edits = [
        AddFooting(id="E1", box=(20.0, 20.0, 80.0, 60.0), tag="F1"),
        AddColumn(id="E2", box=(40.0, 30.0, 52.0, 42.0), tag="C1"),
    ]
    traced = extract_drawing(
        scan_pdf, 0, kind="structural", manual_ratio=50.0, manual_note="1:50", edits=edits
    )
    assert traced.is_raster is True
    assert traced.structure is not None
    assert len(traced.structure.footings) == 1
    assert traced.structure.footings[0].tag == "F1"
    assert len(traced.structure.columns) == 1


def test_parse_tsv_lines_and_local_crop_ocr(tmp_path):
    tsv = "\n".join(
        [
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
            "5\t1\t1\t1\t1\t1\t10\t12\t60\t18\t92\tBEDROOM",
            "5\t1\t1\t1\t2\t1\t10\t40\t90\t18\t74\t3600X3000",
        ]
    )
    parsed = ocr.parse_tsv_lines(tsv)
    assert len(parsed) == 2
    assert parsed[0][1] == "BEDROOM" and parsed[0][2] == 92.0
    assert parsed[1][1] == "3600X3000" and parsed[1][2] == 74.0

    scan_pdf = tmp_path / "room_scan.pdf"
    pdf_bytes, _ = raster.image_to_pdf(_png_bytes(600, 400), "room.png")
    scan_pdf.write_bytes(pdf_bytes)

    class _FakeReader:
        name = "Fake Tesseract 5.3 (local)"

        def read(self, crops):  # pragma: no cover - read_region used cleanly
            return []

        def read_region(self, png: bytes, *, psm: int = 6):
            assert png.startswith(b"\x89PNG")
            assert psm == 6
            return parsed

    res = ocr.read_crop(scan_pdf, 0, (50.0, 50.0, 200.0, 150.0), reader=_FakeReader(), mode="room")
    assert res.engine == "Fake Tesseract 5.3 (local)"
    assert res.low_confidence is True  # 74 < 80 triggers caution flag
    assert res.min_confidence == 74.0
    assert [ln.text for ln in res.lines] == ["BEDROOM", "3600X3000"]
    assert res.proposals["rooms"][0]["name"] == "BEDROOM"
    assert res.proposals["rooms"][0]["length_mm"] == 3600
    assert res.proposals["rooms"][0]["breadth_mm"] == 3000

    with pytest.raises(ValueError, match="4 x 4"):
        ocr.read_crop(scan_pdf, 0, (10.0, 10.0, 11.0, 11.0), reader=_FakeReader())


def test_api_image_upload_revision_and_crop_ocr_route(monkeypatch, tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "Raster App Test"}).json()["id"]

    # Corrupt PNG rejected cleanly without creating a drawing entry.
    bad = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("corrupt.png", b"not-png-bytes", "image/png")},
    )
    assert bad.status_code == 400

    # Valid PNG scan uploaded -> raster=True, calibrated, room edit applied, OCR proposals.
    up = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("ground_scan.png", _png_bytes(600, 450), "image/png")},
    )
    assert up.status_code == 201, up.json()
    did = up.json()["entry"]["id"]
    assert up.json()["entry"]["format"] == "raster"
    assert up.json()["entry"]["raster"] is True
    assert up.json()["extraction"]["is_raster"] is True

    # Calibrate scale at 1:100 and trace a room; model stays untouched until /apply.
    client.post(
        f"/api/projects/{pid}/drawings/{did}/read",
        json={"scale": {"source": "ratio", "ratio": 100.0}},
    )
    edited = client.post(
        f"/api/projects/{pid}/drawings/{did}/edits",
        json={"action": "add_room", "box": [20.0, 20.0, 140.0, 100.0], "name": "HALL"},
    )
    assert edited.status_code == 200, edited.json()
    assert len(edited.json()["extraction"]["geometry"]["spaces"]) == 1
    assert client.get(f"/api/projects/{pid}").json()["model"]["rooms"] == []

    # Without local Tesseract, /ocr returns clear 400 error.
    monkeypatch.setattr(ocr, "find_reader", lambda: None)
    missing_ocr = client.post(
        f"/api/projects/{pid}/drawings/{did}/ocr",
        json={"box": [10.0, 10.0, 120.0, 90.0], "mode": "schedule"},
    )
    assert missing_ocr.status_code == 400
    assert "Tesseract" in missing_ocr.json()["detail"]

    # With local reader installed, /ocr returns schedule proposals without altering model.
    class _FakeSchedReader:
        name = "Fake Tesseract Schedule"

        def read(self, crops):
            return []

        def read_region(self, png: bytes, *, psm: int = 6):
            return [((5, 5, 160, 22), "D1 900x2100", 88.5)]

    monkeypatch.setattr(ocr, "find_reader", lambda: _FakeSchedReader())
    res = client.post(
        f"/api/projects/{pid}/drawings/{did}/ocr",
        json={"box": [10.0, 10.0, 120.0, 90.0], "mode": "schedule"},
    )
    assert res.status_code == 200, res.json()
    payload = res.json()
    assert payload["low_confidence"] is False
    assert payload["proposals"]["schedule_rows"][0]["tag"] == "D1"
    assert payload["proposals"]["schedule_rows"][0]["width_mm"] == 900
    assert client.get(f"/api/projects/{pid}").json()["model"]["rooms"] == []

    # Image revision replaces cleanly.
    rev = client.post(
        f"/api/projects/{pid}/drawings/{did}/revision",
        files={"file": ("ground_scan_r2.jpg", _jpg_bytes(600, 450), "image/jpeg")},
        data={"note": "Rescan 300 DPI"},
    )
    assert rev.status_code == 200, rev.json()
    assert rev.json()["entry"]["revision"] == 2
    assert rev.json()["entry"]["image_format"] == "jpeg"


def test_cli_extract_png_scan(capsys, tmp_path):
    scan_png = tmp_path / "sheet.png"
    scan_png.write_bytes(_png_bytes(400, 300))
    assert main(["extract", str(scan_png), "--scale", "1:100"]) == 0
    out = capsys.readouterr().out
    assert "PNG scan wrapped as PDF" in out
    assert (tmp_path / "sheet.scan.pdf").is_file()
