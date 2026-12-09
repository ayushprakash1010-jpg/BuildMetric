"""Tests for M7e: Materials consumption statement (Decimal engine, cited checks, per-block
and combined Excel formulas, and CLI output)."""

from __future__ import annotations

import json
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest
import yaml
from pydantic import ValidationError

from buildmetric.cli import main as cli_main
from buildmetric.excel import write_estimate_workbook
from buildmetric.model.enums import Severity, Status
from buildmetric.model.estimate import Estimate
from buildmetric.takeoff import run_estimate
from tests.helpers import item, make_model, rules
from tests.test_amounts import BLOCK_A, GENERATED_AT, run
from tests.workbook_check import excel_eval

MATERIALS = [
    {
        "id": "bricks",
        "name": "Bricks",
        "unit": "Nos",
        "display_unit": "Thousand",
        "divisor": "1000",
        "decimals": 0,
        "display_decimals": 3,
        "citation": "CPWD DAR 2021",
    },
    {
        "id": "sand",
        "name": "Coarse Sand",
        "unit": "Cum",
        "decimals": 3,
        "citation": "CPWD DAR 2021",
    },
]

CONSUMPTION_RULES = [
    {
        "code": "1",
        "unit": "Sqm",
        "coefficients": {"bricks": "52", "sand": "0.034"},
        "citation": "CPWD DAR half-brick",
    },
    {
        "code": "2",
        "unit": "Cum",
        "coefficients": {"sand": "0.48"},
        "citation": "CPWD DAR PCC",
    },
]


def _consumption_estimate(**overrides) -> Estimate:
    data = {
        "info": {"name_of_work": "Synthetic materials campus"},
        "blocks": [
            {"id": "A", "name": "Block A", "model": "A.yaml"},
            {"id": "B", "name": "Block B", "model": "B.yaml"},
        ],
        "materials": MATERIALS,
        "consumption": CONSUMPTION_RULES,
    }
    data.update(overrides)
    return Estimate.model_validate(data)


def test_materials_consumption_hand_calculated_combined_and_per_block():
    """Verify hand-calculated Decimal totals on an unpriced two-block estimate:
    Block A: item 1 = 6.000 Sqm, item 2 = 1.500 Cum.
    Block B: item 1 = 5.000 Sqm.
    Combined: item 1 = 11.000 Sqm, item 2 = 1.500 Cum.
    Bricks (0 dec, display Thousand / 1000 to 3 dec):
      Combined: item 1: 11 * 52 = 572 Nos -> 572 / 1000 = 0.572 Thousand.
      Block A: 6 * 52 = 312 Nos (0.312 Thousand).
      Block B: 5 * 52 = 260 Nos (0.260 Thousand).
    Sand (3 dec):
      Combined: item 1: round(11 * 0.034, 3) = 0.374; item 2: round(1.5 * 0.48, 3) = 0.720 -> 1.094.
      Block A: item 1: 0.204; item 2: 0.720 -> 0.924.
      Block B: item 1: 0.170.
    """
    est = _consumption_estimate()
    assert est.has_consumption
    result = run(est)
    cons = result.consumption
    assert cons is not None
    assert cons.status == Status.CALCULATED

    by_mat = {m.material_id: m for m in cons.materials}
    assert (by_mat["bricks"].total, by_mat["bricks"].display_total) == (D("572"), D("0.572"))
    assert by_mat["sand"].total == D("1.094")

    by_line = {ln.code: ln for ln in cons.lines}
    assert by_line["1"].values["bricks"].qty == D("572")
    assert by_line["1"].values["sand"].qty == D("0.374")
    assert by_line["2"].values["sand"].qty == D("0.720")

    blk_a, blk_b = cons.blocks
    a_totals = {m.material_id: m for m in blk_a.totals}
    b_totals = {m.material_id: m for m in blk_b.totals}
    assert (a_totals["bricks"].total, a_totals["bricks"].display_total) == (D("312"), D("0.312"))
    assert a_totals["sand"].total == D("0.924")
    assert (b_totals["bricks"].total, b_totals["bricks"].display_total) == (D("260"), D("0.260"))
    assert b_totals["sand"].total == D("0.170")


def test_consumption_checks_uncited_unit_mismatch_mixed_blocks_and_validation():
    # Uncited material and rule + review note -> NEEDS_REVIEW + warnings.
    est = _consumption_estimate(
        materials=[{"id": "bricks", "name": "Bricks", "unit": "Nos"}],
        consumption=[
            {
                "code": "1",
                "unit": "Sqm",
                "coefficients": {"bricks": "52"},
                "review_note": "Verify brick size",
            },
            {"code": "MISSING_CODE", "coefficients": {"bricks": "10"}, "citation": "Ref"},
        ],
    )
    res = run(est)
    by_code = {i.code: i for i in res.issues}
    assert by_code["CONSUMPTION_UNVERIFIED_SOURCE"].severity == Severity.WARNING
    assert by_code["CONSUMPTION_REVIEW_NOTE"].severity == Severity.WARNING
    assert by_code["CONSUMPTION_UNKNOWN_ITEM"].severity == Severity.WARNING
    assert res.consumption.status == Status.MISSING_INFO
    assert res.consumption.lines[0].status == Status.NEEDS_REVIEW

    # Unit mismatch between coefficient expectation and block unit -> ERROR, qty suppressed.
    bad_unit = _consumption_estimate(
        consumption=[
            {"code": "1", "unit": "Cum", "coefficients": {"bricks": "52"}, "citation": "Ref"}
        ]
    )
    res_bad = run(bad_unit)
    assert any(
        i.code == "CONSUMPTION_UNIT_MISMATCH" and i.severity == Severity.ERROR
        for i in res_bad.issues
    )
    assert res_bad.consumption.lines[0].values["bricks"].qty is None

    # Mixed units -> CONSUMPTION_ITEM_UNITS_DIFFER (combined withheld, blocks still computed).
    mixed_b = make_model(
        items=[
            item(
                "1",
                "manual",
                "Cum",
                extra_lines=[
                    {
                        "description": "L",
                        "level": "GF",
                        "nos": "1",
                        "length_mm": 1000,
                        "breadth_mm": 1000,
                        "height_mm": 1000,
                    }
                ],
            )
        ]
    )
    res_mix = run(_consumption_estimate(), models=(BLOCK_A, mixed_b))
    assert any(i.code == "CONSUMPTION_ITEM_UNITS_DIFFER" for i in res_mix.issues)
    assert res_mix.consumption.lines[0].quantity is None
    assert res_mix.consumption.blocks[0].totals[0].total == D("312")

    # Strict schema validation.
    with pytest.raises(ValidationError, match="unknown material id"):
        _consumption_estimate(consumption=[{"code": "1", "coefficients": {"cement": "1"}}])
    with pytest.raises(ValidationError, match="must be 0 or more"):
        _consumption_estimate(consumption=[{"code": "1", "coefficients": {"bricks": "-5"}}])
    with pytest.raises(ValidationError, match="same ignoring case"):
        _consumption_estimate(
            materials=[
                {"id": "Sand", "name": "Sand", "unit": "Cum"},
                {"id": "sand", "name": "Sand 2", "unit": "Cum"},
            ]
        )
    with pytest.raises(ValidationError, match="both display_unit and divisor"):
        _consumption_estimate(
            materials=[{"id": "bricks", "name": "Bricks", "unit": "Nos", "display_unit": "K"}]
        )
    # Without materials or consumption, consumption stays None.
    assert (
        run_estimate(
            Estimate.model_validate(
                {
                    "info": {"name_of_work": "Plain"},
                    "blocks": [{"id": "A", "name": "A", "model": "A.yaml"}],
                }
            ),
            {"A": (BLOCK_A, rules(), None)},
        ).consumption
        is None
    )


def test_materials_consumption_excel_sheet_and_formulas_recalculate(tmp_path):
    result = run(_consumption_estimate())
    out = write_estimate_workbook(result, tmp_path / "cons.xlsx", generated_at=GENERATED_AT)
    wb = openpyxl.load_workbook(out, data_only=True)
    wf = openpyxl.load_workbook(out, data_only=False)

    assert "Materials Consumption" in wb.sheetnames
    mismatches = []
    round_div_count = 0
    for sheet_name in ("Summary", "Materials Consumption"):
        ws_val, ws_fml = wb[sheet_name], wf[sheet_name]
        for r in range(1, ws_fml.max_row + 1):
            for c in range(1, ws_fml.max_column + 1):
                formula = ws_fml.cell(r, c).value
                if not isinstance(formula, str) or not formula.startswith("="):
                    continue
                if "/1000," in formula:
                    round_div_count += 1
                got = excel_eval(formula, ws_val, r, wb=wb)
                cached = ws_val.cell(r, c).value
                if abs(got - float(cached)) > 1e-6:
                    mismatches.append((sheet_name, f"R{r}C{c}", formula, cached, got))
    assert not mismatches, f"Formula mismatches: {mismatches[:5]}"
    assert round_div_count >= 3  # combined + Block A + Block B reporting unit rows


def test_cli_estimate_prints_and_writes_materials_consumption(tmp_path, capsys):
    sample = Path("examples/sample_estimate_priced.yaml")
    raw = yaml.safe_load(sample.read_text(encoding="utf-8"))
    first_code = next(r["code"] for r in raw["agreement"] if "code" in r)
    raw["materials"] = MATERIALS
    raw["consumption"] = [
        {"code": first_code, "coefficients": {"bricks": "10", "sand": "0.1"}, "citation": "DAR"}
    ]
    for b in raw["blocks"]:
        b["model"] = str((sample.parent / b["model"]).resolve())
    src = tmp_path / "est_cons.yaml"
    src.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")

    xlsx = tmp_path / "cli_cons.xlsx"
    js = tmp_path / "cli_cons.json"
    code = cli_main(["estimate", str(src), "-o", str(xlsx), "--json", str(js)])
    assert code in (0, 2)
    out = capsys.readouterr().out
    assert "Materials Consumption" in out
    assert "Bricks" in out
    assert "Coarse Sand" in out
    data = json.loads(js.read_text(encoding="utf-8"))
    assert len(data["consumption"]["materials"]) == 2
    assert "Materials Consumption" in openpyxl.load_workbook(xlsx, read_only=True).sheetnames
