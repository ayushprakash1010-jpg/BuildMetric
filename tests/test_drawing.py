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
