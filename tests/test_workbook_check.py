"""The tests' own Excel (``workbook_check``) matches SUMIFS criteria as Excel does: text that looks
like a number, a date or a pattern is not compared as text (audit finding 2). Each expected value
is what Microsoft Excel 16.0 gave for the same two text cells."""

import pytest
from openpyxl import Workbook

from tests.workbook_check import excel_eval

#: Cell text, criterion text, whether SUMIFS counts the row, whether EXACT does.
IN_EXCEL = [
    ("1.10", "1.1", 1, 0),
    ("1.1", "1.10", 1, 0),
    ("2.0", "2", 1, 0),
    ("01", "1", 1, 0),
    ("1", "1.", 1, 0),
    ("1e2", "100", 1, 0),
    ("1,000", "1000", 1, 0),
    ("10%", "0.1", 1, 0),
    (" 1.1", "1.1", 1, 0),
    ("1.1 ", "1.1", 1, 0),
    ("+1", "1", 1, 0),
    ("(1)", "-1", 1, 0),
    ("(1)", "(1)", 1, 1),
    ("0.10", ".1", 1, 0),
    ("1-2", "01-02", 1, 0),  # both read as a date
    ("1-2", "1/2", 1, 0),
    ("1/2", "1/2", 1, 1),
    ("1:30", "01:30", 1, 0),
    ("1.1.1", "1.1.01", 0, 0),
    ("1.1a", "1.1A", 1, 0),
    ("GF", "gf", 1, 0),
    ("1.1", "1.1*", 1, 0),
    ("1.15", "1.1*", 1, 0),
    ("1.1*", "1.1*", 1, 1),
    ("1.1x", "1.1?", 1, 0),
    ("1.1?", "1.1~?", 1, 0),
    ("1.1x", "1.1~?", 0, 0),
    ("=1", "=1", 0, 1),
    ("1", "=1", 1, 0),
    ("5", ">3", 0, 0),
    (">3", ">3", 0, 1),
    ("5", "<>3", 1, 0),
    ("abc", "<>3", 1, 0),
    ("Rs 5", "5", 0, 0),
    ("true", "TRUE", 0, 0),
    ("1d2", "100", 0, 0),
    ("A", "A*", 1, 0),
]


@pytest.mark.parametrize(("cell", "criterion", "sumifs", "exact"), IN_EXCEL)
def test_criteria_match_as_in_excel(cell, criterion, sumifs, exact):
    ws = Workbook().active
    ws["A1"], ws["B1"], ws["C1"] = cell, criterion, 1
    ws["A1"].data_type = ws["B1"].data_type = "s"  # "=1" is a text here, not a formula
    assert excel_eval("=SUMIFS($C:$C,$A:$A,$B1)", ws) == sumifs
    literal = criterion.replace('"', '""')
    assert excel_eval(f'=SUMIFS($C:$C,$A:$A,"{literal}")', ws) == sumifs
    both = "=SUMPRODUCT(EXACT($A$1:$A$1,$B1)*EXACT($A$1:$A$1,$B1),$C$1:$C$1)"
    assert excel_eval(both, ws) == exact


def test_a_text_among_the_quantities_counts_as_nothing():
    """A line without a quantity says MISSING: SUMIFS and SUMPRODUCT pass over it, as in Excel."""
    ws = Workbook().active
    for r, (code, qty) in enumerate([("1.1", 2.5), ("1.1", "MISSING"), ("1.10", 4), (None, 9)], 1):
        ws.cell(r, 1, code)
        ws.cell(r, 3, qty)
    ws["B1"] = "1.1"
    assert excel_eval("=SUMIFS($C:$C,$A:$A,$B1)", ws) == 6.5
    exact = '=SUMPRODUCT(EXACT($A$1:$A$4,$B1)*EXACT($A$1:$A$4,"1.1"),$C$1:$C$4)'
    assert excel_eval(exact, ws) == 2.5
