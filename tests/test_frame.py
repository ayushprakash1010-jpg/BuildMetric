"""M5a-3: the frame - columns, beams, slabs and lintels, their concrete and formwork.

Synthetic values only (examples/sample_frame.yaml and small models); every expected quantity is
worked out by hand in the comment beside it. Every junction rule is tried both ways.
"""

from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest
from pydantic import ValidationError

from buildmetric.excel import write_workbook
from buildmetric.inputs import load_model
from buildmetric.model.enums import LineForm, Severity, Status
from tests.helpers import item, item_result, level, make_model, rules, takeoff
from tests.workbook_check import C_QTY, excel_eval, rows_by_ref

FRAME = Path(__file__).resolve().parents[1] / "examples" / "sample_frame.yaml"


def frame(overrides=None):
    model, _ = load_model(FRAME)
    return takeoff(model, rules(overrides))


def lines_of(result, code, group=None):
    """(level, description, Nos, quantity) of an item's lines, of one group or all."""
    return [
        (ln.level, ln.description, ln.nos, ln.quantity)
        for ln in item_result(result, code).lines
        if group is None or ln.group == group
    ]


def issue_codes(result):
    return [i.code for i in result.issues]


# ------------------------------------------------------------------------------------------
# The example with the supplied rule set (its header has the same working)


def test_rcc_up_to_plinth_combines_footings_columns_and_tie_beams():
    result = frame()
    rcc = item_result(result, "RCC-1")
    # Footings 10.576 (M5a-2); columns 0.648 + 0.382 = 1.030; tie beam 0.869; total 12.475
    assert rcc.group_totals == {
        "Footings": D("10.576"),
        "Columns": D("1.030"),
        "Beams": D("0.869"),
    }
    assert rcc.total == D("12.475")
    assert lines_of(result, "RCC-1", "Columns") == [
        ("FDN", "Column (CA) 300 X 450", D(4), D("0.648")),  # 4 x 0.3 x 0.45 x 1.2
        # 2 x pi x 0.45^2 / 4 x 1.2 = 0.1215 pi = 0.38170 -> 0.382
        ("FDN", "Column (CR) 450 dia", D(2), D("0.382")),
    ]
    # The tie beam, cast on the ground: its full depth, 2 x 4.2 x 0.23 x 0.45 = 0.8694 -> 0.869
    assert lines_of(result, "RCC-1", "Beams") == [("FDN", "Tie beam (TB1)", D(2), D("0.869"))]
    # The filling still takes only the footings: 91.818 - 3.202 - 10.576 = 78.040
    assert item_result(result, "EW-2").total == D("78.040")


def test_rcc_above_plinth():
    result = frame()
    assert lines_of(result, "RCC-2") == [
        ("GF", "Column (CA) 300 X 450", D(4), D("1.728")),  # 4 x 0.3 x 0.45 x 3.2
        ("GF", "Column (CR) 450 dia", D(2), D("1.018")),  # 0.324 pi = 1.01788
        # The stair's landing beam (M5a-4), below the waist: 2.6 x 0.23 x (0.45 - 0.15) = 0.1794
        ("GF", "Landing beam (LB1)", D(1), D("0.179")),
        ("GF", "Lintel Door (D1)", D(3), D("0.067")),  # 3 x 1.3 x 0.115 x 0.15 = 0.067275
        ("GF", "Lintel Window (W1)", D(4), D("0.207")),  # 4 x 1.5 x 0.23 x 0.15
        ("FF", "Floor beam (FB1)", D(4), D("1.739")),  # 4 x 4.2 x 0.23 x 0.45 = 1.7388
        ("FF", "Floor beam (FB2)", D(2), D("0.629")),  # 2 x 3.6 x 0.23 x 0.38 = 0.62928
        ("FF", "Slab S1 (4200 X 3600)", D(2), D("3.780")),  # 2 x 4.2 x 3.6 x 0.125
        # 0.35 m2 > 0.1: 2 x 0.5 x 0.7 x 0.125 = 0.0875 -> 0.088
        ("FF", "Deduct Opening (500 X 700)", D(-2), D("-0.088")),
        ("FF", "Deduct Shaft (600 X 800)", D(-2), D("-0.120")),  # 2 x 0.6 x 0.8 x 0.125
        ("FF", "Chhajja over W1", D(4), D("0.384")),  # 4 x 1.6 x 0.6 x 0.1
    ]
    rcc = item_result(result, "RCC-2")
    # 2.746 + 0.179 + 0.274 + 2.368 + 3.956 = 9.523
    assert rcc.total == D("9.523")
    slab = next(ln for ln in rcc.lines if ln.description.startswith("Slab S1"))
    assert slab.notes == [
        "Duct (300 X 300, 0.09 m2) not deducted (at or below the rule set's threshold)."
    ]
    assert slab.rule_refs == ["concrete.min_deductible_opening_m2"]


def test_formwork_to_columns_beams_lintels_and_slabs():
    result = frame()
    assert [
        (ln.description, ln.form.value, ln.quantity) for ln in item_result(result, "FW-2").lines
    ] == [
        ("Column (CA) 300 X 450", "perimeter", D("7.200")),  # 4 x 2(0.3 + 0.45) x 1.2
        ("Column (CR) 450 dia", "circumference", D("3.393")),  # 2 x pi x 0.45 x 1.2 = 1.08 pi
        ("Column (CA) 300 X 450", "perimeter", D("19.200")),  # 4 x 1.5 x 3.2
        ("Column (CR) 450 dia", "circumference", D("9.048")),  # 2.88 pi = 9.04779
    ]
    assert item_result(result, "FW-2").total == D("38.841")
    assert [
        (ln.description, ln.form.value, ln.quantity) for ln in item_result(result, "FW-3").lines
    ] == [
        ("Tie beam (TB1)", "two_sides", D("7.560")),  # 2 x 2 x 4.2 x 0.45, no soffit
        ("Landing beam (LB1)", "u_section", D("2.158")),  # 2.6 x (0.23 + 2 x 0.3), below waist
        ("Lintel Door (D1)", "u_section", D("1.619")),  # 3 x 1.3 x (0.115 + 0.3) = 1.6185
        ("Lintel Window (W1)", "u_section", D("3.180")),  # 4 x 1.5 x (0.23 + 0.3)
        ("Floor beam (FB1)", "u_section", D("14.784")),  # 4 x 4.2 x (0.23 + 2 x 0.325)
        ("Floor beam (FB2)", "u_section", D("5.328")),  # 2 x 3.6 x (0.23 + 2 x 0.255)
    ]
    assert item_result(result, "FW-3").total == D("34.629")  # 32.471 + 2.158
    assert lines_of(result, "FW-4") == [
        ("GF", "Mid landing", D(1), D("3.120")),  # the stair's landing soffit, 2.6 x 1.2
        ("FF", "Slab S1 (4200 X 3600)", D(2), D("30.240")),  # 2 x 4.2 x 3.6
        ("FF", "Deduct Shaft (600 X 800)", D(-2), D("-0.960")),  # 0.48 m2 > 0.4
        ("FF", "Chhajja over W1", D(4), D("3.840")),  # 4 x 1.6 x 0.6
    ]
    soffit = item_result(result, "FW-4").lines[1]
    # Both the duct (0.09 m2) and the opening (0.35 m2) are within 0.4 m2 each.
    assert len(soffit.notes) == 2 and soffit.rule_refs == ["formwork.min_deductible_opening_m2"]
    assert item_result(result, "FW-4").total == D("36.240")  # 33.120 + 3.120


def test_the_example_has_no_doubts_but_the_unconfirmed_rules():
    result = frame()
    assert issue_codes(result) == ["RULESET_UNCONFIRMED"]
    assert all(ln.status == Status.CALCULATED for ln in result.all_lines())


# ------------------------------------------------------------------------------------------
# Junction rules, both ways


def test_columns_to_the_slab_soffit():
    result = frame({"concrete.column_height": "to_slab_soffit"})
    columns = lines_of(result, "RCC-2", "Columns")
    # 3200 - 125 = 3075: 4 x 0.3 x 0.45 x 3.075 = 1.6605 -> 1.661;
    # 2 x pi x 0.050625 x 3.075 = 0.31134375 pi = 0.97812 -> 0.978
    assert columns == [
        ("GF", "Column (CA) 300 X 450", D(4), D("1.661")),
        ("GF", "Column (CR) 450 dia", D(2), D("0.978")),
    ]
    # The formwork follows: 4 x 2(0.3 + 0.45) x 3.075 = 18.450
    assert lines_of(result, "FW-2")[2][3] == D("18.450")
    # The foundation columns give no slab thickness: MISSING_INFO, not a default.
    fdn = [ln for ln in item_result(result, "RCC-1").lines if ln.group == "Columns"]
    assert [ln.status for ln in fdn] == [Status.MISSING_INFO] * 2
    assert "set slab_thickness_mm on column C-1" in fdn[0].notes[0]
    # Columns to the soffit with beams their full depth: the slab over a column is lost.
    (mixed,) = [i for i in result.issues if i.code == "JUNCTION_RULES_MIXED"]
    assert "by no member" in mixed.message and mixed.severity == Severity.WARNING


def test_beams_below_the_slab():
    result = frame({"concrete.beam_depth": "below_slab"})
    assert lines_of(result, "RCC-2", "Beams") == [
        ("GF", "Landing beam (LB1)", D(1), D("0.179")),  # its own rule: below the waist
        ("FF", "Floor beam (FB1)", D(4), D("1.256")),  # 4 x 4.2 x 0.23 x 0.325 = 1.2558
        ("FF", "Floor beam (FB2)", D(2), D("0.422")),  # 2 x 3.6 x 0.23 x 0.255 = 0.42228
    ]
    # The tie beam carries no slab: still its full depth, 0.869.
    assert lines_of(result, "RCC-1", "Beams")[0][3] == D("0.869")
    (mixed,) = [i for i in result.issues if i.code == "JUNCTION_RULES_MIXED"]
    assert "twice" in mixed.message


def test_the_is_1200_junctions_together_are_not_mixed():
    result = frame(
        {"concrete.column_height": "to_slab_soffit", "concrete.beam_depth": "below_slab"}
    )
    assert "JUNCTION_RULES_MIXED" not in issue_codes(result)


def test_beam_sides_formed_their_full_depth():
    result = frame({"formwork.beam_sides": "overall"})
    beams = [ln for ln in item_result(result, "FW-3").lines if ln.group == "Beams"]
    assert [(ln.description, ln.quantity) for ln in beams] == [
        ("Tie beam (TB1)", D("7.560")),  # on the ground: unchanged
        ("Landing beam (LB1)", D("2.938")),  # 2.6 x (0.23 + 2 x 0.45) = 2.6 x 1.13
        ("Floor beam (FB1)", D("18.984")),  # 4 x 4.2 x (0.23 + 2 x 0.45) = 4 x 4.2 x 1.13
        ("Floor beam (FB2)", D("7.128")),  # 2 x 3.6 x (0.23 + 2 x 0.38) = 2 x 3.6 x 0.99
    ]


def test_ground_beam_soffit_formed():
    result = frame({"formwork.ground_beam_soffit": True})
    tie = item_result(result, "FW-3").lines[0]
    # 2 x 4.2 x (0.23 + 2 x 0.45) = 2 x 4.2 x 1.13 = 9.492
    assert (tie.form, tie.quantity) == (LineForm.U_SECTION, D("9.492"))
    assert tie.rule_refs == ["formwork.ground_beam_soffit"]


@pytest.mark.parametrize(
    ("overrides", "concrete_deducted", "formwork_deducted"),
    [
        # Supplied thresholds 0.1 and 0.4 m2: concrete loses 0.35 and 0.48 m2, formwork 0.48 m2.
        ({}, ["Opening", "Shaft"], ["Shaft"]),
        # Raised to 0.5 m2 each: nothing is deducted.
        (
            {
                "concrete.min_deductible_opening_m2": "0.5",
                "formwork.min_deductible_opening_m2": "0.5",
            },
            [],
            [],
        ),
        # Lowered to 0: every opening is deducted.
        (
            {"concrete.min_deductible_opening_m2": 0, "formwork.min_deductible_opening_m2": 0},
            ["Duct", "Opening", "Shaft"],
            ["Duct", "Opening", "Shaft"],
        ),
    ],
)
def test_slab_opening_thresholds(overrides, concrete_deducted, formwork_deducted):
    result = frame(overrides)

    def deducted(code):
        return [
            ln.description.split(" ")[1]
            for ln in item_result(result, code).lines
            if ln.description.startswith("Deduct")
        ]

    assert deducted("RCC-2") == concrete_deducted
    assert deducted("FW-4") == formwork_deducted


# ------------------------------------------------------------------------------------------
# Missing information and missing rules


def small(**kw):
    """A one-storey frame model with the given entries and one item per calculator."""
    data = {
        "levels": [level("GF", storey_height_mm=3000)],
        "items": [
            item("C", "column_concrete", "Cum"),
            item("B", "beam_concrete", "Cum"),
            item("BF", "beam_formwork", "Sqm"),
            item("S", "slab_concrete", "Cum"),
            item("L", "lintel_concrete", "Cum"),
        ],
        "column_types": [{"tag": "CA", "width_mm": 300, "depth_mm": 300}],
    }
    data.update(kw)
    return make_model(**data)


def test_a_column_height_comes_from_the_column_or_the_level():
    model = small(
        levels=[level("GF")],  # no storey height
        columns=[
            {"id": "C1", "level": "GF", "type": "CA"},
            {"id": "C2", "level": "GF", "type": "CA", "height_mm": 2500},
            {"id": "C3", "level": "GF", "type": "CQ", "height_mm": 2500},
        ],
    )
    result = takeoff(model)
    first, second, third = item_result(result, "C").lines
    assert first.status == Status.MISSING_INFO
    assert "set height_mm on column C1 or storey_height_mm on level GF" in first.notes[0]
    assert second.quantity == D("0.225")  # 0.3 x 0.3 x 2.5
    assert third.status == Status.MISSING_INFO  # CQ is not in the column schedule
    (issue,) = [i for i in result.issues if i.code == "COLUMN_TYPE_NOT_IN_SCHEDULE"]
    assert issue.severity == Severity.ERROR and issue.entities == ["C3"]


def test_beams_below_the_slab_need_its_thickness():
    model = small(
        frame_beams=[
            {
                "id": "B1",
                "level": "GF",
                "description": "Beam B1",
                "length_mm": 3000,
                "width_mm": 230,
                "depth_mm": 450,
            },
        ]
    )
    result = takeoff(model)
    # Concrete measured overall needs no slab: 3.0 x 0.23 x 0.45 = 0.3105 -> 0.311
    assert item_result(result, "B").lines[0].quantity == D("0.311")
    # Formwork sides below the slab do: MISSING_INFO
    (formwork,) = item_result(result, "BF").lines
    assert formwork.status == Status.MISSING_INFO
    assert "set slab_thickness_mm on beam B1 (0 if it carries no slab)" in formwork.notes[0]
    # ... and a beam that carries no slab says 0: 3.0 x (0.23 + 2 x 0.45) = 3.390
    no_slab = small(
        frame_beams=[
            {
                "id": "B1",
                "level": "GF",
                "description": "Beam B1",
                "length_mm": 3000,
                "width_mm": 230,
                "depth_mm": 450,
                "slab_thickness_mm": 0,
            },
        ]
    )
    assert item_result(takeoff(no_slab), "BF").lines[0].quantity == D("3.390")


def test_rule_sets_without_concrete_or_formwork_rules():
    model = small(
        columns=[{"id": "C1", "level": "GF", "type": "CA"}],
        frame_beams=[
            {
                "id": "B1",
                "level": "GF",
                "description": "Beam B1",
                "length_mm": 3000,
                "width_mm": 230,
                "depth_mm": 450,
                "slab_thickness_mm": 120,
            },
        ],
        slabs=[
            {
                "id": "S1",
                "level": "GF",
                "description": "Slab S1",
                "length_mm": 3000,
                "breadth_mm": 3000,
                "thickness_mm": 120,
            },
            {
                "id": "S2",
                "level": "GF",
                "description": "Slab S2",
                "length_mm": 3000,
                "breadth_mm": 3000,
                "thickness_mm": 120,
                "openings": [{"length_mm": 500, "breadth_mm": 500}],
            },
        ],
    )
    old = rules().model_copy(update={"concrete": None, "formwork": None})
    result = takeoff(model, old)
    for code in ("C", "B", "BF"):
        (line,) = item_result(result, code).lines
        assert line.status == Status.MISSING_INFO and "has no" in line.notes[0]
    plain, with_opening = item_result(result, "S").lines
    assert plain.quantity == D("1.080")  # 3 x 3 x 0.12: no opening, no rule needed
    assert with_opening.status == Status.MISSING_INFO  # the threshold is a concrete rule


def test_lintels_need_their_depth_bearing_and_wall():
    model = small(
        opening_types=[
            {"tag": "D1", "kind": "door", "width_mm": 900, "height_mm": 2100},
            {"tag": "W1", "kind": "window", "width_mm": 1200, "height_mm": 1200, "sill_mm": 900},
            {"tag": "V1", "kind": "ventilator", "width_mm": 600, "height_mm": 450, "sill_mm": 2100},
        ],
        openings=[
            {"id": "O1", "type": "D1", "level": "GF", "wall_thickness_mm": 115},
            {"id": "O2", "type": "W1", "level": "GF"},  # no wall: thickness unknown
            {"id": "O3", "type": "V1", "level": "GF", "wall_thickness_mm": 230},
        ],
        lintels=[
            {"tags": ["D1", "W1"], "depth_mm": 150, "bearing_mm": 0},
            {"kinds": ["ventilator"], "bearing_mm": 150},  # no depth
        ],
    )
    result = takeoff(model)
    door, window, vent = item_result(result, "L").lines
    # Bearing 0: 0.9 x 0.115 x 0.15 = 0.015525 -> 0.016
    assert (door.description, door.quantity) == ("Lintel Door (D1)", D("0.016"))
    assert window.status == Status.MISSING_INFO and "Wall thickness unknown" in window.notes[0]
    assert vent.status == Status.MISSING_INFO and "set depth_mm and bearing_mm" in vent.notes[0]


def test_lintel_rules_that_overlap():
    model = small(
        opening_types=[{"tag": "D1", "kind": "door", "width_mm": 900, "height_mm": 2100}],
        openings=[{"id": "O1", "type": "D1", "level": "GF", "wall_thickness_mm": 115}],
        lintels=[
            {"tags": ["D1"], "depth_mm": 150, "bearing_mm": 150},
            {"kinds": ["door"], "depth_mm": 200, "bearing_mm": 200},
        ],
    )
    result = takeoff(model)
    # The first rule is used: (0.9 + 0.3) x 0.115 x 0.15 = 0.0207 -> 0.021
    assert item_result(result, "L").lines[0].quantity == D("0.021")
    (issue,) = [i for i in result.issues if i.code == "LINTEL_RULES_OVERLAP"]
    assert issue.entities == ["D1"]


# ------------------------------------------------------------------------------------------
# Checks and validation


def test_frame_elements_not_measured_or_measured_twice():
    model = make_model(
        levels=[level("GF", storey_height_mm=3000), level("FF")],
        column_types=[
            {"tag": "CA", "width_mm": 300, "depth_mm": 300},
            {"tag": "CB", "width_mm": 300, "depth_mm": 450},
        ],
        columns=[
            {"id": "C1", "level": "GF", "type": "CA"},
            {"id": "C2", "level": "GF", "type": "CB"},
        ],
        slabs=[
            {
                "id": "S1",
                "level": "FF",
                "description": "Slab S1",
                "length_mm": 3000,
                "breadth_mm": 3000,
                "thickness_mm": 120,
            }
        ],
        items=[
            item("C1", "column_concrete", "Cum", tags=["CA"]),
            item("C2", "column_concrete", "Cum", levels=["GF"]),
            item("S1", "slab_concrete", "Cum", levels=["GF"]),  # the slab is on FF
            item("SF", "slab_formwork", "Sqm"),
        ],
    )
    result = takeoff(model)
    issues = {(i.code, tuple(i.entities)) for i in result.issues}
    assert ("FRAME_MEASURED_TWICE", ("C1", "boq:C1", "boq:C2")) in issues
    assert ("FRAME_NOT_MEASURED", ("S1",)) in issues  # no slab_concrete item covers FF
    assert ("FRAME_MEASURED_TWICE", ("C2", "boq:C2")) not in issues  # CB: only C2
    # No column_formwork item at all: not reported per column (only concrete is expected).
    assert not any("column_formwork" in i.message for i in result.issues)


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"column_types": [{"tag": "CA", "width_mm": 300}]}, "give width_mm and depth_mm, or"),
        (
            {"column_types": [{"tag": "CA", "width_mm": 300, "depth_mm": 300, "diameter_mm": 300}]},
            "give width_mm and depth_mm, or",
        ),
        (
            {
                "frame_beams": [
                    {
                        "id": "B1",
                        "level": "GF",
                        "description": "B",
                        "length_mm": 1,
                        "width_mm": 1,
                        "depth_mm": 120,
                        "slab_thickness_mm": 125,
                    }
                ]
            },
            "the slab is deeper than the beam",
        ),
        (
            {
                "slabs": [
                    {
                        "id": "S1",
                        "level": "GF",
                        "description": "S",
                        "length_mm": 1000,
                        "breadth_mm": 1000,
                        "thickness_mm": 100,
                        "openings": [{"length_mm": 1000, "breadth_mm": 1000}],
                    }
                ]
            },
            "the openings are as large as the slab",
        ),
        ({"lintels": [{"depth_mm": 150, "bearing_mm": 150}]}, "needs 'tags' or 'kinds'"),
        ({"columns": [{"id": "C1", "level": "XX", "type": "CA"}]}, "column C1: unknown level"),
    ],
)
def test_frame_entries_are_checked(entry, message):
    with pytest.raises(ValidationError, match=message):
        small(**entry)


# ------------------------------------------------------------------------------------------
# Rounding at the item total, and the workbook


def test_round_at_item_total():
    result = frame({"rounding.round_at": "item_total"})
    rcc = item_result(result, "RCC-2")
    # Columns 1.728 + 0.324 pi (1.0178760...) ; beams 1.7388 + 0.62928;
    # slabs 3.78 - 0.0875 - 0.12 + 0.384; lintels 0.067275 + 0.207
    # = 2.7458760... + 2.36808 + 3.9565 + 0.274275 = 9.3447310...; with the landing beam
    # 0.1794: 9.5241310... -> 9.524 (9.523 by lines)
    assert rcc.total == D("9.524")
    assert rcc.group_totals["Lintels"] == D("0.274275")
    assert rcc.group_totals["Slabs"] == D("3.9565")


def test_every_frame_formula_recalculates_to_the_engine_value(tmp_path):
    result = frame()
    path = tmp_path / "frame.xlsx"
    write_workbook(result, path)
    ws = openpyxl.load_workbook(path, data_only=True)["Measurement"]
    wf = openpyxl.load_workbook(path)["Measurement"]
    at = rows_by_ref(ws)
    forms = set()
    for line in result.all_lines():
        r = at[line.id]
        assert D(str(ws.cell(r, C_QTY).value)) == line.quantity, line.id
        if line.derived_from is None:
            got = excel_eval(wf.cell(r, C_QTY).value, ws, r)
            assert D(f"{got:.15g}") == line.quantity, (line.id, wf.cell(r, C_QTY).value)
            forms.add(line.form)
    assert forms == set(LineForm)  # every form, from the frame's own calculators
