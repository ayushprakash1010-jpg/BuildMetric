"""Assisted raster/scanned drawings and on-demand local crop OCR (M10i)."""

from __future__ import annotations

import struct
import zlib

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


def _image_at_dpi(fmt: str, width: int, height: int, dpi: int) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pix.clear_with(250)
    pix.set_dpi(dpi, dpi)
    return pix.tobytes(fmt)


def _png_header_only(width: int, height: int, dpi: int) -> bytes:
    """A tiny PNG whose header declares ``width`` x ``height`` RGB pixels at ``dpi``: what a
    decompression bomb looks like before anything is decoded."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    per_metre = round(dpi / 0.0254)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"pHYs", struct.pack(">IIB", per_metre, per_metre, 1))
        + chunk(b"IDAT", zlib.compress(b"\x00" * 16))
        + chunk(b"IEND", b"")
    )


def test_pixel_limit_counts_pixels_not_page_points(monkeypatch, tmp_path, capsys):
    """Audit 2026-12-10: MAX_RASTER_PIXELS was compared with the page size in points
    (pixels x 72 / DPI), so an image declaring a high DPI passed whatever its pixels."""
    png = _image_at_dpi("png", 4000, 3000, 600)
    # 4000 x 3000 = 12,000,000 pixels; the page is 4000 x 72 / 600 = 480 pt by
    # 3000 x 72 / 600 = 360 pt, 172,800 "points squared": what the old check compared.
    doc = pymupdf.open(stream=png, filetype="png")
    assert (doc[0].rect.width, doc[0].rect.height) == (480, 360)
    assert raster.image_pixels(doc) == (4000, 3000, 12_000_000)
    doc.close()

    monkeypatch.setattr(raster, "MAX_RASTER_PIXELS", 5_000_000)
    with pytest.raises(raster.RasterError, match=r"4000x3000 pixels; the largest .* 5,000,000"):
        raster.image_to_pdf(png, "scan.png")
    monkeypatch.setattr(raster, "MAX_RASTER_PIXELS", 12_000_000)  # exactly at the limit: taken
    assert raster.image_to_pdf(png, "scan.png")[0].startswith(b"%PDF")

    # JPEG: 1200 x 900 = 1,080,000 pixels at 300 DPI (a 288 x 216 pt page).
    jpg = _image_at_dpi("jpg", 1200, 900, 300)
    monkeypatch.setattr(raster, "MAX_RASTER_PIXELS", 1_000_000)
    with pytest.raises(raster.RasterError, match="1200x900 pixels"):
        raster.image_to_pdf(jpg, "photo.jpg")

    # The upload route and the CLI refuse it the same way, storing nothing.
    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "Big scan"}).json()["id"]
    resp = client.post(
        f"/api/projects/{pid}/drawings", files={"file": ("scan.png", png, "image/png")}
    )
    assert resp.status_code == 400 and "4000x3000 pixels" in resp.json()["detail"]
    assert client.get(f"/api/projects/{pid}").json()["meta"].get("drawings", []) == []
    image = tmp_path / "scan.png"
    image.write_bytes(png)
    assert main(["extract", str(image)]) != 0
    assert "4000x3000 pixels" in capsys.readouterr().err
    assert not (tmp_path / "scan.scan.pdf").exists()


def test_a_decompression_bomb_is_refused_from_its_header_before_decoding(monkeypatch):
    """A 200-byte PNG declaring 20,000 x 20,000 pixels at 1200 DPI: 400,000,000 pixels (1.2 GB
    decoded as RGB) on a page of only 1200 x 1200 pt. Refused under the default limit
    (80,000,000) from the header, before any conversion is attempted."""
    bomb = _png_header_only(20_000, 20_000, 1200)
    assert len(bomb) < 300

    def never(*_a, **_k):
        raise AssertionError("the image must not be converted (decoded)")

    monkeypatch.setattr(pymupdf.Document, "convert_to_pdf", never)
    with pytest.raises(raster.RasterError, match=r"20000x20000 pixels; .* 80,000,000"):
        raster.image_to_pdf(bomb, "bomb.png")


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


@pytest.mark.parametrize(
    ("heading", "row", "width", "height", "warned"),
    [
        ("MARK SIZE (H X W)", "W1 1200X1500", 1500, 1200, False),
        ("MARK HEIGHT x WIDTH", "W1 1200X1500", 1500, 1200, False),
        ("MARK SIZE (W X H)", "W1 1500X1200", 1500, 1200, False),
        (None, "W1 1500X1200", 1500, 1200, True),  # nothing says which is the width
        ("MARK SIZE", "W1 1500X1200", 1500, 1200, True),
    ],
)
def test_crop_ocr_reads_sizes_in_the_order_the_heading_gives(
    tmp_path, heading, row, width, height, warned
):
    scan_pdf = tmp_path / "schedule_scan.pdf"
    scan_pdf.write_bytes(raster.image_to_pdf(_png_bytes(600, 400), "schedule.png")[0])

    class _Reader:
        name = "Fake Tesseract"

        def read_region(self, png: bytes, *, psm: int = 6):
            head = [((5, 5, 200, 22), heading, 95.0)] if heading else []
            return [*head, ((5, 40, 200, 58), row, 95.0)]

    res = ocr.read_crop(scan_pdf, 0, (20.0, 20.0, 200.0, 150.0), reader=_Reader(), mode="schedule")
    (found,) = res.proposals["schedule_rows"]
    assert (found["tag"], found["width_mm"], found["height_mm"]) == ("W1", width, height)
    assert any("which number of a size is the width" in w for w in res.warnings) is warned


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
