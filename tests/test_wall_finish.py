"""Wall plaster, paint and dado: faces x finish zone, less openings by the rule set's bands.

Default preset bands for plaster and paint: <= 0.5 m2 no deduction; <= 3 m2 one face, i.e. 0.5
on each finished side (IS 1200 Part 12 cl. 3.8.1(b)(1) and (b)(2)), also when the other side is
not finished; > 3 m2 the whole face on each side plus jambs/soffit/sill. Plaster and paint start
above the skirting (cl. 3.12) and the dado. Dado bands: <= 0.2 m2 no deduction, larger openings
deducted on every tiled face (IS 1200 Part 11 cl. 3.9 and 4.3).
Level plaster height in these tests: 3000 mm.
"""

from decimal import Decimal as D

from buildmetric.model.enums import Status
from tests.helpers import (
    at,
    item,
    item_result,
    level,
    make_model,
    opening,
    opening_type,
    room,
    rows,
    rules,
    takeoff,
)

PLASTER = item("7", "wall_plaster", finish="cp12")
PLASTERED = {"wall_plaster": "cp12"}
SKIRTED = {"skirting": "vitrified"}
D1 = opening_type("D1", "door", 1800, 2100)  # 3.78 m2
D2 = opening_type("D2", "door", 900, 2100)  # 1.89 m2
D5 = opening_type("D5", "door", 750, 2000)  # 1.50 m2
W1 = opening_type("W1", "window", 1200, 1500, sill=900)  # 1.80 m2, 0.900 to 2.400
V1 = opening_type("V1", "ventilator", 1000, 600, sill=2100)  # 0.60 m2, 2.100 to 2.700
V2 = opening_type("V2", "ventilator", 600, 600, sill=2100)  # 0.36 m2


def _room_with_door_and_window():
    return make_model(
        opening_types=[D2, W1],
        rooms=[
            room("R", finishes=PLASTERED),
            room("C", 6000, 1800, name="Corridor", finishes={"wall_plaster": "cp15"}),
        ],
        openings=[
            opening("O-D2", "D2", spaces=["R", "C"], wall_thickness_mm=230),
            opening("O-W1", "W1", spaces=["R"], wall_thickness_mm=230),
        ],
        items=[PLASTER, item("7a", "wall_plaster", finish="cp15")],
    )


def test_room_with_shared_door_and_external_window():
    result = takeoff(_room_with_door_and_window())
    plaster = item_result(result, "7")
    assert rows(plaster.lines) == [
        ("Room (3600 X 3200)", D(2), D("21.600")),  # 2 x 3.600 x 3.000
        ("", D(2), D("19.200")),  # 2 x 3.200 x 3.000
        # 1.89 m2 door, finished on both sides: -0.5 x 0.900 x 2.100
        ("Deduction for Door (D2)", D("-0.5"), D("-0.945")),
        # 1.80 m2 window, finished on one side only: still half, -0.5 x 1.200 x 1.500
        ("Deduction for Window (W1)", D("-0.5"), D("-0.900")),
    ]
    assert plaster.total == D("38.955")  # 21.600 + 19.200 - 0.945 - 0.900
    assert "wall_plaster.shared_split" in plaster.lines[2].rule_refs
    assert "wall_plaster.single_side_factor" in plaster.lines[3].rule_refs
    # The corridor's finish is another BOQ item but still counts as the door's other side:
    # 2 x 6.000 x 3.000 = 36.000; 2 x 1.800 x 3.000 = 10.800; -0.5 x 0.900 x 2.100 = -0.945
    assert item_result(result, "7a").total == D("45.855")


def test_shared_split_comes_from_the_rule_set():
    result = takeoff(_room_with_door_and_window(), rules({"wall_plaster.shared_split": "1.0"}))
    door = item_result(result, "7").lines[2]
    assert door.quantity == D("-1.890")  # -1.0 x 0.900 x 2.100


def test_single_side_factor_comes_from_the_rule_set():
    # A contract that deducts the whole face where only one side is plastered.
    result = takeoff(_room_with_door_and_window(), rules({"wall_plaster.single_side_factor": 1}))
    window = item_result(result, "7").lines[3]
    assert (window.nos, window.quantity) == (D(-1), D("-1.800"))  # -1 x 1.200 x 1.500


def test_large_shared_opening_deducts_each_face_and_shares_jambs():
    model = make_model(
        opening_types=[D1],
        rooms=[
            room("H", 6000, 4000, name="Hall", finishes=PLASTERED),
            room("L", 3000, 2000, name="Lobby", finishes=PLASTERED),
        ],
        openings=[opening("O-D1", "D1", spaces=["H", "L"], wall_thickness_mm=230)],
        items=[PLASTER],
    )
    hall = at(item_result(takeoff(model), "7").lines, "Hall (6000 X 4000)")
    assert rows(hall) == [
        ("Hall (6000 X 4000)", D(2), D("36.000")),  # 2 x 6.000 x 3.000
        ("", D(2), D("24.000")),  # 2 x 4.000 x 3.000
        # 3.78 m2 > 3 m2: the full face is deducted on each side: -1 x 1.800 x 2.100
        ("Deduction for Door (D1)", D(-1), D("-3.780")),
        # jambs 2 x 2.100 + soffit 1.800 = 6.000 m, 0.230 deep, half per side:
        # 0.5 x 6.000 x 0.230 = 0.690
        ("Add jambs, soffit & sill for Door (D1)", D("0.5"), D("0.690")),
    ]


def test_large_window_adds_jambs_soffit_and_sill():
    w5 = opening_type("W5", "window", 2400, 1500, sill=900)  # 3.60 m2
    model = make_model(
        opening_types=[w5],
        rooms=[room("R", finishes=PLASTERED)],
        openings=[opening("O", "W5", spaces=["R"], wall_thickness_mm=230)],
        items=[PLASTER],
    )
    deduction, jambs = item_result(takeoff(model), "7").lines[-2:]
    assert (deduction.nos, deduction.quantity) == (D(-1), D("-3.600"))  # -1 x 2.400 x 1.500
    # 2 jambs x 1.500 + soffit 2.400 + sill 2.400 = 7.800 m; one side: 1 x 7.800 x 0.230
    assert (jambs.length_m, jambs.breadth_m, jambs.quantity) == (D("7.8"), D("0.23"), D("1.794"))
    assert "wall_plaster.sill_surface_kinds" in jambs.rule_refs

    # A rule set where no opening kind has a sill surface: jambs and soffit only.
    no_sill = rules({"wall_plaster.sill_surface_kinds": []})
    jambs = item_result(takeoff(model, no_sill), "7").lines[-1]
    # 2 jambs x 1.500 + soffit 2.400 = 5.400 m; 1 x 5.400 x 0.230 = 1.242
    assert (jambs.length_m, jambs.quantity) == (D("5.4"), D("1.242"))


def test_dado_zone_is_excluded_and_openings_are_cut_to_the_zone():
    model = make_model(
        opening_types=[D5, V1],
        rooms=[
            room("WC", 1800, 1400, name="WC", count=4, dado_height_mm=2000, finishes=PLASTERED),
            room("C", 6000, 1800, name="Corridor", finishes=PLASTERED),
        ],
        openings=[
            opening("O-D5", "D5", count=4, spaces=["WC", "C"], wall_thickness_mm=230),
            opening("O-V1", "V1", count=4, spaces=["WC"], wall_thickness_mm=230),
        ],
        items=[PLASTER],
    )
    lines = item_result(takeoff(model), "7").lines
    wc = at(lines, "WC (1800 X 1400)")
    assert rows(wc) == [
        # plaster zone from the dado top (2.000) to 3.000 = 1.000 high
        ("WC (1800 X 1400)", D(8), D("14.400")),  # 8 x 1.800 x 1.000
        ("", D(8), D("11.200")),  # 8 x 1.400 x 1.000
        # 0.60 m2 ventilator from 2.100 to 2.700, inside the zone, one side:
        # -0.5 x 4 = -2 x 1.000 x 0.600
        ("Deduction for Ventilator (V1)", D(-2), D("-1.200")),
    ]
    # The door (0 to 2.000) lies within the dado, so the WC has nothing to deduct, and says so.
    assert wc[0].notes == ["Not deducted: Door (D5) (outside the finish zone)"]
    assert "wall_plaster.exclude_dado_zone" in wc[0].rule_refs
    # So the corridor is the only plastered side: single_side_factor 0.5, -0.5 x 4 = -2;
    # -2 x 0.750 x 2.000 = -3.000
    corridor = at(lines, "Corridor (6000 X 1800)")
    assert rows(corridor)[-1] == ("Deduction for Door (D5)", D(-2), D("-3.000"))
    assert "wall_plaster.single_side_factor" in corridor[-1].rule_refs


def test_paint_starts_above_the_skirting():
    paint = {"wall_paint": "obd"}
    model = make_model(
        opening_types=[D2],
        rooms=[
            room("R", skirting_height_mm=100, finishes=paint),
            room("C", 6000, 1800, name="Corridor", skirting_height_mm=100, finishes=paint),
        ],
        openings=[opening("O", "D2", spaces=["R", "C"], wall_thickness_mm=230)],
        items=[item("9", "wall_paint", finish="obd")],
    )
    painted = at(item_result(takeoff(model), "9").lines, "Room (3600 X 3200)")
    assert rows(painted) == [
        # paint zone from the skirting top (0.100) to 3.000 = 2.900 high
        ("Room (3600 X 3200)", D(2), D("20.880")),  # 2 x 3.600 x 2.900
        ("", D(2), D("18.560")),  # 2 x 3.200 x 2.900
        # the door (0 to 2.100) overlaps the zone by 2.000; shared: -0.5 x 0.900 x 2.000
        ("Deduction for Door (D2)", D("-0.5"), D("-0.900")),
    ]
    assert "wall_paint.exclude_skirting_zone" in painted[0].rule_refs


def test_small_opening_is_not_deducted_and_the_sheet_says_so():
    model = make_model(
        opening_types=[V2],
        rooms=[room("R", finishes=PLASTERED)],
        openings=[opening("O", "V2", spaces=["R"], wall_thickness_mm=230)],
        items=[PLASTER],
    )
    result = item_result(takeoff(model), "7")
    assert result.total == D("40.800")  # 21.600 + 19.200; the 0.36 m2 ventilator stays in
    assert result.lines[0].notes == [
        "Not deducted: Ventilator (V2) 0.36 m2 (opening band: no deduction)"
    ]
    assert "wall_plaster.bands" in result.lines[0].rule_refs


def test_room_finish_height_overrides_the_level():
    model = make_model(
        rooms=[room("R", plaster_height_mm=3300, finishes=PLASTERED)], items=[PLASTER]
    )
    # 2 x 3.600 x 3.300 = 23.760; 2 x 3.200 x 3.300 = 21.120
    assert item_result(takeoff(model), "7").total == D("44.880")


def test_irregular_room_uses_its_wall_lengths():
    model = make_model(
        rooms=[
            room(
                "R",
                4000,
                3000,
                label="L-shaped room",
                wall_lengths_mm=[4000, 2000, 1500, 1000, 2500, 3000],
                finishes=PLASTERED,
            )
        ],
        items=[PLASTER],
    )
    result = item_result(takeoff(model), "7")
    assert [ln.nos for ln in result.lines] == [1] * 6
    # (4.000 + 2.000 + 1.500 + 1.000 + 2.500 + 3.000) x 3.000 = 14.000 x 3.000
    assert result.total == D("42.000")


def test_unknown_finish_height_is_missing_info():
    model = make_model(
        levels=[level(plaster_height_mm=None)],
        rooms=[room("R", finishes=PLASTERED)],
        items=[PLASTER],
    )
    result = item_result(takeoff(model), "7")
    (line,) = result.lines
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)
    assert result.total is None  # not known, which is not 0 (finding 8)
    assert result.status == Status.MISSING_INFO


def test_unknown_opening_type_becomes_a_missing_info_deduction():
    model = make_model(
        rooms=[room("R", finishes=PLASTERED)],
        openings=[opening("O-G7", "G7", spaces=["R"])],
        items=[PLASTER],
    )
    result = item_result(takeoff(model), "7")
    missing = result.lines[-1]
    assert (missing.description, missing.status, missing.quantity) == (
        "Deduction for opening (G7)",
        Status.MISSING_INFO,
        None,
    )
    assert result.total == D("40.800")  # the known faces still count: 21.600 + 19.200


def test_door_between_two_rooms_of_one_group():
    # Two identical rooms (one row, count 2) with a 900 x 2100 door between them.
    model = make_model(
        opening_types=[D2],
        rooms=[room("R", count=2, skirting_height_mm=100, finishes=PLASTERED | SKIRTED)],
        openings=[opening("O", "D2", spaces=["R", "R"], wall_thickness_mm=115)],
        items=[PLASTER, item("5a", "skirting", finish="vitrified")],
    )
    result = takeoff(model)
    plaster = item_result(result, "7")
    # Plaster starts above the 100 mm skirting: 3.000 - 0.100 = 2.900 high.
    assert rows(plaster.lines) == [
        ("Room (3600 X 3200)", D(4), D("41.760")),  # 2 rooms x 2 walls x 3.600 x 2.900
        ("", D(4), D("37.120")),  # 2 x 2 x 3.200 x 2.900
        # 1.89 m2 (one-face band), finished on both sides: 0.5 per side, two sides in the group;
        # the door (0 to 2.100) is in the zone from 0.100 to 2.100 = 2.000
        ("Deduction for Door (D2)", D(-1), D("-1.800")),  # -(0.5 + 0.5) x 0.900 x 2.000
    ]
    assert "wall_plaster.exclude_skirting_zone" in plaster.lines[0].rule_refs
    assert plaster.total == D("77.080")  # 41.760 + 37.120 - 1.800
    skirting = item_result(result, "5a")
    # 4 x 3.600 x 0.100 = 1.440; 4 x 3.200 x 0.100 = 1.280; the door cuts the skirting of
    # both rooms: -2 x 0.900 x 0.100 = -0.180
    assert skirting.total == D("2.540")  # 1.440 + 1.280 - 0.180


# --- Dado (wall tiles) ----------------------------------------------------------------------

DADO = item("61", "dado", finish="ceramic")
TILED = {"dado": "ceramic"}
V3 = opening_type("V3", "ventilator", 400, 400, sill=1800)  # 0.16 m2


def _wet_rooms(**toilet):
    return make_model(
        opening_types=[D5, W1, V3, V1],
        rooms=[
            room("T", 1800, 1400, name="Toilet", dado_height_mm=2100, finishes=TILED, **toilet),
            room("B", 2400, 1500, name="Bath", dado_height_mm=2100, finishes=TILED),
            room("C", 6000, 1800, name="Corridor", finishes=PLASTERED),
        ],
        openings=[
            opening("O-D5", "D5", spaces=["T", "C"], wall_thickness_mm=115),
            opening("O-D5b", "D5", spaces=["T", "B"], wall_thickness_mm=115),
            opening("O-W1", "W1", spaces=["T"], wall_thickness_mm=230),
            opening("O-V3", "V3", spaces=["T"], wall_thickness_mm=230),
            opening("O-V1", "V1", spaces=["T"], wall_thickness_mm=230),
        ],
        items=[DADO, PLASTER],
    )


def test_dado_runs_to_the_dado_height_less_openings_on_every_tiled_face():
    tiles = item_result(takeoff(_wet_rooms()), "61")
    toilet = at(tiles.lines, "Toilet (1800 X 1400)")
    assert rows(toilet) == [
        ("Toilet (1800 X 1400)", D(2), D("7.560")),  # 2 x 1.800 x 2.100
        ("", D(2), D("5.880")),  # 2 x 1.400 x 2.100
        # Both D5 doors (1.50 m2 > 0.2 m2) lose their whole face, also the one into the bath,
        # which is tiled too: -2 x 0.750 x 2.000
        ("Deduction for Door (D5)", D(-2), D("-3.000")),
        # Jambs and soffit, 2 x 2.000 + 0.750 = 4.750 m, 0.115 deep: the whole of them for the
        # door to the corridor (not tiled), half for the door shared with the tiled bath:
        # (1 + 0.5) x 4.750 x 0.115 = 0.819375
        ("Add jambs, soffit & sill for Door (D5)", D("1.5"), D("0.819")),
        # W1 from 0.900 to 2.400, in the dado up to 2.100: -1 x 1.200 x 1.200
        ("Deduction for Window (W1)", D(-1), D("-1.440")),
        # its jambs in the dado, 2 x 1.200, and its sill 1.200 (no soffit: the window's head is
        # above the dado): 1 x 3.600 x 0.230
        ("Add jambs, soffit & sill for Window (W1)", D(1), D("0.828")),
    ]
    assert toilet[0].notes == [
        "Not deducted: Ventilator (V3) 0.16 m2 (opening band: no deduction); "
        "Ventilator (V1) (outside the finish zone)"
    ]
    assert "dado.bands" in toilet[2].rule_refs
    assert "dado.sill_surface_kinds" in toilet[3].rule_refs
    bath = at(tiles.lines, "Bath (2400 X 1500)")
    # 2 x 2.400 x 2.100 = 10.080; 2 x 1.500 x 2.100 = 6.300; D5 -1 x 0.750 x 2.000 = -1.500;
    # the other half of its jambs 0.5 x 4.750 x 0.115 = 0.273125
    assert [ln.quantity for ln in bath] == [D("10.080"), D("6.300"), D("-1.500"), D("0.273")]
    # toilet 7.560 + 5.880 - 3.000 + 0.819 - 1.440 + 0.828 = 10.647;
    # bath 10.080 + 6.300 - 1.500 + 0.273 = 15.153
    assert tiles.total == D("25.800")


def test_dado_above_a_skirting_where_the_rule_set_says_so():
    tiled_from_skirting = rules({"dado.exclude_skirting_zone": True})
    tiles = item_result(takeoff(_wet_rooms(skirting_height_mm=100), tiled_from_skirting), "61")
    toilet = at(tiles.lines, "Toilet (1800 X 1400)")
    # dado from 0.100 to 2.100 = 2.000 high: 2 x 1.800 x 2.000 = 7.200
    assert toilet[0].quantity == D("7.200")
    assert "dado.exclude_skirting_zone" in toilet[0].rule_refs


def test_dado_without_a_height_is_missing_info():
    model = make_model(rooms=[room("T", finishes=TILED)], items=[DADO])
    (line,) = item_result(takeoff(model), "61").lines
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)
    assert line.notes == ["Finish height unknown: set dado_height_mm on room T."]


def test_a_rule_set_without_dado_rules_measures_no_dado():
    old = rules({"dado": None})  # a rule set stored before dado items existed
    model = make_model(rooms=[room("T", dado_height_mm=2100, finishes=TILED)], items=[DADO])
    (line,) = item_result(takeoff(model, old), "61").lines
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)
    assert "has no dado rules" in line.notes[0]
