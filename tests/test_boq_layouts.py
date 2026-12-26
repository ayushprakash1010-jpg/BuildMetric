"""BOQ files as departments and tender portals issue them (every text invented): the item numbers
exactly as the sheet shows them, sub-items with the text of their item, old .xls files."""

import io
from datetime import datetime
from decimal import Decimal as D

import openpyxl
import pytest

from buildmetric.boq import read_boq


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
