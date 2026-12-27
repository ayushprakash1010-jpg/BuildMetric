"""BOQ import: items from every sheet of a department workbook, each item read once."""

import io
from decimal import Decimal as D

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
        [None, "Granite counter top", "Bundle"],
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
        ("Extra Item", None, None),  # "Bundle": not a unit of measurement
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
    assert "Units not recognised (choose them by hand): Bundle." in notes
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
        # Counts and services, as the electrical and plumbing parts of a schedule write them.
        ("Set", "Set"),
        ("Sets.", "Set"),
        ("Pair", "Pair"),
        ("per point", "Point"),
        ("Lot", "Lot"),
        ("Job", "Job"),
        ("L.S.", "LS"),
        ("Lump sum", "LS"),
        ("Liter", "Litre"),
        ("Ltr.", "Litre"),
        ("Hours", "Hour"),
        ("Day", "Day"),
        ("KWp", "kWp"),
        ("1000/NOS", "1000 Nos"),
        ("per 1000 nos.", "1000 Nos"),
        ("Bundle", None),
        ("Sqft", None),
    ],
)
def test_unit_spellings(written, unit):
    assert normal_unit(written) == unit


# ------------------------------------------------------------------------------------------
# Quantities, rates and amounts (an estimate's agreement): read exactly as written


HEADER = ["Sl. No.", "Item No.", "Description of item", "Unit", "Agreement Qty"]
HEADER += ["Executed Qty", "Rate (Rs.)", "Rate in words", "Amount (Rs.)"]
AGREEMENT_BOQ = [
    ["Name of work: synthetic test building"],
    HEADER,
    [None, None, "EARTH WORK"],
    [1, "1.1", "Excavation in foundation trenches", "Cum", 99.2, 80, 245.5, "two hundred", 24353.6],
    [
        2,
        "1.2",
        "Filling with excavated earth",
        "cum",
        "1,250.50",
        None,
        "Rs. 98.20",
        None,
        "1,22,799.10/-",
    ],
    [None, None, "Concrete work:"],
    [3, "2.1", "Plain cement concrete 1:4:8", "cu.m", 3.5, None, 5620, None, 19670],
    [4, "2.2", "Shuttering, as required", "Sqm", "as per actual", None, "L.S.", None, "-"],
]


def _agreement_rows():
    return read_boq(_workbook({"BOQ": AGREEMENT_BOQ}), "boq.xlsx").rows


def test_quantity_rate_and_amount_are_read_as_written():
    rows = {r.code: r for r in _agreement_rows()}
    one = rows["1.1"]
    # The agreement's quantity (not the executed one), the rate in figures (not in words).
    assert (one.qty, one.rate, one.amount) == (D("99.2"), D("245.5"), D("24353.6"))
    # Text with Indian digit grouping, "Rs." and "/-" is read as the number it writes.
    two = rows["1.2"]
    assert (two.qty, two.rate, two.amount) == (D("1250.50"), D("98.20"), D("122799.10"))
    assert (two.qty_text, two.rate_text, two.amount_text) == (None, None, None)
    # An integer cell is an integer, not 5620.0.
    assert (rows["2.1"].rate, rows["2.1"].amount) == (D("5620"), D("19670"))


def test_figures_that_are_not_numbers_are_kept_as_text_never_guessed():
    four = {r.code: r for r in _agreement_rows()}["2.2"]
    assert (four.qty, four.rate, four.amount) == (None, None, None)
    assert (four.qty_text, four.rate_text) == ("as per actual", "L.S.")
    assert four.amount_text is None  # "-" is an empty cell, not 0 and not text
    notes = read_boq(_workbook({"BOQ": AGREEMENT_BOQ}), "boq.xlsx").notes
    assert "Some quantities are not numbers and were not read: as per actual." in notes
    assert "Some rates are not numbers and were not read: L.S.." in notes


def test_the_columns_read_and_left_unread_are_named():
    found = read_boq(_workbook({"BOQ": AGREEMENT_BOQ}), "boq.xlsx")
    assert found.figures
    assert (
        "Read quantities from 'Agreement Qty', rates from 'Rate (Rs.)', amounts from "
        "'Amount (Rs.)' (sheet BOQ)." in found.notes
    )
    assert (
        "Not read as the agreement's figures (sheet BOQ): 'Executed Qty', 'Rate in words'."
        in found.notes
    )


def test_each_item_keeps_the_heading_above_it():
    rows = _agreement_rows()
    assert [(r.code, r.heading) for r in rows] == [
        ("1.1", "EARTH WORK"),
        ("1.2", "EARTH WORK"),
        ("2.1", "Concrete work:"),
        ("2.2", "Concrete work:"),
    ]


def test_spreadsheet_numbers_lose_their_binary_noise():
    # 0.1 + 0.2 is stored as 0.30000000000000004; Excel shows (and we read) 15 digits: 0.3.
    # 12 x 450.55 computed in a cell is 5406.599999999999 in binary: read 5406.6.
    header = ["Item No.", "Description", "Unit", "Qty", "Rate", "Amount"]
    item = ["1", "Synthetic item", "Sqm", 0.1 + 0.2, 450.55, 12 * 450.55]
    rows = read_boq(_workbook({"BOQ": [header, item]}), "boq.xlsx").rows
    assert (rows[0].qty, rows[0].rate, rows[0].amount) == (D("0.3"), D("450.55"), D("5406.6"))


def test_a_quantity_column_is_never_the_item_number():
    # Without an item-number column, "Agreement Qty" (it says "agreement") is a quantity, and
    # the serial number is the item number.
    rows = read_boq(
        _workbook(
            {
                "BOQ": [
                    ["S.No.", "Description", "Unit", "Agreement Qty", "Rate"],
                    [7, "Synthetic item", "Nos", 4, 10],
                ]
            }
        ),
        "boq.xlsx",
    ).rows
    assert (rows[0].code, rows[0].qty, rows[0].rate) == ("7", D("4"), D("10"))


def test_only_executed_figures_are_not_the_agreements():
    found = read_boq(
        _workbook(
            {
                "BOQ": [
                    ["Item No.", "Description", "Unit", "Executed Qty", "Revised Amount"],
                    ["1", "Synthetic item", "Nos", 4, 40],
                ]
            }
        ),
        "boq.xlsx",
    )
    assert (found.rows[0].qty, found.rows[0].amount) == (None, None)
    assert not found.figures


def test_a_list_without_figures_reads_as_before():
    found = read_boq(_workbook(ESTIMATE), "estimate.xlsx")
    boq = [r for r in found.rows if r.sheet == "BOQ"]
    assert all((r.qty, r.rate, r.amount) == (None, None, None) for r in boq)
    assert boq[2].heading == "Miscellaneous:"  # the heading line above 7.3


def test_original_mode_prefers_original_ts_and_ignores_agreement_and_revised_columns():
    sheet = [
        [
            "Item No.",
            "Description",
            "Unit",
            "Agreement Qty",
            "Agreement Rate",
            "Original T.S. Qty",
            "T.S. Rate",
            "Work Done Qty",
            "Revised Qty",
        ],
        ["1", "PCC 1:4:8", "Cum", 12, 5000, 10, 4800, 8, 13],
    ]
    agr = read_boq(_workbook({"Comp": sheet}), "comp.xlsx")
    orig = read_boq(_workbook({"Comp": sheet}), "comp.xlsx", mode="original")
    assert (agr.rows[0].qty, agr.rows[0].rate) == (D("12"), D("5000"))
    assert (orig.rows[0].qty, orig.rows[0].rate) == (D("10"), D("4800"))
