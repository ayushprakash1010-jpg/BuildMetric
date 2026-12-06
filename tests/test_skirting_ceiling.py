"""Skirting (Sqm or Rmt) and ceiling plaster."""

from decimal import Decimal as D

from buildmetric.model.enums import Status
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

D2 = opening_type("D2", "door", 900, 2100)
W1 = opening_type("W1", "window", 1200, 1500, sill=900)


def _skirting_model(unit):
    return make_model(
        opening_types=[D2, W1],
        rooms=[room("R", skirting_height_mm=100, finishes={"skirting": "vitrified"})],
        openings=[
            opening("O-D2", "D2", spaces=["R"], wall_thickness_mm=230),
            opening("O-W1", "W1", spaces=["R"], wall_thickness_mm=230),
        ],
        items=[item("5a", "skirting", unit=unit, finish="vitrified")],
    )


def test_skirting_by_area():
    result = item_result(takeoff(_skirting_model("Sqm")), "5a")
    assert rows(result.lines) == [
        ("Room (3600 X 3200)", D(2), D("0.720")),  # 2 x 3.600 x 0.100
        ("", D(2), D("0.640")),  # 2 x 3.200 x 0.100
        # the door interrupts the skirting; the window sill (0.900) is above it
        ("Deduction for Door (D2)", D(-1), D("-0.090")),  # -1 x 0.900 x 0.100
    ]
    assert result.total == D("1.270")  # 0.720 + 0.640 - 0.090


def test_skirting_by_running_metre():
    result = item_result(takeoff(_skirting_model("Rmt")), "5a")
    # 2 x 3.600 = 7.200; 2 x 3.200 = 6.400; -1 x 0.900 = -0.900
    assert [ln.quantity for ln in result.lines] == [D("7.200"), D("6.400"), D("-0.900")]
    assert result.total == D("12.700")
    assert all(ln.height_m is None for ln in result.lines)


def test_running_metre_sill_limit_is_a_rule():
    result = item_result(takeoff(_skirting_model("Rmt")), "5a")
    assert "skirting.rmt_max_sill_mm" in result.lines[-1].rule_refs
    # Rule set says openings with a sill up to 900 mm cut the skirting: the window goes too.
    loose = rules({"skirting.rmt_max_sill_mm": 900})
    result = item_result(takeoff(_skirting_model("Rmt"), loose), "5a")
    # 7.200 + 6.400 - 0.900 (D2) - 1.200 (W1) = 11.500
    assert [ln.quantity for ln in result.lines][-2:] == [D("-0.900"), D("-1.200")]
    assert result.total == D("11.500")


def test_skirting_by_area_needs_a_height():
    model = make_model(
        rooms=[room("R", finishes={"skirting": "vitrified"})],
        items=[item("5a", "skirting", finish="vitrified")],
    )
    (line,) = item_result(takeoff(model), "5a").lines
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)


def test_ceiling_with_beam_sides():
    beam_sides = {"description": "Beam sides", "nos": 12, "length_mm": 3600, "height_mm": 300}
    model = make_model(
        rooms=[
            room(
                "R",
                count=6,
                finishes={"ceiling_plaster": "cp6"},
                extra_lines={"ceiling_plaster": [beam_sides]},
            )
        ],
        items=[item("8", "ceiling_plaster", finish="cp6")],
    )
    result = item_result(takeoff(model), "8")
    assert rows(result.lines) == [
        ("Room (3600 X 3200)", D(6), D("69.120")),  # 6 x 3.600 x 3.200
        ("Beam sides", D(12), D("12.960")),  # 12 x 3.600 x 0.300
    ]
    assert result.total == D("82.080")  # 69.120 + 12.960
    assert result.lines[1].sources == ["R"]
