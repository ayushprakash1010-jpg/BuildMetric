"""Reading BOQ items (number, description, unit) from a spreadsheet the department issued.

The item list is read for a project's BOQ items: which calculator measures each item is decided
by a human (optionally from an AI suggestion). Where the sheet has them, each item's quantity,
rate and amount are read too, exactly as written (for an estimate's agreement): a cell that is
not a number is kept as text, never guessed, and nothing is computed here.
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal, InvalidOperation
from itertools import pairwise, zip_longest
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

_UNITS = {
    "sqm": "Sqm", "sq.m": "Sqm", "sq m": "Sqm", "m2": "Sqm", "sqmt": "Sqm", "sq.mt": "Sqm",
    "sq.mtr": "Sqm", "sqmtr": "Sqm", "sq.meter": "Sqm", "sq.metre": "Sqm", "sq meter": "Sqm",
    "sq metre": "Sqm", "square metre": "Sqm", "square meter": "Sqm",
    "cum": "Cum", "cu.m": "Cum", "cu m": "Cum", "m3": "Cum", "cumt": "Cum", "cu.mt": "Cum",
    "cu.mtr": "Cum", "cumtr": "Cum", "cu.meter": "Cum", "cu.metre": "Cum",
    "cubic metre": "Cum", "cubic meter": "Cum",
    "rmt": "Rmt", "rm": "Rmt", "r.m": "Rmt", "r.mt": "Rmt", "rmtr": "Rmt", "running metre": "Rmt",
    "r.metre": "Rmt", "r.meter": "Rmt", "r.mtr": "Rmt",
    "running meter": "Rmt", "metre": "Rmt", "meter": "Rmt", "metres": "Rmt", "meters": "Rmt",
    "mtr": "Rmt", "mtrs": "Rmt", "m": "Rmt",
    "nos": "Nos", "no": "Nos", "no's": "Nos", "each": "Nos", "number": "Nos", "numbers": "Nos",
    "kg": "Kg", "kgs": "Kg", "kilogram": "Kg", "kilograms": "Kg",
    # In Indian estimates "MT" is the metric tonne (reinforcement), never the metre.
    "mt": "MT", "m.t": "MT", "mts": "MT", "tonne": "MT", "tonnes": "MT", "metric tonne": "MT",
    "metric tonnes": "MT", "metric ton": "MT", "metric tons": "MT",
    # The metric quintal (100 kg), as Indian schedules write it.
    "qtl": "Quintal", "qtls": "Quintal", "quintal": "Quintal", "quintals": "Quintal",
    "qntl": "Quintal", "qntls": "Quintal",
}  # fmt: skip

_DESCRIPTION = re.compile(r"description|particulars|item of work|name of item", re.I)
_UNIT = re.compile(r"^\s*units?\.?\s*$", re.I)
#: The item-number column: "Item No.", "BOQ No.", "Agr. No." (agreement), "Code", "DSR".
_CODE = re.compile(r"item\s*no|boq\.?\s*no|agr\.?\s*no|agreement|^\s*item\s*$|code|dsr", re.I)
#: Serial-number columns ("Sl. No."): the item number only when no column above has any.
_SERIAL = re.compile(r"s\.?\s*no|sl\.?\s*no|serial|^\s*no\.?\s*$", re.I)
#: What an e-tender portal writes in "Item Code / Make": a count of the sheet's lines, no number
#: of the department's.
_LINE_COUNT = re.compile(r"item\s*\d+", re.I)
_MAKE = re.compile(r"\bmake\b|\bbrand\b", re.I)
_HEADER_SEARCH_ROWS = 40
#: Quantity, rate and amount columns ("Qty", "BOQ Qty", "Agreement Quantity", "Rate (Rs.)",
#: "Amount").
_FIGURES = {
    "qty": re.compile(r"\bqty\b|\bqnty\b|quantit", re.I),
    "rate": re.compile(r"\brate\b", re.I),
    "amount": re.compile(r"\bamount\b|\bamt\b", re.I),
}
#: Columns of other figures than the agreement's (executed, revised, a bill's, in words): never
#: read as the agreement's quantity, rate or amount.
_NOT_AGREEMENT = re.compile(
    r"execut|revised|excess|saving|deviat|up\s*to|previous|present|this\s+bill|since|"
    r"cumulative|actual|balance|words",
    re.I,
)
#: The agreement's (tendered) figures, preferred where a sheet has several columns of a kind.
_AGREEMENT = re.compile(r"agreement|\bagr\b|agr\.|tender|quoted|\bboq\b|estimated|sanction", re.I)
#: The original technical sanction's figures, preferred when importing Original T.S.
_ORIGINAL = re.compile(
    r"orig(?:i|o)?nal|technical\s*sanction|\bt\.?\s*s\.?\b|sanction(?:ed)?", re.I
)
#: Columns never read as Original T.S. figures (the agreement's, executed or revised columns).
_NOT_ORIGINAL = re.compile(
    r"agreement|\bagr\b|agr\.|tender|quoted|\bboq\b|execut|revised|excess|saving|deviat|up\s*to|"
    r"previous|present|this\s+bill|since|cumulative|actual|balance|words",
    re.I,
)
#: Cells that mean "nothing here" in a figures column.
_BLANK = frozenset({"-", "--", "\u2013", "\u2014", "nil"})
_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
#: What of a cell's number format prints nothing: a colour, language or condition in brackets, and
#: the space left for a bracket ("_)").
_UNPRINTED = re.compile(r"\[[^\]]*\]|_.")
#: A format of a plain number with so many decimals: "0.00", "#,##0.0".
_DECIMALS = re.compile(r"[#0,]*0\.(0+)")


class ShownNumber(float):
    """A number of a spreadsheet whose cell shows it with trailing zeros (13.1 as "13.10"): as an
    item number those zeros count, for the number itself they do not."""

    shown: str


class BoqRow(BaseModel):
    code: str | None
    description: str
    unit: str | None
    unit_text: str | None
    row: int
    sheet: str | None = None
    #: An earlier row has this item number with another description; only one can be added.
    clash: bool = False
    #: The quantity, rate and amount as the file states them (None: no such column, or a blank
    #: cell). Read exactly: a spreadsheet number to the 15 significant digits Excel shows.
    qty: Decimal | None = None
    rate: Decimal | None = None
    amount: Decimal | None = None
    #: The cell's text where a quantity, rate or amount column holds something that is not a
    #: number ("L.S.", "as per actual"): it is not read as a figure.
    qty_text: str | None = None
    rate_text: str | None = None
    amount_text: str | None = None
    #: The heading line (a description without a unit) last met above the item on its sheet.
    heading: str | None = None


class BoqImport(BaseModel):
    rows: list[BoqRow]
    #: Sheets that items were read from, in workbook order.
    sheets: list[str]
    #: Every sheet with Description and Unit columns, read or left out, in workbook order.
    available: list[str] = Field(default_factory=list)
    #: Sheets with those columns that were left out by choice.
    left_out: list[str] = Field(default_factory=list)
    skipped_headings: int
    #: Rows that repeated an item already read (an abstract or a measurement sheet listing the
    #: same items as the BOQ): read once.
    repeats: int
    notes: list[str]
    #: Some sheet read has a quantity, rate or amount column.
    figures: bool = False


def normal_unit(unit: Any) -> str | None:
    """'sq.m' -> 'Sqm', 'Cu.M.' -> 'Cum', 'No.' -> 'Nos'; None if not recognised."""
    if unit is None:
        return None
    text = " ".join(str(unit).strip().lower().split()).rstrip(".")
    text = re.sub(r"\.\s+", ".", text)  # "sq. mtr" -> "sq.mtr"
    return _UNITS.get(text.removeprefix("per "))  # a rate "per sqm"; never "per 100 sqm"


def read_boq(
    data: bytes,
    filename: str,
    only: list[str] | None = None,
    *,
    mode: Literal["agreement", "original"] = "agreement",
) -> BoqImport:
    """BOQ items from every sheet that has Description and Unit columns (or only from the
    sheets named in ``only``). An item met again (the same number and description on a later
    sheet or row) is read once; an item number used with two descriptions is kept twice and
    flagged, for a human to choose."""
    out: list[BoqRow] = []
    sheets: list[str] = []
    available: list[str] = []
    left_out: list[str] = []
    headings = repeats = 0
    header_found = False
    by_code: dict[str, str] = {}
    descriptions: set[str] = set()
    column_notes: list[str] = []
    figures = False
    for sheet, cells in read_sheets(data, filename):
        found = _from_rows(cells, sheet, mode=mode)
        if found is None:
            continue
        if sheet is not None:
            available.append(sheet)
            if only is not None and sheet not in only:
                left_out.append(sheet)
                continue
        header_found = True
        rows, skipped, header = found
        headings += skipped
        figures = figures or any(key in header.read for key in _FIGURES)
        column_notes += header.notes(sheet)
        fresh = 0
        for row in rows:
            key = row.description.casefold()
            seen = by_code.get(row.code) == key if row.code else key in descriptions
            if seen:
                repeats += 1
                continue
            if row.code in by_code:
                row.clash = True
            elif row.code:
                by_code[row.code] = key
            descriptions.add(key)
            out.append(row)
            fresh += 1
        if fresh and sheet is not None:
            sheets.append(sheet)
    if not header_found:
        if left_out:
            raise ValueError("choose at least one sheet to read the items from")
        raise ValueError("no header row with Description and Unit columns was found on any sheet")
    notes = _notes(out, sheets, repeats) + column_notes
    if left_out:
        notes.insert(0, f"Sheets left out by choice: {', '.join(left_out)}.")
    return BoqImport(
        rows=out,
        sheets=sheets,
        available=available,
        left_out=left_out,
        skipped_headings=headings,
        repeats=repeats,
        notes=notes,
        figures=figures,
    )


def _notes(rows: list[BoqRow], sheets: list[str], repeats: int) -> list[str]:
    notes = []
    if len(sheets) > 1:
        notes.append(f"Items were read from sheets {', '.join(sheets)}.")
    if repeats:
        notes.append(
            f"{repeats} row(s) repeated items already read (same item number and description) "
            "and were read once."
        )
    clashes = sorted({r.code for r in rows if r.clash and r.code})
    if clashes:
        notes.append(
            f"Item number(s) {', '.join(clashes)} appear with different descriptions. Only one "
            "item per number can be added; the later rows start unticked."
        )
    unknown = sorted({r.unit_text for r in rows if r.unit is None and r.unit_text})
    if unknown:
        notes.append(f"Units not recognised (choose them by hand): {', '.join(unknown)}.")
    for key, name in (("qty", "quantities"), ("rate", "rates"), ("amount", "amounts")):
        texts = sorted({t for r in rows if (t := getattr(r, f"{key}_text"))})
        if texts:
            notes.append(
                f"Some {name} are not numbers and were not read: {', '.join(texts[:8])}"
                + (" ..." if len(texts) > 8 else ".")
            )
    without = sum(1 for r in rows if r.code is None)
    if without and without < len(rows):
        notes.append(
            f"{without} row(s) have no item number (often measurement lines or notes); they "
            "start unticked. Tick any that are items and enter their numbers."
        )
    elif without:
        notes.append("The items have no item numbers; enter them.")
    return notes


def read_sheets(data: bytes, filename: str) -> list[tuple[str | None, list[list[Any]]]]:
    """(sheet name, rows of cell values) for each sheet; one unnamed sheet for a CSV."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        text = data.decode("utf-8-sig", errors="replace")
        return [(None, list(csv.reader(io.StringIO(text))))]
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl

        try:
            workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # zipfile/openpyxl raise many kinds
            raise ValueError(f"not a readable Excel workbook ({exc})") from exc
        try:
            return [
                (ws.title, [[_value(c) for c in r] for r in ws.iter_rows()])
                for ws in workbook.worksheets
            ]
        finally:
            workbook.close()
    raise ValueError("upload the file as .xlsx or .csv")


def _value(cell: Any) -> Any:
    """A cell's value; a number shown with trailing zeros is a ``ShownNumber``."""
    value = cell.value
    if not isinstance(value, float) or not math.isfinite(value) or value.is_integer():
        return value
    first = _UNPRINTED.sub("", (cell.number_format or "").split(";")[0]).strip()
    decimals = _DECIMALS.fullmatch(first)
    plain = Decimal(_digits(value))
    if decimals is None or -plain.as_tuple().exponent >= len(decimals[1]):
        return value  # shown as it is, or rounded: then it is not what the cell shows
    number = ShownNumber(value)
    number.shown = f"{plain:.{len(decimals[1])}f}"
    return number


def _digits(value: float) -> str:
    """A spreadsheet number to the 15 significant digits Excel shows: no binary noise."""
    return format(value, ".15g")


def find_header(
    rows: list[list[Any]], extra: dict[str, re.Pattern[str]] | None = None
) -> tuple[int | None, dict[str, int]]:
    """The header row with Description and Unit columns (and the code column, and any
    ``extra`` columns found by their patterns)."""
    header = _find(rows)
    if header is None:
        return None, {}
    columns = {k: v for k, v in header.read.items() if k not in _FIGURES}
    for key, pattern in (extra or {}).items():
        found = next((i for i, c in enumerate(header.cells) if pattern.search(c)), None)
        if found is not None:
            columns[key] = found
    return header.at, columns


def cell_text(row: list[Any], column: int | None) -> str:
    return _cell(row, column)


def cell_code(row: list[Any], column: int | None) -> str | None:
    return _code(row, column)


@dataclass
class _Header:
    """The header of a sheet: the column of each role, and the figures columns left unread."""

    #: The row (from 0) the items start below: the header's, or the lower of its two.
    at: int
    cells: list[str]
    read: dict[str, int]
    unread: list[int]
    #: Columns of item numbers passed over for the serial number, and why.
    passed_over: dict[int, str] = field(default_factory=dict)
    #: Rows whose item number is a date.
    dated: list[int] = field(default_factory=list)

    def name(self, column: int) -> str:
        return f"'{' '.join(self.cells[column].split())}'"

    def notes(self, sheet: str | None) -> list[str]:
        where = f" (sheet {sheet})" if sheet else ""
        found = [
            f"{name} from {self.name(self.read[key])}"
            for key, name in (("qty", "quantities"), ("rate", "rates"), ("amount", "amounts"))
            if key in self.read
        ]
        notes = [f"Read {', '.join(found)}{where}."] if found else []
        if self.unread:
            names = ", ".join(self.name(i) for i in self.unread)
            notes.append(f"Not read as the agreement's figures{where}: {names}.")
        if self.passed_over:
            why = ", ".join(f"{self.name(i)} {why}" for i, why in self.passed_over.items())
            notes.append(f"Item numbers are from {self.name(self.read['code'])}{where}: {why}.")
        if self.dated:
            notes.append(
                f"The item number in row(s) {', '.join(map(str, self.dated))}{where} is a date "
                "in the file (Excel turns 3-4 into one): enter it by hand."
            )
        return notes


def _from_rows(
    rows: list[list[Any]],
    sheet: str | None,
    *,
    mode: Literal["agreement", "original"] = "agreement",
) -> tuple[list[BoqRow], int, _Header] | None:
    """The item rows below the header, the count of heading lines skipped and the header; None
    when the sheet has none."""
    header = _find(rows, mode=mode)
    if header is None:
        return None
    columns = header.read
    out: list[BoqRow] = []
    headings = 0
    heading: str | None = None
    for index, row in enumerate(rows[header.at + 1 :], start=header.at + 2):
        description = _cell(row, columns["description"])
        if not description or _counts_columns(row):
            continue
        unit_text = _cell(row, columns["unit"])
        if not unit_text:
            headings += 1  # sub-head or note line, e.g. "Flooring:"
            heading = " ".join(description.split())
            continue
        figures: dict[str, Any] = {}
        for key in _FIGURES:
            if key in columns:
                figures[key], figures[f"{key}_text"] = _figure(row, columns[key])
        code = _code(row, columns.get("code"))
        if code is not None and isinstance(row[columns["code"]], date | time):
            code = None
            header.dated.append(index)
        out.append(
            BoqRow(
                code=code,
                description=" ".join(description.split()),
                unit=normal_unit(unit_text),
                unit_text=unit_text,
                row=index,
                sheet=sheet,
                heading=heading,
                **figures,
            )
        )
    return out, headings, header


def _find(
    rows: list[list[Any]],
    *,
    mode: Literal["agreement", "original"] = "agreement",
) -> _Header | None:
    """The header, with the column of each role (description, unit, code, and the quantity, rate
    and amount where the sheet has them), and the figures columns left unread."""
    exclude, prefer = (
        (_NOT_ORIGINAL, _ORIGINAL) if mode == "original" else (_NOT_AGREEMENT, _AGREEMENT)
    )
    for at, cells in _may_be_headers(rows):
        description = next((i for i, c in enumerate(cells) if _DESCRIPTION.search(c)), None)
        unit = next((i for i, c in enumerate(cells) if _UNIT.match(c)), None)
        if description is None or unit is None:
            continue
        columns = {"description": description, "unit": unit}
        taken = {description, unit}
        unread: list[int] = []
        for key, pattern in _FIGURES.items():
            found = [i for i, c in enumerate(cells) if i not in taken and pattern.search(c)]
            usable = [i for i in found if not exclude.search(cells[i])]
            preferred = [i for i in usable if prefer.search(cells[i])]
            chosen = (preferred or usable or [None])[0]
            if chosen is not None:
                columns[key] = chosen
            taken |= set(found)
            unread += [i for i in found if i != chosen]
        header = _Header(at, cells, columns, sorted(unread))
        # The item number: never a figures column ("Agreement Qty" is not an item number).
        _number_column(header, rows, [i for i in range(len(cells)) if i not in taken])
        return header
    return None


def _may_be_headers(rows: list[list[Any]]) -> Iterator[tuple[int, list[str]]]:
    """Each row near the top as (its place, its texts), then each two rows as one: "Quantity"
    over "Unit", "Rate" over "Figures" and "Words"."""
    texts = [[str(c) if c is not None else "" for c in row] for row in rows[:_HEADER_SEARCH_ROWS]]
    yield from enumerate(texts)
    for at, (upper, lower) in enumerate(pairwise(texts), start=1):
        if sum(1 for c in upper if c.strip()) < 3:
            continue  # a title over the list, not the upper half of its header
        yield at, [f"{a} {b}".strip() for a, b in zip_longest(upper, lower, fillvalue="")]


def _number_column(header: _Header, rows: list[list[Any]], free: list[int]) -> None:
    """The column of the item numbers, among the ``free`` ones: the first named for them that has
    any, else the serial number."""
    named = [i for i in free if _CODE.search(header.cells[i])]
    serial = [i for i in free if i not in named and _SERIAL.search(header.cells[i])]
    for column in named if serial else named[:1]:
        why = _numbers_nothing(header, rows, column) if serial else None
        if why is None:
            header.read["code"] = column
            return
        header.passed_over[column] = why
    if serial:
        header.read["code"] = serial[0]


def _numbers_nothing(header: _Header, rows: list[list[Any]], column: int) -> str | None:
    """Why a column named for item numbers has none; None when it has."""
    below = [r for r in rows[header.at + 1 :] if not _counts_columns(r)]
    texts = [text for r in below if (text := _cell(r, column))]
    if not texts:
        return "is empty"
    if all(_LINE_COUNT.fullmatch(text) for text in texts):
        return "only counts the lines"
    if _MAKE.search(header.cells[column]) and not any(re.search(r"\d", text) for text in texts):
        return "has no numbers"
    return None


def _counts_columns(row: list[Any]) -> bool:
    """The line under a header that numbers its columns: 1, 2, 3, ... and nothing else."""
    texts = [text.strip("()") for c in row if c is not None and (text := str(c).strip())]
    if len(texts) < 3 or not all(text.isdecimal() for text in texts):
        return False
    return all(int(a) < int(b) for a, b in pairwise(texts))


def _figure(row: list[Any], column: int) -> tuple[Decimal | None, str | None]:
    """A quantity, rate or amount cell: its number, or (None, its text) when it is not one;
    (None, None) when blank. A spreadsheet number is taken to the 15 significant digits Excel
    shows (no binary noise: 0.1 + 0.2 is 0.3); text may carry commas, "Rs." or "/-"."""
    if column >= len(row) or row[column] is None:
        return None, None
    value = row[column]
    if isinstance(value, bool):
        return None, str(value)
    if isinstance(value, int):
        return Decimal(value), None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None, str(value)
        return Decimal(_digits(value)), None
    text = " ".join(str(value).split())
    if not text or text.casefold() in _BLANK:
        return None, None
    plain = re.sub(r"(?i)^(rs\.?|inr|\u20b9)\s*", "", text).removesuffix("/-")
    plain = plain.replace(",", "").replace(" ", "")
    if _NUMBER.fullmatch(plain):
        try:
            return Decimal(plain), None
        except InvalidOperation:  # pragma: no cover - the pattern admits only numbers
            pass
    return None, text


def _cell(row: list[Any], column: int | None) -> str:
    if column is None or column >= len(row) or row[column] is None:
        return ""
    return str(row[column]).strip()


def _code(row: list[Any], column: int | None) -> str | None:
    if column is None or column >= len(row) or row[column] is None:
        return None
    value = row[column]
    if isinstance(value, ShownNumber):
        return value.shown
    if isinstance(value, float) and math.isfinite(value):
        return str(int(value)) if value.is_integer() else _digits(value)
    text = str(value).strip()
    return text or None
