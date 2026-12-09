"""M5a-2: footings - excavation, PCC bed, footing concrete, formwork and the derived filling.

Synthetic values only (examples/sample_frame.yaml and small models below); every expected
quantity is worked out by hand in the comment beside it.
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
from tests.workbook_check import C_B, C_H, C_L, C_QTY, excel_eval, rows_by_ref

FRAME = Path(__file__).resolve().parents[1] / "examples" / "sample_frame.yaml"


def rows(result, code, group=None):
    """(description, Nos, quantity) of an item's lines (of one group)."""
    return [
        (ln.description, ln.nos, ln.quantity)
        for ln in item_result(result, code).lines
        if group is None or ln.group == group
    ]


@pytest.fixture(scope="module")
def frame():
    model, _ = load_model(FRAME)
    return takeoff(model)


# ------------------------------------------------------------------------------------------
# The example, line by line (its header has the same working)


def test_excavation_working_space_beyond_the_pcc_bed(frame):
    assert rows(frame, "EW-1") == [
        # FA: 1500 + 2 x 100 (bed) + 2 x 300 (working space) = 2300; 6 x 2.3 x 2.3 x 1.5 = 47.610
        ("Footing (FA)", D(6), D("47.610")),
        # FB: 2000 + 800 = 2800, 1800 + 800 = 2600; 2 x 2.8 x 2.6 x 1.8 = 26.208
        ("Footing (FB)", D(2), D("26.208")),
        # FC: 1200 + 800 = 2000; 3 x 2.0 x 2.0 x 1.5 = 18.000
        ("Footing (FC)", D(3), D("18.000")),
    ]
    assert item_result(frame, "EW-1").total == D("91.818")
    line = item_result(frame, "EW-1").lines[0]
    assert line.rule_refs == ["excavation.working_space_mm", "excavation.working_space_from"]
    assert line.sources == ["F-1", "F-2"]  # the two FA entries, consolidated
    assert line.group == "Footings"


def test_pcc_bed(frame):
    assert rows(frame, "PCC-1") == [
        ("Footing (FA)", D(6), D("1.734")),  # 6 x 1.7 x 1.7 x 0.1
        ("Footing (FB)", D(2), D("0.880")),  # 2 x 2.2 x 2.0 x 0.1
        ("Footing (FC)", D(3), D("0.588")),  # 3 x 1.4 x 1.4 x 0.1
    ]
    assert item_result(frame, "PCC-1").total == D("3.202")


def test_footing_concrete_pad_slope_and_pedestal(frame):
    # RCC-1 also measures the foundation columns and tie beam (M5a-3): its Footings group.
    assert rows(frame, "RCC-1", "Footings") == [
        ("Footing (FA) pad", D(6), D("4.050")),  # 6 x 1.5 x 1.5 x 0.3
        # 6 x (2.25 + 0.25 + sqrt(2.25 x 0.25)) x 0.25 / 3 = 6 x 3.25 x 0.25 / 3 = 1.625
        ("Footing (FA) slope", D(6), D("1.625")),
        ("Footing (FB)", D(2), D("3.240")),  # 2 x 2.0 x 1.8 x 0.45; a block: no "pad"
        ("Footing (FC) pad", D(3), D("1.296")),  # 3 x 1.2 x 1.2 x 0.3
        ("Footing (FC) pedestal", D(3), D("0.365")),  # 3 x 0.45 x 0.45 x 0.6 = 0.3645 -> 0.365
    ]
    concrete = item_result(frame, "RCC-1")
    assert concrete.group_totals["Footings"] == D("10.576")
    slope = concrete.lines[1]
    assert slope.form == LineForm.FRUSTUM
    # L = A1 + A2 = 2.25 + 0.25 = 2.5; B = sqrt(0.5625) = 0.75; H = 0.25 / 3
    assert (slope.length_m, slope.breadth_m) == (D("2.5"), D("0.75"))


def test_footing_formwork(frame):
    assert rows(frame, "FW-1") == [
        ("Footing (FA) pad", D(6), D("10.800")),  # 6 x 2(1.5 + 1.5) x 0.3
        ("Footing (FA) PCC bed", D(6), D("4.080")),  # 6 x 2(1.7 + 1.7) x 0.1
        ("Footing (FB)", D(2), D("6.840")),  # 2 x 2(2.0 + 1.8) x 0.45
        ("Footing (FB) PCC bed", D(2), D("1.680")),  # 2 x 2(2.2 + 2.0) x 0.1
        ("Footing (FC) pad", D(3), D("4.320")),  # 3 x 2(1.2 + 1.2) x 0.3
        ("Footing (FC) pedestal", D(3), D("3.240")),  # 3 x 2(0.45 + 0.45) x 0.6
        ("Footing (FC) PCC bed", D(3), D("1.680")),  # 3 x 2(1.4 + 1.4) x 0.1
    ]
    formwork = item_result(frame, "FW-1")
    assert formwork.total == D("32.640")
    assert all(ln.form == LineForm.PERIMETER for ln in formwork.lines)
    # FA's slope rises 250 over (1500 - 500) / 2 = 500: atan(0.5) = 26.6 degrees, not formed.
    assert formwork.lines[0].notes == ["Sloped top (26.6 degrees) not formed."]
    assert formwork.lines[0].rule_refs == ["formwork.max_unformed_slope_deg"]


def test_filling_is_derived_from_the_other_items(frame):
    # 91.818 - 3.202 - 10.576 = 78.040
    assert rows(frame, "EW-2") == [
        ("Excavation", D(1), D("91.818")),
        ("Less PCC bed", D(-1), D("-3.202")),
        ("Less footing concrete", D(-1), D("-10.576")),
    ]
    assert item_result(frame, "EW-2").total == D("78.040")


def test_the_example_has_no_doubts_but_the_unconfirmed_rules(frame):
    assert [i.code for i in frame.issues] == ["RULESET_UNCONFIRMED"]
    assert all(ln.status == Status.CALCULATED for ln in frame.all_lines())


# ------------------------------------------------------------------------------------------
# Small models


def model(types, footings=None, items=None):
    return make_model(
        levels=[level("FDN", "Foundation")],
        footing_types=types,
        footings=footings
        if footings is not None
        else [{"id": "F1", "level": "FDN", "type": types[0]["tag"], "excavation_depth_mm": 1500}],
        items=items
        or [
            item("E", "excavation", "Cum"),
            item("P", "footing_pcc", "Cum"),
            item("R", "footing_concrete", "Cum"),
            item("S", "footing_formwork", "Sqm"),
        ],
    )


def ftype(tag="FZ", **kw):
    return {"tag": tag, "length_mm": 1500, "breadth_mm": 1500, "depth_mm": 300, **kw}


def test_working_space_from_the_footing():
    result = takeoff(
        model([ftype(pcc_thickness_mm=100, pcc_projection_mm=100)]),
        rules({"excavation.working_space_from": "footing"}),
    )
    # 1500 + 2 x 300 = 2100, the bed's 100 projection not counted: 2.1 x 2.1 x 1.5 = 6.615
    assert rows(result, "E") == [("Footing (FZ)", D(1), D("6.615"))]


def test_a_flush_pcc_bed():
    result = takeoff(model([ftype(pcc_thickness_mm=100, pcc_projection_mm=0)]))
    # Bed 1.5 x 1.5 x 0.1 = 0.225; excavation 1500 + 0 + 600 = 2100: 2.1 x 2.1 x 1.5 = 6.615
    assert rows(result, "P") == [("Footing (FZ)", D(1), D("0.225"))]
    assert rows(result, "E") == [("Footing (FZ)", D(1), D("6.615"))]


def test_an_unknown_pcc_bed_is_missing_info_never_a_default():
    result = takeoff(model([ftype()]))  # pcc_thickness_mm and pcc_projection_mm not given
    for code in ("P", "E"):  # the bed, and the working space measured beyond it
        (line,) = item_result(result, code).lines
        assert line.status == Status.MISSING_INFO and line.quantity is None
        assert "PCC bed of footing type FZ unknown" in " ".join(line.notes)
    formwork = item_result(result, "S").lines
    # The pad is formed: 1 x 2(1.5 + 1.5) x 0.3 = 1.800; the bed's sides are unknown.
    assert [(ln.description, ln.status, ln.quantity) for ln in formwork] == [
        ("Footing (FZ)", Status.CALCULATED, D("1.800")),
        ("Footing (FZ) PCC bed", Status.MISSING_INFO, None),
    ]
    # Measured from the footing, the excavation needs nothing from the bed: 6.615 as above.
    by_footing = takeoff(model([ftype()]), rules({"excavation.working_space_from": "footing"}))
    assert rows(by_footing, "E") == [("Footing (FZ)", D(1), D("6.615"))]


def test_no_pcc_bed():
    result = takeoff(model([ftype(pcc_thickness_mm=0)]))
    assert item_result(result, "P").lines == []
    assert [ln.description for ln in item_result(result, "S").lines] == ["Footing (FZ)"]
    # No bed to measure beyond: 1500 + 600 = 2100 -> 6.615
    assert rows(result, "E") == [("Footing (FZ)", D(1), D("6.615"))]
    assert "FOOTING_NOT_MEASURED" not in {i.code for i in result.issues}


def test_a_steep_slope_needs_its_top_formed():
    steep = ftype(
        "FD",
        length_mm=1000,
        breadth_mm=1000,
        slope_height_mm=300,
        top_length_mm=400,
        top_breadth_mm=400,
        pcc_thickness_mm=0,
    )
    result = takeoff(model([steep]))
    pad, slope = item_result(result, "S").lines
    assert pad.quantity == D("1.200")  # 1 x 2(1.0 + 1.0) x 0.3
    # Rises 300 over (1000 - 400) / 2 = 300: 45 degrees, steeper than 30.
    assert slope.description == "Footing (FD) slope"
    assert slope.status == Status.MISSING_INFO and "45.0 degrees" in slope.notes[0]


def test_missing_depth_and_unknown_type():
    result = takeoff(
        model(
            [ftype(pcc_thickness_mm=0)],
            footings=[
                {"id": "F1", "level": "FDN", "type": "FZ"},  # no excavation depth
                {"id": "F2", "level": "FDN", "type": "FQ", "excavation_depth_mm": 1200},
            ],
        )
    )
    first, second = item_result(result, "E").lines
    assert first.status == Status.MISSING_INFO
    assert first.notes == ["Excavation depth unknown: set excavation_depth_mm on footing F1."]
    assert second.status == Status.MISSING_INFO and "FQ" in second.notes[0]
    for code in ("R", "S"):
        assert [ln.status for ln in item_result(result, code).lines][-1] == Status.MISSING_INFO
    (issue,) = [i for i in result.issues if i.code == "FOOTING_TYPE_NOT_IN_SCHEDULE"]
    assert issue.severity == Severity.ERROR and issue.entities == ["F2"]


def test_rule_sets_without_structural_rules():
    old = rules()
    old = old.model_copy(update={"excavation": None, "formwork": None})
    result = takeoff(model([ftype(pcc_thickness_mm=100, pcc_projection_mm=100)]), old)
    for code in ("E", "S"):
        (line,) = item_result(result, code).lines
        assert line.status == Status.MISSING_INFO
        assert "has no" in line.notes[0] and "rules" in line.notes[0]
    # Concrete and PCC need no rules: 1.5 x 1.5 x 0.3 = 0.675; 1.7 x 1.7 x 0.1 = 0.289
    assert item_result(result, "R").total == D("0.675")
    assert item_result(result, "P").total == D("0.289")


def test_consolidation_and_labels():
    footings = [
        {"id": "F1", "level": "FDN", "type": "FZ", "count": 2, "excavation_depth_mm": 1500},
        {"id": "F2", "level": "FDN", "type": "FZ", "excavation_depth_mm": 1500},
        {
            "id": "F3",
            "level": "FDN",
            "type": "FZ",
            "excavation_depth_mm": 1500,
            "label": "Footing (FZ) at the stair",
        },
    ]
    result = takeoff(model([ftype(pcc_thickness_mm=0)], footings=footings))
    # 1.5 x 1.5 x 0.3 = 0.675 each: Nos 3 -> 2.025; the labelled one apart, 0.675
    assert rows(result, "R") == [
        ("Footing (FZ)", D(3), D("2.025")),
        ("Footing (FZ) at the stair", D(1), D("0.675")),
    ]


def test_round_at_item_total_keeps_the_lines_whole():
    model_, _ = load_model(FRAME)
    result = takeoff(model_, rules({"rounding.round_at": "item_total"}))
    concrete = item_result(result, "RCC-1")
    pedestal = next(ln for ln in concrete.lines if ln.description == "Footing (FC) pedestal")
    assert pedestal.quantity == D("0.3645")  # not rounded
    # 4.050 + 1.625 + 3.240 + 1.296 + 0.3645 = 10.5755, the group left whole
    assert concrete.group_totals["Footings"] == D("10.5755")
    # The filling takes the group whole: 91.818 - 3.202 - 10.5755 = 78.0405 -> 78.041
    assert item_result(result, "EW-2").total == D("78.041")


# ------------------------------------------------------------------------------------------
# Checks


def test_footings_no_item_measures_or_two_items_measure():
    footings = [
        {"id": "F1", "level": "FDN", "type": "FA", "excavation_depth_mm": 1500},
        {"id": "F2", "level": "FDN", "type": "FB", "excavation_depth_mm": 1500},
    ]
    types = [ftype("FA", pcc_thickness_mm=0), ftype("FB", pcc_thickness_mm=0), ftype("FX")]
    result = takeoff(
        model(
            types,
            footings=footings,
            items=[
                item("R1", "footing_concrete", "Cum", tags=["FA"]),
                item("R2", "footing_concrete", "Cum", tags=["FA", "FY"]),
                item("E1", "excavation", "Cum", tags=["FB"]),
            ],
        )
    )
    issues = {(i.code, tuple(i.entities)) for i in result.issues}
    assert ("FOOTING_MEASURED_TWICE", ("F1", "boq:R1", "boq:R2")) in issues
    assert ("FOOTING_NOT_MEASURED", ("F2",)) in issues  # no concrete item selects FB
    assert ("FOOTING_NOT_MEASURED", ("F1",)) in issues  # no excavation item selects FA
    assert ("TAG_SELECTS_NOTHING", ("boq:R2",)) in issues  # FY: no footing of that type
    assert ("FOOTING_TYPE_UNUSED", ("FX",)) in issues


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (ftype(slope_height_mm=250), "give all three slope dimensions or none"),
        (
            ftype(slope_height_mm=250, top_length_mm=1600, top_breadth_mm=500),
            "the top of the slope is larger than the pad",
        ),
        (
            ftype(pedestal_length_mm=1600, pedestal_breadth_mm=450, pedestal_height_mm=600),
            "the pedestal is larger than what it stands on",
        ),
        (
            ftype(
                slope_height_mm=250,
                top_length_mm=500,
                top_breadth_mm=500,
                pedestal_length_mm=600,
                pedestal_breadth_mm=450,
                pedestal_height_mm=600,
            ),
            "the pedestal is larger than what it stands on",
        ),
    ],
)
def test_footing_types_are_checked(data, message):
    with pytest.raises(ValidationError, match=message):
        model([data])


def test_footing_selectors_and_levels_are_checked():
    with pytest.raises(ValidationError, match="unknown level 'GF'"):
        model([ftype()], footings=[{"id": "F1", "level": "GF", "type": "FZ"}])
    with pytest.raises(
        ValidationError, match="'tags' only apply to openings, footings, columns and lintels"
    ):
        model([ftype()], items=[item("B1", "brickwork", "Cum", tags=["FZ"])])


# ------------------------------------------------------------------------------------------
# The workbook


def test_every_footing_formula_recalculates_to_the_engine_value(frame, tmp_path):
    path = tmp_path / "frame.xlsx"
    write_workbook(frame, path)
    ws = openpyxl.load_workbook(path, data_only=True)["Measurement"]
    wf = openpyxl.load_workbook(path)["Measurement"]
    at = rows_by_ref(ws)
    for line in frame.all_lines():
        r = at[line.id]
        assert D(str(ws.cell(r, C_QTY).value)) == line.quantity, line.id
        if line.derived_from is None:
            got = excel_eval(wf.cell(r, C_QTY).value, ws, r)
            assert D(f"{got:.15g}") == line.quantity, line.id
        if line.form == LineForm.FRUSTUM:
            # L, B and H are formulas of the ends: =1.5*1.5+0.5*0.5, =SQRT(...), =0.25/3
            for col in (C_L, C_B, C_H):
                recalculated = excel_eval(wf.cell(r, col).value, ws, r)
                assert recalculated == pytest.approx(ws.cell(r, col).value, abs=1e-15)
            assert wf.cell(r, C_L).value == "=1.5*1.5+0.5*0.5"
