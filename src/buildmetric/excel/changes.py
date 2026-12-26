"""The Changes sheet: the takeoff against a baseline (``takeoff/changes.py`` computes it).

Items first: each item's baseline total, its total now (a link to its total cell on the
measurement sheet) and the difference ``=Now-Baseline``. Then the lines that changed, under
their items: the baseline quantity, the quantity now (a link to the line's cell), the
difference, what changed, the line's Ref (a link to its row) and, where a line verified in the
baseline has changed, that it needs checking again; each item's line differences are added up
``=SUM(...)``. Every formula is written with the engine's value cached; nothing is computed
here.
"""

from __future__ import annotations

from decimal import Decimal

from xlsxwriter.utility import xl_col_to_name
from xlsxwriter.worksheet import Worksheet

from buildmetric.excel.styles import FILL_FOR_SEVERITY, FILL_FOR_STATUS, Styles
from buildmetric.model.changes import ItemChange, LineChange, TakeoffChanges
from buildmetric.model.enums import Status

CHANGES = "Changes"

#: Block id (None for a project) -> (line Ref -> the absolute cell of its quantity, BOQ code ->
#: the absolute cell of its total), on that building's measurement sheet.
Cells = dict[str | None, tuple[dict[str, str], dict[str, str]]]

_ITEM_HEADERS = (
    "BOQ No.",
    "Description",
    "Unit",
    "Change",
    "Baseline",
    "Now",
    "Difference",
    "Lines changed",
    "Verifications lapsed",
)
_LINE_HEADERS = (
    "BOQ No.",
    "Level",
    "Description",
    "Change",
    "Baseline qty",
    "Qty now",
    "Difference",
    "What changed",
    "Ref",
    "Verification",
)
_LAPSED_FILL = FILL_FOR_STATUS[Status.NEEDS_REVIEW]


def changes_width(changes: TakeoffChanges) -> int:
    return len(_LINE_HEADERS) + (1 if changes.kind == "estimate" else 0)


def write_changes(
    ws: Worksheet,
    styles: Styles,
    row: int,
    changes: TakeoffChanges,
    cells: Cells,
    *,
    paper_code: int = 9,
) -> None:
    """Writes the sheet from ``row`` (below its title rows)."""
    b = 1 if changes.kind == "estimate" else 0
    widths = [8, 44, 7, 10, 12, 12, 12, 46, 10, 34]
    if b:
        ws.set_column(0, 0, 8)
    for col, width in enumerate(widths):
        ws.set_column(col + b, col + b, width)
    width = changes_width(changes)
    c = changes.counts
    texts = [
        f"Baseline '{changes.baseline_label}' of {changes.baseline_created_at:%Y-%m-%d %H:%M}"
        f"{f' (frozen by {changes.baseline_created_by})' if changes.baseline_created_by else ''}, "
        f"measured by BuildMetric {changes.baseline_engine_version}; now "
        f"{changes.engine_version}.",
        f"Lines: {c['added']} added, {c['removed']} removed, {c['changed']} changed, "
        f"{c['status']} with another status only, {c['unchanged']} unchanged. Items changed: "
        f"{c['items_changed']}. Verifications lapsed: {c['verifications_lapsed']}.",
    ]
    for text in texts:
        ws.merge_range(row, 0, row, width - 1, text, styles.get("value"))
        row += 1
    for issue in changes.issues:
        fill = FILL_FOR_SEVERITY.get(issue.severity)
        ws.merge_range(
            row,
            0,
            row,
            width - 1,
            f"{issue.severity.value} {issue.code}: {issue.message}",
            styles.get("value", fill),
        )
        row += 1
    row += 1
    ws.write_string(row, 0, "A. Items", styles.get("section"))
    row += 1
    row = _items(ws, styles, row, b, changes.items, cells)
    row += 1
    ws.write_string(row, 0, "B. Lines that changed", styles.get("section"))
    row += 1
    _lines(ws, styles, row, b, changes, cells)
    ws.set_landscape()
    ws.set_paper(paper_code)
    ws.fit_to_pages(1, 0)


def _header(ws: Worksheet, styles: Styles, row: int, b: int, texts: tuple[str, ...]) -> None:
    if b:
        ws.write_string(row, 0, "Block", styles.get("header"))
    for col, text in enumerate(texts):
        ws.write_string(row, col + b, text, styles.get("header"))


def _number(ws: Worksheet, styles: Styles, row: int, col: int, value: Decimal | None) -> None:
    if value is None:
        ws.write_blank(row, col, None, styles.get("qty"))
    else:
        ws.write_number(row, col, float(value), styles.get("qty"))


def _link(
    ws: Worksheet,
    styles: Styles,
    row: int,
    col: int,
    cell: str | None,
    value: Decimal | None,
) -> None:
    """The value now: a link to its cell on the measurement sheet."""
    if value is None:
        ws.write_blank(row, col, None, styles.get("qty"))
    elif cell is None:  # pragma: no cover - every line and item with a quantity has its cell
        ws.write_number(row, col, float(value), styles.get("qty"))
    else:
        ws.write_formula(row, col, f"={cell}", styles.get("qty"), float(value))


def _difference(
    ws: Worksheet,
    styles: Styles,
    row: int,
    col: int,
    value: Decimal | None,
    missing: str,
) -> None:
    """``=Now-Baseline`` (the two cells to its left), or a text saying why there is none."""
    if value is None:
        ws.write_string(row, col, missing, styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO]))
        return
    now, before = xl_col_to_name(col - 1), xl_col_to_name(col - 2)
    formula = f"={now}{row + 1}-{before}{row + 1}"
    ws.write_formula(row, col, formula, styles.get("qty"), float(value))


def _items(
    ws: Worksheet, styles: Styles, row: int, b: int, items: list[ItemChange], cells: Cells
) -> int:
    _header(ws, styles, row, b, _ITEM_HEADERS)
    ws.freeze_panes(row + 1, 0)
    row += 1
    if not items:
        ws.write_string(row, b, "No item changed.", styles.get("text"))
        return row + 1
    for item in items:
        if b:
            ws.write_string(row, 0, item.block or "", styles.get("center"))
        ws.write_string(row, b, item.code, styles.get("center"))
        ws.write_string(row, b + 1, item.description, styles.get("text"))
        ws.write_string(row, b + 2, item.unit.value, styles.get("center"))
        ws.write_string(row, b + 3, item.change, styles.get("center"))
        _number(ws, styles, row, b + 4, item.baseline_total)
        totals = cells.get(item.block, ({}, {}))[1]
        _link(ws, styles, row, b + 5, totals.get(item.code), item.total)
        both = item.baseline_total is not None and item.total is not None
        _difference(
            ws, styles, row, b + 6, item.difference, "units differ" if both else "not measured"
        )
        ws.write_number(row, b + 7, item.lines_changed, styles.get("int"))
        fill = _LAPSED_FILL if item.verifications_lapsed else None
        ws.write_number(row, b + 8, item.verifications_lapsed, styles.get("int", fill))
        row += 1
    return row


def _lines(
    ws: Worksheet, styles: Styles, row: int, b: int, changes: TakeoffChanges, cells: Cells
) -> int:
    _header(ws, styles, row, b, _LINE_HEADERS)
    row += 1
    if not changes.lines:
        ws.write_string(row, b, "No line changed.", styles.get("text"))
        return row + 1
    items = {(item.block, item.code): item for item in changes.items}
    groups: dict[tuple[str | None, str], list[LineChange]] = {}
    for line in changes.lines:
        groups.setdefault((line.block, line.item_code), []).append(line)
    diff_col = xl_col_to_name(b + 6)
    for key, lines in groups.items():
        item = items[key]
        if b:
            ws.write_string(row, 0, item.block or "", styles.get("center"))
        ws.write_string(row, b, item.code, styles.get("center"))
        ws.merge_range(row, b + 1, row, b + 9, item.description, styles.get("item"))
        row += 1
        first = row
        line_cells = cells.get(item.block, ({}, {}))[0]
        for line in lines:
            if b:
                ws.write_string(row, 0, line.block or "", styles.get("center"))
            ws.write_string(row, b, line.item_code, styles.get("center"))
            ws.write_string(row, b + 1, line.level, styles.get("center"))
            text = line.description or line.location
            if line.description and line.location not in line.description:
                text = f"{line.location}: {line.description}"
            ws.write_string(row, b + 2, text, styles.get("text"))
            ws.write_string(row, b + 3, line.change, styles.get("center"))
            _number(ws, styles, row, b + 4, line.baseline_quantity)
            cell = line_cells.get(line.ref) if line.ref else None
            _link(ws, styles, row, b + 5, cell, line.quantity)
            _difference(ws, styles, row, b + 6, line.difference, "-")
            ws.write_string(row, b + 7, "; ".join(line.what), styles.get("text"))
            if line.ref and cell is not None:
                sheet, address = cell.rsplit("!", 1)
                target = f"internal:{sheet}!A{address.rsplit('$', 1)[-1]}"
                ws.write_url(row, b + 8, target, styles.get("center"), string=line.ref)
            else:
                ws.write_string(
                    row, b + 8, line.ref or f"was {line.baseline_ref}", styles.get("center")
                )
            if line.verification_lapsed:
                what = "no longer measured" if line.change == "removed" else "changed since"
                note = f"VERIFIED in the baseline; {what}: check it again"
                ws.write_string(row, b + 9, note, styles.get("text", _LAPSED_FILL))
            else:
                ws.write_blank(row, b + 9, None, styles.get("text"))
            row += 1
        ws.write_string(row, b + 2, "Sum of the differences", styles.get("subtotal_label"))
        fill = FILL_FOR_STATUS.get(item.line_difference_status)
        assert item.line_difference is not None  # an item with lines changed has their sum
        ws.write_formula(
            row,
            b + 6,
            f"=SUM({diff_col}{first + 1}:{diff_col}{row})",
            styles.get("total", fill),
            float(item.line_difference),
        )
        row += 2
    return row
