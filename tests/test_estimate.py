"""An estimate of several blocks: each block measured on its own, the item totals added up by
BOQ code, and one workbook of all blocks whose formulas reproduce the engine. Synthetic data."""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest
import yaml
from pydantic import ValidationError

from buildmetric.cli import main
from buildmetric.excel import estimate_sheet_names, write_estimate_workbook
from buildmetric.excel.names import MAX_PREFIX, SheetNames, block_prefixes, sheet_ref
from buildmetric.inputs import load_estimate
from buildmetric.model.enums import Severity, Status
from buildmetric.model.estimate import Estimate
from buildmetric.rules import RuleSet
from buildmetric.takeoff import combine_blocks, run_estimate
from tests.helpers import item, make_model, room, rules
from tests.workbook_check import excel_eval

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample_estimate.yaml"
GENERATED_AT = datetime(2026, 12, 9, 10, 0)


def estimate(*blocks: str, **info) -> Estimate:
    return Estimate.model_validate(
        {
            "info": {"name_of_work": "Synthetic campus", **info},
            "blocks": [{"id": b, "name": f"Block {b}", "model": f"{b}.yaml"} for b in blocks],
        }
    )


def floor_item(code: str, finish: str, **kw):
    return item(code, "flooring", finish=finish, **kw)


def pit(code: str, unit: str, length: int, breadth: int, height: int | None = None, **kw):
    """A manual item of one line: 1 x L x B (x H)."""
    line = {"description": "Pit", "level": "GF", "nos": 1, "length_mm": length}
    line |= {"breadth_mm": breadth} | ({"height_mm": height} if height else {})
    return item(code, "manual", unit, extra_lines=[line], **kw)


# Block A: one room 3600 x 3200 in vitrified tiles.
BLOCK_A = make_model(
    rooms=[room("A-R1", 3600, 3200, finishes={"flooring": "vit"})],
    items=[floor_item("1", "vit")],
)
# Block B: two rooms 4000 x 3000 in vitrified tiles, one 2500 x 2000 in kota stone.
BLOCK_B = make_model(
    rooms=[
        room("B-R1", 4000, 3000, count=2, finishes={"flooring": "vit"}),
        room("B-R2", 2500, 2000, name="Store", finishes={"flooring": "kota"}),
    ],
    items=[floor_item("1", "vit"), floor_item("2", "kota")],
)


def run(*models, rule_sets=None, ids=None):
    ids = ids or [chr(ord("A") + i) for i in range(len(models))]
    rule_sets = rule_sets or [rules()] * len(models)
    inputs = {i: (m, r, None) for i, m, r in zip(ids, models, rule_sets, strict=True)}
    return run_estimate(estimate(*ids), inputs)


def by_code(result):
    return {i.code: i for i in result.items}


# ------------------------------------------------------------------------------------------
# The engine


def test_blocks_add_up_by_boq_code():
    result = run(BLOCK_A, BLOCK_B)
    items = by_code(result)
    assert list(items) == ["1", "2"]  # first block's items first, then the new ones
    # Item 1: A 1 x 3.6 x 3.2 = 11.520; B 2 x 4.0 x 3.0 = 24.000; estimate 35.520.
    assert items["1"].block_totals == {"A": D("11.520"), "B": D("24.000")}
    assert items["1"].total == D("35.520")
    # Item 2 only in B: 1 x 2.5 x 2.0 = 5.000.
    assert items["2"].block_totals == {"B": D("5.000")}
    assert items["2"].total == D("5.000")
    assert items["1"].status == items["2"].status == Status.CALCULATED
    assert result.issues == []
    # Each block keeps its own takeoff, numbered from ML-00001.
    assert [b.id for b in result.blocks] == ["A", "B"]
    assert next(ln.id for ln in result.blocks[1].result.all_lines()) == "ML-00001"


def test_the_estimate_adds_the_blocks_rounded_totals():
    # Each block: 1.0005 x 1.0 x 1.0 = 1.0005 m2, rounded half up to 1.001. The estimate adds
    # the blocks' rounded totals: 1.001 + 1.001 = 2.002 (it would be 2.001 from 2 x 1.0005).
    slab = {"description": "Slab", "level": "GF", "nos": "1.0005", "length_mm": 1000}
    slab |= {"breadth_mm": 1000}
    model = make_model(items=[item("7", "manual", "Sqm", extra_lines=[slab])])
    result = run(model, model)
    assert by_code(result)["7"].block_totals == {"A": D("1.001"), "B": D("1.001")}
    assert by_code(result)["7"].total == D("2.002")


def test_an_item_in_different_units_has_no_estimate_total():
    a = make_model(items=[pit("9", "Cum", 2000, 1000, 500)])  # 1 x 2 x 1 x 0.5 = 1.000 Cum
    b = make_model(items=[pit("9", "Sqm", 2000, 1500)])  # 1 x 2 x 1.5 = 3.000 Sqm
    result = run(a, b)
    nine = by_code(result)["9"]
    assert nine.block_totals == {"A": D("1.000"), "B": D("3.000")}
    assert nine.total is None
    assert nine.status == Status.NEEDS_REVIEW
    [issue] = result.issues
    assert (issue.severity, issue.code, issue.entities) == (
        Severity.ERROR,
        "BLOCK_ITEM_UNIT_DIFFERS",
        ["9"],
    )
    assert "Cum in A, Sqm in B" in issue.message


def test_another_description_is_a_warning_and_the_first_is_kept():
    b = make_model(
        rooms=[room("B-R1", 4000, 3000, finishes={"flooring": "vit"})],
        items=[floor_item("1", "vit", description="Vitrified tiles (another wording)")],
    )
    result = run(BLOCK_A, b)
    [issue] = result.issues
    assert (issue.severity, issue.code) == (Severity.WARNING, "BLOCK_ITEM_DESCRIPTION_DIFFERS")
    assert "described otherwise in B than in A" in issue.message
    assert by_code(result)["1"].description == "Synthetic item 1"
    assert by_code(result)["1"].total == D("23.520")  # 11.520 + 1 x 4.0 x 3.0
    # Spacing alone is no difference.
    spaced = make_model(
        rooms=[room("B-R1", 4000, 3000, finishes={"flooring": "vit"})],
        items=[floor_item("1", "vit", description="Synthetic   item\n1")],
    )
    assert run(BLOCK_A, spaced).issues == []


def test_blocks_measured_by_other_rules_are_an_error_and_every_total_needs_review():
    two_places = rules({"rounding.quantity_decimals": 2})
    result = run(BLOCK_A, BLOCK_B, rule_sets=[rules(), two_places])
    [issue] = result.issues
    assert (issue.severity, issue.code, issue.entities) == (
        Severity.ERROR,
        "BLOCK_RULESETS_DIFFER",
        ["A", "B"],
    )
    # Still added up (each block by its own rules: B to 2 places): 11.520 + 24.00.
    assert by_code(result)["1"].total == D("35.520")
    assert {i.status for i in result.items} == {Status.NEEDS_REVIEW}


def test_the_same_rules_confirmed_in_one_block_only_are_not_an_error():
    confirmed = rules().confirmed("A. Engineer", date(2026, 12, 9))
    result = run(BLOCK_A, BLOCK_B, rule_sets=[confirmed, rules()])
    assert result.issues == []
    assert not result.rules_confirmed
    assert run(BLOCK_A, BLOCK_B, rule_sets=[confirmed, confirmed]).rules_confirmed


def test_a_block_on_a_rule_set_older_than_a_rule_block_adds_up_with_the_others():
    """A project kept with a 0.7.0 rule set (no external_paint rules) and one on the preset
    measure alike: no BLOCK_RULESETS_DIFFER, and the same totals as both on the preset."""
    data = rules().model_dump(mode="json")
    del data["external_paint"]
    data["citations"] = {
        ref: text
        for ref, text in data["citations"].items()
        if not ref.startswith("external_paint.")
    }
    older = RuleSet.model_validate(data)
    mixed = run(BLOCK_A, BLOCK_B, rule_sets=[older, rules()])
    assert mixed.issues == []
    same = run(BLOCK_A, BLOCK_B)
    assert [(i.code, i.total) for i in mixed.items] == [(i.code, i.total) for i in same.items]


def test_a_block_without_a_model_is_an_error():
    with pytest.raises(ValueError, match="no building model given for block"):
        run_estimate(estimate("A", "B"), {"A": (BLOCK_A, rules(), None)})


def test_blocks_measured_elsewhere_are_combined_in_the_estimates_order():
    # The app measures each block itself (and applies its review), then combines them.
    measured = run(BLOCK_A, BLOCK_B).blocks
    again = combine_blocks(estimate("A", "B"), measured)
    assert by_code(again)["1"].total == D("35.520")  # 11.520 + 24.000, as run_estimate
    with pytest.raises(ValueError, match="are not the estimate's"):
        combine_blocks(estimate("A", "B"), list(reversed(measured)))
    with pytest.raises(ValueError, match="are not the estimate's"):
        combine_blocks(estimate("A", "B"), measured[:1])


# ------------------------------------------------------------------------------------------
# The estimate file


@pytest.mark.parametrize(
    ("block_id", "message"),
    [
        ("A/B", "Excel does not allow"),
        ("Wing [1]", "Excel does not allow"),
        ("'Quoted", "must not begin with a quote"),
        (" A", "begin or end with a space"),
        ("", "must not be empty"),
        ("X" * 32, "longer than 31"),
    ],
)
def test_block_ids_must_make_sheet_names(block_id, message):
    with pytest.raises(ValidationError, match=message):
        Estimate.model_validate(
            {"info": {"name_of_work": "W"}, "blocks": [{"id": block_id, "name": "B", "model": "b"}]}
        )


def test_block_ids_differ_beyond_case_and_name_one_source():
    with pytest.raises(ValidationError, match="Excel ignores case"):
        estimate("Hostel", "HOSTEL")
    base = {"info": {"name_of_work": "W"}}
    with pytest.raises(ValidationError, match="either 'model'"):
        Estimate.model_validate(base | {"blocks": [{"id": "A", "name": "A"}]})
    with pytest.raises(ValidationError, match="either 'model'"):
        Estimate.model_validate(
            base | {"blocks": [{"id": "A", "name": "A", "model": "a.yaml", "project": "p1"}]}
        )
    with pytest.raises(ValidationError, match="only one block"):
        Estimate.model_validate(
            base
            | {
                "blocks": [
                    {"id": "A", "name": "A", "project": "p1"},
                    {"id": "B", "name": "B", "project": "p1"},
                ]
            }
        )
    with pytest.raises(ValidationError, match="Extra inputs"):
        Estimate.model_validate(base | {"blocks": [{"id": "A", "name": "A", "modle": "a"}]})


def test_the_example_reads_its_blocks_relative_to_itself():
    est, sha256, blocks = load_estimate(EXAMPLE)
    assert [b.id for b in est.blocks] == ["HOSTEL", "ANNEXE", "FRAME"]
    assert len(sha256) == 64
    assert {i: (m.project.building, r.ref) for i, (m, r, _) in blocks.items()} == {
        "HOSTEL": ("Hostel Block", "india_pwd_default@0.10.0"),
        "ANNEXE": ("Annexe Block", "india_pwd_default@0.10.0"),
        "FRAME": ("Frame Block", "india_pwd_default@0.10.0"),
    }


def test_a_block_rule_set_file_is_read_relative_to_its_model(tmp_path):
    (tmp_path / "blocks").mkdir()
    rules_file = tmp_path / "blocks" / "two.yaml"
    rules_file.write_text(
        yaml.safe_dump(rules({"rounding.quantity_decimals": 2}).model_dump(mode="json")),
        encoding="utf-8",
    )
    data = BLOCK_A.model_dump(mode="json") | {"ruleset": "two.yaml"}
    (tmp_path / "blocks" / "a.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    est = {
        "info": {"name_of_work": "W"},
        "blocks": [{"id": "A", "name": "A", "model": "blocks/a.yaml"}],
    }
    (tmp_path / "est.yaml").write_text(yaml.safe_dump(est), encoding="utf-8")
    _, _, blocks = load_estimate(tmp_path / "est.yaml")
    assert blocks["A"][1].rounding.quantity_decimals == 2
    # --rules overrides every block's.
    _, _, blocks = load_estimate(tmp_path / "est.yaml", "india_pwd_default")
    assert blocks["A"][1].rounding.quantity_decimals == 3


# ------------------------------------------------------------------------------------------
# Sheet names


def test_sheet_refs_are_bare_where_excel_allows_and_quoted_otherwise():
    assert sheet_ref("Measurement") == "Measurement"
    assert sheet_ref("BBS") == "BBS"
    assert sheet_ref("A Measurement") == "'A Measurement'"
    assert sheet_ref("O'Hara BBS") == "'O''Hara BBS'"
    assert sheet_ref("A1") == "'A1'"  # a cell reference
    assert sheet_ref("R2C3") == "'R2C3'"
    assert sheet_ref("2B") == "'2B'"  # begins with a digit
    assert sheet_ref("H~2 Abstract") == "'H~2 Abstract'"


def test_block_prefixes_are_cut_and_told_apart():
    long_ids = ["Hostel Block North Wing", "Hostel Block North Annex", "hostel block north"]
    prefixes = block_prefixes(long_ids, reserved=("Summary", "Abstract", "Review", "Trace"))
    assert MAX_PREFIX == 16  # 31 - len(" Steel Abstract")
    assert prefixes == {
        "Hostel Block North Wing": "Hostel Block Nor",
        "Hostel Block North Annex": "Hostel Block N~2",
        # Excel ignores case: "hostel block n~2" would be the second's.
        "hostel block north": "hostel block n~3",
    }
    for prefix in prefixes.values():
        assert all(len(name) <= 31 for name in vars(SheetNames.for_prefix(prefix)).values())


def test_a_prefix_clashing_with_another_blocks_sheet_is_told_apart():
    # Block "A Steel" would name its Abstract "A Steel Abstract": block A's steel abstract.
    assert block_prefixes(["A", "A Steel"]) == {"A": "A", "A Steel": "A Steel~2"}
    assert block_prefixes(["A Steel", "A"]) == {"A Steel": "A Steel", "A": "A~2"}
    # The same ids give the same prefixes, run after run.
    assert block_prefixes(["X", "x y"]) == block_prefixes(["X", "x y"])


# ------------------------------------------------------------------------------------------
# The workbook


@pytest.fixture(scope="module")
def example():
    est, sha256, blocks = load_estimate(EXAMPLE)
    return run_estimate(est, blocks, input_sha256=sha256)


@pytest.fixture(scope="module")
def example_book(example, tmp_path_factory):
    out = tmp_path_factory.mktemp("estimate") / "estimate.xlsx"
    write_estimate_workbook(example, out, generated_at=GENERATED_AT)
    return out, openpyxl.load_workbook(out), openpyxl.load_workbook(out, data_only=True)


def test_the_workbook_has_the_estimates_sheets_then_each_blocks(example, example_book):
    _, wf, _ = example_book
    assert (
        wf.sheetnames
        == list(estimate_sheet_names(example))
        == [
            "Summary",
            "Abstract",
            "HOSTEL Measurement",
            "HOSTEL Abstract",
            "HOSTEL Schedules",
            "ANNEXE Measurement",
            "ANNEXE Abstract",
            "ANNEXE Schedules",
            "FRAME Measurement",
            "FRAME Abstract",
            "FRAME BBS",
            "FRAME Steel Abstract",
            "FRAME Schedules",
            "Review",
            "Trace",
        ]
    )


def _recalculate_all(wf, wv) -> int:
    """Every formula of every sheet, recalculated from the cached cells, against its cache."""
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


def test_every_formula_of_every_sheet_reproduces_its_cached_value(example_book):
    _, wf, wv = example_book
    assert _recalculate_all(wf, wv) > 500


def _abstract_rows(wf):
    ws = wf["Abstract"]
    return {ws.cell(r, 2).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}


def test_the_abstract_links_each_blocks_rounded_item_total(example, example_book):
    _, wf, wv = example_book
    ws, values = wf["Abstract"], wv["Abstract"]
    header = [c.value for c in ws[_abstract_rows(wf)["BOQ No."]]]
    assert header == [
        "SL No.",
        "BOQ No.",
        "Description of work",
        "Unit",
        "Hostel block (HOSTEL)",
        "Annexe block (ANNEXE)",
        "Frame block (FRAME)",
        "Total",
        "Status",
    ]
    rows = _abstract_rows(wf)
    for est_item in example.items:
        r = rows[est_item.code]
        for col, block in enumerate(example.blocks, start=5):
            formula, cached = ws.cell(r, col).value, values.cell(r, col).value
            if block.id not in est_item.block_totals:
                assert formula is None and cached is None
                continue
            # A link to the block's own "Total Qty." cell, which holds its rounded total.
            sheet, cell = formula[1:].rsplit("!", 1)
            assert sheet == sheet_ref(f"{block.id} Measurement")
            total_cell = wv[f"{block.id} Measurement"][cell.replace("$", "")]
            assert D(str(total_cell.value)) == D(str(cached)) == est_item.block_totals[block.id]
        assert ws.cell(r, 8).value == f"=ROUND(SUM(E{r}:G{r}),3)"
        assert D(str(values.cell(r, 8).value)) == est_item.total
        assert values.cell(r, 9).value == est_item.status.value
    # Items 1 and 5 are in the hostel and the annexe (worked out by each block's own sheets).
    one = by_code(example)["1"]
    assert one.total == one.block_totals["HOSTEL"] + one.block_totals["ANNEXE"]


def test_each_block_sheet_is_the_blocks_own_and_quotes_its_sheets(example_book):
    _, wf, _ = example_book
    # The frame block's steel abstract sums its own measurement sheet's steel lines.
    steel = wf["FRAME Steel Abstract"]
    formulas = [c.value for row in steel.iter_rows() for c in row if isinstance(c.value, str)]
    assert any(f.startswith("=SUMIFS('FRAME Measurement'!$H:$H,") for f in formulas)
    assert any(f.startswith("='FRAME BBS'!$") for f in formulas)
    abstract = wf["HOSTEL Abstract"]
    formulas = [c.value for row in abstract.iter_rows() for c in row if isinstance(c.value, str)]
    assert any(f.startswith("=SUMPRODUCT(EXACT('HOSTEL Measurement'!$M$") for f in formulas)
    assert not any("(Measurement!" in f or ",Measurement!" in f for f in formulas)


def _texts(ws) -> list[str]:
    return [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]


def test_summary_and_review_say_which_blocks_rules_are_not_confirmed(tmp_path):
    confirmed = rules().confirmed("A. Engineer", date(2026, 12, 9))
    result = run(BLOCK_A, BLOCK_B, rule_sets=[confirmed, rules()])
    out = tmp_path / "e.xlsx"
    write_estimate_workbook(result, out, generated_at=GENERATED_AT)
    wv = openpyxl.load_workbook(out, data_only=True)
    banner = (
        "Not confirmed: rule set india_pwd_default@0.10.0 is DRAFT_UNCONFIRMED in block(s) B. "
        "Measurement conventions must be confirmed by the engineer-in-charge. See the Review "
        "sheet."
    )
    for name in ("Summary", "Abstract", "Review", "Trace"):
        assert wv[name]["A3"].value == banner, name
    summary = _texts(wv["Summary"])
    assert (
        "A: india_pwd_default@0.10.0 (CONFIRMED by A. Engineer on 2026-12-09); "
        "B: india_pwd_default@0.10.0 (DRAFT_UNCONFIRMED)"
    ) in summary
    review = _texts(wv["Review"])
    # Each block's own warning, under its block; each rule set once, with its blocks.
    assert "RULESET_UNCONFIRMED" in review
    assert "A: india_pwd_default@0.10.0 (CONFIRMED by A. Engineer on 2026-12-09)" in review
    assert "B: india_pwd_default@0.10.0 (DRAFT_UNCONFIRMED)" in review
    # Block A's own sheets carry no warning; block B's do.
    assert wv["A Measurement"]["A3"].value is None
    assert wv["B Measurement"]["A3"].value.startswith("Rule set india_pwd_default@0.10.0 is DRAFT")
    # All confirmed: no warning anywhere.
    out2 = tmp_path / "e2.xlsx"
    both = run(BLOCK_A, BLOCK_B, rule_sets=[confirmed, confirmed])
    write_estimate_workbook(both, out2, generated_at=GENERATED_AT)
    wv2 = openpyxl.load_workbook(out2, data_only=True)
    assert wv2["Summary"]["A3"].value is None


def test_review_and_trace_name_the_block_of_each_row(tmp_path):
    a = make_model(items=[pit("9", "Cum", 2000, 1000, 500)])
    b = make_model(items=[pit("9", "Sqm", 2000, 1500)])
    result = run(a, b)
    out = tmp_path / "e.xlsx"
    write_estimate_workbook(result, out, generated_at=GENERATED_AT)
    wv = openpyxl.load_workbook(out, data_only=True)
    review = wv["Review"]
    rows = [[c.value for c in row][:5] for row in review.iter_rows()]
    assert ["Block", "Severity", "Code", "Message", "Entities"] in rows
    # The estimate's own error first, then each block's warnings.
    errors = [r for r in rows if r[1] == "ERROR"]
    assert [r[0] for r in errors] == ["Estimate"] and errors[0][2] == "BLOCK_ITEM_UNIT_DIFFERS"
    assert {r[0] for r in rows if r[2] == "RULESET_UNCONFIRMED"} == {"A", "B"}
    trace = wv["Trace"]
    header = [c.value for c in trace[5]]  # below the title, subtitle and warning rows
    assert header[:3] == ["Block", "Ref", "BOQ No."]
    lines = [(row[0].value, row[1].value) for row in trace.iter_rows(min_row=6)]
    assert lines == [("A", "ML-00001"), ("B", "ML-00001")]
    # The Summary's Blocks table: no review applied on the command line.
    summary = [[c.value for c in row] for row in wv["Summary"].iter_rows()]
    header = next(r for r in summary if r[0] == "Block" and "Verified" in r)
    a_row = dict(zip(header, summary[summary.index(header) + 1], strict=False))
    assert (a_row["Block"], a_row["Verified"], a_row["Verifications lapsed"]) == (
        "A",
        0,
        "(no review)",
    )
    assert next(r[:2] for r in summary if r[0] == "Lines verified") == ["Lines verified", "0"]
    # The item that cannot be added up says so in the Abstract.
    abstract = wv["Abstract"]
    r = _abstract_rows(openpyxl.load_workbook(out))["9"]
    assert abstract.cell(r, 7).value == "UNITS DIFFER"
    assert abstract.cell(r, 8).value == "NEEDS_REVIEW"


def test_long_and_quoted_block_ids_make_valid_linked_sheets(tmp_path):
    ids = ["O'Hara Wing", "Hostel Block North Wing", "Hostel Block North Annex"]
    result = run(BLOCK_A, BLOCK_B, BLOCK_B, ids=ids)
    out = tmp_path / "e.xlsx"
    write_estimate_workbook(result, out, generated_at=GENERATED_AT)
    wf = openpyxl.load_workbook(out)
    wv = openpyxl.load_workbook(out, data_only=True)
    assert wf.sheetnames[2:5] == [
        "O'Hara Wing Measurement",
        "O'Hara Wing Abstract",
        "O'Hara Wing Schedules",
    ]
    assert "Hostel Block Nor Measurement" in wf.sheetnames
    assert "Hostel Block N~2 Measurement" in wf.sheetnames
    assert all(len(name) <= 31 for name in wf.sheetnames)
    r = _abstract_rows(wf)["1"]
    assert wf["Abstract"].cell(r, 5).value.startswith("='O''Hara Wing Measurement'!$H$")
    assert wf["Abstract"].cell(r, 7).value.startswith("='Hostel Block N~2 Measurement'!$H$")
    # 11.520 + 24.000 + 24.000
    assert wv["Abstract"].cell(r, 8).value == pytest.approx(59.52)
    assert _recalculate_all(wf, wv) > 10


# ------------------------------------------------------------------------------------------
# The command line


def test_the_estimate_command_writes_the_workbook_and_json(tmp_path, capsys):
    out, js = tmp_path / "e.xlsx", tmp_path / "e.json"
    code = main(["estimate", str(EXAMPLE), "-o", str(out), "--json", str(js)])
    assert code == 0
    printed = capsys.readouterr().out
    assert "Block HOSTEL (Hostel block): rule set india_pwd_default@0.10.0" in printed
    assert "HOSTEL        ANNEXE         FRAME         Total" in printed
    assert out.is_file() and js.is_file()
    assert openpyxl.load_workbook(out).sheetnames[:3] == [
        "Summary",
        "Abstract",
        "HOSTEL Measurement",
    ]


def test_check_reads_an_estimate_and_strict_fails_on_errors(tmp_path, capsys):
    assert main(["check", str(EXAMPLE)]) == 0
    assert "Estimate issues: 0 error(s)" in capsys.readouterr().out
    # The hostel has a tag missing from its schedule (an ERROR): --strict fails.
    out = tmp_path / "e.xlsx"
    assert main(["estimate", str(EXAMPLE), "-o", str(out), "--strict"]) == 2


def test_estimate_input_errors(tmp_path, capsys):
    missing = tmp_path / "est.yaml"
    missing.write_text(
        yaml.safe_dump(
            {
                "info": {"name_of_work": "W"},
                "blocks": [{"id": "A", "name": "A", "model": "no.yaml"}],
            }
        ),
        encoding="utf-8",
    )
    assert main(["estimate", str(missing), "-o", str(tmp_path / "x.xlsx")]) == 1
    assert "file not found" in capsys.readouterr().err
    app = tmp_path / "app.yaml"
    app.write_text(
        yaml.safe_dump(
            {"info": {"name_of_work": "W"}, "blocks": [{"id": "A", "name": "A", "project": "p1"}]}
        ),
        encoding="utf-8",
    )
    assert main(["check", str(app)]) == 1
    assert "the command line reads each block from a building model file" in (
        capsys.readouterr().err
    )
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump({"project": {"name_of_work": "W"}}), encoding="utf-8")
    broken = tmp_path / "broken.yaml"
    broken.write_text(
        yaml.safe_dump(
            {
                "info": {"name_of_work": "W"},
                "blocks": [{"id": "B", "name": "B", "model": "bad.yaml"}],
            }
        ),
        encoding="utf-8",
    )
    assert main(["check", str(broken)]) == 1
    assert "block B (" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------
# LibreOffice recalculates the workbook itself (when it is installed)

_RECALC_ALWAYS = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry"
 xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" \
oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="ODFRecalcMode" \
oor:op="fuse"><value>0</value></prop></item>
</oor:items>
"""


def _soffice() -> str | None:
    found = os.environ.get("BUILDMETRIC_SOFFICE") or shutil.which("soffice")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/usr/bin/libreoffice",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


@pytest.mark.skipif(_soffice() is None, reason="LibreOffice (soffice) is not installed")
def test_libreoffice_recalculates_the_multi_block_workbook(example_book, tmp_path):
    original, wf, wv = example_book
    # Without any cached value (openpyxl writes the formulas alone), what LibreOffice shows is
    # what it computed itself.
    stripped = tmp_path / "in" / "estimate.xlsx"
    stripped.parent.mkdir()
    openpyxl.load_workbook(original).save(stripped)
    profile = tmp_path / "profile"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(_RECALC_ALWAYS, encoding="utf-8")
    out = tmp_path / "out"
    subprocess.run(
        [
            _soffice(),
            f"-env:UserInstallation={profile.as_uri()}",
            "--headless",
            "--norestore",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(out),
            str(stripped),
        ],
        check=True,
        capture_output=True,
        timeout=300,
    )
    got = openpyxl.load_workbook(out / "estimate.xlsx", data_only=True)
    checked = 0
    for ws in wf.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    want = wv[ws.title][cell.coordinate].value
                    value = got[ws.title][cell.coordinate].value
                    assert value == pytest.approx(want, abs=1e-9), (ws.title, cell.coordinate)
                    checked += 1
    assert checked > 500
