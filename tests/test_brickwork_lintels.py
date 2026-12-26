"""Lintels in brickwork (``brickwork.lintel_deduction``), IS 1200 (Part 3):1976 cl. 4.1.4 and its
Note: the lintel over an opening's clear width goes with the opening, its ends do not.

Brick height in these tests: 2800 mm; the walls are 230 mm thick unless said otherwise.
"""

import json
from datetime import date
from decimal import Decimal as D

import openpyxl
import pytest

from buildmetric.excel import write_workbook
from buildmetric.inputs import load_model
from buildmetric.model.enums import Severity, Status
from buildmetric.rules import RuleSet, load_ruleset
from tests.helpers import (
    PRESET,
    item,
    item_result,
    make_model,
    opening,
    opening_type,
    rows,
    rules,
    takeoff,
    wall,
)

RULE = "brickwork.lintel_deduction"
CLEAR, FULL = rules({RULE: "clear_width"}), rules({RULE: "full_length"})
BRICK = item("1", "brickwork", unit="Cum", thickness_mm=[230])
HALF_BRICK = item("2", "brickwork", unit="Sqm", thickness_mm=[115])
W1 = opening_type("W1", "window", 1200, 1500, sill=900)  # 0.900 to 2.400
LINTEL = {"tags": ["W1"], "depth_mm": 150, "bearing_mm": 150}


def model(types=(W1,), openings=None, lintels=(LINTEL,), items=(BRICK,), thickness=230):
    return make_model(
        opening_types=list(types),
        walls=[wall("B", 12470, thickness, description="Grid no. - 1/A to D")],
        openings=openings or [opening("O-W1", "W1", count=5, wall="B")],
        lintels=list(lintels),
        items=list(items),
    )


def older():
    """The preset as it was before the rule existed (0.9.0)."""
    data = load_ruleset(PRESET).model_dump(mode="json")
    del data["brickwork"]["lintel_deduction"], data["citations"][RULE]
    return RuleSet.model_validate({**data, "version": "0.9.0"})


def codes(result):
    return [i.code for i in result.issues if i.code.startswith("LINTEL")]


# -- the rule as supplied: nothing is measured otherwise -------------------------------------------


def test_the_supplied_rule_deducts_no_lintel_and_waits_for_the_engineer():
    preset = load_ruleset(PRESET)
    assert (preset.version, preset.status) == ("0.10.0", "DRAFT_UNCONFIRMED")
    assert preset.describe(RULE) == "none"
    cited = preset.citations[RULE]
    assert "IS 1200 (Part 3):1976 cl. 4.1.4" in cited and "Note" in cited and "confirm" in cited


@pytest.mark.parametrize("rule_set", [rules(), older()], ids=["0.10.0", "0.9.0"])
def test_brickwork_is_measured_over_the_lintels_as_before(rule_set):
    result = item_result(takeoff(model(), rule_set), "1")
    assert rows(result.lines) == [
        ("Grid no. - 1/A to D", D(1), D("8.031")),  # 12.470 x 0.230 x 2.800 = 8.03068
        ("Deduction for Window (W1)", D(-5), D("-2.070")),  # -5 x 1.200 x 0.230 x 1.500
    ]
    assert result.total == D("5.961")  # 8.031 - 2.070


# -- clear_width: the Note -------------------------------------------------------------------------


def test_the_lintel_over_the_clear_width_goes_with_the_opening():
    result = item_result(takeoff(model(), CLEAR), "1")
    assert rows(result.lines) == [
        ("Grid no. - 1/A to D", D(1), D("8.031")),
        ("Deduction for Window (W1)", D(-5), D("-2.070")),
        ("Deduction for lintel over Window (W1)", D(-5), D("-0.207")),  # -5 x 1.2 x 0.23 x 0.15
    ]
    assert result.total == D("5.754")  # 8.031 - 2.070 - 0.207
    line = result.lines[2]
    assert (line.sources, line.status) == (["O-W1", "B"], Status.CALCULATED)
    assert RULE in line.rule_refs
    # The bearing is not part of it: it may be unknown.
    bare = model(lintels=[{"tags": ["W1"], "depth_mm": 150}])
    assert item_result(takeoff(bare, CLEAR), "1").total == D("5.754")


def test_the_whole_lintel_where_the_contract_deducts_it():
    result = item_result(takeoff(model(), FULL), "1")
    # -5 x (1.200 + 2 x 0.150) x 0.230 x 0.150 = -0.25875
    assert result.lines[2].quantity == D("-0.259")
    assert result.total == D("5.702")  # 8.031 - 2.070 - 0.259


def test_half_brick_walls_by_area():
    result = item_result(takeoff(model(items=[HALF_BRICK], thickness=115), CLEAR), "2")
    # 12.470 x 2.800 = 34.916; -5 x 1.200 x 1.500 = -9.000; -5 x 1.200 x 0.150 = -0.900
    assert [ln.quantity for ln in result.lines] == [D("34.916"), D("-9.000"), D("-0.900")]
    assert result.total == D("25.016")


def test_only_the_lintel_within_the_walls_height_is_deducted():
    v3 = opening_type("V3", "ventilator", 1000, 600, sill=2000)  # top 2.600
    v9 = opening_type("V9", "ventilator", 1000, 600, sill=2200)  # top 2.800, the wall's height
    lintels = [{"kinds": ["ventilator"], "depth_mm": 300, "bearing_mm": 150}]
    ops = [opening("O-V3", "V3", wall="B"), opening("O-V9", "V9", wall="B")]
    result = item_result(takeoff(model([v3, v9], ops, lintels), CLEAR), "1")
    assert rows(result.lines) == [
        ("Grid no. - 1/A to D", D(1), D("8.031")),
        ("Deduction for Ventilator (V3)", D(-1), D("-0.138")),  # 1.000 x 0.230 x 0.600
        # 2.600 to 2.900: only 0.200 of the lintel lies below 2.800. 1.000 x 0.230 x 0.200
        ("Deduction for lintel over Ventilator (V3)", D(-1), D("-0.046")),
        ("Deduction for Ventilator (V9)", D(-1), D("-0.138")),
    ]
    assert "Not deducted: lintel over Ventilator (V9) (above wall height)" in result.lines[0].notes


def test_the_lintel_counts_in_the_area_of_a_small_opening():
    """The Note is about the area of an opening: 0.09 m2 is not deducted, 0.12 m2 with its lintel
    is."""
    p1 = opening_type("P1", "opening", 300, 300, sill=1000)  # 0.300 x 0.300 = 0.09 m2
    ops = [opening("O-P1", "P1", wall="B")]
    lintels = [{"tags": ["P1"], "depth_mm": 100, "bearing_mm": 100}]
    small = model([p1], ops, lintels)
    assert len(item_result(takeoff(small), "1").lines) == 1
    result = item_result(takeoff(small, CLEAR), "1")  # 0.300 x (0.300 + 0.100) = 0.12 m2
    assert [ln.quantity for ln in result.lines] == [
        D("8.031"),
        D("-0.021"),  # 0.300 x 0.230 x 0.300 = 0.0207
        D("-0.007"),  # 0.300 x 0.230 x 0.100 = 0.0069
    ]
    # Up to 0.1 m2 with its lintel: neither. 0.300 x (0.300 + 0.030) = 0.099 m2
    thin = model([p1], ops, [{**lintels[0], "depth_mm": 30}])
    (line,) = item_result(takeoff(thin, CLEAR), "1").lines
    assert line.notes == ["Not deducted: Opening (P1) 0.099 m2 with its lintel (<= 0.1 m2)"]


@pytest.mark.parametrize(
    ("rule_set", "lintel", "missing"),
    [
        (CLEAR, {"tags": ["W1"], "bearing_mm": 150}, "depth"),
        (FULL, {"tags": ["W1"], "depth_mm": 150}, "bearing"),
    ],
)
def test_a_lintel_of_unknown_size_is_missing_info_never_zero(rule_set, lintel, missing):
    line = item_result(takeoff(model(lintels=[lintel]), rule_set), "1").lines[2]
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)
    assert missing in line.notes[0]


# -- what the takeoff says -------------------------------------------------------------------------


def test_lintels_entered_but_not_deducted_are_flagged_until_the_engineer_confirms():
    result = takeoff(model())
    (issue,) = [i for i in result.issues if i.code == "LINTELS_NOT_DEDUCTED"]
    assert issue.severity == Severity.WARNING and issue.entities == ["O-W1"]
    assert "cl. 4.1.4" in issue.message and RULE in issue.message
    assert codes(takeoff(model(), CLEAR)) == []
    # Confirmed with the rule stated: the engineer has decided.
    assert codes(takeoff(model(), rules().confirmed("A. Engineer", date(2026, 12, 6)))) == []
    # Confirmed before the rule existed: the engineer was not asked.
    old = older().confirmed("A. Engineer", date(2026, 12, 6))
    assert codes(takeoff(model(), old)) == ["LINTELS_NOT_DEDUCTED"]
    # No brickwork measured, or no lintel: nothing to say.
    assert codes(takeoff(model(lintels=[]))) == []
    assert codes(takeoff(model(items=[item("9", "lintel_concrete", unit="Cum")]))) == []


def test_openings_without_a_lintel_are_flagged_where_lintels_are_deducted():
    v9 = opening_type("V9", "ventilator", 1000, 600, sill=2200)  # up to the wall's top: a beam
    p1 = opening_type("P1", "opening", 300, 300, sill=1000)  # 0.09 m2: not deducted at all
    ops = [
        opening("O-W1", "W1", count=5, wall="B"),
        opening("O-V9", "V9", wall="B"),
        opening("O-P1", "P1", wall="B"),
    ]
    result = takeoff(model([W1, v9, p1], ops, []), CLEAR)
    (issue,) = [i for i in result.issues if i.code == "LINTEL_NOT_ENTERED"]
    assert issue.severity == Severity.WARNING and issue.entities == ["O-W1"]
    assert "5" in issue.message
    assert codes(takeoff(model([W1, v9, p1], ops, []))) == []


# -- rule sets, blocks and the workbook ------------------------------------------------------------


def test_a_rule_set_from_before_the_rule_measures_alike():
    """Blocks of one estimate, one with a 0.9.0 rule set and one with 0.10.0: the same rules."""
    preset, old = load_ruleset(PRESET), older()
    assert preset.same_rules(old) and old.same_rules(preset)
    assert not CLEAR.same_rules(old) and not CLEAR.same_rules(preset)
    assert old.citation_problems() == [] and RULE not in old.rule_refs()


def test_the_workbook_deducts_the_lintel_with_a_formula(tmp_path):
    path = tmp_path / "lintels.xlsx"
    write_workbook(takeoff(model(), CLEAR), path)
    ws = openpyxl.load_workbook(path)["Measurement"]
    values = openpyxl.load_workbook(path, data_only=True)["Measurement"]
    (row,) = [
        r
        for r in range(1, ws.max_row + 1)
        if "Deduction for lintel over Window (W1)" in str(ws.cell(r, 3).value)
    ]
    assert [ws.cell(row, c).value for c in (4, 5, 6, 7)] == [-5, 1.2, 0.23, 0.15]
    assert str(ws.cell(row, 8).value).startswith("=ROUND(PRODUCT(")
    assert values.cell(row, 8).value == pytest.approx(-0.207)
    assert "IS 1200 (Part 3):1976 cl. 4.1.4" in json.dumps(
        [c.value for r in openpyxl.load_workbook(path)["Review"].iter_rows() for c in r]
    )


def test_what_the_rule_is_worth_on_the_sample_hostel():
    """150 mm deep lintels over every opening of the sample (it has none): only what the rule
    deducts changes."""
    hostel, _ = load_model("examples/sample_hostel.yaml")
    before = {i.item.code: i.total for i in takeoff(hostel).items}
    # The supplied rule changes nothing, with lintels or without.
    kinds = ["door", "window", "ventilator", "glazing", "opening"]
    data = hostel.model_dump(mode="json")
    data["lintels"] = [{"kinds": kinds, "depth_mm": 150, "bearing_mm": 150}]
    with_lintels = type(hostel).model_validate(data)
    assert {i.item.code: i.total for i in takeoff(with_lintels).items} == before
    after = takeoff(with_lintels, CLEAR)
    assert {i.item.code for i in after.items if i.total != before[i.item.code]} == {"1"}
    # Item 1, the 230 mm walls, 2.800 high (no opening stands in the half-brick walls of item 2):
    # clear widths x 0.230 x 0.150, line by line.
    lintels = [ln for ln in item_result(after, "1").lines if "lintel" in ln.description]
    assert [(ln.level, ln.sources[0], ln.quantity) for ln in lintels] == [
        ("GF", "GF-W1", D("-0.331")),  # 8 x 1.200 x 0.230 x 0.150 = 0.3312
        ("GF", "GF-D2", D("-0.248")),  # 8 x 0.900 x 0.230 x 0.150 = 0.2484
        ("GF", "GF-D5", D("-0.104")),  # 4 x 0.750 x 0.230 x 0.150 = 0.1035
        ("GF", "GF-V1", D("-0.092")),  # 4 x 1.000 x 0.230 x 0.100 (2.700 to the wall's 2.800)
        ("GF", "GF-D1", D("-0.062")),  # 1 x 1.800 x 0.230 x 0.150 = 0.0621
        ("FF", "FF-W1", D("-0.331")),
        ("FF", "FF-D2", D("-0.248")),
    ]
    # 37.843 - 1.416 (3.7%)
    assert (before["1"], item_result(after, "1").total) == (D("37.843"), D("36.427"))
    # With the bearings, 150 mm on each side: 0.4140 + 0.3312 + 0.1449 + 0.1196 + 0.07245 on GF,
    # 0.4140 + 0.3312 on FF; 0.414 + 0.331 + 0.145 + 0.120 + 0.072 + 0.414 + 0.331 = 1.827
    assert item_result(takeoff(with_lintels, FULL), "1").total == D("36.016")
