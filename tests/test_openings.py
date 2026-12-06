"""Door and window items: one line per opening type per level, from the schedule.

Synthetic schedule: D1 door 1800 x 2100 with two leaves, D2 door 900 x 2100, D10 door
1000 x 2100, W1 window 1200 x 1500 (sill 900), V1 ventilator 1000 x 600 (sill 2100).
The default preset frames windows and ventilators on four sides and doors on three
(openings.frame_sill_kinds).
"""

from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from buildmetric.model.enums import Status
from tests.helpers import (
    item,
    item_result,
    level,
    make_model,
    opening,
    opening_type,
    rows,
    rules,
    takeoff,
)

TYPES = [
    opening_type("D1", "door", 1800, 2100, leaves=2),
    opening_type("D2", "door", 900, 2100),
    opening_type("D10", "door", 1000, 2100),
    opening_type("W1", "window", 1200, 1500, sill=900),
    opening_type("V1", "ventilator", 1000, 600, sill=2100),
]
OPENINGS = [
    opening("GF-D10", "D10"),
    opening("GF-D1", "D1"),
    # Two entries of one type on a level make one line.
    opening("GF-D2a", "D2", count=5),
    opening("GF-D2b", "D2", count=3),
    opening("GF-W1", "W1", count=6),
    opening("FF-D2", "D2", count=4, level="FF"),
]
LEVELS = [level("GF"), level("FF", "First Floor")]


def _takeoff(*items, openings=OPENINGS, rule_set=None):
    model = make_model(levels=LEVELS, opening_types=TYPES, openings=openings, items=items)
    return takeoff(model, rule_set)


def test_shutters_inside_a_frame_by_area():
    result = _takeoff(item("46", "openings", kinds=["door"], frame_mm=50))
    shutters = item_result(result, "46")
    assert rows(shutters.lines) == [
        # D2 before D10; doors have no sill member: (W - 2 x 50) x (H - 50)
        ("D1 (1800 X 2100)", D(1), D("3.485")),  # 1 x 1.700 x 2.050
        ("D2 (900 X 2100)", D(8), D("13.120")),  # (5 + 3) x 0.800 x 2.050
        ("D10 (1000 X 2100)", D(1), D("1.845")),  # 1 x 0.900 x 2.050
        ("D2 (900 X 2100)", D(4), D("6.560")),  # FF: 4 x 0.800 x 2.050
    ]
    assert [ln.level for ln in shutters.lines] == ["GF", "GF", "GF", "FF"]
    assert shutters.lines[1].sources == ["GF-D2a", "GF-D2b"]
    assert shutters.total == D("25.010")  # 3.485 + 13.120 + 1.845 + 6.560
    assert shutters.level_totals == {"GF": D("18.450"), "FF": D("6.560")}
    assert "openings.frame_sill_kinds" in shutters.lines[0].rule_refs
    assert shutters.lines[0].notes == [
        "Shutter inside a 50 mm frame: 1800 - 2 x 50 wide, 2100 - 50 high."
    ]


def test_windows_lose_the_sill_member_of_the_frame_too():
    result = _takeoff(item("56", "openings", kinds=["window", "ventilator"], frame_mm=40))
    (window,) = item_result(result, "56").lines
    # 6 x (1.200 - 2 x 0.040) x (1.500 - 2 x 0.040) = 6 x 1.120 x 1.420 = 9.5424
    assert (window.length_m, window.height_m, window.quantity) == (
        D("1.12"),
        D("1.42"),
        D("9.542"),
    )


def test_openings_by_area_without_a_frame():
    result = _takeoff(item("59", "openings", tags=["W1"]))
    assert rows(item_result(result, "59").lines) == [
        ("W1 (1200 X 1500)", D(6), D("10.800")),  # 6 x 1.200 x 1.500
    ]


def test_fittings_by_number_of_openings_or_of_leaves():
    result = _takeoff(
        item("48", "openings", unit="Nos", tags=["D1", "D2"]),
        item("49", "openings", unit="Nos", tags=["D1", "D2"], per_leaf=True),
    )
    assert [(ln.description, ln.quantity) for ln in item_result(result, "48").lines] == [
        ("D1 (1800 X 2100)", D("1.000")),
        ("D2 (900 X 2100)", D("8.000")),
        ("D2 (900 X 2100)", D("4.000")),
    ]
    by_leaf = item_result(result, "49")
    # D1 has two leaves: 1 x 2 = 2; D2 8 x 1 = 8; FF D2 4 x 1 = 4
    assert [ln.quantity for ln in by_leaf.lines] == [D(2), D(8), D(4)]
    assert by_leaf.lines[0].notes == ["1 x 2 leaves"]
    assert by_leaf.total == D("14.000")


def test_frames_by_length():
    result = _takeoff(item("50", "openings", unit="Rmt", kinds=["door", "window"]))
    frames = item_result(result, "50")
    assert rows(frames.lines) == [
        ("D1 (1800 X 2100)", D(1), D("6.000")),  # 1 x (2 x 2.100 + 1.800)
        ("D2 (900 X 2100)", D(8), D("40.800")),  # 8 x (2 x 2.100 + 0.900) = 8 x 5.100
        ("D10 (1000 X 2100)", D(1), D("5.200")),  # 1 x (2 x 2.100 + 1.000)
        # a window frame has a sill member: 6 x (2 x 1.500 + 2 x 1.200) = 6 x 5.400
        ("W1 (1200 X 1500)", D(6), D("32.400")),
        ("D2 (900 X 2100)", D(4), D("20.400")),  # FF: 4 x 5.100
    ]
    assert frames.total == D("104.800")  # 6.000 + 40.800 + 5.200 + 32.400 + 20.400
    assert frames.lines[3].notes == ["Frame: 2 jambs, head and sill."]
    # A rule set that frames every kind on three sides: 6 x (3.000 + 1.200) = 25.200
    three_sides = rules({"openings.frame_sill_kinds": []})
    result = _takeoff(item("50", "openings", unit="Rmt", tags=["W1"]), rule_set=three_sides)
    assert item_result(result, "50").total == D("25.200")


def test_a_tag_missing_from_the_schedule_is_missing_info_never_left_out():
    openings = [*OPENINGS, opening("GF-G7", "G7", count=2)]
    result = _takeoff(
        item("46", "openings", kinds=["door"]),
        item("59", "openings", tags=["W1"]),
        openings=openings,
    )
    doors = item_result(result, "46")
    missing = next(ln for ln in doors.lines if ln.location == "G7")
    assert (missing.nos, missing.status, missing.quantity) == (D(2), Status.MISSING_INFO, None)
    assert "its kind and size are unknown" in missing.notes[0]
    assert doors.status == Status.MISSING_INFO
    # An item that names its tags does not list G7.
    assert all(ln.location != "G7" for ln in item_result(result, "59").lines)


def test_a_frame_that_fills_the_opening_gives_no_quantity():
    result = _takeoff(item("46", "openings", tags=["D2"], frame_mm=450))
    line = item_result(result, "46").lines[0]
    # 900 - 2 x 450 = 0 mm wide: no shutter area, never the count of doors
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)
    assert "check the item's frame_mm" in line.notes[-1]


def test_a_rule_set_without_openings_rules_gives_missing_info_where_it_needs_them():
    old = rules({"openings": None})  # e.g. a rule set stored before these rules existed
    result = _takeoff(
        item("50", "openings", unit="Rmt", tags=["D2"]),
        item("48", "openings", unit="Nos", tags=["D2"]),
        rule_set=old,
    )
    frames = item_result(result, "50")
    assert {ln.status for ln in frames.lines} == {Status.MISSING_INFO}
    assert "has no openings rules" in frames.lines[0].notes[0]
    # Counting needs no rule: 8 + 4
    assert item_result(result, "48").total == D("12.000")


def test_tags_that_select_nothing_are_reported():
    result = _takeoff(item("46", "openings", tags=["D2", "D9"]))
    issue = next(i for i in result.issues if i.code == "TAG_SELECTS_NOTHING")
    assert "D9" in issue.message and issue.entities == ["boq:46"]


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (item("46", "openings"), "needs 'tags' or 'kinds'"),
        (item("46", "openings", unit="Nos", tags=["D2"], frame_mm=50), "applies to areas"),
        (item("46", "openings", tags=["D2"], per_leaf=True), "applies to numbers"),
        (item("46", "openings", unit="Cum", tags=["D2"]), "not valid for calculator"),
        (item("5", "flooring", finish="kota", tags=["D2"]), "only apply to openings"),
    ],
)
def test_openings_item_validation(bad, message):
    with pytest.raises(ValidationError, match=message):
        make_model(items=[bad])
