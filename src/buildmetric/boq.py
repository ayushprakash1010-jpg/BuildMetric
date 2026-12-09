"""Reading BOQ items (number, description, unit) from a spreadsheet the department issued.

Only the item list is read; quantities and rates in the file are ignored. Which calculator
measures each item is decided by a human (optionally from an AI suggestion).
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

_UNITS = {
    "sqm": "Sqm", "sq.m": "Sqm", "sq m": "Sqm", "m2": "Sqm", "sqmt": "Sqm", "sq.mt": "Sqm",
    "sq.mtr": "Sqm", "sqmtr": "Sqm", "sq.meter": "Sqm", "sq.metre": "Sqm", "sq meter": "Sqm",
    "sq metre": "Sqm", "square metre": "Sqm", "square meter": "Sqm",
    "cum": "Cum", "cu.m": "Cum", "cu m": "Cum", "m3": "Cum", "cumt": "Cum", "cu.mt": "Cum",
    "cu.mtr": "Cum", "cumtr": "Cum", "cu.meter": "Cum", "cu.metre": "Cum",
    "cubic metre": "Cum", "cubic meter": "Cum",
    "rmt": "Rmt", "rm": "Rmt", "r.m": "Rmt", "r.mt": "Rmt", "rmtr": "Rmt", "running metre": "Rmt",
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
#: Serial-number columns ("Sl. No."): the item number only when no column above exists.
_SERIAL = re.compile(r"s\.?\s*no|sl\.?\s*no|serial|^\s*no\.?\s*$", re.I)
_HEADER_SEARCH_ROWS = 40


class BoqRow(BaseModel):
    code: str | None
    description: str
    unit: str | None
    unit_text: str | None
    row: int
    sheet: str | None = None
    #: An earlier row has this item number with another description; only one can be added.
    clash: bool = False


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


def normal_unit(unit: Any) -> str | None:
    """'sq.m' -> 'Sqm', 'Cu.M.' -> 'Cum', 'No.' -> 'Nos'; None if not recognised."""
    if unit is None:
        return None
    text = " ".join(str(unit).strip().lower().split()).rstrip(".")
    text = re.sub(r"\.\s+", ".", text)  # "sq. mtr" -> "sq.mtr"
    return _UNITS.get(text)


def read_boq(data: bytes, filename: str, only: list[str] | None = None) -> BoqImport:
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
    for sheet, cells in read_sheets(data, filename):
        found = _from_rows(cells, sheet)
        if found is None:
            continue
        if sheet is not None:
            available.append(sheet)
            if only is not None and sheet not in only:
                left_out.append(sheet)
                continue
        header_found = True
        rows, skipped = found
        headings += skipped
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
    notes = _notes(out, sheets, repeats)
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
                (ws.title, [list(r) for r in ws.iter_rows(values_only=True)])
                for ws in workbook.worksheets
            ]
        finally:
            workbook.close()
    raise ValueError("upload the file as .xlsx or .csv")


def find_header(
    rows: list[list[Any]], extra: dict[str, re.Pattern[str]] | None = None
) -> tuple[int | None, dict[str, int]]:
    """The header row with Description and Unit columns (and the code column, and any
    ``extra`` columns found by their patterns)."""
    index, columns = _header(rows)
    if index is not None and extra:
        cells = [str(c) if c is not None else "" for c in rows[index]]
        for key, pattern in extra.items():
            found = next((i for i, c in enumerate(cells) if pattern.search(c)), None)
            if found is not None:
                columns[key] = found
    return index, columns


def cell_text(row: list[Any], column: int | None) -> str:
    return _cell(row, column)


def cell_code(row: list[Any], column: int | None) -> str | None:
    return _code(row, column)


def _from_rows(rows: list[list[Any]], sheet: str | None) -> tuple[list[BoqRow], int] | None:
    """The item rows below the header and the count of heading lines skipped; None when the
    sheet has no header."""
    header_at, columns = _header(rows)
    if header_at is None:
        return None
    out: list[BoqRow] = []
    headings = 0
    for index, row in enumerate(rows[header_at + 1 :], start=header_at + 2):
        description = _cell(row, columns["description"])
        if not description:
            continue
        unit_text = _cell(row, columns["unit"])
        if not unit_text:
            headings += 1  # sub-head or note line, e.g. "Flooring:"
            continue
        out.append(
            BoqRow(
                code=_code(row, columns.get("code")),
                description=" ".join(description.split()),
                unit=normal_unit(unit_text),
                unit_text=unit_text,
                row=index,
                sheet=sheet,
            )
        )
    return out, headings


def _header(rows: list[list[Any]]) -> tuple[int | None, dict[str, int]]:
    for index, row in enumerate(rows[:_HEADER_SEARCH_ROWS]):
        cells = [str(c) if c is not None else "" for c in row]
        description = next((i for i, c in enumerate(cells) if _DESCRIPTION.search(c)), None)
        unit = next((i for i, c in enumerate(cells) if _UNIT.match(c)), None)
        if description is None or unit is None:
            continue
        columns = {"description": description, "unit": unit}
        code = next((i for i, c in enumerate(cells) if i != description and _CODE.search(c)), None)
        if code is None:
            code = next(
                (i for i, c in enumerate(cells) if i != description and _SERIAL.search(c)), None
            )
        if code is not None:
            columns["code"] = code
        return index, columns
    return None, {}


def _cell(row: list[Any], column: int | None) -> str:
    if column is None or column >= len(row) or row[column] is None:
        return ""
    return str(row[column]).strip()


def _code(row: list[Any], column: int | None) -> str | None:
    if column is None or column >= len(row) or row[column] is None:
        return None
    value = row[column]
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return text or None
