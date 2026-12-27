"""The running account (RA) bill's sheet, in the order of CPWA Form 26: part I, the account of the
work executed, and part III, the memorandum of payments.

Every worked-out cell is a live formula with the engine's value (``RunningBill``) beside it; what is
typed (rates, the quantities of the bill before, advances, sums withheld) is a number. What is not
known says so, in the colour of missing information: never 0. The bills made before this one are
shown as they were worked out, or passed."""

from __future__ import annotations

from decimal import Decimal

from xlsxwriter.worksheet import Worksheet

from buildmetric.excel.deviation import (
    RevisedRefs,
    _charge_chain_rows,
    _money,
    _num_str,
    _number_or_missing,
)
from buildmetric.excel.names import sheet_ref
from buildmetric.excel.profile import DEFAULT_PROFILE, TemplateProfile
from buildmetric.excel.styles import (
    FILL_FOR_STATUS,
    Styles,
    apply_print_setup,
    write_signoff_footer,
)
from buildmetric.model.enums import Status
from buildmetric.model.results import (
    BillLine,
    BillSection,
    EstimateResult,
    PaymentMemorandum,
    RecoveryAmount,
    RunningBill,
)

RUNNING_BILL = "RA Bill"
#: Columns (0-based): Sl., item, description, unit, rate; the quantity up to date, on the bill
#: before and since; the amount up to date, on the bill before and since; status, remarks.
C_SL, C_CODE, C_DESC, C_UNIT, C_RATE, C_QTY, C_QTY_WAS, C_QTY_NOW = range(8)
C_AMT, C_AMT_WAS, C_AMT_NOW, C_STATUS, C_REMARK = range(8, 13)
WIDTH = 13
_MISSING = FILL_FOR_STATUS[Status.MISSING_INFO]
_NOT_KNOWN = "not known"
#: Where a recovery stands in the memorandum of payments.
_PLACE = {"withheld": "5 (b)", "this_work": "8 (a)", "other": "8 (b)"}


def write_running_bill(
    ws: Worksheet,
    styles: Styles,
    start_row: int,
    result: EstimateResult,
    refs: RevisedRefs,
    *,
    profile: TemplateProfile | None = None,
) -> list[tuple[str, str | None, Decimal | None, Status | None]]:
    """Writes the sheet; returns the Summary's links ``(label, cell, value, status)``."""
    prof = profile or DEFAULT_PROFILE
    bill = result.running_bill
    assert bill is not None
    sheet = _Sheet(ws, styles, bill, refs, prof)
    sheet.heading(start_row)
    sheet.account()
    sheet.recoveries()
    sheet.memorandum()
    sheet.bills()
    ws.write_string(
        sheet.row,
        C_DESC,
        "In the order of CPWA Form 26 (Running Account Bill; Central Public Works Account Code, "
        "paras 10.2.12 and 10.2.14). The figures since the previous bill are the difference of the "
        f"two columns before them; totals and recoveries are to {bill.rules.total_decimals} "
        "decimals.",
        styles.get("value"),
    )
    write_signoff_footer(ws, styles, sheet.row + 1, prof.signoff_roles)
    apply_print_setup(ws, landscape=True, paper_code=prof.paper_code)
    ws.repeat_rows(start_row)
    own = sheet_ref(prof.sheets.running_bill)
    return [
        (f"{bill.bill}: {label}", None if cell is None else f"{own}!{cell}", value, bill.status)
        for label, cell, value in (
            ("value of work to date", sheet.value_cell, bill.value_to_date),
            ("now to be paid", sheet.net_cell, bill.memorandum.net),
        )
    ]


class _Sheet:
    def __init__(
        self,
        ws: Worksheet,
        styles: Styles,
        bill: RunningBill,
        refs: RevisedRefs,
        prof: TemplateProfile,
    ) -> None:
        self.ws, self.styles, self.bill, self.refs, self.prof = ws, styles, bill, refs, prof
        self.money = bill.rules.item_decimals
        self.places = bill.rules.total_decimals
        self.row = 0
        self.sl = 0
        #: Each section's row of its items' total and of its total with the charges (1-based).
        self.totals: list[tuple[BillSection, int, int]] = []
        #: The rows of A and F (1-based), and of each recovery.
        self.a_row = self.f_row = 0
        self.recovery_rows: list[tuple[RecoveryAmount, int]] = []
        self.value_cell: str | None = None
        self.net_cell: str | None = None

    def text(self, col: int, text: str, kind: str = "text", fill: str | None = None) -> None:
        self.ws.write_string(self.row, col, text, self.styles.get(kind, fill))

    def not_known(self, col: int) -> None:
        self.text(col, _NOT_KNOWN, "center", _MISSING)

    def amount(
        self, col: int, formula: str, value: Decimal | None, *, places: int, total: bool = False
    ) -> None:
        if value is None:
            self.not_known(col)
        else:
            _money(self.ws, self.styles, self.row, col, formula, value, places, total=total)

    def entered(self, col: int, value: Decimal | None) -> None:
        """A sum of money a person typed, or an earlier bill's: a number, not a formula."""
        if value is None:
            self.not_known(col)
        else:
            self.ws.write_number(self.row, col, float(value), self.styles.money(self.places))

    # -- part I: the account of the work executed --------------------------------------------------

    def heading(self, row: int) -> None:
        ws, lbl, cur = self.ws, self.prof.labels, self.prof.currency
        before = self.bill.previous_bill or "previous bill"
        for col, title in enumerate(
            (
                lbl.sl_no,
                lbl.boq_no,
                lbl.description,
                lbl.unit,
                f"Rate ({cur})",
                "Qty executed up to date",
                f"Qty up to {before}",
                "Qty since the previous bill",
                f"Amount up to date ({cur})",
                f"Amount up to {before} ({cur})",
                f"Amount since the previous bill ({cur})",
                lbl.status,
                "Remarks",
            )
        ):
            ws.write_string(row, col, title, self.styles.get("header"))
        ws.set_column(C_SL, C_CODE, 8)
        ws.set_column(C_DESC, C_DESC, 46)
        ws.set_column(C_UNIT, C_UNIT, 8)
        ws.set_column(C_RATE, C_QTY_NOW, 13)
        ws.set_column(C_AMT, C_AMT_NOW, 16)
        ws.set_column(C_STATUS, C_STATUS, 14)
        ws.set_column(C_REMARK, C_REMARK, 40)
        ws.freeze_panes(row + 1, 0)
        self.row = row + 1

    def account(self) -> None:
        bill = self.bill
        letters = iter("AB")
        for section, label in (
            (bill.agreement, "Agreement items"),
            (bill.extra, "Extra items"),
        ):
            if section is not None:
                self.section(section, f"{next(letters)}. {label}")
        if not self.totals:
            self.text(C_DESC, "Nothing is executed yet: no item has a quantity in this bill.")
            self.row += 1
        if bill.not_executed:
            self.text(
                C_DESC,
                f"{bill.not_executed} item(s) of the agreement or the extra items have nothing "
                "executed yet and are not listed.",
                "group",
            )
            self.row += 1
        self.row += 1

        def grand(col: str, pick: str) -> str:
            known = [
                f"{col}{with_row}"
                for section, _, with_row in self.totals
                if getattr(getattr(section, pick), "with_charges", None) is not None
            ]
            return f"=ROUND({'+'.join(known) or 0},{self.places})"

        self.text(C_DESC, "Total value of work done to date (A)", "total_label")
        self.amount(
            C_AMT, grand("I", "to_date"), bill.value_to_date, places=self.places, total=True
        )
        self.a_row = self.row + 1
        if bill.value_to_date is not None:
            self.value_cell = f"$I${self.a_row}"
        self.amount(
            C_AMT_WAS, grand("J", "previous"), bill.value_previous, places=self.places, total=True
        )
        fill = FILL_FOR_STATUS.get(bill.status)
        self.text(C_STATUS, bill.status.value, "text", fill)
        self.row += 1
        self.text(C_DESC, "Deduct: value of work shown on the previous bill", "total_label")
        self.amount(C_AMT, f"=J{self.a_row}", bill.value_previous, places=self.places)
        self.row += 1
        self.text(C_DESC, "Net value of work since the previous bill (F)", "total_label")
        self.f_row = self.row + 1
        self.amount(
            C_AMT,
            f"=I{self.a_row}-I{self.f_row - 1}",
            bill.value_since,
            places=self.places,
            total=True,
        )
        self.row += 1
        if bill.value_since_in_words:
            self.text(C_DESC, f"(F) in words: {bill.value_since_in_words}")
            self.row += 1
        self.row += 1

    def section(self, section: BillSection, label: str) -> None:
        self.text(C_DESC, label, "section")
        self.row += 1
        first = self.row + 1
        heading: str | None = None
        for line in section.lines:
            if line.heading is not None and line.heading != heading:
                self.text(C_DESC, line.heading, "group")
                self.row += 1
            heading = line.heading
            self.line(line)
        last = self.row
        now, then, since = section.to_date, section.previous, section.since
        kind = "agreement" if section.kind == "agreement" else "extra"
        self.text(C_DESC, f"Total of the {kind} items", "total_label")
        columns = [(C_AMT, "I", now), (C_AMT_WAS, "J", then)]
        for col, letter, amounts in columns:
            value = None if amounts is None else amounts.items_total
            formula = f"=SUM({letter}{first}:{letter}{last})"
            self.amount(col, formula, value, places=self.money, total=True)
        self.text(C_STATUS, now.status.value, "text", FILL_FOR_STATUS.get(now.status))
        total_row = self.row + 1
        self.row, with_row = _charge_chain_rows(
            self.ws,
            self.styles,
            self.row + 1,
            section.charges,
            [(C_AMT, now), (C_AMT_WAS, then)],
            total_row,
            C_RATE,
            self.bill.rules.charge_decimals,
            C_DESC,
            C_STATUS,
            C_REMARK,
        )
        # Since the previous bill: every total the difference of the two before it.
        count = len(section.charges)
        values = [None if since is None else since.items_total]
        if count:
            values += [None] * count if since is None else since.charges
            values.append(None if since is None else since.with_charges)
        after = self.row
        for offset, value in enumerate(values):
            self.row, r = total_row - 1 + offset, total_row + offset
            total = offset in (0, len(values) - 1)
            self.amount(C_AMT_NOW, f"=I{r}-J{r}", value, places=self.money, total=total)
            if then is None and offset:
                self.not_known(C_AMT_WAS)
        self.row = after + 1
        self.totals.append((section, total_row, with_row))

    def line(self, line: BillLine) -> None:
        ws, styles, r = self.ws, self.styles, self.row + 1
        self.sl += 1
        ws.write_number(self.row, C_SL, self.sl, styles.get("center"))
        self.text(C_CODE, line.code, "center")
        self.text(C_DESC, line.description)
        self.text(C_UNIT, line.unit.value, "center")
        _number_or_missing(ws, styles, self.row, C_RATE, line.rate, "rate")
        # The quantity up to date is the Revised Abstract's: typed in one place of the workbook.
        done = f"{sheet_ref(self.prof.sheets.revised_abstract)}!${self.refs.done_col}$"
        ws.write_formula(
            self.row,
            C_QTY,
            f"={done}{self.refs.rows[line.code]}",
            styles.get("qty"),
            float(line.to_date_qty),
        )
        if line.previous_qty is None or line.this_qty is None:
            self.not_known(C_QTY_WAS)
            self.not_known(C_QTY_NOW)
        else:
            ws.write_number(self.row, C_QTY_WAS, float(line.previous_qty), styles.get("qty"))
            fill = FILL_FOR_STATUS[Status.NEEDS_REVIEW] if line.this_qty < 0 else None
            ws.write_formula(
                self.row, C_QTY_NOW, f"=F{r}-G{r}", styles.get("qty", fill), float(line.this_qty)
            )
        self.amount(
            C_AMT, f"=ROUND(F{r}*E{r},{self.money})", line.to_date_amount, places=self.money
        )
        self.amount(
            C_AMT_WAS, f"=ROUND(G{r}*E{r},{self.money})", line.previous_amount, places=self.money
        )
        self.amount(C_AMT_NOW, f"=I{r}-J{r}", line.this_amount, places=self.money)
        self.text(C_STATUS, line.status.value, "text", FILL_FOR_STATUS.get(line.status))
        self.text(C_REMARK, line.remark or "")
        self.row += 1

    # -- the recoveries ----------------------------------------------------------------------------

    def recoveries(self) -> None:
        listed, cur = self.bill.memorandum.recoveries, self.prof.currency
        self.text(C_DESC, "Recoveries and sums withheld in this bill", "section")
        self.row += 1
        if not listed:
            self.text(C_DESC, "None is entered: nothing is taken off this bill.")
            self.row += 2
            return
        for col, title in (
            (C_CODE, "In item"),
            (C_DESC, "Recovery"),
            (C_RATE, "Percentage"),
            (C_QTY, f"Of the work since the previous bill ({cur})"),
            (C_QTY_WAS, f"Recovered before ({cur})"),
            (C_QTY_NOW, f"Until it reaches ({cur})"),
            (C_AMT, f"In this bill ({cur})"),
            (C_REMARK, "From"),
        ):
            self.text(col, title, "header")
        self.row += 1
        for recovery in listed:
            self.recovery(recovery)
        self.row += 1

    def recovery(self, recovery: RecoveryAmount) -> None:
        r, places = self.row + 1, self.places
        self.recovery_rows.append((recovery, r))
        self.text(C_CODE, _PLACE[recovery.head], "center")
        label = recovery.name
        if recovery.percent is not None:
            on = "items alone" if recovery.base == "items" else "work with its charges"
            label += f" ({_num_str(recovery.percent)}% of the {on})"
        if recovery.limit_percent is not None:
            label += f", up to {_num_str(recovery.limit_percent)}% of the agreement's amount"
        self.text(C_DESC, label)
        self.text(C_REMARK, recovery.citation or "")
        if recovery.percent is None:
            self.entered(C_AMT, recovery.amount)
            self.row += 1
            return
        self.ws.write_number(self.row, C_RATE, float(recovery.percent), self.styles.get("percent"))
        if recovery.base == "gross":
            on_formula = f"=I{self.f_row}"
        else:
            totals = [
                f"K{total_row}"
                for section, total_row, _ in self.totals
                if section.since is not None and section.since.items_total is not None
            ]
            on_formula = "=" + ("+".join(totals) or "0")
        self.amount(C_QTY, on_formula, recovery.on, places=self.money)
        rounded = f"ROUND(F{r}*E{r}/100,{places})"
        if recovery.limit_percent is None:
            self.amount(C_AMT, f"={rounded}", recovery.amount, places=places)
        else:
            self.entered(C_QTY_WAS, recovery.before)
            cell = (
                self.refs.agreement_items if recovery.base == "items" else self.refs.agreement_total
            )
            whole = f"{sheet_ref(self.prof.sheets.revised_abstract)}!{cell}"
            limit = f"=ROUND({whole}*{_num_str(recovery.limit_percent)}/100,{places})"
            self.amount(C_QTY_NOW, limit, recovery.limit, places=places)
            formula = f"=MIN({rounded},MAX(H{r}-G{r},0))"
            self.amount(C_AMT, formula, recovery.amount, places=places)
        self.row += 1

    # -- part III: the memorandum of payments ------------------------------------------------------

    def memorandum(self) -> None:
        memo, cur = self.bill.memorandum, self.prof.currency
        self.text(C_DESC, "Memorandum of payments", "section")
        self.text(C_AMT, f"Amount ({cur})", "header")
        self.row += 1
        rows: dict[str, int] = {}

        def item(
            key: str, number: str, label: str, value: Decimal | None, formula: str | None = None,
            *, total: bool = False, remark: str = "",
        ) -> None:  # fmt: skip
            rows[key] = self.row + 1
            self.text(C_CODE, number, "center")
            self.text(C_DESC, label, "total_label" if total else "text")
            if formula is None:
                self.entered(C_AMT, value)
            else:
                self.amount(C_AMT, formula, value, places=self.places, total=total)
            if remark:
                self.text(C_REMARK, remark)
            self.row += 1

        def at(key: str) -> str:
            return f"I{rows[key]}"

        def recovered(head: str) -> str:
            cells = [f"I{r}" for recovery, r in self.recovery_rows if recovery.head == head]
            return "=" + ("+".join(cells) or "0")

        none = "None entered in this bill"
        advances = _since(memo) if memo.advances_entered else none
        item("work", "1", "Value of work actually measured, up to date (A)",
             self.bill.value_to_date, f"=I{self.a_row}")  # fmt: skip
        item("advance", "2", "Advance payments for work not yet measured, up to date",
             memo.advance_to_date, remark=advances)  # fmt: skip
        item("secured", "3", "Secured advances on the security of materials, outstanding",
             memo.secured_to_date, remark="" if memo.secured_entered else none)  # fmt: skip
        item("total", "4", "Total (1 + 2 + 3)", memo.total,
             f"={at('work')}+{at('advance')}+{at('secured')}", total=True)  # fmt: skip
        item("held_before", "5 (a)", "Deduct: amount withheld from the previous bills",
             memo.withheld_previous)  # fmt: skip
        item("held_now", "5 (b)", "Deduct: amount withheld from this bill (released: less than 0)",
             memo.withheld_this, recovered("withheld"))  # fmt: skip
        item("up_to_date", "6", "Up-to-date payment (4 - 5) (K)", memo.up_to_date_payment,
             f"={at('total')}-{at('held_before')}-{at('held_now')}", total=True)  # fmt: skip
        item("paid", "7", "Total payments already made, entry (K) of the previous bill",
             memo.paid_before, remark=self.paid_from())  # fmt: skip
        item("payable", "8", "Payments now to be made (6 - 7)", memo.payable,
             f"={at('up_to_date')}-{at('paid')}", total=True)  # fmt: skip
        item("this_work", "8 (a)", "By recovery of amounts creditable to this work",
             memo.this_work, recovered("this_work"))  # fmt: skip
        item("other", "8 (b)", "By recovery of amounts creditable to other heads of account",
             memo.other, recovered("other"))  # fmt: skip
        item("net", "8 (c)", "By cheque or transfer (8 - 8a - 8b)", memo.net,
             f"={at('payable')}-{at('this_work')}-{at('other')}", total=True)  # fmt: skip
        if memo.net is not None:
            self.net_cell = f"$I${rows['net']}"
        if memo.net_in_words:
            self.text(C_DESC, f"(8c) in words: {memo.net_in_words}")
            self.row += 1
        self.row += 1

    def paid_from(self) -> str:
        before = self.bill.previous_bill
        return {
            "first": "This is the first bill of the work",
            "passed": f"{before}, as it was passed",
            "worked_out": f"{before}, as worked out here",
            None: "Not entered: see the Review sheet",
        }[self.bill.memorandum.paid_before_from]

    # -- the bills so far --------------------------------------------------------------------------

    def bills(self) -> None:
        if len(self.bill.bills) < 2:
            return
        cur = self.prof.currency
        self.text(C_DESC, "Bills so far", "section")
        self.row += 1
        for col, title in (
            (C_DESC, "Bill"),
            (C_AMT, f"Value of work to date ({cur})"),
            (C_AMT_WAS, f"Since the bill before ({cur})"),
            (C_AMT_NOW, f"Up-to-date payment ({cur})"),
            (C_REMARK, "Remarks"),
        ):
            self.text(col, title, "header")
        self.row += 1
        for bill in self.bill.bills:
            self.text(C_DESC, f"{bill.bill} ({bill.date})" if bill.date else bill.bill)
            self.entered(C_AMT, bill.value_to_date)
            self.entered(C_AMT_WAS, bill.value_since)
            self.entered(C_AMT_NOW, bill.up_to_date_payment)
            self.text(C_REMARK, "Payment as passed" if bill.as_passed else "")
            self.row += 1
        self.row += 1


def _since(memo: PaymentMemorandum) -> str:
    if memo.advance_previous is None or memo.advance_since is None:
        return ""
    return (
        f"As per the previous bill {_num_str(memo.advance_previous)}, since then "
        f"{_num_str(memo.advance_since)}"
    )
