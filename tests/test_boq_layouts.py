"""BOQ files as departments and tender portals issue them (every text invented): the item numbers
exactly as the sheet shows them, sub-items with the text of their item, old .xls files."""

import io
from datetime import datetime
from decimal import Decimal as D

import openpyxl
import pytest

from buildmetric.boq import normal_unit, read_boq


def book(rows, formats=None, name="BoQ1"):
    """A workbook of ``rows``; ``formats``: (row, column) from 1 -> the cell's number format."""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = name
    for row in rows:
        sheet.append(row)
    for (row, column), shown in (formats or {}).items():
        sheet.cell(row, column).number_format = shown
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


HEAD = ["Item No.", "Description of Item", "Unit", "Qty"]


# -- item numbers typed as numbers ----------------------------------------------------------------


def test_a_number_shown_as_13_10_is_item_13_10_not_13_1():
    # Excel keeps the number 13.1 for both; only the cell's format says which one is 13.10.
    rows = [
        HEAD,
        [13.1, "12 mm cement plaster of mix 1:4", "sqm", 10],
        [13.1, "Neat cement punning", "sqm", 20],
        [9.1, "Steel work", "kg", 5],
    ]
    found = read_boq(book(rows, {(3, 1): "0.00", (4, 1): "0.00"}), "boq.xlsx")
    assert [r.code for r in found.rows] == ["13.1", "13.10", "9.10"]
    assert not any(r.clash for r in found.rows)
    assert [r.qty for r in found.rows] == [D(10), D(20), D(5)]


@pytest.mark.parametrize(
    ("value", "shown", "code"),
    [
        (13.1, "General", "13.1"),
        (13.1, "0.00", "13.10"),
        (13.1, "0.000", "13.100"),
        (13.1, "#,##0.00", "13.10"),
        (13.1, "0.00_);(0.00)", "13.10"),
        (13.1, "[$-409]0.00;-0.00", "13.10"),
        (13.1, "0", "13.1"),  # shown as 13, but it is not item 13: nothing is rounded away
        (13.125, "0.00", "13.125"),
        (1.0 + 0.01 + 0.01, "0.00", "1.02"),  # a serial worked out in the sheet (=A5+0.01)
        (1.0 + 0.01 * 10, "0.00", "1.10"),
        (0.1 + 0.2, "General", "0.3"),  # 0.30000000000000004 in binary
        (13.1, "0.00%", "13.1"),
        (13.1, '"Item "0.00', "13.1"),
        (7, "0.00", "7"),  # a whole number is that number, however many zeros are shown
        (7.0, "General", "7"),
        ("13.10", "General", "13.10"),  # text is as typed
        ("5.1 (a)", "General", "5.1 (a)"),
    ],
)
def test_the_item_number_is_what_the_cell_shows(value, shown, code):
    found = read_boq(book([HEAD, [value, "Synthetic item", "sqm", 1]], {(2, 1): shown}), "b.xlsx")
    assert found.rows[0].code == code


def test_quantities_are_not_read_as_shown_but_as_kept():
    # The format of a quantity hides digits: the figure is the cell's own, as before.
    found = read_boq(
        book([HEAD, ["1", "Synthetic item", "sqm", 12.3456]], {(2, 4): "0.00"}), "b.xlsx"
    )
    assert found.rows[0].qty == D("12.3456")


def test_an_item_number_excel_turned_into_a_date_is_asked_for():
    # "3-4" typed into a cell becomes the 3rd of April: no one can say which it was.
    rows = [HEAD, ["1", "First item", "sqm", 1], [datetime(2026, 4, 3), "Second item", "sqm", 1]]
    found = read_boq(book(rows), "boq.xlsx")
    assert [r.code for r in found.rows] == ["1", None]
    assert (
        "The item number in row(s) 3 (sheet BoQ1) is a date in the file (Excel turns 3-4 into "
        "one): enter it by hand." in found.notes
    )


# -- the item-rate sheet of an e-tender portal ----------------------------------------------------

#: "Item Code / Make" only counts the lines of the sheet; "Sl. No." is the item number.
E_TENDER = [
    ["Item Rate BoQ"],
    ["Tender Inviting Authority: Synthetic Division"],
    ["Name of Work: Synthetic test building"],
    [
        "Sl.\nNo.",
        "Item Description",
        "Item Code / Make",
        "Quantity",
        "Units",
        "Estimated Rate in\nRs.      P",
        "TOTAL AMOUNT",
        "TOTAL AMOUNT In Words",
    ],
    [1, 2, 3, 4, 5, 6, 7, 8],
    [1, "Earth work in excavation by mechanical means over areas", "item1"],
    [1.01, "All kinds of soil", "item2", 120, "cum", 200.5, 24060, "INR Twenty Four Thousand"],
    [2, "Cement plaster of mix 1:6 (1 cement : 6 fine sand) :", "item3"],
    [2.01, "12 mm thick", "item4", 500, "sqm", 250, 125000],
    [2.1, "15 mm thick on the rough side", "item5", 300, "sqm", 290, 87000],
    [3, "Mirror polishing", "item6", 40, "sqm", 90, 3600],
    ["Total in Figures", None, None, None, None, None, 239660],
]
TWO_DECIMALS = {(n, 1): "0.00" for n in range(6, 12)}


def test_the_serial_number_is_the_item_number_where_the_code_only_counts_lines():
    found = read_boq(book(E_TENDER, TWO_DECIMALS), "BOQ_1.xlsx")
    assert [(r.code, r.unit, r.qty, r.rate) for r in found.rows] == [
        ("1.01", "Cum", D(120), D("200.5")),
        ("2.01", "Sqm", D(500), D(250)),
        ("2.10", "Sqm", D(300), D(290)),  # the tenth part, shown as 2.10
        ("3", "Sqm", D(40), D(90)),
    ]  # and no item "1" from the row that numbers the columns
    assert (
        "Item numbers are from 'Sl. No.' (sheet BoQ1): 'Item Code / Make' only counts the lines."
        in found.notes
    )


def test_a_code_column_with_real_codes_is_still_the_item_number():
    rows = [
        ["Sl. No.", "Description", "Item Code", "Unit"],
        [1, "Plaster", "13.4.1", "sqm"],
        [2, "Paint", "13.60.1", "sqm"],
    ]
    found = read_boq(book(rows), "boq.xlsx")
    assert [r.code for r in found.rows] == ["13.4.1", "13.60.1"]
    assert not any("Item numbers are from" in n for n in found.notes)


def test_line_counts_are_better_than_no_item_number():
    rows = [["Item Description", "Item Code / Make", "Units"], ["Plaster", "item1", "sqm"]]
    assert [r.code for r in read_boq(book(rows), "boq.xlsx").rows] == ["item1"]


def test_an_empty_code_column_gives_way_to_the_serial_number():
    rows = [["S.No.", "DSR Code", "Description", "Unit"], [4, None, "Plaster", "sqm"]]
    assert [r.code for r in read_boq(book(rows), "boq.xlsx").rows] == ["4"]


def test_a_header_over_two_rows_is_read():
    rows = [
        ["Name of work: Synthetic test building"],
        ["S. No.", "Particulars", "Quantity", None, "Rate", None, "Amount"],
        [None, None, "No.", "Unit", "Figures", "Words", None],
        [1, "Flooring with vitrified tiles", 100, "sqm", 900, "nine hundred", 90000],
    ]
    found = read_boq(book(rows), "boq.xlsx")
    assert [(r.code, r.description, r.unit, r.qty, r.rate, r.amount) for r in found.rows] == [
        ("1", "Flooring with vitrified tiles", "Sqm", D(100), D(900), D(90000))
    ]
    assert found.rows[0].row == 4


def test_a_title_over_a_list_without_descriptions_is_no_header():
    rows = [["Particulars of the building: Synthetic"], ["S. No.", "Room", "Unit"], [1, "A", "sqm"]]
    with pytest.raises(ValueError, match="no header row"):
        read_boq(book(rows), "boq.xlsx")


@pytest.mark.parametrize(
    ("written", "unit"),
    [
        ("per sqm", "Sqm"),
        ("Per Kg.", "Kg"),
        ("R. metre", "Rmt"),
        ("Each", "Nos"),
        ("100 sqm", None),  # a rate for a hundred: never taken as one for each
        ("per 100 sqm", None),
        ("per litre", None),
        ("per", None),
    ],
)
def test_units_as_rates_are_written(written, unit):
    assert normal_unit(written) == unit
