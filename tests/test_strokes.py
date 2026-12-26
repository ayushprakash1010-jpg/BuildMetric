"""Text drawn as lines (SHX fonts), and reading it with a local OCR engine (synthetic drawings;
the engine is a stand-in, or Tesseract with its program replaced)."""

import subprocess

import pymupdf
import pytest

from buildmetric.drawing import extract_drawing, ocr
from buildmetric.drawing.ocr import Crop, Reading, TesseractReader, find_reader
from buildmetric.drawing.pdf import read_page
from buildmetric.drawing.strokes import find_stroke_text
from tests.drawing_builder import build_floor_plan, draw_strokes


def _near(a, b, tol=0.3):
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


@pytest.fixture(scope="module")
def shx(tmp_path_factory):
    """The floor plan with its room labels and tags drawn as lines; the list of strings drawn
    and their boxes."""
    drawn: list = []
    path = build_floor_plan(tmp_path_factory.mktemp("shx") / "shx.pdf", strokes=drawn)
    return path, drawn


@pytest.fixture(scope="module")
def text_plan(tmp_path_factory):
    return extract_drawing(build_floor_plan(tmp_path_factory.mktemp("txt") / "plan.pdf"))


class StandIn:
    """Reads a crop by looking up what was drawn there (no image reading)."""

    name = "Stand-in OCR (local)"

    def __init__(self, drawn, confidence=95.0):
        self.drawn = drawn
        self.confidence = confidence
        self.crops: list[Crop] = []

    def read(self, crops):
        self.crops += crops
        out = []
        for crop in crops:
            text = next((t for t, box in self.drawn if _near(box, crop.box)), None)
            out.append(Reading(text, self.confidence) if text else None)
        return out


def test_rows_of_strokes_are_found_horizontal_and_vertical(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    across = draw_strokes(page, "STORE", 200, 100, 3.5)
    up = draw_strokes(page, "3600", 100, 300, 3.5, vertical=True)
    path = tmp_path / "strokes.pdf"
    path.write_bytes(doc.tobytes())
    rows = find_stroke_text(read_page(path).marks)
    assert [(r.vertical, _near(r.bbox, across if not r.vertical else up)) for r in rows] == [
        (False, True),
        (True, True),
    ]
    # STORE: S 11 strokes, T 2, O 8, R 7, E 4 = 32.
    assert rows[0].strokes == 32
    # Cap height 3.5 pt: the row's height across its direction.
    assert rows[0].height == pytest.approx(3.5, abs=0.01)
    assert rows[1].height == pytest.approx(3.5, abs=0.01)


def test_hatching_door_swings_and_ticks_are_not_text(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    for i in range(20):  # hatching: short parallel strokes, and a cross-hatch
        page.draw_line((300 + 3 * i, 200), (306 + 3 * i, 206), width=0.18)
        page.draw_line((300 + 3 * i, 250), (306 + 3 * i, 256), width=0.18)
        page.draw_line((306 + 3 * i, 250), (300 + 3 * i, 256), width=0.18)
    page.draw_line((400, 100), (400, 130), width=0.18)  # a door leaf and its swing
    page.draw_bezier((400, 130), (416, 130), (430, 116), (430, 100), width=0.18)
    for x in (100, 103.3, 110):  # dimension ticks
        page.draw_line((x - 1, 351), (x + 1, 349), width=0.18)
    path = tmp_path / "symbols.pdf"
    path.write_bytes(doc.tobytes())
    assert find_stroke_text(read_page(path).marks) == []


def test_without_an_ocr_engine_the_strokes_are_reported_not_read(shx):
    path, drawn = shx
    ex = extract_drawing(path, ocr=None)
    assert len(drawn) == 28  # 7 rooms x (name + size) = 14, and 14 tags
    assert len(ex.stroke_text) == 28
    assert all(any(_near(h.bbox, box) for _, box in drawn) for h in ex.stroke_text)
    assert all(h.text is None for h in ex.stroke_text)
    assert ex.ocr_engine is None
    assert (len(ex.rooms), len(ex.tags)) == (0, 0)  # nothing silently invented
    finding = ex.issues[0]
    assert finding.startswith("28 row(s) of short strokes look like text drawn as lines")
    assert "no local OCR engine is installed" in finding
    assert "sends nothing online" in finding
    assert "Tesseract" in finding
    # The schedule is text on this sheet, so it is still read; its tags are now not found.
    assert len(ex.schedule_rows) == 6
    assert any("Schedule tag(s) not found on this plan" in i for i in ex.issues)


def test_a_local_engine_reads_the_strokes(shx, text_plan):
    path, drawn = shx
    reader = StandIn(drawn)
    ex = extract_drawing(path, ocr=reader)
    assert ex.ocr_engine == "Stand-in OCR (local)"
    assert sorted(h.text for h in ex.stroke_text) == sorted(t for t, _ in drawn)
    # The labels and tags read by OCR give the same rooms, tags and openings as the text plan.
    assert sorted((r.name, r.length_mm, r.breadth_mm) for r in ex.rooms) == sorted(
        (r.name, r.length_mm, r.breadth_mm) for r in text_plan.rooms
    )
    assert ex.tag_counts() == text_plan.tag_counts()
    assert sorted((s.name, s.area_m2) for s in ex.geometry.spaces) == sorted(
        (s.name, s.area_m2) for s in text_plan.geometry.spaces
    )
    assert sorted((o.tag or "", o.width_mm) for o in ex.geometry.openings) == sorted(
        (o.tag or "", o.width_mm) for o in text_plan.geometry.openings
    )
    finding = ex.issues[0]
    assert "Stand-in OCR (local) read 28 of them on this computer" in finding
    assert "nothing was sent online" in finding
    assert "check the tags, room names and sizes" in finding
    # Each crop is a rendered greyscale PNG of its row.
    assert all(c.png.startswith(b"\x89PNG") for c in reader.crops)


def test_unsure_readings_are_not_used(shx):
    path, drawn = shx
    ex = extract_drawing(path, ocr=StandIn(drawn, confidence=50.0))
    assert all(h.text is None for h in ex.stroke_text)
    assert (len(ex.rooms), len(ex.tags)) == (0, 0)
    assert "28 row(s) could not be read" in ex.issues[0]


def test_an_engine_that_fails_is_reported(shx):
    class Broken:
        name = "Broken OCR (local)"

        def read(self, crops):
            raise OSError("program not found")

    ex = extract_drawing(shx[0], ocr=Broken())
    assert ex.ocr_engine is None
    assert (
        "Local OCR could not read them (Broken OCR (local) failed: program not found)"
        in (ex.issues[0])
    )


def test_a_few_stroke_rows_on_a_page_of_text_are_symbols(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    for i in range(40):  # plenty of real text
        page.insert_text((20, 20 + 8 * i), f"NOTE {i}", fontsize=5)
    draw_strokes(page, "STORE", 200, 100, 3.5)  # 1 row of strokes: fewer than 40 / 4
    path = tmp_path / "mixed.pdf"
    path.write_bytes(doc.tobytes())
    ex = extract_drawing(path, ocr=None)
    assert ex.stroke_text == []
    assert not any("short strokes" in i for i in ex.issues)


# -- Tesseract adapter (the program is replaced; nothing is installed or run) -------------------


def _crop(text: str) -> Crop:
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=50)
    page.insert_text((10, 30), text, fontsize=12)
    pix = page.get_pixmap(clip=pymupdf.Rect(5, 15, 120, 35), colorspace=pymupdf.csGRAY)
    return Crop(box=(5, 15, 120, 35), png=pix.tobytes("png"))


def test_tesseract_reads_a_strip_of_crops(monkeypatch):
    crops = [_crop("D1"), _crop("ROOM"), _crop("3600X3000")]
    _, slots = ocr.strip(crops)
    calls = []

    def run(cmd, *, input, capture_output, timeout, check):
        calls.append((cmd, input))
        rows = [
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth"
            "\theight\tconf\ttext"
        ]
        y0, y1 = slots[0]
        rows.append(f"5\t1\t1\t1\t1\t1\t40\t{y0 + 2}\t30\t{y1 - y0 - 4}\t96.5\tD1")
        y0, y1 = slots[2]  # two words on one line, given out of order
        rows.append(f"5\t1\t2\t1\t1\t2\t120\t{y0 + 2}\t60\t{y1 - y0 - 4}\t71.0\tX3000")
        rows.append(f"5\t1\t2\t1\t1\t1\t40\t{y0 + 2}\t70\t{y1 - y0 - 4}\t88.0\t3600")
        return subprocess.CompletedProcess(cmd, 0, "\n".join(rows).encode(), b"")

    monkeypatch.setattr(ocr.subprocess, "run", run)
    reader = TesseractReader("tesseract.exe")
    reader._name = "Tesseract 5 (local)"
    readings = reader.read(crops)
    assert readings == [Reading("D1", 96.5), None, Reading("3600 X3000", 71.0)]
    ((cmd, data),) = calls  # one run for the whole strip
    assert cmd[:3] == ["tesseract.exe", "stdin", "stdout"]
    assert cmd[-1] == "tsv"
    assert data.startswith(b"\x89PNG")


def test_tesseract_errors_are_raised_for_the_finding(monkeypatch):
    def run(cmd, **_):
        return subprocess.CompletedProcess(cmd, 1, b"", b"Error opening data file eng")

    monkeypatch.setattr(ocr.subprocess, "run", run)
    reader = TesseractReader("tesseract.exe")
    with pytest.raises(ocr.OcrError, match="Error opening data file eng"):
        reader.read([_crop("D1")])


def test_the_tests_never_use_the_engine_of_this_computer(monkeypatch, tmp_path):
    """Two tests failed where Tesseract is installed: it read what they left unread on purpose."""
    exe = tmp_path / "tesseract.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(ocr, "_WINDOWS_PATHS", (str(exe),))
    monkeypatch.setattr(ocr.shutil, "which", lambda _: str(exe))
    assert find_reader() is None


def test_the_engine_is_found_on_this_computer_or_turned_off(monkeypatch, tmp_path):
    monkeypatch.setenv(ocr.ENV, "off")
    assert find_reader() is None
    exe = tmp_path / "tesseract.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv(ocr.ENV, str(exe))
    reader = find_reader()
    assert isinstance(reader, TesseractReader)
    assert reader.exe == str(exe)
