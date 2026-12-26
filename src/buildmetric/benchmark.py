"""Comparing a takeoff with a reference abstract (for example an engineer's own measurement of
the same building), item by item and, where the reference is a measurement sheet, line by line.
Used to measure how close BuildMetric gets on real projects; keep real references, and reports
made from them, in benchmarks/private/, never in the repository.

Line by line, the lines of an item on both sides are put in groups of the same sign and the same
dimensions (to a tolerance, in any order of the columns), so a group says, for example, "14
rooms of 3.600 x 3.200 on both sides" or "this deduction only in the reference". This module
compares quantities; it computes none."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel

from buildmetric.boq import cell_code, cell_text, find_header, normal_unit, read_sheets
from buildmetric.model.results import TakeoffResult

_QUANTITY = re.compile(r"^\s*(total\s+)?(quantity|qty)\.?(\s*\(.*\))?\s*$", re.I)
#: The dimension columns of a measurement sheet (read for line-by-line comparison).
_LINE_COLUMNS = {
    "nos": re.compile(r"^\s*(nos?|numbers?)\.?\s*$", re.I),
    "length": re.compile(r"^\s*(l|len|length)\.?\s*(\(.*\))?\s*$", re.I),
    "breadth": re.compile(r"^\s*(b|br|breadth|w|width)\.?\s*(\(.*\))?\s*$", re.I),
    "height": re.compile(r"^\s*(h|d|ht|height|depth|d\s*/\s*h|h\s*/\s*d)\.?\s*(\(.*\))?\s*$", re.I),
}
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
GroupVerdict = Literal[
    "same", "nos differ", "quantity differs", "dimension differs", "ours only", "reference only"
]


class ReferenceLine(BaseModel):
    """One measurement line of a reference item, as written."""

    row: int
    #: The nearest sub-heading above the line within the item (a floor, a block, a room).
    heading: str | None = None
    description: str
    nos: Decimal | None = None
    length: Decimal | None = None
    breadth: Decimal | None = None
    height: Decimal | None = None
    quantity: Decimal

    @property
    def dims(self) -> list[Decimal]:
        """The dimensions written, in column order."""
        return [d for d in (self.length, self.breadth, self.height) if d is not None]


class ReferenceRow(BaseModel):
    code: str
    description: str
    #: The unit written beside the quantity (normalised when recognised, as written otherwise).
    unit: str | None
    quantity: Decimal
    #: The spreadsheet row the quantity was read from (an item's total row on a measurement
    #: sheet), so a human can check it.
    row: int
    #: The measurement lines the quantity adds up (a measurement sheet only).
    lines: list[ReferenceLine] = []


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
        at, columns = find_header(rows, {"quantity": _QUANTITY, **_LINE_COLUMNS})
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
                lines=_item_lines(rows, start, end, columns) or [_line(rows, index, columns)],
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
        lines: list[ReferenceLine] = []
        for (head, named), stop in zip(heads, [h[0] for h in heads[1:]] + [end], strict=True):
            if named != {floor}:
                continue
            heading = None
            for index in range(head + 1, stop):
                text = cell_text(rows[index], description_col)
                joined = " ".join(str(c) for c in rows[index] if c is not None)
                if index in quantities and text and not _TOTAL.search(joined):
                    total += quantities[index]
                    lines.append(_line(rows, index, columns, heading))
                elif text and index not in quantities:
                    heading = " ".join(text.split())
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
                lines=lines,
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


def _item_lines(
    rows: list[list[Any]], start: int, end: int, columns: dict[str, int]
) -> list[ReferenceLine]:
    """The measurement lines of an item: rows with a description and a quantity, up to its
    first total row."""
    quantities = dict(_quantities(rows, start + 1, end, columns))
    out: list[ReferenceLine] = []
    heading = None
    for index in range(start + 1, end):
        text = cell_text(rows[index], columns["description"])
        joined = " ".join(str(c) for c in rows[index] if c is not None)
        if index in quantities:
            if not text or _TOTAL.search(joined):
                break  # the total row; a conversion to another unit may follow it
            out.append(_line(rows, index, columns, heading))
        elif text:
            heading = " ".join(text.split())
    return out


def _line(
    rows: list[list[Any]], index: int, columns: dict[str, int], heading: str | None = None
) -> ReferenceLine:
    row = rows[index]

    def number(key: str) -> Decimal | None:
        column = columns.get(key)
        return None if column is None or column >= len(row) else _number(row[column])

    return ReferenceLine(
        row=index + 1,
        heading=heading,
        description=" ".join((cell_text(row, columns["description"]) or "").split()),
        nos=number("nos"),
        length=number("length"),
        breadth=number("breadth"),
        height=number("height"),
        quantity=number("quantity") or Decimal(0),
    )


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
        total = item.total
        if total is not None and level is not None:
            total = item.level_totals.get(level, Decimal(0))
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
        if total is None:  # not measured yet, or every line misses information
            out.append(
                CompareRow(
                    code=item.item.code,
                    description=item.item.description,
                    unit=item.item.unit.value,
                    ours=None,
                    reference=ref.quantity,
                    difference=None,
                    percent=None,
                    verdict="not measured",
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


# --- Line by line -------------------------------------------------------------------------------


class LineGroup(BaseModel):
    """The lines of one item, ours and the reference's, that have the same sign and the same
    dimensions (to the tolerance, in any column order). Nos and quantities are the sums of the
    group's lines on each side; a deduction's quantities are negative."""

    deduction: bool
    #: Our dimensions in metres, sorted (blank and zero ones left out); the reference's when
    #: the group has no line of ours.
    dims: list[Decimal]
    #: The reference's dimensions, when they differ from ours in one dimension.
    reference_dims: list[Decimal] | None = None
    ours_nos: Decimal = Decimal(0)
    reference_nos: Decimal = Decimal(0)
    ours: Decimal = Decimal(0)
    reference: Decimal = Decimal(0)
    #: "ML-00012 Room (3600 X 3200)"; "row 2981 Room no. 3".
    ours_lines: list[str] = []
    reference_lines: list[str] = []
    verdict: GroupVerdict = "same"

    @property
    def difference(self) -> Decimal:
        return self.ours - self.reference


def compare_lines(
    result: TakeoffResult,
    reference: list[ReferenceRow],
    *,
    level: str | None = None,
    tolerance_m: Decimal = Decimal("0.02"),
) -> dict[str, list[LineGroup]]:
    """For each item in both, with reference lines: its line groups (see LineGroup), the ones
    that differ first, largest difference first. With ``level`` only our lines on that level."""
    theirs = {_key(r.code): r for r in reference}
    out: dict[str, list[LineGroup]] = {}
    for item in result.items:
        ref = theirs.get(_key(item.item.code))
        if ref is None or not ref.lines:
            continue
        groups: list[LineGroup] = []
        for line in item.lines:
            if (level is not None and line.level != level) or line.quantity is None:
                continue
            dims = _dims(line.length_m, line.breadth_m, line.height_m)
            group = _group(groups, line.quantity < 0, dims, tolerance_m, "ours")
            group.ours_nos += abs(line.nos)
            group.ours += line.quantity
            label = f"{line.id} {line.location}"
            if line.description and line.description != line.location:
                label += f": {line.description}"
            group.ours_lines.append(label)
        for ref_line in ref.lines:
            if not ref_line.quantity:
                continue
            where = " / ".join(t for t in (ref_line.heading, ref_line.description) if t)
            for nos, dims, quantity, how in _as_measured(ref_line):
                group = _group(groups, quantity < 0, _dims(*dims), tolerance_m, "reference")
                group.reference_nos += nos
                group.reference += quantity
                group.reference_lines.append(f"row {ref_line.row} {where}{how}".strip())
        groups = _pair_one_dimension(groups, tolerance_m)
        for group in groups:
            group.verdict = _verdict(group)
        groups.sort(key=lambda g: (g.verdict == "same", -abs(g.difference)))
        out[_key(item.item.code)] = groups
    return out


def _dims(*values: Decimal | None) -> list[Decimal]:
    return sorted(abs(v) for v in values if v)


#: How far (in the quantity's unit) a sheet's quantity may be from Nos x the dimensions written
#: beside it, for the line to count as computed that way (sheet cells carry float noise).
_FORMULA_SLACK = Decimal("0.01")


def _as_measured(
    line: ReferenceLine,
) -> list[tuple[Decimal, list[Decimal | None], Decimal, str]]:
    """A reference line as lines of the form Nos x dimensions (Nos, dimensions, quantity, how
    it was read), to group with ours. A line computed as Nos x (L + B) x H or Nos x 2 x (L + B)
    x H (the walls of a room) becomes its two faces, k Nos x L x H and k Nos x B x H; a line
    computed some other way stays whole, marked "other formula"."""
    nos = abs(line.nos) if line.nos is not None else Decimal(1)
    sign = Decimal(-1) if line.quantity < 0 else Decimal(1)
    dims = line.dims
    product = nos
    for d in dims:
        product *= abs(d)
    if abs(sign * product - line.quantity) <= _FORMULA_SLACK:
        return [(nos, list(dims), line.quantity, "")]
    if line.length:
        length, breadth = abs(line.length), abs(line.breadth or Decimal(0))
        height = abs(line.height) if line.height is not None else Decimal(1)
        for k, how in ((1, " [Nos x (L + B) x H]"), (2, " [Nos x 2 x (L + B) x H]")):
            if k == 1 and not breadth:
                continue  # that is Nos x L x H, the product
            if abs(sign * nos * k * (length + breadth) * height - line.quantity) > _FORMULA_SLACK:
                continue
            share = line.quantity * length / (length + breadth)
            faces = [(k * nos, [length, line.height], share, how)]
            if breadth:
                faces.append((k * nos, [breadth, line.height], line.quantity - share, how))
            return faces
    return [(nos, list(dims), line.quantity, " [other formula]")]


def _close(a: list[Decimal], b: list[Decimal], tolerance: Decimal) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tolerance for x, y in zip(a, b, strict=True))


def _group(
    groups: list[LineGroup], deduction: bool, dims: list[Decimal], tolerance: Decimal, side: str
) -> LineGroup:
    """The group the line belongs to: the one of that sign with the closest dimensions within
    the tolerance, else a new one. A reference line joins a group of ours if it can."""
    near = [g for g in groups if g.deduction == deduction and _close(g.dims, dims, tolerance)]

    def rank(g: LineGroup) -> tuple[bool, Decimal]:
        gap = max((abs(x - y) for x, y in zip(g.dims, dims, strict=True)), default=Decimal(0))
        return (side == "reference" and not g.ours_lines, gap)

    if near:
        return min(near, key=rank)
    group = LineGroup(deduction=deduction, dims=dims)
    groups.append(group)
    return group


def _pair_one_dimension(groups: list[LineGroup], tolerance: Decimal) -> list[LineGroup]:
    """A group only of ours and a group only of the reference with the same sign and Nos and all
    but one dimension the same are one measurement taken differently (a wall height, a room
    length): shown as one group, "dimension differs"."""
    ours_only = [g for g in groups if g.ours_lines and not g.reference_lines]
    theirs_only = [g for g in groups if g.reference_lines and not g.ours_lines]
    merged: set[int] = set()
    for ours in ours_only:
        for theirs in theirs_only:
            if (
                id(theirs) in merged
                or theirs.deduction != ours.deduction
                or theirs.reference_nos != ours.ours_nos
                or not _one_apart(ours.dims, theirs.dims, tolerance)
            ):
                continue
            ours.reference_dims = theirs.dims
            ours.reference_nos = theirs.reference_nos
            ours.reference = theirs.reference
            ours.reference_lines = theirs.reference_lines
            merged.add(id(theirs))
            break
    return [g for g in groups if id(g) not in merged]


def _one_apart(a: list[Decimal], b: list[Decimal], tolerance: Decimal) -> bool:
    """Same number of dimensions, and all but one of them the same."""
    if len(a) != len(b) or not a:
        return False
    for i in range(len(a)):
        for j in range(len(b)):
            if _close(a[:i] + a[i + 1 :], b[:j] + b[j + 1 :], tolerance):
                return True
    return False


def _verdict(group: LineGroup) -> GroupVerdict:
    if not group.reference_lines:
        return "ours only"
    if not group.ours_lines:
        return "reference only"
    if group.reference_dims is not None:
        return "dimension differs"
    if group.ours_nos != group.reference_nos:
        return "nos differ"
    # Each of our lines is rounded to 3 decimals; the sheet's cells may not be.
    slack = Decimal("0.001") * (len(group.ours_lines) + len(group.reference_lines))
    return "same" if abs(group.difference) <= slack else "quantity differs"


# --- Report -------------------------------------------------------------------------------------


def markdown_report(
    *,
    title: str,
    rows: list[CompareRow],
    groups: dict[str, list[LineGroup]],
    notes: list[str],
    tolerance_pct: Decimal,
    max_groups: int = 30,
) -> str:
    """The comparison as Markdown: item totals, then for each item compared line by line the
    groups of lines that differ (at most ``max_groups`` each), largest difference first."""
    out = [f"# {_md(title)}", ""]
    out += [f"- {_md(note)}" for note in notes]
    out += [
        "",
        "## Items",
        "",
        "| BOQ | Unit | Ours | Reference | Difference | % | Verdict |",
        "|---|---|--:|--:|--:|--:|---|",
    ]
    for r in rows:
        percent = "" if r.percent is None else f"{r.percent:+.2f}"
        difference = "" if r.difference is None else f"{r.difference:+.3f}"
        out.append(
            f"| {_md(r.code)} | {_md(r.unit or '')} | {_num(r.ours)} | {_num(r.reference)} | "
            f"{difference} | {percent} | {r.verdict} |"
        )
    both = [r for r in rows if r.verdict in ("match", "differs")]
    matched = sum(1 for r in both if r.verdict == "match")
    out += ["", f"{matched} of {len(both)} item(s) in both are within ±{tolerance_pct}%."]
    by_key = {_key(r.code): r for r in rows}
    if groups:
        out += ["", "## Line by line", ""]
        out.append(
            "Lines are grouped by sign and dimensions (to 20 mm, in any column order). "
            "*same*: the same Nos and quantity on both sides; *nos differ*: the same dimensions, "
            "a different count; *dimension differs*: the same Nos, one dimension different; "
            "*quantity differs*: the same Nos and dimensions, but a different quantity (a line "
            "computed by another formula); *ours only* / *reference only*: no line like it on "
            "the other side."
        )
    for key, item_groups in groups.items():
        row = by_key.get(key)
        if row is None:
            continue
        out += ["", f"### Item {_md(row.code)}: {_md(_short(row.description, 90))}", ""]
        if row.difference is not None:
            out.append(
                f"Ours {_num(row.ours)}, reference {_num(row.reference)} {_md(row.unit or '')}: "
                f"{row.difference:+.3f}"
                + (f" ({row.percent:+.2f}%)." if row.percent is not None else ".")
            )
        same = [g for g in item_groups if g.verdict == "same"]
        differ = [g for g in item_groups if g.verdict != "same"]
        agree = sum((g.ours for g in same), Decimal(0))
        out.append(f"{len(same)} group(s) of lines agree ({agree:.3f}); {len(differ)} differ.")
        if not differ:
            continue
        out += [
            "",
            "| Verdict | Dimensions (m) | Ours Nos | Ours | Ref Nos | Reference | Difference "
            "| Our lines | Reference lines |",
            "|---|---|--:|--:|--:|--:|--:|---|---|",
        ]
        for g in differ[:max_groups]:
            dims = " x ".join(f"{d:.3f}" for d in g.dims) or "-"
            if g.reference_dims is not None:
                dims += " / ref " + " x ".join(f"{d:.3f}" for d in g.reference_dims)
            sign = "-" if g.deduction else ""
            out.append(
                f"| {g.verdict} | {sign}{dims} | {_count(g.ours_nos)} | {g.ours:.3f} | "
                f"{_count(g.reference_nos)} | {g.reference:.3f} | {g.difference:+.3f} | "
                f"{_md(_lines(g.ours_lines))} | {_md(_lines(g.reference_lines))} |"
            )
        if len(differ) > max_groups:
            rest = sum((g.difference for g in differ[max_groups:]), Decimal(0))
            out.append(f"| ... {len(differ) - max_groups} more | | | | | | {rest:+.3f} | | |")
    return "\n".join(out) + "\n"


def _lines(labels: list[str], shown: int = 3) -> str:
    text = "; ".join(_short(label, 60) for label in labels[:shown])
    return text + (f"; +{len(labels) - shown} more" if len(labels) > shown else "")


def _short(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def _num(value: Decimal | None) -> str:
    """A quantity to 3 decimals."""
    return "" if value is None else f"{value:.3f}"


def _count(value: Decimal) -> str:
    """A Nos: whole numbers as such, else to 3 decimals."""
    return f"{value.to_integral():f}" if value == value.to_integral() else f"{value:.3f}"


def _md(text: str) -> str:
    """Text for a Markdown table cell: pipes escaped, line breaks removed."""
    return " ".join(str(text).split()).replace("|", "\\|")
