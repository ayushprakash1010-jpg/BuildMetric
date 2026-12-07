"""M5a-4: staircases, edges in running metres, and the extra for formwork propped higher.

Synthetic values only (examples/sample_frame.yaml and small models); every expected quantity is
worked out by hand in the comment beside it.
"""

from decimal import Decimal as D
from decimal import localcontext
from pathlib import Path

import openpyxl
import pytest
from pydantic import ValidationError

from buildmetric.excel import write_workbook
from buildmetric.inputs import load_model
from buildmetric.model.enums import Severity, Status
from tests.helpers import item, item_result, level, make_model, rules, takeoff
from tests.workbook_check import C_L, C_QTY, excel_eval, rows_by_ref

FRAME = Path(__file__).resolve().parents[1] / "examples" / "sample_frame.yaml"
SQRT_985 = D("9.85").sqrt()  # Flight 1: sqrt(2.700^2 + 1.600^2) = 3.13847096...


def frame(overrides=None):
    model, _ = load_model(FRAME)
    return takeoff(model, rules(overrides))


def rows(result, code):
    return [(ln.description, ln.nos, ln.quantity) for ln in item_result(result, code).lines]


# ------------------------------------------------------------------------------------------
# The example's staircase (its header has the same working)


def test_stair_concrete():
    result = frame()
    assert rows(result, "RCC-3") == [
        ("Flight 1", D(1), D("0.565")),  # 3.1384710 x 1.2 x 0.15 = 0.5649248
        ("Flight 1 steps", D(10), D("0.259")),  # 10 x 1.2 x 0.27 x 0.16 / 2 = 0.2592
        ("Flight 2", D(1), D("0.565")),  # 3.14 x 1.2 x 0.15 = 0.5652
        ("Flight 2 steps", D(10), D("0.259")),
        ("Mid landing", D(1), D("0.468")),  # 2.6 x 1.2 x 0.15 (the waist)
    ]
    assert item_result(result, "RCC-3").total == D("2.116")
    flight, steps = item_result(result, "RCC-3").lines[:2]
    assert (flight.slant.run_m, flight.slant.rise_m) == (D("2.7"), D("1.6"))
    assert flight.length_m == SQRT_985
    assert steps.height_m == D("0.08")  # the riser 0.160, halved


def test_landing_beam_depth_both_ways():
    below = [
        ln for ln in item_result(frame(), "RCC-2").lines if ln.description.startswith("Landing")
    ]
    # below_waist: 2.6 x 0.23 x (0.45 - 0.15) = 0.1794 -> 0.179
    assert [(ln.quantity, ln.rule_refs) for ln in below] == [
        (D("0.179"), ["concrete.landing_beam_depth"])
    ]
    result = frame({"concrete.landing_beam_depth": "overall"})
    overall = [
        ln for ln in item_result(result, "RCC-2").lines if ln.description.startswith("Landing")
    ]
    assert overall[0].quantity == D("0.269")  # 2.6 x 0.23 x 0.45 = 0.2691
    # The floor beams follow concrete.beam_depth (overall), unchanged: 1.739 and 0.629.
    beams = [ln.quantity for ln in item_result(result, "RCC-2").lines if ln.group == "Beams"]
    assert beams == [D("0.269"), D("1.739"), D("0.629")]


def test_stair_formwork_soffits_and_landings():
    result = frame()
    # 3.1384710 x 1.2 = 3.766; 3.14 x 1.2 = 3.768
    assert rows(result, "FW-5") == [("Flight 1", D(1), D("3.766")), ("Flight 2", D(1), D("3.768"))]
    assert item_result(result, "FW-5").total == D("7.534")
    assert rows(result, "FW-4")[0] == ("Mid landing", D(1), D("3.120"))  # 2.6 x 1.2


def test_edges_in_running_metres():
    result = frame()
    assert rows(result, "FW-6") == [
        ("Flight 1 sides", D(1), D("3.138")),  # one open side, sqrt(9.85)
        ("Flight 1 risers", D(10), D("12.000")),  # 10 x 1.2; the riser 160 <= 200 mm
        ("Flight 2 sides", D(1), D("3.140")),
        ("Flight 2 risers", D(10), D("12.000")),
        ("Mid landing edge", D(1), D("2.600")),
        ("Chhajja over W1 edge", D(4), D("11.200")),  # 4 x 2.8, 100 mm thick
    ]
    assert item_result(result, "FW-6").total == D("44.078")
    assert all(
        ln.rule_refs == ["formwork.edge_rmt_max_mm"] for ln in item_result(result, "FW-6").lines
    )


def test_an_edge_thicker_than_the_rule_is_not_in_running_metres():
    # Measured in running metres only up to 150 mm: the risers (160) and the waist (150)
    # differ - the risers are thicker, the flight sides (waist 150) are not.
    result = frame({"formwork.edge_rmt_max_mm": 150})
    by_name = {ln.description: ln for ln in item_result(result, "FW-6").lines}
    assert by_name["Flight 1 risers"].status == Status.MISSING_INFO
    assert "160 mm thick, more than the 150 mm" in by_name["Flight 1 risers"].notes[0]
    assert by_name["Flight 1 sides"].quantity == D("3.138")
    assert by_name["Chhajja over W1 edge"].quantity == D("11.200")


def test_extra_for_height():
    result = frame()
    (line,) = item_result(result, "FW-7").lines
    # 6400 - 3500 = 2900: 3 stages of 1000 or part; 3 x 2.6 x 2.8 = 21.840
    assert (line.nos, line.quantity) == (D(3), D("21.840"))
    assert line.notes == ["Propped 6400 mm: 3 stage(s) of 1000 mm over 3500 mm."]
    # In stages of 500: 2900 / 500 = 5.8 -> 6; 6 x 2.6 x 2.8 = 43.680
    halves = frame({"formwork.extra_height_stage_mm": 500})
    assert item_result(halves, "FW-7").lines[0].quantity == D("43.680")


@pytest.mark.parametrize(
    ("height", "stages"),
    [(3000, 0), (3500, 0), (3501, 1), (4500, 1), (4501, 2)],  # at the threshold: nothing
)
def test_extra_height_threshold(height, stages):
    model = make_model(
        items=[item("X", "extra_height_formwork", "Sqm")],
        extra_height_areas=[
            {
                "id": "A1",
                "level": "GF",
                "description": "Hall",
                "length_mm": 2000,
                "breadth_mm": 1000,
                "prop_height_mm": height,
            }
        ],
    )
    result = takeoff(model)
    lines = item_result(result, "X").lines
    if stages == 0:
        assert lines == []
        (issue,) = [i for i in result.issues if i.code == "EXTRA_HEIGHT_NOT_EXCEEDED"]
        assert issue.severity == Severity.INFO
    else:
        # stages x 2.0 x 1.0
        assert [(ln.nos, ln.quantity) for ln in lines] == [(D(stages), D(stages) * 2)]


def test_round_at_item_total():
    concrete = item_result(frame({"rounding.round_at": "item_total"}), "RCC-3")
    # 0.18 sqrt(9.85) + 0.2592 + 0.5652 + 0.2592 + 0.468 = 0.5649247737... + 1.5516
    # = 2.1165247737... -> 2.117 (2.116 with every line rounded)
    with localcontext() as ctx:
        ctx.prec = 50
        exact = D("0.18") * D("9.85").sqrt()
    assert abs(concrete.lines[0].quantity - exact) < D("1e-24")  # not rounded
    assert concrete.total == D("2.117")


# ------------------------------------------------------------------------------------------
# Small models


def stair_model(stair, beams=(), items=None):
    return make_model(
        items=items
        or [
            item("C", "stair_concrete", "Cum"),
            item("F", "stair_formwork", "Sqm"),
            item("E", "edge_formwork", "Rmt"),
        ],
        staircases=[{"id": "ST", "level": "GF", "description": "Stair", **stair}],
        frame_beams=list(beams),
    )


def test_an_exact_slope_and_a_given_length():
    # A 3-4-5 slope: sqrt(2.4^2 + 1.8^2) = 3.0 exactly; 3.0 x 1.0 x 0.15 = 0.450
    result = takeoff(
        stair_model(
            {"waist_mm": 150, "flights": [{"width_mm": 1000, "going_mm": 2400, "rise_mm": 1800}]}
        )
    )
    (flight,) = item_result(result, "C").lines
    assert (flight.length_m, flight.quantity) == (D("3.0"), D("0.450"))


@pytest.mark.parametrize(
    ("stair", "missing"),
    [
        ({"flights": [{"width_mm": 1000, "inclined_length_mm": 3000}]}, "Waist unknown"),
        ({"waist_mm": 150, "flights": [{"width_mm": 1000}]}, "set inclined_length_mm, or"),
        (
            {
                "waist_mm": 150,
                "flights": [{"width_mm": 1000, "inclined_length_mm": 3000, "steps": 8}],
            },
            "Step size unknown",
        ),
        (
            {"landings": [{"length_mm": 1000, "breadth_mm": 1000}]},
            "Landing thickness unknown",
        ),
    ],
)
def test_missing_stair_information(stair, missing):
    lines = item_result(takeoff(stair_model(stair)), "C").lines
    flagged = [ln for ln in lines if ln.status == Status.MISSING_INFO]
    assert flagged and missing in flagged[-1].notes[0]


def test_a_landing_thickness_of_its_own():
    stair = {
        "waist_mm": 150,
        "landings": [{"length_mm": 2000, "breadth_mm": 1000, "thickness_mm": 175}],
    }
    # 2.0 x 1.0 x 0.175 = 0.350, not the waist's 0.300
    assert item_result(takeoff(stair_model(stair)), "C").lines[0].quantity == D("0.350")


def test_a_landing_beam_needs_the_waist_it_carries():
    beam = {
        "id": "LB",
        "level": "GF",
        "description": "Landing beam",
        "length_mm": 2000,
        "width_mm": 230,
        "depth_mm": 450,
        "landing": True,
    }
    result = takeoff(stair_model({}, beams=[beam], items=[item("B", "beam_concrete", "Cum")]))
    (line,) = item_result(result, "B").lines
    assert line.status == Status.MISSING_INFO and "below the waist" in line.notes[0]


def test_beam_validation():
    with pytest.raises(ValidationError, match="a landing beam is not cast on the ground"):
        stair_model(
            {},
            beams=[
                {
                    "id": "LB",
                    "level": "GF",
                    "description": "B",
                    "length_mm": 1,
                    "width_mm": 1,
                    "depth_mm": 450,
                    "landing": True,
                    "on_ground": True,
                }
            ],
        )
    with pytest.raises(ValidationError, match="give inclined_length_mm, or going_mm and"):
        stair_model(
            {"flights": [{"width_mm": 1, "inclined_length_mm": 3000, "going_mm": 1, "rise_mm": 1}]}
        )


def test_a_beam_as_deep_as_its_slab_is_formed_on_its_soffit_only():
    # M5a-3 boundary: slab_thickness_mm == depth_mm is allowed (a band in the slab).
    model = make_model(
        items=[item("BF", "beam_formwork", "Sqm"), item("B", "beam_concrete", "Cum")],
        frame_beams=[
            {
                "id": "B1",
                "level": "GF",
                "description": "Band",
                "length_mm": 3000,
                "width_mm": 600,
                "depth_mm": 150,
                "slab_thickness_mm": 150,
            }
        ],
    )
    result = takeoff(model)
    # Formwork below the slab: 3.0 x (0.6 + 2 x 0) = 1.800; concrete overall 3.0 x 0.6 x 0.15
    assert item_result(result, "BF").lines[0].quantity == D("1.800")
    assert item_result(result, "B").lines[0].quantity == D("0.270")


def test_rule_sets_without_formwork_rules():
    stair = {
        "waist_mm": 150,
        "flights": [{"width_mm": 1000, "inclined_length_mm": 3000, "side_edges": 2}],
    }
    old = rules().model_copy(update={"formwork": None})
    result = takeoff(stair_model(stair), old)
    (edge,) = item_result(result, "E").lines
    assert edge.status == Status.MISSING_INFO and "has no formwork rules" in edge.notes[0]
    # The soffit needs no rule: 3.0 x 1.0 = 3.000
    assert item_result(result, "F").lines[0].quantity == D("3.000")


def test_staircases_not_measured_or_twice_and_tags_that_select_nothing():
    model = make_model(
        levels=[level("GF", storey_height_mm=3000), level("FF")],
        staircases=[{"id": "ST", "level": "GF", "description": "Stair", "waist_mm": 150}],
        column_types=[{"tag": "CA", "width_mm": 300, "depth_mm": 300}],
        columns=[{"id": "C1", "level": "GF", "type": "CA"}],
        items=[
            item("S1", "stair_formwork", "Sqm"),
            item("S2", "stair_formwork", "Sqm", levels=["GF"]),
            item("K1", "column_concrete", "Cum", tags=["CA", "CZ"]),
            item("L1", "lintel_concrete", "Cum", tags=["D9"]),
        ],
    )
    issues = {(i.code, tuple(i.entities)) for i in takeoff(model).issues}
    assert ("FRAME_NOT_MEASURED", ("ST",)) in issues  # no stair_concrete item
    assert ("FRAME_MEASURED_TWICE", ("ST", "boq:S1", "boq:S2")) in issues
    assert ("TAG_SELECTS_NOTHING", ("boq:K1",)) in issues  # CZ: no column of that type
    assert ("TAG_SELECTS_NOTHING", ("boq:L1",)) in issues  # D9: no opening with a lintel


# ------------------------------------------------------------------------------------------
# The workbook


def test_every_stair_formula_recalculates_to_the_engine_value(tmp_path):
    result = frame()
    path = tmp_path / "frame.xlsx"
    write_workbook(result, path)
    ws = openpyxl.load_workbook(path, data_only=True)["Measurement"]
    wf = openpyxl.load_workbook(path)["Measurement"]
    at = rows_by_ref(ws)
    slanted = 0
    for line in result.all_lines():
        r = at[line.id]
        assert D(str(ws.cell(r, C_QTY).value)) == line.quantity, line.id
        if line.derived_from is None:
            got = excel_eval(wf.cell(r, C_QTY).value, ws, r)
            assert D(f"{got:.15g}") == line.quantity, (line.id, wf.cell(r, C_QTY).value)
        if line.slant is not None:
            slanted += 1
            assert wf.cell(r, C_L).value == "=SQRT(2.7^2+1.6^2)"
            assert excel_eval(wf.cell(r, C_L).value, ws, r) == pytest.approx(
                float(SQRT_985), abs=1e-15
            )
    assert slanted == 3  # Flight 1 in concrete, its soffit, its side edge


def test_risers_and_landings_on_the_ground():
    stair = {
        "waist_mm": 150,
        "flights": [
            {
                "width_mm": 1000,
                "inclined_length_mm": 3000,
                "steps": 10,
                "tread_mm": 300,
                "riser_mm": 150,
                "risers": 11,
            }
        ],
        "landings": [
            {
                "description": "Foot landing",
                "length_mm": 1000,
                "breadth_mm": 1000,
                "on_ground": True,
            },
            {"description": "Mid landing", "length_mm": 2000, "breadth_mm": 1000},
        ],
    }
    result = takeoff(
        stair_model(
            stair,
            items=[
                item("E", "edge_formwork", "Rmt"),
                item("LF", "landing_formwork", "Sqm"),
                item("C", "stair_concrete", "Cum"),
            ],
        )
    )
    # 11 risers counted for their edges: 11 x 1.0 = 11.000 (the concrete still has 10 steps)
    assert [(ln.description, ln.quantity) for ln in item_result(result, "E").lines] == [
        ("Flight risers", D("11.000"))
    ]
    assert item_result(result, "C").lines[1].nos == D(10)
    # The landing on the ground has no soffit formwork: only 2.0 x 1.0 = 2.000
    assert [(ln.description, ln.quantity) for ln in item_result(result, "LF").lines] == [
        ("Mid landing", D("2.000"))
    ]
