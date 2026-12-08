"""M6a-1: the bar bending schedule - cutting lengths, counts, rounding and kilograms.

Synthetic bars only; every expected value is worked out by hand in the comment beside it.
"""

from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from buildmetric.model.enums import Severity, Status, Unit
from buildmetric.units import round_count, round_step
from tests.helpers import item, level, make_model, rules, takeoff

IS2502 = {"bbs.bend_deduction": "is2502"}


def model(*groups, **sections):
    """A foundation level with four FA footings (the members of footing bars)."""
    data = {
        "levels": [level("FDN", "Foundation")],
        "footing_types": [{"tag": "FA", "length_mm": 1500, "breadth_mm": 1500, "depth_mm": 300}],
        "footings": [{"id": "F1", "level": "FDN", "type": "FA", "count": 4}],
        "items": [
            item("M", "manual", "Cum", extra_lines=[{"description": "x", "nos": 1, "level": "FDN"}])
        ],
        "bar_groups": list(groups),
    }
    data.update(sections)
    return make_model(**data)


def bar(gid="G1", **kw):
    return {"id": gid, "level": "FDN", "member": "F1", "mark": "Main bottom", **kw}


def schedule(*groups, overrides=None, **sections):
    return takeoff(model(*groups, **sections), rules(overrides)).bbs


# ------------------------------------------------------------------------------------------
# Cutting lengths


def test_a_footing_u_bar():
    s = schedule(
        bar(dia_mm=12, shape="u_bar", segments={"a": 75, "b": 1350, "c": 75}, per_member=9)
    )
    (line,) = s.lines
    # 0.075 + 1.350 + 0.075 = 1.500; no hooks, nothing deducted (bend_deduction none)
    assert line.cutting_m == D("1.5")
    # 4 footings x 9 bars = 36 bars; 36 x 1.5 = 54.0 m
    assert (line.members, line.per_member, line.bars, line.total_m) == (4, 9, 36, D("54.0"))
    assert line.status == Status.CALCULATED
    assert line.rule_refs == ["bbs.bend_deduction"]


def test_a_stirrup_with_hooks():
    stirrup = bar(
        dia_mm=8, shape="stirrup", segments={"a": 180, "b": 550, "c": 180, "d": 550}, per_member=10
    )
    (line,) = schedule(stirrup).lines
    # Sides 0.18 + 0.55 + 0.18 + 0.55 = 1.46; two hooks of max(10 x 0.008, 0.075) = 0.08 each
    # 1.46 + 0.16 = 1.62
    assert (line.hooks_m, line.deduction_m, line.cutting_m) == (D("0.16"), D(0), D("1.62"))
    (own,) = schedule({**stirrup, "hook_d": 5}).lines
    # The sheet's 5d hooks: max(5 x 0.008 = 0.04, 0.075) = 0.075 each; 1.46 + 0.15 = 1.61
    assert own.cutting_m == D("1.61")
    assert "bbs.hook_allowance_d" not in own.rule_refs


def test_hook_minimum():
    (line,) = schedule(bar(dia_mm=6, shape="link", segments={"a": 300}, per_member=4)).lines
    # 10 x 6 mm = 60 mm < 75 mm: two hooks of 0.075; 0.300 + 0.150 = 0.450
    assert line.cutting_m == D("0.45")


def test_laps():
    (line,) = schedule(
        bar(dia_mm=16, shape="straight", segments={"a": 3300}, per_member=4, laps=1)
    ).lines
    # One lap of 50 x 0.016 = 0.8; 3.3 + 0.8 = 4.1
    assert (line.lap_m, line.cutting_m) == (D("0.8"), D("4.1"))
    (own,) = schedule(
        bar(dia_mm=16, shape="straight", segments={"a": 3300}, per_member=4, laps=2, lap_mm=750)
    ).lines
    # Two laps of the group's own 0.750: 3.3 + 1.5 = 4.8
    assert own.cutting_m == D("4.8") and "bbs.lap_length_d" not in own.rule_refs


# ------------------------------------------------------------------------------------------
# IS 2502 mode


def test_is2502_deducts_bends_inside_the_bar():
    (line,) = schedule(
        bar(dia_mm=12, shape="u_bar", segments={"a": 75, "b": 1350, "c": 75}, per_member=9),
        overrides=IS2502,
    ).lines
    # Two 90 degree bends of 2d = 2 x 0.024 = 0.048; 1.5 - 0.048 = 1.452
    assert (line.deduction_m, line.cutting_m) == (D("0.048"), D("1.452"))


def test_is2502_stirrup_hooks_net_of_their_bend():
    (line,) = schedule(
        bar(
            dia_mm=8,
            shape="stirrup",
            segments={"a": 180, "b": 550, "c": 180, "d": 550},
            per_member=10,
        ),
        overrides=IS2502,
    ).lines
    # Hooks: 2 x (max(0.08, 0.075) - 3 x 0.008) = 2 x 0.056 = 0.112
    # Corners: 3 x 90 degrees, 3 x 2 x 0.008 = 0.048
    # 1.46 + 0.112 - 0.048 = 1.524
    assert (line.hooks_m, line.deduction_m, line.cutting_m) == (D("0.112"), D("0.048"), D("1.524"))


@pytest.mark.parametrize(
    ("dia", "expected"),
    [
        # k = 4 (IS 1786, up to 25 mm): H = 13 x 12 = 156 -> nearest 5 = 155 mm per hook
        (12, D("0.155")),
        # 6 mm: 13 x 6 = 78 -> 80 mm
        (6, D("0.080")),
        # k = 6 above 25 mm: 17 x 32 = 544 -> 545 mm
        (32, D("0.545")),
    ],
)
def test_is2502_standard_hook_allowance(dia, expected):
    (line,) = schedule(
        bar(dia_mm=dia, shape="straight_hooked", segments={"a": 2000}, per_member=1),
        overrides=IS2502,
    ).lines
    assert line.hooks_m == 2 * expected
    assert line.cutting_m == D("2") + 2 * expected


def test_mild_steel_hooks():
    (line,) = schedule(
        bar(dia_mm=10, shape="straight_hooked", segments={"a": 2000}, per_member=1),
        overrides={**IS2502, "bbs.steel": "mild"},
    ).lines
    # k = 2: H = 9 x 10 = 90 mm per hook; 2.0 + 0.18 = 2.18
    assert line.cutting_m == D("2.18")


# ------------------------------------------------------------------------------------------
# Counts and rounding


@pytest.mark.parametrize(
    ("span", "rounding", "count"),
    [
        (4200, "round", 38),  # (4200 - 2 x 230) / 100 + 1 = 38.4 -> 38
        (4200, "ceil", 39),  # -> 39
        (4210, "round", 39),  # (4210 - 460) / 100 + 1 = 38.5 -> 39 (half up, like Excel ROUND)
        (4160, "ceil", 38),  # 37.0 + 1 = 38.0 exactly -> 38
    ],
)
def test_bars_at_a_spacing(span, rounding, count):
    group = bar(
        dia_mm=8, shape="straight", segments={"a": 1000}, spacing_mm=100, span_mm=span, end_mm=230
    )
    (line,) = schedule(group, overrides={"bbs.count_rounding": rounding}).lines
    assert line.per_member == count and line.bars == 4 * count
    assert "bbs.count_rounding" in line.rule_refs


@pytest.mark.parametrize(
    ("mode", "step", "value", "expected"),
    [
        ("up", 25, "1.62", "1.625"),  # IS 2502: the next greater 25 mm
        ("up", 25, "1.625", "1.625"),  # already whole
        ("nearest", 5, "1.452", "1.450"),  # IS 1200 Pt 8: the nearest 5 mm
        ("nearest", 5, "1.4525", "1.455"),  # half up
    ],
)
def test_cutting_length_rounding(mode, step, value, expected):
    assert round_step(D(value), D(step) / 1000, mode) == D(expected)


def test_cutting_lengths_rounded_when_the_rule_says():
    stirrup = bar(
        dia_mm=8, shape="stirrup", segments={"a": 180, "b": 550, "c": 180, "d": 550}, per_member=10
    )
    (line,) = schedule(stirrup, overrides={"bbs.round_at": "cutting_length"}).lines
    # 1.62 -> next greater 25 mm: 1.625
    assert line.cutting_m == D("1.625") and "bbs.cutting_step_mm" in line.rule_refs


def test_round_count():
    assert (round_count(D("2.5"), "round"), round_count(D("2.01"), "ceil")) == (3, 3)


# ------------------------------------------------------------------------------------------
# Kilograms by diameter


def test_totals_by_diameter():
    s = schedule(
        bar("G1", dia_mm=12, shape="u_bar", segments={"a": 75, "b": 1350, "c": 75}, per_member=9),
        bar("G2", dia_mm=12, shape="u_bar", segments={"a": 75, "b": 1450, "c": 75}, per_member=10),
        bar(
            "G3",
            dia_mm=8,
            shape="stirrup",
            segments={"a": 180, "b": 550, "c": 180, "d": 550},
            per_member=10,
        ),
    )
    by_dia = {t.dia_mm: t for t in s.totals}
    # 12 mm: 36 x 1.5 = 54.0 m + 40 x 1.6 = 64.0 m = 118.0 m; x 0.888 = 104.784 kg
    assert (by_dia[12].total_m, by_dia[12].unit_kg_m, by_dia[12].kg) == (
        D("118.0"),
        D("0.888"),
        D("104.784"),
    )
    assert by_dia[12].mt == D("0.104784")
    # 8 mm: 40 x 1.62 = 64.8 m; x 0.395 = 25.596 kg
    assert (by_dia[8].total_m, by_dia[8].kg) == (D("64.8"), D("25.596"))
    assert [t.dia_mm for t in s.totals] == [8, 12]


def test_kilograms_are_rounded_half_up_on_the_total():
    # 1 bar of 1.001 m, 8 mm: 1.001 x 0.395 = 0.395395 -> 0.395; 3 bars: 3.003 x 0.395
    # = 1.186185 -> 1.186 (half up at the 3rd decimal of the total, not of each line)
    s = schedule(
        bar(dia_mm=8, shape="straight", segments={"a": 1001}, per_member=1, members=3, member=None)
    )
    assert s.totals[0].kg == D("1.186")


# ------------------------------------------------------------------------------------------
# Missing information, never a silent zero


@pytest.mark.parametrize(
    ("group", "note"),
    [
        (bar(shape="straight", segments={"a": 1000}, per_member=1), "bar diameter not given"),
        (
            bar(dia_mm=12, shape="u_bar", segments={"a": 75, "b": 1350}, per_member=1),
            "segment(s) c",
        ),
        (bar(dia_mm=12, shape="straight", segments={"a": 1000}), "give per_member, or spacing_mm"),
        (
            bar(dia_mm=12, shape="straight", segments={"a": 1000}, spacing_mm=150, span_mm=2000),
            "span_mm and end_mm",
        ),
        (
            bar(
                dia_mm=12,
                shape="straight",
                segments={"a": 1000},
                spacing_mm=150,
                span_mm=400,
                end_mm=200,
            ),
            "no span for bars",
        ),
        (bar(dia_mm=12, shape="custom", per_member=1), "custom bar needs its segments"),
    ],
)
def test_missing_inputs_are_missing_info(group, note):
    (line,) = schedule(group).lines
    assert line.status == Status.MISSING_INFO and line.total_m is None
    assert any(note in n for n in line.notes)


def test_a_diameter_without_a_mass_is_not_weighed_as_nothing():
    s = takeoff(
        model(
            bar(
                dia_mm=35,
                shape="straight",
                segments={"a": 700},
                per_member=1,
                members=10,
                member=None,
            )
        )
    )
    (line,) = s.bbs.lines
    # The length is known (10 x 0.7 = 7.0 m); the weight is not.
    assert (line.status, line.total_m) == (Status.MISSING_INFO, D("7.0"))
    (total,) = s.bbs.totals
    assert (total.total_m, total.kg, total.mt, total.status) == (
        D("7.0"),
        None,
        None,
        Status.MISSING_INFO,
    )
    (issue,) = [i for i in s.issues if i.code == "BAR_DIAMETER_UNWEIGHED"]
    assert issue.severity == Severity.ERROR and "35 mm bars (7.0 m)" in issue.message


def test_a_rule_set_without_bbs_rules():
    old = rules().model_copy(update={"bbs": None})
    s = takeoff(model(bar(dia_mm=12, shape="straight", segments={"a": 1000}, per_member=1)), old)
    (line,) = s.bbs.lines
    assert line.status == Status.UNSUPPORTED and s.bbs.totals == []
    assert "BBS_RULES_MISSING" in [i.code for i in s.issues]


def test_no_bars_no_schedule():
    assert takeoff(model()).bbs is None


# ------------------------------------------------------------------------------------------
# The model


@pytest.mark.parametrize(
    ("group", "message"),
    [
        (
            bar(dia_mm=12, shape="u_bar", segments={"a": 75, "d": 10}, per_member=1),
            r"has no segment\(s\) d",
        ),
        (
            bar(dia_mm=12, shape="straight", segments={"a": 1}, bends_deg=[90], per_member=1),
            "custom shapes only",
        ),
        (
            bar(dia_mm=12, shape="straight", segments={"a": 1}, per_member=1, spacing_mm=100),
            "not both",
        ),
        (
            bar(dia_mm=12, shape="straight", segments={"a": 1}, per_member=1, member=None),
            "need 'members'",
        ),
        (
            bar(dia_mm=12, shape="straight", segments={"a": 1}, per_member=1, member="F9"),
            "unknown member 'F9'",
        ),
        (
            bar(dia_mm=12, shape="straight", segments={"a": 1}, per_member=1, colour="red"),
            "Extra inputs",
        ),
    ],
)
def test_bar_groups_are_checked(group, message):
    with pytest.raises(ValidationError, match=message):
        model(group)


def test_custom_shapes_take_their_own_bends_and_hooks():
    group = bar(
        dia_mm=10,
        shape="custom",
        segments={"a": 500, "b": 1000},
        bends_deg=[90],
        hooks_deg=[180],
        per_member=1,
    )
    (none,) = schedule(group).lines
    # Mode none: 1.5 + one hook of max(0.1, 0.075) = 1.6
    assert none.cutting_m == D("1.6")
    (is2502,) = schedule(group, overrides=IS2502).lines
    # k = 4: H = 13 x 10 = 130 mm; less one 90 degree bend 2 x 0.01: 1.5 + 0.13 - 0.02 = 1.61
    assert is2502.cutting_m == D("1.61")


def test_the_unit_for_steel():
    assert Unit("MT") == Unit.MT
