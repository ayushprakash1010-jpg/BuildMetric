"""M6a-1: the bar bending schedule - cutting lengths, counts, rounding and kilograms.

Synthetic bars only; every expected value is worked out by hand in the comment beside it.
"""

from decimal import Decimal as D
from pathlib import Path

import pytest
from pydantic import ValidationError

from buildmetric.inputs import load_model
from buildmetric.model.enums import Severity, Status, Unit
from buildmetric.rules import RuleSet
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


def test_a_review_note_makes_the_bars_need_review():
    plain = bar(dia_mm=12, shape="straight", segments={"a": 1400}, per_member=9)
    checked = schedule(plain)
    drafted = schedule({**plain, "review_note": "From the footing schedule: check."})
    (a,), (b,) = checked.lines, drafted.lines
    # Measured alike: 1.4 m a bar; 4 footings x 9 = 36 bars; 36 x 1.4 = 50.4 m
    assert (a.cutting_m, a.total_m) == (b.cutting_m, b.total_m) == (D("1.4"), D("50.4"))
    assert (a.status, b.status) == (Status.CALCULATED, Status.NEEDS_REVIEW)
    assert "From the footing schedule: check." in b.notes
    # The diameter's total carries the doubt (50.4 m x 0.888 kg/m = 44.7552 -> 44.755 kg).
    (total,) = drafted.totals
    assert (total.kg, total.status) == (D("44.755"), Status.NEEDS_REVIEW)


def test_laps_not_known_are_missing_info():
    s = takeoff(
        model(bar(dia_mm=12, shape="straight", segments={"a": 1400}, per_member=9, laps=None))
    )
    (line,) = s.bbs.lines
    assert (line.status, line.laps, line.cutting_m, line.total_m) == (
        Status.MISSING_INFO,
        None,
        None,
        None,
    )
    assert "Bar group G1: laps not given (enter 0 if the bars are not lapped)." in line.notes
    # The stock-length check passes over a bar not measured (no error from it).
    assert not any(i.code == "BAR_EXCEEDS_STOCK_LENGTH" for i in s.issues)


def test_bearing_not_known_for_bars_along_the_member():
    along = bar(
        dia_mm=12,
        shape="straight",
        from_member={"along": "length", "bearing_mm": None},
        spacing_mm=150,
    )
    (line,) = schedule(along).lines
    assert (line.status, line.cutting_m, line.per_member) == (Status.MISSING_INFO, None, None)
    assert line.notes == [
        "Bar group G1: how far the bars run beyond the footing at each end "
        "(from_member.bearing_mm: bearing, anchorage or lap into the next member) is not given; "
        "enter 0 if they stop at the cover."
    ]
    # With 0 entered: 1500 - 2 x 50 = 1.4 m; round((1500 - 100) / 150 + 1) = round(10.33) = 10
    (done,) = schedule({**along, "from_member": {"along": "length", "bearing_mm": 0}}).lines
    assert (done.status, done.cutting_m, done.per_member) == (Status.CALCULATED, D("1.4"), 10)


def test_ties_need_no_bearing():
    ties = bar(
        "CS",
        member="C1",
        level="GF",
        mark="CA ties",
        dia_mm=8,
        shape="stirrup",
        from_member={"bearing_mm": None},
        spacing_mm=150,
    )
    (line,) = schedule(
        ties,
        levels=[level("FDN", "Foundation"), level("GF", "Ground Floor", storey_height_mm=3200)],
        column_types=[{"tag": "CA", "width_mm": 300, "depth_mm": 450}],
        columns=[{"id": "C1", "level": "GF", "type": "CA", "count": 2}],
    ).lines
    # As in the column test: 220 + 370 + 220 + 370 = 1.18 + 0.16 hooks = 1.34 m; 22 a column
    assert (line.status, line.cutting_m, line.per_member) == (Status.CALCULATED, D("1.34"), 22)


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


# ------------------------------------------------------------------------------------------
# M6a-2: parametric bar groups from member sizes, and BBS checks


def test_from_member_footing_mats_and_chairs():
    s = schedule(
        bar(
            "FX",
            dia_mm=12,
            shape="u_bar",
            from_member={"along": "length"},
            spacing_mm=150,
            layer="bottom",
        ),
        bar(
            "CH",
            dia_mm=12,
            shape="chair",
            from_member={"foot_mm": 300, "top_mm": 400},
            per_member=4,
        ),
        bar(
            "OV",
            dia_mm=12,
            shape="u_bar",
            from_member={"along": "breadth", "cover_mm": 60},
            per_member=5,
        ),
    )
    by_id = {ln.group: ln for ln in s.lines}
    # FA 1500 x 1500 x 300, footing cover 50: leg 300 - 100 = 200, main 1500 - 100 = 1400 -> 1.8
    # Span across B = 1500, end = 50: round((1500 - 100) / 150 + 1) = round(10.333) = 10/footing
    fx = by_id["FX"]
    assert (fx.cutting_m, fx.per_member, fx.bars, fx.total_m) == (D("1.8"), 10, 40, D("72.0"))
    assert "bbs.cover_mm" in fx.rule_refs and "bbs.count_rounding" in fx.rule_refs
    # Chair: 0.3 + 0.2 + 0.4 + 0.2 + 0.3 = 1.4; 4 footings x 4 = 16 -> 22.4 m
    assert (by_id["CH"].cutting_m, by_id["CH"].total_m) == (D("1.4"), D("22.4"))
    # Explicit cover 60 mm: leg 180, main 1380 -> 1.74; cover rule ref not used
    assert by_id["OV"].cutting_m == D("1.74")
    assert "bbs.cover_mm" not in by_id["OV"].rule_refs


def test_from_member_columns_rectangular_and_circular():
    s = schedule(
        bar(
            "CM",
            member="C1",
            level="GF",
            mark="CA starter",
            dia_mm=20,
            shape="l_bar",
            from_member={"leg_mm": 300},
            per_member=6,
        ),
        bar(
            "CS",
            member="C1",
            level="GF",
            mark="CA stirrup",
            dia_mm=8,
            shape="stirrup",
            from_member={},
            spacing_mm=150,
        ),
        bar(
            "CL",
            member="C1",
            level="GF",
            mark="CA link",
            dia_mm=8,
            shape="link",
            from_member={"along": "depth"},
            spacing_mm=150,
        ),
        bar(
            "CR",
            member="C2",
            level="GF",
            mark="CR ring",
            dia_mm=8,
            shape="ring",
            from_member={},
            spacing_mm=150,
        ),
        levels=[level("FDN", "Foundation"), level("GF", "Ground Floor", storey_height_mm=3200)],
        column_types=[
            {"tag": "CA", "width_mm": 300, "depth_mm": 450},
            {"tag": "CR", "diameter_mm": 450},
        ],
        columns=[
            {"id": "C1", "level": "GF", "type": "CA", "count": 2},
            {"id": "C2", "level": "GF", "type": "CR", "count": 2},
        ],
    )
    by_id = {ln.group: ln for ln in s.lines}
    # Starter: 0.300 + 3.200 = 3.500 m
    assert by_id["CM"].cutting_m == D("3.5")
    # CA stirrup (cover 40): 220 + 370 + 220 + 370 = 1.18 + two 10d hooks (0.16) = 1.340 m
    # Count: round((3200 - 80) / 150 + 1) = round(21.8) = 22/column
    assert (by_id["CS"].cutting_m, by_id["CS"].per_member, by_id["CS"].bars) == (D("1.34"), 22, 44)
    # CA link along depth: 450 - 80 = 0.370 + 0.160 = 0.530 m
    assert by_id["CL"].cutting_m == D("0.53")
    # CR ring: core 450 - 80 = 370; round(370 * pi) = 1162 mm = 1.162 + 0.160 = 1.322 m
    assert (by_id["CR"].cutting_m, by_id["CR"].per_member) == (D("1.322"), 22)


def test_from_member_beams_and_slabs():
    s = schedule(
        bar(
            "BM",
            member="B1",
            mark="Beam main",
            dia_mm=16,
            shape="u_bar",
            from_member={"bearing_mm": 230, "leg_mm": 300},
            per_member=4,
        ),
        bar(
            "BS",
            member="B1",
            mark="Beam stirrup",
            dia_mm=8,
            shape="stirrup",
            from_member={},
            spacing_mm=150,
        ),
        bar(
            "SM",
            member="S1",
            mark="Slab main",
            dia_mm=10,
            shape="straight",
            from_member={"along": "breadth", "bearing_mm": 150},
            spacing_mm=150,
            layer="bottom",
        ),
        frame_beams=[
            {
                "id": "B1",
                "level": "FDN",
                "description": "Beam 1",
                "length_mm": 4200,
                "width_mm": 230,
                "depth_mm": 450,
                "count": 2,
                "on_ground": True,
            }
        ],
        slabs=[
            {
                "id": "S1",
                "level": "FDN",
                "description": "Slab 1",
                "length_mm": 4200,
                "breadth_mm": 3600,
                "thickness_mm": 125,
                "count": 1,
            }
        ],
    )
    by_id = {ln.group: ln for ln in s.lines}
    # Beam main (cover 25): 0.3 + (4.2 + 0.46 - 0.05) + 0.3 = 5.210 m
    assert by_id["BM"].cutting_m == D("5.21")
    # Beam stirrup: 180 + 400 + 180 + 400 = 1.16 + 0.16 = 1.320 m; round((4200 - 50)/150 + 1) = 29
    assert (by_id["BS"].cutting_m, by_id["BS"].per_member) == (D("1.32"), 29)
    # Slab main along breadth (cover 20): 3600 + 300 - 40 = 3.860 m; round((4200-40)/150+1) = 29
    assert (by_id["SM"].cutting_m, by_id["SM"].per_member) == (D("3.86"), 29)


@pytest.mark.parametrize(
    ("group", "extra", "note"),
    [
        (
            bar(
                member="B1", mark="Ties", dia_mm=8, shape="stirrup", from_member={}, spacing_mm=150
            ),
            {"frame_beams": [{"id": "B1", "level": "FDN", "description": "B1", "length_mm": 3000}]},
            "Beam size unknown",
        ),
        (
            bar(
                member="C1", mark="Vert", dia_mm=16, shape="straight", from_member={}, per_member=4
            ),
            {
                "column_types": [{"tag": "CA", "width_mm": 300, "depth_mm": 400}],
                "columns": [{"id": "C1", "level": "FDN", "type": "CA"}],
            },
            "Column height unknown",
        ),
        (
            bar(
                member="C2", mark="Stirrup", dia_mm=8, shape="stirrup", from_member={}, per_member=8
            ),
            {
                "column_types": [{"tag": "CR", "diameter_mm": 400}],
                "columns": [{"id": "C2", "level": "FDN", "type": "CR"}],
            },
            "is circular",
        ),
        (
            bar(
                member="S1",
                mark="Slab U",
                dia_mm=8,
                shape="u_bar",
                from_member={"along": "length"},
                per_member=5,
            ),
            {
                "slabs": [
                    {
                        "id": "S1",
                        "level": "FDN",
                        "description": "S1",
                        "length_mm": 3000,
                        "breadth_mm": 2500,
                    }
                ]
            },
            "slab thickness is unknown",
        ),
        (
            bar(
                member="F1",
                mark="Excess cover",
                dia_mm=12,
                shape="u_bar",
                from_member={"along": "length", "cover_mm": 200},
                per_member=4,
            ),
            {},
            "no positive length",
        ),
        (
            bar(
                member="ST1",
                mark="Stair",
                dia_mm=12,
                shape="straight",
                from_member={"along": "length"},
                per_member=4,
            ),
            {
                "staircases": [
                    {
                        "id": "ST1",
                        "level": "FDN",
                        "description": "Stair",
                        "waist_mm": 150,
                        "flights": [],
                        "landings": [],
                    }
                ]
            },
            "not supported for staircase",
        ),
    ],
)
def test_from_member_missing_info_paths(group, extra, note):
    (line,) = schedule(group, **extra).lines
    assert line.status == Status.MISSING_INFO and line.total_m is None
    assert any(note in n for n in line.notes)


def test_from_member_model_and_cover_validation():
    with pytest.raises(ValidationError, match="not both"):
        model(
            bar(
                dia_mm=12,
                shape="straight",
                segments={"a": 500},
                from_member={"along": "length"},
                per_member=1,
            )
        )
    with pytest.raises(ValidationError, match="requires a member"):
        model(
            bar(
                dia_mm=12,
                shape="straight",
                member=None,
                members=1,
                from_member={"along": "length"},
                per_member=1,
            )
        )
    data = rules().model_dump(mode="json")
    data["bbs"]["cover_mm"]["beam"] = -5
    with pytest.raises(ValidationError, match="cannot be negative"):
        RuleSet.model_validate(data)


def test_stock_length_and_chair_checks():
    too_long = takeoff(
        model(
            bar("L0", dia_mm=16, shape="straight", segments={"a": 13000}, per_member=2),
            bar("L1", dia_mm=16, shape="straight", segments={"a": 26000}, per_member=2, laps=1),
            bar("OK", dia_mm=16, shape="straight", segments={"a": 22000}, per_member=2, laps=1),
            bar(
                "BM",
                dia_mm=12,
                shape="straight",
                segments={"a": 1400},
                per_member=5,
                layer="bottom",
            ),
            bar("TM", dia_mm=10, shape="straight", segments={"a": 1400}, per_member=5, layer="top"),
        ),
        rules(),
    )
    codes = [(i.code, i.severity, tuple(i.entities)) for i in too_long.issues]
    assert ("BAR_EXCEEDS_STOCK_LENGTH", Severity.WARNING, ("L0", "F1")) in codes
    assert ("BAR_EXCEEDS_STOCK_LENGTH", Severity.WARNING, ("L1", "F1")) in codes
    assert all(e != ("OK", "F1") for _, _, e in codes)
    assert ("MAT_NO_CHAIRS", Severity.WARNING, ("F1",)) in codes

    # Adding a chair clears MAT_NO_CHAIRS.
    with_chair = takeoff(
        model(
            bar(
                "BM",
                dia_mm=12,
                shape="straight",
                segments={"a": 1400},
                per_member=5,
                layer="bottom",
            ),
            bar("TM", dia_mm=10, shape="straight", segments={"a": 1400}, per_member=5, layer="top"),
            bar(
                "CH",
                dia_mm=12,
                shape="chair",
                segments={"a": 300, "b": 200, "c": 400, "d": 200, "e": 300},
                per_member=2,
            ),
        ),
        rules(),
    )
    assert "MAT_NO_CHAIRS" not in [i.code for i in with_chair.issues]


def test_steel_ratio_band_checks():
    # Single FA footing: 1.5 x 1.5 x 0.3 = 0.675 m3 (slope not on FB: use 1 block 1.5x1.5x0.3)
    # 10 bars x 1.4 m x 0.395 (8mm) = 5.53 kg -> 5.53 / 0.675 = 8.2 kg/m3 < 40 (low)
    low = takeoff(
        model(
            footings=[{"id": "F1", "level": "FDN", "type": "FA", "count": 1}],
            bar_groups=[
                bar("B1", dia_mm=8, shape="straight", segments={"a": 1400}, per_member=10),
            ],
        ),
        rules(),
    )
    (info,) = [i for i in low.issues if i.code == "STEEL_RATIO_OUT_OF_BAND"]
    assert info.severity == Severity.INFO and "8.2 kg/m3" in info.message

    # In band: 40 bars x 1.5 m x 0.888 (12mm) = 53.28 kg -> 53.28 / 0.675 = 78.9 kg/m3 (in 40..120)
    ok = takeoff(
        model(
            footings=[{"id": "F1", "level": "FDN", "type": "FA", "count": 1}],
            bar_groups=[
                bar("B1", dia_mm=12, shape="straight", segments={"a": 1500}, per_member=40),
            ],
        ),
        rules(),
    )
    assert "STEEL_RATIO_OUT_OF_BAND" not in [i.code for i in ok.issues]

    # Missing beam concrete rule does not fail ratio checks.
    no_conc = rules().model_copy(update={"concrete": None})
    skipped = takeoff(
        model(
            frame_beams=[
                {
                    "id": "B1",
                    "level": "FDN",
                    "description": "B1",
                    "length_mm": 3000,
                    "width_mm": 230,
                    "depth_mm": 400,
                }
            ],
            bar_groups=[
                bar(
                    "BM",
                    member="B1",
                    dia_mm=16,
                    shape="straight",
                    segments={"a": 3000},
                    per_member=4,
                ),
            ],
        ),
        no_conc,
    )
    assert "STEEL_RATIO_OUT_OF_BAND" not in [i.code for i in skipped.issues]


def test_sample_frame_bbs():
    frame_path = Path(__file__).resolve().parents[1] / "examples" / "sample_frame.yaml"
    m, _ = load_model(frame_path)
    res = takeoff(m)
    assert [i.code for i in res.issues] == ["RULESET_UNCONFIRMED"]
    assert res.bbs is not None
    assert [(t.dia_mm, t.total_m, t.kg, t.mt) for t in res.bbs.totals] == [
        (8, D("815.880"), D("322.273"), D("0.322273")),
        (10, D("299.28"), D("184.656"), D("0.184656")),
        (12, D("301.60"), D("267.821"), D("0.267821")),
        (16, D("326.00"), D("515.080"), D("0.51508")),
        (20, D("205.20"), D("506.844"), D("0.506844")),
    ]
