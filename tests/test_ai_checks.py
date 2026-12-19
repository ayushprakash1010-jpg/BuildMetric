"""The checks that cost no request: what speaks for and against an AI reading, by code."""

import json

import pymupdf
import pytest

from buildmetric.ai import checks, pictures
from buildmetric.ai.client import DEFAULT_MODEL
from buildmetric.ai.settings import load_settings
from buildmetric.ai.tasks import CALCULATORS
from buildmetric.drawing.pdf import Mark, Span
from buildmetric.geometry.models import OpeningGeom, SpaceGeom


def _opening(oid, box, width=900, tag=None):
    return OpeningGeom(
        id=oid, tag=tag, bbox=box, width_mm=width, thickness_mm=230, wall=None, spaces=[]
    )


def _space(sid, length, breadth, labels=()):
    return SpaceGeom(
        id=sid, label=None, labels=list(labels), name=None, polygon=[], bbox=(0, 0, 1, 1),
        area_m2=1, length_mm=length, breadth_mm=breadth, rectangular=True,
    )  # fmt: skip


def _span(text, x, y, width=10.0):
    return Span(text, x, y, x + width, y + 6, "T", 6, True)


def test_an_opening_read_twice_is_found_and_the_tagged_one_kept():
    doors = [
        _opening("O4", (100, 100, 130, 106)),
        _opening("O10", (102, 100, 132, 106), tag="D1"),
        _opening("O11", (140, 100, 170, 106)),
    ]
    # O4 and O10 share 28 + 2 of 32 x 8 pt: one opening; O11 stands 10 pt beside them.
    assert checks.duplicates(doors) == {"O4": "O10"}


def test_a_door_swing_tells_a_door_from_a_window():
    # 900 mm at 1:100 (35.28 mm a point) is 25.5 pt; an arc about that size at the opening.
    op = _opening("O1", (100, 100, 125.5, 106.5))
    arc = Mark(100, 106, 125, 131, "L", curved=True)
    circle = Mark(100, 106, 125, 131, "L", curved=True, closed=True)
    far = Mark(300, 106, 325, 131, "L", curved=True)
    small = Mark(100, 106, 104, 110, "L", curved=True)
    assert checks.swing_at(op, [arc], 35.28)
    assert not any(checks.swing_at(op, [m], 35.28) for m in (circle, far, small))
    verdict, reasons = checks.settle(checks.check_tag("W1", op, {"W1": 900}, [], set(), True))
    assert verdict == "conflict" and "door swing" in reasons[0]


def test_a_tag_against_the_schedule_and_the_text():
    op = _opening("O1", (100, 100, 125, 106))

    def verdict(tag, widths, spans=(), taken=()):
        return checks.settle(checks.check_tag(tag, op, widths, list(spans), set(taken), False))[0]

    beside = _span("D1", 105, 120)
    assert verdict("D1", {"D1": 940}) == "read_once"  # 40 mm apart: the same size
    assert verdict("D1", {"D1": 960}) == "conflict"  # 60 mm apart
    assert verdict("D9", {"D1": 900}) == "conflict"  # no such type
    assert verdict("D9", {}) == "read_once"  # no schedule at all says nothing either way
    assert verdict("D1", {"D1": 900}, [beside]) == "checked"
    box = (beside.x0, beside.y0, beside.x1, beside.y1)
    assert verdict("D1", {"D1": 900}, [beside], [box]) == "conflict"  # another opening's tag


def test_sizes_that_disagree_alike_point_to_the_scale():
    # Printed 3600 x 3000, drawn 1800 x 1500: every space half its printed size, 1:50 for 1:100.
    spaces = [((3600, 3000), _space(f"S{i}", 1800, 1500)) for i in range(3)]
    doubt = checks.scale_doubt(spaces, 50)
    assert "2.00 times" in doubt and "1:100 rather than 1:50" in doubt
    assert checks.scale_doubt(spaces[:2], 50) is None  # two could be chance
    right = [((3600, 3000), _space(f"S{i}", 3610, 2990)) for i in range(5)]
    assert checks.scale_doubt(right, 100) is None


@pytest.mark.parametrize(
    ("value", "unit", "mm"),
    [(1.2, "m", 1200), ("0.9", "m", 900), (90, "cm", 900), (900, "mm", 900),
     (900, "inch", None), ("3'0\"", "mm", None), (None, "mm", None), (True, "mm", None),
     (-5, "mm", None), (1.2345, "m", None)],
)  # fmt: skip
def test_numbers_are_converted_exactly_or_not_at_all(value, unit, mm):
    assert checks.to_mm(value, unit) == mm


def test_a_schedule_row_must_add_up():
    def row(width, height, sill, lintel):
        return checks.check_row("W1", [], [], sizes=(width, height), sill=sill, lintel=lintel)

    assert row(1500, 1500, 900, 2400).against == []  # 900 + 1500 = 2400
    assert "not the lintel level 2100" in row(1500, 1500, 900, 2100).against[0]
    assert "width was not read" in row(None, 1500, None, None).against[0]
    assert "unlikely" in row(15, 1500, None, None).against[0]


@pytest.mark.parametrize(
    ("description", "unit", "calculator"),
    [
        ("Centering and shuttering for columns, pillars", "Sqm", "column_formwork"),
        ("12 mm cement plaster on walls", "Sqm", "wall_plaster"),
        ("Thermo-mechanically treated bars Fe500", "Kg", "reinforcement"),
        ("Providing glazed tiles in dado", "Sqm", "dado"),
        ("Brick work in superstructure", "Nos", None),  # its unit does not suit brickwork
        ("Wash basin", "Nos", None),
    ],
)
def test_what_an_items_own_words_name(description, unit, calculator):
    assert checks.calculator_by_words(description, unit) == calculator


def test_every_shape_is_asked_about_once_however_large_the_plan():
    shapes = [
        pictures.Shape(f"S{i}", (x * 90.0, y * 90.0, x * 90 + 60.0, y * 90 + 60.0), True)
        for i, (x, y) in enumerate((x, y) for x in range(30) for y in range(5))
    ]
    tiles = pictures.tiles(shapes)
    assert sorted(s.id for t in tiles for s in t.shapes) == sorted(s.id for s in shapes)
    assert all(len(t.shapes) <= pictures.MAX_MARKS for t in tiles)


def test_our_labels_never_look_like_the_drawings_tags():
    assert pictures.letters(["D1", "ROOM"]) == ("Z", "Q")
    assert pictures.letters(["Q1", "Z2", "D1"]) == ("Y", "X")


def test_the_marked_picture_matches_the_clean_one(tmp_path):
    doc = pymupdf.open()
    doc.new_page(width=600, height=400).draw_rect((50, 50, 300, 200))
    path = tmp_path / "p.pdf"
    doc.save(path)
    doc.close()
    shape = pictures.Shape("S1", (50, 50, 300, 200), True)
    clean, marked = pictures.plan_pictures(path, 0, pictures.tiles([shape])[0], {"S1": "Z1"})
    a, b = (pymupdf.Pixmap(p.data) for p in (clean, marked))
    assert abs(a.width - b.width) <= 1 and abs(a.height - b.height) <= 1
    assert clean.data != marked.data


def test_the_old_default_model_becomes_the_new_one(tmp_path):
    saved = {"ai": {"model": "gemini-flash-latest", "api_key": "k" * 30}}
    (tmp_path / "settings.json").write_text(json.dumps(saved))
    assert load_settings(tmp_path).model == DEFAULT_MODEL == "gemini-3.5-flash-lite"
    saved["ai"]["model"] = "gemini-chosen"
    (tmp_path / "settings.json").write_text(json.dumps(saved))
    assert load_settings(tmp_path).model == "gemini-chosen"  # a person's choice is kept


def test_manual_is_never_suggested():
    assert "manual" not in CALCULATORS and "derived" in CALCULATORS
