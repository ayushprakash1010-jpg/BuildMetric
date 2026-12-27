"""A priced estimate (M7b-1): the agreement's quantities and rates, extra items, ordered charges
and the amounts worked out from them in Decimal (``takeoff/amounts.py``), the rule set's amount
rules (preset 0.7.0) and the workbook's priced Abstract and Extra Items sheet. Synthetic data;
every expected figure is worked out by hand beside its assertion."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest
import yaml
from pydantic import ValidationError

from buildmetric.cli import main
from buildmetric.excel import estimate_sheet_names, write_estimate_workbook
from buildmetric.inputs import load_estimate
from buildmetric.model.building import ProjectModel
from buildmetric.model.enums import STEEL_UNITS, Severity, Status, Unit, by_steel_unit
from buildmetric.model.estimate import Estimate
from buildmetric.rules.ruleset import RuleSet, load_ruleset
from buildmetric.takeoff import run_estimate
from buildmetric.takeoff.amounts import imported_amount
from tests.frontend import constant
from tests.helpers import item, make_model, rules
from tests.workbook_check import excel_eval

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "sample_estimate_priced.yaml"
GENERATED_AT = datetime(2026, 12, 9, 10, 0)


def manual(code: str, unit: str, nos: str, *dims_mm: int, **kw):
    """A manual item of one line: nos x the dimensions given (none for Nos or Quintal)."""
    line: dict = {"description": "Synthetic line", "level": "GF", "nos": nos}
    for key, value in zip(("length_mm", "breadth_mm", "height_mm"), dims_mm, strict=False):
        line[key] = value
    return item(code, "manual", unit, extra_lines=[line], **kw)


# Block A: item 1, 1 x 3.000 x 2.000 = 6.000 Sqm; item 2, 1 x 2.000 x 1.500 x 0.500 = 1.500 Cum;
# item Q1, 12.5 Quintal; extra item X1, 4 Nos.
BLOCK_A = make_model(
    items=[
        manual("1", "Sqm", "1", 3000, 2000),
        manual("2", "Cum", "1", 2000, 1500, 500),
        manual("Q1", "Quintal", "12.5"),
        manual("X1", "Nos", "4"),
    ]
)
# Block B: item 1, 1 x 2.500 x 2.000 = 5.000 Sqm.
BLOCK_B = make_model(items=[manual("1", "Sqm", "1", 2500, 2000)])

AGREEMENT = [
    {"heading": "Flooring"},
    {"code": "1", "description": "Synthetic item 1", "unit": "Sqm", "qty": 12, "rate": "450.55"},
    {"code": "2", "description": "Synthetic item 2", "unit": "Cum", "qty": "1.2", "rate": 5250},
    {"heading": "Materials"},
    {"code": "Q1", "description": "Synthetic item Q1", "unit": "Quintal", "qty": 10},
]
AGREEMENT[-1]["rate"] = "715.4"
EXTRA = [
    {
        "code": "X1",
        "description": "Synthetic item X1",
        "unit": "Nos",
        "rate": "85.25",
        "rate_source": "Synthetic schedule of rates, item 1.1",
        "reference": "1",
    }
]
CHARGES = {
    "agreement": [
        {"name": "Premium", "percent": 5, "base": "total", "citation": "Synthetic clause 1"},
        {"name": "Cess", "percent": 1, "base": "running", "citation": "Synthetic order 2"},
    ],
    "extra": [{"name": "Cess", "percent": 1, "base": "total", "citation": "Synthetic order 2"}],
}


def priced(
    *,
    agreement=None,
    extra=None,
    charges=None,
    blocks=("A", "B"),
) -> Estimate:
    data = {
        "info": {"name_of_work": "Synthetic priced campus"},
        "blocks": [{"id": b, "name": f"Block {b}", "model": f"{b}.yaml"} for b in blocks],
        "agreement": AGREEMENT if agreement is None else agreement,
        "extra_items": EXTRA if extra is None else extra,
        "charges": CHARGES if charges is None else charges,
    }
    return Estimate.model_validate(data)


def run(estimate: Estimate, models=(BLOCK_A, BLOCK_B), rule_sets=None):
    ids = [b.id for b in estimate.blocks]
    rule_sets = rule_sets or [rules()] * len(ids)
    inputs = {i: (m, r, None) for i, m, r in zip(ids, models, rule_sets, strict=True)}
    return run_estimate(estimate, inputs)


def lines(result):
    amounts = result.amounts
    found = [*(amounts.agreement.lines if amounts.agreement else [])]
    found += [*(amounts.extra.lines if amounts.extra else []), *amounts.unpriced]
    return {line.code: line for line in found}


def codes(result):
    return [(issue.severity, issue.code, issue.entities) for issue in result.issues]


def without_amount_rules() -> RuleSet:
    """The packaged preset as a rule set written before amount rules (0.6.0) has it."""
    data = load_ruleset("india_pwd_default").model_dump(mode="json")
    data["version"] = "0.6.0"
    data.pop("amounts")
    data["citations"] = {k: v for k, v in data["citations"].items() if not k.startswith("amounts.")}
    return RuleSet.model_validate(data)


# ------------------------------------------------------------------------------------------
# The engine


def test_amounts_charges_and_grand_totals_by_hand():
    result = run(priced())
    assert result.issues == []
    a = result.amounts
    assert (a.rules.item_decimals, a.rules.charge_decimals, a.rules.total_decimals) == (2, 2, 0)
    assert a.ruleset_ref == "india_pwd_default@0.10.0"
    found = lines(result)
    # Item 1: agreement 12 x 450.55 = 5406.60; measured A 6.000 + B 5.000 = 11.000,
    # 11.000 x 450.55 = 4956.05.
    one = found["1"]
    assert (one.heading, one.agreement_qty, one.rate) == ("Flooring", D("12"), D("450.55"))
    assert (one.agreement_amount, one.measured_qty, one.measured_amount) == (
        D("5406.60"),
        D("11.000"),
        D("4956.05"),
    )
    # Item 2: agreement 1.2 x 5250 = 6300.00; measured 1.500 x 5250 = 7875.00.
    assert (found["2"].agreement_amount, found["2"].measured_amount) == (D("6300.00"), D("7875.00"))
    # Q1, in quintals: agreement 10 x 715.4 = 7154.00; measured 12.500 x 715.4 = 8942.50.
    q1 = found["Q1"]
    assert (q1.unit, q1.heading) == (Unit.QUINTAL, "Materials")
    assert (q1.agreement_amount, q1.measured_qty, q1.measured_amount) == (
        D("7154.00"),
        D("12.500"),
        D("8942.50"),
    )
    section = a.agreement
    # Totals: 5406.60 + 6300.00 + 7154.00 = 18860.60; 4956.05 + 7875.00 + 8942.50 = 21773.55.
    assert (section.agreement_total, section.measured_total) == (D("18860.60"), D("21773.55"))
    premium, cess = section.charges
    # Premium 5 % of the total: 18860.60 x 5 / 100 = 943.03;
    # 21773.55 x 5 / 100 = 1088.6775 -> 1088.68.
    assert (premium.agreement, premium.measured) == (D("943.03"), D("1088.68"))
    # Cess 1 % of the running total: (18860.60 + 943.03) x 1 / 100 = 198.0363 -> 198.04;
    # (21773.55 + 1088.68) x 1 / 100 = 228.6223 -> 228.62.
    assert (cess.agreement, cess.measured) == (D("198.04"), D("228.62"))
    # With the charges: 18860.60 + 943.03 + 198.04 = 20001.67;
    # 21773.55 + 1088.68 + 228.62 = 23090.85.
    assert section.agreement_with_charges == D("20001.67")
    assert section.measured_with_charges == D("23090.85")
    # Extra item X1: 4 x 85.25 = 341.00; cess 1 % of 341.00 = 3.41; with it 344.41.
    x1 = found["X1"]
    assert (x1.kind, x1.measured_qty, x1.measured_amount) == ("extra", D("4"), D("341.00"))
    assert (x1.rate_source, x1.reference) == ("Synthetic schedule of rates, item 1.1", "1")
    assert a.extra.measured_total == D("341.00")
    assert a.extra.charges[0].measured == D("3.41")
    assert a.extra.measured_with_charges == D("344.41")
    # Grand totals to the rupee: ROUND(20001.67, 0) = 20002; ROUND(23090.85 + 344.41, 0) =
    # ROUND(23435.26, 0) = 23435.
    assert a.agreement_grand_total == D("20002")
    assert a.measured_grand_total == D("23435")
    assert a.agreement_grand_status == a.measured_grand_status == Status.CALCULATED
    assert {line.status for line in found.values()} == {Status.CALCULATED}
    assert a.unpriced == []


def test_amounts_round_half_up_like_excel():
    # Item 1 measured 1 x 2.500 x 1.000 = 2.500 Sqm at 0.25: 0.625 -> 0.63 (half up; half even
    # would give 0.62). Item 2 measured 1 x 1.000 x 1.000 x 1.000 = 1.000 Cum at 100.5 = 100.50.
    # Grand total ROUND(0.63 + 100.50, 0) = ROUND(101.13, 0) = 101; the agreement's, 1 x 0.25 =
    # 0.25 and 1 x 100.5 = 100.50, ROUND(100.75, 0) = 101.
    model = make_model(
        items=[manual("1", "Sqm", "1", 2500, 1000), manual("2", "Cum", "1", 1000, 1000, 1000)]
    )
    agreement = [
        {"code": "1", "description": "Synthetic item 1", "unit": "Sqm", "qty": 1, "rate": "0.25"},
        {"code": "2", "description": "Synthetic item 2", "unit": "Cum", "qty": 1, "rate": "100.5"},
    ]
    est = priced(agreement=agreement, extra=[], charges={}, blocks=("A",))
    result = run(est, models=(model,))
    assert lines(result)["1"].measured_amount == D("0.63")
    assert result.amounts.measured_grand_total == D("101")
    assert result.amounts.agreement_grand_total == D("101")
    # A charge ties too: 2 % of 100.75 = 2.015 -> 2.02.
    charges = {"agreement": [{"name": "C", "percent": 2, "base": "total", "citation": "Synthetic"}]}
    result = run(priced(agreement=agreement, extra=[], charges=charges, blocks=("A",)), (model,))
    assert result.amounts.agreement.charges[0].agreement == D("2.02")


def test_a_negative_charge_is_a_rebate():
    # A rebate of 2.5 % of 18860.60 = -471.515 -> -471.52 (Excel's ROUND rounds a half away
    # from zero); with it 18860.60 - 471.52 = 18389.08.
    charges = {
        "agreement": [{"name": "Rebate", "percent": "-2.5", "base": "total", "citation": "S"}],
        "extra": [],
    }
    result = run(priced(charges=charges))
    section = result.amounts.agreement
    assert section.charges[0].agreement == D("-471.52")
    assert section.agreement_with_charges == D("18389.08")


def test_a_missing_rate_leaves_the_amount_missing_never_zero():
    agreement = [dict(row) for row in AGREEMENT]
    del agreement[2]["rate"]  # item 2
    result = run(priced(agreement=agreement))
    two = lines(result)["2"]
    assert (two.agreement_amount, two.measured_amount) == (None, None)
    assert two.measured_qty == D("1.500")  # the quantity is still shown
    assert two.status == two.agreement_status == Status.MISSING_INFO
    assert (Severity.ERROR, "RATE_MISSING", ["2"]) in codes(result)
    section = result.amounts.agreement
    # The totals add up the amounts known, and say some are missing:
    # 5406.60 + 7154.00 = 12560.60; 4956.05 + 8942.50 = 13898.55.
    assert (section.agreement_total, section.measured_total) == (D("12560.60"), D("13898.55"))
    assert section.agreement_status == section.measured_status == Status.MISSING_INFO
    assert result.amounts.agreement_grand_status == Status.MISSING_INFO
    assert result.amounts.measured_grand_status == Status.MISSING_INFO


def test_a_missing_agreement_quantity_leaves_only_the_agreement_amount_missing():
    agreement = [dict(row) for row in AGREEMENT]
    del agreement[1]["qty"]  # item 1
    result = run(priced(agreement=agreement))
    one = lines(result)["1"]
    assert one.agreement_amount is None
    assert one.measured_amount == D("4956.05")  # 11.000 x 450.55
    assert (one.agreement_status, one.measured_status) == (Status.MISSING_INFO, Status.CALCULATED)
    assert (Severity.ERROR, "AGREEMENT_QTY_MISSING", ["1"]) in codes(result)
    assert result.amounts.measured_grand_status == Status.CALCULATED


def test_an_item_measured_in_another_unit_than_the_agreement_is_not_priced():
    agreement = [dict(row) for row in AGREEMENT]
    agreement[1]["unit"] = "Rmt"  # item 1 is measured in Sqm
    result = run(priced(agreement=agreement))
    one = lines(result)["1"]
    assert (one.measured, one.measured_qty, one.measured_amount) == (True, None, None)
    assert one.agreement_amount == D("5406.60")  # 12 x 450.55: the agreement's own figures
    assert one.measured_status == Status.MISSING_INFO
    [issue] = [i for i in result.issues if i.code == "AGREEMENT_UNIT_DIFFERS"]
    assert issue.severity == Severity.ERROR
    assert "is in Rmt, but the blocks measure it in Sqm (11.000)" in issue.message


def test_quintals_are_never_converted_to_tonnes():
    # Q1 is measured in quintals; an agreement in MT is a unit mismatch, not 12.5 / 10 MT.
    agreement = [dict(row) for row in AGREEMENT]
    agreement[4]["unit"] = "MT"
    result = run(priced(agreement=agreement))
    q1 = lines(result)["Q1"]
    assert (q1.measured_qty, q1.measured_amount) == (None, None)
    assert (Severity.ERROR, "AGREEMENT_UNIT_DIFFERS", ["Q1"]) in codes(result)


def test_an_item_measured_but_not_priced_is_an_error():
    agreement = [row for row in AGREEMENT if row.get("code") != "2"]
    result = run(priced(agreement=agreement))
    [unpriced] = result.amounts.unpriced
    assert (unpriced.code, unpriced.kind, unpriced.measured_qty) == ("2", "unpriced", D("1.500"))
    assert (unpriced.measured_amount, unpriced.status) == (None, Status.MISSING_INFO)
    [issue] = [i for i in result.issues if i.code == "ITEM_NOT_IN_AGREEMENT"]
    assert (issue.severity, issue.entities) == (Severity.ERROR, ["2"])
    assert "in block(s) A" in issue.message
    # The measured work is not all priced: its grand total says so.
    # Measured: 4956.05 + 8942.50 = 13898.55; premium 694.93 (694.9275); cess 1 % of 14593.48 =
    # 145.93 (145.9348); 13898.55 + 694.93 + 145.93 = 14739.41; with the extra 344.41,
    # ROUND(15083.82, 0) = 15084.
    assert result.amounts.measured_grand_total == D("15084")
    assert result.amounts.measured_grand_status == Status.MISSING_INFO


def test_an_agreement_item_not_measured_has_no_measured_quantity():
    agreement = [
        *AGREEMENT,
        {"code": "9", "description": "Synthetic item 9", "unit": "Nos", "qty": 3, "rate": 10},
    ]
    result = run(priced(agreement=agreement))
    nine = lines(result)["9"]
    assert (nine.measured, nine.measured_qty, nine.measured_amount) == (False, None, None)
    assert nine.agreement_amount == D("30.00")  # 3 x 10
    assert nine.measured_status == Status.MISSING_INFO
    assert (Severity.WARNING, "AGREEMENT_ITEM_NOT_MEASURED", ["9"]) in codes(result)


def test_extra_items_need_a_rate_source_and_a_measurement():
    extra = [
        {**EXTRA[0], "rate_source": None},
        {"code": "X2", "description": "Synthetic item X2", "unit": "Nos", "rate": 5},
    ]
    result = run(priced(extra=extra))
    found = lines(result)
    assert found["X1"].measured_amount == D("341.00")  # still priced: 4 x 85.25
    assert found["X1"].status == Status.NEEDS_REVIEW
    assert (found["X2"].measured_qty, found["X2"].status) == (None, Status.MISSING_INFO)
    assert (Severity.WARNING, "EXTRA_RATE_SOURCE_MISSING", ["X1"]) in codes(result)
    assert (Severity.WARNING, "EXTRA_ITEM_NOT_MEASURED", ["X2"]) in codes(result)


def test_extra_item_in_another_unit_and_other_descriptions_are_reported():
    extra = [{**EXTRA[0], "unit": "Sqm", "description": "Another description"}]
    agreement = [dict(row) for row in AGREEMENT]
    agreement[1]["description"] = "Synthetic   item\n1"  # the same words: no warning
    agreement[2]["description"] = "Not the blocks' words"
    result = run(priced(agreement=agreement, extra=extra))
    found = codes(result)
    assert (Severity.ERROR, "EXTRA_ITEM_UNIT_DIFFERS", ["X1"]) in found
    assert (Severity.WARNING, "EXTRA_ITEM_DESCRIPTION_DIFFERS", ["X1"]) in found
    assert (Severity.WARNING, "AGREEMENT_DESCRIPTION_DIFFERS", ["2"]) in found
    assert not any(code == "AGREEMENT_DESCRIPTION_DIFFERS" and e == ["1"] for _, code, e in found)
    assert lines(result)["2"].description == "Not the blocks' words"  # the agreement's


def test_an_estimate_without_agreement_or_extra_items_has_no_amounts():
    result = run(priced(agreement=[], extra=[], charges={}))
    assert result.amounts is None
    assert result.issues == []


def test_only_extra_items():
    result = run(priced(agreement=[], charges={"extra": CHARGES["extra"]}))
    a = result.amounts
    assert a.agreement is None and a.agreement_grand_total is None
    # Items 1, 2 and Q1 are measured but not priced; X1: ROUND(344.41, 0) = 344.
    assert [line.code for line in a.unpriced] == ["1", "2", "Q1"]
    assert a.measured_grand_total == D("344")


# ------------------------------------------------------------------------------------------
# Amount rules: rule sets before 0.7.0 have none


def test_a_rule_set_without_amount_rules_still_validates_and_measures_alike():
    old = without_amount_rules()
    assert old.amounts is None and old.citation_problems() == []
    assert not any(ref.startswith("amounts") for ref in old.rule_refs())
    new = rules()
    assert new.same_rules(old, amounts=False) and not new.same_rules(old)
    # The same quantities, line by line, either way.
    for model in (BLOCK_A, BLOCK_B):
        est = priced(agreement=[], extra=[], charges={}, blocks=("A",))
        a = run(est, (model,), [old]).blocks[0].result
        b = run(est, (model,), [new]).blocks[0].result
        assert [ln.quantity for ln in a.all_lines()] == [ln.quantity for ln in b.all_lines()]
    # Blocks measured by 0.6.0 and 0.7.0 add up: only their money rules differ.
    result = run(priced(agreement=[], extra=[], charges={}), rule_sets=[old, new])
    assert result.issues == []


def test_without_amount_rules_no_amount_is_guessed():
    old = without_amount_rules()
    result = run(priced(), rule_sets=[old, old])
    [issue] = [i for i in result.issues if i.code == "AMOUNT_RULES_MISSING"]
    assert (issue.severity, issue.entities) == (Severity.ERROR, ["A", "B"])
    assert "A (india_pwd_default@0.6.0), B (india_pwd_default@0.6.0)" in issue.message
    a = result.amounts
    assert a.rules is None
    for line in lines(result).values():
        assert (line.agreement_amount, line.measured_amount) == (None, None)
        assert line.status == Status.MISSING_INFO
    assert lines(result)["1"].rate == D("450.55")  # the agreement's figures are still shown
    assert a.agreement.agreement_total is None and a.agreement.measured_total is None
    assert [c.agreement for c in a.agreement.charges] == [None, None]
    assert (a.agreement_grand_total, a.measured_grand_total) == (None, None)
    assert a.agreement_grand_status == a.measured_grand_status == Status.MISSING_INFO


def test_one_block_without_amount_rules_is_named():
    result = run(priced(), rule_sets=[rules(), without_amount_rules()])
    [issue] = [i for i in result.issues if i.code == "AMOUNT_RULES_MISSING"]
    assert issue.entities == ["B"]
    assert result.amounts.rules is None
    assert not any(i.code == "BLOCK_RULESETS_DIFFER" for i in result.issues)


def test_blocks_rounding_money_differently_are_not_priced():
    other = rules({"amounts.total_decimals": 2})
    result = run(priced(), rule_sets=[rules(), other])
    [issue] = [i for i in result.issues if i.code == "BLOCK_AMOUNT_RULES_DIFFER"]
    assert issue.severity == Severity.ERROR
    assert "A: items to 2, charges to 2, the grand total to 0 decimals" in issue.message
    assert "B: items to 2, charges to 2, the grand total to 2 decimals" in issue.message
    assert result.amounts.rules is None
    assert result.amounts.measured_grand_total is None
    assert not any(i.code == "BLOCK_RULESETS_DIFFER" for i in result.issues)


def test_the_preset_states_its_amount_rules_with_citations():
    preset = load_ruleset("india_pwd_default")
    assert preset.version == "0.10.0"
    assert preset.amounts.model_dump() == {
        "item_decimals": 2,
        "charge_decimals": 2,
        "total_decimals": 0,
    }
    for ref in ("amounts.item_decimals", "amounts.charge_decimals", "amounts.total_decimals"):
        assert ref in preset.rule_refs()
        assert preset.citations[ref].strip()
    assert preset.citation_problems() == []
    # No percentage of a charge is a rule: the preset has none.
    text = (ROOT / "src/buildmetric/rules/presets/india_pwd_default.yaml").read_text("utf-8")
    assert "percent" not in yaml.safe_load(text)["amounts"]


def test_amount_rules_are_strict():
    data = load_ruleset("india_pwd_default").model_dump(mode="json")
    data["amounts"] = {"item_decimals": 2, "charge_decimals": 2}  # total_decimals not stated
    with pytest.raises(ValidationError, match="total_decimals"):
        RuleSet.model_validate(data)
    data["amounts"] = {"item_decimals": 2, "charge_decimals": 2, "total_decimals": 0, "gst": 18}
    with pytest.raises(ValidationError, match="gst"):
        RuleSet.model_validate(data)


# ------------------------------------------------------------------------------------------
# The estimate's contract data: strict


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"agreement": [{"heading": "H", "code": "1"}]}, "a heading has no code"),
        ({"agreement": [{"heading": " "}]}, "must not be empty"),
        ({"agreement": [{"code": "1", "description": "D", "qty": 1}]}, "description and unit"),
        ({"agreement": [{"description": "D", "unit": "Sqm"}]}, "item \\(with a code\\) or a"),
        ({"agreement": [{"code": "1", "description": "D", "unit": "Sqm", "rate": -1}]}, "rate"),
        ({"agreement": [{"code": "1", "description": "D", "unit": "Sqm", "amount": 5}]}, "amount"),
        ({"agreement": [AGREEMENT[1], AGREEMENT[1]]}, "agreement: BOQ item\\(s\\) 1 are given"),
        ({"extra_items": [EXTRA[0], EXTRA[0]]}, "extra_items: BOQ item\\(s\\) X1 are given"),
        ({"extra_items": [{**EXTRA[0], "code": "1"}]}, "both agreement items and extra items"),
        ({"agreement": [], "charges": {"agreement": CHARGES["agreement"]}}, "no agreement items"),
        ({"extra_items": [], "charges": {"extra": CHARGES["extra"]}}, "no extra_items"),
        ({"charges": {"agreement": [{"name": "C", "percent": 1, "base": "total"}]}}, "citation"),
        ({"charges": {"agreement": [{**CHARGES["agreement"][0], "percent": 150}]}}, "percent"),
        # PyYAML reads an unquoted `on:` as True: the base of a charge is `base`.
        ({"charges": {"agreement": [{**CHARGES["agreement"][0], "on": "total"}]}}, r"0\.on"),
        ({"charges": {"agreement": [{**CHARGES["agreement"][0], "base": "net"}]}}, "base"),
        ({"charges": {"tax": []}}, "tax"),
    ],
)
def test_contract_data_is_strict(change, message):
    data = {
        "info": {"name_of_work": "Synthetic"},
        "blocks": [{"id": "A", "name": "Block A", "model": "A.yaml"}],
        "agreement": AGREEMENT,
        "extra_items": EXTRA,
        "charges": CHARGES,
    } | change
    with pytest.raises(ValidationError, match=message):
        Estimate.model_validate(data)


def test_codes_read_as_numbers_are_identifiers():
    text = """
info: {name_of_work: Synthetic}
blocks: [{id: A, name: Block A, model: A.yaml}]
agreement:
  - {code: 1, description: D, unit: Sqm, qty: 2.5, rate: 10.1}
extra_items:
  - {code: "2.10", description: E, unit: Quintal, rate: 3}
"""
    est = Estimate.model_validate(yaml.safe_load(text))
    assert est.agreement[0].code == "1"
    assert (est.agreement[0].qty, est.agreement[0].rate) == (D("2.5"), D("10.1"))
    assert est.extra_items[0].unit == Unit.QUINTAL


# ------------------------------------------------------------------------------------------
# Quintal and steel


def test_the_quintal_is_a_unit_but_not_of_steel():
    assert Unit("Quintal") == Unit.QUINTAL
    assert STEEL_UNITS == (Unit.KG, Unit.MT)
    assert by_steel_unit(Unit.KG, kg="kg", mt="mt") == "kg"
    assert by_steel_unit(Unit.MT, kg="kg", mt="mt") == "mt"
    with pytest.raises(ValueError, match="weighed in MT or Kg, not Quintal"):
        by_steel_unit(Unit.QUINTAL, kg="kg", mt="mt")
    # A steel item in quintals is refused by the model, never taken for tonnes.
    with pytest.raises(ValidationError, match="unit Quintal is not valid for calculator"):
        make_model(items=[item("S1", "reinforcement", "Quintal")])
    # A manual item may be in quintals: 12.5 Quintal.
    result = run(priced(agreement=[], extra=[], charges={}, blocks=("A",)), (BLOCK_A,))
    assert {i.code: i.total for i in result.items}["Q1"] == D("12.500")


def test_the_app_offers_every_unit():
    offered = re.findall(r'"([^"]+)"', constant("UNITS", r"\[(.*?)\]"))
    assert offered == [unit.value for unit in Unit]


# ------------------------------------------------------------------------------------------
# The workbook


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    result = run(priced())
    out = tmp_path_factory.mktemp("priced") / "priced.xlsx"
    write_estimate_workbook(result, out, generated_at=GENERATED_AT)
    return result, openpyxl.load_workbook(out), openpyxl.load_workbook(out, data_only=True)


def _recalculate_all(wf, wv) -> int:
    checked = 0
    for ws in wf.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    got = excel_eval(cell.value, wv[ws.title], cell.row, wv)
                    want = wv[ws.title][cell.coordinate].value
                    assert got == pytest.approx(want, abs=1e-9), (ws.title, cell.coordinate)
                    checked += 1
    return checked


def _row(ws, col: int, text: str) -> int:
    return next(r for r in range(1, ws.max_row + 1) if ws.cell(r, col).value == text)


def test_the_priced_workbook_has_an_extra_items_sheet_after_the_abstract(book):
    result, wf, _ = book
    assert wf.sheetnames == list(estimate_sheet_names(result))
    assert wf.sheetnames[:4] == ["Summary", "Abstract", "Extra Items", "A Measurement"]
    assert wf.sheetnames[-2:] == ["Review", "Trace"]


def test_every_priced_formula_reproduces_the_engine(book):
    _, wf, wv = book
    assert _recalculate_all(wf, wv) > 40


def test_the_abstract_prices_each_item_with_formulas(book):
    result, wf, wv = book
    ws, values = wf["Abstract"], wv["Abstract"]
    header = _row(ws, 1, "SL No.")
    assert [c.value for c in ws[header]] == [
        "SL No.",
        "BOQ No.",
        "Description of work",
        "Unit",
        "Agreement qty",
        "Rate (Rs)",
        "Agreement amount (Rs)",
        "Block A (A)",
        "Block B (B)",
        "Measured qty",
        "Measured amount (Rs)",
        "Status",
        "Remark",
    ]
    assert ws.cell(header + 1, 3).value == "A. Agreement items"
    assert ws.cell(header + 2, 3).value == "Flooring"  # a heading row
    r = _row(ws, 2, "1")
    assert ws[f"G{r}"].value == f"=ROUND(E{r}*F{r},2)"
    assert values[f"G{r}"].value == pytest.approx(5406.60)  # 12 x 450.55
    assert ws[f"H{r}"].value.startswith("='A Measurement'!$H$")
    assert ws[f"J{r}"].value == f"=ROUND(SUM(H{r}:I{r}),3)"
    assert ws[f"K{r}"].value == f"=ROUND(J{r}*F{r},2)"
    assert values[f"K{r}"].value == pytest.approx(4956.05)  # 11.000 x 450.55
    q = _row(ws, 2, "Q1")
    assert ws.cell(q - 1, 3).value == "Materials"
    assert ws[f"D{q}"].value == "Quintal"
    total = _row(ws, 3, "Total of the agreement items")
    assert ws[f"G{total}"].value.startswith("=SUM(G")
    assert values[f"G{total}"].value == pytest.approx(18860.60)
    premium = total + 1
    assert ws[f"F{premium}"].value == 5
    assert ws[f"G{premium}"].value == f"=ROUND(G{total}*F{premium}/100,2)"
    cess = total + 2
    assert ws[f"G{cess}"].value == f"=ROUND(SUM(G{total}:G{premium})*F{cess}/100,2)"
    assert values[f"G{cess}"].value == pytest.approx(198.04)
    assert ws[f"M{cess}"].value == "Synthetic order 2"  # the charge's citation
    with_charges = _row(ws, 3, "Total with the charges")
    assert ws[f"G{with_charges}"].value == f"=SUM(G{total}:G{cess})"
    extra = _row(ws, 3, "The extra items with their charges (sheet Extra Items)")
    assert ws[f"K{extra}"].value.startswith("='Extra Items'!$J$")
    assert values[f"K{extra}"].value == pytest.approx(344.41)
    agreement_value = _row(ws, 3, "Value of the agreement (grand total, to 0 decimals)")
    assert ws[f"G{agreement_value}"].value == f"=ROUND(G{with_charges},0)"
    assert values[f"G{agreement_value}"].value == 20002
    measured = _row(ws, 3, "Measured work priced (grand total, to 0 decimals)")
    assert ws[f"K{measured}"].value == f"=ROUND(K{with_charges}+K{extra},0)"
    assert values[f"K{measured}"].value == 23435
    assert result.amounts.measured_grand_total == D("23435")


def test_the_extra_items_sheet(book):
    _, wf, wv = book
    ws, values = wf["Extra Items"], wv["Extra Items"]
    header = _row(ws, 1, "SL No.")
    assert [c.value for c in ws[header]] == [
        "SL No.",
        "BOQ No.",
        "Reference",
        "Description of work",
        "Unit",
        "Block A (A)",
        "Block B (B)",
        "Quantity",
        "Rate (Rs)",
        "Amount (Rs)",
        "Rate source",
        "Approval",
        "Status",
        "Remark",
    ]
    r = _row(ws, 2, "X1")
    assert ws[f"J{r}"].value == f"=ROUND(H{r}*I{r},2)"
    assert values[f"J{r}"].value == pytest.approx(341.00)  # 4 x 85.25
    assert ws[f"K{r}"].value == "Synthetic schedule of rates, item 1.1"
    total = _row(ws, 4, "Total of the extra items")
    cess = total + 1
    assert ws[f"J{cess}"].value == f"=ROUND(J{total}*I{cess}/100,2)"
    assert values[f"J{cess}"].value == pytest.approx(3.41)


def test_the_summary_and_review_state_the_amounts(book):
    _, wf, wv = book
    summary, values = wf["Summary"], wv["Summary"]
    facts = {summary.cell(r, 1).value: r for r in range(1, summary.max_row + 1)}
    assert summary.cell(facts["Amount rules"], 2).value == (
        "amounts to 2 decimals, charges to 2, the grand totals to 0 (india_pwd_default@0.10.0)"
    )
    assert summary.cell(facts["Agreement items"], 2).value == "3"
    assert summary.cell(facts["Extra items"], 2).value == "1"
    r = facts["Value of the agreement"]
    assert summary.cell(r, 2).value.startswith("=Abstract!$G$")
    assert values.cell(r, 2).value == 20002
    r = facts["Measured work priced"]
    assert summary.cell(r, 2).value.startswith("=Abstract!$K$")
    assert values.cell(r, 2).value == 23435
    review = wf["Review"]
    texts = [[c.value for c in row] for row in review.iter_rows()]
    flat = [v for row in texts for v in row if v]
    assert "4. Amount rules used" in flat
    rule_rows = {row[2]: row for row in texts if row[2] and str(row[2]).startswith("amounts.")}
    assert set(rule_rows) == {
        "amounts.item_decimals",
        "amounts.charge_decimals",
        "amounts.total_decimals",
    }
    assert rule_rows["amounts.total_decimals"][3] == "0"
    assert "nearest rupee" in rule_rows["amounts.total_decimals"][4]


def test_without_amount_rules_the_workbook_shows_no_amount(tmp_path):
    old = without_amount_rules()
    result = run(priced(), rule_sets=[old, old])
    out = write_estimate_workbook(result, tmp_path / "old.xlsx", generated_at=GENERATED_AT)
    wf, wv = openpyxl.load_workbook(out), openpyxl.load_workbook(out, data_only=True)
    _recalculate_all(wf, wv)
    ws = wf["Abstract"]
    r = _row(ws, 2, "1")
    assert (ws[f"G{r}"].value, ws[f"K{r}"].value) == ("-", "-")
    assert ws[f"F{r}"].value == pytest.approx(450.55)  # the rate is still shown
    measured = _row(ws, 3, "Measured work priced (grand total, to 0 decimals)")
    assert ws[f"K{measured}"].value == "-"
    summary = wf["Summary"]
    facts = {summary.cell(r, 1).value: r for r in range(1, summary.max_row + 1)}
    assert summary.cell(facts["Measured work priced"], 2).value == (
        "not worked out: see the Review sheet"
    )
    review = [c.value for row in wf["Review"].iter_rows() for c in row if c.value]
    assert "AMOUNT_RULES_MISSING" in review


def test_a_missing_rate_and_an_unpriced_item_in_the_workbook(tmp_path):
    agreement = [row for row in AGREEMENT if row.get("code") != "2"]
    agreement = [dict(row) for row in agreement]
    del agreement[1]["rate"]  # item 1
    result = run(priced(agreement=agreement))
    out = write_estimate_workbook(result, tmp_path / "gaps.xlsx", generated_at=GENERATED_AT)
    wf, wv = openpyxl.load_workbook(out), openpyxl.load_workbook(out, data_only=True)
    _recalculate_all(wf, wv)
    ws = wf["Abstract"]
    r = _row(ws, 2, "1")
    assert (ws[f"F{r}"].value, ws[f"G{r}"].value, ws[f"K{r}"].value) == ("not given", "-", "-")
    assert ws[f"L{r}"].value == "MISSING_INFO"
    unpriced = _row(ws, 2, "2")
    assert ws.cell(unpriced - 1, 3).value.startswith("Measured, with no rate")
    assert ws[f"J{unpriced}"].value == f"=ROUND(SUM(H{unpriced}:I{unpriced}),3)"
    assert ws[f"K{unpriced}"].value == "-"
    # The totals add up the amounts known: Q1 alone, 10 x 715.4 = 7154.00 and
    # 12.500 x 715.4 = 8942.50.
    total = _row(ws, 3, "Total of the agreement items")
    assert wv["Abstract"][f"G{total}"].value == pytest.approx(7154.00)
    assert wv["Abstract"][f"K{total}"].value == pytest.approx(8942.50)
    assert ws[f"L{total}"].value == "MISSING_INFO"


def test_charge_rows_state_the_worse_of_the_agreement_and_measured_status(tmp_path):
    """Regression: the charge rows and the total with the charges said the measured status
    (CALCULATED) over the fill of the worse agreement status (MISSING_INFO)."""
    agreement = [dict(row) for row in AGREEMENT]
    del agreement[1]["qty"]  # item 1: AGREEMENT_QTY_MISSING; every block measures it fully
    result = run(priced(agreement=agreement))
    section = result.amounts.agreement
    assert (section.agreement_status, section.measured_status) == (
        Status.MISSING_INFO,
        Status.CALCULATED,
    )
    out = write_estimate_workbook(result, tmp_path / "qty.xlsx", generated_at=GENERATED_AT)
    ws = openpyxl.load_workbook(out)["Abstract"]
    total = _row(ws, 3, "Total of the agreement items")
    with_charges = _row(ws, 3, "Total with the charges")
    rows = [total + 1, total + 2, with_charges]  # premium, cess, total with the charges
    assert [ws[f"L{r}"].value for r in rows] == ["MISSING_INFO"] * 3
    missing_fill = "F8CBAD"
    assert all(ws[f"L{r}"].fill.fgColor.rgb.endswith(missing_fill) for r in rows)
    # Each amount keeps its own column's fill: the agreement's missing, the measured's not.
    for r in (total, total + 1, total + 2, with_charges):
        assert ws[f"G{r}"].fill.fgColor.rgb.endswith(missing_fill), r
        assert not ws[f"K{r}"].fill.fgColor.rgb.endswith(missing_fill), r
    # The value of the agreement is missing information too; the measured work priced is not.
    value = _row(ws, 3, "Value of the agreement (grand total, to 0 decimals)")
    measured = _row(ws, 3, "Measured work priced (grand total, to 0 decimals)")
    assert (ws[f"L{value}"].value, ws[f"L{measured}"].value) == ("MISSING_INFO", "CALCULATED")
    assert ws[f"G{value}"].fill.fgColor.rgb.endswith(missing_fill)


def test_an_unpriced_estimate_keeps_its_abstract_of_quantities(tmp_path):
    result = run(priced(agreement=[], extra=[], charges={}))
    out = write_estimate_workbook(result, tmp_path / "plain.xlsx", generated_at=GENERATED_AT)
    wf = openpyxl.load_workbook(out)
    assert "Extra Items" not in wf.sheetnames
    assert wf["Abstract"]["A2"].value == "Abstract of Quantities - all blocks"
    review = [c.value for row in wf["Review"].iter_rows() for c in row if c.value]
    assert "4. Amount rules used" not in review


# ------------------------------------------------------------------------------------------
# The example and the command line


def test_the_priced_example_prices_every_item(tmp_path):
    est, sha256, blocks = load_estimate(EXAMPLE)
    result = run_estimate(est, blocks, input_sha256=sha256)
    # Its bills are compared with the agreement; no original sanction is entered (an INFO).
    assert [i.code for i in result.issues] == ["ORIGINAL_MISSING"]
    a = result.amounts
    assert a.unpriced == []
    assert len(a.agreement.lines) == 29 and len(a.extra.lines) == 2
    # EW-1: agreement 99.2 x 245.50 = 24353.60.
    first = a.agreement.lines[0]
    assert (first.code, first.agreement_amount) == ("EW-1", D("24353.60"))
    # The grand totals are rounded to the rupee.
    assert a.agreement_grand_total == a.agreement_grand_total.quantize(D(1))
    out = write_estimate_workbook(result, tmp_path / "example.xlsx", generated_at=GENERATED_AT)
    wf, wv = openpyxl.load_workbook(out), openpyxl.load_workbook(out, data_only=True)
    assert _recalculate_all(wf, wv) > 900


def test_the_command_line_prints_the_amounts(tmp_path, capsys):
    code = main(["estimate", str(EXAMPLE), "-o", str(tmp_path / "e.xlsx")])
    assert code == 0
    printed = capsys.readouterr().out
    assert "Amounts (india_pwd_default@0.10.0: items to 2 decimals" in printed
    assert "Agreement items: 29" in printed
    assert "Value of the agreement" in printed


def test_a_model_file_is_still_a_project_model():
    # The estimate's contract data never enters a block's model.
    assert "agreement" not in ProjectModel.model_fields


def test_an_agreement_item_with_a_review_note_needs_review_until_it_is_cleared():
    noted = [dict(row) for row in AGREEMENT]
    noted[1]["review_note"] = "Imported from row 4: the file's amount differs."
    result = run(priced(agreement=noted))
    assert (Severity.WARNING, "AGREEMENT_REVIEW_NOTE", ["1"]) in codes(result)
    one = lines(result)["1"]
    # The figures are still the engine's: 12 x 450.55 = 5406.60; 11.000 x 450.55 = 4956.05.
    assert (one.agreement_amount, one.measured_amount) == (D("5406.60"), D("4956.05"))
    assert one.review_note == "Imported from row 4: the file's amount differs."
    assert one.agreement_status == one.measured_status == one.status == Status.NEEDS_REVIEW
    assert result.amounts.agreement.agreement_status == Status.NEEDS_REVIEW
    assert result.amounts.agreement_grand_status == Status.NEEDS_REVIEW
    # Cleared, the item is priced as before.
    noted[1].pop("review_note")
    assert lines(run(priced(agreement=noted)))["1"].status == Status.CALCULATED


def test_a_heading_has_no_review_note():
    with pytest.raises(ValidationError, match="review note"):
        Estimate.model_validate(
            {
                "blocks": [{"id": "A", "model": "A.yaml"}],
                "agreement": [{"heading": "Flooring", "review_note": "check"}],
            }
        )


def test_an_imported_amount_is_checked_against_the_estimates_rounding():
    amounts = rules().amounts
    assert amounts is not None
    # 1250.50 x 98.20 = 122799.100 -> 122799.10; 99.2 x 245.5 = 24353.60.
    assert imported_amount(D("1250.50"), D("98.20"), amounts) == D("122799.10")
    assert imported_amount(D("99.2"), D("245.5"), amounts) == D("24353.60")
    # Half up, as Excel's ROUND: 0.125 x 1 = 0.125 -> 0.13; 2.345 x 1 = 2.345 -> 2.35.
    assert imported_amount(D("0.125"), D("1"), amounts) == D("0.13")
    assert imported_amount(D("2.345"), D("1"), amounts) == D("2.35")


def test_the_review_note_is_written_beside_the_item(tmp_path):
    noted = [dict(row) for row in AGREEMENT]
    noted[1]["review_note"] = "Check the rate."
    path = tmp_path / "noted.xlsx"
    write_estimate_workbook(run(priced(agreement=noted)), path, generated_at=GENERATED_AT)
    ws = openpyxl.load_workbook(path)["Abstract"]
    found = [
        c.value for row in ws.iter_rows() for c in row if c.value == "To check: Check the rate."
    ]
    assert found == ["To check: Check the rate."]
