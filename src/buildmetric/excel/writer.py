"""Workbook writer.

Every formula is written together with its cached value from the engine, so the workbook shows
correct numbers even where Excel does not recalculate (Protected View, previews, other parsers).
This module performs no quantity arithmetic: all numbers come from the TakeoffResult.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import xlsxwriter
from xlsxwriter.utility import xl_col_to_name
from xlsxwriter.worksheet import Worksheet

from buildmetric.excel.changes import CHANGES, Cells, changes_width, write_changes
from buildmetric.excel.consumption import (
    CONSUMPTION,
    consumption_sheet_width,
    write_consumption_sheet,
)
from buildmetric.excel.deviation import (
    COMPARATIVE,
    REVISED_ABSTRACT,
    write_comparative_statement,
    write_revised_abstract,
)
from buildmetric.excel.names import SheetNames, block_prefixes, sheet_ref
from buildmetric.excel.profile import DEFAULT_PROFILE, TemplateProfile, resolve_profile
from buildmetric.excel.readiness import Readiness, estimate_readiness, takeoff_readiness
from buildmetric.excel.running_bill import RUNNING_BILL, write_running_bill
from buildmetric.excel.running_bill import WIDTH as BILL_WIDTH
from buildmetric.excel.styles import (
    FILL_FOR_SEVERITY,
    FILL_FOR_STATUS,
    Styles,
    apply_print_setup,
    write_signoff_footer,
)
from buildmetric.model.changes import TakeoffChanges
from buildmetric.model.enums import (
    LineForm,
    Provenance,
    Severity,
    Status,
    by_steel_unit,
    worst_status,
)
from buildmetric.model.hand import by_hand_text
from buildmetric.model.results import (
    AmountLine,
    AmountSection,
    BarSchedule,
    BbsLine,
    BlockResult,
    EstimateAmounts,
    EstimateItem,
    EstimateResult,
    FrustumTerms,
    Issue,
    MeasurementLine,
    RunningBill,
    TakeoffResult,
)
from buildmetric.rules.ruleset import BbsRules, RuleSet

MEASUREMENT = "Measurement"
SHEETS = ("Summary", MEASUREMENT, "Abstract", "Schedules", "Review", "Trace")
#: The bar bending schedule: written after the Abstract when the model has bar groups.
BBS = "BBS"
#: The steel abstract: after the BBS sheet, when steel items weigh the schedule.
STEEL = "Steel Abstract"
#: A single project's sheets keep these plain names (formulas use them bare).
PROJECT_SHEETS = SheetNames()
assert (PROJECT_SHEETS.measurement, PROJECT_SHEETS.bbs, PROJECT_SHEETS.steel) == (
    MEASUREMENT,
    BBS,
    STEEL,
)


def sheet_names(
    result: TakeoffResult,
    *,
    changes: bool = False,
    profile: TemplateProfile | str | Path | None = None,
) -> tuple[str, ...]:
    """The workbook's sheets, in order: the BBS sheet only with a bar bending schedule, the
    Steel Abstract only with steel items weighing it, the Changes only against a baseline."""
    prof = resolve_profile(profile)
    s = prof.sheets
    since = (s.changes,) if changes else ()
    return (
        s.summary,
        *_building_sheets(result, SheetNames.from_sheets(s)),
        *since,
        s.review,
        s.trace,
    )


def _building_sheets(result: TakeoffResult, names: SheetNames) -> tuple[str, ...]:
    """One building's sheets, in order: Measurement, Abstract, the BBS and the Steel Abstract
    when it has them, Schedules."""
    extra = (names.bbs,) if result.bbs is not None else ()
    extra += (names.steel,) if result.steel is not None else ()
    return (names.measurement, names.abstract, *extra, names.schedules)


#: The sheet of a priced estimate's extra items.
EXTRA_ITEMS = "Extra Items"
#: An estimate's own sheets; each block's come between its Abstract (or its Extra Items) and
#: the Changes (against a baseline) or the Review.
ESTIMATE_SHEETS = (
    "Summary",
    COMPARATIVE,
    REVISED_ABSTRACT,
    RUNNING_BILL,
    "Abstract",
    EXTRA_ITEMS,
    CONSUMPTION,
    CHANGES,
    "Review",
    "Trace",
)


def _reserved_estimate_sheets(prof: TemplateProfile) -> tuple[str, ...]:
    s = prof.sheets
    return (
        s.summary,
        s.comparative,
        s.revised_abstract,
        s.running_bill,
        s.abstract,
        s.extra_items,
        s.consumption,
        s.changes,
        s.review,
        s.trace,
    )


def estimate_sheet_names(
    result: EstimateResult,
    *,
    changes: bool = False,
    profile: TemplateProfile | str | Path | None = None,
) -> tuple[str, ...]:
    """The estimate workbook's sheets, in order: the Summary, the Comparative Statement and
    Revised Abstract (when progress, original T.S. or adjustments are given), the RA Bill (when
    a progress bill is recorded), the Abstract of all blocks (priced, when the estimate has an
    agreement or extra items), the Extra Items when it has them, Materials Consumption when tracked,
    each block's sheets (a project's, their names begun by the block's prefix: "A Measurement"), the
    Changes against a baseline, then the Review and the Trace of all blocks."""
    prof = resolve_profile(profile)
    s = prof.sheets
    b_sheets = _block_sheets(result, prof)
    blocks = (name for block in result.blocks for name in b_sheets[block.id][1])
    amounts = result.amounts
    extra = (s.extra_items,) if amounts is not None and amounts.extra is not None else ()
    cons = (s.consumption,) if result.consumption is not None else ()
    since = (s.changes,) if changes else ()
    dev = (s.comparative, s.revised_abstract) if result.deviation is not None else ()
    dev += (s.running_bill,) if result.running_bill is not None else ()
    return (s.summary, *dev, s.abstract, *extra, *cons, *blocks, *since, s.review, s.trace)


def estimate_block_prefixes(
    block_ids: list[str], *, profile: TemplateProfile | str | Path | None = None
) -> dict[str, str]:
    """Block id -> the prefix its sheets' names begin with in the estimate workbook."""
    prof = resolve_profile(profile)
    s = prof.sheets
    suffixes = tuple(f" {getattr(s, f.name)}" for f in fields(SheetNames))
    return block_prefixes(block_ids, reserved=_reserved_estimate_sheets(prof), suffixes=suffixes)


def _block_sheets(
    result: EstimateResult, prof: TemplateProfile = DEFAULT_PROFILE
) -> dict[str, tuple[SheetNames, tuple[str, ...]]]:
    """Block id -> the names of its sheets, and those it has, in order."""
    prefixes = estimate_block_prefixes([b.id for b in result.blocks], profile=prof)
    out: dict[str, tuple[SheetNames, tuple[str, ...]]] = {}
    for block in result.blocks:
        names = SheetNames.from_sheets(prof.sheets, prefixes[block.id])
        out[block.id] = (names, _building_sheets(block.result, names))
    return out


# Measurement sheet columns (0-based). M and N are hidden helper columns used by the Abstract;
# O and P (a steel line's bar diameter and its item's unit) by the Steel Abstract.
COL_SL, COL_BOQ, COL_DESC, COL_NOS, COL_L, COL_B, COL_H, COL_QTY, COL_UNIT = range(9)
COL_REF, COL_STATUS, COL_NOTES, COL_ITEM, COL_LEVEL, COL_DIA, COL_STEEL_UNIT = range(9, 16)
MEAS_HEADERS = (
    "SL No.",
    "BOQ No.",
    "Description of work",
    "Nos",
    "Length (m)",
    "Width (m)",
    "Height (m)",
    "Quantity",
    "Unit",
    "Ref",
    "Status",
    "Notes",
)


def write_workbook(
    result: TakeoffResult,
    path: str | Path,
    *,
    generated_at: datetime | None = None,
    where: dict[str, str] | None = None,
    changes: TakeoffChanges | None = None,
    profile: TemplateProfile | str | Path | None = None,
) -> Path:
    """``where``: model entity id -> where on the drawings it was read (e.g. "plan.pdf p.1"),
    for the Trace sheet. ``changes``: the takeoff against a baseline (``takeoff.changes``),
    written on a Changes sheet. ``profile``: workbook template profile."""
    if changes is not None and changes.kind != "project":
        raise ValueError("the changes of an estimate go in the estimate's workbook")
    prof = resolve_profile(profile)
    s = prof.sheets
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    when = generated_at or datetime.now().replace(microsecond=0)
    places = result.ruleset.rounding.quantity_decimals

    # Text from the model (later: from drawings) must never become a formula or a hyperlink.
    workbook = xlsxwriter.Workbook(
        str(path), {"strings_to_formulas": False, "strings_to_urls": False}
    )
    try:
        workbook.set_properties(
            {
                "title": result.model.project.name_of_work,
                "subject": f"Detailed measurement - {result.model.project.building}",
                "author": "BuildMetric",
                "comments": f"BuildMetric {result.engine_version}; rule set {result.ruleset.ref}",
                "created": when,
            }
        )
        styles = Styles(workbook, places, profile=prof)
        named = sheet_names(result, changes=changes is not None, profile=prof)
        sheets = {name: workbook.add_worksheet(name) for name in named}
        part = _Part(result, SheetNames.from_sheets(s), None, where or {})
        totals = _building(sheets, styles, part, prof)
        if changes is not None:
            ws = sheets[s.changes]
            subtitle = f"Changes since baseline '{changes.baseline_label}'"
            row = _title(ws, styles, result, subtitle, changes_width(changes), prof)
            write_changes(
                ws,
                styles,
                row,
                changes,
                {None: (part.line_cells, totals)},
                paper_code=prof.paper_code,
            )
        review = sheets[s.review]
        _review(
            review,
            styles,
            _title(review, styles, result, "Review & Assumptions", 6, prof),
            [part],
            profile=prof,
        )
        trace = sheets[s.trace]
        _trace(
            trace,
            styles,
            _title(trace, styles, result, TRACE_TITLE, len(TRACE_COLUMNS), prof),
            [part],
            profile=prof,
        )
        ready = takeoff_readiness(result)
        _summary(sheets[s.summary], styles, result, when, prof, ready)
        _mark_draft(workbook, ready)
        sheets[s.summary].activate()
    finally:
        workbook.close()
    return path


def write_estimate_workbook(
    result: EstimateResult,
    path: str | Path,
    *,
    generated_at: datetime | None = None,
    where: dict[str, dict[str, str]] | None = None,
    changes: TakeoffChanges | None = None,
    profile: TemplateProfile | str | Path | None = None,
) -> Path:
    """The workbook of an estimate: its Summary; the Abstract of all blocks (each block's item
    total linked from its own measurement sheet, and their sum); each block's sheets, as a
    project's; the Changes against a baseline (``changes``); then the Review and the Trace of
    all blocks. ``where``: block id -> model entity id -> where on the drawings it was read."""
    if changes is not None and changes.kind != "estimate":
        raise ValueError("the changes of a project go in the project's workbook")
    prof = resolve_profile(profile)
    s = prof.sheets
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    when = generated_at or datetime.now().replace(microsecond=0)
    places = max(block.result.ruleset.rounding.quantity_decimals for block in result.blocks)
    workbook = xlsxwriter.Workbook(
        str(path), {"strings_to_formulas": False, "strings_to_urls": False}
    )
    try:
        refs = sorted({block.result.ruleset.ref for block in result.blocks})
        workbook.set_properties(
            {
                "title": result.estimate.info.name_of_work,
                "subject": f"Estimate - {len(result.blocks)} block(s)",
                "author": "BuildMetric",
                "comments": f"BuildMetric {result.engine_version}; rule set {', '.join(refs)}",
                "created": when,
            }
        )
        styles = Styles(workbook, places, profile=prof)
        named_sheets = estimate_sheet_names(result, changes=changes is not None, profile=prof)
        sheets = {name: workbook.add_worksheet(name) for name in named_sheets}
        named = _block_sheets(result, prof)
        parts = [
            _Part(block.result, named[block.id][0], block.id, (where or {}).get(block.id, {}))
            for block in result.blocks
        ]
        totals = {part.block: _building(sheets, styles, part, prof) for part in parts}
        if changes is not None:
            ws = sheets[s.changes]
            subtitle = f"Changes since baseline '{changes.baseline_label}' - all blocks"
            row = _estimate_heading(ws, styles, result, subtitle, changes_width(changes), prof)
            cells: Cells = {part.block: (part.line_cells, totals[part.block]) for part in parts}
            write_changes(ws, styles, row, changes, cells, paper_code=prof.paper_code)
        grand: list[tuple[str, str | None, Decimal | None, Status | None]] = []
        if result.amounts is None:
            _estimate_abstract(sheets[s.abstract], styles, result, parts, totals, places, prof)
        else:
            extra = None
            if result.amounts.extra is not None:
                extra = _extra_items(
                    sheets[s.extra_items],
                    styles,
                    result,
                    result.amounts,
                    parts,
                    totals,
                    places,
                    prof,
                )
            grand = _priced_abstract(
                sheets[s.abstract],
                styles,
                result,
                result.amounts,
                parts,
                totals,
                places,
                extra,
                prof,
            )
        if result.deviation is not None:
            dev = result.deviation
            rev_subtitle = (
                f"Revised Bill Abstract - up to {dev.latest_bill}"
                if dev.latest_bill
                else "Revised Bill Abstract - all blocks"
            )
            rev_refs = write_revised_abstract(
                sheets[s.revised_abstract],
                styles,
                _estimate_heading(
                    sheets[s.revised_abstract],
                    styles,
                    result,
                    rev_subtitle,
                    15 + len(parts),
                    prof,
                ),
                result,
                totals,
                places,
                profile=prof,
            )
            comp_subtitle = (
                f"Comparative Statement - up to {dev.latest_bill}"
                if dev.latest_bill
                else "Comparative Statement - all blocks"
            )
            grand += write_comparative_statement(
                sheets[s.comparative],
                styles,
                _estimate_heading(sheets[s.comparative], styles, result, comp_subtitle, 22, prof),
                result,
                rev_refs,
                profile=prof,
            )
            if result.running_bill is not None:
                grand += write_running_bill(
                    sheets[s.running_bill],
                    styles,
                    _estimate_heading(
                        sheets[s.running_bill],
                        styles,
                        result,
                        _bill_title(result.running_bill),
                        BILL_WIDTH,
                        prof,
                    ),
                    result,
                    rev_refs,
                    profile=prof,
                )
        mat_summary: list[tuple[str, str, Decimal | None, Status]] = []
        if result.consumption is not None:
            mat_summary = write_consumption_sheet(
                sheets[s.consumption],
                styles,
                _estimate_heading(
                    sheets[s.consumption],
                    styles,
                    result,
                    "Materials Consumption Statement - all blocks",
                    consumption_sheet_width(result),
                    prof,
                ),
                result,
                totals,
                profile=prof,
            )
        review = sheets[s.review]
        subtitle = "Review & Assumptions - all blocks"
        _review(
            review,
            styles,
            _estimate_heading(review, styles, result, subtitle, 7, prof),
            parts,
            result.issues,
            result.amounts,
            profile=prof,
        )
        trace = sheets[s.trace]
        subtitle = f"{TRACE_TITLE} - all blocks"
        width = len(TRACE_COLUMNS) + 1
        _trace(
            trace,
            styles,
            _estimate_heading(trace, styles, result, subtitle, width, prof),
            parts,
            profile=prof,
        )
        ready = estimate_readiness(result)
        _estimate_summary(
            sheets[s.summary],
            styles,
            result,
            parts,
            when,
            grand,
            mat_summary,
            profile=prof,
            ready=ready,
        )
        _mark_draft(workbook, ready)
        sheets[s.summary].activate()
    finally:
        workbook.close()
    return path


def _bill_title(bill: RunningBill) -> str:
    dated = f" dated {bill.date}" if bill.date else ""
    before = f" (previous bill: {bill.previous_bill})" if bill.previous_bill else ""
    return f"Running Account Bill {bill.bill}{dated}{before}"


def _estimate_heading(
    ws: Worksheet,
    styles: Styles,
    result: EstimateResult,
    subtitle: str,
    width: int,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> int:
    """The estimate's title rows, warning while any block's rule set or the template profile is
    not confirmed."""
    pending: dict[str, list[str]] = {}
    for block in result.blocks:
        rules = block.result.ruleset
        if rules.status != "CONFIRMED":
            pending.setdefault(f"{rules.ref} is {rules.status}", []).append(block.id)
    warnings: list[str] = []
    if pending:
        which = "; ".join(
            f"rule set {text} in block(s) {', '.join(ids)}" for text, ids in pending.items()
        )
        warnings.append(
            f"Not confirmed: {which}. Measurement conventions must be confirmed by the "
            "engineer-in-charge. See the Review sheet."
        )
    if profile.status != "CONFIRMED":
        warnings.append(
            f"Template profile {profile.id} is {profile.status}: confirm headings and format."
        )
    name = result.estimate.info.name_of_work
    return _heading(
        ws, styles, name, subtitle, width, " ".join(warnings) or None, profile.header_lines
    )


def _estimate_abstract(
    ws: Worksheet,
    styles: Styles,
    result: EstimateResult,
    parts: list[_Part],
    totals: dict[str | None, dict[str, str]],
    places: int,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> None:
    """For each BOQ item, each block's total as its measurement sheet gives it (a link to that
    cell; blank where the block does not measure the item) and their sum, with the item's
    status (the worst of its blocks', NEEDS_REVIEW where they cannot be added up)."""
    lbl = profile.labels
    total_col = 4 + len(parts)
    row = _estimate_heading(
        ws, styles, result, "Abstract of Quantities - all blocks", total_col + 2, profile
    )
    blocks = {block.id: block for block in result.blocks}
    headers = [lbl.sl_no, lbl.boq_no, lbl.description, lbl.unit]
    headers += [_block_header(blocks[part.block or ""]) for part in parts]
    headers += ["Total", lbl.status]
    for col, text in enumerate(headers):
        ws.write_string(row, col, text, styles.get("header"))
    ws.set_column(0, 1, 8)
    ws.set_column(2, 2, 50)
    ws.set_column(3, 3, 7)
    ws.set_column(4, total_col, 14)
    ws.set_column(total_col + 1, total_col + 1, 14)
    ws.freeze_panes(row + 1, 0)
    first, last = xl_col_to_name(4), xl_col_to_name(total_col - 1)
    row += 1
    for sl, item in enumerate(result.items, start=1):
        excel_row = row + 1
        fill = FILL_FOR_STATUS.get(item.status)
        ws.write_number(row, 0, sl, styles.get("center"))
        ws.write_string(row, 1, item.code, styles.get("center"))
        ws.write_string(row, 2, item.description, styles.get("text"))
        ws.write_string(row, 3, item.unit.value, styles.get("center"))
        for j, part in enumerate(parts):
            value = item.block_totals.get(part.block or "")
            if value is None:
                ws.write_blank(row, 4 + j, None, styles.get("qty"))
                continue
            cell = totals[part.block][item.code]
            ws.write_formula(row, 4 + j, f"={cell}", styles.get("qty"), float(value))
        if item.total is None:
            why = "UNITS DIFFER" if item.measured else NOT_MEASURED
            ws.write_string(row, total_col, why, styles.get("text", fill))
        else:
            ws.write_formula(
                row,
                total_col,
                f"=ROUND(SUM({first}{excel_row}:{last}{excel_row}),{places})",
                styles.get("total"),
                float(item.total),
            )
        ws.write_string(row, total_col + 1, item.status.value, styles.get("text", fill))
        row += 1
    ws.write_string(
        row + 1,
        2,
        "Each block's figure is its item total on its own measurement sheet, rounded as its "
        "rule set says; the total adds them up.",
        styles.get("value"),
    )
    write_signoff_footer(ws, styles, row + 2, profile.signoff_roles)
    _print_setup(ws, landscape=True, profile=profile)


#: In place of an item's total none of whose lines has a quantity: not known is not 0.
NOT_MEASURED = "Not measured"
#: An amount the engine could not work out (a missing rate, quantity or rule).
NO_AMOUNT = "-"


def _block_links(
    ws: Worksheet,
    styles: Styles,
    row: int,
    col: int,
    item: EstimateItem | None,
    parts: list[_Part],
    totals: dict[str | None, dict[str, str]],
) -> None:
    """Each block's total of ``item``: a link to its cell on the block's measurement sheet
    (blank where the block does not measure it)."""
    for j, part in enumerate(parts):
        value = None if item is None else item.block_totals.get(part.block or "")
        if item is None or value is None:
            ws.write_blank(row, col + j, None, styles.get("qty"))
            continue
        cell = totals[part.block][item.code]
        ws.write_formula(row, col + j, f"={cell}", styles.get("qty"), float(value))


def _measured_qty(
    ws: Worksheet,
    styles: Styles,
    row: int,
    col: int,
    line: AmountLine,
    first: int,
    places: int,
) -> None:
    """The blocks' quantity of a priced item: the sum of its block links (columns ``first`` to
    ``col`` - 1), or why there is none."""
    fill = FILL_FOR_STATUS.get(line.measured_status)
    if line.measured_qty is None:
        text = "UNITS DIFFER" if line.measured else "not measured"
        ws.write_string(row, col, text, styles.get("text", fill))
        return
    r = row + 1
    span = f"{xl_col_to_name(first)}{r}:{xl_col_to_name(col - 1)}{r}"
    ws.write_formula(
        row, col, f"=ROUND(SUM({span}),{places})", styles.get("qty"), float(line.measured_qty)
    )


def _money(
    ws: Worksheet,
    styles: Styles,
    row: int,
    col: int,
    formula: str,
    value: Decimal | None,
    places: int,
    *,
    total: bool = False,
    fill: str | None = None,
) -> None:
    """An amount: its formula with the engine's value, or NO_AMOUNT where the engine has none,
    filled as the status of its figure says."""
    if value is None:
        ws.write_string(row, col, NO_AMOUNT, styles.get("center", fill))
    else:
        ws.write_formula(
            row, col, formula, styles.money(places, total=total, fill=fill), float(value)
        )


def _number_or_missing(
    ws: Worksheet, styles: Styles, row: int, col: int, value: Decimal | None, kind: str
) -> None:
    if value is None:
        ws.write_string(
            row, col, "not given", styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO])
        )
    else:
        ws.write_number(row, col, float(value), styles.get(kind))


def _charge_text(section: AmountSection, index: int) -> str:
    charge = section.charges[index].charge
    of = "the total" if charge.base == "total" else "the total and the charges above"
    return f"{charge.name}: {_number(charge.percent)}% of {of}"


def _charge_rows(
    ws: Worksheet,
    styles: Styles,
    row: int,
    section: AmountSection,
    total_row: int,
    cols: dict[str, int],
    places: int,
    label_col: int,
    remark_col: int,
    status_col: int,
) -> tuple[int, int]:
    """The section's charges below its total row (``total_row``, 1-based), each
    ROUND(base x percent / 100, charge_decimals) with its percentage in the ``pct`` column, then
    the total with the charges. ``cols``: "agreement" and/or "measured" -> the column of those
    amounts. Returns the next free row and the (1-based) row of the total with charges."""
    if not section.charges:
        return row, total_row
    pct = xl_col_to_name(cols["pct"])
    status = worst_status([section.agreement_status or Status.CALCULATED, section.measured_status])
    fill = FILL_FOR_STATUS.get(status)
    for index, charge in enumerate(section.charges):
        r = row + 1
        ws.write_string(row, label_col, _charge_text(section, index), styles.get("text"))
        ws.write_number(row, cols["pct"], float(charge.charge.percent), styles.get("percent"))
        for kind, value, col_status in (
            ("agreement", charge.agreement, section.agreement_status),
            ("measured", charge.measured, section.measured_status),
        ):
            if kind not in cols:
                continue
            c = xl_col_to_name(cols[kind])
            base = (
                f"{c}{total_row}"
                if charge.charge.base == "total"
                else f"SUM({c}{total_row}:{c}{r - 1})"
            )
            formula = f"=ROUND({base}*{pct}{r}/100,{places})"
            _money(
                ws,
                styles,
                row,
                cols[kind],
                formula,
                value,
                places,
                fill=FILL_FOR_STATUS.get(col_status) if col_status else None,
            )
        ws.write_string(row, status_col, status.value, styles.get("text", fill))
        ws.write_string(row, remark_col, charge.charge.citation, styles.get("text"))
        row += 1
    last = row
    ws.write_string(row, label_col, "Total with the charges", styles.get("total_label"))
    ws.write_string(row, status_col, status.value, styles.get("text", fill))
    for kind, value, col_status in (
        ("agreement", section.agreement_with_charges, section.agreement_status),
        ("measured", section.measured_with_charges, section.measured_status),
    ):
        if kind in cols:
            c = xl_col_to_name(cols[kind])
            _money(
                ws,
                styles,
                row,
                cols[kind],
                f"=SUM({c}{total_row}:{c}{last})",
                value,
                places,
                total=True,
                fill=FILL_FOR_STATUS.get(col_status) if col_status else None,
            )
    return row + 1, row + 1


def _extra_items(
    ws: Worksheet,
    styles: Styles,
    result: EstimateResult,
    amounts: EstimateAmounts,
    parts: list[_Part],
    totals: dict[str | None, dict[str, str]],
    places: int,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> tuple[str, Decimal | None]:
    """The Extra Items sheet: each extra item's blocks' quantities (links), their total, its
    rate and amount, rate source and approval; the total, the extra items' charges and the
    total with them. Returns that last cell (absolute, with its sheet) and its value."""
    lbl = profile.labels
    cur = profile.currency
    section = amounts.extra
    assert section is not None
    rules = amounts.rules
    money = rules.item_decimals if rules else 2
    charge_places = rules.charge_decimals if rules else 2
    qty_col = 5 + len(parts)
    rate_col, amount_col = qty_col + 1, qty_col + 2
    source_col, approval_col, status_col, remark_col = range(qty_col + 3, qty_col + 7)
    row = _estimate_heading(
        ws, styles, result, f"{profile.sheets.extra_items} - all blocks", remark_col + 1, profile
    )
    blocks = {block.id: block for block in result.blocks}
    headers = [lbl.sl_no, lbl.boq_no, "Reference", lbl.description, lbl.unit]
    headers += [_block_header(blocks[part.block or ""]) for part in parts]
    headers += [
        lbl.quantity,
        f"Rate ({cur})",
        f"Amount ({cur})",
        "Rate source",
        "Approval",
        lbl.status,
        "Remark",
    ]
    for col, text in enumerate(headers):
        ws.write_string(row, col, text, styles.get("header"))
    ws.set_column(0, 1, 8)
    ws.set_column(2, 2, 16)
    ws.set_column(3, 3, 50)
    ws.set_column(4, 4, 7)
    ws.set_column(5, amount_col, 14)
    ws.set_column(source_col, approval_col, 24)
    ws.set_column(status_col, status_col, 14)
    ws.set_column(remark_col, remark_col, 40)
    ws.freeze_panes(row + 1, 0)
    row += 1
    first = row + 1
    measured = {item.code: item for item in result.items}
    for sl, line in enumerate(section.lines, start=1):
        r = row + 1
        fill = FILL_FOR_STATUS.get(line.status)
        ws.write_number(row, 0, sl, styles.get("center"))
        ws.write_string(row, 1, line.code, styles.get("center"))
        ws.write_string(row, 2, line.reference or "", styles.get("text"))
        ws.write_string(row, 3, line.description, styles.get("text"))
        ws.write_string(row, 4, line.unit.value, styles.get("center"))
        _block_links(ws, styles, row, 5, measured.get(line.code), parts, totals)
        _measured_qty(ws, styles, row, qty_col, line, 5, places)
        _number_or_missing(ws, styles, row, rate_col, line.rate, "rate")
        q, rt = xl_col_to_name(qty_col), xl_col_to_name(rate_col)
        _money(
            ws,
            styles,
            row,
            amount_col,
            f"=ROUND({q}{r}*{rt}{r},{money})",
            line.measured_amount,
            money,
            fill=fill,
        )
        ws.write_string(
            row,
            source_col,
            line.rate_source or "not given",
            styles.get("text", None if line.rate_source else FILL_FOR_STATUS[Status.NEEDS_REVIEW]),
        )
        ws.write_string(row, approval_col, line.approval or "", styles.get("text"))
        ws.write_string(row, status_col, line.status.value, styles.get("text", fill))
        ws.write_string(row, remark_col, line.remark or "", styles.get("text"))
        row += 1
    last = row
    a = xl_col_to_name(amount_col)
    ws.write_string(row, 3, "Total of the extra items", styles.get("total_label"))
    _money(
        ws,
        styles,
        row,
        amount_col,
        f"=SUM({a}{first}:{a}{last})",
        section.measured_total,
        money,
        total=True,
        fill=FILL_FOR_STATUS.get(section.measured_status),
    )
    status_fill = FILL_FOR_STATUS.get(section.measured_status)
    ws.write_string(row, status_col, section.measured_status.value, styles.get("text", status_fill))
    total_row = row + 1
    row += 1
    row, with_row = _charge_rows(
        ws,
        styles,
        row,
        section,
        total_row,
        {"measured": amount_col, "pct": rate_col},
        charge_places,
        3,
        remark_col,
        status_col,
    )
    ws.write_string(
        row + 1,
        3,
        "Each block's figure is its item total on its own measurement sheet; an amount is "
        "ROUND(quantity x rate), as the rule set's amount rules say. '-': no amount (see the "
        "Review sheet).",
        styles.get("value"),
    )
    _print_setup(ws, landscape=True, profile=profile)
    cell = f"{sheet_ref(profile.sheets.extra_items)}!${a}${with_row}"
    return cell, section.measured_with_charges


def _block_header(block: BlockResult) -> str:
    """A block's column heading: its name, and its id when that differs."""
    return block.name if block.name == block.id else f"{block.name} ({block.id})"


def _priced_abstract(
    ws: Worksheet,
    styles: Styles,
    result: EstimateResult,
    amounts: EstimateAmounts,
    parts: list[_Part],
    totals: dict[str | None, dict[str, str]],
    places: int,
    extra: tuple[str, Decimal | None] | None,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> list[tuple[str, str | None, Decimal | None, Status | None]]:
    """The Abstract of a priced estimate: A, each agreement item (under its headings) with its
    agreement quantity, rate and amount, each block's quantity (links), their total and its
    amount; the total, the charges and the total with them. B, the extra items with their
    charges (from the Extra Items sheet). C, items measured that have no rate. Then the grand
    totals. Returns the grand totals (label, cell, value, status) for the Summary."""
    lbl = profile.labels
    cur = profile.currency
    abs_ref = sheet_ref(profile.sheets.abstract)
    rules = amounts.rules
    money = rules.item_decimals if rules else 2
    charge_places = rules.charge_decimals if rules else 2
    total_places = rules.total_decimals if rules else 0
    n = len(parts)
    aq_col, rate_col, aa_col = 4, 5, 6
    qty_col = 7 + n
    ma_col, status_col, remark_col = qty_col + 1, qty_col + 2, qty_col + 3
    row = _estimate_heading(
        ws, styles, result, "Abstract of Cost - all blocks", remark_col + 1, profile
    )
    blocks = {block.id: block for block in result.blocks}
    headers = [lbl.sl_no, lbl.boq_no, lbl.description, lbl.unit, "Agreement qty", f"Rate ({cur})"]
    headers += [f"Agreement amount ({cur})"]
    headers += [_block_header(blocks[part.block or ""]) for part in parts]
    headers += ["Measured qty", f"Measured amount ({cur})", lbl.status, "Remark"]
    for col, text in enumerate(headers):
        ws.write_string(row, col, text, styles.get("header"))
    ws.set_column(0, 1, 8)
    ws.set_column(2, 2, 50)
    ws.set_column(3, 3, 7)
    ws.set_column(4, ma_col, 14)
    ws.set_column(status_col, status_col, 14)
    ws.set_column(remark_col, remark_col, 44)
    ws.freeze_panes(row + 1, 0)
    row += 1
    measured = {item.code: item for item in result.items}
    e, f, g = xl_col_to_name(aq_col), xl_col_to_name(rate_col), xl_col_to_name(aa_col)
    q, m = xl_col_to_name(qty_col), xl_col_to_name(ma_col)
    sl = 0
    grand: list[tuple[str, str | None, Decimal | None, Status | None]] = []
    agreement_row: int | None = None  # the (1-based) row of A's total with its charges

    def status_cell(r: int, status: Status | None) -> None:
        if status is not None:
            ws.write_string(
                r, status_col, status.value, styles.get("text", FILL_FOR_STATUS.get(status))
            )

    section = amounts.agreement
    if section is not None:
        ws.write_string(row, 2, "A. Agreement items", styles.get("section"))
        row += 1
        first = row + 1
        heading: str | None = None
        for line in section.lines:
            if line.heading is not None and line.heading != heading:
                ws.write_string(row, 2, line.heading, styles.get("group"))
                row += 1
            heading = line.heading
            sl += 1
            r = row + 1
            ws.write_number(row, 0, sl, styles.get("center"))
            ws.write_string(row, 1, line.code, styles.get("center"))
            ws.write_string(row, 2, line.description, styles.get("text"))
            ws.write_string(row, 3, line.unit.value, styles.get("center"))
            _number_or_missing(ws, styles, row, aq_col, line.agreement_qty, "qty")
            _number_or_missing(ws, styles, row, rate_col, line.rate, "rate")
            _money(
                ws,
                styles,
                row,
                aa_col,
                f"=ROUND({e}{r}*{f}{r},{money})",
                line.agreement_amount,
                money,
                fill=FILL_FOR_STATUS.get(line.agreement_status or Status.MISSING_INFO),
            )
            _block_links(ws, styles, row, 7, measured.get(line.code), parts, totals)
            _measured_qty(ws, styles, row, qty_col, line, 7, places)
            _money(
                ws,
                styles,
                row,
                ma_col,
                f"=ROUND({q}{r}*{f}{r},{money})",
                line.measured_amount,
                money,
                fill=FILL_FOR_STATUS.get(line.measured_status),
            )
            status_cell(row, line.status)
            remark = [
                line.remark or "",
                f"To check: {line.review_note}" if line.review_note else "",
            ]
            ws.write_string(row, remark_col, " ".join(filter(None, remark)), styles.get("text"))
            row += 1
        last = row
        ws.write_string(row, 2, "Total of the agreement items", styles.get("total_label"))
        _money(
            ws,
            styles,
            row,
            aa_col,
            f"=SUM({g}{first}:{g}{last})",
            section.agreement_total,
            money,
            total=True,
            fill=FILL_FOR_STATUS.get(section.agreement_status or Status.MISSING_INFO),
        )
        _money(
            ws,
            styles,
            row,
            ma_col,
            f"=SUM({m}{first}:{m}{last})",
            section.measured_total,
            money,
            total=True,
            fill=FILL_FOR_STATUS.get(section.measured_status),
        )
        status_cell(
            row,
            worst_status([section.agreement_status or Status.CALCULATED, section.measured_status]),
        )
        total_row = row + 1
        row += 1
        row, with_row = _charge_rows(
            ws,
            styles,
            row,
            section,
            total_row,
            {"agreement": aa_col, "measured": ma_col, "pct": rate_col},
            charge_places,
            2,
            remark_col,
            status_col,
        )
        agreement_row = with_row

    if extra is not None and amounts.extra is not None:
        row += 1
        ws.write_string(
            row, 2, f"{'B' if section is not None else 'A'}. Extra items", styles.get("section")
        )
        row += 1
        ws.write_string(
            row,
            2,
            f"The extra items with their charges (sheet {profile.sheets.extra_items})",
            styles.get("text"),
        )
        cell, value = extra
        extra_fill = FILL_FOR_STATUS.get(amounts.extra.measured_status)
        _money(ws, styles, row, ma_col, f"={cell}", value, money, total=True, fill=extra_fill)
        status_cell(row, amounts.extra.measured_status)
        extra_row = row + 1
        row += 1
    else:
        extra_row = None

    if amounts.unpriced:
        row += 1
        ws.write_string(
            row,
            2,
            "Measured, with no rate (neither an agreement item nor an extra item)",
            styles.get("section"),
        )
        row += 1
        for line in amounts.unpriced:
            sl += 1
            ws.write_number(row, 0, sl, styles.get("center"))
            ws.write_string(row, 1, line.code, styles.get("center"))
            ws.write_string(row, 2, line.description, styles.get("text"))
            ws.write_string(row, 3, line.unit.value, styles.get("center"))
            _block_links(ws, styles, row, 7, measured.get(line.code), parts, totals)
            _measured_qty(ws, styles, row, qty_col, line, 7, places)
            _money(
                ws, styles, row, ma_col, "", None, money, fill=FILL_FOR_STATUS[Status.MISSING_INFO]
            )
            status_cell(row, line.status)
            ws.write_string(
                row,
                remark_col,
                "No rate: not in the agreement, not an extra item",
                styles.get("text"),
            )
            row += 1

    row += 1
    if agreement_row is not None:
        r = agreement_row
        label = f"Value of the agreement (grand total, to {total_places} decimals)"
        ws.write_string(row, 2, label, styles.get("total_label"))
        _money(
            ws,
            styles,
            row,
            aa_col,
            f"=ROUND({g}{r},{total_places})",
            amounts.agreement_grand_total,
            total_places,
            total=True,
            fill=FILL_FOR_STATUS.get(amounts.agreement_grand_status)
            if amounts.agreement_grand_status
            else None,
        )
        status_cell(row, amounts.agreement_grand_status)
        grand.append(
            (
                "Value of the agreement",
                f"{abs_ref}!${g}${row + 1}",
                amounts.agreement_grand_total,
                amounts.agreement_grand_status,
            )
        )
        row += 1
    terms = []
    # A section none of whose amounts is known has "-" there, which a formula cannot add up.
    for at, section in ((agreement_row, amounts.agreement), (extra_row, amounts.extra)):
        if at is not None and section and section.measured_with_charges is not None:
            terms.append(f"{m}{at}")
    label = f"Measured work priced (grand total, to {total_places} decimals)"
    ws.write_string(row, 2, label, styles.get("total_label"))
    _money(
        ws,
        styles,
        row,
        ma_col,
        f"=ROUND({'+'.join(terms)},{total_places})",
        amounts.measured_grand_total,
        total_places,
        total=True,
        fill=FILL_FOR_STATUS.get(amounts.measured_grand_status),
    )
    status_cell(row, amounts.measured_grand_status)
    grand.append(
        (
            "Measured work priced",
            f"{abs_ref}!${m}${row + 1}",
            amounts.measured_grand_total,
            amounts.measured_grand_status,
        )
    )
    row += 2
    ws.write_string(
        row,
        2,
        "Each block's figure is its item total on its own measurement sheet; the measured "
        "quantity adds them up. An amount is ROUND(quantity x rate), a charge ROUND(base x "
        "percent / 100), a grand total ROUND(total), to the decimals the rule set's amount rules "
        "give. '-': no amount (a rate, a quantity or the amount rules are missing: see the "
        "Review sheet).",
        styles.get("value"),
    )
    write_signoff_footer(ws, styles, row + 2, profile.signoff_roles)
    _print_setup(ws, landscape=True, profile=profile)
    return grand


def _amount_rules_text(amounts: EstimateAmounts) -> str:
    rules = amounts.rules
    if rules is None:
        return "none: no amount is worked out (see the Review sheet)"
    return (
        f"amounts to {rules.item_decimals} decimals, charges to {rules.charge_decimals}, the "
        f"grand totals to {rules.total_decimals} ({amounts.ruleset_ref})"
    )


def _per_block(result: EstimateResult, describe) -> str:
    """A fact of each block's takeoff, said once where the blocks agree."""
    found: dict[str, list[str]] = {}
    for block in result.blocks:
        found.setdefault(describe(block.result), []).append(block.id)
    if len(found) == 1:
        return f"{next(iter(found))} (all blocks)"
    return "; ".join(f"{', '.join(ids)}: {text}" for text, ids in found.items())


def _estimate_summary(
    ws: Worksheet,
    styles: Styles,
    result: EstimateResult,
    parts: list[_Part],
    when: datetime,
    grand: list[tuple[str, str | None, Decimal | None, Status | None]],
    mat_summary: list[tuple[str, str, Decimal | None, Status]] = (),
    *,
    profile: TemplateProfile = DEFAULT_PROFILE,
    ready: Readiness | None = None,
) -> None:
    info = result.estimate.info
    row = _estimate_heading(ws, styles, result, "Estimate Summary", 4, profile)
    row = _readiness_rows(ws, styles, row, ready or estimate_readiness(result))
    for col, width in enumerate((26, 60, 18, 18, 14, 14, 12, 14, 44, 50, 66)):
        ws.set_column(col, col, width)

    lines = [line for block in result.blocks for line in block.result.all_lines()]
    count = {status: sum(1 for ln in lines if ln.status == status) for status in Status}
    issues = [issue for _, issue in result.all_issues()]
    severity = {s: sum(1 for i in issues if i.severity == s) for s in Severity}
    facts = [
        ("Name of work", info.name_of_work),
        ("Client", info.client or ""),
        ("Agency", info.agency or ""),
        ("Agreement no.", info.agreement_no or ""),
        ("Blocks", ", ".join(f"{block.id} ({block.name})" for block in result.blocks)),
        ("Rule set", _per_block(result, _ruleset_status)),
        ("Rounding", _per_block(result, _rounding)),
        ("Engine", f"BuildMetric {result.engine_version}"),
        *(
            [("Template profile", f"{profile.name} ({profile.id}: {profile.status})")]
            if not profile.is_default
            else []
        ),
        ("Estimate file SHA-256", result.input_sha256 or "(not recorded)"),
        ("Generated", when.isoformat(sep=" ")),
        ("BOQ items", str(len(result.items))),
        ("Measurement lines", str(len(lines))),
        ("Lines verified", str(count[Status.VERIFIED])),
        ("Lines needing review", str(count[Status.NEEDS_REVIEW])),
        ("Lines with missing info", str(count[Status.MISSING_INFO] + count[Status.UNSUPPORTED])),
        (
            "Issues",
            f"{severity[Severity.ERROR]} error(s), {severity[Severity.WARNING]} warning(s), "
            f"{severity[Severity.INFO]} info",
        ),
    ]
    amounts = result.amounts
    if amounts is not None:
        facts += [
            ("Amount rules", _amount_rules_text(amounts)),
            ("Agreement items", str(len(amounts.agreement.lines) if amounts.agreement else 0)),
            ("Extra items", str(len(amounts.extra.lines) if amounts.extra else 0)),
            ("Measured items with no rate", str(len(amounts.unpriced))),
        ]
    if result.deviation is not None:
        dev = result.deviation
        facts += [
            ("Latest progress bill", dev.latest_bill or "(none)"),
            ("Adjustments", str(len(dev.adjustments))),
        ]
    if result.consumption is not None:
        facts += [("Materials tracked", str(len(result.consumption.materials)))]
    for key, value in facts:
        ws.write_string(row, 0, key, styles.get("key"))
        ws.write_string(row, 1, value, styles.get("value"))
        row += 1
    places = amounts.rules.total_decimals if amounts and amounts.rules else 0
    for key, cell, total, status in grand:
        ws.write_string(row, 0, key, styles.get("key"))
        fill = FILL_FOR_STATUS.get(status) if status else None
        if total is None or cell is None:
            ws.write_string(
                row, 1, "not worked out: see the Review sheet", styles.get("text", fill)
            )
        else:
            ws.write_formula(row, 1, f"={cell}", styles.money(places, fill=fill), float(total))
        ws.write_string(row, 2, status.value if status else "", styles.get("text", fill))
        row += 1
    if mat_summary:
        row += 1
        ws.write_string(row, 0, "Materials consumption", styles.get("section"))
        row += 1
        for key, cell, total, status in mat_summary:
            ws.write_string(row, 0, key, styles.get("key"))
            fill = FILL_FOR_STATUS.get(status)
            if total is None:
                ws.write_string(row, 1, "-", styles.get("center", fill))
            else:
                ws.write_formula(row, 1, f"={cell}", styles.get("qty", fill), float(total))
            ws.write_string(row, 2, status.value, styles.get("text", fill))
            row += 1

    row += 1
    ws.write_string(row, 0, "Blocks", styles.get("section"))
    row += 1
    headers = (
        "Block",
        "Name / building",
        "BOQ items",
        "Lines",
        "Needs review",
        "Missing info",
        "Verified",
        "Verifications lapsed",
        "Sheets",
        "Rule set",
        "Model SHA-256",
    )
    rules_col, lapsed_col = headers.index("Rule set"), headers.index("Verifications lapsed")
    for col, text in enumerate(headers):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1
    blocks = {block.id: block for block in result.blocks}
    attention = FILL_FOR_STATUS[Status.NEEDS_REVIEW]
    for part in parts:
        block = blocks[part.block or ""]
        block_result = part.result
        block_lines = list(block_result.all_lines())
        statuses = [ln.status for ln in block_lines]
        lapsed = block.verifications_lapsed
        cells: tuple[str | int, ...] = (
            part.block or "",
            f"{block.name} / {block_result.model.project.building}",
            len(block_result.items),
            len(block_lines),
            statuses.count(Status.NEEDS_REVIEW),
            statuses.count(Status.MISSING_INFO) + statuses.count(Status.UNSUPPORTED),
            statuses.count(Status.VERIFIED),
            "(no review)" if lapsed is None else lapsed,
            ", ".join(_building_sheets(block_result, part.names)),
            _ruleset_status(block_result),
            block_result.input_sha256 or "(not recorded)",
        )
        fills = {
            rules_col: attention if block_result.ruleset.status != "CONFIRMED" else None,
            lapsed_col: attention if lapsed else None,
        }
        for col, value in enumerate(cells):
            if isinstance(value, int):
                ws.write_number(row, col, value, styles.get("int", fills.get(col)))
            else:
                ws.write_string(row, col, value, styles.get("text", fills.get(col)))
        row += 1

    row += 1
    ws.write_string(row, 0, "Level parameters", styles.get("section"))
    row += 1
    level_headers = ("Block", "Level", "Name", "Plaster height (mm)", "Brick height (mm)")
    for col, text in enumerate(level_headers):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1
    for part in parts:
        for level in part.result.model.levels:
            ws.write_string(row, 0, part.block or "", styles.get("text"))
            ws.write_string(row, 1, level.id, styles.get("text"))
            ws.write_string(row, 2, level.name, styles.get("text"))
            for col, value in ((3, level.plaster_height_mm), (4, level.brick_height_mm)):
                if value is None:
                    ws.write_string(row, col, "not given", styles.get("text"))
                else:
                    ws.write_number(row, col, value, styles.get("int"))
            row += 1
    write_signoff_footer(ws, styles, row, profile.signoff_roles)
    _print_setup(ws, landscape=True, profile=profile)


@dataclass
class _Part:
    """One building in a workbook: a project's takeoff, or one block's of an estimate, with the
    names of its sheets."""

    result: TakeoffResult
    names: SheetNames
    #: The block's id (None: a single project; its Review and Trace have no Block column).
    block: str | None = None
    #: Model entity id -> where on the drawings it was read (the Trace sheet).
    where: dict[str, str] = field(default_factory=dict)
    #: Line Ref -> the absolute cell of its quantity on the measurement sheet (filled as the
    #: sheet is written; the Changes sheet links to them).
    line_cells: dict[str, str] = field(default_factory=dict)


def _building(
    sheets: dict[str, Worksheet],
    styles: Styles,
    part: _Part,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> dict[str, str]:
    """The sheets of one building: Measurement, Abstract, the BBS and the Steel Abstract when it
    has them, Schedules. Returns BOQ code -> the absolute cell of its total."""
    result, names = part.result, part.names
    places = result.ruleset.rounding.quantity_decimals
    weight_cells: dict[tuple[str, int], tuple[str, str]] = {}
    dia_cells: dict[int, tuple[str, str, str, str]] = {}
    if result.bbs is not None:
        weight_cells, dia_cells = _bbs(
            sheets[names.bbs], styles, result, result.bbs, names, profile
        )
    total_cells, body = _measurement(
        sheets[names.measurement],
        styles,
        result,
        places,
        weight_cells,
        names,
        part.line_cells,
        profile,
    )
    _abstract(sheets[names.abstract], styles, result, total_cells, body, places, names, profile)
    if result.steel is not None:
        _steel(sheets[names.steel], styles, result, total_cells, dia_cells, names, profile)
    _schedules(sheets[names.schedules], styles, result, profile)
    return total_cells


def _title(
    ws: Worksheet,
    styles: Styles,
    result: TakeoffResult,
    subtitle: str,
    width: int,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> int:
    """Writes title rows; returns the next free row."""
    warnings: list[str] = []
    if result.ruleset.status != "CONFIRMED":
        warnings.append(
            f"Rule set {result.ruleset.ref} is {result.ruleset.status}: measurement conventions "
            "must be confirmed by the engineer-in-charge. See the Review sheet."
        )
    if profile.status != "CONFIRMED":
        warnings.append(
            f"Template profile {profile.id} is {profile.status}: confirm headings and format."
        )
    return _heading(
        ws,
        styles,
        result.model.project.name_of_work,
        subtitle,
        width,
        " ".join(warnings) or None,
        profile.header_lines,
    )


def _heading(
    ws: Worksheet,
    styles: Styles,
    title: str,
    subtitle: str,
    width: int,
    warning: str | None,
    header_lines: list[str] | tuple[str, ...] = (),
) -> int:
    """Optional department/client header lines, the title, the subtitle and a warning (an
    unconfirmed rule set or profile) across ``width`` columns; returns the next free row."""
    row = 0
    for line in header_lines:
        ws.merge_range(row, 0, row, width - 1, line, styles.get("subtitle"))
        row += 1
    ws.merge_range(row, 0, row, width - 1, title, styles.get("title"))
    row += 1
    ws.merge_range(row, 0, row, width - 1, subtitle, styles.get("subtitle"))
    row += 1
    if warning is not None:
        ws.merge_range(row, 0, row, width - 1, warning, styles.get("warn"))
        ws.set_row(row, 30)
        row += 1
    return row + 1


def _level_prefix(index: int, level_id: str, name: str, style: str) -> str:
    if style == "name_only":
        return name
    if style == "code":
        return f"{level_id} - {name}"
    letter = chr(ord("A") + index) if index < 26 else str(index + 1)
    return f"{letter} > {name}"


def _measurement(
    ws: Worksheet,
    styles: Styles,
    result: TakeoffResult,
    places: int,
    weight_cells: dict[tuple[str, int], tuple[str, str]],
    names: SheetNames,
    line_cells: dict[str, str] | None = None,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> tuple[dict[str, str], tuple[int, int]]:
    """Writes the detailed measurement sheet; returns BOQ code -> absolute total cell reference,
    and the first and last Excel rows the items' lines are on.
    ``weight_cells``: (level, diameter) -> the BBS sheet's (kg, MT) cells reinforcement lines
    take their L from. ``line_cells`` gets each line's Ref -> the cell of its quantity."""
    project = result.model.project
    lbl = profile.labels
    for col, width in enumerate((6, 8, 46, 7, 10, 10, 10, 11, 7, 10, 14, 40)):
        ws.set_column(col, col, width)
    ws.set_column(COL_ITEM, COL_STEEL_UNIT, 8, None, {"hidden": True})

    header_row = _title(
        ws, styles, result, f"Detailed Measurement - {project.building}", 9, profile
    )
    meas_headers = (
        lbl.sl_no,
        lbl.boq_no,
        lbl.description,
        lbl.nos,
        lbl.length,
        lbl.breadth,
        lbl.height,
        lbl.quantity,
        lbl.unit,
        lbl.ref,
        lbl.status,
        lbl.notes,
    )
    for col, text in enumerate(meas_headers):
        ws.write_string(header_row, col, text, styles.get("header"))
    ws.freeze_panes(header_row + 1, 0)
    ws.repeat_rows(header_row)

    levels = result.model.levels
    level_label = {
        lv.id: _level_prefix(i, lv.id, lv.name, profile.level_prefix_style)
        for i, lv in enumerate(levels)
    }
    totals: dict[str, str] = {}
    row = header_row + 1
    first_line = row + 1

    group_cells: dict[tuple[str, str], str] = {}
    # Derived lines' L cells refer to another item's total cell, which may come further down:
    # written once every total has its cell.
    pending: list[tuple[int, MeasurementLine, str | None]] = []

    for sl, item_result in enumerate(result.items, start=1):
        item = item_result.item
        # Lines are rounded as the rule set says: each line, or only the item totals.
        line_places = result.ruleset.line_places(item.calculator)
        ws.write_number(row, COL_SL, sl, styles.get("center"))
        ws.write_string(row, COL_BOQ, item.code, styles.get("center"))
        ws.write_string(row, COL_DESC, item.description, styles.get("item"))
        for col in range(COL_NOS, COL_NOTES + 1):
            ws.write_blank(row, col, None, styles.get("text"))
        row += 1
        first_row = row
        current_level: str | None = None
        current_group: str | None = None
        lines = item_result.lines
        last_of_group = {ln.group: i for i, ln in enumerate(lines) if ln.group is not None}
        line_rows: list[int] = []
        group_rows: dict[str, list[int]] = {}

        for i, line in enumerate(lines):
            if line.level != current_level:
                current_level, current_group = line.level, None
                _blank_row(ws, styles, row)
                ws.write_string(row, COL_DESC, level_label[line.level], styles.get("level"))
                row += 1
            if line.group is not None and line.group != current_group:
                _blank_row(ws, styles, row)
                ws.write_string(row, COL_DESC, line.group, styles.get("group"))
                row += 1
            current_group = line.group
            excel_row = row + 1
            _line_row(ws, styles, line, row, line_places)
            if line.derived_from is not None and line.length_m is not None:
                pending.append((row, line, FILL_FOR_STATUS.get(line.status)))
            if line.bar_dia_mm is not None and line.length_m is not None:
                kg_cell, mt_cell = weight_cells[(line.level, line.bar_dia_mm)]
                cell = by_steel_unit(item.unit, kg=kg_cell, mt=mt_cell)
                ws.write_formula(
                    row,
                    COL_L,
                    f"={cell}",
                    styles.get("dim", FILL_FOR_STATUS.get(line.status)),
                    float(line.length_m),
                )
            if line_cells is not None and line.quantity is not None:
                line_cells[line.id] = f"{names.measurement_ref}!$H${excel_row}"
            ws.write_string(row, COL_ITEM, item.code)
            ws.write_string(row, COL_LEVEL, line.level)
            if line.bar_dia_mm is not None:
                ws.write_number(row, COL_DIA, line.bar_dia_mm)
                ws.write_string(row, COL_STEEL_UNIT, item.unit.value)
            line_rows.append(excel_row)
            if line.group is not None:
                group_rows.setdefault(line.group, []).append(excel_row)
            row += 1
            if line.group is not None and last_of_group[line.group] == i:
                _blank_row(ws, styles, row)
                ws.write_string(row, COL_DESC, f"Total {line.group}", styles.get("subtotal_label"))
                ws.write_formula(
                    row,
                    COL_QTY,
                    _rounded(f"SUM({_ranges(group_rows[line.group])})", line_places),
                    styles.get("subtotal"),
                    float(item_result.group_totals[line.group]),
                )
                group_cells[(item.code, line.group)] = f"{names.measurement_ref}!$H${row + 1}"
                row += 1

        last_row = row - 1
        for col in range(COL_SL, COL_NOTES + 1):
            ws.write_blank(row, col, None, styles.get("text"))
        ws.write_string(row, COL_DESC, profile.subtotal_prefix, styles.get("total_label"))
        if item_result.total is None:
            ws.write_string(
                row, COL_QTY, NOT_MEASURED, styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO])
            )
        elif lines:
            # Group totals sit among the lines: then only the line cells are added up.
            summed = _ranges(line_rows) if group_rows else f"H{first_row + 1}:H{last_row + 1}"
            ws.write_formula(
                row,
                COL_QTY,
                f"=ROUND(SUM({summed}),{places})",
                styles.get("total"),
                float(item_result.total),
            )
        else:
            ws.write_number(row, COL_QTY, 0, styles.get("total"))
        ws.write_string(row, COL_UNIT, item.unit.value, styles.get("total_label"))
        ws.write_string(row, COL_STATUS, item_result.status.value, styles.get("text"))
        totals[item.code] = f"{names.measurement_ref}!$H${row + 1}"
        row += 2

    for at, line, fill in pending:
        source = line.derived_from
        assert source is not None and line.length_m is not None
        cell = (
            totals[source.item]
            if source.group is None
            else group_cells[(source.item, source.group)]
        )
        ws.write_formula(at, COL_L, f"={cell}", styles.get("dim", fill), float(line.length_m))

    end_row = write_signoff_footer(ws, styles, row, profile.signoff_roles)
    # Printed: Sl. No. to Unit; a profile may print Ref, Status and Notes too (landscape).
    remarks = profile.include_remarks_in_print
    ws.print_area(0, 0, end_row, COL_NOTES if remarks else COL_UNIT)
    _print_setup(ws, landscape=remarks, profile=profile)
    return totals, (first_line, max(first_line, row))


# BBS sheet columns (0-based): the bar, its segments a..f, hooks, bend deductions and laps,
# its cutting and total lengths; then one column of metres for each diameter, status, notes.
B_REF, B_LEVEL, B_MEMBER, B_MARK, B_SHAPE, B_DIA, B_MEMBERS, B_EACH, B_BARS = range(9)
B_SEG = 9  # a..f: J..O
B_HOOKS, B_DED, B_LAPS, B_LAP, B_CUT, B_TOTAL = range(15, 21)
B_MATRIX = 21
BBS_HEADERS = (
    ("Ref", 10),
    ("Level", 7),
    ("Member", 12),
    ("Mark", 12),
    ("Shape", 12),
    ("Dia (mm)", 6),
    ("Members", 8),
    ("Bars each", 7),
    ("Bars", 7),
    *((f"{name} (m)", 8) for name in "abcdef"),
    ("Hooks (m)", 8),
    ("Bend deductions (m)", 10),
    ("Laps", 5),
    ("Lap length (m)", 8),
    ("Cutting length (m)", 10),
    ("Total length (m)", 11),
)


def _bbs(
    ws: Worksheet,
    styles: Styles,
    result: TakeoffResult,
    schedule: BarSchedule,
    names: SheetNames,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> tuple[dict[tuple[str, int], tuple[str, str]], dict[int, tuple[str, str, str, str]]]:
    """Writes the bar bending schedule: one row per bar group, then by diameter the metres,
    the nominal mass, the kilograms (ROUND(metres x kg/m, bbs.kg_decimals)) and the tonnes, of
    each level when there are several and of all of them. Returns (level, diameter) -> the
    absolute (kg, MT) cells reinforcement lines refer to, and diameter -> the absolute
    (metres, unit weight, kg, MT) cells of all levels (the Steel Abstract's)."""
    rules = result.ruleset.bbs
    lbl = profile.labels
    dias = sorted({ln.dia_mm for ln in schedule.lines if ln.dia_mm is not None})
    col_of = {dia: B_MATRIX + i for i, dia in enumerate(dias)}
    c_status = B_MATRIX + len(dias)
    c_notes = c_status + 1
    width = c_notes + 1

    header_row = _title(
        ws,
        styles,
        result,
        f"Bar Bending Schedule - {result.model.project.building}",
        width,
        profile,
    )
    for col, (text, size) in enumerate(BBS_HEADERS):
        ws.write_string(header_row, col, lbl.ref if col == B_REF else text, styles.get("header"))
        ws.set_column(col, col, size)
    for dia in dias:
        ws.write_number(header_row, col_of[dia], dia, styles.get("dia_header"))
        ws.set_column(col_of[dia], col_of[dia], 11)
    ws.write_string(header_row, c_status, lbl.status, styles.get("header"))
    ws.write_string(header_row, c_notes, lbl.notes, styles.get("header"))
    ws.set_column(c_status, c_status, 14)
    ws.set_column(c_notes, c_notes, 50)
    ws.freeze_panes(header_row + 1, 3)
    ws.repeat_rows(header_row)
    hdr = header_row + 1  # the Excel row of the diameters

    levels = list(dict.fromkeys(ln.level for ln in schedule.lines))
    several = len(levels) > 1
    # Rows are laid out first: the levels' weights refer to the nominal masses below them.
    body = sum(1 + sum(1 for ln in schedule.lines if ln.level == lv) for lv in levels)
    body += 3 * len(levels) if several else 0
    m_row = header_row + 1 + body  # 0-based rows of the totals of all levels
    unit_row, kg_row, mt_row = m_row + 1, m_row + 2, m_row + 3
    level_names = {lv.id: lv.name for lv in result.model.levels}
    order = {lv.id: i for i, lv in enumerate(result.model.levels)}

    def letter(dia: int) -> str:
        return xl_col_to_name(col_of[dia])

    def weights(
        rows_at: tuple[int, int, int], label: str, rows: list[int], level: str | None
    ) -> dict[int, tuple[str, str]]:
        """The metres, kilograms and tonnes of each diameter of these line rows, on the three
        rows given; the nominal masses are on ``unit_row``. Returns diameter -> the absolute
        (kg, MT) cells."""
        m_at, kg_at, mt_at = rows_at
        found = {
            t.dia_mm: t
            for t in (schedule.totals if level is None else schedule.level_totals)
            if t.level == level
        }
        for r, text in ((m_at, "Total length (m)"), (kg_at, "Weight (kg)"), (mt_at, "Weight (MT)")):
            for col in range(width):
                ws.write_blank(r, col, None, styles.get("text"))
            ws.write_string(r, B_TOTAL, f"{text}{label}", styles.get("total_label"))
        cells: dict[int, tuple[str, str]] = {}
        for dia in dias:
            total = found.get(dia)
            if total is None:
                continue
            col, name = col_of[dia], letter(dia)
            ws.write_formula(
                m_at, col, f"=SUM({_ranges(rows, name)})", styles.get("dim"), float(total.total_m)
            )
            if rules is None or total.kg is None or total.mt is None:
                fill = FILL_FOR_STATUS[Status.MISSING_INFO]
                ws.write_string(kg_at, col, "NOT WEIGHED", styles.get("text", fill))
                ws.write_string(mt_at, col, "NOT WEIGHED", styles.get("text", fill))
                continue
            ws.write_formula(
                kg_at,
                col,
                f"=ROUND({name}{m_at + 1}*{name}${unit_row + 1},{rules.kg_decimals})",
                styles.get("total"),
                float(total.kg),
            )
            ws.write_formula(
                mt_at, col, f"={name}{kg_at + 1}/1000", styles.get("total"), float(total.mt)
            )
            bbs = names.bbs_ref
            cells[dia] = (f"{bbs}!${name}${kg_at + 1}", f"{bbs}!${name}${mt_at + 1}")
        return cells

    out: dict[tuple[str, int], tuple[str, str]] = {}
    all_rows: list[int] = []
    row = header_row + 1
    for level in levels:
        for col in range(width):
            ws.write_blank(row, col, None, styles.get("text"))
        label = f"{chr(ord('A') + order[level]) if order[level] < 26 else order[level] + 1}"
        ws.write_string(row, B_MEMBER, f"{label} > {level_names[level]}", styles.get("level"))
        row += 1
        level_rows: list[int] = []
        for line in schedule.lines:
            if line.level != level:
                continue
            _bbs_row(ws, styles, line, row, col_of, hdr, c_status, rules)
            level_rows.append(row + 1)
            row += 1
        all_rows += level_rows
        if several:
            cells = weights((row, row + 1, row + 2), f", {level_names[level]}", level_rows, level)
            out.update({(level, dia): refs for dia, refs in cells.items()})
            row += 3
    assert row == m_row

    # The nominal masses sit between the metres and the kilograms, as on the sheet observed.
    every = weights((m_row, kg_row, mt_row), ", all levels" if several else "", all_rows, None)
    for col in range(width):
        ws.write_blank(unit_row, col, None, styles.get("text"))
    ws.write_string(unit_row, B_TOTAL, "Unit weight (kg/m)", styles.get("total_label"))
    for dia in dias:
        mass = rules.unit_weights_kg_m.get(dia) if rules is not None else None
        if mass is None:
            ws.write_string(
                unit_row,
                col_of[dia],
                "not given",
                styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO]),
            )
        else:
            ws.write_number(unit_row, col_of[dia], float(mass), styles.get("dim"))
    if not several and levels:
        out.update({(levels[0], dia): refs for dia, refs in every.items()})
    whole = {
        dia: (
            f"{names.bbs_ref}!${letter(dia)}${m_row + 1}",
            f"{names.bbs_ref}!${letter(dia)}${unit_row + 1}",
            f"{names.bbs_ref}!${letter(dia)}${kg_row + 1}",
            f"{names.bbs_ref}!${letter(dia)}${mt_row + 1}",
        )
        for dia in dias
    }
    end_row = write_signoff_footer(ws, styles, mt_row + 1, profile.signoff_roles)
    ws.print_area(0, 0, end_row if profile.signoff_roles else mt_row, c_notes)
    _print_setup(ws, landscape=True, profile=profile)
    return out, whole


def _steel(
    ws: Worksheet,
    styles: Styles,
    result: TakeoffResult,
    totals: dict[str, str],
    dia_cells: dict[int, tuple[str, str, str, str]],
    names: SheetNames,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> None:
    """The steel abstract: by diameter, the BBS sheet's metres, unit weight, kg and MT against
    what the steel items' lines bill (from the Measurement sheet, by SUMIFS of its hidden
    diameter and unit columns); then each steel item's total in tonnes, and the items against
    the schedule. Every number is the engine's, cached with its formula."""
    steel = result.steel
    assert steel is not None
    lbl = profile.labels
    headers = (
        ("Dia (mm)", 9),
        ("Length on BBS (m)", 13),
        ("Unit weight (kg/m)", 11),
        ("Weight on BBS (kg)", 13),
        ("Weight on BBS (MT)", 13),
        ("Billed by steel items (kg)", 14),
        ("Billed (MT)", 12),
        ("Billed - BBS (kg)", 12),
        ("Steel items", 22),
        (lbl.status, 14),
    )
    row = _title(
        ws,
        styles,
        result,
        f"Steel Abstract - {result.model.project.building}",
        len(headers),
        profile,
    )
    for col, (_, width) in enumerate(headers):
        ws.set_column(col, col, width)
    ws.write_string(
        row,
        0,
        "1. By diameter: the bar bending schedule and the steel items",
        styles.get("section"),
    )
    row += 1
    for col, (text, _) in enumerate(headers):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1
    first = row + 1
    meas = names.measurement_ref
    missing = FILL_FOR_STATUS[Status.MISSING_INFO]
    for dia_row in steel.diameters:
        r = row + 1
        fill = FILL_FOR_STATUS.get(dia_row.status)
        m_ref, unit_ref, kg_ref, mt_ref = dia_cells[dia_row.dia_mm]
        ws.write_number(row, 0, dia_row.dia_mm, styles.get("int", fill))
        ws.write_formula(row, 1, f"={m_ref}", styles.get("dim", fill), float(dia_row.total_m))
        if dia_row.unit_kg_m is None or dia_row.bbs_kg is None or dia_row.bbs_mt is None:
            ws.write_string(row, 2, "not given", styles.get("text", missing))
            ws.write_string(row, 3, "NOT WEIGHED", styles.get("text", missing))
            ws.write_string(row, 4, "NOT WEIGHED", styles.get("text", missing))
        else:
            ws.write_formula(
                row, 2, f"={unit_ref}", styles.get("dim", fill), float(dia_row.unit_kg_m)
            )
            ws.write_formula(row, 3, f"={kg_ref}", styles.get("dim", fill), float(dia_row.bbs_kg))
            ws.write_formula(row, 4, f"={mt_ref}", styles.get("dim", fill), float(dia_row.bbs_mt))
        billed = (
            f'=SUMIFS({meas}!$H:$H,{meas}!$O:$O,$A{r},{meas}!$P:$P,"Kg")'
            f'+SUMIFS({meas}!$H:$H,{meas}!$O:$O,$A{r},{meas}!$P:$P,"MT")*1000'
        )
        ws.write_formula(row, 5, billed, styles.get("dim", fill), float(dia_row.billed_kg))
        ws.write_formula(row, 6, f"=F{r}/1000", styles.get("dim", fill), float(dia_row.billed_mt))
        if dia_row.difference_kg is None:
            ws.write_blank(row, 7, None, styles.get("dim", fill))
        else:
            ws.write_formula(
                row, 7, f"=F{r}-D{r}", styles.get("dim", fill), float(dia_row.difference_kg)
            )
        ws.write_string(row, 8, ", ".join(dia_row.items) or "none", styles.get("text", fill))
        ws.write_string(row, 9, dia_row.status.value, styles.get("text", fill))
        row += 1
    last = row
    r = row + 1
    for col in range(len(headers)):
        ws.write_blank(row, col, None, styles.get("text"))
    ws.write_string(row, 0, "Total", styles.get("total_label"))
    for col, name, value in (
        (3, "D", steel.bbs_kg),
        (5, "F", steel.billed_kg),
    ):
        ws.write_formula(
            row, col, f"=SUM({name}{first}:{name}{last})", styles.get("total"), float(value)
        )
    ws.write_formula(row, 4, f"=D{r}/1000", styles.get("total"), float(steel.bbs_mt))
    ws.write_formula(row, 6, f"=F{r}/1000", styles.get("total"), float(steel.billed_lines_mt))
    ws.write_formula(row, 7, f"=F{r}-D{r}", styles.get("total"), float(steel.difference_kg))
    bbs_total = f"E{r}"
    row += 3

    ws.write_string(row, 0, "2. The steel items", styles.get("section"))
    row += 1
    for col, text in enumerate(
        ("BOQ No.", "Description", "Unit", "Diameters", "Quantity", "In MT", "Status")
    ):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1
    first = row + 1
    for item in steel.items:
        r = row + 1
        fill = FILL_FOR_STATUS.get(item.status)
        dias = "all" if item.diameters is None else ", ".join(map(str, item.diameters))
        ws.write_string(row, 0, item.code, styles.get("center", fill))
        ws.write_string(row, 1, item.description, styles.get("text", fill))
        ws.write_string(row, 2, item.unit.value, styles.get("center", fill))
        ws.write_string(row, 3, dias, styles.get("text", fill))
        if item.total is None or item.mt is None:
            ws.write_string(row, 4, NOT_MEASURED, styles.get("text", fill))
            ws.write_string(row, 5, NO_AMOUNT, styles.get("center", fill))
        else:
            ws.write_formula(
                row, 4, f"={totals[item.code]}", styles.get("qty", fill), float(item.total)
            )
            in_mt = by_steel_unit(item.unit, kg=f"=E{r}/1000", mt=f"=E{r}")
            ws.write_formula(row, 5, in_mt, styles.get("dim", fill), float(item.mt))
        ws.write_string(row, 6, item.status.value, styles.get("text", fill))
        row += 1
    last = row
    rows = (
        ("Billed by the steel items (MT)", f"=SUM(F{first}:F{last})", steel.billed_mt),
        ("Weighed on the bar bending schedule (MT)", f"={bbs_total}", steel.bbs_mt),
        ("Items - schedule (MT)", f"=F{row + 1}-F{row + 2}", steel.difference_mt),
    )
    for label, formula, value in rows:
        for col in range(7):
            ws.write_blank(row, col, None, styles.get("text"))
        ws.write_string(row, 1, label, styles.get("total_label"))
        ws.write_formula(row, 5, formula, styles.get("total"), float(value))
        row += 1
    ws.write_string(
        row + 1,
        0,
        "The items' totals are rounded each on its own, and so are the schedule's kilograms of "
        "each level: a difference of a kilogram or so is rounding. A larger one is steel billed "
        "by no item, or by two (see the Review sheet).",
        styles.get("value"),
    )
    write_signoff_footer(ws, styles, row + 2, profile.signoff_roles)
    _print_setup(ws, landscape=True, profile=profile)


def _bbs_row(
    ws: Worksheet,
    styles: Styles,
    line: BbsLine,
    row: int,
    col_of: dict[int, int],
    hdr: int,
    c_status: int,
    rules: BbsRules | None,
) -> None:
    """One bar group: what it is, its numbers (as the engine gives them), its cutting length
    as the sum of its parts, its total length, and that length under its diameter."""
    fill = FILL_FOR_STATUS.get(line.status)
    r = row + 1
    for col, text in (
        (B_REF, line.id),
        (B_LEVEL, line.level),
        (B_MEMBER, line.member or "-"),
        (B_MARK, line.mark),
        (B_SHAPE, line.shape),
    ):
        ws.write_string(row, col, text, styles.get("text", fill))
    for col, value in (
        (B_DIA, line.dia_mm),
        (B_MEMBERS, line.members),
        (B_EACH, line.per_member),
        (B_LAPS, line.laps),
    ):
        if value is None:
            ws.write_blank(row, col, None, styles.get("int", fill))
        else:
            ws.write_number(row, col, value, styles.get("int", fill))
    if line.bars is None:
        ws.write_blank(row, B_BARS, None, styles.get("int", fill))
    else:
        ws.write_formula(row, B_BARS, f"=G{r}*H{r}", styles.get("int", fill), line.bars)
    for i, name in enumerate("abcdef"):
        value = line.segments_m.get(name)
        if value is None:
            ws.write_blank(row, B_SEG + i, None, styles.get("dim", fill))
        else:
            ws.write_number(row, B_SEG + i, float(value), styles.get("dim", fill))
    for col, value in ((B_HOOKS, line.hooks_m), (B_DED, line.deduction_m), (B_LAP, line.lap_m)):
        if value is None:
            ws.write_blank(row, col, None, styles.get("dim", fill))
        else:
            ws.write_number(row, col, float(value), styles.get("dim", fill))
    if line.cutting_m is None:
        ws.write_string(row, B_CUT, "MISSING", styles.get("text", fill))
    else:
        cutting = f"SUM(J{r}:O{r})+P{r}+R{r}*S{r}-Q{r}"
        if rules is not None and rules.round_at == "cutting_length":
            # In millimetres, to the rule set's step. Up: rounded to 6 places first so that a
            # sum a hair over a whole step (binary fractions) is not taken a step up.
            step = rules.cutting_step_mm
            if rules.cutting_mode == "up":
                cutting = f"ROUNDUP(ROUND(({cutting})*1000/{step},6),0)*{step}/1000"
            else:
                cutting = f"MROUND(({cutting})*1000,{step})/1000"
        ws.write_formula(row, B_CUT, f"={cutting}", styles.get("dim", fill), float(line.cutting_m))
    if line.total_m is None:
        ws.write_string(row, B_TOTAL, "MISSING", styles.get("text", fill))
    else:
        ws.write_formula(row, B_TOTAL, f"=I{r}*T{r}", styles.get("dim", fill), float(line.total_m))
    for dia, col in col_of.items():
        if line.total_m is None:
            ws.write_blank(row, col, None, styles.get("dim", fill))
            continue
        name = xl_col_to_name(col)
        cached = float(line.total_m) if line.dia_mm == dia else 0.0
        ws.write_formula(
            row, col, f"=IF($F{r}={name}${hdr},$U{r},0)", styles.get("dim", fill), cached
        )
    ws.write_string(row, c_status, line.status.value, styles.get("text", fill))
    ws.write(row, c_status + 1, "; ".join(line.notes) or None, styles.get("text", fill))


def _blank_row(ws: Worksheet, styles: Styles, row: int) -> None:
    for col in range(COL_SL, COL_NOTES + 1):
        ws.write_blank(row, col, None, styles.get("text"))


#: The quantity formula of each line form; {r} is the Excel row (D Nos, E L, F B, G H).
_FORM_FORMULA = {
    LineForm.PRODUCT: "PRODUCT(D{r}:G{r})",
    LineForm.PERIMETER: "D{r}*2*(E{r}+F{r})*G{r}",
    LineForm.U_SECTION: "D{r}*E{r}*(F{r}+2*G{r})",
    LineForm.TWO_SIDES: "D{r}*2*E{r}*G{r}",
    LineForm.FRUSTUM: "D{r}*(E{r}+F{r})*G{r}",
    LineForm.CIRCLE_AREA: "D{r}*PI()*E{r}^2/4*G{r}",
    LineForm.CIRCUMFERENCE: "D{r}*PI()*E{r}*G{r}",
}


def _rounded(expression: str, places: int | None) -> str:
    return f"={expression}" if places is None else f"=ROUND({expression},{places})"


def _line_row(
    ws: Worksheet, styles: Styles, line: MeasurementLine, row: int, places: int | None
) -> None:
    """One measurement line: its dimensions (a frustum's as formulas of its ends and height)
    and its quantity formula, each with the engine's value cached."""
    fill = FILL_FOR_STATUS.get(line.status)
    excel_row = row + 1
    ws.write_blank(row, COL_SL, None, styles.get("text", fill))
    ws.write_blank(row, COL_BOQ, None, styles.get("text", fill))
    ws.write(row, COL_DESC, line.description or None, styles.get("text", fill))
    ws.write_number(row, COL_NOS, float(line.nos), styles.get("nos", fill))
    formulas: tuple[str | None, ...] = (None,) * 3
    if line.frustum is not None:
        formulas = _frustum_formulas(line.frustum)
    elif line.slant is not None:
        run, rise = (_number(v) for v in line.slant.terms)
        formulas = (f"=SQRT({run}^2+{rise}^2)", None, None)
    for col, value, formula in zip(
        (COL_L, COL_B, COL_H), (line.length_m, line.breadth_m, line.height_m), formulas, strict=True
    ):
        if value is None:
            ws.write_blank(row, col, None, styles.get("dim", fill))
        elif formula is not None:
            ws.write_formula(row, col, formula, styles.get("dim", fill), float(value))
        else:
            ws.write_number(row, col, float(value), styles.get("dim", fill))
    if line.quantity is None:
        ws.write_string(row, COL_QTY, "MISSING", styles.get("text", fill))
    else:
        ws.write_formula(
            row,
            COL_QTY,
            _rounded(_FORM_FORMULA[line.form].format(r=excel_row), places),
            styles.get("qty", fill),
            float(line.quantity),
        )
    ws.write_blank(row, COL_UNIT, None, styles.get("text", fill))
    ws.write_string(row, COL_REF, line.id, styles.get("text", fill))
    ws.write_string(row, COL_STATUS, line.status.value, styles.get("text", fill))
    ws.write(row, COL_NOTES, "; ".join(line.notes) or None, styles.get("text", fill))


def _frustum_formulas(terms: FrustumTerms) -> tuple[str, str, str]:
    """L = A1 + A2, B = SQRT(A1 x A2), H = h / 3 as formulas of the frustum's exact ends and
    height, the way measurement sheets write them, so nothing recurring is typed in."""
    l1, b1, l2, b2, h = (
        _number(v)
        for v in (
            terms.bottom_length_m,
            terms.bottom_breadth_m,
            terms.top_length_m,
            terms.top_breadth_m,
            terms.height_m,
        )
    )
    return f"={l1}*{b1}+{l2}*{b2}", f"=SQRT({l1}*{b1}*{l2}*{b2})", f"={h}/3"


def _number(value: Decimal) -> str:
    """A dimension as formula text: 1.600 -> 1.6, 10.000 -> 10."""
    return format(value.normalize(), "f")


def _ranges(rows: list[int], col: str = "H") -> str:
    """Cells of these Excel rows in one column (quantities: H) as ranges: [5, 6, 7, 9] ->
    H5:H7,H9."""
    parts: list[str] = []
    start = prev = rows[0]
    for r in [*rows[1:], None]:
        if r is not None and r == prev + 1:
            prev = r
            continue
        parts.append(f"{col}{start}" if start == prev else f"{col}{start}:{col}{prev}")
        if r is not None:
            start = prev = r
    return ",".join(parts)


def _abstract(
    ws: Worksheet,
    styles: Styles,
    result: TakeoffResult,
    totals: dict[str, str],
    body: tuple[int, int],
    places: int,
    names: SheetNames,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> None:
    levels = result.model.levels
    lbl = profile.labels
    meas = names.measurement_ref
    # The Measurement sheet's quantities, with the item and the level of each line beside them.
    quantities, items_of, levels_of = (
        f"{meas}!${col}${body[0]}:${col}${body[1]}"
        for col in map(xl_col_to_name, (COL_QTY, COL_ITEM, COL_LEVEL))
    )
    n_cols = 4 + len(levels) + 2
    header_row = _title(
        ws,
        styles,
        result,
        f"Abstract of Quantities - {result.model.project.building}",
        n_cols,
        profile,
    )
    headers = [lbl.sl_no, lbl.boq_no, lbl.description, lbl.unit]
    headers += [lv.name for lv in levels] + ["Total", "Check (must be 0)"]
    for col, text in enumerate(headers):
        ws.write_string(header_row, col, text, styles.get("header"))
    ws.set_column(0, 1, 8)
    ws.set_column(2, 2, 50)
    ws.set_column(3, 3, 7)
    ws.set_column(4, n_cols - 1, 13)
    ws.freeze_panes(header_row + 1, 0)

    total_col = 4 + len(levels)
    first_level = xl_col_to_name(4)
    last_level = xl_col_to_name(total_col - 1)
    total_name = xl_col_to_name(total_col)
    row = header_row + 1
    for sl, item_result in enumerate(result.items, start=1):
        item = item_result.item
        excel_row = row + 1
        ws.write_number(row, 0, sl, styles.get("center"))
        ws.write_string(row, 1, item.code, styles.get("center"))
        ws.write_string(row, 2, item.description, styles.get("text"))
        ws.write_string(row, 3, item.unit.value, styles.get("center"))
        # A total that leaves lines out (missing information) is filled as those lines are.
        missing = FILL_FOR_STATUS[Status.MISSING_INFO]
        incomplete = missing if item_result.status == Status.MISSING_INFO else None
        if item_result.total is None:
            for j in range(len(levels)):
                ws.write_blank(row, 4 + j, None, styles.get("qty", missing))
            ws.write_string(row, total_col, NOT_MEASURED, styles.get("text", missing))
            ws.write_blank(row, total_col + 1, None, styles.get("qty", missing))
            row += 1
            continue
        for j, level in enumerate(levels):
            if item_result.level_totals.get(level.id, 0) is None:
                ws.write_string(row, 4 + j, NOT_MEASURED, styles.get("text", missing))
                continue
            # EXACT compares texts as they are. SUMIFS would read them as Excel does what a person
            # types: "1.1" and "1.10" one number, "3-4" and "3/4" one date, "1.1*" a pattern.
            level_id = level.id.replace('"', '""')
            formula = (
                f"=SUMPRODUCT(EXACT({items_of},$B{excel_row})"
                f'*EXACT({levels_of},"{level_id}"),{quantities})'
            )
            cached = item_result.level_totals.get(level.id, 0)
            ws.write_formula(row, 4 + j, formula, styles.get("qty"), float(cached))
        ws.write_formula(
            row,
            total_col,
            f"={totals[item.code]}",
            styles.get("total", incomplete),
            float(item_result.total),
        )
        ws.write_formula(
            row,
            total_col + 1,
            # The level totals are rounded as the lines are (not at all with round_at
            # item_total); rounded together they give the item total.
            f"=ROUND(SUM({first_level}{excel_row}:{last_level}{excel_row}),{places})"
            f"-{total_name}{excel_row}",
            styles.get("qty"),
            0.0,
        )
        row += 1
    write_signoff_footer(ws, styles, row, profile.signoff_roles)
    _print_setup(ws, landscape=True, profile=profile)


def _schedules(
    ws: Worksheet,
    styles: Styles,
    result: TakeoffResult,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> None:
    levels = result.model.levels
    headers = ["Tag", "Kind", "Width (mm)", "Height (mm)", "Sill (mm)", "Top (mm)", "Area (m2)"]
    headers += [lv.name for lv in levels] + ["Total"]
    row = _title(
        ws, styles, result, "Door / Window Schedule and Room Schedule", len(headers), profile
    )
    ws.set_column(0, 0, 14)
    ws.set_column(1, len(headers) - 1, 12)
    ws.set_column(2, 2, 30)

    ws.write_string(row, 0, "Door / window schedule", styles.get("section"))
    row += 1
    for col, text in enumerate(headers):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1
    for entry in result.opening_schedule:
        fill = None if entry.in_schedule else FILL_FOR_STATUS[Status.MISSING_INFO]
        ws.write_string(row, 0, entry.tag, styles.get("center", fill))
        if entry.in_schedule:
            ws.write_string(row, 1, entry.kind.label if entry.kind else "", styles.get("text"))
            for col, value in enumerate(
                (entry.width_mm, entry.height_mm, entry.sill_mm, entry.top_mm), start=2
            ):
                ws.write_number(row, col, value or 0, styles.get("int"))
            ws.write_number(row, 6, float(entry.area_m2 or 0), styles.get("dim"))
        else:
            ws.merge_range(
                row, 1, row, 6, "NOT IN SCHEDULE - size unknown", styles.get("text", fill)
            )
        for j, level in enumerate(levels):
            ws.write_number(row, 7 + j, entry.counts.get(level.id, 0), styles.get("int", fill))
        ws.write_number(row, 7 + len(levels), entry.total, styles.get("int", fill))
        row += 1

    row += 2
    finish_keys = sorted({key for r in result.room_schedule for key in r.finishes})
    room_headers = ["Room ID", "Level", "Description", "Length (mm)", "Breadth (mm)", "Count"]
    room_headers += ["Area each (m2)", *finish_keys]
    ws.write_string(row, 0, "Room schedule", styles.get("section"))
    row += 1
    for col, text in enumerate(room_headers):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1
    level_names = {lv.id: lv.name for lv in levels}
    for room in result.room_schedule:
        ws.write_string(row, 0, room.id, styles.get("text"))
        ws.write_string(row, 1, level_names[room.level], styles.get("text"))
        ws.write_string(row, 2, room.description, styles.get("text"))
        ws.write_number(row, 3, room.length_mm, styles.get("int"))
        ws.write_number(row, 4, room.breadth_mm, styles.get("int"))
        ws.write_number(row, 5, room.count, styles.get("int"))
        ws.write_number(row, 6, float(room.area_each_m2), styles.get("dim"))
        for j, key in enumerate(finish_keys):
            ws.write(row, 7 + j, room.finishes.get(key) or None, styles.get("text"))
        row += 1
    _print_setup(ws, landscape=True, profile=profile)


def _review(
    ws: Worksheet,
    styles: Styles,
    row: int,
    parts: list[_Part],
    own_issues: list[Issue] | None = None,
    amounts: EstimateAmounts | None = None,
    *,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> None:
    """Issues, the lines needing attention and the measurement rules used, below the title rows
    (``row``: the first free row), and a priced estimate's amount rules. In an estimate (parts
    with a block) a first column names the block of each row ("Estimate" for the estimate's own
    issues and amount rules)."""
    shift = 1 if parts[0].block is not None else 0
    if shift:
        ws.set_column(0, 0, 10)
    ws.set_column(shift, shift, 12)
    ws.set_column(shift + 1, shift + 1, 26)
    ws.set_column(shift + 2, shift + 2, 80)
    ws.set_column(shift + 3, shift + 5, 22)

    def headers(r: int, texts: tuple[str, ...]) -> None:
        for col, text in enumerate((("Block",) if shift else ()) + texts):
            ws.write_string(r, col, text, styles.get("header"))

    def put(r: int, block: str | None, cells: tuple[str | None, ...], fill: str | None) -> None:
        if shift:
            ws.write_string(r, 0, block or "Estimate", styles.get("text", fill))
        for col, value in enumerate(cells, start=shift):
            if value is None:
                ws.write(r, col, None, styles.get("text", fill))
            else:
                ws.write_string(r, col, value, styles.get("text", fill))

    ws.write_string(row, 0, "1. Issues", styles.get("section"))
    row += 1
    headers(row, ("Severity", "Code", "Message", "Entities"))
    row += 1
    issues: list[tuple[str | None, Issue]] = [(None, i) for i in own_issues or []]
    issues += [(part.block, issue) for part in parts for issue in part.result.issues]
    order = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
    for block, issue in sorted(issues, key=lambda found: order[found[1].severity]):
        fill = FILL_FOR_SEVERITY.get(issue.severity)
        entities = ", ".join(issue.entities) or None
        put(row, block, (issue.severity.value, issue.code, issue.message, entities), fill)
        row += 1
    if not issues:
        ws.write_string(row, 0, "No issues.", styles.get("value"))
        row += 1

    row += 1
    ws.write_string(row, 0, "2. Lines needing attention", styles.get("section"))
    row += 1
    headers(row, ("Ref", "BOQ / Level", "Description and notes", "Status"))
    row += 1
    attention = False
    for part in parts:
        result = part.result
        flagged = [
            ln for ln in result.all_lines() if ln.status not in (Status.CALCULATED, Status.VERIFIED)
        ]
        for line in flagged:
            text = line.description or line.location
            if line.notes:
                text += " - " + "; ".join(line.notes)
            cells = (line.id, f"{line.item_code} / {line.level}", text, line.status.value)
            put(row, part.block, cells, FILL_FOR_STATUS.get(line.status))
            row += 1
        bars = [
            bar
            for bar in (result.bbs.lines if result.bbs is not None else [])
            if bar.status not in (Status.CALCULATED, Status.VERIFIED)
        ]
        for bar in bars:
            text = f"{bar.member or '-'} {bar.mark}"
            if bar.notes:
                text += " - " + "; ".join(bar.notes)
            cells = (bar.id, f"{part.names.bbs} / {bar.level}", text, bar.status.value)
            put(row, part.block, cells, FILL_FOR_STATUS.get(bar.status))
            row += 1
        attention = attention or bool(flagged or bars)
    if not attention:
        ws.write_string(row, 0, "All lines calculated from complete inputs.", styles.get("value"))
        row += 1

    row += 1
    ws.write_string(row, 0, "3. Measurement rules used", styles.get("section"))
    row += 1
    headers(row, ("Status", "Rule", "Value", "Source / justification"))
    row += 1
    # Blocks with the very same rule set (name, status and confirmation too) are listed once.
    groups: list[tuple[RuleSet, list[_Part]]] = []
    for part in parts:
        for rules, members in groups:
            if rules == part.result.ruleset:
                members.append(part)
                break
        else:
            groups.append((part.result.ruleset, [part]))
    for rules, members in groups:
        fill = FILL_FOR_STATUS[Status.NEEDS_REVIEW] if rules.status != "CONFIRMED" else None
        label = ", ".join(p.block or "" for p in members)
        if shift:
            ws.write_string(row, 0, f"{label}: {_describe_rules(rules)}", styles.get("key"))
            row += 1
        for ref in sorted({ref for p in members for ref in p.result.rules_used()}):
            citation = rules.citations.get(ref, "(no citation)")
            put(row, label, (rules.status, ref, rules.describe(ref), citation), fill)
            row += 1
    if amounts is not None:
        row += 1
        ws.write_string(row, 0, "4. Amount rules used", styles.get("section"))
        row += 1
        headers(row, ("Status", "Rule", "Value", "Source / justification"))
        row += 1
        first = parts[0].result.ruleset
        fill = FILL_FOR_STATUS[Status.NEEDS_REVIEW] if first.status != "CONFIRMED" else None
        if amounts.rules is None:
            text = (
                "No amount rules: no amount is worked out (see the issues "
                "AMOUNT_RULES_MISSING or BLOCK_AMOUNT_RULES_DIFFER above)."
            )
            put(row, None, ("", "amounts", text, None), FILL_FOR_STATUS[Status.MISSING_INFO])
            row += 1
        else:
            for name, value in amounts.rules.model_dump().items():
                ref = f"amounts.{name}"
                citation = amounts.citations.get(ref, "(no citation)")
                put(row, None, (first.status, ref, str(value), citation), fill)
                row += 1
    _print_setup(ws, landscape=True, profile=profile)


def _bbs_summary(schedule: BarSchedule) -> str:
    unmeasured = sum(1 for bar in schedule.lines if bar.cutting_m is None)
    text = f"{len(schedule.lines)} bar group(s) on the BBS sheet"
    if unmeasured:
        text += f", {unmeasured} not measured (missing information or rules)"
    return text


def _ruleset_status(result: TakeoffResult) -> str:
    return _describe_rules(result.ruleset)


def _describe_rules(rules: RuleSet) -> str:
    if rules.status == "CONFIRMED":
        text = f"{rules.ref} (CONFIRMED by {rules.confirmed_by} on {rules.confirmed_on})"
    else:
        text = f"{rules.ref} ({rules.status})"
    return f"{text}, edited from {rules.based_on}" if rules.based_on else text


def _rounding(result: TakeoffResult) -> str:
    rules = result.ruleset
    rounding = rules.rounding
    if rounding.round_at == "line":
        text = f"each line's quantity to {rounding.quantity_decimals} decimals"
    else:
        text = f"item totals to {rounding.quantity_decimals} decimals; lines are not rounded"
    steel = rules.line_places("reinforcement")
    if rules.bbs is not None and steel != rules.line_places():
        text += (
            "; steel items: totals only, lines not rounded"
            if steel is None
            else f"; steel items: each line to {steel} decimals"
        )
    return text


def _summary(
    ws: Worksheet,
    styles: Styles,
    result: TakeoffResult,
    when: datetime,
    profile: TemplateProfile = DEFAULT_PROFILE,
    ready: Readiness | None = None,
) -> None:
    project = result.model.project
    row = _title(ws, styles, result, "Project Summary", 4, profile)
    row = _readiness_rows(ws, styles, row, ready or takeoff_readiness(result))
    ws.set_column(0, 0, 26)
    ws.set_column(1, 1, 60)
    ws.set_column(2, 3, 18)

    lines = list(result.all_lines())
    count = {status: sum(1 for ln in lines if ln.status == status) for status in Status}
    severity = {s: sum(1 for i in result.issues if i.severity == s) for s in Severity}
    facts = [
        ("Name of work", project.name_of_work),
        ("Building", project.building),
        ("Client", project.client or ""),
        ("Agency", project.agency or ""),
        ("Agreement no.", project.agreement_no or ""),
        ("Rule set", _ruleset_status(result)),
        ("Rounding", _rounding(result)),
        ("Engine", f"BuildMetric {result.engine_version}"),
        *(
            [("Template profile", f"{profile.name} ({profile.id}: {profile.status})")]
            if not profile.is_default
            else []
        ),
        ("Input model SHA-256", result.input_sha256 or "(not recorded)"),
        ("Generated", when.isoformat(sep=" ")),
        ("BOQ items", str(len(result.items))),
        ("Measurement lines", str(len(lines))),
        *([("Bar bending schedule", _bbs_summary(result.bbs))] if result.bbs else []),
        ("Lines needing review", str(count[Status.NEEDS_REVIEW])),
        ("Lines with missing info", str(count[Status.MISSING_INFO] + count[Status.UNSUPPORTED])),
        (
            "Issues",
            f"{severity[Severity.ERROR]} error(s), {severity[Severity.WARNING]} warning(s), "
            f"{severity[Severity.INFO]} info",
        ),
    ]
    for key, value in facts:
        ws.write_string(row, 0, key, styles.get("key"))
        ws.write_string(row, 1, value, styles.get("value"))
        row += 1

    row += 1
    ws.write_string(row, 0, "Level parameters", styles.get("section"))
    row += 1
    for col, text in enumerate(("Level", "Name", "Plaster height (mm)", "Brick height (mm)")):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1
    for level in result.model.levels:
        ws.write_string(row, 0, level.id, styles.get("text"))
        ws.write_string(row, 1, level.name, styles.get("text"))
        for col, value in ((2, level.plaster_height_mm), (3, level.brick_height_mm)):
            if value is None:
                ws.write_string(row, col, "not given", styles.get("text"))
            else:
                ws.write_number(row, col, value, styles.get("int"))
        row += 1
    write_signoff_footer(ws, styles, row, profile.signoff_roles)
    _print_setup(ws, landscape=False, profile=profile)


def _readiness_rows(ws: Worksheet, styles: Styles, row: int, ready: Readiness) -> int:
    """The Summary's first lines: a DRAFT and what is left before issue, or the facts that make
    it none. Never "ready to issue": the verifications it counts are a reviewer's, and the
    rule set's confirmation a named person's."""
    ws.write_string(row, 0, "Readiness", styles.get("key"))
    ws.write_string(row, 1, ready.summary(), styles.get("warn" if ready.draft else "value"))
    row += 1
    to_do = ready.to_do()
    if to_do is not None:
        ws.write_string(row, 0, "To issue", styles.get("key"))
        ws.write_string(row, 1, to_do, styles.get("value"))
        row += 1
    return row + 1


def _mark_draft(workbook: xlsxwriter.Workbook, ready: Readiness) -> None:
    """A draft's every sheet prints with the DRAFT header (the footer is the print setup's)."""
    header = ready.header()
    if header is not None:
        for ws in workbook.worksheets():
            ws.set_header(header)


TRACE_TITLE = "Trace of every measurement line"
TRACE_COLUMNS = (
    ("Ref", 11),
    ("BOQ No.", 9),
    ("Level", 7),
    ("Description", 34),
    ("Status", 14),
    ("Measured from", 26),
    ("How obtained", 24),
    ("Where read", 30),
    ("Rules", 34),
)


def _trace(
    ws: Worksheet,
    styles: Styles,
    row: int,
    parts: list[_Part],
    *,
    profile: TemplateProfile = DEFAULT_PROFILE,
) -> None:
    """Each measurement line (by its Ref) and what it was measured from: the model entities,
    how each was obtained (read from the drawing text or geometry, or entered by a person) and
    where on the drawings it was read, and the measurement rules applied. In an estimate a
    first column names the block (each block numbers its lines from ML-00001)."""
    shift = 1 if parts[0].block is not None else 0
    columns = ((("Block", 10),) if shift else ()) + TRACE_COLUMNS
    for col, (text, width) in enumerate(columns):
        ws.write_string(row, col, text, styles.get("header"))
        ws.set_column(col, col, width)
    ws.freeze_panes(row + 1, 1 + shift)
    row += 1
    for part in parts:
        model, where = part.result.model, part.where
        types: list[tuple[list[Any], dict[str, Any]]] = [
            (model.openings, {t.tag: t for t in model.opening_types}),
            (model.footings, {t.tag: t for t in model.footing_types}),
            (model.columns, {t.tag: t for t in model.column_types}),
        ]
        type_of = {e.id: known.get(e.type) for entries, known in types for e in entries}
        provenance = {
            entity.id: _obtained(entity, type_of.get(entity.id))
            for entity in [
                *model.rooms,
                *model.walls,
                *model.openings,
                *model.external_faces,
                *model.beams,
                *model.footings,
                *model.columns,
                *model.frame_beams,
                *model.slabs,
                *model.staircases,
                *model.extra_height_areas,
                *model.bar_groups,
            ]
        }
        block = (part.block or "",) if shift else ()
        for line in part.result.all_lines():
            fill = FILL_FOR_STATUS.get(line.status)
            if line.manual:
                # An extra line typed in by a person: its numbers come from nobody's drawing.
                obtained = f"{Provenance.USER_INPUT.value} (extra line)"
            elif line.derived_from is not None:
                source = line.derived_from
                group = f" ({source.group})" if source.group else ""
                obtained = f"total of BOQ item {source.item}{group}"
            else:
                obtained = ", ".join(provenance.get(s, "-") for s in line.sources)
            cells = (
                *block,
                line.id,
                line.item_code,
                line.level,
                line.description or line.location,
                line.status.value,
                ", ".join(_source_name(s) for s in line.sources),
                obtained,
                "; ".join(where.get(s, "-") for s in line.sources),
                ", ".join(line.rule_refs),
            )
            for col, text in enumerate(cells):
                ws.write_string(row, col, text, styles.get("text", fill))
            row += 1
        # The bars of the bar bending schedule (BBS sheet), by their Ref.
        for bar in part.result.bbs.lines if part.result.bbs is not None else []:
            fill = FILL_FOR_STATUS.get(bar.status)
            dia = f"{bar.dia_mm} mm" if bar.dia_mm is not None else "dia not given"
            cells = (
                *block,
                bar.id,
                part.names.bbs,
                bar.level,
                f"{bar.member or '-'} {bar.mark}: {dia} {bar.shape}",
                bar.status.value,
                ", ".join(bar.sources),
                ", ".join(provenance.get(s, "-") for s in bar.sources),
                "; ".join(where.get(s, "-") for s in bar.sources),
                ", ".join(bar.rule_refs),
            )
            for col, text in enumerate(cells):
                ws.write_string(row, col, text, styles.get("text", fill))
            row += 1
    _print_setup(ws, landscape=True, profile=profile)


def _obtained(entity: Any, its_type: Any) -> str:
    """How an entry was obtained: the entry of another floor it is a copy of, and which of its
    values, or of its type's sizes, are not the drawing's: changed by hand (``model/hand.py``), or
    a type a person entered."""
    said = [f"copy of {entity.copy_of}"] if getattr(entity, "copy_of", None) else []
    if text := by_hand_text(entity, skip=("name",)):
        said.append(f"by hand: {text}")
    if its_type is not None:
        if text := by_hand_text(its_type):
            said.append(f"type {its_type.tag} by hand: {text}")
        elif (
            its_type.provenance is Provenance.USER_INPUT
            and entity.provenance is not Provenance.USER_INPUT
        ):
            said.append(f"type {its_type.tag} entered by hand")
    return entity.provenance.value + (f" [{'; '.join(said)}]" if said else "")


def _source_name(source: str) -> str:
    """A line source as a reader knows it: model entity ids as they are, a BOQ item's own extra
    lines by the item."""
    if source.startswith("boq:"):
        return f"BOQ item {source[4:]}"
    return source


def _print_setup(
    ws: Worksheet, *, landscape: bool, profile: TemplateProfile = DEFAULT_PROFILE
) -> None:
    apply_print_setup(ws, landscape=landscape, paper_code=profile.paper_code)
