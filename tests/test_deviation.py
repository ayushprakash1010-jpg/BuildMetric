"""Tests for M7d: Original T.S., RA bill progress, Section C adjustments, Comparative &
Deviation engine, Revised Abstract & Comparative Statement Excel formulas and CLI."""

from __future__ import annotations

import datetime as dt
import io
import json
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest
import yaml
from pydantic import ValidationError

from buildmetric.boq import read_boq
from buildmetric.cli import main as cli_main
from buildmetric.excel import write_estimate_workbook
from buildmetric.model.enums import Severity
from buildmetric.model.estimate import Estimate
from tests.test_amounts import GENERATED_AT, _row, priced, run
from tests.workbook_check import excel_eval

D0 = D(0)


def _deviated_estimate(**overrides) -> Estimate:
    data = priced().model_dump(mode="json", exclude_none=True)
    data["original"] = [
        {"code": "1", "qty": "10", "rate": "420", "remark": "TS earth/floor"},
        {"code": "2", "qty": "1.0", "rate": "5000"},
        {"code": "Q1", "qty": "10", "rate": "700"},
    ]
    data["progress"] = [
        {
            "bill": "RA-1",
            "date": "2026-10-01",
            "entered_by": "Site Eng",
            "quantities": {"1": "5", "2": "1.0", "Q1": "2.0"},
        },
        {
            "bill": "RA-2",
            "date": "2026-11-15",
            "entered_by": "Billing Eng",
            # Item 1 (measured 11): over-executed to 15 -> negative to_be_done = -4!
            # Items 2 and Q1 omitted -> count as 0 executed in this bill (flags decrease).
            # Extra item X1 (measured 4): 2 executed -> 2 to be done.
            "quantities": {"1": "15", "X1": "2"},
        },
    ]
    data["adjustments"] = [
        {
            "description": "Rebate on total bill",
            "amount": "-500.00",
            "applies_to": "both",
            "citation": "Letter 12",
        },
        {
            "description": "Revised contingency allowance",
            "amount": "250.00",
            "applies_to": "revised",
            "citation": "Sanction note",
        },
    ]
    data.update(overrides)
    return Estimate.model_validate(data)


def test_deviate_estimate_hand_calculated_totals_charges_adjustments_and_pcts():
    """Verify every figure by hand against Decimal arithmetic:
    Original T.S.: 10*420 + 1*5000 + 10*700 = 16200; +5% total +1% running = 17180.10 -> 17180.
    Agreement: 12*450.55 + 1.2*5250 + 10*715.4 = 18860.60; +943.03 +198.04 = 20001.67 -> 20002.
    Revised A: 11*450.55 + 1.5*5250 + 12.5*715.4 = 21773.55; +1088.68 +228.62 = 23090.85.
    Saving A: item 1 (12-11)*450.55=450.55; +22.53 +4.73 = 477.81 -> 478.
    Excess A: 0.3*5250 + 2.5*715.4 = 3363.50; +168.18 +35.32 = 3567.00 -> 3567.
    Done A: 15*450.55 = 6758.25; +337.91 +70.96 = 7167.12.
    ToBeDone A: -4*450.55 + 7875 + 8942.50 = 15015.30; +750.77 +157.66 = 15923.73.
    Extra B (+1%): Done 170.50 -> 172.21; TBD 172.21; Rev 341 -> 344.41.
    Adjustments C: executed = -500.00; revised = -250.00 (tbd diff = +250.00).
    Grand totals (0 decimals):
      done_total = round(7167.12 + 172.21 - 500, 0) = 6839
      to_be_done_total = round(15923.73 + 172.21 + 250, 0) = 16346
      revised_total = round(23090.85 + 344.41 - 250, 0) = 23185
    Comparative %:
      executed_vs_original = 6839 - 17180 = -10341 (-60.19%)
      revised_vs_original = 23185 - 17180 = 6005 (34.95%)
      revised_vs_agreement = 23185 - 20002 = 3183 (15.91%)
    """
    est = _deviated_estimate()
    assert est.has_deviation
    result = run(est)
    dev = result.deviation
    assert dev is not None
    assert dev.latest_bill == "RA-2"
    assert dev.latest_bill_date == "2026-11-15"
    assert dev.entered_by == "Billing Eng"

    a = dev.agreement
    assert a is not None
    by_code = {ln.code: ln for ln in a.lines}
    l1, l2, lq = by_code["1"], by_code["2"], by_code["Q1"]
    assert (l1.done_qty, l1.to_be_done_qty, l1.exceeds_revised) == (D("15"), D("-4.000"), True)
    # Saving and excess are both against Agreement qty (1: saving 1; 2: excess 0.3; Q1: excess 2.5).
    assert (l1.saving_qty, l1.excess_qty) == (D("1.000"), D0)
    assert (l2.saving_qty, l2.excess_qty) == (D0, D("0.300"))
    assert (lq.saving_qty, lq.excess_qty) == (D0, D("2.500"))
    # Omitted item 2 in RA-2 counts as 0 executed in that latest bill.
    assert (l2.done_qty, l2.done_amount, l2.to_be_done_qty) == (D0, D("0.00"), D("1.500"))

    assert (a.original.items_total, a.original.with_charges) == (D("16200.00"), D("17180.10"))
    assert (a.agreement.items_total, a.agreement.with_charges) == (D("18860.60"), D("20001.67"))
    assert (a.done.items_total, a.done.with_charges) == (D("6758.25"), D("7167.12"))
    assert (a.to_be_done.items_total, a.to_be_done.with_charges) == (D("15015.30"), D("15923.73"))
    assert (a.saving.items_total, a.saving.with_charges) == (D("450.55"), D("477.81"))
    assert (a.excess.items_total, a.excess.with_charges) == (D("3363.50"), D("3567.00"))
    assert (a.revised.items_total, a.revised.with_charges) == (D("21773.55"), D("23090.85"))

    assert (dev.original_total, dev.agreement_total) == (D("17180"), D("20002"))
    assert (dev.done_total, dev.to_be_done_total) == (D("6839"), D("16346"))
    assert (dev.saving_total, dev.excess_total, dev.revised_total) == (
        D("478"),
        D("3567"),
        D("23185"),
    )
    assert (dev.executed_vs_original, dev.executed_vs_original_pct) == (D("-10341"), D("-60.19"))
    assert (dev.revised_vs_original, dev.revised_vs_original_pct) == (D("6005"), D("34.95"))
    assert (dev.revised_vs_agreement, dev.revised_vs_agreement_pct) == (D("3183"), D("15.91"))

    codes = {i.code: i.severity for i in result.issues}
    assert codes["WORK_DONE_EXCEEDS_REVISED"] == Severity.WARNING
    assert codes["PROGRESS_CUMULATIVE_DECREASED"] == Severity.WARNING
    assert "ORIGINAL_MISSING" not in codes


def test_deviation_checks_unknown_codes_missing_original_and_schema_validation():
    est = _deviated_estimate(
        original=[{"code": "UNKNOWN_TS", "qty": "1", "rate": "10"}],
        progress=[
            {"bill": "RA-1", "quantities": {"1": "5", "BAD_PROGRESS": "2"}},
        ],
        adjustments=[],
    )
    result = run(est)
    by_code = {i.code: i for i in result.issues}
    assert by_code["ORIGINAL_UNKNOWN_ITEM"].severity == Severity.WARNING
    assert by_code["ORIGINAL_MISSING"].severity == Severity.INFO
    assert by_code["PROGRESS_UNKNOWN_ITEM"].severity == Severity.ERROR

    # Schema refuses negative progress quantity or duplicate OriginalItem codes.
    with pytest.raises(ValidationError, match="progress quantities must be 0 or more"):
        _deviated_estimate(progress=[{"bill": "RA-1", "quantities": {"1": "-1"}}])
    with pytest.raises(ValidationError, match=r"original: BOQ item\(s\) 1 are given twice"):
        _deviated_estimate(original=[{"code": "1", "qty": "1"}, {"code": "1", "qty": "2"}])
    # Without original/progress/adjustments, deviation stays None.
    plain_est = priced()
    assert not plain_est.has_deviation
    assert run(plain_est).deviation is None

    # With progress/adjustments only (no Original T.S.), original_total stays None cleanly.
    no_ts = _deviated_estimate(original=[])
    no_ts_res = run(no_ts)
    assert no_ts_res.deviation is not None
    assert no_ts_res.deviation.original_total is None
    assert no_ts_res.deviation.agreement.original is None
    assert no_ts_res.deviation.executed_vs_original is None
    assert any(i.code == "ORIGINAL_MISSING" for i in no_ts_res.issues)


def test_revised_abstract_and_comparative_statement_formulas_recalculate(tmp_path):
    """Writes Revised Abstract and Comparative Statement, recalculates every formula cell via
    excel_eval, verifies numeric MAX(..,0) for saving/excess and negative balance kept."""
    result = run(_deviated_estimate())
    out = write_estimate_workbook(result, tmp_path / "deviated.xlsx", generated_at=GENERATED_AT)
    wb = openpyxl.load_workbook(out, data_only=True)
    wf = openpyxl.load_workbook(out, data_only=False)

    assert "Comparative Statement" in wb.sheetnames
    assert "Revised Abstract" in wb.sheetnames
    assert wb.sheetnames.index("Summary") < wb.sheetnames.index("Comparative Statement")
    assert wb.sheetnames.index("Comparative Statement") < wb.sheetnames.index("Revised Abstract")

    mismatches = []
    max_formulas = 0
    for sheet_name in ("Summary", "Revised Abstract", "Comparative Statement"):
        ws_val, ws_fml = wb[sheet_name], wf[sheet_name]
        for r in range(1, ws_fml.max_row + 1):
            for c in range(1, ws_fml.max_column + 1):
                formula = ws_fml.cell(r, c).value
                if not isinstance(formula, str) or not formula.startswith("="):
                    continue
                if "MAX(" in formula:
                    max_formulas += 1
                got = excel_eval(formula, ws_val, r, wb=wb)
                cached = ws_val.cell(r, c).value
                if abs(got - float(cached)) > 1e-6:
                    mismatches.append((sheet_name, f"R{r}C{c}", formula, cached, got))
    assert not mismatches, f"Formula mismatches: {mismatches[:5]}"
    assert max_formulas >= 6  # saving + excess on 3 agreement items

    comp = wb["Comparative Statement"]
    r1 = _row(comp, 2, "1")
    r2 = _row(comp, 2, "2")
    # Numeric 0 (never "0" text) and negative to_be_done preserved.
    assert comp[f"O{r1}"].value == pytest.approx(1.0)
    assert comp[f"Q{r1}"].value == 0 and isinstance(comp[f"Q{r1}"].value, (int, float))
    assert comp[f"M{r1}"].value == pytest.approx(-4.0)
    assert comp[f"O{r2}"].value == 0 and isinstance(comp[f"O{r2}"].value, (int, float))
    assert comp[f"Q{r2}"].value == pytest.approx(0.3)

    # Without deviation inputs, Revised Abstract & Comparative Statement are omitted.
    plain_out = write_estimate_workbook(run(priced()), tmp_path / "plain.xlsx")
    plain_wb = openpyxl.load_workbook(plain_out, read_only=True)
    assert "Comparative Statement" not in plain_wb.sheetnames
    assert "Revised Abstract" not in plain_wb.sheetnames


def test_cli_estimate_prints_deviation_and_writes_json(tmp_path, capsys):
    sample = Path("examples/sample_estimate_priced.yaml")
    raw = yaml.safe_load(sample.read_text(encoding="utf-8"))
    first_code = next(r["code"] for r in raw["agreement"] if "code" in r)
    raw["original"] = [
        {"code": r["code"], "qty": "10", "rate": r["rate"]} for r in raw["agreement"] if "code" in r
    ][:2]
    raw["progress"] = [
        {"bill": "RA-1", "date": str(dt.date(2026, 11, 1)), "quantities": {first_code: "2"}}
    ]
    for b in raw["blocks"]:
        b["model"] = str((sample.parent / b["model"]).resolve())
    src_copy = tmp_path / "est_dev.yaml"
    src_copy.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")

    xlsx = tmp_path / "cli_dev.xlsx"
    js = tmp_path / "cli_dev.json"
    code = cli_main(["estimate", str(src_copy), "-o", str(xlsx), "--json", str(js)])
    assert code in (0, 2)
    out = capsys.readouterr().out
    assert "Deviation & Progress (latest bill: RA-1" in out
    assert "Revised estimate total" in out
    assert xlsx.exists()
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["deviation"]["latest_bill"] == "RA-1"
    wb = openpyxl.load_workbook(xlsx, read_only=True)
    assert "Comparative Statement" in wb.sheetnames
    assert "Revised Abstract" in wb.sheetnames


def test_boq_original_mode_prefers_original_ts_columns():
    rows = read_boq(
        _boq_bytes(
            [
                [
                    "Item No.",
                    "Description",
                    "Unit",
                    "As per Origonal T.S. Qty",
                    "Orig T.S. Rate",
                    "Agreement Qty",
                    "Agreement Rate",
                    "Work Done Qty",
                ],
                ["1", "Earthwork excavation", "Cum", 25, 480, 30, 500, 12],
            ]
        ),
        "comp.xlsx",
        mode="original",
    ).rows
    assert (rows[0].code, rows[0].qty, rows[0].rate) == ("1", D("25"), D("480"))


def _boq_bytes(table_rows):
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Comp"
    for r in table_rows:
        ws.append(r)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()
