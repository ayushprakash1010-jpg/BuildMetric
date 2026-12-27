"""The latest running account (RA) bill, in Decimal, in the order of the form Indian public works
pay on: CPWA Form 26 ("Running Account Bill", Central Public Works Account Code, paras 10.2.12 and
10.2.14). Part I, the account of the work executed: up to date, less the bill before. Part III, the
memorandum of payments: advances, what is withheld, what was paid before, the recoveries, and what
is to be paid now.

The quantities are the ones a person recorded (``Estimate.progress``); the rates and the charges are
the agreement's and the extra items'. The value of the work since the bill before is a difference of
two totals, so that the columns add up. Totals and recoveries are to the rule set's
``total_decimals`` (the rupee: para 10.2.17, Note 1), items and charges as everywhere else.

Nothing is assumed. A first recorded bill that does not say it is the first of the work, and has not
been entered as passed, leaves what was paid before it unknown (None, MISSING_INFO), never 0; so
does a security deposit's limit while the agreement's amount is not known.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from buildmetric.model.enums import Severity, Status, worst_status
from buildmetric.model.estimate import Charge, Estimate, ProgressBill, Recovery
from buildmetric.model.results import (
    AmountLine,
    AmountSection,
    BillLine,
    BillSection,
    BillSoFar,
    ColumnAmounts,
    EstimateAmounts,
    Issue,
    PaymentMemorandum,
    RecoveryAmount,
    RunningBill,
)
from buildmetric.rules.ruleset import AmountRules
from buildmetric.takeoff.amounts import apply_charge_chain, item_amount, sum_amounts
from buildmetric.units import round_half_up
from buildmetric.words import rupees_in_words

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)


@dataclass
class _Made:
    """What one bill comes to, for the bill after it to go on from."""

    items: Decimal | None
    gross: Decimal | None
    advances: Decimal | None = _ZERO
    withheld: Decimal | None = _ZERO
    paid: Decimal | None = _ZERO
    paid_from: Literal["first", "passed", "worked_out"] = "worked_out"
    #: The estimate's recoveries up to date, by name (None: not known).
    recovered: dict[str, Decimal | None] = field(default_factory=dict)


def running_bill(
    estimate: Estimate, amounts: EstimateAmounts
) -> tuple[RunningBill | None, list[Issue]]:
    """The statement of the last bill of ``estimate.progress``; None without a bill, or without
    amount rules (``AMOUNT_RULES_MISSING`` says so already)."""
    rules, issues = amounts.rules, []
    if not estimate.progress or rules is None:
        return None, issues
    before: _Made | None = None
    so_far: list[BillSoFar] = []
    memo = PaymentMemorandum()
    for index, bill in enumerate(estimate.progress):
        latest = index == len(estimate.progress) - 1
        if index == 0:
            before = _nothing_before(estimate) if bill.first else None
        value = _value(bill, amounts, rules)
        # What is not known is said once, of the bill it matters to: the latest.
        memo, made = _memorandum(estimate, bill, value, before, amounts, rules, issues, latest)
        so_far.append(
            BillSoFar(
                bill=bill.bill,
                date=bill.date.isoformat() if bill.date else None,
                value_to_date=value.gross,
                value_since=_less(value.gross, before.gross if before else None),
                up_to_date_payment=made.paid,
                net=memo.net,
                as_passed=bill.as_passed is not None,
            )
        )
        if latest:
            break
        before = made
    bill = estimate.progress[-1]
    previous = estimate.progress[-2] if len(estimate.progress) > 1 else None
    asked = _payment_asked(estimate)
    if before is None or before.paid is None:
        issues.append(_previous_unknown(estimate, asked))
    sections = [
        None if sec is None else _bill_section(sec, bill, previous, bill.first, rules)
        for sec in (amounts.agreement, amounts.extra)
    ]
    shown = [sec for sec in sections if sec is not None and sec.lines]
    priced = sum(len(sec.lines) for sec in (amounts.agreement, amounts.extra) if sec is not None)
    if asked and estimate.adjustments:
        issues.append(_adjustments_left_out(estimate))
    if asked and not estimate.recoveries and all(r.head == "withheld" for r in bill.recoveries):
        issues.append(_no_recoveries(bill))
    statuses = [sec.to_date.status for sec in shown]
    statuses += [ln.status for sec in shown for ln in sec.lines]
    if memo.net is None:
        statuses.append(Status.MISSING_INFO)
    return (
        RunningBill(
            rules=rules,
            bill=bill.bill,
            date=bill.date.isoformat() if bill.date else None,
            entered_by=bill.entered_by,
            note=bill.note,
            previous_bill=previous.bill if previous else None,
            previous_date=previous.date.isoformat() if previous and previous.date else None,
            agreement=next((s for s in shown if s.kind == "agreement"), None),
            extra=next((s for s in shown if s.kind == "extra"), None),
            not_executed=priced - sum(len(sec.lines) for sec in shown),
            value_to_date=so_far[-1].value_to_date,
            value_previous=before.gross if before else None,
            value_since=so_far[-1].value_since,
            value_since_in_words=None
            if so_far[-1].value_since is None
            else rupees_in_words(so_far[-1].value_since),
            memorandum=memo,
            bills=so_far,
            status=worst_status(statuses or [Status.CALCULATED]),
        ),
        issues,
    )


def _payment_asked(estimate: Estimate) -> bool:
    """Whether anything of a payment was entered. Bills can be recorded for the comparison with the
    agreement alone (work done up to the sixth bill): their payment is then not asked for, and what
    it lacks is no error."""
    return bool(estimate.recoveries) or any(
        bill.first
        or bill.as_passed is not None
        or bill.recoveries
        or bill.advance_payments is not None
        or bill.secured_advances is not None
        for bill in estimate.progress
    )


# -- the value of the work -------------------------------------------------------------------------


def _nothing_before(estimate: Estimate) -> _Made:
    recovered: dict[str, Decimal | None] = {r.name: _ZERO for r in estimate.recoveries}
    return _Made(items=_ZERO, gross=_ZERO, paid_from="first", recovered=recovered)


def _value(bill: ProgressBill, amounts: EstimateAmounts, rules: AmountRules) -> _Made:
    """The value of the work up to ``bill``: the items alone, and with their charges, to the
    rupee."""
    columns = [
        _column(sec.lines, bill, _charges(sec), rules)
        for sec in (amounts.agreement, amounts.extra)
        if sec is not None
    ]
    items = [c.items_total for c in columns if c.items_total is not None]
    gross = [c.with_charges for c in columns if c.with_charges is not None]
    return _Made(
        items=sum(items, _ZERO) if items else None,
        gross=round_half_up(sum(gross, _ZERO), rules.total_decimals) if gross else None,
    )


def _charges(section: AmountSection) -> list[Charge]:
    return [c.charge for c in section.charges]


def _qty(bill: ProgressBill, line: AmountLine) -> Decimal:
    # A bill gives the cumulative quantity of what is executed: an item it does not name is not.
    return bill.quantities.get(line.code, _ZERO)


def _column(
    lines: list[AmountLine], bill: ProgressBill, charges: list[Charge], rules: AmountRules
) -> ColumnAmounts:
    executed = [ln for ln in lines if _qty(bill, ln) != _ZERO]
    values = [item_amount(_qty(bill, ln), ln.rate, rules) for ln in executed]
    # Nothing executed is 0, to the same decimals as every sum.
    total = sum_amounts(values, rules) if values else round_half_up(_ZERO, rules.item_decimals)
    applied, with_charges = apply_charge_chain(total, charges, rules)
    statuses = [Status.NEEDS_REVIEW if ln.review_note else Status.CALCULATED for ln in executed]
    statuses += [Status.MISSING_INFO] * any(v is None for v in values)
    return ColumnAmounts(
        items_total=total,
        charges=applied,
        with_charges=with_charges,
        status=worst_status(statuses or [Status.CALCULATED]),
    )


def _bill_section(
    section: AmountSection,
    bill: ProgressBill,
    previous: ProgressBill | None,
    first: bool,
    rules: AmountRules,
) -> BillSection:
    """The section's items of which anything was executed up to ``bill`` or the one before."""
    known = previous is not None or first
    empty = ProgressBill(bill="none")
    lines = [
        _bill_line(line, bill, (previous or empty) if known else None, rules)
        for line in section.lines
        if _qty(bill, line) != _ZERO or (previous is not None and _qty(previous, line) != _ZERO)
    ]
    charges = _charges(section)
    now = _column(section.lines, bill, charges, rules)
    then = _column(section.lines, previous or empty, charges, rules) if known else None
    return BillSection(
        kind=section.kind,
        lines=lines,
        charges=charges,
        to_date=now,
        previous=then,
        since=None if then is None else _difference(now, then),
    )


def _difference(now: ColumnAmounts, then: ColumnAmounts) -> ColumnAmounts:
    return ColumnAmounts(
        items_total=_less(now.items_total, then.items_total),
        charges=[_less(a, b) for a, b in zip(now.charges, then.charges, strict=True)],
        with_charges=_less(now.with_charges, then.with_charges),
        status=worst_status([now.status, then.status]),
    )


def _bill_line(
    line: AmountLine, bill: ProgressBill, previous: ProgressBill | None, rules: AmountRules
) -> BillLine:
    to_date = _qty(bill, line)
    was = None if previous is None else _qty(previous, line)
    now = item_amount(to_date, line.rate, rules)
    then = None if was is None else item_amount(was, line.rate, rules)
    statuses = [Status.CALCULATED if now is not None else Status.MISSING_INFO]
    remarks = [line.remark] if line.remark else []
    if line.review_note:
        statuses.append(Status.NEEDS_REVIEW)
        remarks.append(f"To check: {line.review_note}")
    if line.measured_qty is not None and to_date > line.measured_qty:
        statuses.append(Status.NEEDS_REVIEW)
        remarks.append(f"More than is measured (measured {line.measured_qty.normalize():f})")
    return BillLine(
        kind="extra" if line.kind == "extra" else "agreement",
        code=line.code,
        description=line.description,
        unit=line.unit,
        heading=line.heading,
        rate=line.rate,
        to_date_qty=to_date,
        previous_qty=was,
        this_qty=_less(to_date, was),
        to_date_amount=now,
        previous_amount=then,
        this_amount=_less(now, then),
        status=worst_status(statuses),
        remark="; ".join(remarks) or None,
    )


# -- the memorandum of payments --------------------------------------------------------------------


def _memorandum(
    estimate: Estimate,
    bill: ProgressBill,
    value: _Made,
    before: _Made | None,
    amounts: EstimateAmounts,
    rules: AmountRules,
    issues: list[Issue],
    latest: bool,
) -> tuple[PaymentMemorandum, _Made]:
    advances = bill.advance_payments or _ZERO
    secured = bill.secured_advances or _ZERO
    worked_out = [
        _recovered(recovery, value, before, amounts, rules) for recovery in estimate.recoveries
    ]
    if latest:
        for recovery, amount in zip(estimate.recoveries, worked_out, strict=True):
            _unknown_recovery(recovery, amount, bill, before, issues)
    typed = [
        RecoveryAmount(name=r.name, head=r.head, amount=r.amount, citation=r.note)
        for r in bill.recoveries
    ]
    recoveries = worked_out + typed

    def of(head: str) -> Decimal | None:
        found = [r.amount for r in recoveries if r.head == head]
        return _sum(found)

    total = _sum([value.gross, advances, secured])
    withheld_before = before.withheld if before else None
    withheld = _sum([withheld_before, of("withheld")])
    up_to_date = _less(total, withheld)
    paid_before = before.paid if before else None
    payable = _less(up_to_date, paid_before)
    this_work, other = of("this_work"), of("other")
    net = _less(payable, _sum([this_work, other]))
    memo = PaymentMemorandum(
        advance_previous=before.advances if before else None,
        advance_since=_less(advances, before.advances if before else None),
        advance_to_date=advances,
        advances_entered=bill.advance_payments is not None,
        secured_entered=bill.secured_advances is not None,
        secured_to_date=secured,
        total=total,
        withheld_previous=withheld_before,
        withheld_this=of("withheld"),
        withheld_to_date=withheld,
        up_to_date_payment=up_to_date,
        paid_before=paid_before,
        paid_before_from=None if before is None or paid_before is None else before.paid_from,
        payable=payable,
        recoveries=recoveries,
        this_work=this_work,
        other=other,
        net=net,
        net_in_words=None if net is None else rupees_in_words(net),
    )
    made = _Made(
        items=value.items,
        gross=value.gross,
        advances=advances,
        withheld=withheld,
        paid=up_to_date,
        recovered={r.name: _sum([r.before, r.amount]) for r in worked_out},
    )
    passed = bill.as_passed
    if passed is not None:
        if up_to_date is not None and up_to_date != passed.paid_to_date:
            issues.append(_passed_differs(bill, up_to_date, passed.paid_to_date))
        made.paid, made.withheld = passed.paid_to_date, passed.withheld_to_date
        made.paid_from = "passed"
        made.recovered = {r.name: passed.recovered_to_date.get(r.name) for r in estimate.recoveries}
    return memo, made


def _recovered(
    recovery: Recovery,
    value: _Made,
    before: _Made | None,
    amounts: EstimateAmounts,
    rules: AmountRules,
) -> RecoveryAmount:
    """A percentage of the work since the bill before, until its limit is reached."""

    def rounded(on: Decimal, percent: Decimal) -> Decimal:
        return round_half_up(on * percent / _HUNDRED, rules.total_decimals)

    pick: Callable[[_Made], Decimal | None] = (
        (lambda made: made.items) if recovery.base == "items" else (lambda made: made.gross)
    )
    on = _less(pick(value), pick(before) if before else None)
    amount = None if on is None else rounded(on, recovery.percent)
    known_before = before.recovered.get(recovery.name) if before else None
    limit_on = limit = None
    if recovery.limit_percent is not None:
        limit_on = _agreement_amount(recovery, amounts)
        if limit_on is not None:
            limit = rounded(limit_on, recovery.limit_percent)
        if amount is not None and limit is not None and known_before is not None:
            amount = min(amount, max(limit - known_before, _ZERO))
        else:
            amount = None
    return RecoveryAmount(
        name=recovery.name,
        head=recovery.head,
        percent=recovery.percent,
        base=recovery.base,
        on=on,
        before=known_before,
        limit_percent=recovery.limit_percent,
        limit_on=limit_on,
        limit=limit,
        amount=amount,
        citation=recovery.citation,
    )


def _agreement_amount(recovery: Recovery, amounts: EstimateAmounts) -> Decimal | None:
    section = amounts.agreement
    if section is None or section.agreement_status in (None, Status.MISSING_INFO):
        return None
    if recovery.base == "items":
        return section.agreement_total
    return amounts.agreement_grand_total


def _sum(values: list[Decimal | None]) -> Decimal | None:
    if any(v is None for v in values):
        return None
    return sum((v for v in values if v is not None), _ZERO)


def _less(value: Decimal | None, taken: Decimal | None) -> Decimal | None:
    return None if value is None or taken is None else value - taken


# -- what is said of it ----------------------------------------------------------------------------


def _previous_unknown(estimate: Estimate, asked: bool) -> Issue:
    earliest, latest = estimate.progress[0].bill, estimate.progress[-1].bill
    return Issue(
        severity=Severity.ERROR if asked else Severity.INFO,
        code="BILL_PREVIOUS_UNKNOWN",
        message=f"Nothing says what was paid before bill '{earliest}', the first one recorded: the "
        f"sum to be paid on '{latest}' is not worked out. Say that '{earliest}' is the first bill "
        f"of the work; or record the bill before '{latest}' with its cumulative quantities and "
        "what it came to as passed.",
        entities=list(dict.fromkeys([earliest, latest])),
    )


def _unknown_recovery(
    recovery: Recovery,
    amount: RecoveryAmount,
    bill: ProgressBill,
    before: _Made | None,
    issues: list[Issue],
) -> None:
    if recovery.limit_percent is None or before is None:
        return
    if amount.limit is None:
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="RECOVERY_LIMIT_UNKNOWN",
                message=f"'{recovery.name}' stops at {recovery.limit_percent.normalize():f}% of "
                "the agreement's amount, which is not known (an agreement item has no quantity or "
                f"no rate): what bill '{bill.bill}' recovers of it, and so the sum to be paid, are "
                "not worked out.",
                entities=[bill.bill],
            )
        )
    if amount.before is None:
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="RECOVERY_BEFORE_UNKNOWN",
                message=f"'{recovery.name}' stops at a limit, and how much of it was recovered "
                f"before bill '{bill.bill}' is not entered: give it with the bill before, as "
                "passed. The sum to be paid is not worked out until then.",
                entities=[bill.bill],
            )
        )


def _passed_differs(bill: ProgressBill, worked_out: Decimal, passed: Decimal) -> Issue:
    return Issue(
        severity=Severity.WARNING,
        code="BILL_PASSED_DIFFERS",
        message=f"Bill '{bill.bill}' comes to an up-to-date payment of {worked_out:f} here, but "
        f"was passed for {passed:f}: the next bill goes on from what was passed. Check which "
        "quantity, rate or recovery the two differ in.",
        entities=[bill.bill],
    )


def _adjustments_left_out(estimate: Estimate) -> Issue:
    listed = "; ".join(f"{a.description}: {a.amount:f}" for a in estimate.adjustments)
    return Issue(
        severity=Severity.WARNING,
        code="BILL_LEAVES_OUT_ADJUSTMENTS",
        message=f"The adjustments of Section C ({listed}) are not dated to a bill, so the running "
        "bill leaves them out. Pay or recover them in the bill they belong to, as a sum of that "
        "bill.",
    )


def _no_recoveries(bill: ProgressBill) -> Issue:
    return Issue(
        severity=Severity.WARNING,
        code="BILL_NO_RECOVERIES",
        message="No recovery is entered (a security deposit, income tax, a cess): the sum to be "
        f"paid on bill '{bill.bill}' has nothing taken off. Enter them with the clause or the "
        "order each comes from.",
        entities=[bill.bill],
    )
