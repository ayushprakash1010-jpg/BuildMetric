"""M6b-1: reinforcement BOQ items (weights from the bar bending schedule) and the BBS sheet.

Synthetic bars only; every expected value is worked out by hand in the comment beside it.
"""

import re
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from buildmetric.app import create_app
from buildmetric.excel import BBS, SHEETS, STEEL, sheet_names, write_workbook
from buildmetric.inputs import load_model
from buildmetric.model.building import BAR_SHAPES
from buildmetric.model.enums import Severity, Status
from tests.frontend import constant
from tests.helpers import item, item_result, level, make_model, rules, takeoff
from tests.workbook_check import C_L, C_QTY, excel_eval, rows_by_ref

FRAME = Path(__file__).resolve().parents[1] / "examples" / "sample_frame.yaml"
MANUAL = item("M", "manual", "Cum", extra_lines=[{"description": "x", "nos": 1, "level": "FDN"}])


def free(gid, lv, dia, a, per, members, shape="straight"):
    """Bars of no modelled member: ``members`` alike with ``per`` bars each."""
    return {
        "id": gid,
        "level": lv,
        "mark": gid,
        "dia_mm": dia,
        "shape": shape,
        "segments": {"a": a},
        "per_member": per,
        "members": members,
    }


# FDN: 12 mm 4 x 9 = 36 bars x 1.500 = 54.000 m; 8 mm 2 x 10 = 20 bars x 1.000 = 20.000 m
# GF:  12 mm 3 x 4 = 12 bars x 3.000 = 36.000 m
#      8 mm links 5 x 4 = 20 bars x (0.300 + 2 hooks of max(10 x 0.008, 0.075) = 0.080) = 0.460
#      -> 20 x 0.460 = 9.200 m
BARS = [
    free("G1", "FDN", 12, 1500, 9, 4),
    free("G2", "FDN", 8, 1000, 10, 2),
    free("G3", "GF", 12, 3000, 4, 3),
    free("G4", "GF", 8, 300, 4, 5, shape="link"),
]
STEEL_12 = item("S1", "reinforcement", "MT", diameters=[12])
STEEL_8 = item("S2", "reinforcement", "Kg", diameters=[8])


def model(*items, bars=BARS, levels=None):
    return make_model(
        levels=levels or [level("FDN", "Foundation"), level("GF", "Ground Floor")],
        items=[MANUAL, *items],
        bar_groups=bars,
    )


def result(*items, bars=BARS, overrides=None, levels=None):
    return takeoff(model(*items, bars=bars, levels=levels), rules(overrides))


# ------------------------------------------------------------------------------------------
# The calculator


def test_level_totals_weigh_each_diameter_at_each_level():
    s = result(STEEL_12).bbs
    got = {(t.level, t.dia_mm): (t.total_m, t.kg, t.mt) for t in s.level_totals}
    assert got == {
        # 20.000 x 0.395 = 7.900 kg; 54.000 x 0.888 = 47.952 kg
        ("FDN", 8): (D("20.000"), D("7.900"), D("0.0079")),
        ("FDN", 12): (D("54.000"), D("47.952"), D("0.047952")),
        # 9.200 x 0.395 = 3.634 kg; 36.000 x 0.888 = 31.968 kg
        ("GF", 8): (D("9.200"), D("3.634"), D("0.003634")),
        ("GF", 12): (D("36.000"), D("31.968"), D("0.031968")),
    }
    # The whole schedule: 12 mm 54 + 36 = 90 m x 0.888 = 79.920 kg
    assert {t.dia_mm: t.kg for t in s.totals} == {8: D("11.534"), 12: D("79.920")}
    assert all(t.level is None for t in s.totals)


def test_a_reinforcement_item_in_tonnes():
    r = result(STEEL_12, STEEL_8)
    steel = item_result(r, "S1")
    assert [(ln.level, ln.nos, ln.length_m, ln.quantity, ln.bar_dia_mm) for ln in steel.lines] == [
        # 1 x 0.047952 MT, not rounded (bbs.item_round_at item_total)
        ("FDN", D(1), D("0.047952"), D("0.047952"), 12),
        # 1 x 0.031968 MT
        ("GF", D(1), D("0.031968"), D("0.031968"), 12),
    ]
    # 0.047952 + 0.031968 = 0.079920 -> 0.080 (the total alone, to 3 decimals)
    assert steel.total == D("0.080")
    assert steel.level_totals == {"FDN": D("0.047952"), "GF": D("0.031968")}
    line = steel.lines[0]
    assert line.description == "12 mm dia bars (bar bending schedule)"
    assert line.sources == ["G1"]
    assert line.rule_refs == ["bbs.unit_weights_kg_m", "bbs.kg_decimals"]
    assert line.notes == ["54.000 m x 0.888 kg/m = 47.952 kg"]
    assert line.status == Status.CALCULATED


def test_a_reinforcement_item_in_kilograms():
    steel = item_result(result(STEEL_12, STEEL_8), "S2")
    # FDN 7.900 kg, GF 3.634 kg (unrounded: already 3 decimals); 7.900 + 3.634 = 11.534
    assert [(ln.level, ln.quantity) for ln in steel.lines] == [
        ("FDN", D("7.900")),
        ("GF", D("3.634")),
    ]
    assert steel.total == D("11.534")


def test_steel_rounds_its_total_and_finishes_their_lines():
    # A finish line 1.234 x 1.234 = 1.522756 m2 stays rounded line by line (rounding.round_at
    # line): 1.523; the steel lines stay as the schedule gives them.
    finish = item(
        "F",
        "manual",
        "Sqm",
        extra_lines=[
            {"description": "a", "nos": 1, "level": "FDN", "length_mm": 1234, "breadth_mm": 1234}
        ],
    )
    r = result(finish, STEEL_12)
    assert item_result(r, "F").lines[0].quantity == D("1.523")
    assert [ln.quantity for ln in item_result(r, "S1").lines] == [D("0.047952"), D("0.031968")]
    assert r.ruleset.line_places("reinforcement") is None
    assert r.ruleset.line_places("flooring") == 3


def test_steel_rounded_line_by_line_when_the_rule_set_says():
    r = result(STEEL_12, overrides={"bbs.item_round_at": "line"})
    steel = item_result(r, "S1")
    # 0.047952 -> 0.048; 0.031968 -> 0.032; 0.048 + 0.032 = 0.080
    assert [ln.quantity for ln in steel.lines] == [D("0.048"), D("0.032")]
    assert steel.level_totals == {"FDN": D("0.048"), "GF": D("0.032")}
    assert steel.total == D("0.080")
    # Left out (rule sets written before it): as rounding.round_at, here line.
    unset = result(STEEL_12, overrides={"bbs.item_round_at": None})
    assert [ln.quantity for ln in item_result(unset, "S1").lines] == [D("0.048"), D("0.032")]


def test_every_diameter_without_a_selector_and_levels_select():
    every = item("S", "reinforcement", "MT")
    lines = item_result(result(every), "S").lines
    assert [(ln.level, ln.bar_dia_mm) for ln in lines] == [
        ("FDN", 8),
        ("FDN", 12),
        ("GF", 8),
        ("GF", 12),
    ]
    upper = item("S", "reinforcement", "MT", levels=["GF"])
    assert [ln.bar_dia_mm for ln in item_result(result(upper), "S").lines] == [8, 12]


def test_an_unweighed_diameter_is_missing_not_zero():
    bars = [*BARS, free("G5", "GF", 7, 1000, 1, 1)]
    r = result(item("S", "reinforcement", "MT", diameters=[7]), bars=bars)
    (line,) = item_result(r, "S").lines
    assert (line.length_m, line.quantity, line.status) == (None, None, Status.MISSING_INFO)
    assert "No nominal mass for 7 mm in the rule set" in line.notes[0]
    assert item_result(r, "S").status == Status.MISSING_INFO
    assert "BAR_DIAMETER_UNWEIGHED" in {i.code for i in r.issues}


def test_bars_missing_information_make_the_weight_doubtful():
    no_count = {**free("G5", "GF", 12, 1000, 1, 1), "per_member": None}
    r = result(STEEL_12, bars=[*BARS, no_count])
    gf = item_result(r, "S1").lines[1]
    # G5 has no length, so GF 12 mm stays 36.000 m = 31.968 kg, but is not complete
    assert gf.length_m == D("0.031968")
    assert gf.status == Status.NEEDS_REVIEW
    assert "Bars of this diameter are MISSING_INFO on the bar bending schedule." in gf.notes
    assert gf.sources == ["G3", "G5"]


def test_validation():
    with pytest.raises(ValidationError, match="'diameters' only apply to reinforcement"):
        make_model(items=[item("X", "flooring", finish="v", diameters=[8])])
    with pytest.raises(ValidationError, match="unit Sqm is not valid for calculator"):
        make_model(items=[item("X", "reinforcement", "Sqm")])
    with pytest.raises(ValidationError, match="a diameter is listed twice"):
        make_model(items=[item("X", "reinforcement", "MT", diameters=[8, 8])])
    with pytest.raises(ValidationError, match="diameters"):
        make_model(items=[item("X", "reinforcement", "MT", diameters=[])])


def test_without_bbs_rules_nothing_is_weighed():
    rule_set = rules().model_copy(update={"bbs": None})
    r = takeoff(model(STEEL_12), rule_set)
    assert item_result(r, "S1").lines == []
    codes = {i.code for i in r.issues}
    assert {"BBS_RULES_MISSING", "ITEM_SELECTS_NOTHING"} <= codes


def test_the_sample_frame_steel_items():
    model_, _ = load_model(FRAME)
    r = takeoff(model_)
    assert [i.code for i in r.issues] == ["RULESET_UNCONFIRMED"]  # every diameter billed once
    got = {
        code: [(ln.level, ln.bar_dia_mm, ln.length_m, ln.quantity) for ln in steel.lines]
        for code in ("STL-1", "STL-2", "STL-3")
        for steel in [item_result(r, code)]
    }
    assert got == {
        "STL-1": [
            ("FDN", 8, D("0.055534"), D("0.055534")),  # 140.592 x 0.395 = 55.53384 -> 55.534 kg
            ("GF", 8, D("0.07894"), D("0.07894")),  # 199.848 x 0.395 = 78.93996 -> 78.940 kg
            ("FF", 8, D("0.187799"), D("0.187799")),  # 475.440 x 0.395 = 187.7988 -> 187.799
        ],
        "STL-2": [
            ("FDN", 10, D("0.046522"), D("0.046522")),  # 75.40 x 0.617 = 46.5218 -> 46.522 kg
            ("FDN", 12, D("0.267821"), D("0.267821")),  # 301.60 x 0.888 = 267.8208 -> 267.821
            ("FF", 10, D("0.138134"), D("0.138134")),  # 223.88 x 0.617 = 138.13396 -> 138.134
        ],
        "STL-3": [
            ("FDN", 16, D("0.270622"), D("0.270622")),  # 171.28 x 1.58 = 270.6224 -> 270.622
            ("FDN", 20, D("0.13338"), D("0.13338")),  # 54.00 x 2.47 = 133.380 kg
            ("GF", 16, D("0.022815"), D("0.022815")),  # 14.44 x 1.58 = 22.8152 -> 22.815 kg
            ("GF", 20, D("0.373464"), D("0.373464")),  # 151.20 x 2.47 = 373.464 kg
            ("FF", 16, D("0.221642"), D("0.221642")),  # 140.28 x 1.58 = 221.6424 -> 221.642
        ],
    }
    # Only the totals are rounded: 0.055534 + 0.07894 + 0.187799 = 0.322273 -> 0.322;
    # 0.046522 + 0.267821 + 0.138134 = 0.452477 -> 0.452;
    # 0.270622 + 0.13338 + 0.022815 + 0.373464 + 0.221642 = 1.021923 -> 1.022
    assert [item_result(r, c).total for c in ("STL-1", "STL-2", "STL-3")] == [
        D("0.322"),
        D("0.452"),
        D("1.022"),
    ]


# ------------------------------------------------------------------------------------------
# Every diameter billed once


def _billing(r):
    return sorted(
        (i.code, i.message.split(" are ")[0])
        for i in r.issues
        if i.code.startswith("BAR_DIAMETER_")
    )


def test_a_diameter_no_item_weighs_is_flagged():
    r = result(STEEL_12)
    # 8 mm at FDN (20.000 m) and GF (9.200 m) go in no item
    assert _billing(r) == [
        ("BAR_DIAMETER_NOT_BILLED", "8 mm bars at level FDN (20.000 m)"),
        ("BAR_DIAMETER_NOT_BILLED", "8 mm bars at level GF (9.200 m)"),
    ]
    warning = next(i for i in r.issues if i.code == "BAR_DIAMETER_NOT_BILLED")
    assert warning.severity == Severity.WARNING
    assert warning.entities == ["G2"]


def test_a_diameter_two_items_weigh_is_flagged():
    r = result(STEEL_12, STEEL_8, item("S3", "reinforcement", "MT", levels=["GF"]))
    # S3 weighs every diameter at GF: 8 mm with S2, 12 mm with S1
    assert _billing(r) == [
        ("BAR_DIAMETER_BILLED_TWICE", "12 mm bars at level GF (36.000 m)"),
        ("BAR_DIAMETER_BILLED_TWICE", "8 mm bars at level GF (9.200 m)"),
    ]


def test_items_split_by_level_bill_once():
    lower = item("S1", "reinforcement", "MT", levels=["FDN"])
    upper = item("S2", "reinforcement", "MT", levels=["GF"])
    assert _billing(result(lower, upper)) == []
    # No reinforcement item yet: the schedule is not billed, and nothing is flagged.
    assert _billing(result()) == []


# ------------------------------------------------------------------------------------------
# The BBS sheet


def _workbook(r, tmp_path):
    out = tmp_path / "bbs.xlsx"
    write_workbook(r, out)
    return openpyxl.load_workbook(out), openpyxl.load_workbook(out, data_only=True)


def _recalculated(wf, wv, sheet, sumifs=False):
    """Every formula of the sheet, recalculated from the cached cells, against its cache."""
    checked = 0
    for row in wf[sheet].iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith("="):
                if "SUMIFS" in cell.value and not sumifs:
                    continue
                got = excel_eval(cell.value, wv[sheet], cell.row, wv)
                assert got == pytest.approx(wv[sheet][cell.coordinate].value, abs=1e-9), (
                    sheet,
                    cell.coordinate,
                    cell.value,
                )
                checked += 1
    return checked


def _footer(ws, label):
    """Column -> value of the footer row with this label (in column U)."""
    for r in range(1, ws.max_row + 1):
        if ws.cell(r, 21).value == label:
            return r
    raise AssertionError(label)


def test_the_bbs_sheet_reproduces_the_schedule(tmp_path):
    r = result(STEEL_12, STEEL_8)
    wf, wv = _workbook(r, tmp_path)
    assert wf.sheetnames == list(sheet_names(r))
    assert wf.sheetnames[3] == BBS and BBS not in SHEETS
    ws, wsv = wf[BBS], wv[BBS]
    header = next(r for r in range(1, 10) if ws.cell(r, 1).value == "Ref")
    # Every diameter heads its column (a number), none left blank
    assert [ws.cell(header, c).value for c in (22, 23)] == [8, 12]
    assert ws.cell(header, 24).value == "Status"
    at = rows_by_ref(ws, "BB-", 1)
    g1 = at["BB-00001"]  # G1: FDN 12 mm
    assert [ws.cell(g1, c).value for c in (6, 7, 8)] == [12, 4, 9]
    assert ws.cell(g1, 9).value == f"=G{g1}*H{g1}"
    assert ws.cell(g1, 20).value == f"=SUM(J{g1}:O{g1})+P{g1}+R{g1}*S{g1}-Q{g1}"
    assert ws.cell(g1, 21).value == f"=I{g1}*T{g1}"
    assert ws.cell(g1, 22).value == f"=IF($F{g1}=V${header},$U{g1},0)"
    # 36 bars x 1.500 = 54.000 m under 12 mm, 0 under 8 mm
    assert (wsv.cell(g1, 9).value, wsv.cell(g1, 21).value) == (36, 54)
    assert (wsv.cell(g1, 22).value, wsv.cell(g1, 23).value) == (0, 54)
    g4 = at["BB-00004"]  # G4: GF 8 mm links, hooks 2 x 0.080 = 0.160 per bar
    assert wsv.cell(g4, 16).value == pytest.approx(0.16)
    assert wsv.cell(g4, 20).value == pytest.approx(0.46)

    # Levels FDN and GF each, then all levels
    fdn_kg = _footer(ws, "Weight (kg), Foundation")
    unit = _footer(ws, "Unit weight (kg/m)")
    every_kg = _footer(ws, "Weight (kg), all levels")
    assert ws.cell(fdn_kg, 22).value == f"=ROUND(V{fdn_kg - 1}*V${unit},3)"
    assert ws.cell(fdn_kg + 1, 22).value == f"=V{fdn_kg}/1000"
    assert [wsv.cell(unit, c).value for c in (22, 23)] == [0.395, 0.888]
    # FDN 7.900 kg and 47.952 kg; all levels 11.534 kg and 79.920 kg; 0.011534 and 0.07992 MT
    assert [wsv.cell(fdn_kg, c).value for c in (22, 23)] == [7.9, 47.952]
    assert [wsv.cell(every_kg, c).value for c in (22, 23)] == [11.534, 79.92]
    assert [wsv.cell(every_kg + 1, c).value for c in (22, 23)] == [0.011534, 0.07992]
    assert ws.cell(every_kg - 2, 22).value.startswith("=SUM(V")
    # 4 bars x (bars, cutting, total, 2 diameters) = 20; FDN and GF 2 x 3 rows x 2 = 12;
    # all levels 3 rows x 2 = 6: 38 formulas
    assert _recalculated(wf, wv, BBS) == 38


def test_reinforcement_lines_take_l_from_the_bbs_sheet(tmp_path):
    r = result(STEEL_12, STEEL_8)
    wf, wv = _workbook(r, tmp_path)
    ws, wsv = wf["Measurement"], wv["Measurement"]
    at = rows_by_ref(ws)
    bbs = wf[BBS]
    fdn_kg = _footer(bbs, "Weight (kg), Foundation")
    gf_kg = _footer(bbs, "Weight (kg), Ground Floor")
    s1, s2 = item_result(r, "S1").lines, item_result(r, "S2").lines
    # MT lines: the MT row of their level; Kg lines: the kg row
    assert ws.cell(at[s1[0].id], C_L).value == f"=BBS!$W${fdn_kg + 1}"
    assert ws.cell(at[s1[1].id], C_L).value == f"=BBS!$W${gf_kg + 1}"
    assert ws.cell(at[s2[0].id], C_L).value == f"=BBS!$V${fdn_kg}"
    assert wsv.cell(at[s1[0].id], C_L).value == 0.047952
    # Steel lines are not rounded (bbs.item_round_at item_total); the item total is
    row = at[s1[0].id]
    assert ws.cell(row, C_QTY).value == f"=PRODUCT(D{row}:G{row})"
    assert wsv.cell(row, C_QTY).value == 0.047952
    total = row + 3  # FDN line, GF level label, GF line, then the total
    assert ws.cell(total, 3).value == "Total Qty."
    assert ws.cell(total, C_QTY).value.startswith("=ROUND(SUM(")
    assert wsv.cell(total, C_QTY).value == 0.08  # 0.047952 + 0.031968 = 0.07992 -> 0.080
    assert _recalculated(wf, wv, "Measurement") > 0
    # The Abstract's level columns (sums of the unrounded lines) and its check (0)
    assert _recalculated(wf, wv, "Abstract", sumifs=True) > 0
    summary = [c.value for row in wv["Summary"].iter_rows() for c in row]
    assert (
        "each line's quantity to 3 decimals; steel items: totals only, lines not rounded" in summary
    )


def test_one_level_links_to_the_totals(tmp_path):
    bars = [b for b in BARS if b["level"] == "FDN"]
    r = result(STEEL_12, bars=bars)
    wf, wv = _workbook(r, tmp_path)
    bbs = wf[BBS]
    labels = [bbs.cell(r, 21).value for r in range(1, bbs.max_row + 1)]
    assert "Weight (kg)" in labels and not any(", " in str(x) for x in labels if x)
    kg = _footer(bbs, "Weight (kg)")
    (line,) = item_result(r, "S1").lines
    row = rows_by_ref(wf["Measurement"])[line.id]
    assert wf["Measurement"].cell(row, C_L).value == f"=BBS!$W${kg + 1}"
    _recalculated(wf, wv, BBS)
    _recalculated(wf, wv, "Measurement")


@pytest.mark.parametrize(
    ("mode", "formula", "expected"),
    [
        # 1.510 m: up to the next 25 mm, 1510 / 25 = 60.4 -> 61 x 25 = 1.525
        ("up", "ROUNDUP(ROUND((SUM(J{r}:O{r})+P{r}+R{r}*S{r}-Q{r})*1000/25,6),0)*25/1000", 1.525),
        # to the nearest 25 mm: 60.4 -> 60 x 25 = 1.500
        ("nearest", "MROUND((SUM(J{r}:O{r})+P{r}+R{r}*S{r}-Q{r})*1000,25)/1000", 1.5),
    ],
)
def test_rounded_cutting_lengths(tmp_path, mode, formula, expected):
    overrides = {"bbs.round_at": "cutting_length", "bbs.cutting_mode": mode}
    r = result(STEEL_12, bars=[free("G1", "FDN", 12, 1510, 1, 1)], overrides=overrides)
    assert r.bbs.lines[0].cutting_m == D(str(expected))
    wf, wv = _workbook(r, tmp_path)
    row = rows_by_ref(wf[BBS], "BB-", 1)["BB-00001"]
    assert wf[BBS].cell(row, 20).value == "=" + formula.format(r=row)
    assert wv[BBS].cell(row, 20).value == expected
    _recalculated(wf, wv, BBS)


def test_an_unweighed_diameter_on_the_sheet(tmp_path):
    r = result(
        item("S", "reinforcement", "MT", diameters=[7]),
        bars=[free("G1", "FDN", 7, 1000, 1, 1)],
    )
    wf, _ = _workbook(r, tmp_path)
    bbs = wf[BBS]
    unit = _footer(bbs, "Unit weight (kg/m)")
    assert bbs.cell(unit, 22).value == "not given"
    assert bbs.cell(unit + 1, 22).value == "NOT WEIGHED"
    ws = wf["Measurement"]
    (line,) = item_result(r, "S").lines
    row = rows_by_ref(ws)[line.id]
    assert (ws.cell(row, C_L).value, ws.cell(row, C_QTY).value) == (None, "MISSING")


def test_trace_and_review_name_the_bars(tmp_path):
    no_dia = {**free("G5", "GF", 12, 1000, 1, 1), "dia_mm": None}
    r = result(STEEL_12, STEEL_8, bars=[*BARS, no_dia])
    wf, _ = _workbook(r, tmp_path)
    trace = wf["Trace"]
    rows = {
        trace.cell(i, 1).value: [trace.cell(i, c).value for c in range(1, 10)]
        for i in range(1, trace.max_row + 1)
    }
    assert rows["BB-00001"][:7] == [
        "BB-00001",
        BBS,
        "FDN",
        "- G1: 12 mm straight",
        "CALCULATED",
        "G1",
        "USER_INPUT",
    ]
    assert rows["BB-00005"][3] == "- G5: dia not given straight"
    # The reinforcement lines are measured from the bar groups
    s1 = item_result(r, "S1").lines[0]
    assert rows[s1.id][5:7] == ["G1", "USER_INPUT"]
    review = wf["Review"]
    texts = [review.cell(i, 1).value for i in range(1, review.max_row + 1)]
    assert "BB-00005" in texts
    rule_texts = [review.cell(i, 2).value for i in range(1, review.max_row + 1)]
    assert "bbs.unit_weights_kg_m" in rule_texts and "bbs.bend_deduction" in rule_texts


def test_no_bars_no_bbs_sheet(tmp_path):
    r = takeoff(make_model(levels=[level("FDN", "Foundation")], items=[MANUAL]))
    wf, _ = _workbook(r, tmp_path)
    assert wf.sheetnames == list(SHEETS)
    # Bars but no steel item: the BBS sheet, no Steel Abstract
    r = result()
    assert r.steel is None
    wf, _ = _workbook(r, tmp_path)
    assert BBS in wf.sheetnames and STEEL not in wf.sheetnames


# ------------------------------------------------------------------------------------------
# The steel abstract


def test_the_steel_abstract_reconciles_the_schedule_and_the_items():
    s = result(STEEL_12, STEEL_8).steel
    rows = {
        d.dia_mm: (d.total_m, d.bbs_kg, d.levels_kg, d.billed_kg, d.difference_kg, d.items)
        for d in s.diameters
    }
    assert rows == {
        # 20.000 + 9.200 = 29.200 m x 0.395 = 11.534 kg; levels 7.900 + 3.634 = 11.534;
        # S2 (Kg) bills 7.900 + 3.634 = 11.534
        8: (D("29.200"), D("11.534"), D("11.534"), D("11.534"), D(0), ["S2"]),
        # 54 + 36 = 90 m x 0.888 = 79.920 kg; levels 47.952 + 31.968 = 79.920;
        # S1 (MT) bills (0.047952 + 0.031968) x 1000 = 79.920
        12: (D("90.000"), D("79.920"), D("79.920"), D("79.920"), D(0), ["S1"]),
    }
    assert [(i.code, i.unit.value, i.total, i.mt) for i in s.items] == [
        ("S1", "MT", D("0.080"), D("0.080")),  # 0.07992 -> 0.080
        ("S2", "Kg", D("11.534"), D("0.011534")),  # 11.534 / 1000
    ]
    # Schedule 11.534 + 79.920 = 91.454 kg = 0.091454 MT; the lines bill the same
    assert (s.bbs_kg, s.bbs_mt, s.billed_kg, s.difference_kg) == (
        D("91.454"),
        D("0.091454"),
        D("91.454"),
        D(0),
    )
    # The items' totals: 0.080 + 0.011534 = 0.091534; 0.091534 - 0.091454 = 0.000080 (S1's
    # total rounded up from 0.07992): rounding, not reported
    assert (s.billed_mt, s.difference_mt) == (D("0.091534"), D("0.000080"))
    assert "STEEL_NOT_RECONCILED" not in {i.code for i in result(STEEL_12, STEEL_8).issues}


def test_steel_not_billed_or_billed_twice_is_not_reconciled():
    r = result(STEEL_12)
    (warning,) = [i for i in r.issues if i.code == "STEEL_NOT_RECONCILED"]
    # 8 mm: nothing billed against 7.900 + 3.634 = 11.534 kg
    assert warning.severity == Severity.WARNING
    assert "The steel items bill 79.920 kg of steel; the bar bending schedule weighs 91.454 kg" in (
        warning.message
    )
    assert "8 mm (0.000 kg billed, 11.534 kg weighed)" in warning.message
    twice = result(STEEL_12, STEEL_8, item("S3", "reinforcement", "Kg", diameters=[8]))
    (warning,) = [i for i in twice.issues if i.code == "STEEL_NOT_RECONCILED"]
    # 8 mm billed by S2 and S3: 2 x 11.534 = 23.068 kg
    assert "8 mm (23.068 kg billed, 11.534 kg weighed)" in warning.message
    assert warning.entities == ["boq:S2", "boq:S3"]


def test_the_steel_abstract_sheet(tmp_path):
    r = result(STEEL_12, STEEL_8)
    wf, wv = _workbook(r, tmp_path)
    assert wf.sheetnames.index(STEEL) == wf.sheetnames.index(BBS) + 1
    ws, wsv = wf[STEEL], wv[STEEL]
    header = next(i for i in range(1, 12) if ws.cell(i, 1).value == "Dia (mm)")
    r8, r12, total = header + 1, header + 2, header + 3
    bbs = wf[BBS]
    every_kg = _footer(bbs, "Weight (kg), all levels")
    assert ws.cell(r8, 4).value == f"=BBS!$V${every_kg}"
    assert ws.cell(r8, 6).value == (
        f'=SUMIFS(Measurement!$H:$H,Measurement!$O:$O,$A{r8},Measurement!$P:$P,"Kg")'
        f'+SUMIFS(Measurement!$H:$H,Measurement!$O:$O,$A{r8},Measurement!$P:$P,"MT")*1000'
    )
    # 8 mm: 29.2 m, 0.395, 11.534 kg on the BBS and billed; 12 mm: 79.92 kg
    assert [wsv.cell(r8, c).value for c in range(1, 9)] == [
        8,
        29.2,
        0.395,
        11.534,
        0.011534,
        11.534,
        0.011534,
        0,
    ]
    assert wsv.cell(r12, 6).value == pytest.approx(79.92)
    assert wsv.cell(total, 4).value == pytest.approx(91.454)  # 11.534 + 79.920
    texts = [ws.cell(i, 2).value for i in range(1, ws.max_row + 1)]
    billed = texts.index("Billed by the steel items (MT)") + 1
    # 0.080 + 0.011534 = 0.091534 MT; the schedule 0.091454; difference 0.00008
    assert [wsv.cell(billed + k, 6).value for k in range(3)] == pytest.approx(
        [0.091534, 0.091454, 0.00008]
    )
    # Every formula, the SUMIFS of the Measurement sheet's hidden columns included:
    # 2 diameters x 7 (B..H) + the total row's 5 + 2 items x 2 + the 3 rows below = 26
    assert _recalculated(wf, wv, STEEL, sumifs=True) == 26
    meas = wf["Measurement"]
    # The helper columns M to P are hidden (one <col> element: openpyxl keys it by M)
    helpers = meas.column_dimensions["M"]
    assert helpers.hidden and (helpers.min, helpers.max) == (13, 16)
    line = item_result(r, "S2").lines[0]
    row = rows_by_ref(meas)[line.id]
    assert (meas.cell(row, 15).value, meas.cell(row, 16).value) == (8, "Kg")


def test_an_unweighed_diameter_in_the_steel_abstract(tmp_path):
    r = result(
        item("S", "reinforcement", "MT"),
        bars=[*BARS, free("G5", "GF", 7, 1000, 1, 1)],
    )
    (row7,) = [d for d in r.steel.diameters if d.dia_mm == 7]
    assert (row7.bbs_kg, row7.levels_kg, row7.billed_kg, row7.difference_kg) == (
        None,
        None,
        D(0),
        None,
    )
    assert row7.status == Status.MISSING_INFO
    wf, wv = _workbook(r, tmp_path)
    ws = wf[STEEL]
    at = next(i for i in range(1, ws.max_row + 1) if ws.cell(i, 1).value == 7)
    assert [ws.cell(at, c).value for c in (3, 4, 5, 8)] == [
        "not given",
        "NOT WEIGHED",
        "NOT WEIGHED",
        None,
    ]
    _recalculated(wf, wv, STEEL, sumifs=True)


# ------------------------------------------------------------------------------------------
# The recalculation the tests rely on


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("=IF(8=8,1.5,0)", 1.5),
        ("=IF(8=12,1.5,0)", 0),
        ("=ROUND(2.0005,3)", 2.001),  # halves away from zero, as Excel
        ("=ROUNDUP(1.2001,2)", 1.21),
        ("=ROUNDUP(ROUND(1.0*1000/25,6),0)*25/1000", 1.0),  # 40 steps exactly: not taken up
        ("=MROUND(1512.5,25)/1000", 1.525),  # 60.5 steps: halves away from zero
        ("=MROUND(1510,25)/1000", 1.5),
    ],
)
def test_excel_functions(formula, expected):
    assert excel_eval(formula, None) == pytest.approx(expected)


# ------------------------------------------------------------------------------------------
# The app: the Reinforcement tab shows what the engine computed


def _model_data(*items, bars=BARS):
    return {
        "project": {"name_of_work": "Synthetic test building", "building": "Block T"},
        "levels": [level("FDN", "Foundation"), level("GF", "Ground Floor")],
        "bar_groups": bars,
        "boq_items": [MANUAL, *items],
    }


def test_the_app_serves_the_schedule_and_the_steel_abstract(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "Synthetic steel"}).json()["id"]
    assert client.put(f"/api/projects/{pid}/model", json=_model_data(STEEL_12)).status_code == 200
    got = client.post(f"/api/projects/{pid}/bbs").json()
    assert set(got) == {"bbs", "steel", "issues", "message", "problems"}
    assert (got["message"], got["problems"]) == (None, [])
    lines = {ln["group"]: ln for ln in got["bbs"]["lines"]}
    # G1: 4 members x 9 = 36 bars x 1.500 = 54.000 m; G4 links 0.300 + 2 x 0.080 = 0.460 m
    assert (D(lines["G1"]["cutting_m"]), lines["G1"]["bars"], D(lines["G1"]["total_m"])) == (
        D("1.5"),
        36,
        D("54"),
    )
    assert D(lines["G4"]["cutting_m"]) == D("0.46")
    # 8 mm 20.000 + 9.200 = 29.200 m x 0.395 = 11.534 kg; 12 mm 54 + 36 = 90 m x 0.888
    totals = {t["dia_mm"]: (D(t["total_m"]), D(t["kg"])) for t in got["bbs"]["totals"]}
    assert totals == {8: (D("29.2"), D("11.534")), 12: (D("90"), D("79.92"))}
    assert {(t["level"], t["dia_mm"]) for t in got["bbs"]["level_totals"]} == {
        ("FDN", 8),
        ("FDN", 12),
        ("GF", 8),
        ("GF", 12),
    }
    # Only S1 bills 12 mm: the 8 mm of 11.534 kg is billed by nothing
    rows = {d["dia_mm"]: (D(d["billed_kg"]), d["items"]) for d in got["steel"]["diameters"]}
    assert rows == {8: (D(0), []), 12: (D("79.92"), ["S1"])}
    # Only the issues about bars and steel (not RULESET_UNCONFIRMED)
    codes = {i["code"] for i in got["issues"]}
    assert codes == {"BAR_DIAMETER_NOT_BILLED", "STEEL_NOT_RECONCILED"}
    # The takeoff gives the same schedule and abstract
    summary = client.post(f"/api/projects/{pid}/takeoff").json()
    assert summary["bbs"] == got["bbs"] and summary["steel"] == got["steel"]
    assert "RULESET_UNCONFIRMED" in {i["code"] for i in summary["issues"]}


def test_the_app_schedule_leaves_out_what_is_not_finished(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "Synthetic steel"}).json()["id"]
    data = _model_data(STEEL_12)
    data["bar_groups"] = [{**BARS[0], "colour": "red"}]  # a key the model does not know
    client.put(f"/api/projects/{pid}/model", json=data)
    # That bar group is left out, and said to be (finding 8); the steel item has no quantity.
    left = client.post(f"/api/projects/{pid}/bbs").json()
    assert (left["bbs"], left["message"]) == (None, None)
    (issue,) = [i for i in left["issues"] if i["code"] == "ROW_NOT_FINISHED"]
    assert issue["entities"] == [BARS[0]["id"]] and "colour" in issue["message"]
    steel = client.post(f"/api/projects/{pid}/takeoff").json()["items"]
    assert [i["total"] for i in steel if i["calculator"] == "reinforcement"] == [None]
    # No level: nothing can be measured.
    data["levels"] = []
    client.put(f"/api/projects/{pid}/model", json=data)
    # Not an error (the tab asks after every save): nothing computed, and what is missing
    incomplete = client.post(f"/api/projects/{pid}/bbs")
    assert incomplete.status_code == 200
    got = incomplete.json()
    assert (got["bbs"], got["steel"], got["message"]) == (None, None, "the model is not complete")
    assert any(p.startswith("levels") for p in got["problems"])
    # The takeoff still refuses it
    assert client.post(f"/api/projects/{pid}/takeoff").status_code == 422
    # Without bar groups there is no schedule: None, not an empty one
    client.put(f"/api/projects/{pid}/model", json=_model_data(bars=[]))
    assert client.post(f"/api/projects/{pid}/bbs").json() == {
        "bbs": None,
        "steel": None,
        "issues": [],
        "message": None,
        "problems": [],
    }
    # An unknown project is still an error
    assert client.post("/api/projects/nope/bbs").status_code == 404


def test_the_app_names_the_segments_of_every_shape():
    """The Reinforcement tab's shape picker and sketches (js/reinforcement.js) letter each shape's
    segments as model/building.py BAR_SHAPES names them."""
    shapes = dict(re.findall(r'(\w+): "([a-f]+)"', constant("BAR_SHAPES", r"\{(.*?)\n\}")))
    assert shapes == {name: "".join(segs) for name, (segs, _, _) in BAR_SHAPES.items()}
    sketch = constant("BAR_SKETCH", r"\{(.*?)\n\}")
    for name, segs in shapes.items():
        # a letter position for each segment: [[x, y], ...] after "labels:"
        row = re.search(rf"\n  {name}: \{{.*labels: \[(.*)\] \}},", sketch)
        assert row is not None, name
        assert len(re.findall(r"\[-?\d+, -?\d+\]", row.group(1))) == len(segs), name
