"""Benchmark: reading reference quantities from an abstract or a measurement sheet."""

import io
from decimal import Decimal as D

import openpyxl
import pytest
import yaml

from buildmetric.benchmark import (
    ReferenceRow,
    compare,
    compare_lines,
    markdown_report,
    read_reference,
)
from buildmetric.cli import EXIT_OK, main
from tests.helpers import (
    item,
    item_result,
    level,
    make_model,
    opening,
    opening_type,
    room,
    takeoff,
)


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


# --- Line by line ------------------------------------------------------------------------------

# A synthetic floor measured by hand, to compare with the takeoff of _line_model() line by line.
HEADER = ["SL. No.", "BOQ. No.", "Description of work", "Nos", "Length", "Width", "Height"]
LINES = [
    [*HEADER, "Quantity", "Unit"],
    [1, "5", "Vitrified tile flooring", None, None, None, None, None, None],
    [None, None, "Ground Floor", None, None, None, None, None, None],
    [None, None, "Room no. 1 & 2", 2, 3.2, 3.6, None, 23.04, None],  # columns swapped: the same
    [None, None, "Hall", 1, 6.0, 4.1, None, 24.6, None],  # 4.1 m, ours 4.0 m
    [None, None, "Lobby", 1, 1.5, 1.2, None, 1.8, None],  # not in the model
    [None, None, "Door sills D1", 3, 1.0, 0.23, None, 0.69, None],  # not in the model
    [None, None, "Ded. column in store", -1, 0.6, 0.3, None, -0.18, None],
    [None, None, None, "Total Qty.", None, None, None, 49.95, "Sqm"],
]


def _line_model():
    tile = {"flooring": "tile"}
    column = {"description": "Column", "length_mm": 600, "breadth_mm": 300}
    return make_model(
        rooms=[
            room("R", count=2, finishes=tile),
            room("H", 6000, 4000, name="Hall", finishes=tile),
            room("S", 2400, 2000, name="Store", finishes=tile, cutouts=[column]),
        ],
        items=[item("5", "flooring", finish="tile")],
    )


def test_reference_lines_are_read_with_their_dimensions():
    reference = read_reference(_workbook({"Block A": LINES}), "e.xlsx")
    (row,) = reference.rows
    # 23.04 + 24.6 + 1.8 + 0.69 - 0.18 = 49.95
    assert (row.code, row.quantity) == ("5", D("49.95"))
    assert [(ln.row, ln.nos, ln.dims, ln.quantity) for ln in row.lines] == [
        (4, D(2), [D("3.2"), D("3.6")], D("23.04")),
        (5, D(1), [D("6.0"), D("4.1")], D("24.6")),
        (6, D(1), [D("1.5"), D("1.2")], D("1.8")),
        (7, D(3), [D("1.0"), D("0.23")], D("0.69")),
        (8, D(-1), [D("0.6"), D("0.3")], D("-0.18")),
    ]
    assert row.lines[0].heading == "Ground Floor"
    floor = read_reference(_workbook({"Block A": LINES}), "e.xlsx", floor="GF")
    assert [ln.row for ln in floor.rows[0].lines] == [4, 5, 6, 7, 8]


def test_lines_are_grouped_by_dimensions_and_the_differences_named():
    result = takeoff(_line_model())
    # Ours: Room 2 x 3.600 x 3.200 = 23.040; Hall 1 x 6.000 x 4.000 = 24.000;
    # Store 1 x 2.400 x 2.000 = 4.800; its column -1 x 0.600 x 0.300 = -0.180 -> 51.660
    assert item_result(result, "5").total == D("51.660")
    reference = read_reference(_workbook({"Block A": LINES}), "e.xlsx", floor="GF")
    groups = compare_lines(result, reference.rows, level="GF")["5"]
    found = [(g.verdict, g.dims, g.ours_nos, g.reference_nos, g.difference) for g in groups]
    assert found == [
        ("ours only", [D("2.0"), D("2.4")], D(1), D(0), D("4.800")),  # the store
        ("reference only", [D("1.2"), D("1.5")], D(0), D(1), D("-1.8")),  # the lobby
        ("reference only", [D("0.23"), D("1.0")], D(0), D(3), D("-0.69")),  # the sills
        # the hall: 24.000 - 24.6
        ("dimension differs", [D("4"), D("6")], D(1), D(1), D("-0.600")),
        ("same", [D("3.2"), D("3.6")], D(2), D(2), D("0.000")),  # 23.040 - 23.04
        ("same", [D("0.3"), D("0.6")], D(1), D(1), D("0.000")),  # -0.180 - -0.18
    ]
    hall = groups[3]
    assert hall.reference_dims == [D("4.1"), D("6.0")]
    assert hall.ours_lines == ["ML-00002 Hall (6000 X 4000)"]
    assert hall.reference_lines == ["row 5 Hall"]
    assert groups[5].deduction
    # The groups account for the whole difference: 4.800 - 1.8 - 0.69 - 0.600 = 1.710,
    # and 51.660 - 49.95 = 1.710.
    assert sum(g.difference for g in groups) == D("1.710")


def test_the_report_lists_totals_and_the_lines_that_differ():
    result = takeoff(_line_model())
    reference = read_reference(_workbook({"Block A": LINES}), "e.xlsx", floor="GF")
    rows = compare(result, reference.rows, level="GF")
    text = markdown_report(
        title="Synthetic block | GF",
        rows=rows,
        groups=compare_lines(result, reference.rows, level="GF"),
        notes=reference.notes,
        tolerance_pct=D("0.5"),
    )
    assert text.startswith(r"# Synthetic block \| GF" + "\n")  # the pipe is escaped
    # 1.710 / 49.95 x 100 = 3.42 %
    assert "| 5 | Sqm | 51.660 | 49.950 | +1.710 | +3.42 | differs |" in text
    assert "2 group(s) of lines agree (22.860); 4 differ." in text  # 23.040 - 0.180
    assert (
        "| dimension differs | 4.000 x 6.000 / ref 4.100 x 6.000 | 1 | 24.000 | 1 | 24.600 "
        "| -0.600 | ML-00002 Hall (6000 X 4000) | row 5 Hall |"
    ) in text


def test_compare_writes_the_report(tmp_path, capsys):
    model = tmp_path / "gf.yaml"
    model.write_text(yaml.safe_dump(_line_model().model_dump(mode="json", exclude_none=True)))
    reference = tmp_path / "e.xlsx"
    reference.write_bytes(_workbook({"Block A": LINES}))
    report = tmp_path / "out" / "report.md"
    args = ["compare", str(model), str(reference), "--floor", "GF", "--report", str(report)]
    assert main(args) == EXIT_OK
    assert "(1 item(s) compared line by line)" in capsys.readouterr().out
    assert "## Line by line" in report.read_text(encoding="utf-8")


# Wall plaster measured as many sheets do: one line per room, Nos x 2 x (L + B) x H.
PERIMETER = [
    [*HEADER, "Quantity", "Unit"],
    [1, "7", "Cement plaster to walls", None, None, None, None, None, None],
    [None, None, "Room", 2, 3.6, 3.2, 3.0, 81.6, None],  # 2 x 2 x (3.6 + 3.2) x 3.0
    [None, None, "Ded. door", -2, 0.9, None, 2.1, -7.56, None],  # -2 x 2 x 0.9 x 2.1
    [None, None, "Jambs and head of door", 2, 0.115, 0.9, 4.2, 1.173, None],  # 2 x 0.115 x 5.1
    [None, None, None, "Total Qty.", None, None, None, 75.213, "Sqm"],
]


def test_lines_written_as_two_times_length_plus_breadth_are_split_into_faces():
    model = make_model(
        opening_types=[opening_type("D2", "door", 900, 2100)],
        rooms=[room("R", count=2, finishes={"wall_plaster": "cp12"})],
        openings=[opening("O", "D2", spaces=["R", "R"], wall_thickness_mm=115)],
        items=[item("7", "wall_plaster", finish="cp12")],
    )
    result = takeoff(model)
    reference = read_reference(_workbook({"Block A": PERIMETER}), "e.xlsx")
    groups = compare_lines(result, reference.rows)["7"]
    found = [(g.verdict, g.dims, g.ours_nos, g.reference_nos, g.ours, g.reference) for g in groups]
    assert found == [
        # ours: -(0.5 + 0.5) x 0.900 x 2.100 = -1.890 (one face deducted, the door being
        # shared by two rooms of the group); the sheet deducts 2 x 2 x 0.9 x 2.1 = 7.56
        ("nos differ", [D("0.9"), D("2.1")], D(1), D(4), D("-1.890"), D("-7.56")),
        # 2 x 0.115 x (0.9 + 4.2) = 1.173: jambs and soffit, not Nos x L x B x H
        ("reference only", [D("0.115"), D("0.9"), D("4.2")], D(0), D(2), D(0), D("1.173")),
        # 4 x 3.600 x 3.000 = 43.200, and 81.6 x 3.6 / 6.8 = 43.2
        ("same", [D("3.0"), D("3.6")], D(4), D(4), D("43.200"), D("43.2")),
        # 4 x 3.200 x 3.000 = 38.400, and 81.6 - 43.2 = 38.4
        ("same", [D("3.0"), D("3.2")], D(4), D(4), D("38.400"), D("38.4")),
    ]
    assert groups[1].reference_lines == ["row 5 Jambs and head of door [other formula]"]
    assert groups[2].reference_lines == ["row 3 Room [Nos x 2 x (L + B) x H]"]
    # The same walls written as Nos x (L + B) x H, Nos counting 2 faces of each room:
    # 4 x (3.6 + 3.2) x 3.0 = 81.6
    sheet = [row[:] for row in PERIMETER]
    sheet[2][3] = 4
    groups = compare_lines(result, read_reference(_workbook({"A": sheet}), "e.xlsx").rows)["7"]
    walls = [g for g in groups if g.verdict == "same"]
    assert [(g.dims, g.reference_nos, g.reference) for g in walls] == [
        ([D("3.0"), D("3.6")], D(4), D("43.2")),
        ([D("3.0"), D("3.2")], D(4), D("38.4")),
    ]
    assert walls[0].reference_lines == ["row 3 Room [Nos x (L + B) x H]"]
