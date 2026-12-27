"""Revised Bill Abstract and Comparative / Deviation Statement sheets (M7d).

Every cell with an arithmetic value carries a live Excel formula paired with its cached
value from ``EstimateDeviation``; nothing is calculated or rounded here.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from xlsxwriter.utility import xl_col_to_name
from xlsxwriter.worksheet import Worksheet

from buildmetric.excel.names import sheet_ref
from buildmetric.excel.profile import DEFAULT_PROFILE, TemplateProfile
from buildmetric.excel.styles import (
    FILL_FOR_STATUS,
    Styles,
    apply_print_setup,
    write_signoff_footer,
)
from buildmetric.model.enums import Status, worst_status
from buildmetric.model.estimate import Charge
from buildmetric.model.results import (
    BlockResult,
    ColumnAmounts,
    DeviationLine,
    DeviationSection,
    EstimateDeviation,
    EstimateItem,
    EstimateResult,
)

REVISED_ABSTRACT = "Revised Abstract"
COMPARATIVE = "Comparative Statement"
_NO_AMOUNT = "-"


@dataclass(frozen=True)
class RevisedRefs:
    """1-based row numbers per BOQ code on ``Revised Abstract`` plus the quantity columns
    that ``Comparative Statement`` links to."""

    rows: dict[str, int]
    rev_col: str
    done_col: str
    tbd_col: str
    #: The cells of the agreement items' total and of the agreement's grand total ("$G$12"), the
    #: agreement's amount a running bill's security deposit is limited by.
    agreement_items: str | None = None
    agreement_total: str | None = None


def _num_str(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _charge_label(charge: Charge) -> str:
    of = "the total" if charge.base == "total" else "the total and the charges above"
    return f"{charge.name}: {_num_str(charge.percent)}% of {of}"


def _block_header(block: BlockResult) -> str:
    return block.name if block.name == block.id else f"{block.name} ({block.id})"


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
    if value is None:
        ws.write_string(row, col, _NO_AMOUNT, styles.get("center", fill))
    else:
        ws.write_formula(
            row, col, formula, styles.money(places, total=total, fill=fill), float(value)
        )


def _number_or_missing(
    ws: Worksheet,
    styles: Styles,
    row: int,
    col: int,
    value: Decimal | None,
    kind: str,
    *,
    fill: str | None = None,
) -> None:
    if value is None:
        ws.write_string(
            row, col, "not given", styles.get("text", fill or FILL_FOR_STATUS[Status.MISSING_INFO])
        )
    else:
        ws.write_number(row, col, float(value), styles.get(kind, fill))


def _block_links(
    ws: Worksheet,
    styles: Styles,
    row: int,
    first_col: int,
    item: EstimateItem | None,
    result: EstimateResult,
    totals: dict[str | None, dict[str, str]],
) -> None:
    for j, block in enumerate(result.blocks):
        value = None if item is None else item.block_totals.get(block.id)
        if item is None or value is None:
            ws.write_blank(row, first_col + j, None, styles.get("qty"))
        else:
            ws.write_formula(
                row,
                first_col + j,
                f"={totals[block.id][item.code]}",
                styles.get("qty"),
                float(value),
            )


def _with(row: int | None, amounts: ColumnAmounts | None) -> tuple[int | None, bool]:
    """A section's row of totals with its charges, and whether this column has a figure there (it
    has none while no amount of the section is known: a formula must not add up its "-")."""
    return row, amounts is not None and amounts.with_charges is not None


def _grand_total(
    ws: Worksheet,
    styles: Styles,
    row: int,
    col: int,
    parts: list[tuple[int | None, bool]],
    value: Decimal | None,
    places: int,
    status: Status,
) -> None:
    if all(at is None for at, _ in parts):
        return
    c = xl_col_to_name(col)
    terms = "+".join(f"{c}{at}" for at, known in parts if at is not None and known)
    fill = FILL_FOR_STATUS.get(status)
    _money(ws, styles, row, col, f"=ROUND({terms},{places})", value, places, total=True, fill=fill)


def _charge_chain_rows(
    ws: Worksheet,
    styles: Styles,
    row: int,
    charges: list[Charge],
    col_specs: list[tuple[int, ColumnAmounts | None]],
    total_row: int,
    pct_col: int,
    places: int,
    label_col: int,
    status_col: int,
    remark_col: int,
) -> tuple[int, int]:
    """Ordered charges across all active columns of a section, then ``Total with the charges``.

    Returns ``(next_free_row, total_with_charges_1based_row)``.
    """
    if not charges:
        return row, total_row
    active = [(c, ca) for c, ca in col_specs if ca is not None]
    overall = worst_status(ca.status for _, ca in active)
    fill = FILL_FOR_STATUS.get(overall)
    pct_let = xl_col_to_name(pct_col)
    for index, charge in enumerate(charges):
        r = row + 1
        ws.write_string(row, label_col, _charge_label(charge), styles.get("text"))
        ws.write_number(row, pct_col, float(charge.percent), styles.get("percent"))
        for col_idx, ca in active:
            c = xl_col_to_name(col_idx)
            base = (
                f"{c}{total_row}" if charge.base == "total" else f"SUM({c}{total_row}:{c}{r - 1})"
            )
            _money(
                ws,
                styles,
                row,
                col_idx,
                f"=ROUND({base}*{pct_let}{r}/100,{places})",
                ca.charges[index],
                places,
                fill=FILL_FOR_STATUS.get(ca.status),
            )
        ws.write_string(row, status_col, overall.value, styles.get("text", fill))
        ws.write_string(row, remark_col, charge.citation, styles.get("text"))
        row += 1
    last = row
    ws.write_string(row, label_col, "Total with the charges", styles.get("total_label"))
    ws.write_string(row, status_col, overall.value, styles.get("text", fill))
    for col_idx, ca in active:
        c = xl_col_to_name(col_idx)
        _money(
            ws,
            styles,
            row,
            col_idx,
            f"=SUM({c}{total_row}:{c}{last})",
            ca.with_charges,
            places,
            total=True,
            fill=FILL_FOR_STATUS.get(ca.status),
        )
    return row + 1, row + 1


def _write_adjustments(
    ws: Worksheet,
    styles: Styles,
    row: int,
    dev: EstimateDeviation,
    label_col: int,
    done_col: int,
    tbd_col: int | None,
    rev_col: int,
    status_col: int,
    remark_col: int,
    money: int,
) -> tuple[int, int | None]:
    """Explicit Section C adjustments (rebates, lump-sum deductions/additions)."""
    if not dev.adjustments:
        return row, None
    ws.write_string(row, label_col, "Adjustments (rebate / lump-sum)", styles.get("section"))
    row += 1
    first = row + 1
    d_let, r_let = xl_col_to_name(done_col), xl_col_to_name(rev_col)
    for adj in dev.adjustments:
        ws.write_string(row, label_col, adj.description, styles.get("text"))
        for col_idx, val in ((done_col, adj.executed_amount), (rev_col, adj.revised_amount)):
            if val is None:
                ws.write_blank(row, col_idx, None, styles.get("text"))
            else:
                ws.write_number(row, col_idx, float(val), styles.money(money))
        ws.write_string(row, status_col, Status.CALCULATED.value, styles.get("text"))
        ws.write_string(row, remark_col, adj.citation or "", styles.get("text"))
        row += 1
    last = row
    ws.write_string(row, label_col, "Total of the adjustments", styles.get("total_label"))
    _money(
        ws,
        styles,
        row,
        done_col,
        f"=SUM({d_let}{first}:{d_let}{last})",
        dev.adjustments_executed,
        money,
        total=True,
    )
    _money(
        ws,
        styles,
        row,
        rev_col,
        f"=SUM({r_let}{first}:{r_let}{last})",
        dev.adjustments_revised,
        money,
        total=True,
    )
    tot_r = row + 1
    if tbd_col is not None:
        _money(
            ws,
            styles,
            row,
            tbd_col,
            f"={r_let}{tot_r}-{d_let}{tot_r}",
            dev.adjustments_revised - dev.adjustments_executed,
            money,
            total=True,
        )
    ws.write_string(row, status_col, Status.CALCULATED.value, styles.get("text"))
    return row + 1, tot_r


def write_revised_abstract(
    ws: Worksheet,
    styles: Styles,
    start_row: int,
    result: EstimateResult,
    totals: dict[str | None, dict[str, str]],
    places: int,
    *,
    profile: TemplateProfile | None = None,
) -> RevisedRefs:
    """Writes the ``Revised Abstract`` sheet and returns cell locations for linking."""
    prof = profile or DEFAULT_PROFILE
    lbl = prof.labels
    cur = prof.currency
    dev = result.deviation
    assert dev is not None
    rules = dev.rules
    money = rules.item_decimals if rules else 2
    charge_places = rules.charge_decimals if rules else 2
    total_places = rules.total_decimals if rules else 0
    n = len(result.blocks)

    aq_col, rate_col, aa_col = 4, 5, 6
    rev_qty_col = 7 + n
    rev_amt_col = rev_qty_col + 1
    done_qty_col = rev_qty_col + 2
    done_amt_col = rev_qty_col + 3
    tbd_qty_col = rev_qty_col + 4
    tbd_amt_col = rev_qty_col + 5
    status_col = rev_qty_col + 6
    remark_col = rev_qty_col + 7

    headers = [lbl.sl_no, lbl.boq_no, lbl.description, lbl.unit, "Agreement qty", f"Rate ({cur})"]
    headers += [f"Agreement amount ({cur})"]
    headers += [_block_header(b) for b in result.blocks]
    headers += [
        "Revised qty",
        f"Revised amount ({cur})",
        "Work done qty",
        f"Work done amount ({cur})",
        "To be done qty",
        f"To be done amount ({cur})",
        lbl.status,
        "Remark",
    ]
    for col, text in enumerate(headers):
        ws.write_string(start_row, col, text, styles.get("header"))
    ws.set_column(0, 1, 8)
    ws.set_column(2, 2, 46)
    ws.set_column(3, 3, 7)
    ws.set_column(4, tbd_amt_col, 14)
    ws.set_column(status_col, status_col, 14)
    ws.set_column(remark_col, remark_col, 40)
    ws.freeze_panes(start_row + 1, 0)
    row = start_row + 1

    e_let, f_let = xl_col_to_name(aq_col), xl_col_to_name(rate_col)
    rq_let = xl_col_to_name(rev_qty_col)
    dq_let = xl_col_to_name(done_qty_col)
    tq_let = xl_col_to_name(tbd_qty_col)
    blk_first_let = xl_col_to_name(7)
    blk_last_let = xl_col_to_name(7 + n - 1)

    measured = {item.code: item for item in result.items}
    item_rows: dict[str, int] = {}
    sl = 0
    agr_with_row: int | None = None
    ext_with_row: int | None = None
    agr_items_row: int | None = None
    grand_row: int | None = None

    def write_item_row(line: DeviationLine, *, is_agr: bool) -> None:
        nonlocal row, sl
        sl += 1
        r = row + 1
        item_rows[line.code] = r
        ws.write_number(row, 0, sl, styles.get("center"))
        ws.write_string(row, 1, line.code, styles.get("center"))
        ws.write_string(row, 2, line.description, styles.get("text"))
        ws.write_string(row, 3, line.unit.value, styles.get("center"))

        item = measured.get(line.code)
        _number_or_missing(ws, styles, row, rate_col, line.rate, "rate")
        if is_agr:
            _number_or_missing(ws, styles, row, aq_col, line.agreement_qty, "qty")
            agr_fill = FILL_FOR_STATUS.get(
                Status.MISSING_INFO
                if line.agreement_qty is None or line.rate is None or rules is None
                else Status.CALCULATED
            )
            _money(
                ws,
                styles,
                row,
                aa_col,
                f"=ROUND({e_let}{r}*{f_let}{r},{money})",
                line.agreement_amount,
                money,
                fill=agr_fill,
            )
        else:
            for col_idx in (aq_col, aa_col):
                ws.write_blank(row, col_idx, None, styles.get("text"))

        _block_links(ws, styles, row, 7, item, result, totals)
        rev_fill = (
            FILL_FOR_STATUS.get(Status.MISSING_INFO)
            if line.revised_qty is None or line.rate is None or rules is None
            else None
        )
        if line.revised_qty is None:
            why = "UNITS DIFFER" if item is not None and item.measured else "not measured"
            ws.write_string(
                row, rev_qty_col, why, styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO])
            )
        else:
            ws.write_formula(
                row,
                rev_qty_col,
                f"=ROUND(SUM({blk_first_let}{r}:{blk_last_let}{r}),{places})",
                styles.get("qty"),
                float(line.revised_qty),
            )
        _money(
            ws,
            styles,
            row,
            rev_amt_col,
            f"=ROUND({rq_let}{r}*{f_let}{r},{money})",
            line.revised_amount,
            money,
            fill=rev_fill,
        )

        _number_or_missing(ws, styles, row, done_qty_col, line.done_qty, "qty")
        _money(
            ws,
            styles,
            row,
            done_amt_col,
            f"=ROUND({dq_let}{r}*{f_let}{r},{money})",
            line.done_amount,
            money,
            fill=FILL_FOR_STATUS.get(Status.MISSING_INFO) if line.done_amount is None else None,
        )

        tbd_fill = FILL_FOR_STATUS[Status.NEEDS_REVIEW] if line.exceeds_revised else None
        if line.to_be_done_qty is None:
            ws.write_string(
                row,
                tbd_qty_col,
                "not given",
                styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO]),
            )
        else:
            ws.write_formula(
                row,
                tbd_qty_col,
                f"={rq_let}{r}-{dq_let}{r}",
                styles.get("qty", tbd_fill),
                float(line.to_be_done_qty),
            )
        _money(
            ws,
            styles,
            row,
            tbd_amt_col,
            f"=ROUND({tq_let}{r}*{f_let}{r},{money})",
            line.to_be_done_amount,
            money,
            fill=tbd_fill
            or (FILL_FOR_STATUS[Status.MISSING_INFO] if line.to_be_done_amount is None else None),
        )
        ws.write_string(
            row, status_col, line.status.value, styles.get("text", FILL_FOR_STATUS.get(line.status))
        )
        ws.write_string(row, remark_col, line.remark or "", styles.get("text"))
        row += 1

    def write_section(section: DeviationSection, heading_label: str, *, is_agr: bool) -> int:
        nonlocal row, agr_items_row
        ws.write_string(row, 2, heading_label, styles.get("section"))
        row += 1
        first = row + 1
        cur_heading: str | None = None
        for line in section.lines:
            if line.heading is not None and line.heading != cur_heading:
                ws.write_string(row, 2, line.heading, styles.get("group"))
                row += 1
            cur_heading = line.heading
            write_item_row(line, is_agr=is_agr)
        last = row
        ws.write_string(
            row,
            2,
            "Total of the agreement items" if is_agr else "Total of the extra items",
            styles.get("total_label"),
        )
        specs: list[tuple[int, ColumnAmounts | None]] = [
            (aa_col, section.agreement if is_agr else None),
            (rev_amt_col, section.revised),
            (done_amt_col, section.done),
            (tbd_amt_col, section.to_be_done),
        ]
        active = [(c, ca) for c, ca in specs if ca is not None]
        for col_idx, ca in active:
            c = xl_col_to_name(col_idx)
            _money(
                ws,
                styles,
                row,
                col_idx,
                f"=SUM({c}{first}:{c}{last})",
                ca.items_total,
                money,
                total=True,
                fill=FILL_FOR_STATUS.get(ca.status),
            )
        sec_status = worst_status(ca.status for _, ca in active)
        ws.write_string(
            row, status_col, sec_status.value, styles.get("text", FILL_FOR_STATUS.get(sec_status))
        )
        total_r = row + 1
        if is_agr:
            agr_items_row = total_r
        row += 1
        row, with_r = _charge_chain_rows(
            ws,
            styles,
            row,
            section.charges,
            specs,
            total_r,
            rate_col,
            charge_places,
            2,
            status_col,
            remark_col,
        )
        return with_r

    if dev.agreement is not None:
        agr_with_row = write_section(dev.agreement, "A. Agreement items", is_agr=True)
    if dev.extra is not None:
        if row > start_row + 1:
            row += 1
        label = "B. Extra items" if dev.agreement is not None else "A. Extra items"
        ext_with_row = write_section(dev.extra, label, is_agr=False)

    if dev.unpriced:
        row += 1
        ws.write_string(
            row, 2, "Measured items with no rate (omitted from amounts)", styles.get("section")
        )
        row += 1
        for line in dev.unpriced:
            sl += 1
            r = row + 1
            ws.write_number(row, 0, sl, styles.get("center"))
            ws.write_string(row, 1, line.code, styles.get("center"))
            ws.write_string(row, 2, line.description, styles.get("text"))
            ws.write_string(row, 3, line.unit.value, styles.get("center"))
            item = measured.get(line.code)
            _block_links(ws, styles, row, 7, item, result, totals)
            if line.revised_qty is None:
                ws.write_string(
                    row,
                    rev_qty_col,
                    "UNITS DIFFER" if item is not None and item.measured else "not measured",
                    styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO]),
                )
            else:
                ws.write_formula(
                    row,
                    rev_qty_col,
                    f"=ROUND(SUM({blk_first_let}{r}:{blk_last_let}{r}),{places})",
                    styles.get("qty"),
                    float(line.revised_qty),
                )
            ws.write_string(
                row, status_col, line.status.value, styles.get("text", FILL_FOR_STATUS[line.status])
            )
            ws.write_string(row, remark_col, line.remark or "", styles.get("text"))
            row += 1

    row += 1
    row, adj_tot_row = _write_adjustments(
        ws,
        styles,
        row,
        dev,
        2,
        done_amt_col,
        tbd_amt_col,
        rev_amt_col,
        status_col,
        remark_col,
        money,
    )

    if any(r is not None for r in (agr_with_row, ext_with_row)):
        row += 1
        ws.write_string(
            row,
            2,
            f"Grand totals (to {total_places} decimals)",
            styles.get("total_label"),
        )
        agr, ext, adj = dev.agreement, dev.extra, (adj_tot_row, True)

        def parts(name: str) -> list[tuple[int | None, bool]]:
            return [
                _with(agr_with_row, getattr(agr, name, None)),
                _with(ext_with_row, getattr(ext, name, None)),
                adj,
            ]

        for col_idx, sec_rows, value in (
            (aa_col, parts("agreement")[:1], dev.agreement_total),
            (rev_amt_col, parts("revised"), dev.revised_total),
            (done_amt_col, parts("done"), dev.done_total),
            (tbd_amt_col, parts("to_be_done"), dev.to_be_done_total),
        ):
            _grand_total(ws, styles, row, col_idx, sec_rows, value, total_places, dev.status)
        grand_row = row + 1
        ws.write_string(
            row, status_col, dev.status.value, styles.get("text", FILL_FOR_STATUS.get(dev.status))
        )

    ws.write_string(
        row + 2,
        2,
        "Work done is cumulative up to the latest progress bill; To be done = Revised qty - Work "
        "done qty (negatives kept where executed work exceeds the revised estimate).",
        styles.get("value"),
    )
    write_signoff_footer(ws, styles, row + 3, prof.signoff_roles)
    apply_print_setup(ws, landscape=True, paper_code=prof.paper_code)
    aa_let = xl_col_to_name(aa_col)
    return RevisedRefs(
        rows=item_rows,
        rev_col=rq_let,
        done_col=dq_let,
        tbd_col=tq_let,
        agreement_items=f"${aa_let}${agr_items_row}" if agr_items_row else None,
        agreement_total=f"${aa_let}${grand_row}" if grand_row else None,
    )


def _write_beyond_limits(
    ws: Worksheet,
    styles: Styles,
    row: int,
    dev: EstimateDeviation,
    item_rows: dict[str, int],
    money: int,
    currency: str,
    remark_col: int,
) -> int:
    """The agreement items beyond their deviation limit, on the ``Comparative Statement``: the
    quantity allowed, agreement qty x (1 + limit / 100), and what is beyond it at the agreement's
    rate. ``item_rows``: each item's row on this sheet (its agreement qty in H, rate in I, revised
    qty in S)."""
    ws.write_string(row, 2, "Quantities beyond the deviation limit", styles.get("section"))
    row += 1
    headers = ("Limit", "Agreement qty", "Qty within the limit", "Revised qty", "Qty beyond it")
    headers += (f"At the agreement rate ({currency})",)
    for col, text in enumerate(headers, start=4):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1
    for line in dev.beyond_limits:
        r, at = row + 1, item_rows[line.code]
        ws.write_string(row, 1, line.code, styles.get("center"))
        ws.write_string(row, 2, line.description, styles.get("text"))
        ws.write_string(row, 3, line.unit.value, styles.get("center"))
        ws.write_number(row, 4, float(line.percent), styles.get("percent"))
        for col, formula, value in (
            (5, f"=H{at}", line.agreement_qty),
            (6, f"=F{r}*(1+E{r}/100)", line.limit_qty),
            (7, f"=S{at}", line.revised_qty),
            (8, f"=H{r}-G{r}", line.beyond_qty),
        ):
            ws.write_formula(row, col, formula, styles.get("qty"), float(value))
        _money(
            ws, styles, row, 9, f"=ROUND(I{r}*I{at},{money})", line.beyond_amount, money,
            fill=FILL_FOR_STATUS[Status.NEEDS_REVIEW],
        )  # fmt: skip
        ws.write_string(row, remark_col, f"{line.limit}: {line.citation}", styles.get("text"))
        row += 1
    return row


def write_comparative_statement(
    ws: Worksheet,
    styles: Styles,
    start_row: int,
    result: EstimateResult,
    rev_refs: RevisedRefs,
    *,
    profile: TemplateProfile | None = None,
) -> list[tuple[str, str | None, Decimal | None, Status | None]]:
    """Writes the ``Comparative Statement`` sheet (Original T.S., Agreement, Work Done,
    To be Done, Saving, Excess, Revised, Section C adjustments and comparative totals).

    Returns Summary links ``(label, abs_cell, value, status)``.
    """
    prof = profile or DEFAULT_PROFILE
    lbl = prof.labels
    cur = prof.currency
    dev = result.deviation
    assert dev is not None
    rules = dev.rules
    measured_codes = {item.code for item in result.items if item.measured}
    money = rules.item_decimals if rules else 2
    charge_places = rules.charge_decimals if rules else 2
    total_places = rules.total_decimals if rules else 0
    rev_sheet = sheet_ref(prof.sheets.revised_abstract)

    c_sl, c_code, c_desc, c_unit = 0, 1, 2, 3
    c_oq, c_or, c_oa = 4, 5, 6
    c_aq, c_ar, c_aa = 7, 8, 9
    c_dq, c_da = 10, 11
    c_tq, c_ta = 12, 13
    c_sq, c_sa = 14, 15
    c_xq, c_xa = 16, 17
    c_rq, c_ra = 18, 19
    c_status, c_remark = 20, 21

    headers = [
        lbl.sl_no,
        lbl.boq_no,
        lbl.description,
        lbl.unit,
        "Original T.S. qty",
        "Original T.S. rate",
        "Original T.S. amount",
        "Agreement qty",
        "Agreement rate",
        "Agreement amount",
        "Work done qty",
        "Work done amount",
        "To be done qty",
        "To be done amount",
        "Saving qty",
        "Saving amount",
        "Excess qty",
        "Excess amount",
        "Revised qty",
        "Revised amount",
        lbl.status,
        "Remark",
    ]
    for col, text in enumerate(headers):
        ws.write_string(start_row, col, text, styles.get("header"))
    ws.set_column(c_sl, c_code, 8)
    ws.set_column(c_desc, c_desc, 42)
    ws.set_column(c_unit, c_unit, 6)
    ws.set_column(c_oq, c_ra, 13)
    ws.set_column(c_status, c_status, 14)
    ws.set_column(c_remark, c_remark, 38)
    ws.freeze_panes(start_row + 1, 0)
    row = start_row + 1

    sl = 0
    agr_with_row: int | None = None
    ext_with_row: int | None = None
    item_rows: dict[str, int] = {}

    def write_row(line: DeviationLine, *, is_agr: bool) -> None:
        nonlocal row, sl
        sl += 1
        r = row + 1
        if is_agr:
            item_rows[line.code] = r
        rev_r = rev_refs.rows[line.code]
        ws.write_number(row, c_sl, sl, styles.get("center"))
        ws.write_string(row, c_code, line.code, styles.get("center"))
        ws.write_string(row, c_desc, line.description, styles.get("text"))
        ws.write_string(row, c_unit, line.unit.value, styles.get("center"))

        # Agreement rate (H/I/J)
        _number_or_missing(ws, styles, row, c_ar, line.rate, "rate")
        if is_agr:
            if dev.agreement and dev.agreement.original is not None:
                _number_or_missing(ws, styles, row, c_oq, line.original_qty, "qty")
                _number_or_missing(ws, styles, row, c_or, line.original_rate, "rate")
            else:
                ws.write_blank(row, c_oq, None, styles.get("qty"))
                ws.write_blank(row, c_or, None, styles.get("rate"))
            _money(
                ws,
                styles,
                row,
                c_oa,
                f"=ROUND(E{r}*F{r},{money})",
                line.original_amount,
                money,
            )
            _number_or_missing(ws, styles, row, c_aq, line.agreement_qty, "qty")
            _money(
                ws,
                styles,
                row,
                c_aa,
                f"=ROUND(H{r}*I{r},{money})",
                line.agreement_amount,
                money,
                fill=FILL_FOR_STATUS[Status.MISSING_INFO]
                if line.agreement_amount is None
                else None,
            )
        else:
            for col_idx in (c_oq, c_or, c_oa, c_aq, c_aa):
                ws.write_blank(row, col_idx, None, styles.get("text"))

        # Work done (K/L)
        if line.done_qty is None:
            ws.write_string(
                row, c_dq, "not given", styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO])
            )
        else:
            ws.write_formula(
                row,
                c_dq,
                f"={rev_sheet}!${rev_refs.done_col}${rev_r}",
                styles.get("qty"),
                float(line.done_qty),
            )
        _money(
            ws,
            styles,
            row,
            c_da,
            f"=ROUND(K{r}*I{r},{money})",
            line.done_amount,
            money,
            fill=FILL_FOR_STATUS[Status.MISSING_INFO] if line.done_amount is None else None,
        )

        # To be done (M/N)
        tbd_fill = FILL_FOR_STATUS[Status.NEEDS_REVIEW] if line.exceeds_revised else None
        if line.to_be_done_qty is None:
            ws.write_string(
                row, c_tq, "not given", styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO])
            )
        else:
            ws.write_formula(
                row,
                c_tq,
                f"={rev_sheet}!${rev_refs.tbd_col}${rev_r}",
                styles.get("qty", tbd_fill),
                float(line.to_be_done_qty),
            )
        _money(
            ws,
            styles,
            row,
            c_ta,
            f"=ROUND(M{r}*I{r},{money})",
            line.to_be_done_amount,
            money,
            fill=tbd_fill
            or (FILL_FOR_STATUS[Status.MISSING_INFO] if line.to_be_done_amount is None else None),
        )

        # Revised (S/T)
        if line.revised_qty is None:
            why = "UNITS DIFFER" if line.code in measured_codes else "not measured"
            ws.write_string(
                row, c_rq, why, styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO])
            )
        else:
            ws.write_formula(
                row,
                c_rq,
                f"={rev_sheet}!${rev_refs.rev_col}${rev_r}",
                styles.get("qty"),
                float(line.revised_qty),
            )
        _money(
            ws,
            styles,
            row,
            c_ra,
            f"=ROUND(S{r}*I{r},{money})",
            line.revised_amount,
            money,
            fill=FILL_FOR_STATUS[Status.MISSING_INFO] if line.revised_amount is None else None,
        )

        # Saving & Excess vs Agreement qty (O/P, Q/R)
        if is_agr:
            if line.saving_qty is None:
                ws.write_string(
                    row, c_sq, "-", styles.get("center", FILL_FOR_STATUS[Status.MISSING_INFO])
                )
            else:
                ws.write_formula(
                    row, c_sq, f"=MAX(H{r}-S{r},0)", styles.get("qty"), float(line.saving_qty)
                )
            _money(ws, styles, row, c_sa, f"=ROUND(O{r}*I{r},{money})", line.saving_amount, money)

            if line.excess_qty is None:
                ws.write_string(
                    row, c_xq, "-", styles.get("center", FILL_FOR_STATUS[Status.MISSING_INFO])
                )
            else:
                ws.write_formula(
                    row, c_xq, f"=MAX(S{r}-H{r},0)", styles.get("qty"), float(line.excess_qty)
                )
            _money(ws, styles, row, c_xa, f"=ROUND(Q{r}*I{r},{money})", line.excess_amount, money)
        else:
            for col_idx in (c_sq, c_sa, c_xq, c_xa):
                ws.write_blank(row, col_idx, None, styles.get("text"))

        ws.write_string(
            row, c_status, line.status.value, styles.get("text", FILL_FOR_STATUS.get(line.status))
        )
        ws.write_string(row, c_remark, line.remark or "", styles.get("text"))
        row += 1

    def write_section(section: DeviationSection, label: str, *, is_agr: bool) -> int:
        nonlocal row
        ws.write_string(row, c_desc, label, styles.get("section"))
        row += 1
        first = row + 1
        cur_heading: str | None = None
        for line in section.lines:
            if line.heading is not None and line.heading != cur_heading:
                ws.write_string(row, c_desc, line.heading, styles.get("group"))
                row += 1
            cur_heading = line.heading
            write_row(line, is_agr=is_agr)
        last = row
        ws.write_string(
            row,
            c_desc,
            "Total of the agreement items" if is_agr else "Total of the extra items",
            styles.get("total_label"),
        )
        specs: list[tuple[int, ColumnAmounts | None]] = [
            (c_oa, section.original if is_agr else None),
            (c_aa, section.agreement if is_agr else None),
            (c_da, section.done),
            (c_ta, section.to_be_done),
            (c_sa, section.saving if is_agr else None),
            (c_xa, section.excess if is_agr else None),
            (c_ra, section.revised),
        ]
        active = [(c, ca) for c, ca in specs if ca is not None]
        for col_idx, ca in active:
            c = xl_col_to_name(col_idx)
            _money(
                ws,
                styles,
                row,
                col_idx,
                f"=SUM({c}{first}:{c}{last})",
                ca.items_total,
                money,
                total=True,
                fill=FILL_FOR_STATUS.get(ca.status),
            )
        sec_status = worst_status(ca.status for _, ca in active)
        ws.write_string(
            row, c_status, sec_status.value, styles.get("text", FILL_FOR_STATUS.get(sec_status))
        )
        total_r = row + 1
        row += 1
        row, with_r = _charge_chain_rows(
            ws,
            styles,
            row,
            section.charges,
            specs,
            total_r,
            c_ar,
            charge_places,
            c_desc,
            c_status,
            c_remark,
        )
        return with_r

    if dev.agreement is not None:
        agr_with_row = write_section(dev.agreement, "A. Agreement items", is_agr=True)
    if dev.extra is not None:
        if row > start_row + 1:
            row += 1
        label = "B. Extra items" if dev.agreement is not None else "A. Extra items"
        ext_with_row = write_section(dev.extra, label, is_agr=False)

    row += 1
    row, adj_tot_row = _write_adjustments(
        ws,
        styles,
        row,
        dev,
        c_desc,
        c_da,
        c_ta,
        c_ra,
        c_status,
        c_remark,
        money,
    )

    summary_links: list[tuple[str, str | None, Decimal | None, Status | None]] = []
    if any(r is not None for r in (agr_with_row, ext_with_row)):
        row += 1
        grand_r = row + 1
        ws.write_string(
            row, c_desc, f"Grand totals (to {total_places} decimals)", styles.get("total_label")
        )
        agr, ext, adj = dev.agreement, dev.extra, (adj_tot_row, True)

        def parts(name: str) -> list[tuple[int | None, bool]]:
            return [
                _with(agr_with_row, getattr(agr, name, None)),
                _with(ext_with_row, getattr(ext, name, None)),
                adj,
            ]

        col_defs = [
            (c_oa, parts("original")[:1], dev.original_total),
            (c_aa, parts("agreement")[:1], dev.agreement_total),
            (c_da, parts("done"), dev.done_total),
            (c_ta, parts("to_be_done"), dev.to_be_done_total),
            (c_sa, parts("saving")[:1], dev.saving_total),
            (c_xa, parts("excess")[:1], dev.excess_total),
            (c_ra, parts("revised"), dev.revised_total),
        ]
        for col_idx, sec_rows, value in col_defs:
            _grand_total(ws, styles, row, col_idx, sec_rows, value, total_places, dev.status)
        ws.write_string(
            row, c_status, dev.status.value, styles.get("text", FILL_FOR_STATUS.get(dev.status))
        )
        row += 2

        comp_ref = sheet_ref(prof.sheets.comparative)
        bill_label = f"Work done (up to {dev.latest_bill})" if dev.latest_bill else "Work done"
        for lbl_text, col_idx, val in (
            ("Original T.S. total", c_oa, dev.original_total),
            (bill_label, c_da, dev.done_total),
            ("Work to be done", c_ta, dev.to_be_done_total),
            ("Saving vs Agreement", c_sa, dev.saving_total),
            ("Excess vs Agreement", c_xa, dev.excess_total),
            ("Revised estimate total", c_ra, dev.revised_total),
        ):
            if val is not None:
                summary_links.append(
                    (lbl_text, f"{comp_ref}!${xl_col_to_name(col_idx)}${grand_r}", val, dev.status)
                )

        ws.write_string(row, c_desc, "Comparative summary", styles.get("section"))
        ws.write_string(row, c_oq, f"Amount diff ({cur})", styles.get("header"))
        ws.write_string(row, c_or, "% Deviation", styles.get("header"))
        row += 1
        for title, left_let, right_let, diff_val, pct_val in (
            (
                "Executed vs Original T.S.",
                "L",
                "G",
                dev.executed_vs_original,
                dev.executed_vs_original_pct,
            ),
            (
                "Revised vs Original T.S.",
                "T",
                "G",
                dev.revised_vs_original,
                dev.revised_vs_original_pct,
            ),
            (
                "Revised vs Agreement",
                "T",
                "J",
                dev.revised_vs_agreement,
                dev.revised_vs_agreement_pct,
            ),
        ):
            r = row + 1
            ws.write_string(row, c_desc, title, styles.get("text"))
            _money(
                ws,
                styles,
                row,
                c_oq,
                f"={left_let}{grand_r}-{right_let}{grand_r}",
                diff_val,
                total_places,
            )
            if pct_val is None:
                ws.write_string(row, c_or, _NO_AMOUNT, styles.get("center"))
            else:
                ws.write_formula(
                    row,
                    c_or,
                    f"=ROUND(E{r}*100/{right_let}{grand_r},2)",
                    styles.get("percent"),
                    float(pct_val),
                )
            row += 1

    if dev.beyond_limits:
        row = _write_beyond_limits(ws, styles, row + 1, dev, item_rows, money, cur, c_remark)

    ws.write_string(
        row + 1,
        c_desc,
        "Saving = MAX(Agreement qty - Revised qty, 0); Excess = MAX(Revised qty - Agreement qty, "
        "0). Each section carries its own ordered charge chain.",
        styles.get("value"),
    )
    write_signoff_footer(ws, styles, row + 2, prof.signoff_roles)
    apply_print_setup(ws, landscape=True, paper_code=prof.paper_code)
    return summary_links
