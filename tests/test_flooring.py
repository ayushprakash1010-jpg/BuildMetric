"""Flooring: room areas (Nos x L x B) plus door-sill strips (width x wall thickness)."""

from decimal import Decimal as D

import pytest

from buildmetric.model.enums import Severity, Status
from tests.helpers import (
    item,
    item_result,
    make_model,
    opening,
    opening_type,
    room,
    rows,
    rules,
    takeoff,
)

VITRIFIED = item("5", "flooring", finish="vitrified")
KOTA = item("6", "flooring", finish="kota")
D2 = opening_type("D2", "door", 900, 2100)
W1 = opening_type("W1", "window", 1200, 1500, sill=900)
FLOOR = {"flooring": "vitrified"}


def test_identical_rooms_and_door_sills():
    # The measurement-sheet pattern "Room (3600 X 3200) 12 x 3.600 x 3.200" plus door sills.
    model = make_model(
        opening_types=[D2],
        rooms=[room("R", count=12, finishes=FLOOR)],
        openings=[opening("O-D2", "D2", count=30, spaces=["R"], wall_thickness_mm=230)],
        items=[VITRIFIED],
    )
    result = item_result(takeoff(model), "5")
    assert rows(result.lines) == [
        ("Room (3600 X 3200)", D(12), D("138.240")),  # 12 x 3.600 x 3.200
        ("Door (D2)", D(30), D("6.210")),  # 30 x 0.900 x 0.230
    ]
    assert result.total == D("144.450")  # 138.240 + 6.210
    assert result.status == Status.CALCULATED
    assert result.lines[1].rule_refs == ["flooring.include_door_sills"]


def _room_and_corridor(sill_finish):
    return make_model(
        opening_types=[D2],
        rooms=[
            room("R", finishes=FLOOR),
            room("C", 6000, 1800, name="Corridor", finishes={"flooring": "kota"}),
        ],
        openings=[
            opening("O", "D2", spaces=["R", "C"], wall_thickness_mm=230, sill_finish=sill_finish)
        ],
        items=[VITRIFIED, KOTA],
    )


def test_sill_goes_to_the_named_sill_finish():
    result = takeoff(_room_and_corridor(sill_finish="kota"))
    assert rows(item_result(result, "5").lines) == [
        ("Room (3600 X 3200)", D(1), D("11.520")),  # 1 x 3.600 x 3.200
    ]
    kota = item_result(result, "6")
    assert rows(kota.lines) == [
        ("Corridor (6000 X 1800)", D(1), D("10.800")),  # 1 x 6.000 x 1.800
        ("Door (D2)", D(1), D("0.207")),  # 1 x 0.900 x 0.230
    ]
    assert kota.status == Status.CALCULATED


def test_ambiguous_sill_is_assigned_and_flagged_for_review():
    # Vitrified on one side, kota on the other, and no sill_finish given.
    result = takeoff(_room_and_corridor(sill_finish=None))
    vitrified = item_result(result, "5")
    sill = vitrified.lines[-1]
    assert (sill.description, sill.quantity) == ("Door (D2)", D("0.207"))  # 1 x 0.900 x 0.230
    assert sill.status == Status.NEEDS_REVIEW
    assert "Set sill_finish to confirm" in sill.notes[0]
    assert vitrified.status == Status.NEEDS_REVIEW
    assert [ln.description for ln in item_result(result, "6").lines] == ["Corridor (6000 X 1800)"]


def test_unknown_wall_thickness_is_missing_info_not_zero():
    model = make_model(
        opening_types=[D2],
        rooms=[room("R", finishes=FLOOR)],
        openings=[opening("O", "D2", spaces=["R"])],
        items=[VITRIFIED],
    )
    result = item_result(takeoff(model), "5")
    sill = result.lines[-1]
    assert (sill.status, sill.quantity) == (Status.MISSING_INFO, None)
    assert result.total == D("11.520")  # only the room: 1 x 3.600 x 3.200
    assert result.status == Status.MISSING_INFO


def test_windows_get_no_sill_strip():
    model = make_model(
        opening_types=[W1],
        rooms=[room("R", finishes=FLOOR)],
        openings=[opening("O", "W1", spaces=["R"], wall_thickness_mm=230)],
        items=[VITRIFIED],
    )
    assert [ln.description for ln in item_result(takeoff(model), "5").lines] == [
        "Room (3600 X 3200)"
    ]


def test_door_sills_follow_the_rule_set():
    result = takeoff(
        _room_and_corridor(sill_finish="kota"), rules({"flooring.include_door_sills": False})
    )
    assert all(ln.description != "Door (D2)" for ln in result.all_lines())


def test_unknown_door_tag_is_reported_not_guessed():
    model = make_model(
        rooms=[room("R", finishes=FLOOR)],
        openings=[opening("O-G7", "G7", count=2, spaces=["R"], wall_thickness_mm=230)],
        items=[VITRIFIED],
    )
    result = takeoff(model)
    assert len(item_result(result, "5").lines) == 1  # no sill for an unknown size
    issue = next(i for i in result.issues if i.code == "TAG_NOT_IN_SCHEDULE")
    assert issue.severity == Severity.ERROR
    assert issue.entities == ["O-G7"]
    assert "used 2 time(s)" in issue.message


def test_sill_finish_without_a_flooring_item_is_reported():
    model = make_model(
        opening_types=[D2],
        rooms=[room("R", finishes=FLOOR)],
        openings=[opening("O", "D2", spaces=["R"], wall_thickness_mm=230, sill_finish="granite")],
        items=[VITRIFIED],
    )
    issue = next(i for i in takeoff(model).issues if i.code == "SILL_NOT_MEASURED")
    assert issue.entities == ["O"]
    assert "'granite' has no flooring BOQ item" in issue.message


def test_cutouts_of_an_l_shaped_room_are_deducted():
    # An L-shaped hall 6000 x 4000 overall, missing a 3000 x 2000 corner; two such halls.
    ceiling = item("7", "ceiling_plaster", finish="ceiling12")
    model = make_model(
        rooms=[
            room(
                "H",
                6000,
                4000,
                name="Hall",
                count=2,
                cutouts=[{"length_mm": 3000, "breadth_mm": 2000}],
                finishes={"flooring": "vitrified", "ceiling_plaster": "ceiling12"},
            )
        ],
        items=[VITRIFIED, ceiling],
    )
    result = takeoff(model)
    for code in ("5", "7"):
        lines = item_result(result, code).lines
        assert rows(lines) == [
            ("Hall (6000 X 4000)", D(2), D("48.000")),  # 2 x 6.000 x 4.000
            ("Deduct Cut-out (3000 X 2000)", D(-2), D("-12.000")),  # -2 x 3.000 x 2.000
        ]
        assert item_result(result, code).total == D("36.000")  # 48 - 12 = 2 x 18 m2


def test_cutout_larger_than_the_room_is_refused():
    with pytest.raises(ValueError, match="does not fit"):
        make_model(
            rooms=[room("H", 3000, 2000, cutouts=[{"length_mm": 3500, "breadth_mm": 1000}])],
            items=[VITRIFIED],
        )
    with pytest.raises(ValueError, match="as large as the room"):
        make_model(
            rooms=[room("H", 3000, 2000, cutouts=[{"length_mm": 3000, "breadth_mm": 2000}])],
            items=[VITRIFIED],
        )
