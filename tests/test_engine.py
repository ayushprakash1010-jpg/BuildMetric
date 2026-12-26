"""Engine: consolidation, ordering, totals, model checks, and the synthetic sample end to end."""

from decimal import Decimal as D

import pytest

from buildmetric.inputs import load_model
from buildmetric.model.building import BoqItem
from buildmetric.model.enums import Status
from buildmetric.rules import load_ruleset
from buildmetric.takeoff import consolidate, run_takeoff
from buildmetric.takeoff.factory import LineFactory
from tests.helpers import (
    SAMPLE,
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
    wall,
)

VITRIFIED = item("5", "flooring", finish="vitrified")
FLOOR = {"flooring": "vitrified"}


def _factory():
    flooring = BoqItem(
        code="5", description="x", unit="Sqm", calculator="flooring", finish="vitrified"
    )
    return LineFactory(flooring, 3)


def _two_identical_room_entries():
    return make_model(
        rooms=[room("R1", count=8, finishes=FLOOR), room("R2", count=4, finishes=FLOOR)],
        items=[VITRIFIED],
    )


def test_identical_room_entries_are_consolidated():
    (line,) = item_result(takeoff(_two_identical_room_entries()), "5").lines
    assert (line.nos, line.quantity) == (D(12), D("138.240"))  # 12 x 3.600 x 3.200
    assert line.sources == ["R1", "R2"]


def test_consolidation_follows_the_rule_set():
    result = takeoff(_two_identical_room_entries(), rules({"consolidate_identical_lines": False}))
    flooring = item_result(result, "5")
    # 8 x 3.600 x 3.200 = 92.160; 4 x 3.600 x 3.200 = 46.080
    assert [ln.quantity for ln in flooring.lines] == [D("92.160"), D("46.080")]
    assert flooring.total == D("138.240")


def test_consolidated_quantity_is_recomputed_not_summed():
    sill = {
        "level": "GF",
        "location": "Door (D9)",
        "description": "Door (D9)",
        "nos": 1,
        "length_mm": 1005,
        "breadth_mm": 115,
    }
    factory = _factory()
    first, second = factory.line(**sill), factory.line(**sill)
    assert first.quantity == D("0.116")  # 1 x 1.005 x 0.115 = 0.115575
    (merged,) = consolidate([first, second], 3)
    # One row "2 x 1.005 x 0.115" = 0.23115 -> 0.231, which is what Excel computes for that
    # row. Summing the two rounded lines would give 0.232.
    assert (merged.nos, merged.quantity) == (D(2), D("0.231"))


def test_deductions_are_never_merged_into_additions():
    factory = _factory()
    plus = factory.line(level="GF", location="X", description="X", nos=2, length_mm=1000)
    minus = factory.line(level="GF", location="X", description="X", nos=-1, length_mm=1000)
    assert len(consolidate([plus, minus], 3)) == 2


def test_lines_are_ordered_by_level_and_numbered():
    lines = [
        {"level": "FF", "description": "First-floor line", "nos": 1, "length_mm": 1000},
        {"level": "GF", "description": "Ground-floor line", "nos": 2, "length_mm": 1000},
    ]
    model = make_model(
        levels=[level("GF"), level("FF", "First Floor")],
        items=[item("3", "manual", extra_lines=lines)],
    )
    manual = item_result(takeoff(model), "3")
    assert [(ln.id, ln.level, ln.quantity) for ln in manual.lines] == [
        ("ML-00001", "GF", D("2.000")),  # 2 x 1.000
        ("ML-00002", "FF", D("1.000")),  # 1 x 1.000
    ]
    assert manual.level_totals == {"GF": D("2.000"), "FF": D("1.000")}
    assert manual.total == D("3.000")


def test_item_that_selects_nothing_is_reported():
    model = make_model(
        rooms=[room("R", finishes=FLOOR)],
        items=[VITRIFIED, item("5b", "flooring", finish="granite")],
    )
    result = takeoff(model)
    granite = item_result(result, "5b")
    assert (granite.lines, granite.total, granite.status) == ([], D(0), Status.NEEDS_REVIEW)
    issue = next(i for i in result.issues if i.code == "ITEM_SELECTS_NOTHING")
    assert issue.entities == ["boq:5b"]


def test_model_checks_make_omissions_visible():
    beam = {"description": "Beam sides", "nos": 1, "length_mm": 1000}
    model = make_model(
        opening_types=[
            opening_type("D2", "door", 900, 2100),
            opening_type("D9", "door", 800, 2100),
        ],
        rooms=[
            room(
                "R",
                finishes={"flooring": "vitrified", "wall_paint": "obd"},
                extra_lines={"ceiling_plaster": [beam]},
            ),
            room("S", name="Store"),
        ],
        walls=[wall("A", 5000, 230)],
        openings=[
            opening("O1", "D2", spaces=["R"]),
            opening("O2", "D2"),
            opening("O3", "D2", spaces=["R"], wall="A", wall_thickness_mm=200),
        ],
        items=[VITRIFIED, item("1", "brickwork", unit="Cum", thickness_mm=[230])],
    )
    found: dict[str, list[list[str]]] = {}
    for issue in takeoff(model).issues:
        found.setdefault(issue.code, []).append(issue.entities)
    assert found == {
        "RULESET_UNCONFIRMED": [[]],
        "TYPE_UNUSED": [["D9"]],
        "OPENING_ORPHAN": [["O2"]],  # neither spaces nor a host wall
        "OPENING_NOT_IN_WALL": [["O1"], ["O2"]],  # not deducted from brickwork
        "THICKNESS_CONFLICT": [["O3", "A"]],  # 200 given, host wall is 230
        "SILL_NOT_MEASURED": [["O2"]],  # a door with no floor on either side
        "FINISH_NOT_MEASURED": [["R"]],  # wall_paint 'obd' has no BOQ item
        "EXTRA_LINES_IGNORED": [["R"]],  # ceiling lines but no ceiling finish
        "ROOM_NOT_MEASURED": [["S"]],  # no finishes at all, e.g. a room read from a drawing
    }


def test_overlapping_items_are_reported():
    model = make_model(
        rooms=[room("R", skirting_height_mm=100, finishes={"skirting": "vitrified"})],
        items=[
            item("5a", "skirting", finish="vitrified"),
            item("5c", "skirting", unit="Rmt", finish="vitrified"),
        ],
    )
    issue = next(i for i in takeoff(model).issues if i.code == "ITEMS_OVERLAP")
    assert issue.entities == ["boq:5a", "boq:5c"]


def test_one_item_measured_by_two_calculators():
    # A tile item laid on floors and as 100 mm skirting, both in Sqm, as some BOQs word it.
    skirting_part = {"calculator": "skirting", "finish": "vitrified"}
    tiles = item("63", "flooring", finish="vitrified", also=[skirting_part])
    skirted = {"flooring": "vitrified", "skirting": "vitrified"}
    model = make_model(
        rooms=[room("R", skirting_height_mm=100, finishes=skirted)],
        items=[tiles],
    )
    result = takeoff(model)
    both = item_result(result, "63")
    assert rows(both.lines) == [
        ("Room (3600 X 3200)", D(1), D("11.520")),  # floor 3.600 x 3.200
        ("Room (3600 X 3200)", D(2), D("0.720")),  # skirting 2 x 3.600 x 0.100
        ("", D(2), D("0.640")),  # 2 x 3.200 x 0.100
    ]
    assert both.total == D("12.880")  # 11.520 + 0.720 + 0.640
    assert {ln.item_code for ln in both.lines} == {"63"}
    # The part measures the skirting finish, so nothing is reported as unmeasured.
    assert [i.code for i in result.issues] == ["RULESET_UNCONFIRMED"]

    model = make_model(
        rooms=[room("R", skirting_height_mm=100, finishes=skirted)],
        items=[tiles, item("5a", "skirting", finish="vitrified")],
    )
    issue = next(i for i in takeoff(model).issues if i.code == "ITEMS_OVERLAP")
    assert issue.entities == ["boq:63", "boq:5a"]


# --- The synthetic sample model, end to end -------------------------------------------------


@pytest.fixture(scope="module")
def sample():
    model, sha256 = load_model(SAMPLE)
    return run_takeoff(model, load_ruleset(model.ruleset), input_sha256=sha256)


# Hand calculation of examples/sample_hostel.yaml. Plaster height 3.000, brick height 2.800;
# every opening sits in a 230 mm wall. Doors D1 1.800 x 2.100, D2 0.900 x 2.100,
# D5 0.750 x 2.000; window W1 1.200 x 1.500 (0.900 to 2.400); ventilator V1 1.000 x 0.600
# (2.100 to 2.700).
SAMPLE_TOTALS = {
    # 230 brickwork, 0.230 x 2.800 = 0.644 m3 per metre:
    # GF: A 16.0 x 0.644 = 10.304 - W1 8 x 1.2 x 0.23 x 1.5 = 3.312
    #     + B 10.304 - D2 8 x 0.9 x 0.23 x 2.1 = 3.4776 -> 3.478
    #     + C 5.6 x 0.644 = 3.6064 -> 3.606 - D5 4 x 0.75 x 0.23 x 2.0 = 1.380
    #     + D 3.606 - V1 4 x 1.0 x 0.23 x 0.6 = 0.552
    #     + 1: 7.2 x 0.644 = 4.6368 -> 4.637 - D1 1.8 x 0.23 x 2.1 = 0.8694 -> 0.869
    #     + 9: 1.8 x 0.644 = 1.1592 -> 1.159 (G2 unknown) = 24.025
    # FF: 10.304 - 3.312 + 10.304 - 3.478 = 13.818
    "1": ("37.843", Status.MISSING_INFO),
    # partitions 6 x 3.2 x 2.8 = 53.760 per floor, plus WC partitions 3 x 1.8 x 2.0 = 10.800
    "2": ("118.320", Status.CALCULATED),
    # dado, WC 0 to 2.000: 8 x 1.8 x 2.0 = 28.800; 8 x 1.4 x 2.0 = 22.400; D5 (1.5 m2 > 0.2)
    # -4 x 0.75 x 2.0 = -6.000; its jambs and soffit, the corridor side not tiled:
    # 4 x (2 x 2.0 + 0.75) x 0.23 = 4.370; V1 (2.100 to 2.700) is above the dado
    "3": ("49.570", Status.CALCULATED),
    # WC 4 x 1.8 x 1.4 = 10.080; D5 sills 4 x 0.750 x 0.230 = 0.690
    "4": ("10.770", Status.CALCULATED),
    # rooms 8 x 3.6 x 3.2 = 92.160 per floor; FF D2 sills 8 x 0.9 x 0.23 = 1.656, flagged
    # because no sill_finish is given and the two sides differ
    "5": ("185.976", Status.NEEDS_REVIEW),
    # per floor 16 x 3.6 x 0.1 = 5.760; 16 x 3.2 x 0.1 = 5.120; D2 -8 x 0.9 x 0.1 = -0.720
    "5a": ("20.320", Status.CALCULATED),
    # corridor 16.0 x 1.8 = 28.800 per floor; GF sills D2 8 x 0.9 x 0.23 = 1.656 and
    # D1 1 x 1.8 x 0.23 = 0.414
    "6": ("59.670", Status.CALCULATED),
    # GF: 2 x 16.0 x 0.1 = 3.200; 2 x 1.8 x 0.1 = 0.360; D2 -0.720; D5 -0.300; D1 -0.180;
    #     G2 unknown = 2.360
    # FF: 3.200 + 0.360 - 0.720 = 2.840
    "6a": ("5.200", Status.MISSING_INFO),
    # by level in test_sample_wall_plaster_by_level
    "7": ("823.204", Status.MISSING_INFO),
    # 92.160 + 28.800 + 10.080 (GF) + 92.160 + 28.800 (FF)
    "8": ("252.000", Status.CALCULATED),
    # paint zone 0.100 to 3.000 = 2.900; one-face openings 0.5 per finished side, also where
    # the other side is not painted.
    # GF rooms 16 x 3.6 x 2.9 = 167.040; 16 x 3.2 x 2.9 = 148.480; D2 shared
    #   -4 x 0.9 x 2.0 = -7.200; W1 -0.5 x 8 = -4 x 1.2 x 1.5 = -7.200 -> 301.120
    #   (FF rooms the same)
    # GF corridor 2 x 16.0 x 2.9 = 92.800; 2 x 1.8 x 2.9 = 10.440; D2 -7.200;
    #   D5 -0.5 x 4 = -2 x 0.75 x 1.9 = -2.850 (WC unpainted); D1 -1 x 1.8 x 2.0 = -3.600;
    #   D1 jambs 1 x (2 x 2.0 + 1.8) x 0.23 = 1.334; G2 unknown -> 90.924
    # FF corridor 92.800 + 10.440 - 7.200 = 96.040
    # 301.120 + 90.924 + 301.120 + 96.040
    "9": ("789.204", Status.MISSING_INFO),
    # Doors and windows; every kind-selected item also lists G2 (not in the schedule) as
    # MISSING_INFO.
    # door shutters in 50 mm frames, (W - 2 x 50) x (H - 50): GF D1 1 x 1.700 x 2.050 = 3.485;
    #   D2 8 x 0.800 x 2.050 = 13.120; D5 4 x 0.650 x 1.950 = 5.070; FF D2 13.120
    "10": ("34.795", Status.MISSING_INFO),
    # W x H: GF W1 8 x 1.2 x 1.5 = 14.400; V1 4 x 1.0 x 0.6 = 2.400; FF W1 14.400
    "11": ("31.200", Status.MISSING_INFO),
    # door frames 2 x H + W: GF D1 1 x 6.000; D2 8 x 5.100 = 40.800; D5 4 x 4.750 = 19.000;
    #   FF D2 40.800
    "12": ("106.600", Status.MISSING_INFO),
    # leaves: GF D1 1 x 2 + D2 8 + D5 4; FF D2 8
    "13": ("22.000", Status.MISSING_INFO),
}


def test_sample_totals_match_the_hand_calculation(sample):
    got = {r.item.code: (r.total, r.status) for r in sample.items}
    assert got == {code: (D(total), status) for code, (total, status) in SAMPLE_TOTALS.items()}


def test_sample_wall_plaster_by_level(sample):
    # Plaster from the skirting top (0.100) to 3.000 = 2.900 where a room has skirting.
    # GF rooms: 16 x 3.6 x 2.9 = 167.040; 16 x 3.2 x 2.9 = 148.480; column offsets (entered)
    #   16 x 0.2 x 3.0 = 9.600; D2 shared -0.5 x 8 = -4 x 0.9 x 2.0 = -7.200;
    #   W1 one side, -0.5 x 8 = -4 x 1.2 x 1.5 = -7.200 -> 310.720
    # GF corridor: 2 x 16.0 x 2.9 = 92.800; 2 x 1.8 x 2.9 = 10.440; D2 -7.200;
    #   D5 -0.5 x 4 = -2 x 0.75 x 1.9 = -2.850 (the WC side is dado up to 2.000, so it does
    #   not deduct); D1 -1 x 1.8 x 2.0 = -3.600; D1 jambs 1 x (2 x 2.0 + 1.8) x 0.230 = 1.334
    #   -> 90.924
    # GF WC: 8 x 1.8 x 1.0 = 14.400; 8 x 1.4 x 1.0 = 11.200; V1 -0.5 x 4 = -2 x 1.0 x 0.6
    #   = -1.200 -> 24.400
    # 310.720 + 90.924 + 24.400 = 426.044
    # FF rooms: 167.040 + 148.480 - 7.200 - 7.200 = 301.120
    # FF corridor: 92.800 + 10.440 - 7.200 = 96.040; 301.120 + 96.040 = 397.160
    plaster = item_result(sample, "7")
    assert plaster.level_totals == {"GF": D("426.044"), "FF": D("397.160")}


def test_sample_issues(sample):
    # FINISH_LEFT_OUT: the WC of GF has no wall paint, its other two rooms have.
    assert sorted(i.code for i in sample.issues) == [
        "FINISH_LEFT_OUT",
        "RULESET_UNCONFIRMED",
        "TAG_NOT_IN_SCHEDULE",
    ]


def test_every_rule_a_quantity_depends_on_is_cited(sample):
    used = sample.rules_used()
    assert "wall_plaster.shared_split" in used
    assert [ref for ref in used if ref not in sample.ruleset.citations] == []


def test_sample_schedules(sample):
    by_tag = {row.tag: row for row in sample.opening_schedule}
    assert (by_tag["D2"].counts, by_tag["D2"].total) == ({"GF": 8, "FF": 8}, 16)
    assert (by_tag["G2"].in_schedule, by_tag["G2"].total) == (False, 1)
    assert [row.id for row in sample.room_schedule][:3] == ["GF-ROOM", "GF-CORR", "GF-WC"]
