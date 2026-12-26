"""Review notes on what a line was measured from (``takeoff/doubts.py``): the line needs review
with the note, and no quantity changes."""

from decimal import Decimal

import pytest

from buildmetric.app.review import apply_review, fingerprint, record
from buildmetric.model.enums import Status
from tests.helpers import (
    item,
    item_result,
    level,
    make_model,
    opening,
    opening_type,
    room,
    rules,
    takeoff,
    wall,
)

NOTE = "Name read by AI: check it."


def _model(**notes):
    """Two rooms alike with a door, a window between neither, and a wall."""

    def noted(key):
        return {"review_note": notes[key]} if key in notes else {}

    return make_model(
        levels=[level(**noted("level"))],
        rooms=[
            room("R1", finishes={"flooring": "tile", "wall_plaster": "cp"}, **noted("R1")),
            room("R2", finishes={"flooring": "tile", "wall_plaster": "cp"}, **noted("R2")),
            room(
                "R3",
                name="Hall",
                plaster_height_mm=2700,
                finishes={"wall_plaster": "cp"},
                **noted("R3"),
            ),
        ],
        opening_types=[
            opening_type("W1", "window", 2000, 1500, 900, **noted("W1")),
            opening_type("V1", "ventilator", 300, 300, 2100, **noted("V1")),
        ],
        openings=[
            opening("O1", "W1", spaces=["R1"], wall="W-1", **noted("O1")),
            opening("O2", "V1", spaces=["R1"], wall="W-1"),
        ],
        walls=[wall("W-1", 4000, 230, **noted("W-1"))],
        items=[
            item("1", "flooring", finish="tile", **noted("item")),
            item("2", "wall_plaster", finish="cp"),
            item("3", "brickwork", "Cum"),
        ],
    )


def _noted_lines(result, code):
    return [
        (ln.description or ln.location, ln.status)
        for ln in item_result(result, code).lines
        if any(NOTE in n for n in ln.notes)
    ]


def test_a_note_never_changes_a_quantity_and_marks_only_its_lines():
    plain, marked = takeoff(_model()), takeoff(_model(R2=NOTE))
    for a, b in zip(plain.items, marked.items, strict=True):
        assert a.total == b.total
        assert [ln.quantity for ln in a.lines] == [ln.quantity for ln in b.lines]
    # R1 and R2 are alike and merged into one line, 2 x 3.600 x 3.200 = 23.04: noted as a whole.
    (floor,) = item_result(marked, "1").lines
    assert (floor.nos, floor.quantity) == (Decimal(2), Decimal("23.04"))
    assert floor.status == Status.NEEDS_REVIEW
    assert floor.notes[-1] == f"R2: {NOTE}"
    assert item_result(plain, "1").lines[0].status == Status.CALCULATED
    assert not _noted_lines(marked, "3")  # the wall has nothing to do with the room's name
    (issue,) = [i for i in marked.issues if i.code == "REVIEW_NOTES_OPEN"]
    assert issue.entities == ["R2"] and "1 room(s)" in issue.message
    assert not [i for i in plain.issues if i.code == "REVIEW_NOTES_OPEN"]


def test_a_noted_opening_type_marks_every_line_its_size_enters():
    marked = takeoff(_model(W1=NOTE))
    # Plaster of R1: the deduction of W1; brickwork: the deduction of W1. The walls themselves
    # do not depend on the window's size.
    assert [s for _, s in _noted_lines(marked, "2")] == [Status.NEEDS_REVIEW]
    assert [s for _, s in _noted_lines(marked, "3")] == [Status.NEEDS_REVIEW]
    assert _noted_lines(marked, "1") == []
    # A ventilator of 0.09 m2 is too small to deduct: no line shows it, the issue still does.
    small = takeoff(_model(V1=NOTE))
    assert _noted_lines(small, "2") == []
    (issue,) = [i for i in small.issues if i.code == "REVIEW_NOTES_OPEN"]
    assert issue.entities == ["V1"]


def test_a_level_note_marks_only_lines_measured_with_the_levels_height():
    marked = takeoff(_model(level=NOTE))
    plaster = item_result(marked, "2").lines
    # R3 gives its own plaster height (2700): its lines do not rest on the level's.
    assert {ln.status for ln in plaster if ln.sources == ["R3"]} == {Status.CALCULATED}
    assert all(
        ln.status == Status.NEEDS_REVIEW and ln.notes[-1] == f"Level GF: {NOTE}"
        for ln in plaster
        if "R3" not in ln.sources
    )
    assert _noted_lines(marked, "1") == []  # a floor has no height
    assert len(_noted_lines(marked, "3")) == len(item_result(marked, "3").lines)


def test_a_noted_item_marks_all_its_lines_and_the_items_derived_from_it():
    data = _model(item=NOTE).model_dump(mode="json")
    data["boq_items"].append(
        item("4", "derived", derived=[{"description": "Bedding", "level": "GF", "from_item": "1"}])
    )
    result = takeoff(type(_model()).model_validate(data))
    (floor,) = item_result(result, "1").lines
    assert (floor.status, floor.notes[-1]) == (Status.NEEDS_REVIEW, f"Item 1: {NOTE}")
    (bedding,) = item_result(result, "4").lines
    assert bedding.status == Status.NEEDS_REVIEW  # its source has a line to review
    assert bedding.quantity == floor.quantity


def test_bars_cut_to_a_columns_storey_height_take_the_levels_note():
    def model(**column):
        return make_model(
            levels=[level(storey_height_mm=3000, review_note=NOTE)],
            column_types=[{"tag": "C1", "width_mm": 300, "depth_mm": 450}],
            columns=[{"id": "K1", "type": "C1", "level": "GF", "count": 2, **column}],
            bar_groups=[
                {
                    "id": "B1",
                    "level": "GF",
                    "member": "K1",
                    "mark": "main",
                    "dia_mm": 16,
                    "shape": "straight",
                    "from_member": {"along": "height"},
                    "per_member": 4,
                }
            ],
            items=[item("9", "reinforcement", "Kg")],
        )

    (line,) = item_result(takeoff(model()), "9").lines
    assert line.status == Status.NEEDS_REVIEW and f"Level GF: {NOTE}" in line.notes
    (line,) = item_result(takeoff(model(height_mm=3000)), "9").lines
    assert line.status == Status.CALCULATED


def _bars(gid, member, mark="main"):
    return {
        "id": gid,
        "level": "GF",
        "member": member,
        "mark": mark,
        "dia_mm": 12,
        "shape": "straight",
        "segments": {"a": 2000},
        "per_member": 5,
        "laps": 0,
    }


def _frame(**notes):
    """A footing, a column, a beam and a slab, each with one group of 5 bars of 2 m."""

    def noted(key):
        return {"review_note": notes[key]} if key in notes else {}

    return make_model(
        levels=[level(storey_height_mm=3000)],
        footing_types=[
            {"tag": "F", "length_mm": 1500, "breadth_mm": 1500, "depth_mm": 300, **noted("F")}
        ],
        footings=[{"id": "F1", "level": "GF", "type": "F", **noted("F1")}],
        column_types=[{"tag": "C", "width_mm": 300, "depth_mm": 450, **noted("C")}],
        columns=[{"id": "C1", "type": "C", "level": "GF", **noted("C1")}],
        frame_beams=[
            {
                "id": "B1",
                "level": "GF",
                "description": "Beam",
                "width_mm": 230,
                "depth_mm": 450,
                "length_mm": 4000,
                **noted("B1"),
            }
        ],
        slabs=[
            {
                "id": "S1",
                "level": "GF",
                "description": "Slab",
                "length_mm": 4000,
                "breadth_mm": 3000,
                "thickness_mm": 120,
                **noted("S1"),
            }
        ],
        bar_groups=[_bars(f"G-{m}", m) for m in ("F1", "C1", "B1", "S1")],
        items=[item("9", "reinforcement", "Kg")],
    )


@pytest.mark.parametrize(
    ("key", "member", "note"),
    [
        ("F", "F1", f"Type F: {NOTE}"),
        ("F1", "F1", f"F1: {NOTE}"),
        ("C", "C1", f"Type C: {NOTE}"),
        ("C1", "C1", f"C1: {NOTE}"),
        ("B1", "B1", f"B1: {NOTE}"),
        ("S1", "S1", f"S1: {NOTE}"),
    ],
)
def test_a_note_on_a_member_or_its_type_reaches_its_bars_and_the_steel(key, member, note):
    result, plain = takeoff(_frame(**{key: NOTE})), takeoff(_frame())
    by_group = {ln.group: ln for ln in result.bbs.lines}
    assert by_group[f"G-{member}"].status == Status.NEEDS_REVIEW
    assert by_group[f"G-{member}"].notes == [note]
    others = [ln for gid, ln in by_group.items() if gid != f"G-{member}"]
    assert len(others) == 3
    assert {ln.status for ln in others} == {Status.CALCULATED}
    (line,) = item_result(result, "9").lines
    assert line.status == Status.NEEDS_REVIEW and note in line.notes
    # The weight stays: 4 groups x 5 bars x 2 m = 40 m; 40 x 0.888 = 35.52 kg.
    assert line.quantity == item_result(plain, "9").lines[0].quantity == Decimal("35.52")
    assert item_result(plain, "9").lines[0].status == Status.CALCULATED
    (issue,) = [i for i in result.issues if i.code == "REVIEW_NOTES_OPEN"]
    assert issue.entities == [key]


def test_a_bar_groups_own_note_is_said_once_and_listed():
    model = _frame(B1=NOTE)
    group = model.bar_groups[2].model_copy(update={"review_note": "Laps?"})
    model = model.model_copy(update={"bar_groups": [group]})
    result = takeoff(model)
    (bars,) = result.bbs.lines
    assert bars.notes == ["Laps?", f"B1: {NOTE}"]
    (issue,) = [i for i in result.issues if i.code == "REVIEW_NOTES_OPEN"]
    assert issue.entities == ["B1", "G-B1"]


def test_clearing_a_note_keeps_verifications_and_a_verified_line_stays_verified():
    noted_result, plain = takeoff(_model(R1=NOTE)), takeoff(_model())
    for a, b in zip(noted_result.items, plain.items, strict=True):
        assert [fingerprint(x) for x in a.lines] == [fingerprint(x) for x in b.lines]
    review: dict = {}
    record(review, item_result(noted_result, "1").lines, verified=True)
    again, lapsed = apply_review(takeoff(_model()), review)
    assert lapsed == 0 and item_result(again, "1").lines[0].status == Status.VERIFIED


def _verified(result, code="1"):
    review: dict = {}
    record(review, item_result(result, code).lines, verified=True)
    return review


def test_a_new_note_ends_a_verification_given_before_it():
    """The quantity is the same, but nobody has looked at what the note asks."""
    review = _verified(takeoff(_model()))
    result, lapsed = apply_review(takeoff(_model(R1=NOTE)), review)
    (line,) = item_result(result, "1").lines  # R1 and R2 are alike: one line
    assert (line.status, lapsed) == (Status.NEEDS_REVIEW, 1)
    assert any(NOTE in n for n in line.notes)
    # The line itself says that it was verified, and that this does not count any more.
    assert any("check the line again" in n for n in line.notes)
    # The note cleared: the line is as it was verified.
    result, lapsed = apply_review(takeoff(_model()), review)
    assert (item_result(result, "1").lines[0].status, lapsed) == (Status.VERIFIED, 0)


def test_a_line_verified_with_its_note_stays_until_another_note_comes():
    review = _verified(takeoff(_model(R1=NOTE)))
    result, lapsed = apply_review(takeoff(_model(R1=NOTE)), review)
    assert (item_result(result, "1").lines[0].status, lapsed) == (Status.VERIFIED, 0)
    result, lapsed = apply_review(takeoff(_model(R1=NOTE, R2="Is it tiled?")), review)
    assert (item_result(result, "1").lines[0].status, lapsed) == (Status.NEEDS_REVIEW, 1)
    # Looked at again, with both notes.
    review = _verified(takeoff(_model(R1=NOTE, R2="Is it tiled?")))
    result, lapsed = apply_review(takeoff(_model(R2="Is it tiled?")), review)
    assert (item_result(result, "1").lines[0].status, lapsed) == (Status.VERIFIED, 0)


def test_a_verification_kept_without_its_notes_does_not_cover_a_doubt():
    """Recorded before the notes were kept with it: whether the note was seen is not known."""
    review = _verified(takeoff(_model()))
    for entry in review["verified"].values():
        entry.pop("notes")
        entry.pop("status")
    result, lapsed = apply_review(takeoff(_model()), review)
    assert (item_result(result, "1").lines[0].status, lapsed) == (Status.VERIFIED, 0)
    result, lapsed = apply_review(takeoff(_model(R1=NOTE)), review)
    assert (item_result(result, "1").lines[0].status, lapsed) == (Status.NEEDS_REVIEW, 1)


@pytest.mark.parametrize("key", ["level", "R1", "W1", "O1", "W-1", "item"])
def test_every_note_reaches_a_line_or_an_issue_also_with_rounded_totals(key):
    result = takeoff(_model(**{key: NOTE}), rules({"rounding.round_at": "item_total"}))
    assert any(i.code == "REVIEW_NOTES_OPEN" for i in result.issues)
    assert any(_noted_lines(result, code) for code in ("1", "2", "3"))
