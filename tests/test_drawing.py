"""Drawing reader on synthetic layered PDFs (see tests/drawing_builder.py)."""

from collections import Counter

import pytest

from buildmetric.drawing import extract_drawing
from buildmetric.drawing.patterns import kind_for_tag, parse_size
from buildmetric.model.enums import OpeningKind
from tests.drawing_builder import build_plan


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    return extract_drawing(build_plan(tmp_path_factory.mktemp("dwg") / "plan.pdf"))


def test_schedule_rows(plan):
    assert [s.heading for s in plan.schedules] == ["SCHEDULE OF DOORS AND WINDOWS"]
    rows = {r.tag: r for r in plan.schedule_rows}
    assert [
        (r.tag, r.kind, r.width_mm, r.height_mm, r.sill_mm, r.lintel_mm) for r in plan.schedule_rows
    ] == [
        ("D1", OpeningKind.DOOR, 1000, 2100, 0, 2100),
        ("D2", OpeningKind.DOOR, 900, 2100, 0, 2100),
        ("W1", OpeningKind.WINDOW, 1500, 1200, 900, 2100),
        ("V1", OpeningKind.VENTILATOR, 900, 600, 2100, 2700),
        ("W2", OpeningKind.WINDOW, 1200, 1500, 900, 2400),  # sill = 2400 - 1500
    ]
    assert rows["D1"].notes == ["Sill '-' read as 0 for a door."]
    assert not rows["W1"].needs_review
    assert rows["W2"].needs_review
    assert rows["W2"].notes == ["Sill derived as lintel 2400 - height 1500 = 900."]


def test_height_first_schedule_is_swapped(tmp_path):
    ex = extract_drawing(build_plan(tmp_path / "hw.pdf", height_first=True))
    assert ex.schedules[0].height_first
    w1 = next(r for r in ex.schedule_rows if r.tag == "W1")
    assert (w1.width_mm, w1.height_mm) == (1500, 1200)


def test_tags_are_counted_outside_the_schedule(plan):
    assert plan.tag_counts() == {
        "D1": 2,
        "D2": 3,  # includes the tag beside the schedule's header row
        "D9": 1,  # on the grid layer, but shaped like a door tag: reported, not dropped
        "G5": 2,
        "V1": 1,
        "W1": 4,
        "W2": 1,
    }
    assert {t.tag for t in plan.tags if not t.in_schedule} == {"D9", "G5"}
    assert "Tag G5 is used 2 time(s) on the plan but is not in the schedule." in plan.issues


def test_room_labels_with_names(plan):
    groups = Counter((r.name, r.length_mm, r.breadth_mm) for r in plan.rooms)
    assert groups == {
        ("ROOM", 3900, 3100): 3,  # written 3900X3100, 3900x3100 and 3100X3900
        ("TOILET", 1700, 1400): 1,
        ("W.C.", 1400, 1100): 2,
        ("STAFF ROOM", 3300, 2900): 1,  # name on two lines
        (None, 2600, 2100): 1,
    }
    assert "1 room size label(s) have no room name above them." in plan.issues


def test_scale_is_calibrated_from_dimensions(plan):
    scale = plan.scale
    assert scale.ratio == pytest.approx(100.0, abs=0.05)  # drawn at 1:100
    assert scale.agreeing == 6  # the two overshooting dimension lines do not agree
    assert scale.samples == 8
    assert scale.stated == ["1:100"]
    assert scale.mm_per_pt == pytest.approx(35.2778, abs=0.02)  # 25.4 / 72 * 100


def test_no_schedule_is_reported_and_tags_still_counted(tmp_path):
    ex = extract_drawing(build_plan(tmp_path / "bare.pdf", with_schedule=False))
    assert ex.schedules == []
    assert any(i.startswith("No door/window schedule found") for i in ex.issues)
    assert ex.tag_counts()["W1"] == 4
    assert all(not t.in_schedule for t in ex.tags)


def test_missing_page_is_refused(tmp_path):
    path = build_plan(tmp_path / "plan.pdf")
    with pytest.raises(ValueError, match="page 3 does not exist"):
        extract_drawing(path, page=2)


@pytest.mark.parametrize(
    ("tag", "kind"),
    [
        ("D1", OpeningKind.DOOR),
        ("SD2", OpeningKind.DOOR),
        ("W5'", OpeningKind.WINDOW),
        ("V10", OpeningKind.VENTILATOR),
        ("G5", None),
        ("X1", None),
    ],
)
def test_kind_from_tag(tag, kind):
    assert kind_for_tag(tag) == kind


def test_size_labels():
    assert parse_size("3600X3000") == (3600, 3000)
    assert parse_size("1200x 900") == (1200, 900)
    assert parse_size("1000 X 2100") == (1000, 2100)
    assert parse_size("450X250 MM DUCT") is None


def test_hatch_layers_are_not_walls():
    from buildmetric.drawing.layers import guess_role

    assert guess_role("brick hatch") == "other"  # pattern lines, not wall faces
    assert guess_role("coloumn hatch") == "column"
    assert guess_role("WALL") == "wall"
    assert guess_role("wall thin") == "wall"


def test_scale_with_dimension_lines_running_past_the_extension_lines():
    from buildmetric.drawing.pdf import Segment, Span
    from buildmetric.drawing.scale import PT_TO_PAPER_MM, calibrate

    spans, segments = [], []

    def dim(value, paper_mm, row):
        y = 100 + 20 * row
        length = paper_mm / PT_TO_PAPER_MM
        segments.append(Segment(50, y, 50 + length, y, "DIMS"))
        spans.append(Span(str(value), 50 + length / 2 - 6, y - 5, 50 + length / 2 + 6, y - 1,
                          "DIMS", 3.0, True))  # fmt: skip

    # 1:100, every line drawn 0.90 mm (paper) longer than the distance it measures.
    for row, value in enumerate([450, 900, 1500, 2400, 3000, 4200, 6000]):
        dim(value, value / 100 + 0.9, row)
    # A row of identical small dimensions agrees with itself at any ratio (here 1:112).
    for row in range(7, 27):
        dim(115, 115 / 112, row)
    estimate = calibrate(spans, segments)
    assert estimate.ratio == 100.0
    assert estimate.agreeing == 7
    assert "run 0.90 mm (on paper) past the extension lines" in estimate.note


def test_schedule_with_width_and_height_columns(tmp_path):
    import pymupdf

    from buildmetric.drawing.pdf import read_page
    from buildmetric.drawing.schedule import find_schedules

    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    columns = [100, 140, 190, 240, 300]
    headers = ["TYPE", "WIDTH", "HEIGHT", "SILL HEIGHT", "LINTEL LEVEL"]
    page.insert_text((100, 80), "DOOR AND WINDOW SCHEDULE", fontsize=7)
    for x, text in zip(columns, headers, strict=True):
        page.insert_text((x, 96), text, fontsize=5)
    rows = [
        ("D1", 1000, 2100, "-", 2100),
        ("W1", 1500, 1500, 900, 2400),
        ("V1", 600, 450, 2100, 2550),
    ]
    for i, row in enumerate(rows):
        for x, value in zip(columns, row, strict=True):
            page.insert_text((x, 110 + 12 * i), str(value), fontsize=5)
    path = tmp_path / "columns.pdf"
    path.write_bytes(doc.tobytes())

    (schedule,) = find_schedules(read_page(path).spans)
    assert [(r.tag, r.width_mm, r.height_mm, r.sill_mm, r.lintel_mm) for r in schedule.rows] == [
        ("D1", 1000, 2100, 0, 2100),  # "-" in the sill column of a door
        ("W1", 1500, 1500, 900, 2400),
        ("V1", 600, 450, 2100, 2550),
    ]
    assert not any(r.needs_review for r in schedule.rows[1:])


def test_sizes_in_metres_and_feet_and_inches():
    assert parse_size("4.20 x 3.00") == (4200, 3000)
    assert parse_size("4.2M X 3.0M") == (4200, 3000)
    assert parse_size("12'-6\" x 10'-0\"") == (3810, 3048)  # 150 in x 25.4; 120 in x 25.4
    assert parse_size("3'-0\" X 7'") == (914, 2134)  # 36 in = 914.4; 84 in = 2133.6
    prime, double_prime = chr(0x2032), chr(0x2033)
    assert parse_size(f"12{prime}6{double_prime} X 10{prime}") == (3810, 3048)


def test_tags_written_with_a_prime():
    from buildmetric.drawing.patterns import is_tag, plain_text

    assert plain_text("W2" + chr(0x2032)) == "W2'"
    assert is_tag(plain_text("X13" + chr(0x2032)))


def test_scale_from_two_points_and_typed():
    from buildmetric.drawing.scale import PT_TO_PAPER_MM, parse_ratio, ratio_from_points

    # 72 pt = 25.4 paper mm; 2540 mm between the points: 2540 / 25.4 = 1:100.
    assert ratio_from_points(72, 2540) == pytest.approx(100.0)
    # 10 paper mm for 500 mm: 1:50.
    assert ratio_from_points(10 / PT_TO_PAPER_MM, 500) == pytest.approx(50.0)
    assert [parse_ratio(t) for t in ("1:100", " 1 : 50 ", "200", "1:12.5")] == [100, 50, 200, 12.5]
    for bad in ("1/100", "100:1", "", "0", "1:0.5"):
        with pytest.raises(ValueError):
            parse_ratio(bad)
    with pytest.raises(ValueError, match="check the points"):
        ratio_from_points(72, 0.1)  # 1:0.004


def test_compound_hatch_open_and_multilingual_layers():
    from buildmetric.drawing.layers import guess_role

    expected = {
        "A-WALL-PATT": "other",
        "A-WALL-OPEN-WIND": "window",
        "A-WALL-OPEN-DOOR": "door",
        "A-OPEN": "door",
        "xref-plan$0$A-OPENING": "door",
        "FP-X-OPEN-EDGE": "edge",
        "A-FLOR-OPEN": "edge",  # a floor opening (shaft), not a door
        "SLAB_OPENING": "edge",
        "FLOOR OPEN": "edge",
        "A-AREA-IDEN": "text",
        "A-DUVAR": "wall",
        "A-DUVAR-TARAMA": "other",
        "A-KAPI": "door",
        "A-PENCERE": "window",
        "A-OLCU": "dimension",
        "A-AKS": "grid",
        "A-METIN": "text",
        # Long words still match anywhere, as before the boundary-checked short forms.
        "WINDOWFRAME": "window",
        "DOORWINDOW": "window",
        "A_WIN": "window",
        "BRICKPATTERN": "other",  # a hatch, not wall faces
        "WallPattern": "other",
    }
    for layer, role in expected.items():
        assert guess_role(layer) == role, layer


def test_stated_scale_with_zero_denominator_is_ignored():
    from buildmetric.drawing.pdf import Span
    from buildmetric.drawing.scale import calibrate

    spans = [Span('SCALE 1/0" = 1\'-0"', 0, 0, 60, 8, "", 8.0, True)]
    assert calibrate(spans, []).stated == []  # skipped, not a ZeroDivisionError
    spans = [Span('SCALE 1/4" = 1\'-0"', 0, 0, 60, 8, "", 8.0, True)]
    assert calibrate(spans, []).stated == ["1:48"]  # 12 in / 0.25 in = 48


def test_imperial_scale_with_chained_and_inline_gapped_dimensions():
    from buildmetric.drawing.pdf import Mark, Segment, Span
    from buildmetric.drawing.scale import calibrate

    # Scenario A: 1/8" = 1'-0" (1:96 -> 1 ft = 9 pt) along one continuous dimension chain with
    # tick marks cutting it, plus 4-digit US window codes (e.g. 3648) near short lines.
    segs_a = [Segment(50, 100, 50 + (4 + 8 + 10 + 12 + 16) * 9, 100, "")]
    spans_a = [Span('SCALE: 1/8" = 1\'-0"', 50, 40, 140, 48, "", 8.0, True)]
    marks_a: list[Mark] = []
    x = 50.0
    for feet in (4, 8, 10, 12, 16):
        marks_a.append(Mark(x - 2, 97, x + 2, 103, "", sloping=True))
        span_len = feet * 9.0
        cx = x + span_len / 2
        spans_a.append(Span(f"{feet}'-0\"", cx - 8, 92, cx + 8, 98, "", 6.0, True))
        x += span_len
    marks_a.append(Mark(x - 2, 97, x + 2, 103, "", sloping=True))
    for i, code in enumerate((3648, 4880, 6080, 2448, 5680, 9648)):
        # Window code widths accidentally proportional to 1:382.68 (first two digits in inches)
        w_pt = (code // 100) / 12 * 9.0
        y = 200 + 20 * i
        segs_a.append(Segment(100, y, 100 + w_pt, y, ""))
        cx = 100 + w_pt / 2
        spans_a.append(Span(str(code), cx - 5, y - 3, cx + 5, y + 3, "", 6.0, True))
    est_a = calibrate(spans_a, segs_a, marks=marks_a)
    assert est_a.stated == ["1:96"]
    assert est_a.ratio == pytest.approx(96.0, abs=0.2)
    assert est_a.agreeing == 5

    # Scenario B: AutoCAD inline-gapped dimensions on A-DIMS at 1:100.
    segs_b, spans_b = [], []
    # Hand calculation at 1:100: 1 ft = 304.8 mm -> 3.048 paper mm = 8.64 pt.
    x = 40.0
    for feet in (4, 6, 10, 12, 20):
        total_pt = feet * 8.64
        mid = x + total_pt / 2
        segs_b.append(Segment(x, 120, mid - 8, 120, "A-DIMS"))
        segs_b.append(Segment(mid + 8, 120, x + total_pt, 120, "A-DIMS"))
        spans_b.append(Span(f"{feet}'-0\"", mid - 7, 117, mid + 7, 123, "A-DIMS", 6.0, True))
        x += total_pt
    est_b = calibrate(spans_b, segs_b)
    assert est_b.ratio == pytest.approx(100.0, abs=0.3)
    assert est_b.agreeing == 5


def test_layer_names_discovered_without_ocg_catalog(tmp_path):
    import pymupdf

    from buildmetric.drawing.pdf import read_page

    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    oc = doc.add_ocg("A-WALL")
    shape = page.new_shape()
    shape.draw_line((20, 20), (180, 20))
    shape.finish(width=1.0, oc=oc)
    shape.commit()
    doc.xref_set_key(doc.pdf_catalog(), "OCProperties", "null")
    assert doc.get_ocgs() == {}
    path = tmp_path / "no_ocg_catalog.pdf"
    path.write_bytes(doc.tobytes())
    assert read_page(path).layers == ["A-WALL"]


def test_text_off_the_page_is_not_read(tmp_path):
    import pymupdf

    from buildmetric.drawing.pdf import read_page

    # A CAD export can leave text far outside the sheet: nobody sees it, so it names nothing.
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    page.insert_text((100, 100), "D1")
    page.insert_text((596, 200), "D2")  # runs over the edge: seen in part, so read
    page.insert_text((2600, 2800), "D3")
    page.insert_text((-300, 100), "D4")
    doc.save(tmp_path / "off.pdf")
    assert [s.text for s in read_page(tmp_path / "off.pdf").spans] == ["D1", "D2"]
