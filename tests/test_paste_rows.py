"""Rows pasted from Excel, as the page reads them (js/clipboard.js, run by Node): the cells of the
clipboard's text, lengths in metres or millimetres, units as tenders write them, and which column
is which. What is not understood stays as written, to be marked; nothing is guessed at or dropped.
The panel itself is tested in test_e2e.py."""

import json
import shutil
import subprocess

import pytest

from buildmetric import boq
from tests.frontend import STATIC

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")

_COLUMNS = """
const LEVELS = [["GF", "GF – Ground floor", "GF"], ["FF", "FF – First floor", "FF"]];
const ROOM_KINDS = {
  group: "Rooms", options: [["flooring", "Flooring"], ["wall_paint", "Wall paint"]],
};
const level = { key: "level", label: "Level", type: "select", options: () => LEVELS };
const mm = (key, label) => ({ key, label, type: "int", num: true });
const text = (key, label, type) => ({ key, label, type });
const figure = (v) => (/^-?\\d+(\\.\\d+)?$/.test(v) ? Number(v) : v);
const nos = { key: "nos", label: "Nos", num: true, parse: figure };
const about = text("description", "Description", "long");
const LINES = [
  level, about, nos, mm("length_mm", "L (mm)"), mm("breadth_mm", "B (mm)"),
  mm("height_mm", "H (mm)"), text("group", "Group"), text("note", "Note", "long"),
];
const BOQ = [
  text("code", "BOQ no."), about,
  { key: "unit", label: "Unit", type: "select", options: ["Sqm", "Cum", "Nos"], paste: c.unitOf },
  { key: "calculator", label: "Calculator", type: "select", options: [ROOM_KINDS] },
  text("finish", "Finish key"), text("review_note", "Review note", "long"),
];
const ROOMS = [
  text("id", "Id"), level, text("name", "Name"), mm("length_mm", "L (mm)"),
  mm("breadth_mm", "B (mm)"), mm("count", "Count"),
];
const WALLS = [
  text("id", "Id"), level, about, mm("length_mm", "Length (mm)"),
  mm("thickness_mm", "Thickness (mm)"), mm("height_mm", "Height (mm)"),
  text("material", "Material"), mm("count", "Count"),
];
"""


_ANSWER = """
import { createInterface } from "node:readline";
for await (const line of createInterface({ input: process.stdin })) {
  let answer;
  try {
    answer = { value: eval(JSON.parse(line)) };
  } catch (e) {
    answer = { error: String(e) };
  }
  console.log(JSON.stringify(answer));
}
"""


@pytest.fixture(scope="module")
def js():
    """What an expression gives in Node, ``c`` being the module: one Node for all the tests."""
    url = (STATIC / "js" / "clipboard.js").as_uri()
    script = f"import * as c from {json.dumps(url)};\n{_COLUMNS}\n{_ANSWER}"
    with subprocess.Popen(
        ["node", "--input-type=module", "-e", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as node:

        def ask(expression: str):
            node.stdin.write(json.dumps(expression) + "\n")
            node.stdin.flush()
            answer = json.loads(node.stdout.readline() or '{"error": "Node stopped"}')
            assert "error" not in answer, (expression, answer["error"])
            return answer["value"]

        yield ask
        node.stdin.close()


def test_the_cells_of_what_excel_copies(js):
    def rows(text: str) -> list[list[str]]:
        return js(f"c.clipboardRows({json.dumps(text)})")

    # Tabs between cells, a line break after each row, the last one too.
    assert rows("a\tb\r\nc\t\r\n") == [["a", "b"], ["c", ""]]
    # A cell with a line break of its own comes in quotes, its quotes doubled.
    assert rows('1.1\t"Tiles 1\'0"" wide,\nas directed"\tSqm\n') == [
        ["1.1", "Tiles 1'0\" wide,\nas directed", "Sqm"]
    ]
    # Quotes that are the cell's own text: not a quoted cell, and never the rest of the paste.
    assert rows('"A" class bricks\tCum\n9" wall\tCum') == [
        ['"A" class bricks', "Cum"],
        ['9" wall', "Cum"],
    ]
    assert rows('"open\tx\ny\tz') == [['"open', "x"], ["y", "z"]]
    # Blank rows are left out, short ones filled up, columns blank throughout dropped at the end.
    assert rows("a\tb\tc\t\t\n\t\t\t\t\nd\n") == [["a", "b", "c"], ["d", "", ""]]
    assert rows(" \n\t\n") == []


def test_lengths_become_whole_millimetres_without_arithmetic_on_floats(js):
    cases = {
        # metres: the decimal point moves three places
        ("5.7", "m"): 5700,
        ("5.70", "m"): 5700,
        ("0.23", "m"): 230,
        (".115", "m"): 115,
        ("4", "m"): 4000,
        ("1.005", "m"): 1005,  # 1.005 * 1000 is 1004.9999999999999 as a float
        ("5.7000", "m"): 5700,
        ("5.7005", "m"): None,  # half a millimetre: not a whole number, not rounded
        ("5700", "m"): None,  # 5.7 km: this cell is not in metres
        # millimetres
        ("5700", "mm"): 5700,
        ("5,700", "mm"): 5700,
        ("1,00,000", "mm"): 100000,
        ("5700.00", "mm"): 5700,
        ("12.5", "mm"): None,
        ("5,7", "mm"): None,  # a decimal comma, or a slip: not read as 57
        # a cell that says its own unit is taken at its word
        ("230 mm", "m"): 230,
        ("5.7 m", "mm"): 5700,
        ("3.2 mtr.", "mm"): 3200,
        ("12'6\"", "m"): None,
        ("-5.7", "m"): None,
        ("", "m"): None,
        ("L", "m"): None,
    }
    asked = json.dumps([list(k) for k in cases])
    got = js(
        f"{asked}.map(([t, u]) => c.readCell(LINES[3], t, u)).map((x) => (x.ok ? x.value : null))"
    )
    assert got == list(cases.values())


def test_units_are_read_as_the_boq_import_reads_them(js):
    words = list(boq._UNITS)
    assert js(f"{json.dumps(words)}.map((w) => c.unitOf(w))") == [boq._UNITS[w] for w in words]
    rates = ["per sqm", "Per Kg.", "per 100 sqm", "100 sqm", "per"]
    assert js(f"{json.dumps(rates)}.map((w) => c.unitOf(w) ?? null)") == [
        boq.normal_unit(w) for w in rates
    ] == ["Sqm", "Kg", None, None, None]  # fmt: skip
    others = '["Sq. Mtr.", "CUM", "No.", "R.M.", "m²", "Sft", "120.5"]'
    assert js(f"{others}.map((w) => c.unitOf(w) ?? null)") == [
        "Sqm", "Cum", "Nos", "Rmt", "Sqm", None, None,
    ]  # fmt: skip


@pytest.fixture
def guess(js):
    """The columns guessed for a paste, by key (None: left out), whether the first row is
    headings, and what the lengths are in."""
    return lambda columns, text, at="null": js(
        f"((g) => [g.columns.map((x) => x?.key ?? null), g.headings, g.unit])"
        f"(c.guess({columns}, c.clipboardRows({json.dumps(text)}), {at}))"
    )


def test_columns_are_found_by_their_headings(guess):
    measured = (
        "Sl. No.\tParticulars\tNos.\tL\tB\tH/D\tQty\tRemarks\n1\tHall\t2\t5.70\t3.20\t\t36.48\tok"
    )
    assert guess("LINES", measured) == [
        [None, "description", "nos", "length_mm", "breadth_mm", "height_mm", None, "note"],
        True,
        "m",
    ]  # the quantity is not taken: BuildMetric computes it
    tender = (
        "S.No.\tDSR Code\tDescription of Item\tQty\tUnit\tRate\tAmount\n"
        "1\t11.41\tTiles\t120.5\tSqm\t900\t108450"
    )
    assert guess("BOQ", tender)[:2] == [
        [None, "code", "description", None, "unit", None, None],
        True,
    ]  # neither are rates and amounts, and the serial number gives way to the item's
    assert guess("BOQ", "S.No.\tDescription\tUnit\n1\tTiles\tSqm")[0][0] == "code"
    walls = (
        "Wall No.\tFloor\tDescription\tLength (mm)\tWidth\tHeight\tNo.\n"
        "W1\tGF\tOuter\t5700\t230\t3000\t1"
    )
    assert guess("WALLS", walls) == [
        ["id", "level", "description", "length_mm", "thickness_mm", "height_mm", "count"],
        True,
        "mm",
    ]
    # Whole metres: nothing in the figures says so, the heading does.
    assert guess("ROOMS", "Room\tLength (m)\tWidth (m)\nHall\t120\t100")[2] == "m"


def test_columns_without_headings_go_by_order_and_by_what_is_in_them(guess):
    assert guess("LINES", "Hall\t2\t5.7\t\t3.2\nRoom\t1\t4\t\t3") == [
        ["description", "nos", "length_mm", "breadth_mm", "height_mm"],
        False,
        "m",
    ]
    # The level comes first where it is there, and an id only where the cells look like ids.
    assert guess("LINES", "Ground floor\tHall\t2\nff\tRoom\t1")[0] == [
        "level",
        "description",
        "nos",
    ]
    assert guess("ROOMS", "Master bed\t3600\t4200\nHall\t5700\t4000") == [
        ["name", "length_mm", "breadth_mm"],
        False,
        "mm",
    ]
    assert guess("ROOMS", "R-101\tGF\tHall\t5700\t4000\t2")[0] == [
        "id", "level", "name", "length_mm", "breadth_mm", "count",
    ]  # fmt: skip
    # A quantity, a rate and an amount fit no column of the BOQ items: left out.
    assert guess("BOQ", "1.1\tTiles\t120.5\tSq.m\t900\t108450")[0] == [
        "code", "description", None, "unit", None, None,
    ]  # fmt: skip
    # Whole small figures are metres (5 x 4 x 3), larger ones millimetres.
    assert guess("LINES", "Hall\t1\t5\t4\t3")[2] == "m"
    assert guess("LINES", "Hall\t1\t5700\t230\t3000")[2] == "mm"
    # Pasted into a cell: from that cell's column on.
    assert guess("LINES", "5.7\t3.2\n4\t3", '"length_mm"')[0] == ["length_mm", "breadth_mm"]


def test_a_cell_is_read_or_kept_as_written(js):
    def read(column: str, text: str, unit: str = "mm"):
        cell = f"c.readCell({column}, {json.dumps(text)}, '{unit}')"
        return js(f"((r) => [r.value ?? null, r.ok])({cell})")

    level = "LINES[0]"
    assert read(level, "gf") == ["GF", True]
    assert read(level, "Ground Floor") == ["GF", True]
    assert read(level, "Terrace") == ["Terrace", False]  # kept, to be marked: never another level
    assert read("BOQ[3]", "wall paint") == ["wall_paint", True]
    assert read("BOQ[2]", "Sq.M.") == ["Sqm", True]
    assert read("BOQ[2]", "Sft") == ["Sft", False]
    assert read("LINES[2]", "-2") == [-2, True]
    assert read("LINES[2]", "1,200") == [1200, True]
    assert read("LINES[2]", "2 x 4") == ["2 x 4", False]
    assert read("ROOMS[5]", "3.00") == [3, True]  # a count shown with decimals
    assert read("ROOMS[5]", "2.5") == ["2.5", False]
    # A blank, or the dash a sheet shows for nothing: not filled in, never 0.
    for nothing in ("", "  ", "-", "–", "nil"):
        assert read("LINES[3]", nothing) == [None, True]
    # Kept with the unit it was read in, so that it cannot pass for millimetres.
    assert read("LINES[3]", "5700", "m") == ["5700 m", False]
    assert read("LINES[1]", "Hall\nand  lobby") == ["Hall and lobby", True]
