"""Brickwork: wall-wise Nos x L x t x H (Cum) or Nos x L x H (Sqm), less openings.

Level brick height in these tests: 2800 mm. Default preset: openings <= 0.1 m2 not deducted.
"""

from decimal import Decimal as D

from buildmetric.model.enums import Status
from tests.helpers import (
    item,
    item_result,
    level,
    make_model,
    opening,
    opening_type,
    rows,
    takeoff,
    wall,
)

BRICK_230 = item("1", "brickwork", unit="Cum", thickness_mm=[230])
HALF_BRICK = item("2", "brickwork", unit="Sqm", thickness_mm=[115])
W1 = opening_type("W1", "window", 1200, 1500, sill=900)  # 0.900 to 2.400
V3 = opening_type("V3", "ventilator", 1000, 600, sill=2500)  # 2.500 to 3.100
P1 = opening_type("P1", "opening", 300, 300, sill=1000)  # 0.09 m2
V9 = opening_type("V9", "ventilator", 1000, 600, sill=2800)  # entirely above 2.800


def test_wall_volumes():
    model = make_model(
        walls=[
            wall("A", 5330, 230, description="Grid no. - A/1 to 3"),
            wall("B", 12470, 230, description="Grid no. - 1/A to D"),
        ],
        items=[BRICK_230],
    )
    result = item_result(takeoff(model), "1")
    assert rows(result.lines) == [
        ("Grid no. - A/1 to 3", D(1), D("3.433")),  # 5.330 x 0.230 x 2.800 = 3.43252
        ("Grid no. - 1/A to D", D(1), D("8.031")),  # 12.470 x 0.230 x 2.800 = 8.03068
    ]
    assert result.total == D("11.464")  # 3.433 + 8.031


def test_openings_are_deducted_for_their_height_within_the_wall():
    model = make_model(
        opening_types=[W1, V3],
        walls=[wall("B", 12470, 230, description="Grid no. - 1/A to D")],
        openings=[opening("O-W1", "W1", count=5, wall="B"), opening("O-V3", "V3", wall="B")],
        items=[BRICK_230],
    )
    result = item_result(takeoff(model), "1")
    assert rows(result.lines) == [
        ("Grid no. - 1/A to D", D(1), D("8.031")),
        ("Deduction for Window (W1)", D(-5), D("-2.070")),  # -5 x 1.200 x 0.230 x 1.500
        # sill 2.500, top 3.100: only 0.300 lies below the 2.800 brick height
        ("Deduction for Ventilator (V3)", D(-1), D("-0.069")),  # -1 x 1.000 x 0.230 x 0.300
    ]
    assert result.total == D("5.892")  # 8.031 - 2.070 - 0.069
    assert result.lines[1].rule_refs == [
        "brickwork.min_deductible_opening_m2",
        "brickwork.lintel_deduction",  # none: see test_brickwork_lintels
    ]


def test_small_and_high_openings_are_not_deducted_and_noted():
    model = make_model(
        opening_types=[P1, V9],
        walls=[wall("A", 5330, 230)],
        openings=[opening("O-P1", "P1", wall="A"), opening("O-V9", "V9", wall="A")],
        items=[BRICK_230],
    )
    (line,) = item_result(takeoff(model), "1").lines
    assert line.quantity == D("3.433")  # 5.330 x 0.230 x 2.800
    assert line.notes == [
        "Not deducted: Opening (P1) 0.09 m2 (<= 0.1 m2); Ventilator (V9) (above wall height)"
    ]
    assert line.rule_refs == ["brickwork.min_deductible_opening_m2"]


def test_half_brick_wall_by_area_with_its_own_height():
    model = make_model(
        walls=[wall("P", 1700, 115, count=2, height_mm=2000, description="WC partitions")],
        items=[HALF_BRICK],
    )
    (line,) = item_result(takeoff(model), "2").lines
    assert (line.nos, line.breadth_m, line.quantity) == (D(2), None, D("6.800"))  # 2 x 1.7 x 2.0


def test_thickness_selector_and_unmeasured_wall():
    model = make_model(walls=[wall("A", 5330, 230), wall("P", 4000, 115)], items=[BRICK_230])
    result = takeoff(model)
    assert [ln.location for ln in item_result(result, "1").lines] == ["Wall A"]
    issue = next(i for i in result.issues if i.code == "WALL_NOT_MEASURED")
    assert issue.entities == ["P"]


def test_wall_selected_by_two_items_is_reported():
    model = make_model(
        walls=[wall("A", 5330, 230)],
        items=[BRICK_230, item("1a", "brickwork", unit="Cum", material="brick")],
    )
    issue = next(i for i in takeoff(model).issues if i.code == "WALL_MEASURED_TWICE")
    assert issue.entities == ["A", "boq:1", "boq:1a"]


def test_unknown_brick_height_is_missing_info():
    model = make_model(
        levels=[level(brick_height_mm=None)], walls=[wall("A", 5330, 230)], items=[BRICK_230]
    )
    (line,) = item_result(takeoff(model), "1").lines
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)


def test_unknown_opening_in_a_wall_is_missing_info():
    model = make_model(
        walls=[wall("A", 1850, 230)],
        openings=[opening("O-G7", "G7", wall="A")],
        items=[BRICK_230],
    )
    wall_line, missing = item_result(takeoff(model), "1").lines
    assert wall_line.quantity == D("1.191")  # 1.850 x 0.230 x 2.800 = 1.1914
    assert (missing.status, missing.quantity) == (Status.MISSING_INFO, None)
