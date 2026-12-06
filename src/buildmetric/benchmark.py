"""Comparing a takeoff with a reference abstract (for example an engineer's own measurement of
the same building), item by item. Used to measure how close BuildMetric gets on real projects;
keep real references in benchmarks/private/, never in the repository."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel

from buildmetric.boq import cell_code, cell_text, find_header, normal_unit, read_sheets
from buildmetric.model.results import TakeoffResult

_QUANTITY = re.compile(r"^\s*(total\s+)?(quantity|qty)\.?(\s*\(.*\))?\s*$", re.I)
#: "Total", "Sub-total", "Total Qty." and the common slip "Totat Qty.".
_TOTAL = re.compile(r"\bto?ta[lt]\b|\btot\b", re.I)
#: How a measurement sheet names each floor in the sub-headings of an item's lines.
FLOORS = {
    "GF": re.compile(r"ground\s*floor|\bg\.?\s?f\b\.?", re.I),
    "FF": re.compile(r"(?:first|1st)\s*floor|\bf\.?\s?f\b\.?", re.I),
    "SF": re.compile(r"(?:second|2nd)\s*floor|\bs\.?\s?f\b\.?", re.I),
    "TF": re.compile(r"(?:third|3rd)\s*floor|\bt\.?\s?f\b\.?", re.I),
}

Verdict = Literal[
    "match", "differs", "unit differs", "not in reference", "not measured", "not split by floor"
]


class ReferenceRow(BaseModel):
    code: str
    description: str
    #: The unit written beside the quantity (normalised when recognised, as written otherwise).
    unit: str | None
    quantity: Decimal
    #: The spreadsheet row the quantity was read from (an item's total row on a measurement
    #: sheet), so a human can check it.
    row: int


class Reference(BaseModel):
    sheet: str | None
    #: The floor read (a key of FLOORS), or None for whole items.
    floor: str | None = None
    rows: list[ReferenceRow]
    #: With a floor: items whose lines are not split by floor (one quantity for the building).
    unsplit: list[str] = []
    notes: list[str]


class CompareRow(BaseModel):
    code: str
    description: str
    unit: str | None
    ours: Decimal | None
    reference: Decimal | None
    #: ours - reference
    difference: Decimal | None
    #: difference / reference x 100, to two decimals
    percent: Decimal | None
    verdict: Verdict


def read_reference(
    data: bytes, filename: str, sheet: str | None = None, floor: str | None = None
) -> Reference:
    """Item quantities from an abstract (one row per item) or a measurement sheet (an item row,
    its measurement lines, then a total row). When several sheets have item quantities, the
    sheet must be named: an estimate often measures more than one building.

    With ``floor`` (GF, FF, SF or TF) only the lines under that floor's sub-headings are read
    and added up, to compare a takeoff of one floor; items not split by floor are listed in
    ``unsplit``."""
    if floor is not None and floor not in FLOORS:
        raise ValueError(f"floor '{floor}' is not one of {', '.join(FLOORS)}")
    found: list[tuple[str | None, list[ReferenceRow], list[str], list[str]]] = []
    for name, rows in read_sheets(data, filename):
        at, columns = find_header(rows, {"quantity": _QUANTITY})
        if at is None or "quantity" not in columns or "code" not in columns:
            continue
        items, notes = _items(rows, at, columns)
        unsplit: list[str] = []
        if items and floor is not None:
            items, unsplit, notes = _floor_items(rows, at, columns, floor)
        if items or unsplit:
            found.append((name, items, notes, unsplit))
    names = ", ".join(str(name) for name, *_ in found)
    if sheet is not None:
        found = [f for f in found if f[0] == sheet]
        if not found:
            raise ValueError(
                f"sheet '{sheet}' has no item numbers with quantities"
                f" (sheets that have: {names or 'none'})"
            )
    if not found:
        raise ValueError("no sheet has Item no., Description, Unit and Quantity columns")
    if len(found) > 1:
        raise ValueError(f"several sheets have item quantities ({names}); name the one to use")
    name, items, notes, unsplit = found[0]
    return Reference(sheet=name, floor=floor, rows=items, unsplit=unsplit, notes=notes)


def _starts(rows: list[list[Any]], at: int, columns: dict[str, int]) -> list[int]:
    """Item rows: a number and a description (a sub-head may sit in the number column alone)."""
    code_col, description_col = columns["code"], columns["description"]
    return [
        i
        for i in range(at + 1, len(rows))
        if cell_code(rows[i], code_col) is not None and cell_text(rows[i], description_col)
    ]


def _items(
    rows: list[list[Any]], at: int, columns: dict[str, int]
) -> tuple[list[ReferenceRow], list[str]]:
    code_col = columns["code"]
    starts = _starts(rows, at, columns)
    found: list[ReferenceRow] = []
    empty: list[str] = []
    unclear: list[str] = []
    for start, end in zip(starts, [*starts[1:], len(rows)], strict=True):
        code = cell_code(rows[start], code_col) or ""
        where = _quantity_row(rows, start, end, columns)
        if where is None:
            (unclear if _quantities(rows, start, end, columns) else empty).append(code)
            continue
        index, quantity = where
        text = cell_text(rows[index], columns["unit"]) or cell_text(rows[start], columns["unit"])
        found.append(
            ReferenceRow(
                code=code,
                description=" ".join(cell_text(rows[start], columns["description"]).split()),
                unit=normal_unit(text) or text or None,
                quantity=quantity,
                row=index + 1,
            )
        )
    notes = []
    if empty:
        notes.append(f"{len(empty)} item(s) have no quantity and were left out.")
    if unclear:
        notes.append(
            "Several quantities but no total row, so left out (check them by hand): "
            f"{', '.join(unclear)}."
        )
    return found, notes


def _floor_items(
    rows: list[list[Any]], at: int, columns: dict[str, int], floor: str
) -> tuple[list[ReferenceRow], list[str], list[str]]:
    """One floor's part of each item: the sum of the measurement lines under sub-headings that
    name that floor alone, up to the next floor sub-heading. Total rows, unit conversions and
    lines under a heading naming several floors (a stair flight from one floor to the next)
    are not added."""
    code_col, description_col = columns["code"], columns["description"]
    starts = _starts(rows, at, columns)
    found: list[ReferenceRow] = []
    unsplit: list[str] = []
    absent: list[str] = []
    shared: list[str] = []
    empty = 0
    for start, end in zip(starts, [*starts[1:], len(rows)], strict=True):
        code = cell_code(rows[start], code_col) or ""
        quantities = dict(_quantities(rows, start + 1, end, columns))
        if not quantities and not _quantities(rows, start, start + 1, columns):
            empty += 1
            continue
        heads = []
        for index in range(start + 1, end):
            text = cell_text(rows[index], description_col) or ""
            named = {key for key, pattern in FLOORS.items() if pattern.search(text)}
            if named and index not in quantities:
                heads.append((index, named))
        if not heads:
            unsplit.append(code)
            continue
        if any(floor in named and len(named) > 1 for _, named in heads):
            shared.append(code)
        total = Decimal(0)
        lines = 0
        for (head, named), stop in zip(heads, [h[0] for h in heads[1:]] + [end], strict=True):
            if named != {floor}:
                continue
            for index in range(head + 1, stop):
                text = cell_text(rows[index], description_col)
                joined = " ".join(str(c) for c in rows[index] if c is not None)
                if index in quantities and text and not _TOTAL.search(joined):
                    total += quantities[index]
                    lines += 1
        if not lines:
            absent.append(code)
            continue
        unit = next(
            (
                cell_text(rows[i], columns["unit"])
                for i in sorted(quantities)
                if cell_text(rows[i], columns["unit"])
            ),
            cell_text(rows[start], columns["unit"]),
        )
        found.append(
            ReferenceRow(
                code=code,
                description=" ".join(cell_text(rows[start], description_col).split()),
                unit=normal_unit(unit) or unit or None,
                quantity=total.quantize(Decimal("0.001")),  # sheet cells carry float noise
                row=start + 1,
            )
        )
    notes = [f"Lines under {floor} sub-headings were added up for {len(found)} item(s)."]
    if empty:
        notes.append(f"{empty} item(s) have no quantity and were left out.")
    if unsplit:
        notes.append(
            f"{len(unsplit)} item(s) are not split by floor (one quantity for the building), "
            "so they cannot be compared with one floor."
        )
    if absent:
        notes.append(f"{len(absent)} item(s) are split by floor but have no {floor} lines.")
    if shared:
        notes.append(
            f"Item(s) {', '.join(shared)} have lines under a heading naming {floor} with another "
            "floor (e.g. a stair flight); those lines were not added."
        )
    return found, unsplit, notes


def _quantities(
    rows: list[list[Any]], start: int, end: int, columns: dict[str, int]
) -> list[tuple[int, Decimal]]:
    column = columns["quantity"]
    out = []
    for index in range(start, end):
        row = rows[index]
        value = _number(row[column] if column < len(row) else None)
        if value is not None:
            out.append((index, value))
    return out


def _quantity_row(
    rows: list[list[Any]], start: int, end: int, columns: dict[str, int]
) -> tuple[int, Decimal] | None:
    """Where an item's quantity is, in the rows from the item's own row to the next item: the
    last total row (a row saying "Total", or a quantity with no description below the item:
    measurement sheets may end with a conversion to the BOQ unit, e.g. Cum x 33/100 to
    quintal); else the only row with a quantity. None when that is not clear."""
    quantities = _quantities(rows, start, end, columns)
    totals = [
        (index, value)
        for index, value in quantities
        if index > start
        and (
            not cell_text(rows[index], columns["description"])
            or _TOTAL.search(" ".join(str(c) for c in rows[index] if c is not None))
        )
    ]
    if totals:
        return totals[-1]
    if len(quantities) == 1:
        return quantities[0]
    return None


def compare(
    result: TakeoffResult,
    reference: list[ReferenceRow],
    tolerance_pct: Decimal = Decimal("0.5"),
    *,
    level: str | None = None,
    unsplit: list[str] | tuple[str, ...] = (),
) -> list[CompareRow]:
    """Item by item. Quantities in different units are not compared ("unit differs"). With
    ``level`` only that level's part of each item is ours (for a reference read for one
    floor); items in ``unsplit`` are in the reference for the whole building only."""
    theirs = {_key(r.code): r for r in reference}
    whole = {_key(code) for code in unsplit}
    out: list[CompareRow] = []
    seen = set()
    for item in result.items:
        key = _key(item.item.code)
        seen.add(key)
        ref = theirs.get(key)
        total = item.total if level is None else item.level_totals.get(level, Decimal(0))
        if ref is None:
            out.append(
                CompareRow(
                    code=item.item.code,
                    description=item.item.description,
                    unit=item.item.unit.value,
                    ours=total,
                    reference=None,
                    difference=None,
                    percent=None,
                    verdict="not split by floor" if key in whole else "not in reference",
                )
            )
            continue
        if ref.unit is not None and ref.unit != item.item.unit.value:
            out.append(
                CompareRow(
                    code=item.item.code,
                    description=item.item.description,
                    unit=f"{item.item.unit.value} / {ref.unit}",
                    ours=total,
                    reference=ref.quantity,
                    difference=None,
                    percent=None,
                    verdict="unit differs",
                )
            )
            continue
        difference = total - ref.quantity
        percent = (
            (difference / ref.quantity * 100).quantize(Decimal("0.01")) if ref.quantity else None
        )
        within = percent is not None and abs(percent) <= tolerance_pct
        if not ref.quantity:
            within = difference == 0
        out.append(
            CompareRow(
                code=item.item.code,
                description=item.item.description,
                unit=item.item.unit.value,
                ours=total,
                reference=ref.quantity,
                difference=difference,
                percent=percent,
                verdict="match" if within else "differs",
            )
        )
    for ref in reference:
        if _key(ref.code) not in seen:
            out.append(
                CompareRow(
                    code=ref.code,
                    description=ref.description,
                    unit=ref.unit,
                    ours=None,
                    reference=ref.quantity,
                    difference=None,
                    percent=None,
                    verdict="not measured",
                )
            )
    return out


def _key(code: str) -> str:
    return re.sub(r"\.0+$", "", code.strip().upper())


def _number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return Decimal(str(value))
    text = str(value).replace(",", "").strip()
    try:
        return Decimal(text) if text else None
    except InvalidOperation:
        return None
