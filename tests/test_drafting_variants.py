"""The same drawing in another office's hand (audit of December 2026, finding 9): tags with a
hyphen, several tags in one schedule row, metres, mirrored blocks. Synthetic drawings only."""

import re
from collections import Counter

import pymupdf
import pytest

from buildmetric.app.store import starter_model
from buildmetric.drawing import extract_drawing
from buildmetric.drawing.draft import apply_extraction
from buildmetric.drawing.groups import several_tags
from buildmetric.drawing.labels import find_room_labels, find_tags
from buildmetric.drawing.pdf import read_page
from tests.drawing_builder import build_floor_plan, build_schedule_sheet, retext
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
