"""Tests for M7f: Configurable workbook template profiles (packaging, schema validation,
backward compatibility, Indian lakh/crore grouping, sign-off footers, renamed sheets with
full cross-sheet formula recalculation via excel_eval, and CLI commands)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest
import yaml
from pydantic import ValidationError

from buildmetric.cli import EXIT_INPUT_ERROR, EXIT_OK
from buildmetric.cli import main as cli_main
from buildmetric.excel import (
    DEFAULT_PROFILE,
    TemplateProfile,
    list_profiles,
    load_profile,
    write_estimate_workbook,
    write_workbook,
)
from buildmetric.inputs import load_model
from buildmetric.rules import load_ruleset
from buildmetric.takeoff import run_takeoff
from buildmetric.takeoff.changes import compare, freeze
from tests.helpers import SAMPLE
from tests.test_amounts import GENERATED_AT, run
from tests.test_consumption import CONSUMPTION_RULES, MATERIALS
from tests.test_deviation import _deviated_estimate
from tests.workbook_check import excel_eval

FRAME_SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample_frame.yaml"


def _row_with_col_value(ws, col: int, wanted: str) -> int:
    for r in range(1, ws.max_row + 1):
        if ws.cell(r, col).value == wanted:
            return r
    raise AssertionError(f"{wanted!r} not found in sheet {ws.title!r} col {col}")


def _all_sheet_values(ws) -> list[str]:
    out = []
    for row in ws.iter_rows(values_only=True):
        for val in row:
            if isinstance(val, str):
                out.append(val)
    return out


def test_packaged_profiles_and_validation(tmp_path):
    names = list_profiles()
    assert names == ["buildmetric_pwd_default", "pwd_signoff_lakh"]

    default = load_profile(None)
    assert default == DEFAULT_PROFILE
    assert default.is_default
    assert default.status == "CONFIRMED"
    assert default.paper_code == 9
    assert load_profile("buildmetric_pwd_default") == default

    lakh = load_profile("pwd_signoff_lakh")
    assert not lakh.is_default
    assert lakh.status == "DRAFT_UNCONFIRMED"
    assert lakh.money_grouping == "indian"
    assert lakh.currency == "INR"
    assert lakh.level_prefix_style == "code"
    assert lakh.subtotal_prefix == "Sub-total"
    assert lakh.signoff_roles == ["Prepared by", "Checked by", "Engineer-in-Charge"]
    assert lakh.labels.sl_no == "Sr. No."
    assert lakh.labels.boq_no == "Item No."
    assert lakh.labels.description == "Particulars"

    with pytest.raises(ValueError, match="buildmetric_pwd_default"):
        load_profile("no_such_profile")

    # Unknown top-level keys are rejected strictly.
    with pytest.raises(ValidationError):
        TemplateProfile.model_validate(
            {
                "id": "bad",
                "name": "Bad",
                "source": "test",
                "unknown_field": 123,
            }
        )

    # Sheet name validation: >31 chars, forbidden chars, leading apostrophe, case-insensitive clash.
    with pytest.raises(ValidationError):
        TemplateProfile.model_validate(
            {
                "id": "too_long",
                "name": "Long",
                "source": "test",
                "sheets": {"summary": "A" * 32},
            }
        )
    with pytest.raises(ValidationError):
        TemplateProfile.model_validate(
            {
                "id": "bad_char",
                "name": "Bad char",
                "source": "test",
                "sheets": {"summary": "Cost/Abstract"},
            }
        )
    with pytest.raises(ValidationError):
        TemplateProfile.model_validate(
            {
                "id": "leading_quote",
                "name": "Quote",
                "source": "test",
                "sheets": {"summary": "'Summary"},
            }
        )
    with pytest.raises(ValidationError, match="clash"):
        TemplateProfile.model_validate(
            {
                "id": "clash",
                "name": "Clash",
                "source": "test",
                "sheets": {"summary": "Review", "review": "review"},
            }
        )
    with pytest.raises(ValidationError):
        TemplateProfile.model_validate(
            {
                "id": "long_suffix",
                "name": "Long suffix",
                "source": "test",
                "sheets": {"measurement": "X" * 24},
            }
        )

    # Custom YAML profile loaded from a file path.
    yaml_path = tmp_path / "custom.yaml"
    yaml_path.write_text(
        yaml.safe_dump(
            {
                "id": "dept_a3",
                "name": "Department A3",
                "status": "CONFIRMED",
                "source": "Department Manual 2026",
                "paper": "A3",
                "currency": "INR",
                "level_prefix_style": "name_only",
            }
        ),
        encoding="utf-8",
    )
    loaded = load_profile(yaml_path)
    assert loaded.paper_code == 8
    assert loaded.status == "CONFIRMED"


def test_default_profile_keeps_single_project_workbook_identical(tmp_path):
    model, _ = load_model(SAMPLE)
    rules = load_ruleset(model.ruleset)
    result = run_takeoff(model, rules)

    out_none = write_workbook(result, tmp_path / "none.xlsx", generated_at=GENERATED_AT)
    out_def = write_workbook(
        result,
        tmp_path / "default.xlsx",
        generated_at=GENERATED_AT,
        profile="buildmetric_pwd_default",
    )

    wb1 = openpyxl.load_workbook(out_none, data_only=False)
    wb2 = openpyxl.load_workbook(out_def, data_only=False)
    assert wb1.sheetnames == wb2.sheetnames
    for name in wb1.sheetnames:
        s1, s2 = wb1[name], wb2[name]
        assert s1.max_row == s2.max_row
        assert s1.max_column == s2.max_column
        assert s1.page_setup.paperSize == s2.page_setup.paperSize == 9
        for r in range(1, s1.max_row + 1):
            for c in range(1, s1.max_column + 1):
                assert s1.cell(r, c).value == s2.cell(r, c).value

    summary_keys = [wb1["Summary"].cell(r, 1).value for r in range(1, wb1["Summary"].max_row + 1)]
    assert "Template profile" not in summary_keys
    assert "Sign-off" not in _all_sheet_values(wb1["Measurement"])


def test_pwd_signoff_lakh_single_project_formatting_and_banners(tmp_path):
    model, _ = load_model(FRAME_SAMPLE)
    rules = load_ruleset(model.ruleset)
    result = run_takeoff(model, rules)

    out = write_workbook(
        result,
        tmp_path / "lakh_project.xlsx",
        generated_at=GENERATED_AT,
        profile="pwd_signoff_lakh",
    )
    wb = openpyxl.load_workbook(out, data_only=True)

    summary_text = "\n".join(_all_sheet_values(wb["Summary"]))
    assert "PWD Sign-Off & Lakh Draft (pwd_signoff_lakh: DRAFT_UNCONFIRMED)" in summary_text
    assert "Sign-off" in summary_text
    assert "Prepared by:" in summary_text
    assert "Engineer-in-Charge:" in summary_text

    meas = wb["Measurement"]
    meas_text = _all_sheet_values(meas)
    assert any("DRAFT_UNCONFIRMED" in t for t in meas_text)
    assert any("Template Profile: Confirm layout" in t for t in meas_text)
    assert "Sr. No." in meas_text
    assert "Item No." in meas_text
    assert "Particulars" in meas_text
    assert "GF - Ground Floor" in meas_text
    assert "Sub-total" in meas_text
    assert "Sign-off" in meas_text

    header_row = _row_with_col_value(meas, 1, "Sr. No.")
    assert meas.cell(header_row, 1).fill.fgColor.rgb.endswith("E2EFDA")

    abstr = wb["Abstract"]
    abstr_text = _all_sheet_values(abstr)
    assert "Sr. No." in abstr_text
    assert "Item No." in abstr_text
    assert "Particulars" in abstr_text
    assert "Sign-off" in abstr_text

    bbs = wb["BBS"]
    assert "Sign-off" in _all_sheet_values(bbs)

    steel = wb["Steel Abstract"]
    assert "Sign-off" in _all_sheet_values(steel)


def test_custom_renamed_sheets_and_indian_lakh_estimate_recalculates_every_formula(tmp_path):
    """End-to-end estimate with Agreement, Extra items, Deviation (Original TS + RA bills +
    adjustments), Materials Consumption, Baseline Changes, A3 paper, indian grouping, and
    custom sheet names containing spaces and an apostrophe. Every formula across all sheets must
    recalculate to its exact cached value."""
    base_est = _deviated_estimate(
        materials=MATERIALS,
        consumption=CONSUMPTION_RULES,
    )
    before_result = run(base_est)
    baseline = freeze(before_result, label="Tender", created_at=GENERATED_AT)

    # Bump agreement item qty + progress so Changes has a diff row too.
    mod_data = base_est.model_dump(mode="json", exclude_none=True)
    mod_data["agreement"][1]["qty"] = "1.5"
    current_result = run(
        _deviated_estimate(
            agreement=mod_data["agreement"], materials=MATERIALS, consumption=CONSUMPTION_RULES
        )
    )
    changes = compare(baseline, current_result)

    custom_profile = TemplateProfile.model_validate(
        {
            "id": "state_pwd_custom",
            "name": "State PWD Custom Profile",
            "status": "CONFIRMED",
            "source": "Confirmed State PWD Specimen",
            "paper": "A3",
            "header_fill": "#FCE4D6",
            "font_name": "Calibri",
            "font_size": 10,
            "money_grouping": "indian",
            "currency": "INR",
            "level_prefix_style": "name_only",
            "subtotal_prefix": "Item Sub-total",
            "header_lines": ["Public Works Circle - Division II"],
            "signoff_roles": ["Junior Engineer", "Executive Engineer"],
            "labels": {
                "sl_no": "S.N.",
                "boq_no": "DSR Code",
                "description": "Item Description",
            },
            "sheets": {
                "summary": "Brief",
                "measurement": "Qty Meas",
                "abstract": "Dept's Abstract",
                "bbs": "Rebar BBS",
                "steel": "Steel Reco",
                "schedules": "Schedule List",
                "extra_items": "Non-Sch Items",
                "consumption": "Material Ledger",
                "comparative": "Deviation Stmt",
                "revised_abstract": "Revised Cost",
                "running_bill": "Payment Bill",
                "changes": "Baseline Diff",
                "review": "QC Notes",
                "trace": "Line Trace",
            },
        }
    )

    out = write_estimate_workbook(
        current_result,
        tmp_path / "custom_estimate.xlsx",
        generated_at=GENERATED_AT,
        changes=changes,
        profile=custom_profile,
    )
    wb = openpyxl.load_workbook(out, data_only=True)
    wf = openpyxl.load_workbook(out, data_only=False)

    assert wb.sheetnames == [
        "Brief",
        "Deviation Stmt",
        "Revised Cost",
        "Payment Bill",
        "Dept's Abstract",
        "Non-Sch Items",
        "Material Ledger",
        "A Qty Meas",
        "A Dept's Abstract",
        "A Schedule List",
        "B Qty Meas",
        "B Dept's Abstract",
        "B Schedule List",
        "Baseline Diff",
        "QC Notes",
        "Line Trace",
    ]

    # A3 paper size = 8, name_only levels, custom headers, Indian lakh format, Calibri font.
    meas_a = wb["A Qty Meas"]
    assert meas_a.page_setup.paperSize == 8
    meas_text = _all_sheet_values(meas_a)
    assert "Public Works Circle - Division II" in meas_text
    assert "Ground Floor" in meas_text
    assert "A > Ground Floor" not in meas_text
    assert "Item Sub-total" in meas_text
    assert "DSR Code" in meas_text
    assert "Template profile" not in "\n".join(meas_text)

    abs_sheet = wb["Dept's Abstract"]
    abs_text = _all_sheet_values(abs_sheet)
    assert any("(INR)" in t for t in abs_text)
    assert "Junior Engineer: ________________________" in abs_text

    # Check Indian lakh/crore number format is applied to priced amount cells.
    r1 = _row_with_col_value(abs_sheet, 2, "1")
    amt_cell = abs_sheet.cell(r1, 7)
    assert "[>=10000000]" in amt_cell.number_format
    assert amt_cell.font.name == "Calibri"
    assert amt_cell.font.size == 10

    # Every formula in EVERY sheet evaluates to its cached value!
    mismatches = []
    formula_count = 0
    for sname in wb.sheetnames:
        ws_val, ws_fml = wb[sname], wf[sname]
        for r in range(1, ws_fml.max_row + 1):
            for c in range(1, ws_fml.max_column + 1):
                fml = ws_fml.cell(r, c).value
                if not isinstance(fml, str) or not fml.startswith("="):
                    continue
                formula_count += 1
                cached = ws_val.cell(r, c).value
                got = excel_eval(fml, ws_val, r, wb=wb)
                if abs(got - float(cached)) > 1e-6:
                    mismatches.append((sname, f"R{r}C{c}", fml, cached, got))
    assert not mismatches, f"Formula mismatches: {mismatches[:5]}"
    assert formula_count > 100


def test_cli_profiles_and_profile_flag(tmp_path, capsys):
    assert cli_main(["profiles"]) == EXIT_OK
    listed = capsys.readouterr().out.split()
    assert listed == ["buildmetric_pwd_default", "pwd_signoff_lakh"]

    out = tmp_path / "cli_lakh.xlsx"
    assert (
        cli_main(["takeoff", str(SAMPLE), "-o", str(out), "--profile", "pwd_signoff_lakh"])
        == EXIT_OK
    )
    stdout = capsys.readouterr().out
    assert "PWD Sign-Off & Lakh Draft (pwd_signoff_lakh: DRAFT_UNCONFIRMED)" in stdout
    wb = openpyxl.load_workbook(out, read_only=True)
    assert "Measurement" in wb.sheetnames

    # Unknown packaged profile -> EXIT_INPUT_ERROR.
    assert (
        cli_main(["takeoff", str(SAMPLE), "-o", str(tmp_path / "x.xlsx"), "--profile", "bogus"])
        == EXIT_INPUT_ERROR
    )
    assert "unknown template profile" in capsys.readouterr().err

    # Custom profile YAML passed to `estimate --profile`.
    custom = tmp_path / "est_prof.yaml"
    custom.write_text(
        yaml.safe_dump(
            {
                "id": "custom_cli",
                "name": "CLI Custom Estimate Profile",
                "status": "DRAFT_UNCONFIRMED",
                "source": "CLI test",
                "sheets": {"summary": "Est Summary", "abstract": "Est Abstract"},
            }
        ),
        encoding="utf-8",
    )
    est_yaml = tmp_path / "est.yaml"
    est_yaml.write_text(
        yaml.safe_dump(
            {
                "info": {"name_of_work": "CLI Profile Campus"},
                "blocks": [{"id": "B1", "name": "Main", "model": str(SAMPLE.resolve())}],
            }
        ),
        encoding="utf-8",
    )
    est_out = tmp_path / "cli_est.xlsx"
    assert (
        cli_main(["estimate", str(est_yaml), "-o", str(est_out), "--profile", str(custom)])
        == EXIT_OK
    )
    est_wb = openpyxl.load_workbook(est_out, read_only=True)
    assert "Est Summary" in est_wb.sheetnames
    assert "Est Abstract" in est_wb.sheetnames
    assert "B1 Est Abstract" in est_wb.sheetnames
