"""Benchmark: reading reference quantities from an abstract or a measurement sheet."""

import io
from decimal import Decimal as D

import openpyxl
import pytest

from buildmetric.benchmark import ReferenceRow, compare, read_reference
from tests.helpers import item, level, make_model, room, takeoff


def _workbook(sheets: dict[str, list[list[object]]]) -> bytes:
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


ABSTRACT = [
    ["Item No.", "Description", "Unit", "Quantity", "Rate", "Amount"],
    ["Flooring", None, None, None, None, None],  # sub-head
    ["5.1", "Vitrified tile flooring", "Sqm", 120.5, 900, 108450],
    ["5.2", "Kota stone flooring", "Sqm", None, 700, None],  # not executed
    [None, "Total", None, None, None, 108450],
]

# Laid out like a measurement book: the item row, its lines, then "Total Qty." written in the
# Nos column with no description; sometimes a last row converts the total to the BOQ unit.
MEASUREMENT = [
    ["SL. No.", "BOQ. No.", "Description of work", "Nos", "Length", "Width", "Quantity", "Unit"],
    [1, "1", "Earthwork in excavation", None, None, None, None, None],
    [None, None, "Footing F1", 4, 2.0, 2.0, 16.0, None],
    [None, None, "Footing F2", 2, 3.0, 2.5, 15.0, None],
    [None, None, None, "Totat Qty. ....", None, None, 31.0, "Cum"],  # 16.0 + 15.0
    [2, "2", "Extra for lift", None, None, None, None, None],
    [None, None, "Same qty as item 1", 1, 31.0, None, 31.0, "Cum"],
    [3, "3", "Reinforcement", None, None, None, None, None],
    [None, None, "Footings", 1, 20.0, None, 20.0, None],
    [None, None, "Columns", 1, 10.0, None, 10.0, None],
    [None, None, None, "Total Qty. ....", None, None, 30.0, "Cum"],  # 20.0 + 10.0
    [None, None, None, 1, 30.0, 0.33, 9.9, "Quintal"],  # 30.0 x 33/100
    [4, "4", "Expansion joint filler", 8, 2.5, None, 20.0, "Meter"],  # 8 x 2.5
    [5, "5", "Skirting", None, None, None, None, None],
    [None, None, "Room 1", 1, 12.0, None, 12.0, None],
    [None, None, "Room 2", 1, 14.0, None, 14.0, None],  # no total row: unclear
    [6, "6", "Granite counter", None, None, None, None, None],  # nothing measured
]


def test_an_abstract_gives_one_quantity_per_item():
    reference = read_reference(_workbook({"Abstract": ABSTRACT}), "abstract.xlsx")
    assert reference.sheet == "Abstract"
    assert [(r.code, r.quantity, r.unit, r.row) for r in reference.rows] == [
        ("5.1", D("120.5"), "Sqm", 3)
    ]
    assert reference.notes == ["1 item(s) have no quantity and were left out."]


def test_a_measurement_sheet_gives_each_items_last_total():
    reference = read_reference(_workbook({"Block A": MEASUREMENT}), "measure.xlsx")
    assert [(r.code, r.quantity, r.unit, r.row) for r in reference.rows] == [
        ("1", D("31.0"), "Cum", 5),  # the "Totat Qty." row
        ("2", D("31.0"), "Cum", 7),  # the only quantity
        ("3", D("9.9"), "Quintal", 12),  # the conversion after the total
        ("4", D("20.0"), "Rmt", 13),  # on the item's own row
    ]
    assert reference.rows[0].description == "Earthwork in excavation"
    assert reference.notes == [
        "1 item(s) have no quantity and were left out.",
        "Several quantities but no total row, so left out (check them by hand): 5.",
    ]


def test_with_several_measured_buildings_the_sheet_must_be_named():
    data = _workbook({"Block A": MEASUREMENT, "Block B": MEASUREMENT, "Notes": [["x"]]})
    with pytest.raises(ValueError, match=r"several sheets .*\(Block A, Block B\); name the one"):
        read_reference(data, "estimate.xlsx")
    assert read_reference(data, "estimate.xlsx", sheet="Block B").sheet == "Block B"
    with pytest.raises(ValueError, match=r"sheet 'Notes' has no item numbers .*Block A, Block B"):
        read_reference(data, "estimate.xlsx", sheet="Notes")


def test_quantities_in_another_unit_are_not_compared():
    model = make_model(
        rooms=[room("R", finishes={"flooring": "tile"})],
        items=[item("5.1", "flooring", finish="tile"), item("5.2", "flooring", finish="tile")],
    )
    result = takeoff(model)  # each item: 3.600 x 3.200 = 11.520 Sqm
    reference = [
        ReferenceRow(code="5.1", description="", unit="Sqm", quantity=D("11.52"), row=3),
        ReferenceRow(code="5.2", description="", unit="Sqft", quantity=D("124.0"), row=4),
    ]
    rows = {r.code: r for r in compare(result, reference)}
    assert rows["5.1"].verdict == "match"
    assert rows["5.1"].difference == D("0.000")  # 11.520 - 11.52
    assert rows["5.2"].verdict == "unit differs"
    assert rows["5.2"].unit == "Sqm / Sqft"
    assert rows["5.2"].difference is None


# The same items measured floor by floor, as a multi-storey estimate does: sub-headings name the
# floor, the item's "Total Qty." row is for the whole building.
BY_FLOOR = [
    ["SL. No.", "BOQ. No.", "Description of work", "Nos", "Length", "Width", "Quantity", "Unit"],
    [1, "1", "Brickwork in superstructure", None, None, None, None, None],
    [None, None, "Ground Floor", None, None, None, None, None],
    [None, None, "Wall A", 1, 5.0, 0.23, 1.15, None],  # 1 x 5.0 x 0.23
    [None, None, "Wall B", 2, 3.0, 0.23, 1.38, None],  # 2 x 3.0 x 0.23
    [None, None, "Deduct door", -1, 1.0, 0.23, -0.23, None],  # -1 x 1.0 x 0.23
    [None, None, "1st Floor", None, None, None, None, None],
    [None, None, "Wall A", 1, 5.0, 0.23, 1.15, None],
    [None, None, "Ground floor to 1st floor", None, None, None, None, None],  # a stair flight
    [None, None, "Stair wall", 1, 2.0, 0.23, 0.46, None],
    [None, None, None, "Total Qty.", None, None, 3.91, "Cum"],  # 2.30 + 1.15 + 0.46
    [2, "2", "Internal plaster", None, None, None, None, None],  # the whole building at once
    [None, None, "All rooms", 1, 40.0, 3.0, 120.0, "Sqm"],
    [3, "3", "Skirting", None, None, None, None, None],
    [None, None, "First floor", None, None, None, None, None],  # no ground floor lines
    [None, None, "Room", 1, 10.0, None, 10.0, None],
    [None, None, None, "Total Qty.", None, None, 10.0, "Rmt"],
]


def test_one_floor_is_read_from_its_sub_headings():
    reference = read_reference(_workbook({"Block A": BY_FLOOR}), "e.xlsx", floor="GF")
    # Item 1, GF lines only: 1.15 + 1.38 - 0.23 = 2.30 (not the 3.91 building total).
    assert [(r.code, r.quantity, r.unit, r.row) for r in reference.rows] == [
        ("1", D("2.30"), "Cum", 2)
    ]
    assert (reference.floor, reference.unsplit) == ("GF", ["2"])
    assert reference.notes == [
        "Lines under GF sub-headings were added up for 1 item(s).",
        "1 item(s) are not split by floor (one quantity for the building), so they cannot be "
        "compared with one floor.",
        "1 item(s) are split by floor but have no GF lines.",
        "Item(s) 1 have lines under a heading naming GF with another floor (e.g. a stair "
        "flight); those lines were not added.",
    ]
    first = read_reference(_workbook({"Block A": BY_FLOOR}), "e.xlsx", floor="FF")
    # Item 1: 1.15 under "1st Floor"; item 3: 10.0 under "First floor".
    assert [(r.code, r.quantity) for r in first.rows] == [("1", D("1.15")), ("3", D("10.0"))]
    with pytest.raises(ValueError, match="floor 'G' is not one of GF, FF, SF, TF"):
        read_reference(_workbook({"Block A": BY_FLOOR}), "e.xlsx", floor="G")


def test_one_level_of_the_model_is_compared_with_one_floor():
    model = make_model(
        levels=[level("GF"), level("FF", "First Floor")],
        rooms=[
            room("G1", finishes={"flooring": "tile"}),
            room("F1", 4000, 3000, level="FF", finishes={"flooring": "tile"}),
        ],
        items=[item("5.1", "flooring", finish="tile"), item("2", "flooring", finish="tile")],
    )
    result = takeoff(model)  # GF: 3.600 x 3.200 = 11.520; FF: 4.000 x 3.000 = 12.000
    reference = [ReferenceRow(code="5.1", description="", unit="Sqm", quantity=D("11.52"), row=3)]
    rows = {r.code: r for r in compare(result, reference, level="GF", unsplit=["2"])}
    assert (rows["5.1"].ours, rows["5.1"].verdict) == (D("11.520"), "match")
    assert rows["2"].verdict == "not split by floor"
    whole = {r.code: r for r in compare(result, reference)}
    assert whole["5.1"].ours == D("23.520")  # 11.520 + 12.000: both levels
