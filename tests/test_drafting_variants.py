"""The same drawing in another office's hand (audit of December 2026, finding 9): tags with a
hyphen, several tags in one schedule row, metres, mirrored blocks. Synthetic drawings only."""

import io
import re
from collections import Counter

import ezdxf
import pymupdf
import pytest
from ezdxf.math import Vec2

from buildmetric.app.store import starter_model
from buildmetric.drawing import extract_drawing
from buildmetric.drawing.draft import apply_extraction
from buildmetric.drawing.dxf import convert_dxf
from buildmetric.drawing.groups import several_tags
from buildmetric.drawing.labels import find_room_labels, find_tags
from buildmetric.drawing.patterns import parse_length
from buildmetric.drawing.pdf import Segment, Span, read_page
from buildmetric.drawing.scale import PT_TO_PAPER_MM, calibrate
from tests.drawing_builder import (
    build_floor_dxf,
    build_floor_plan,
    build_schedule_sheet,
    retext,
)
from tests.test_checker import Project, of


def _hyphenated(text: str) -> str:
    """D1 -> D-1, for whole door and window tags."""
    return re.sub(r"^([DWV])(\d)$", r"\1-\2", text)


def _openings(ex):
    """Each opening: its tag, width and the rooms it is between."""
    names = {s.id: s.name for s in ex.geometry.spaces}
    return Counter(
        (o.tag, o.width_mm, tuple(sorted(names[i] or "?" for i in o.spaces)))
        for o in ex.geometry.openings
    )


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    return extract_drawing(build_floor_plan(tmp_path_factory.mktemp("plain") / "plan.pdf"))


# -- hyphenated tags -----------------------------------------------------------------------------


def test_hyphenated_tags_read_like_the_others(plain, tmp_path):
    with retext(_hyphenated):
        path = build_floor_plan(tmp_path / "hyphen.pdf")
    ex = extract_drawing(path)
    assert [(r.tag, r.kind, r.width_mm, r.height_mm, r.sill_mm) for r in ex.schedule_rows] == [
        (_hyphenated(r.tag), r.kind, r.width_mm, r.height_mm, r.sill_mm)
        for r in plain.schedule_rows
    ]
    assert ex.tag_counts() == {_hyphenated(t): n for t, n in plain.tag_counts().items()}
    assert _openings(ex) == Counter(
        {(_hyphenated(t), w, rooms): n for (t, w, rooms), n in _openings(plain).items()}
    )
    # The schedule's sizes are the schedule's, not rooms.
    assert [(r.name, r.length_mm) for r in ex.rooms] == [(r.name, r.length_mm) for r in plain.rooms]
    assert [re.sub(r"\b([DWV])-(\d)", r"\1\2", i) for i in ex.issues] == plain.issues

    # The model has the tags as printed, and nothing of the takeoff's input is lost by them.
    model = apply_extraction(starter_model("Synthetic"), ex, "GF").model
    assert [t["tag"] for t in model["opening_types"]] == ["D-1", "D-2", "D-3", "W-1", "W-2", "V-1"]
    assert {o["type"] for o in model["openings"]} == {"D-1", "D-2", "D-3", "W-1", "W-2", "V-1"}


def test_a_tag_the_plan_writes_without_the_schedules_hyphen(plain, tmp_path):
    """D-1 in the schedule, D1 on the plan (or the other way round): one tag, the schedule's,
    and the reading says so."""
    in_schedule = []

    def change(text):
        # The builder writes the plan's tags first, the schedule's after its heading.
        in_schedule.append("SCHEDULE" in text)
        return _hyphenated(text) if any(in_schedule) else text

    with retext(change):
        path = build_floor_plan(tmp_path / "mixed.pdf")
    ex = extract_drawing(path)
    assert {r.tag for r in ex.schedule_rows} == {"D-1", "D-2", "D-3", "W-1", "W-2", "V-1"}
    assert ex.tag_counts() == {_hyphenated(t): n for t, n in plain.tag_counts().items()}
    assert all(t.in_schedule for t in ex.tags)
    said = [i for i in ex.issues if "read as the same tag" in i]
    assert said == [
        "The plan writes some tags otherwise than the schedule: D1 for D-1, D2 for D-2, "
        "D3 for D-3, V1 for V-1, W1 for W-1, W2 for W-2. Each was read as the same tag."
    ]


def _page(tmp_path, texts):
    """A page of texts: (text, x, y, layer)."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    layers = {name: doc.add_ocg(name) for name in dict.fromkeys(t[3] for t in texts)}
    for text, x, y, layer in texts:
        page.insert_text((x, y), text, fontsize=6, oc=layers[layer])
    path = tmp_path / "texts.pdf"
    path.write_bytes(doc.tobytes())
    return read_page(path).spans


def test_a_hyphen_does_not_make_a_tag_of_a_grid_sheet_or_grade_label(tmp_path):
    spans = _page(
        tmp_path,
        [
            ("D-1", 100, 50, "TEXT"),
            ("W - 2", 150, 50, "TEXT"),  # spaces round the hyphen: the same tag
            ("D-7", 200, 50, "TEXT"),  # a door tag the schedule does not have: reported
            ("SD-4", 250, 50, "TEXT"),  # a prefix the schedule has: reported
            ("A-1", 100, 100, "GRID"),
            ("B-12", 150, 100, "TEXT"),  # grid, sheet, grade and column labels on the
            ("S-1", 200, 100, "TEXT"),  # layer that holds the tags too
            ("M-20", 250, 100, "TEXT"),
            ("WD-01", 300, 100, "TEXT"),
            ("A-101", 350, 100, "TEXT"),
            ("C-1", 400, 100, "TEXT"),
        ],
    )
    hits = find_tags(spans, {"D-1", "W-2", "SD-3"}, [])
    assert [(h.tag, h.in_schedule) for h in hits] == [
        ("D-1", True),
        ("W-2", True),
        ("D-7", False),
        ("SD-4", False),
    ]
    # Without a hyphenated schedule nothing changes for them either.
    assert [h.tag for h in find_tags(spans, {"D1"}, [])] == ["D1", "W-2", "D-7"]


def test_a_room_named_with_a_hyphen_keeps_its_name(tmp_path):
    spans = _page(
        tmp_path,
        [
            ("LAB-2", 100, 92, "TEXT"),
            ("3600X3000", 95, 100, "TEXT"),
            ("D-2", 300, 92, "TEXT"),  # a door tag above a size is no room name
            ("4200X3000", 295, 100, "TEXT"),
        ],
    )
    assert [(r.name, r.length_mm) for r in find_room_labels(spans, [])] == [
        ("LAB-2", 3600),
        (None, 4200),
    ]


def test_hyphenated_tags_are_listed_in_order_of_their_numbers(plain):
    ex = plain.model_copy(deep=True)
    for hit, tag in zip(ex.tags, ("D-10", "D-2", "W-1", "D-9"), strict=False):
        hit.tag = tag
    assert [t for t in ex.tag_counts() if t.startswith("D-")] == ["D-2", "D-9", "D-10"]


# -- several tags or marks in one row ------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "tags"),
    [
        ("C1,C4,C9", ["C1", "C4", "C9"]),
        ("C2, C3 & C5", ["C2", "C3", "C5"]),
        ("W2/W3", ["W2", "W3"]),
        ("F1 AND F2", ["F1", "F2"]),
        ("C1 C4", ["C1", "C4"]),
        ("C1, 2 & 3", ["C1", "C2", "C3"]),  # the letters written once
        ("C-1, C-4", ["C-1", "C-4"]),
        ("W1, W1'", ["W1", "W1'"]),
        ("C6 TO C8", ["C6", "C7", "C8"]),
        ("C6 TO 8", ["C6", "C7", "C8"]),
        ("C1-C3", ["C1", "C2", "C3"]),
        ("C-1 TO C-3, C-9", ["C-1", "C-2", "C-3", "C-9"]),
        ("B08 TO B11", ["B08", "B09", "B10", "B11"]),
        # One tag, or nothing that can be told for sure: no list.
        ("C1", None),
        ("C-1", None),
        ("C1-4", None),  # C1 to C4, or a mark of its own?
        ("C1/4", None),
        ("C1A TO C1D", None),  # letters count otherwise from office to office
        ("C8 TO C6", None),
        ("C1 TO F4", None),
        ("C1 TO C900", None),  # no schedule row is for that many
        ("C1 (4 NOS)", None),
        ("C1, C1", None),
        ("ALL COLUMNS", None),
        ("1,2,3", None),
    ],
)
def test_the_tags_a_cell_names(text, tags):
    assert several_tags(text) == tags


def _schedules(tmp_path, *tables, centred=False):
    """A structural sheet of schedules: each a heading, its column heads and its rows of cells."""
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    for n, (heading, heads, rows) in enumerate(tables):
        top = 60 + 250 * n
        page.insert_text((80, top), heading, fontsize=8)
        for r, cells in enumerate((heads, *rows)):
            for x, cell in zip((80, 190, 290, 390), cells, strict=False):
                shift = 40 - pymupdf.get_text_length(cell, fontsize=6) / 2 if centred else 0
                page.insert_text((x + shift, top + 18 + 16 * r), cell, fontsize=6)
    path = tmp_path / "schedules.pdf"
    path.write_bytes(doc.tobytes())
    return extract_drawing(path, kind="structural")


_COLUMN_HEADS = ("COLUMN MARK", "SIZE", "MAIN BARS", "TIES")
_FOOTING_HEADS = ("FOOTING MARK", "SIZE (L X B)", "DEPTH", "REINFORCEMENT BOTH WAYS")


@pytest.mark.parametrize("centred", [False, True])
def test_a_row_for_several_columns_or_footings_gives_each_its_size_and_bars(tmp_path, centred):
    ex = _schedules(
        tmp_path,
        (
            "SCHEDULE OF COLUMNS",
            _COLUMN_HEADS,
            [
                ("C1,C4,C9", "230 X 450", "6-16Ø", "8Ø @ 150 C/C"),
                ("C2, C3 & C5", "300 X 450", "8-16Ø", "8Ø @ 150 C/C"),
                ("C6 TO C8", "300 X 600", "8-20Ø", "8Ø @ 150 C/C"),
            ],
        ),
        (
            "SCHEDULE OF FOOTINGS",
            _FOOTING_HEADS,
            [
                ("F1,F2", "1500 X 1500", "450", "10Ø @ 150 C/C"),
                ("F3", "1800 X 1800", "500", "12Ø @ 150 C/C"),
            ],
        ),
        centred=centred,
    )
    columns, footings = ex.structural_schedules
    assert [(r.tag, r.width_mm, r.depth_mm) for r in columns.columns] == [
        ("C1", 230, 450),
        ("C4", 230, 450),
        ("C9", 230, 450),
        ("C2", 300, 450),
        ("C3", 300, 450),
        ("C5", 300, 450),
        ("C6", 300, 600),
        ("C7", 300, 600),
        ("C8", 300, 600),
    ]
    assert {r.tag: [b.spec for b in r.reinforcement] for r in columns.columns}["C9"] == [
        "6-16Ø",
        "8Ø @ 150 C/C",
    ]
    assert [(r.tag, r.length_mm, r.breadth_mm, r.depth_mm) for r in footings.footings] == [
        ("F1", 1500, 1500, 450),
        ("F2", 1500, 1500, 450),
        ("F3", 1800, 1800, 500),
    ]
    assert not any(r.notes for r in [*columns.columns, *footings.footings])
    assert (
        "Schedule rows for several marks were read as a row for each: 'C1,C4,C9' as C1, C4, C9; "
        "'C2, C3 & C5' as C2, C3, C5; 'C6 TO C8' as C6, C7, C8; 'F1,F2' as F1, F2."
    ) in ex.issues


def test_a_mark_with_a_row_of_its_own_is_not_the_ranges(tmp_path):
    ex = _schedules(
        tmp_path,
        (
            "SCHEDULE OF COLUMNS",
            _COLUMN_HEADS,
            [
                ("C1 TO C4", "230 X 450", "6-16Ø", "8Ø @ 150 C/C"),
                ("C3", "300 X 600", "8-20Ø", "8Ø @ 150 C/C"),
            ],
        ),
    )
    (schedule,) = ex.structural_schedules
    assert [(r.tag, r.width_mm, r.depth_mm) for r in schedule.columns] == [
        ("C1", 230, 450),
        ("C2", 230, 450),
        ("C4", 230, 450),
        ("C3", 300, 600),
    ]
    assert any("'C1 TO C4' as C1, C2, C4 (C3 has a row of its own)" in i for i in ex.issues)


def test_marks_written_on_two_lines_of_one_cell(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    page.insert_text((80, 60), "SCHEDULE OF COLUMNS", fontsize=8)
    for x, head in zip((80, 190), ("COLUMN MARK", "SIZE"), strict=True):
        page.insert_text((x, 78), head, fontsize=6)
    for y, cells in (
        (94, ("C1,C4,",)),
        (102, ("C9",)),
        (98, ("", "230 X 450")),
        (118, ("C2", "300 X 450")),
        (138, ("C3", "300 X 600")),
    ):
        for x, cell in zip((80, 190), cells, strict=False):
            if cell:
                page.insert_text((x, y), cell, fontsize=6)
    path = tmp_path / "wrapped.pdf"
    path.write_bytes(doc.tobytes())
    (schedule,) = extract_drawing(path, kind="structural").structural_schedules
    assert [(r.tag, r.width_mm, r.depth_mm) for r in schedule.columns] == [
        ("C1", 230, 450),
        ("C4", 230, 450),
        ("C9", 230, 450),
        ("C2", 300, 450),
        ("C3", 300, 600),
    ]


def test_marks_across_the_top_named_together(tmp_path):
    ex = _schedules(
        tmp_path,
        (
            "COLUMN SCHEDULE",
            ("FLOOR", "C1,C4", "C2", "C3 & C5"),
            [
                ("GF TO FF", "300 X 600", "230 X 600", "300 X 450"),
                ("SF TO TF", "300 X 450", "230 X 450", "230 X 450"),
            ],
        ),
    )
    (schedule,) = ex.structural_schedules
    assert schedule.transposed
    assert [(r.tag, r.levels, r.width_mm, r.depth_mm) for r in schedule.columns] == [
        ("C1", "GF TO FF", 300, 600),
        ("C4", "GF TO FF", 300, 600),
        ("C2", "GF TO FF", 230, 600),
        ("C3", "GF TO FF", 300, 450),
        ("C5", "GF TO FF", 300, 450),
        ("C1", "SF TO TF", 300, 450),
        ("C4", "SF TO TF", 300, 450),
        ("C2", "SF TO TF", 230, 450),
        ("C3", "SF TO TF", 230, 450),
        ("C5", "SF TO TF", 230, 450),
    ]


def test_a_row_whose_marks_cannot_be_told_is_said_not_dropped(tmp_path):
    ex = _schedules(
        tmp_path,
        (
            "SCHEDULE OF FOOTINGS",
            _FOOTING_HEADS,
            [
                ("F1-4", "1500 X 1500", "450", "10Ø @ 150 C/C"),
                ("F5", "1800 X 1800", "500", "12Ø @ 150 C/C"),
                ("F6 (2 NOS)", "2000 X 2000", "550", "12Ø @ 150 C/C"),
                ("F7", "2100 X 2100", "600", "12Ø @ 150 C/C"),
            ],
        ),
    )
    (schedule,) = ex.structural_schedules
    # The rows beside them keep their own cells and headings.
    assert [(r.tag, r.length_mm, r.depth_mm) for r in schedule.footings] == [
        ("F5", 1800, 500),
        ("F7", 2100, 600),
    ]
    assert schedule.unread == ["F1-4", "F6 (2 NOS)"]
    assert (
        "2 row(s) of SCHEDULE OF FOOTINGS were not read, because the marks they are for could not "
        "be told for sure: 'F1-4', 'F6 (2 NOS)'. Enter their sizes by hand."
    ) in ex.issues


def test_several_door_and_window_tags_in_one_row(tmp_path):
    rows = [
        ("D1,D2", "900X2100", "-", "2100"),
        ("W1", "1500X1200", "900", "2100"),
        ("W2/W3", "1200X1200", "900", "2100"),
        ("W4 TO W6", "600X1200", "900", "2100"),
        ("V1-3", "600X600", "2100", "2700"),
    ]
    ex = extract_drawing(build_schedule_sheet(tmp_path / "s.pdf", rows))
    assert [(r.tag, r.width_mm, r.height_mm, r.sill_mm) for r in ex.schedule_rows] == [
        ("D1", 900, 2100, 0),
        ("D2", 900, 2100, 0),
        ("W1", 1500, 1200, 900),
        ("W2", 1200, 1200, 900),
        ("W3", 1200, 1200, 900),
        ("W4", 600, 1200, 900),
        ("W5", 600, 1200, 900),
        ("W6", 600, 1200, 900),
    ]
    assert ex.schedules[0].unread == ["V1-3"]
    assert (
        "Schedule rows for several tags were read as a row for each: 'D1,D2' as D1, D2; 'W2/W3' "
        "as W2, W3; 'W4 TO W6' as W4, W5, W6."
    ) in ex.issues
    assert (
        "1 row(s) of DOOR AND WINDOW SCHEDULE were not read, because the tags they are for could "
        "not be told for sure: 'V1-3'. Enter their sizes by hand."
    ) in ex.issues


def test_the_check_names_the_schedule_rows_not_read(tmp_path):
    p = Project(tmp_path)
    rows = [("D1", "900X2100", "-", "2100"), ("W1-3", "1500X1200", "900", "2100")]
    did = p.upload(build_schedule_sheet(tmp_path / "s.pdf", rows))
    (found,) = of(p.check(), "SCHEDULE_ROWS_NOT_READ")
    assert found["text"] == (
        "1 row(s) of DOOR AND WINDOW SCHEDULE on s.pdf, page 1 were not read: 'W1-3'."
    )
    assert (found["drawing"], found["severity"], found["tab"]) == (did, "check", "drawings")


def test_a_group_whose_marks_all_have_rows_of_their_own(tmp_path):
    ex = _schedules(
        tmp_path,
        (
            "SCHEDULE OF COLUMNS",
            _COLUMN_HEADS,
            [
                ("C1 TO C2", "230 X 450", "6-16Ø", "8Ø @ 150 C/C"),
                ("C1", "300 X 600", "8-20Ø", "8Ø @ 150 C/C"),
                ("C2", "300 X 750", "8-20Ø", "8Ø @ 150 C/C"),
            ],
        ),
    )
    (schedule,) = ex.structural_schedules
    assert [(r.tag, r.depth_mm) for r in schedule.columns] == [("C1", 600), ("C2", 750)]
    assert schedule.grouped == ["'C1 TO C2' as none (C1, C2 have rows of their own)"]


# -- metres, and feet and inches -----------------------------------------------------------------


@pytest.mark.parametrize("form", ["{:.2f}", "{:.2f} m", "{:.2f}M", "{:.3f}", "{:g} M"])
def test_dimensions_in_metres_give_the_scale(plain, tmp_path, form):
    """The plan's dimensions (3600 to 11790 mm) written 3.60, 11.79 m, ..."""

    def change(text):
        dims = ("3600", "3900", "3200", "1800", "3000", "11790")
        return form.format(int(text) / 1000) if text in dims else text

    with retext(change):
        path = build_floor_plan(tmp_path / "metres.pdf")
    ex = extract_drawing(path)
    assert ex.scale.ratio == plain.scale.ratio
    assert (ex.scale.agreeing, ex.scale.samples) == (plain.scale.agreeing, plain.scale.samples)
    assert ex.scale.note == f"{plain.scale.note[:-1]} (written in metres)."
    assert _openings(ex) == _openings(plain)
    assert [(s.name, s.length_mm, s.breadth_mm) for s in ex.geometry.spaces] == [
        (s.name, s.length_mm, s.breadth_mm) for s in plain.geometry.spaces
    ]


def _dimensioned(*values, ratio=100.0, y=100.0, layer="A-DIMS"):
    """Dimension lines at 1:ratio, each with its text over the middle: (text, real mm)."""
    spans, lines, x = [], [], 50.0
    for text, mm in values:
        length = mm / ratio / PT_TO_PAPER_MM
        lines.append(Segment(x, y, x + length, y, layer))
        middle = x + length / 2
        spans.append(Span(text, middle - 5, y - 7, middle + 5, y - 1, layer, 6.0, True))
        x += length + 60
    return spans, lines


def test_short_lengths_in_mm_beside_long_ones_in_metres():
    spans, lines = _dimensioned(
        ("3.60", 3600), ("230", 230), ("4.25", 4250), ("115", 115), ("2.90", 2900), ("750", 750)
    )
    found = calibrate(spans, lines)
    assert (found.ratio, found.agreeing, found.samples) == (100.0, 6, 6)
    assert found.note == "1:100.00 from 6 of 6 dimensions (3 written in metres)."


def test_levels_and_stray_decimals_do_not_move_the_scale():
    """Millimetre dimensions with levels (3.60, 0.45) and an area on the same layer."""
    spans, lines = _dimensioned(
        ("3600", 3600), ("4250", 4250), ("2900", 2900), ("750", 750), ("1800", 1800)
    )
    strays, under = _dimensioned(
        ("3.60", 1000), ("0.45", 900), ("+3.60", 1200), ("12.96", 700), ("0.45", 400), y=300
    )
    found = calibrate(spans + strays, lines + under)
    assert (found.ratio, found.agreeing) == (100.0, 5)
    assert "metres" not in found.note
    # Alone they agree on nothing, and no scale is made of them.
    assert calibrate(strays, under).ratio is None


@pytest.mark.parametrize(
    ("text", "mm"),
    [
        ("900", 900),
        ("0.90", 900),
        ("0.9 M", 900),
        ("2.105 m", 2105),
        ("0", 0),
        ("3'-0\"", 914),  # 36 in x 25.4 = 914.4
        ("2'-6 1/2\"", 775),  # 30.5 in x 25.4 = 774.7
        ('36"', 914),
        ("7'", 2134),  # 84 in x 25.4 = 2133.6
        ("900 LVL", None),
        ("-", None),
        ("D1", None),
    ],
)
def test_a_length_in_a_schedule_cell(text, mm):
    assert parse_length(text) == mm


def _sized(tmp_path, rows):
    return {
        r.tag: r
        for r in extract_drawing(build_schedule_sheet(tmp_path / "s.pdf", rows)).schedule_rows
    }


def test_sills_and_lintels_in_metres(tmp_path):
    rows = _sized(
        tmp_path,
        [
            ("D1", "1.00 X 2.10", "-", "2.10"),
            ("W1", "1.50 X 1.20", "0.90", "2.10"),
            ("W2", "1.20 X 1.20", "0.9 M", "2.1 M"),
            ("W3", "1.20 X 1.50", "0.90", "2.10"),  # 2100 - 900 is not 1500
        ],
    )
    assert [(r.width_mm, r.height_mm, r.sill_mm, r.lintel_mm) for r in rows.values()] == [
        (1000, 2100, 0, 2100),
        (1500, 1200, 900, 2100),
        (1200, 1200, 900, 2100),
        (1200, 1500, 900, 2100),
    ]
    assert not rows["W1"].notes and not rows["W2"].notes
    assert rows["W3"].notes == ["Lintel 2100 - sill 900 = 1200, but the height is 1500."]


def test_sills_and_lintels_in_feet_and_inches(tmp_path):
    rows = _sized(
        tmp_path,
        [
            ("D1", "3'-0\" X 7'-0\"", "-", "7'-0\""),
            # 5'-0" = 1524; 4'-0" = 1219.2; 3'-0" = 914.4; 7'-0" = 2133.6 mm. Each is rounded
            # on its own: 2134 - 914 = 1220 is the height, not a disagreement of 1 mm.
            ("W1", "5'-0\" X 4'-0\"", "3'-0\"", "7'-0\""),
            ("W2", "5'-0\" X 4'-0\"", "2'-0\"", "7'-0\""),
        ],
    )
    assert [(r.width_mm, r.height_mm, r.sill_mm, r.lintel_mm) for r in rows.values()] == [
        (914, 2134, 0, 2134),
        (1524, 1219, 914, 2134),
        (1524, 1219, 610, 2134),
    ]
    assert not rows["W1"].notes and not rows["W1"].needs_review
    assert rows["W2"].notes == ["Lintel 2134 - sill 610 = 1524, but the height is 1219."]


def test_one_mm_apart_in_a_schedule_in_mm_is_still_said(tmp_path):
    rows = _sized(
        tmp_path,
        [("D1", "900X2100", "-", "2100"), ("W1", "1500X1200", "900", "2101")],
    )
    assert rows["W1"].notes == ["Lintel 2101 - sill 900 = 1201, but the height is 1200."]


# -- mirrored and turned blocks ------------------------------------------------------------------

_MIDDLE = ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER


def _flat_in_a_block(path, *, labels="mtext", **insert):
    """The sample plan's DXF with the plan drawn in a block and inserted once (its schedule and
    title stay beside it). ``labels="text"`` writes each room's name and size as two TEXTs."""
    doc = ezdxf.readfile(build_floor_dxf(path))
    msp, block = doc.modelspace(), doc.blocks.new("FLAT")
    for e in list(msp):
        if e.dxftype() == "TEXT" and e.dxf.insert.x > 13900:
            continue
        if e.dxftype() == "MTEXT" and labels == "text":
            lines, at = e.plain_text(split=True), e.dxf.insert
            for i, line in enumerate(reversed(lines)):
                block.add_text(line, height=150, dxfattribs={"layer": "A-TEXT"}).set_placement(
                    (at.x, at.y - 125 + 250 * i), align=_MIDDLE
                )
            msp.delete_entity(e)
        else:
            msp.move_to_layout(e, block)
    msp.add_blockref("FLAT", insert.pop("at", (0, 0)), dxfattribs=insert)
    doc.saveas(path)
    return path


def _read_dxf(path):
    pdf, info = convert_dxf(path.read_bytes())
    path.with_suffix(".pdf").write_bytes(pdf)
    return extract_drawing(path.with_suffix(".pdf"), known_ratio=info.ratio)


def _rooms(ex):
    return sorted((s.name, s.length_mm, s.breadth_mm) for s in ex.geometry.spaces)


@pytest.fixture(scope="module")
def flat(tmp_path_factory):
    return _read_dxf(_flat_in_a_block(tmp_path_factory.mktemp("flat") / "flat.dxf"))


@pytest.mark.parametrize("labels", ["mtext", "text"])
@pytest.mark.parametrize(
    "insert",
    [
        {"xscale": -1, "at": (12000, 0)},
        {"yscale": -1, "at": (0, -9000)},
        {"xscale": -1, "rotation": 180, "at": (0, -9000)},
        {"rotation": 180, "at": (12000, -9000)},
        {"xscale": -1, "yscale": -1, "at": (12000, -9000)},
    ],
    ids=["left to right", "top to bottom", "mirrored and turned", "turned", "both ways"],
)
def test_a_flat_inserted_mirrored_or_turned_keeps_its_names_and_tags(
    flat, tmp_path, insert, labels
):
    ex = _read_dxf(_flat_in_a_block(tmp_path / "m.dxf", labels=labels, **insert))
    assert {name for name, _, _ in _rooms(flat)} >= {"OFFICE", "TOILET", "CORRIDOR"}
    assert _rooms(ex) == _rooms(flat)
    assert _openings(ex) == _openings(flat)
    assert ex.tag_counts() == flat.tag_counts()
    # Every label stands in its own room, none beside the plan.
    assert not any("outside" in i for i in ex.issues)


def test_a_mirrored_text_stands_where_the_block_has_it(tmp_path):
    """Block text at x 1000 to the right, inserted mirrored at x 10000: it ends at 9000, and
    reads from left to right. One drawn backwards in CAD likewise."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp, block = doc.modelspace(), doc.blocks.new("B")
    msp.add_line((0, 0), (10000, 0), dxfattribs={"layer": "L"})
    msp.add_line((0, 0), (0, 10000), dxfattribs={"layer": "L"})
    block.add_text("KITCHEN", height=200).set_placement((1000, 2000))
    msp.add_blockref("B", (10000, 0), dxfattribs={"xscale": -1})
    msp.add_text("PANTRY", height=200, dxfattribs={"text_generation_flag": 2}).set_placement(
        (5000, 4000)
    )
    path = tmp_path / "t.dxf"
    doc.saveas(path)
    pdf, info = convert_dxf(path.read_bytes())
    path.with_suffix(".pdf").write_bytes(pdf)
    mm = info.ratio * PT_TO_PAPER_MM  # per page point; the page starts 36 pt before the lines
    spans = {s.text: s for s in read_page(path.with_suffix(".pdf")).spans}
    kitchen, pantry = spans["KITCHEN"], spans["PANTRY"]
    assert (kitchen.x1 - 36) * mm == pytest.approx(9000, abs=30)
    assert (pantry.x1 - 36) * mm == pytest.approx(5000, abs=30)
    assert kitchen.x0 < kitchen.x1 and kitchen.horizontal


# -- a DXF header that states other units than it was drawn in -----------------------------------


def _with_header(path, code, scale=1.0):
    """The sample DXF (drawn in mm) with $INSUNITS ``code``, its coordinates times ``scale``."""
    doc = ezdxf.readfile(build_floor_dxf(path))
    if scale != 1.0:
        for e in [e for e in doc.modelspace() if e.dxftype() == "DIMENSION"]:
            e.dxf.text = str(round(e.get_measurement()))  # the text stays the length in mm
            e.render()
        for e in doc.modelspace():
            e.scale_uniform(scale)
    doc.header["$INSUNITS"] = code
    doc.saveas(path)
    return path


def _read_stated(path):
    pdf, info = convert_dxf(path.read_bytes())
    path.with_suffix(".pdf").write_bytes(pdf)
    ex = extract_drawing(path.with_suffix(".pdf"), known_ratio=info.ratio, known_units=info.units)
    return ex, info


@pytest.mark.parametrize(
    ("code", "units", "times"),
    [(1, "inches", "25.4"), (6, "m", "1000"), (2, "feet", "304.8"), (5, "cm", "10")],
)
def test_a_dxf_drawn_in_mm_that_states_other_units_is_said(tmp_path, code, units, times):
    ex, info = _read_stated(_with_header(tmp_path / "u.dxf", code))
    # The scale stays the one stated, never changed without a person.
    assert (ex.scale.ratio, ex.scale.source) == (info.ratio, "units")
    assert ex.scale.doubt is not None
    assert ex.scale.doubt.startswith(
        f"The DXF states its units as {units}, but it reads as if it was drawn in mm. "
        "The dimension text suggests 1:"
    )
    assert f"every length read here is {times} times too long" in ex.scale.doubt
    assert "Use the dimension text, not the DXF units" in ex.scale.doubt
    assert any(ex.scale.doubt in issue for issue in ex.issues)


def test_a_dxf_whose_units_are_right_has_no_doubt(tmp_path):
    ex, _ = _read_stated(_with_header(tmp_path / "u.dxf", 4))
    assert ex.scale.doubt is None
    assert ex.scale.note == "1:100 from the drawing units (exact)."


def test_a_plan_without_dimensions_that_would_be_300_m_long(tmp_path):
    """No dimension to compare with: a plan 12 m long in mm is 305 m long in inches."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 1
    doc.layers.add("A-WALL")
    msp = doc.modelspace()
    for y in (0, 230, 8770, 9000):
        msp.add_line((0, y), (12100, y), dxfattribs={"layer": "A-WALL"})
    path = tmp_path / "long.dxf"
    doc.saveas(path)
    ex, _ = _read_stated(path)
    assert ex.scale.doubt == (
        "The DXF states its units as inches: so read, the drawing is 307 m across. Drawn in mm "
        "it is 12.1 m. Nothing was changed: check a length you know with measure, and set the "
        "scale by hand or the units in CAD if it is wrong."
    )
    doc.header["$INSUNITS"] = 4
    doc.saveas(path)
    assert _read_stated(path)[0].scale.doubt is None


def test_the_check_names_a_dxf_whose_units_are_in_doubt(tmp_path):
    p = Project(tmp_path)
    did = p.upload(_with_header(tmp_path / "u.dxf", 1))
    (found,) = of(p.check(), "SCALE_UNITS_DOUBT")
    assert found["text"].startswith("u.dxf, page 1: The DXF states its units as inches")
    assert (found["drawing"], found["severity"], found["tab"]) == (did, "check", "drawings")
    # Reading it by its dimensions, as the finding says, settles it.
    r = p.client.post(p.url(f"/drawings/{did}/read"), json={"scale": {"source": "dimensions"}})
    assert r.status_code == 200, r.text
    assert of(p.check(), "SCALE_UNITS_DOUBT") == []


# -- CAD tables, multileaders and multilines -----------------------------------------------------


def _with_table(doc, rows, *, block="*T1", at=(0, 0), turned=False):
    """The DXF's text with an ACAD_TABLE as AutoCAD writes one: its cells drawn in a block."""
    if block in doc.blocks:
        doc.blocks.delete_block(block, safe=False)
    if rows:
        cells = doc.blocks.new(block)
        for i, row in enumerate(rows):
            for j, text in enumerate(row):
                cells.add_mtext(
                    text, dxfattribs={"layer": "A-TEXT", "char_height": 180}
                ).set_location((1300 * j + (1200 if j > 1 else 0), -400 * i))
    out = io.StringIO()
    doc.write(out)
    text = out.getvalue()
    tags = [(0, "ACAD_TABLE"), (5, "FFF1"), (330, doc.modelspace().layout_key)]
    tags += [(100, "AcDbEntity"), (8, "A-TEXT"), (100, "AcDbBlockReference"), (2, block)]
    tags += [(10, at[0]), (20, at[1]), (30, 0.0), (100, "AcDbTable"), (91, 0), (92, 0)]
    if turned:
        tags += [(11, 0.0), (21, 1.0), (31, 0.0)]
    entity = "".join(f"{code:>3}\n{value}\n" for code, value in tags)
    at_end = text.index("  0\nENDSEC\n", text.index("  2\nENTITIES\n"))
    return (text[:at_end] + entity + text[at_end:]).encode("utf-8")


def test_a_schedule_drawn_as_a_cad_table_is_read(tmp_path):
    doc = ezdxf.readfile(build_floor_dxf(tmp_path / "t.dxf"))
    for e in list(doc.modelspace().query("TEXT")):
        if e.dxf.insert.x > 13900 and e.dxf.insert.y > -7000:
            doc.modelspace().delete_entity(e)  # the schedule in single texts
    rows = [
        ("DOOR AND WINDOW SCHEDULE",),
        ("TYPE", "SIZE (W X H)", "SILL", "LINTEL"),
        ("D1", "1000X2100", "-", "2100"),
        ("W1", "1500X1500", "900", "2400"),
    ]
    pdf, info = convert_dxf(_with_table(doc, rows, at=(14000, 0)))
    assert info.skipped == {}
    (tmp_path / "t.pdf").write_bytes(pdf)
    ex = extract_drawing(tmp_path / "t.pdf", known_ratio=info.ratio)
    assert [(r.tag, r.width_mm, r.height_mm, r.sill_mm) for r in ex.schedule_rows] == [
        ("D1", 1000, 2100, 0),
        ("W1", 1500, 1500, 900),
    ]
    # A table whose cells are not in the file is named, not passed over.
    _, info = convert_dxf(_with_table(doc, []))
    assert info.skipped == {"ACAD_TABLE": 1}
    # So is one set at an angle: its block is drawn square, its cells would land elsewhere.
    _, info = convert_dxf(_with_table(doc, rows, at=(14000, 0), turned=True))
    assert info.skipped == {"ACAD_TABLE": 1}


def test_a_tag_in_a_multileader_and_walls_drawn_as_multilines(tmp_path):
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    for name in ("A-WALL", "A-DOOR-TAGS"):
        doc.layers.add(name)
    msp = doc.modelspace()
    # A wall 230 thick round 8000 x 6000: the style's lines stand 0.5 x 230 either side.
    msp.add_mline(
        [(0, 0), (8000, 0), (8000, 6000), (0, 6000)],
        close=True,
        dxfattribs={"layer": "A-WALL", "scale_factor": 230, "justification": 1},
    )
    leader = msp.add_multileader_mtext("Standard", dxfattribs={"layer": "A-DOOR-TAGS"})
    leader.set_content("W1", char_height=150)
    leader.add_leader_line(ezdxf.render.mleader.ConnectionSide.left, [Vec2(1000, 0)])
    leader.build(insert=Vec2(2000, 2000))
    path = tmp_path / "m.dxf"
    doc.saveas(path)
    pdf, info = convert_dxf(path.read_bytes())
    assert info.skipped == {}
    path.with_suffix(".pdf").write_bytes(pdf)
    ex = extract_drawing(path.with_suffix(".pdf"), known_ratio=info.ratio)
    assert [(t.tag, t.layer) for t in ex.tags] == [("W1", "A-DOOR-TAGS")]
    (room,) = ex.geometry.spaces
    # Inside faces: 8000 - 230 by 6000 - 230.
    assert (room.length_mm, room.breadth_mm) == (7770, 5770)
    assert {w.thickness_mm for w in ex.geometry.walls} == {230}


def test_the_check_names_what_a_dxf_holds_that_is_not_drawn(tmp_path):
    p = Project(tmp_path)
    path = build_floor_dxf(tmp_path / "r.dxf")
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    scan = doc.add_image_def("scan.png", (1000, 800))  # a plan attached as a picture
    for x in (30000, 40000):
        msp.add_image(scan, (x, 0), (9000, 7000), dxfattribs={"layer": "A-WALL"})
    msp.add_xline((0, 0), (1, 0))  # a construction line: nothing of the plan
    doc.saveas(path)
    did = p.upload(path)
    assert p.store.drawing_entry(p.pid, did)["dxf"]["skipped"] == {"IMAGE": 2, "XLINE": 1}
    (found,) = of(p.check(), "DXF_NOT_DRAWN")
    assert found["text"] == "r.dxf, page 1 holds what is not drawn or read: 2 IMAGE."
    assert (found["drawing"], found["severity"], found["tab"]) == (did, "check", "drawings")
    assert "explode" in found["reasons"][0]
