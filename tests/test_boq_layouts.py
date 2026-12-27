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
        ("per litre", "Litre"),
        ("per 1000 nos", "1000 Nos"),  # a unit of its own: bricks are bought by the thousand
        ("per 100 nos", None),
        ("per", None),
    ],
)
def test_units_as_rates_are_written(written, unit):
    assert normal_unit(written) == unit


# -- parts of an item: the item's own text comes with them -----------------------------------------


def read(rows, **kw):
    return read_boq(book(rows, **kw), "boq.xlsx")


def test_the_parts_of_an_e_tender_item_say_what_they_are_parts_of():
    found = read_boq(book(E_TENDER, TWO_DECIMALS), "BOQ_1.xlsx")
    assert [(r.code, r.description) for r in found.rows] == [
        ("1.01", "Earth work in excavation by mechanical means over areas: All kinds of soil"),
        ("2.01", "Cement plaster of mix 1:6 (1 cement : 6 fine sand): 12 mm thick"),
        (
            "2.10",
            "Cement plaster of mix 1:6 (1 cement : 6 fine sand): 15 mm thick on the rough side",
        ),
        ("3", "Mirror polishing"),
    ]
    assert [(r.own, r.part_of) for r in found.rows] == [
        ("All kinds of soil", "1"),
        ("12 mm thick", "2"),
        ("15 mm thick on the rough side", "2"),
        (None, None),
    ]
    # The text is in the description: it is no heading as well, and no line was skipped.
    assert [r.heading for r in found.rows] == [None] * 4
    assert found.skipped_headings == 0
    assert (
        "3 item(s) are parts of an item above them, whose text is put before theirs." in found.notes
    )


def test_parts_of_parts_and_the_heads_of_a_schedule():
    rows = [
        HEAD,
        ["13", "FINISHING", None, None],
        ["13.1", "12 mm cement plaster of mix :", None, None],
        ["13.1.1", "1:4 (1 cement : 4 fine sand)", "sqm", 10],
        ["13.1.2", "1:6 (1 cement : 6 fine sand)", "sqm", 20],
        ["13.10", "Neat cement punning", "sqm", 30],  # not a part of 13.1
        ["14", "Sub Head: Repairs to buildings", None, None],
        ["14.1", "Repairs to plaster", None, None],
        ["14.1.1", "With cement mortar", None, None],
        ["14.1.1.1", "1:4", "sqm", 5],
    ]
    found = read(rows)
    assert [(r.code, r.description, r.heading) for r in found.rows] == [
        ("13.1.1", "12 mm cement plaster of mix: 1:4 (1 cement : 4 fine sand)", "FINISHING"),
        ("13.1.2", "12 mm cement plaster of mix: 1:6 (1 cement : 6 fine sand)", "FINISHING"),
        ("13.10", "Neat cement punning", "FINISHING"),
        (
            "14.1.1.1",
            "Repairs to plaster: With cement mortar: 1:4",
            "Sub Head: Repairs to buildings",
        ),
    ]
    assert found.rows[3].part_of == "14.1.1"
    assert found.skipped_headings == 2  # the two heads


def test_lettered_parts_get_the_number_of_their_item():
    rows = [
        HEAD,
        ["5.1", "Reinforced cement concrete M25 in:", None, None],
        ["(a)", "Foundations", "cum", 10],
        ["(b)", "Walls", "cum", 20],
        ["5.2", "Centering and shuttering for:", None, None],
        ["a)", "Foundations", "sqm", 30],
        ["b)", "Slabs:", None, None],
        ["i)", "Up to 3.5 m high", "sqm", 40],
        ["ii)", "Above 3.5 m", "sqm", 50],
        ["c)", "Stairs", "sqm", 60],
    ]
    found = read(rows)
    assert [(r.code, r.description) for r in found.rows] == [
        ("5.1(a)", "Reinforced cement concrete M25 in: Foundations"),
        ("5.1(b)", "Reinforced cement concrete M25 in: Walls"),
        ("5.2(a)", "Centering and shuttering for: Foundations"),
        ("5.2(b)(i)", "Centering and shuttering for: Slabs: Up to 3.5 m high"),
        ("5.2(b)(ii)", "Centering and shuttering for: Slabs: Above 3.5 m"),
        ("5.2(c)", "Centering and shuttering for: Stairs"),
    ]
    assert not any(r.clash for r in found.rows)


def test_a_description_over_several_rows_is_one_item():
    rows = [
        HEAD,
        ["5.1", "Providing and laying in position specified grade of", None, None],
        [None, "reinforced cement concrete, excluding the cost of", None, None],
        [None, "Centering, shuttering, finishing and reinforcement", "cum", 40],
        ["5.2", "Damp proof course 40 mm thick", "sqm", 8],
        [None, "with a coat of bitumen over it", None, None],
        ["5.3", "Curing", "sqm", 9],
    ]
    found = read(rows)
    assert [(r.code, r.description, r.qty) for r in found.rows] == [
        (
            "5.1",
            "Providing and laying in position specified grade of reinforced cement concrete, "
            "excluding the cost of Centering, shuttering, finishing and reinforcement",
            D(40),
        ),
        ("5.2", "Damp proof course 40 mm thick with a coat of bitumen over it", D(8)),
        ("5.3", "Curing", D(9)),
    ]
    assert found.rows[0].part_of is None
    assert found.skipped_headings == 0


def test_parts_without_numbers_say_whose_they_are():
    rows = [
        HEAD,
        ["7", "Cement plaster 1:6", None, None],
        [None, "12 mm thick", "sqm", 10],
        [None, "15 mm thick", "sqm", 20],
        ["8", "Cement plaster 1:4", None, None],
        [None, "12 mm thick", "sqm", 30],
        [None, "15 mm thick", "sqm", 40],
    ]
    found = read(rows)
    assert [(r.code, r.part_of, r.description) for r in found.rows] == [
        (None, "7", "Cement plaster 1:6: 12 mm thick"),
        (None, "7", "Cement plaster 1:6: 15 mm thick"),
        (None, "8", "Cement plaster 1:4: 12 mm thick"),
        (None, "8", "Cement plaster 1:4: 15 mm thick"),
    ]
    assert found.repeats == 0


def test_a_list_without_any_numbers_keeps_the_text_above_its_parts():
    rows = [
        ["Description", "Unit"],
        ["Cement plaster 1:6", None],
        ["12 mm thick", "sqm"],
        ["Cement plaster 1:4", None],
        ["12 mm thick", "sqm"],
    ]
    found = read(rows)  # the two were one item, the second dropped as a repeat of the first
    assert [r.description for r in found.rows] == [
        "Cement plaster 1:6: 12 mm thick",
        "Cement plaster 1:4: 12 mm thick",
    ]


def test_the_lines_of_a_measurement_sheet_are_not_the_text_of_an_item():
    rows = [
        ["Item No.", "Description", "Nos", "Length", "Quantity", "Unit"],
        ["5.1", "Tile flooring", None, None, None, None],
        [None, "Room 1", 1, 3.6, 11.52, None],
        [None, "Room 2", 1, 4.0, 12.8, None],
        [None, "Total", None, None, 24.32, "Sqm"],
        ["5.2", "Skirting", None, None, None, "Rmt"],
        [None, "Same as item 5.1", 1, 4.0, 4.0, "Rmt"],
    ]
    found = read(rows)
    assert [(r.code, r.part_of, r.description) for r in found.rows] == [
        (None, None, "Total"),
        ("5.2", None, "Skirting"),
        (None, None, "Same as item 5.1"),
    ]


def test_an_abstract_that_gives_only_the_parts_words_repeats_the_item():
    boq = [
        HEAD,
        ["13.1", "Cement plaster of mix 1:6", None, None],
        ["13.1.1", "12 mm thick", "sqm", 10],
    ]
    workbook = openpyxl.load_workbook(io.BytesIO(book(boq, name="BOQ")))
    for title, rows in {"Abstract": [HEAD, boq[2]], "Bill": boq}.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    workbook.save(out)
    found = read_boq(out.getvalue(), "boq.xlsx")
    assert [(r.sheet, r.code) for r in found.rows] == [("BOQ", "13.1.1")]
    assert found.repeats == 2


def test_numbered_lines_that_give_no_item_are_named():
    rows = [
        HEAD,
        ["1", "Kota stone flooring", None, None],  # its unit was forgotten, and its quantity
        ["2", "Marble flooring", None, 25],  # its unit was forgotten
        ["3", "Skirting", "rmt", 10],
        ["4", "EARTH WORK", None, None],
        ["4.1", "Excavation", "cum", 5],
    ]
    found = read(rows)
    assert [(r.code, r.unit, r.unit_text, r.qty) for r in found.rows] == [
        ("2", None, None, D(25)),
        ("3", "Rmt", "rmt", D(10)),
        ("4.1", "Cum", "cum", D(5)),
    ]
    assert "No unit in the file (choose it by hand): item 2." in found.notes
    assert (
        "Left out, with neither a unit nor parts below them: item 1. Add them by hand if they are "
        "items." in found.notes
    )


def codes(rows):
    return [(r.code, r.description) for r in read(rows).rows]


def test_letters_within_letters():
    rows = [
        HEAD,
        ["5.2", "Shuttering for", None, None],
        ["b)", "Slabs", None, None],
        ["i)", "Flat", None, None],
        ["(a)", "Up to 3.5 m", None, None],
        ["c)", "Stairs", "sqm", 60],
        ["5.3", "Curing", "sqm", 1],
        ["a)", "Extra", "sqm", 1],  # below an item, not below a text: whose it is, is not known
    ]
    assert codes(rows) == [
        ("5.2(c)", "Shuttering for: Stairs"),
        ("5.3", "Curing"),
        ("a)", "Extra"),
    ]


def test_letters_below_a_text_without_a_number():
    rows = [
        HEAD,
        [None, "Cement plaster in", None, None],
        ["a)", "Rooms", "sqm", 1],
        ["b)", "Lobbies", "sqm", 1],
    ]
    assert codes(rows) == [("a)", "Cement plaster in: Rooms"), ("b)", "Cement plaster in: Lobbies")]


def test_a_note_is_nobodys_item():
    rows = [
        HEAD,
        ["6", "Brick work", None, None],
        ["6.1", "In foundations", "cum", 1],
        [None, "Note: the rate is for all heights", None, None],
        ["6.2", "In walls", "cum", 1],
        [None, "Note: the rate includes scaffolding", None, None],
        [None, "Loose line", "cum", 1],
    ]
    assert codes(rows) == [
        ("6.1", "Brick work: In foundations"),
        ("6.2", "Brick work: In walls"),
        (None, "Loose line"),
    ]


@pytest.mark.parametrize(
    ("text", "head"),
    [
        ("EARTH WORK", True),
        ("Sub Head: Finishing", True),
        ("Sub-head No. 4 Concrete", True),
        ("Part A", True),
        ("Schedule II - Civil works", True),
        ("Part replacement of damaged plaster in patches", False),
        ("Schedule 40 pipes of galvanised iron", False),
        ("Earth work", False),  # it may say what its parts are: kept
        ("RCC M25 IN FOUNDATIONS", False),
    ],
)
def test_what_is_a_head_of_the_schedule_and_what_the_text_of_an_item(text, head):
    rows = [HEAD, ["1", text, None, None], ["1.1", "Part one", "sqm", 1]]
    row = read(rows).rows[0]
    assert (row.heading, row.description) == (
        (text, "Part one") if head else (None, f"{text}: Part one")
    )


def test_in_a_sheet_typed_in_capitals_capitals_say_nothing():
    rows = [
        HEAD,
        ["1", "DAMP PROOF COURSE IN CEMENT CONCRETE", None, None],
        ["1.1", "40 MM THICK", "sqm", 1],
        ["1.2", "50 MM THICK", "sqm", 1],
    ]
    assert codes(rows) == [
        ("1.1", "DAMP PROOF COURSE IN CEMENT CONCRETE: 40 MM THICK"),
        ("1.2", "DAMP PROOF COURSE IN CEMENT CONCRETE: 50 MM THICK"),
    ]


def test_parts_of_one_item_that_are_over_several_rows_themselves():
    rows = [
        HEAD,
        ["13", "Cement plaster", None, None],
        ["13.1", "12 mm thick of mix 1:6 on the", None, None],
        [None, "Fair side of walls.", "sqm", 1],
        ["13.2", "15 mm thick", "sqm", 1],
    ]
    found = read(rows)
    assert [(r.code, r.description, r.own, r.part_of) for r in found.rows] == [
        (
            "13.1",
            "Cement plaster: 12 mm thick of mix 1:6 on the Fair side of walls.",
            "12 mm thick of mix 1:6 on the Fair side of walls.",
            "13",
        ),
        ("13.2", "Cement plaster: 15 mm thick", "15 mm thick", "13"),
    ]


# -- old .xls files --------------------------------------------------------------------------------

OLD_EXCEL = bytes.fromhex("d0cf11e0a1b11ae1") + bytes(512)


@pytest.mark.parametrize("name", ["BOQ_1234.xls", "BOQ_1234.XLS", "renamed.xlsx", "macro.xlsm"])
def test_an_old_excel_file_is_refused_in_plain_words(name):
    with pytest.raises(ValueError) as refused:
        read_boq(OLD_EXCEL, name)
    said = str(refused.value)
    assert "old Excel format (.xls)" in said and "Save As" in said and ".xlsx" in said
    # A new workbook with a password starts alike: then that may be why.
    assert ("or protected by a password" in said) == (not name.lower().endswith(".xls"))


def test_an_xls_that_is_a_new_workbook_inside_is_read():
    # Some portals name every download .xls.
    data = book([HEAD, ["1", "Plaster", "sqm", 1]])
    assert [r.code for r in read_boq(data, "BOQ_1.xls").rows] == ["1"]


def test_an_xls_that_is_a_web_page_inside_says_so():
    page = b"<html><body><table><tr><td>Item No.</td></tr></table></body></html>"
    with pytest.raises(ValueError, match=r"is a web page.*Save As"):
        read_boq(page, "BOQ_1.xls")


@pytest.mark.parametrize("name", ["boq.pdf", "boq.ods", "boq"])
def test_other_files_say_what_can_be_read(name):
    with pytest.raises(ValueError, match=r"upload the file as \.xlsx or \.csv"):
        read_boq(b"%PDF-1.7", name)
