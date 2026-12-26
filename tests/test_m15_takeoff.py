"""M15: ceiling paint, items measured the same as another, derived lines that change the unit by
a thickness, common Indian BOQ items built from them, and excavation in depth stages (lifts).

Every expected value is worked out by hand in the comment beside it."""

from decimal import Decimal as D

import openpyxl
import pytest
from pydantic import ValidationError

from buildmetric.ai.checks import calculators_by_words
from buildmetric.app.checker import Checked, _boq_words, _measured_by
from buildmetric.excel.writer import write_workbook
from buildmetric.model.enums import Severity, Status
from buildmetric.rules.ruleset import RuleSet, load_ruleset
from buildmetric.takeoff.footings import lift_group, lifts
from tests.helpers import PRESET, item, item_result, level, make_model, room, rows, rules, takeoff
from tests.workbook_check import C_B, C_L, C_QTY, excel_eval, rows_by_ref

ROOM = "Room (3600 X 3200)"
BEAM = {"id": "B1", "room": "R", "length_mm": 3600, "depth_mm": 300}


def _ceiling_model(finishes=None, beams=(BEAM,), extra_items=()):
    return make_model(
        rooms=[
            room(
                "R",
                count=2,
                finishes=finishes or {"ceiling_plaster": "cp6", "ceiling_paint": "distemper"},
            )
        ],
        beams=list(beams),
        items=[
            item("8", "ceiling_plaster", finish="cp6"),
            item("9", "ceiling_paint", finish="distemper"),
            *extra_items,
        ],
    )


# ------------------------------------------------------------------------------------------
# Ceiling paint


def test_ceiling_paint_measures_the_soffit_and_the_beam_sides_by_its_own_rule():
    result = takeoff(_ceiling_model())
    paint, plaster = item_result(result, "9"), item_result(result, "8")
    assert rows(paint.lines) == [
        (ROOM, D(2), D("23.040")),  # 2 x 3.600 x 3.200
        # 2 sides x 1 beam x 2 rooms = 4; 4 x 3.600 x 0.300
        ("Beam sides (300 below the slab)", D(4), D("4.320")),
    ]
    assert paint.total == D("27.360")  # 23.040 + 4.320
    assert paint.lines[1].rule_refs == ["ceiling_paint.measure_beam_sides"]
    assert paint.lines[1].sources == ["B1", "R"]
    # The plaster measures alike by its own rule; two calculators, so no overlap.
    assert [ln.quantity for ln in plaster.lines] == [D("23.040"), D("4.320")]
    assert plaster.lines[1].rule_refs == ["ceiling.measure_beam_sides"]
    codes = {i.code for i in result.issues}
    assert "ITEMS_OVERLAP" not in codes and "BEAM_NOT_MEASURED" not in codes


def test_a_rule_set_without_ceiling_paint_rules_leaves_the_beam_sides_missing():
    old = rules({"ceiling_paint": None})
    paint = item_result(takeoff(_ceiling_model(), old), "9")
    assert paint.lines[0].quantity == D("23.040")  # the soffit needs no rule
    beam = paint.lines[1]
    assert beam.status == Status.MISSING_INFO and beam.quantity is None
    assert "has no ceiling paint rules" in beam.notes[0]
    assert paint.total == D("23.040")  # the missing line is never a silent 0 line: it is flagged
    # The plaster still measures its beam sides by the ceiling block.
    assert item_result(takeoff(_ceiling_model(), old), "8").total == D("27.360")


def test_beam_sides_left_out_of_the_ceiling_paint_say_so():
    result = takeoff(_ceiling_model(), rules({"ceiling_paint.measure_beam_sides": False}))
    assert rows(item_result(result, "9").lines) == [(ROOM, D(2), D("23.040"))]
    [info] = [i for i in result.issues if i.code == "BEAM_SIDES_NOT_MEASURED"]
    assert info.severity == Severity.INFO
    assert "ceiling paint (ceiling_paint.measure_beam_sides is false)" in info.message


def test_a_room_painted_but_not_plastered_measures_its_beams():
    model = _ceiling_model(finishes={"ceiling_paint": "distemper"})
    result = takeoff(model)
    assert item_result(result, "9").total == D("27.360")
    assert "BEAM_NOT_MEASURED" not in {i.code for i in result.issues}
    bare = _ceiling_model(finishes={"flooring": "vitrified"})
    [warning] = [i for i in takeoff(bare).issues if i.code == "BEAM_NOT_MEASURED"]
    assert "no ceiling_plaster (or ceiling_paint) finish" in warning.message


def test_the_preset_cites_ceiling_paint_as_a_draft_to_confirm():
    preset = load_ruleset(PRESET)
    assert preset.status == "DRAFT_UNCONFIRMED"
    assert preset.ceiling_paint.measure_beam_sides is True
    cite = preset.citations["ceiling_paint.measure_beam_sides"]
    assert "DRAFT" in cite and "confirm with engineer" in cite and "IS 1200 (Part 15)" in cite
    assert preset.citation_problems() == []
    # Older rule sets lack the block: they still measure alike (same_rules leaves it out).
    data = preset.model_dump(mode="json")
    del data["ceiling_paint"]
    del data["citations"]["ceiling_paint.measure_beam_sides"]
    older = RuleSet.model_validate(data)
    assert older.ceiling_paint is None and older.citation_problems() == []
    assert preset.same_rules(older) and older.same_rules(preset)


def test_rooms_take_a_ceiling_paint_finish_and_its_words_point_to_it():
    assert _ceiling_model().rooms[0].finishes["ceiling_paint"] == "distemper"
    assert calculators_by_words("Dry distempering to ceilings, two coats", "Sqm") == [
        "ceiling_paint"
    ]
    assert calculators_by_words("White washing with lime to soffits", "Sqm") == ["ceiling_paint"]
    # Walls named: still the wall paint (as before); plaster to a ceiling: the plaster.
    assert calculators_by_words("Acrylic emulsion to walls and ceilings", "Sqm") == ["wall_paint"]
    assert calculators_by_words("6 mm cement plaster to ceiling", "Sqm") == ["ceiling_plaster"]
    assert calculators_by_words("Distempering ceilings", "Cum") == []  # the unit does not suit


# ------------------------------------------------------------------------------------------
# same_as


def _primer(**kw):
    return item("10", "same_as", description="Primer under the ceiling paint", same_as="9", **kw)


def test_an_item_measures_the_same_lines_as_another():
    result = takeoff(_ceiling_model(extra_items=[_primer()]))
    paint, primer = item_result(result, "9"), item_result(result, "10")
    # Line for line: 2 x 3.600 x 3.200 = 23.040; 4 x 3.600 x 0.300 = 4.320; total 27.360
    assert rows(primer.lines) == rows(paint.lines)
    assert primer.total == paint.total == D("27.360")
    for mine, theirs in zip(primer.lines, paint.lines, strict=True):
        assert mine.item_code == "10" and mine.id != theirs.id
        assert mine.sources == theirs.sources and mine.rule_refs == theirs.rule_refs
        assert "As item 9." in mine.notes and "As item 9." not in theirs.notes
    # One finish measured by two items, but the copy is not a second claim on the rooms.
    assert "ITEMS_OVERLAP" not in {i.code for i in result.issues}


def test_same_as_follows_a_chain_in_any_order_and_keeps_its_own_levels():
    model = make_model(
        levels=[level("GF"), level("FF", "First Floor")],
        rooms=[
            room("G", finishes={"ceiling_paint": "d"}),
            room("F", level="FF", finishes={"ceiling_paint": "d"}),
        ],
        items=[
            # Listed before the item it copies, which is listed before its own source.
            item("C", "same_as", same_as="B", levels=["FF"]),
            item("B", "same_as", same_as="A"),
            item("A", "ceiling_paint", finish="d"),
        ],
    )
    result = takeoff(model)
    # 3.600 x 3.200 = 11.520 on each level
    assert item_result(result, "A").total == D("23.040")  # 11.520 + 11.520
    assert item_result(result, "B").total == D("23.040")
    c = item_result(result, "C")
    assert [(ln.level, ln.quantity) for ln in c.lines] == [("FF", D("11.520"))]
    assert c.lines[0].notes == ["As item A.", "As item B."]  # B's own note came with its line
    assert item_result(result, "B").lines[0].notes == ["As item A."]


def test_same_as_rounds_at_its_own_places():
    # 1 x 3.333 x 3.333 = 11.108889: 11.109 to 3 places, unrounded with round_at item_total
    model = make_model(
        rooms=[room("R", 3333, 3333, finishes={"ceiling_paint": "d"})],
        items=[item("A", "ceiling_paint", finish="d"), item("B", "same_as", same_as="A")],
    )
    assert item_result(takeoff(model), "B").lines[0].quantity == D("11.109")
    whole = item_result(takeoff(model, rules({"rounding.round_at": "item_total"})), "B")
    assert whole.lines[0].quantity == D("11.108889")
    assert whole.total == D("11.109")


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ([item("B", "same_as", same_as="Z")], "same_as names unknown item 'Z'"),
        ([item("B", "same_as", same_as="B")], "same_as names the item itself"),
        (
            [item("B", "same_as", unit="Rmt", same_as="A")],
            "same_as item A is in Sqm, not Rmt",
        ),
        (
            [
                item("B", "same_as", same_as="C"),
                item(
                    "C",
                    "derived",
                    derived=[{"description": "x", "level": "GF", "from_item": "B"}],
                ),
            ],
            "in a circle: B -> C -> B",
        ),
        ([item("B", "same_as")], "a same_as item needs 'same_as'"),
        (
            [item("B", "flooring", finish="d", same_as="A")],
            "'same_as' applies to calculator same_as only",
        ),
        (
            [item("B", "same_as", same_as="A", also=[{"calculator": "flooring", "finish": "d"}])],
            "it has no 'also' parts",
        ),
        (
            [item("B", "flooring", finish="d", also=[{"calculator": "same_as"}])],
            "a part cannot be manual, derived, same_as or not_measured",
        ),
        (
            [
                item("S", "reinforcement", unit="MT"),
                item("B", "same_as", unit="MT", same_as="S"),
            ],
            "weighs reinforcement, which is billed once",
        ),
    ],
)
def test_same_as_is_checked(items, message):
    with pytest.raises(ValidationError, match=message):
        make_model(
            rooms=[room("R", finishes={"ceiling_paint": "d"})],
            items=[item("A", "ceiling_paint", finish="d"), *items],
        )


def test_the_check_reads_a_same_as_item_by_the_calculator_it_copies():
    model = {
        "boq_items": [
            item("A", "ceiling_paint", finish="d"),
            item("B", "same_as", description="Priming coat to ceilings", same_as="A"),
            item("C", "same_as", description="Putty to ceilings", same_as="B"),
        ]
    }
    by_code = {i["code"]: i for i in model["boq_items"]}
    assert _measured_by(by_code["C"], by_code) == {"same_as", "ceiling_paint"}
    out = Checked()
    _boq_words(out, model)
    assert not [f for f in out.findings if f.code == "ITEM_WORDS_POINT_ELSEWHERE"]
    # A same_as item copying something else its words do not name is still pointed out.
    model["boq_items"].append(
        item("D", "flooring", unit="Sqm", finish="v", description="Vitrified tile flooring")
    )
    model["boq_items"].append(
        item("E", "same_as", description="Distempering ceilings", same_as="D")
    )
    out = Checked()
    _boq_words(out, model)
    [finding] = [f for f in out.findings if f.code == "ITEM_WORDS_POINT_ELSEWHERE"]
    assert finding.items == ["E"] and finding.fixes == []  # never switched by code


# ------------------------------------------------------------------------------------------
# Derived lines that change the unit by a thickness, and the common items made from them


def _floor_model(*items):
    return make_model(
        rooms=[room("R", count=2, finishes={"flooring": "vitrified"})],
        items=[item("1", "flooring", finish="vitrified"), *items],
    )


def _derived(code, unit, source, thickness=None, **kw):
    line = {"description": kw.pop("text", "As the flooring"), "level": "GF", "from_item": source}
    if thickness is not None:
        line["thickness_mm"] = thickness
    line.update(kw)
    return item(code, "derived", unit=unit, derived=[line])


def test_a_sub_base_under_the_floors_from_the_flooring_area_and_its_thickness():
    result = takeoff(_floor_model(_derived("2", "Cum", "1", 75, text="PCC 1:4:8 under floors")))
    assert item_result(result, "1").total == D("23.040")  # 2 x 3.600 x 3.200
    [line] = item_result(result, "2").lines
    # 1 x 23.040 (m2, the flooring's total) x 0.075 (m) = 1.728 m3
    assert (line.nos, line.length_m, line.breadth_m, line.quantity) == (
        D(1),
        D("23.040"),
        D("0.075"),
        D("1.728"),
    )
    assert line.derived_from.item == "1" and line.status == Status.CALCULATED


def test_common_items_built_from_derived_lines():
    model = make_model(
        rooms=[room("R", count=2, finishes={"flooring": "vitrified"})],
        items=[
            item("1", "flooring", finish="vitrified"),
            # Walls' length typed once (Rmt), as a manual item: 24.000 m
            item(
                "W",
                "manual",
                unit="Rmt",
                extra_lines=[
                    {"description": "Walls at plinth", "level": "GF", "nos": 1, "length_mm": 24000}
                ],
            ),
            # Anti-termite treatment on the plinth area: the floor area, same unit, no thickness
            _derived("AT", "Sqm", "1", text="Anti-termite treatment"),
            # Sand filling under floors, 230 mm: 23.040 x 0.230 = 5.2992 -> 5.299
            _derived("F", "Cum", "1", 230, text="Sand filling under floors"),
            # Damp-proof course 40 mm thick over 230 mm walls: Rmt -> Sqm, 24.000 x 0.230 = 5.520
            _derived("DPC", "Sqm", "W", 230, text="DPC on the walls"),
        ],
    )
    result = takeoff(model)
    assert item_result(result, "AT").total == D("23.040")
    assert item_result(result, "AT").lines[0].breadth_m is None
    assert item_result(result, "F").total == D("5.299")
    dpc = item_result(result, "DPC").lines[0]
    assert (dpc.length_m, dpc.breadth_m, dpc.quantity) == (D("24.000"), D("0.230"), D("5.520"))


@pytest.mark.parametrize(
    ("unit", "thickness", "message"),
    [
        # A thickness on a line whose unit does not change
        ("Sqm", 75, "thickness_mm, which turns only Sqm into Cum or Rmt into Sqm; item 1 is in "
         "Sqm and this item in Sqm"),
        # A unit change with no thickness: the hint names it
        ("Cum", None, r"is from item 1 in Sqm, not Cum \(give its thickness_mm"),
        # Any other unit change is refused, with or without a thickness
        ("Nos", 75, "item 1 is in Sqm and this item in Nos"),
        ("Rmt", 75, "item 1 is in Sqm and this item in Rmt"),
    ],
)  # fmt: skip
def test_unit_changes_are_only_area_to_volume_and_length_to_area(unit, thickness, message):
    with pytest.raises(ValidationError, match=message):
        _floor_model(_derived("2", unit, "1", thickness))


def test_a_volume_never_becomes_an_area_by_a_thickness():
    with pytest.raises(ValidationError, match="item C is in Cum and this item in Sqm"):
        make_model(
            items=[
                item(
                    "C",
                    "manual",
                    unit="Cum",
                    extra_lines=[
                        {
                            "description": "x",
                            "level": "GF",
                            "nos": 1,
                            "length_mm": 1000,
                            "breadth_mm": 1000,
                            "height_mm": 1000,
                        }
                    ],
                ),
                _derived("S", "Sqm", "C", 100),
            ]
        )


def test_the_workbook_writes_the_thickness_as_b_and_recalculates(tmp_path):
    model = _floor_model(
        _derived("2", "Cum", "1", 75, text="PCC 1:4:8 under floors"),
        item("3", "same_as", unit="Cum", same_as="2"),
    )
    result = takeoff(model)
    path = tmp_path / "m15.xlsx"
    write_workbook(result, path)
    ws = openpyxl.load_workbook(path, data_only=True)["Measurement"]
    wf = openpyxl.load_workbook(path)["Measurement"]
    at = rows_by_ref(ws)
    total_row = at[item_result(result, "1").lines[0].id] + 1  # the flooring's one line, then total
    for code in ("2", "3"):
        [line] = item_result(result, code).lines
        r = at[line.id]
        # L links to the flooring's total, B is the thickness, the quantity is PRODUCT(D:G)
        assert wf.cell(r, C_L).value == f"=Measurement!$H${total_row}"
        assert ws.cell(r, C_L).value == 23.04 and ws.cell(r, C_B).value == 0.075
        assert D(f"{excel_eval(wf.cell(r, C_QTY).value, ws, r):.15g}") == D("1.728")
        assert D(str(ws.cell(r, C_QTY).value)) == line.quantity == D("1.728")


# ------------------------------------------------------------------------------------------
# Excavation in depth stages (lifts)

LIFT_NOTE = "CPWD extra for every additional lift of 1.5 m - confirm clause with engineer"


def _lifted(stage=1500, **more):
    data = load_ruleset(PRESET).model_dump(mode="json")
    data["excavation"]["lift_stage_mm"] = stage
    data["citations"]["excavation.lift_stage_mm"] = LIFT_NOTE
    for key, value in more.items():
        data["rounding"][key] = value
    return RuleSet.model_validate(data)


def _footing_model(depth, *extra_items):
    return make_model(
        levels=[level("FDN", "Foundation")],
        footing_types=[
            {
                "tag": "FZ",
                "length_mm": 1500,
                "breadth_mm": 1500,
                "depth_mm": 300,
                "pcc_thickness_mm": 100,
                "pcc_projection_mm": 100,
            }
        ],
        footings=[{"id": "F1", "level": "FDN", "type": "FZ", "excavation_depth_mm": depth}],
        items=[item("E", "excavation", "Cum"), *extra_items],
    )


def test_lifts_split_the_depth_exactly():
    assert lifts(3400, 1500) == [(0, 1500), (1500, 1500), (3000, 400)]
    assert lifts(3000, 1500) == [(0, 1500), (1500, 1500)]  # no lift of 0 below
    assert lifts(1200, 1500) == [(0, 1200)]
    assert lifts(1200, None) == [(0, 1200)]
    assert sum(h for _, h in lifts(3400, 1500)) == 3400


def test_excavation_by_lifts():
    result = takeoff(_footing_model(3400), _lifted())
    e = item_result(result, "E")
    # Plan 1500 + 2 x (100 bed + 300 working space) = 2300 each way: 2.3 x 2.3 = 5.29 m2
    assert rows(e.lines) == [
        ("Footing (FZ), lift 1 (0 to 1.5 m)", D(1), D("7.935")),  # 5.29 x 1.5
        ("Footing (FZ), lift 2 (1.5 to 3 m)", D(1), D("7.935")),  # 5.29 x 1.5
        ("Footing (FZ), lift 3 (3 to 3.4 m)", D(1), D("2.116")),  # 5.29 x 0.4
    ]
    # 7.935 + 7.935 + 2.116 = 17.986 = 5.29 x 3.4, the whole depth's volume
    assert e.total == D("17.986")
    assert [ln.group for ln in e.lines] == [lift_group(1), lift_group(2), lift_group(3)]
    assert lift_group(2) == "Footings, lift 2"
    assert all("excavation.lift_stage_mm" in ln.rule_refs for ln in e.lines)
    assert e.group_totals == {
        "Footings, lift 1": D("7.935"),
        "Footings, lift 2": D("7.935"),
        "Footings, lift 3": D("2.116"),
    }


def test_without_lifts_the_excavation_is_one_line_as_before():
    e = item_result(takeoff(_footing_model(3400)), "E")
    assert rows(e.lines) == [("Footing (FZ)", D(1), D("17.986"))]  # 5.29 x 3.4
    assert e.lines[0].group == "Footings"
    assert "excavation.lift_stage_mm" not in e.lines[0].rule_refs
    assert load_ruleset(PRESET).excavation.lift_stage_mm is None


def test_an_extra_for_lift_item_derives_from_the_lifts_below_the_first():
    extra = item(
        "EX",
        "derived",
        "Cum",
        derived=[
            # One extra lift for the second stage, two for the third
            {"description": "L2", "level": "FDN", "from_item": "E", "from_group": lift_group(2)},
            {
                "description": "Lift 3",
                "level": "FDN",
                "from_item": "E",
                "from_group": lift_group(3),
                "factor": 2,
            },
        ],
    )
    result = takeoff(_footing_model(3400, extra), _lifted())
    # 1 x 7.935 + 2 x 2.116 = 7.935 + 4.232 = 12.167
    assert item_result(result, "EX").total == D("12.167")


def test_lift_volumes_add_up_to_the_whole_unrounded():
    # 1 x 2.3 x 2.3 x 1.501 = 7.94029 by lifts of 1.5 m: 7.935 + 0.00529, unrounded at item_total
    lifted = item_result(takeoff(_footing_model(1501), _lifted(round_at="item_total")), "E")
    once = rules({"rounding.round_at": "item_total"})
    whole = item_result(takeoff(_footing_model(1501), once), "E")
    assert [ln.quantity for ln in lifted.lines] == [D("7.935"), D("0.00529")]
    assert lifted.total == whole.total == D("7.940")  # 7.94029 to 3 places


def test_the_lift_rule_must_be_cited_and_is_a_different_rule():
    data = _lifted().model_dump(mode="json")
    del data["citations"]["excavation.lift_stage_mm"]
    uncited = RuleSet.model_validate(data)
    assert uncited.citation_problems() == ["excavation.lift_stage_mm: no citation"]
    assert _lifted().citation_problems() == []
    assert not _lifted().same_rules(load_ruleset(PRESET))  # blocks measured otherwise differ
    with pytest.raises(ValidationError):
        _lifted(stage=0)


def test_the_lift_lines_recalculate_in_the_workbook(tmp_path):
    result = takeoff(_footing_model(3400), _lifted())
    path = tmp_path / "lifts.xlsx"
    write_workbook(result, path)
    ws = openpyxl.load_workbook(path, data_only=True)["Measurement"]
    wf = openpyxl.load_workbook(path)["Measurement"]
    at = rows_by_ref(ws)
    for line in item_result(result, "E").lines:
        r = at[line.id]
        assert D(f"{excel_eval(wf.cell(r, C_QTY).value, ws, r):.15g}") == line.quantity
