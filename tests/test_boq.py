"""BOQ import: items from every sheet of a department workbook, each item read once."""

import io

import openpyxl
import pytest

from buildmetric.boq import normal_unit, read_boq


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


# A synthetic estimate laid out like a real one: the BOQ list, an abstract and a measurement
# sheet that repeat its items, and a sheet of extra items without item numbers.
TILE = "Providing and laying vitrified tile flooring"
PLASTER = "12 mm cement plaster 1:6 to walls"
JOINT = "Expansion joint filler strip"
STEEL = "Reinforcement steel bars"
ESTIMATE = {
    "BOQ": [
        ["Name of work: synthetic test building"],
        ["Sl. No.", "Agr.\nNo.", "DESCRIPTION", "UNIT"],
        [1, "5.1", TILE, "Sq. Mtr"],
        [2, "5.2", PLASTER, "sqm"],
        [None, None, "Miscellaneous:", None],
        [3, "7.3", JOINT, "Meter"],
        [4, "9.1", STEEL, "MT"],
    ],
    "Abstract": [
        ["Agr. No.", "DESCRIPTION", "BOQ. Qty", "UNIT"],
        ["5.1", TILE, 120, "Sqm"],
        ["7.3", JOINT, 40, "Rmt"],
    ],
    "Measurement": [
        ["SL.\nNo.", "BOQ. No.", "Description of work", "Nos", "Length", "Quantity", "Unit"],
        [1, "5.1", TILE, None, None, None, "Sqm"],
        [None, None, "Room 1", 1, 3.6, 11.52, None],
        [None, None, "Same qty as item 5.2", 1, 4.0, 4.0, "Sqm"],
        [2, "5.2", "Cement plaster 12 mm thick", None, None, None, "Sqm"],
    ],
    "Extra Item": [
        ["SL.\nNo.", "Description of item", "Unit"],
        [None, "Granite counter top", "Set"],
    ],
}


def test_every_sheet_is_read_and_repeated_items_are_read_once():
    found = read_boq(_workbook(ESTIMATE), "estimate.xlsx")
    assert [(r.sheet, r.code, r.unit) for r in found.rows] == [
        ("BOQ", "5.1", "Sqm"),  # "Sq. Mtr"
        ("BOQ", "5.2", "Sqm"),
        ("BOQ", "7.3", "Rmt"),  # "Meter"
        ("BOQ", "9.1", "MT"),  # "MT": the metric tonne
        ("Measurement", None, "Sqm"),  # a measurement line with a unit
        ("Measurement", "5.2", "Sqm"),  # the same number, another description
        ("Extra Item", None, None),  # "Set": not a unit of measurement
    ]
    assert found.sheets == ["BOQ", "Measurement", "Extra Item"]
    # Abstract 5.1 and 7.3, Measurement 5.1: the same number and description as the BOQ rows.
    assert found.repeats == 3
    assert found.skipped_headings == 2  # "Miscellaneous:" and "Room 1"
    assert [r.clash for r in found.rows] == [False] * 5 + [True, False]
    assert found.rows[0].row == 3  # the spreadsheet row, for a human to find it


def test_sheets_can_be_left_out():
    found = read_boq(_workbook(ESTIMATE), "estimate.xlsx", only=["BOQ", "Extra Item"])
    assert found.available == ["BOQ", "Abstract", "Measurement", "Extra Item"]
    assert found.left_out == ["Abstract", "Measurement"]
    assert found.sheets == ["BOQ", "Extra Item"]
    # The measurement lines and the 5.2 clash are gone with their sheet; 4 BOQ rows + 1 extra.
    assert [(r.sheet, r.code) for r in found.rows] == [
        ("BOQ", "5.1"),
        ("BOQ", "5.2"),
        ("BOQ", "7.3"),
        ("BOQ", "9.1"),
        ("Extra Item", None),
    ]
    assert found.repeats == 0
    assert found.notes[0] == "Sheets left out by choice: Abstract, Measurement."
    with pytest.raises(ValueError, match="choose at least one sheet"):
        read_boq(_workbook(ESTIMATE), "estimate.xlsx", only=[])


def test_the_agreement_number_is_the_item_number_not_the_serial_number():
    found = read_boq(_workbook({"BOQ": ESTIMATE["BOQ"]}), "boq.xlsx")
    assert [r.code for r in found.rows] == ["5.1", "5.2", "7.3", "9.1"]


def test_notes_name_what_a_human_must_decide():
    notes = " ".join(read_boq(_workbook(ESTIMATE), "estimate.xlsx").notes)
    assert "Items were read from sheets BOQ, Measurement, Extra Item." in notes
    assert "3 row(s) repeated items already read" in notes
    assert "Item number(s) 5.2 appear with different descriptions" in notes
    assert "Units not recognised (choose them by hand): Set." in notes
    assert "2 row(s) have no item number" in notes


def test_a_single_list_without_numbers_asks_for_them():
    csv_text = "Description,Unit\nVitrified tile flooring,sqm\nSkirting,rmt\n"
    found = read_boq(csv_text.encode(), "boq.csv")
    assert [(r.code, r.unit, r.sheet) for r in found.rows] == [
        (None, "Sqm", None),
        (None, "Rmt", None),
    ]
    assert found.sheets == []
    assert found.notes == ["The items have no item numbers; enter them."]


def test_a_workbook_without_a_header_is_refused():
    data = _workbook({"Sheet1": [["Rate analysis"], [1, 2, 3]]})
    with pytest.raises(ValueError, match="no header row with Description and Unit"):
        read_boq(data, "boq.xlsx")


@pytest.mark.parametrize(
    ("written", "unit"),
    [
        ("Sq. Mtr.", "Sqm"),
        ("square meter", "Sqm"),
        ("Cu.Mtr", "Cum"),
        ("cubic meter", "Cum"),
        ("Meter", "Rmt"),
        ("Mtrs", "Rmt"),
        ("R.Mt.", "Rmt"),
        ("No's", "Nos"),
        ("Kgs.", "Kg"),
        ("MT", "MT"),  # the metric tonne, not the metre
        ("M.T.", "MT"),
        ("Metric Tonne", "MT"),
        # The metric quintal (100 kg), as Indian schedules write it.
        ("Qtl", "Quintal"),
        ("Qtls.", "Quintal"),
        ("Quintal", "Quintal"),
        ("quintals", "Quintal"),
        ("QNTL", "Quintal"),
        ("Qntls", "Quintal"),
        ("Set", None),
        ("Sqft", None),
    ],
)
def test_unit_spellings(written, unit):
    assert normal_unit(written) == unit
