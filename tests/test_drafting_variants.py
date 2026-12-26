"""The same drawing in another office's hand (audit of December 2026, finding 9): tags with a
hyphen, several tags in one schedule row, metres, mirrored blocks. Synthetic drawings only."""

import re
from collections import Counter

import pymupdf
import pytest

from buildmetric.app.store import starter_model
from buildmetric.drawing import extract_drawing
from buildmetric.drawing.draft import apply_extraction
from buildmetric.drawing.labels import find_room_labels, find_tags
from buildmetric.drawing.pdf import read_page
from tests.drawing_builder import build_floor_plan, retext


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
