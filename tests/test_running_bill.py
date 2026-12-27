"""The running account bill in the order of CPWA Form 26, its recoveries, and the quantities beyond
an agreement's deviation limits. Every figure is worked out by hand from the synthetic estimate of
``test_amounts``: items 1 (450.55), 2 (5250), Q1 (715.40), extra item X1 (85.25); charges on the
agreement items 5% of the total, then 1% running; on the extra items 1%."""

from __future__ import annotations

from decimal import Decimal as D

import openpyxl
import pytest
from pydantic import ValidationError

from buildmetric.excel import write_estimate_workbook
from buildmetric.inputs import load_estimate
from buildmetric.model.enums import Severity, Status
from buildmetric.model.estimate import Estimate
from buildmetric.takeoff import run_estimate
from buildmetric.words import rupees_in_words
from tests.test_amounts import GENERATED_AT, ROOT, priced, run
from tests.workbook_check import excel_eval

SD = {
    "name": "Security deposit",
    "percent": "2.5",
    "base": "gross",
    "head": "other",
    "limit_percent": "2",
    "citation": "Synthetic agreement, clause 1",
}
TAX = {
    "name": "Income tax",
    "percent": "2",
    "base": "items",
    "head": "other",
    "citation": "Synthetic order",
}
RA1 = {
    "bill": "RA-1",
    "date": "2026-10-01",
    "first": True,
    "quantities": {"1": "5", "2": "1.0", "Q1": "2.0"},
    "secured_advances": "3000",
    "recoveries": [{"name": "Test reports awaited", "amount": "500", "head": "withheld"}],
}
RA2 = {
    "bill": "RA-2",
    "date": "2026-11-15",
    "quantities": {"1": "9", "2": "1.0", "Q1": "10", "X1": "2"},
    "advance_payments": "1000",
    "secured_advances": "1200",
    "recoveries": [
        {"name": "Test reports received", "amount": "-500", "head": "withheld"},
        {"name": "Material issued", "amount": "350", "head": "this_work"},
    ],
}


def billed(*bills, **overrides) -> Estimate:
    data = priced().model_dump(mode="json", exclude_none=True)
    data["progress"] = [dict(b) for b in (bills or (RA1, RA2))]
    data["recoveries"] = [SD, TAX]
    data.update(overrides)
    return Estimate.model_validate(data)


def codes(result) -> dict:
    return {i.code: i for i in result.issues}


def test_a_running_bill_by_hand():
    """RA-1: 5 x 450.55 = 2252.75; 1 x 5250 = 5250.00; 2 x 715.40 = 1430.80: 8933.55.
         +5% 446.68 (446.6775), +1% of 9380.23 = 93.80: 9474.03 -> 9474 (to the rupee).
    RA-2: 9 x 450.55 = 4054.95; 5250.00; 10 x 715.40 = 7154.00: 16458.95.
         +5% 822.95 (822.9475), +1% of 17281.90 = 172.82: 17454.72.
         X1: 2 x 85.25 = 170.50, +1% 1.71 (1.705): 172.21.
         17454.72 + 172.21 = 17626.93 -> 17627 (A). Since the bill before: 17627 - 9474 = 8153 (F).
    """
    result = run(billed())
    bill = result.running_bill
    assert bill is not None
    assert (bill.bill, bill.previous_bill, bill.date) == ("RA-2", "RA-1", "2026-11-15")
    by_code = {ln.code: ln for sec in (bill.agreement, bill.extra) for ln in sec.lines}
    one = by_code["1"]
    assert (one.to_date_qty, one.previous_qty, one.this_qty) == (D(9), D(5), D(4))
    # The amount since the bill before is the difference of the two, so the columns add up:
    # 4054.95 - 2252.75 = 1802.20.
    assert (one.to_date_amount, one.previous_amount, one.this_amount) == (
        D("4054.95"), D("2252.75"), D("1802.20"),
    )  # fmt: skip
    assert (by_code["2"].this_qty, by_code["2"].this_amount) == (D(0), D("0.00"))
    assert (by_code["X1"].previous_qty, by_code["X1"].this_amount) == (D(0), D("170.50"))
    a, b = bill.agreement, bill.extra
    assert (a.to_date.items_total, a.to_date.with_charges) == (D("16458.95"), D("17454.72"))
    assert a.to_date.charges == [D("822.95"), D("172.82")]
    assert (a.previous.items_total, a.previous.with_charges) == (D("8933.55"), D("9474.03"))
    assert (b.to_date.with_charges, b.previous.with_charges) == (D("172.21"), D("0.00"))
    assert (bill.value_to_date, bill.value_previous, bill.value_since) == (
        D(17627),
        D(9474),
        D(8153),
    )
    assert bill.status == Status.CALCULATED


def test_the_memorandum_of_payments_by_hand():
    """RA-1: work 9474 + secured advances 3000 = 12474; withheld 500: K = 11974 paid up to date.
    RA-2: work 17627 + advance payments 1000 + secured advances 1200 = 19827; withheld 500 before,
    500 released now: K = 19827. Now to be paid: 19827 - 11974 = 7853.

    Security deposit: 2.5% of 9474 = 236.85 -> 237 in RA-1; in RA-2 2.5% of 8153 = 203.83 -> 204,
    but the deposit stops at 2% of the agreement (20002): 400.04 -> 400, so 400 - 237 = 163.
    Income tax: 2% of the items alone since the bill before, 16458.95 + 170.50 - 8933.55 = 7695.90:
    153.92 -> 154. Creditable to this work: 350. By cheque: 7853 - 350 - 163 - 154 = 7186.
    """
    bill = run(billed()).running_bill
    memo = bill.memorandum
    assert (memo.advance_previous, memo.advance_since, memo.advance_to_date) == (
        D(0),
        D(1000),
        D(1000),
    )
    assert (memo.secured_to_date, memo.total) == (D(1200), D(19827))
    assert (memo.withheld_previous, memo.withheld_this, memo.withheld_to_date) == (
        D(500),
        D(-500),
        D(0),
    )
    assert memo.paid_before_from == "worked_out"
    assert (memo.up_to_date_payment, memo.paid_before, memo.payable) == (
        D(19827),
        D(11974),
        D(7853),
    )
    found = {r.name: r for r in memo.recoveries}
    sd, tax = found["Security deposit"], found["Income tax"]
    assert (sd.on, sd.before, sd.limit, sd.amount) == (D(8153), D(237), D(400), D(163))
    assert (tax.on, tax.limit, tax.amount) == (D("7695.90"), None, D(154))
    assert (memo.this_work, memo.other, memo.net) == (D(350), D(317), D(7186))
    assert memo.net_in_words == "Rupees Seven Thousand One Hundred Eighty-six only"
    # The form's own test of the figure: what was paid before, the recoveries and the cheque make K.
    assert memo.paid_before + memo.this_work + memo.other + memo.net == memo.up_to_date_payment
    so_far = [
        (b.bill, b.value_to_date, b.value_since, b.up_to_date_payment, b.net) for b in bill.bills
    ]
    # RA-1: 11974 - 237 - 179 (2% of 8933.55 = 178.67) = 11558.
    assert so_far == [
        ("RA-1", D(9474), D(9474), D(11974), D(11558)),
        ("RA-2", D(17627), D(8153), D(19827), D(7186)),
    ]


def test_the_first_bill_of_a_work():
    bill = run(billed(RA1)).running_bill
    assert (bill.previous_bill, bill.value_previous, bill.value_since) == (None, D(0), D(9474))
    memo = bill.memorandum
    assert (memo.paid_before, memo.payable, memo.net) == (D(0), D(11974), D(11558))
    assert {ln.code for ln in bill.agreement.lines} == {"1", "2", "Q1"}
    # X1 is not executed yet: left out of the statement, and counted.
    assert (bill.extra, bill.not_executed) == (None, 1)


def test_bills_before_the_first_one_recorded_are_never_taken_as_nothing():
    """A first recorded bill that does not say it is the work's first: what was paid before it is
    not known, and is not 0."""
    seventh = {**RA1, "bill": "RA-7", "first": False}
    result = run(billed(seventh))
    bill, issue = result.running_bill, codes(result)["BILL_PREVIOUS_UNKNOWN"]
    assert issue.severity == Severity.ERROR
    assert "RA-7" in issue.message and "as passed" in issue.message
    assert (bill.value_to_date, bill.value_previous, bill.value_since) == (D(9474), None, None)
    assert bill.agreement.lines[0].previous_qty is None
    assert (bill.memorandum.payable, bill.memorandum.net) == (None, None)
    assert bill.memorandum.net_in_words is None
    assert bill.status == Status.MISSING_INFO
    # The next bill knows the quantities of RA-7, so its own work is known; what was paid is not.
    after = run(billed(seventh, {**RA2, "bill": "RA-8"})).running_bill
    assert (after.value_since, after.memorandum.paid_before, after.memorandum.net) == (
        D(8153), None, None,
    )  # fmt: skip


def test_bills_recorded_for_the_comparison_alone_are_no_error():
    """Work done up to a bill, entered to compare it with the agreement: nothing of a payment is
    entered, so what the payment lacks is said, and is no error."""
    only = {"bill": "RA-6", "quantities": RA2["quantities"]}
    result = run(billed(only, recoveries=[]))
    assert codes(result)["BILL_PREVIOUS_UNKNOWN"].severity == Severity.INFO
    assert "BILL_NO_RECOVERIES" not in codes(result)
    bill = result.running_bill
    assert (bill.value_to_date, bill.value_since, bill.memorandum.net) == (D(17627), None, None)


def test_a_bill_as_passed_carries_what_was_really_paid():
    """RA-7 as the department passed it: 11900 paid up to date, 500 withheld, 230 of the deposit
    recovered in all. RA-8: 19827 - 11900 = 7927 to be paid; deposit 400 - 230 = 170 (2.5% of 8153
    is 204); 7927 - 350 - 170 - 154 = 7253."""
    passed = {
        "paid_to_date": "11900",
        "withheld_to_date": "500",
        "recovered_to_date": {"Security deposit": "230"},
    }
    seventh = {**RA1, "bill": "RA-7", "first": False, "as_passed": passed}
    result = run(billed(seventh, {**RA2, "bill": "RA-8"}))
    memo = result.running_bill.memorandum
    assert (memo.paid_before, memo.payable, memo.other, memo.net) == (
        D(11900), D(7927), D(324), D(7253),
    )  # fmt: skip
    assert "BILL_PREVIOUS_UNKNOWN" not in codes(result)

    # A deposit with a limit, and no word of what was recovered of it before: not known.
    del passed["recovered_to_date"]
    result = run(billed(seventh, {**RA2, "bill": "RA-8"}))
    memo = result.running_bill.memorandum
    sd = next(r for r in memo.recoveries if r.name == "Security deposit")
    assert (sd.before, sd.amount, memo.other, memo.net) == (None, None, None, None)
    assert codes(result)["RECOVERY_BEFORE_UNKNOWN"].severity == Severity.ERROR
    assert "Security deposit" in codes(result)["RECOVERY_BEFORE_UNKNOWN"].message


def test_a_bill_passed_for_another_sum_than_worked_out_is_said():
    passed = {"paid_to_date": "11900", "withheld_to_date": "500"}
    result = run(billed({**RA1, "as_passed": passed}, RA2, recoveries=[TAX]))
    issue = codes(result)["BILL_PASSED_DIFFERS"]
    assert issue.severity == Severity.WARNING
    assert "11974" in issue.message and "11900" in issue.message
    assert result.running_bill.memorandum.paid_before == D(11900)


def test_a_limit_needs_the_agreements_amount():
    """The deposit stops at 2% of the agreement; an agreement item without its quantity leaves the
    agreement's amount, and so the limit, unknown."""
    est = billed()
    est.agreement[1].qty = None
    result = run(est)
    sd = next(r for r in result.running_bill.memorandum.recoveries if r.name == "Security deposit")
    assert (sd.limit, sd.amount) == (None, None)
    assert codes(result)["RECOVERY_LIMIT_UNKNOWN"].severity == Severity.ERROR
    assert result.running_bill.memorandum.net is None


def test_a_deposit_already_recovered_in_full_takes_nothing_more():
    passed = {"paid_to_date": "11974", "withheld_to_date": "0",
              "recovered_to_date": {"Security deposit": "450"}}  # fmt: skip
    memo = run(billed({**RA1, "as_passed": passed}, RA2)).running_bill.memorandum
    # 400 - 450 is below 0: nothing is recovered, and nothing given back unasked.
    assert next(r.amount for r in memo.recoveries if r.name == "Security deposit") == D(0)


def test_a_bill_without_recoveries_says_so():
    result = run(billed(RA1, recoveries=[]))
    assert codes(result)["BILL_NO_RECOVERIES"].severity == Severity.WARNING
    assert "BILL_NO_RECOVERIES" not in codes(run(billed(RA1)))


def test_adjustments_are_not_part_of_a_running_bill_and_that_is_said():
    adjustment = {"description": "Price adjustment", "amount": "900", "applies_to": "executed"}
    result = run(billed(adjustments=[adjustment]))
    assert result.running_bill.value_to_date == D(17627)
    issue = codes(result)["BILL_LEAVES_OUT_ADJUSTMENTS"]
    assert issue.severity == Severity.WARNING and "900" in issue.message


def test_a_missing_rate_leaves_the_bill_incomplete():
    est = billed()
    est.agreement[2].rate = None  # item 2 (the list begins with a heading)
    result = run(est)
    bill = result.running_bill
    two = next(ln for ln in bill.agreement.lines if ln.code == "2")
    assert (two.to_date_amount, two.this_amount, two.status) == (None, None, Status.MISSING_INFO)
    # The items known are added up, and the total says it is not complete.
    assert bill.agreement.to_date.items_total == D("11208.95")  # 4054.95 + 7154.00
    assert bill.agreement.to_date.status == Status.MISSING_INFO
    assert bill.status == Status.MISSING_INFO


def test_more_billed_than_measured_needs_review():
    # Item 1 is measured 11: 12 billed.
    ra2 = {**RA2, "quantities": {**RA2["quantities"], "1": "12"}}
    bill = run(billed(RA1, ra2)).running_bill
    one = next(ln for ln in bill.agreement.lines if ln.code == "1")
    assert one.status == Status.NEEDS_REVIEW and "measured 11" in one.remark
    assert bill.status == Status.NEEDS_REVIEW


def test_no_bill_no_statement():
    assert run(priced()).running_bill is None
    assert run(billed(progress=[], recoveries=[SD])).running_bill is None


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"recoveries": [{**SD, "percent": "0"}]}, "greater than 0"),
        ({"recoveries": [{**SD, "citation": ""}]}, "at least 1"),
        ({"recoveries": [SD, {**SD, "name": "security  DEPOSIT"}]}, "given twice"),
        ({"progress": [RA1, {**RA2, "first": True}]}, "only the first bill of the list"),
        ({"progress": [{**RA1, "advance_payments": "-1"}]}, "greater than or equal to 0"),
        (
            {"progress": [{**RA1, "recoveries": [{**RA2["recoveries"][1], "name": "Income tax"}]}]},
            "Income tax",
        ),
        (
            {"progress": [{**RA1, "as_passed": {"paid_to_date": "1", "withheld_to_date": "0",
                                                "recovered_to_date": {"Cess": "1"}}}]},
            "Cess",
        ),
    ],
)  # fmt: skip
def test_what_a_bill_cannot_say(change, said):
    with pytest.raises(ValidationError, match=said):
        billed(**change)


@pytest.mark.parametrize(
    ("amount", "words"),
    [
        ("0", "Rupees Zero only"),
        ("7", "Rupees Seven only"),
        ("40", "Rupees Forty only"),
        ("119", "Rupees One Hundred Nineteen only"),
        ("100000", "Rupees One Lakh only"),
        ("12345678", "Rupees One Crore Twenty-three Lakh Forty-five Thousand Six Hundred "
                     "Seventy-eight only"),
        ("1230000000", "Rupees One Hundred Twenty-three Crore only"),
        ("250.50", "Rupees Two Hundred Fifty and Paise Fifty only"),
        ("-90", "Minus Rupees Ninety only"),
    ],
)  # fmt: skip
def test_sums_in_words_as_a_bill_writes_them(amount, words):
    assert rupees_in_words(D(amount)) == words


# -- deviation limits ------------------------------------------------------------------------------


FOUNDATION = {"name": "Foundation", "percent": "100", "items": ["2"], "citation": "Schedule F"}
BUILDING = {"name": "Building work", "percent": "20", "citation": "Synthetic, clause 12.2"}


def test_quantities_beyond_the_deviation_limits_by_hand():
    """Measured: 1 is 11 of 12 agreed; 2 is 1.5 of 1.2; Q1 is 12.5 of 10.
    Building work, 20%: Q1's limit is 10 x 1.2 = 12, so 0.5 is beyond it: 0.5 x 715.40 = 357.70.
    Foundation, 100%: 2's limit is 2.4: 1.5 is within it (at 20%, 1.44, it would not be)."""
    result = run(billed(deviation_limits=[BUILDING, FOUNDATION]))
    (only,) = result.deviation.beyond_limits
    assert (only.code, only.limit, only.percent) == ("Q1", "Building work", D(20))
    assert (only.agreement_qty, only.limit_qty, only.revised_qty) == (D(10), D("12.0"), D("12.500"))
    assert (only.beyond_qty, only.beyond_amount) == (D("0.500"), D("357.70"))
    issue = codes(result)["DEVIATION_LIMIT_EXCEEDED"]
    assert issue.severity == Severity.WARNING and issue.entities == ["Q1"]
    assert "Synthetic, clause 12.2" in issue.message

    result = run(billed(deviation_limits=[BUILDING]))
    assert [b.code for b in result.deviation.beyond_limits] == ["2", "Q1"]
    # 1.5 - 1.44 = 0.06; x 5250 = 315.00.
    assert result.deviation.beyond_limits[0].beyond_amount == D("315.00")


def test_deviation_limits_alone_make_the_comparison():
    est = billed(progress=[], recoveries=[], deviation_limits=[BUILDING])
    assert est.has_deviation
    assert [b.code for b in run(est).deviation.beyond_limits] == ["2", "Q1"]


def test_items_without_a_limit_are_not_said_to_be_within_one():
    result = run(billed(deviation_limits=[FOUNDATION]))
    assert result.deviation.beyond_limits == []
    issue = codes(result)["DEVIATION_LIMIT_NOT_GIVEN"]
    assert issue.severity == Severity.INFO and issue.entities == ["1", "Q1"]


@pytest.mark.parametrize(
    ("limits", "said"),
    [
        ([BUILDING, {**BUILDING, "name": "Other"}], "both for every other item"),
        ([FOUNDATION, {**FOUNDATION, "name": "Plinth"}], "2 is named by two"),
        ([{**FOUNDATION, "items": ["99"]}], "99"),
        ([{**BUILDING, "percent": "-1"}], "greater than or equal to 0"),
    ],
)
def test_deviation_limits_that_contradict_each_other(limits, said):
    with pytest.raises(ValidationError, match=said):
        billed(deviation_limits=limits)


def test_the_sample_estimates_second_bill_by_hand():
    """Value to date 611890, 245146 of it in RA-1. Deposit 2.5% of 366744 = 9168.60 -> 9169 (its
    limit, 2.5% of 2640434, is far off); income tax 2% = 7334.88 -> 7335; material issued 12000.
    K: 611890 + 40000 secured, the 5000 withheld in RA-1 released = 651890; RA-1's was 245146 +
    90000 - 5000 = 330146. To be paid 651890 - 330146 - 12000 - 9169 - 7335 = 293240."""
    est, _, blocks = load_estimate(ROOT / "examples" / "sample_estimate_priced.yaml")
    bill = run_estimate(est, blocks).running_bill
    assert (bill.value_to_date, bill.value_previous) == (D(611890), D(245146))
    memo = bill.memorandum
    assert [r.amount for r in memo.recoveries] == [D(9169), D(7335), D(-5000), D(12000)]
    assert (memo.up_to_date_payment, memo.paid_before) == (D(651890), D(330146))
    assert (memo.net, bill.status) == (D(293240), Status.CALCULATED)


# -- the workbook ----------------------------------------------------------------------------------


def book(result, path):
    """The workbook's values and formulas, every formula of the sheets a bill touches worked out
    again as Excel does and compared with the value written beside it."""
    out = write_estimate_workbook(result, path, generated_at=GENERATED_AT)
    values = openpyxl.load_workbook(out, data_only=True)
    formulas = openpyxl.load_workbook(out)
    wrong = []
    for name in ("Summary", "Revised Abstract", "Comparative Statement", "RA Bill"):
        for row in formulas[name].iter_rows():
            for cell in row:
                if not isinstance(cell.value, str) or not cell.value.startswith("="):
                    continue
                cached = values[name][cell.coordinate].value
                got = excel_eval(cell.value, values[name], cell.row, wb=values)
                if abs(got - float(cached)) > 1e-6:
                    wrong.append((name, cell.coordinate, cell.value, cached, got))
    assert not wrong, wrong[:5]
    return values, formulas


def at(ws, text: str, col: str = "C") -> int:
    """The row whose cell in ``col`` starts with ``text``."""
    return next(c.row for c in ws[col] if isinstance(c.value, str) and c.value.startswith(text))


def test_the_bills_sheet_recalculates_to_the_same_figures(tmp_path):
    values, formulas = book(run(billed()), tmp_path / "bill.xlsx")
    names = values.sheetnames
    assert (
        names.index("Revised Abstract") + 1 == names.index("RA Bill") == names.index("Abstract") - 1
    )
    ws, wf = values["RA Bill"], formulas["RA Bill"]
    assert "Running Account Bill RA-2 dated 2026-11-15" in " ".join(
        str(c.value) for row in ws["A1:A6"] for c in row
    )
    one = at(ws, "1", "B")
    assert [ws.cell(one, c).value for c in range(5, 12)] == [
        450.55,
        9,
        5,
        4,
        4054.95,
        2252.75,
        1802.2,
    ]
    assert wf[f"F{one}"].value.startswith("='Revised Abstract'!$")  # typed in one place only
    a, f = at(ws, "Total value of work done to date (A)"), at(ws, "Net value of work since")
    assert (ws[f"I{a}"].value, ws[f"J{a}"].value, ws[f"I{f}"].value) == (17627, 9474, 8153)
    sd = at(ws, "Security deposit")
    assert "MIN(" in wf[f"I{sd}"].value and "'Revised Abstract'!$" in wf[f"H{sd}"].value
    assert [ws[f"{c}{sd}"].value for c in "BEFGHI"] == ["8 (b)", 2.5, 8153, 237, 400, 163]
    # The memorandum, in the form's numbering (see the test of the engine for the arithmetic).
    memo = {
        ws[f"B{r}"].value: ws[f"I{r}"].value
        for r in range(at(ws, "Memorandum of payments") + 1, at(ws, "(8c) in words"))
    }
    assert memo == {
        "1": 17627, "2": 1000, "3": 1200, "4": 19827, "5 (a)": 500, "5 (b)": -500, "6": 19827,
        "7": 11974, "8": 7853, "8 (a)": 350, "8 (b)": 317, "8 (c)": 7186,
    }  # fmt: skip
    summary = values["Summary"]
    assert summary[f"B{at(summary, 'RA-2: now to be paid', 'A')}"].value == 7186


def test_what_is_not_known_is_said_on_the_sheet(tmp_path):
    values, _ = book(run(billed({**RA1, "first": False})), tmp_path / "unknown.xlsx")
    ws = values["RA Bill"]
    one = at(ws, "1", "B")
    assert (ws[f"F{one}"].value, ws[f"G{one}"].value, ws[f"H{one}"].value) == (
        5,
        "not known",
        "not known",
    )
    net = at(ws, "By cheque")
    assert (ws[f"I{net}"].value, ws[f"M{at(ws, 'Total payments already made')}"].value) == (
        "not known", "Not entered: see the Review sheet",
    )  # fmt: skip


@pytest.mark.parametrize(
    "bills",
    [
        (RA1,),
        ({**RA1, "quantities": {}},),
        ({**RA1, "quantities": {"X1": "1"}, "secured_advances": None, "recoveries": []},),
    ],
)
def test_bills_of_every_shape_make_a_workbook(tmp_path, bills):
    book(run(billed(*bills)), tmp_path / "bill.xlsx")
    book(run(billed(*bills, charges={})), tmp_path / "bare.xlsx")


def test_a_missing_rate_makes_no_formula_that_fails(tmp_path):
    est = billed()
    for entry in (est.agreement[1], est.agreement[2], est.agreement[4]):
        entry.rate = None
    values, _ = book(run(est), tmp_path / "missing.xlsx")
    assert values["RA Bill"][f"E{at(values['RA Bill'], '1', 'B')}"].value == "not given"


def test_quantities_beyond_the_limit_on_the_comparative_statement(tmp_path):
    result = run(billed(deviation_limits=[BUILDING, FOUNDATION]))
    values, _ = book(result, tmp_path / "limits.xlsx")
    ws = values["Comparative Statement"]
    row = at(ws, "Quantities beyond the deviation limit") + 2
    assert [ws.cell(row, c).value for c in (2, *range(5, 11))] == [
        "Q1",
        20,
        10,
        12,
        12.5,
        0.5,
        357.7,
    ]
    assert "Synthetic, clause 12.2" in ws.cell(row, 22).value
    plain, _ = book(run(billed()), tmp_path / "plain.xlsx")
    with pytest.raises(StopIteration):
        at(plain["Comparative Statement"], "Quantities beyond")
