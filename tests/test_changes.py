"""Baselines and the takeoff's changes since one: stable line keys, one-to-one pairing, the
differences (hand-calculated), verifications that lapsed, and the Changes sheet whose formulas
reproduce the engine. Synthetic data."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest
import yaml
from pydantic import ValidationError

from buildmetric.app.review import apply_review, fingerprint
from buildmetric.cli import main
from buildmetric.excel import (
    estimate_sheet_names,
    sheet_names,
    write_estimate_workbook,
    write_workbook,
)
from buildmetric.model.changes import Baseline
from buildmetric.model.enums import Severity, Status
from buildmetric.takeoff import run_takeoff
from buildmetric.takeoff.changes import compare, freeze, line_keys
from tests.helpers import item, make_model, room, rules
from tests.test_estimate import BLOCK_A, BLOCK_B, floor_item, pit
from tests.test_estimate import run as run_blocks
from tests.workbook_check import excel_eval

WHEN = datetime(2026, 12, 9, 10, 0)


def vit(id: str, length: int, breadth: int, name: str, **kw):
    return room(id, length, breadth, name=name, finishes={"flooring": "vit"}, **kw)


# Before: R1 Hall 3600 x 3200 = 11.520; R2 Store, 2 x 4000 x 3000 = 24.000; total 35.520.
BEFORE = make_model(
    rooms=[vit("R1", 3600, 3200, "Hall"), vit("R2", 4000, 3000, "Store", count=2)],
    items=[floor_item("1", "vit")],
)
# After: R1 3800 x 3200 = 12.160; R2 gone; R3 Office 2500 x 2000 = 5.000; total 17.160.
AFTER = make_model(
    rooms=[vit("R1", 3800, 3200, "Hall"), vit("R3", 2500, 2000, "Office")],
    items=[floor_item("1", "vit")],
)


def takeoff(model, review=None):
    result = run_takeoff(model, rules())
    if review is not None:
        result, _ = apply_review(result, review)
    return result


def verified(result, *rooms: str) -> dict:
    """The review a person made verifying the lines of these rooms."""
    marks = {fingerprint(ln): {} for ln in result.all_lines() if set(ln.sources) & set(rooms)}
    return {"verified": marks}


def test_a_lines_key_is_what_it_is_not_what_it_measures():
    before, after = takeoff(BEFORE), takeoff(AFTER)
    keys_before = line_keys(None, before.items[0].lines)
    keys_after = line_keys(None, after.items[0].lines)
    # R1 is 3600 x 3200 before and 3800 x 3200 after (its printed name carries its size): the
    # same key. R2 and R3 are other rooms: other keys.
    assert keys_before[0] == keys_after[0]
    assert keys_before[0].startswith("1/GF/")
    assert len(set(keys_before) | set(keys_after)) == 3
    # In a block, the block begins the key.
    assert line_keys("A", before.items[0].lines)[0].startswith("A:1/GF/")


def test_lines_alike_are_told_apart_in_their_order():
    lines = [
        {"description": "Pit", "level": "GF", "nos": 1, "length_mm": 2000, "breadth_mm": 1000},
        {"description": "Pit", "level": "GF", "nos": 1, "length_mm": 3000, "breadth_mm": 1000},
    ]
    model = make_model(items=[item("P", "manual", "Sqm", extra_lines=lines)])
    keys = line_keys(None, takeoff(model).items[0].lines)
    assert keys[1] == f"{keys[0]}#2"
    # The first pit gone: the one left is paired with the baseline's second (same values), so
    # the first is the one removed, 1 x 2.000 x 1.000 = 2.000.
    baseline = freeze(takeoff(model), label="Tender", created_at=WHEN)
    fewer = make_model(items=[item("P", "manual", "Sqm", extra_lines=lines[1:])])
    changes = compare(baseline, takeoff(fewer))
    [removed] = changes.lines
    assert (removed.change, removed.baseline_quantity, removed.difference) == (
        "removed",
        D("2.000"),
        D("-2.000"),
    )
    assert removed.key == keys[0]
    assert changes.counts["unchanged"] == 1


def test_lines_added_removed_and_changed_by_hand():
    baseline = freeze(takeoff(BEFORE), label="Tender", created_at=WHEN)
    changes = compare(baseline, takeoff(AFTER))
    lines = {c.change: c for c in changes.lines}
    assert [c.change for c in changes.lines] == ["changed", "added", "removed"]
    hall = lines["changed"]
    # R1: 3.6 x 3.2 = 11.520 -> 3.8 x 3.2 = 12.160; 12.160 - 11.520 = 0.640.
    assert (hall.baseline_quantity, hall.quantity, hall.difference) == (
        D("11.520"),
        D("12.160"),
        D("0.640"),
    )
    assert hall.what[:2] == ["L 3.6 -> 3.8", "Qty 11.520 -> 12.160"]
    assert hall.what[2] == "description 'Hall (3600 X 3200)' -> 'Hall (3800 X 3200)'"
    assert (hall.ref, hall.baseline_ref) == ("ML-00001", "ML-00001")
    # R3 added: 2.5 x 2.0 = 5.000. R2 removed: 2 x 4.0 x 3.0 = 24.000, so -24.000.
    assert (lines["added"].difference, lines["added"].baseline_ref) == (D("5.000"), None)
    assert (lines["removed"].difference, lines["removed"].ref) == (D("-24.000"), None)
    [one] = changes.items
    # Item 1: 35.520 -> 17.160 = 12.160 + 5.000; 17.160 - 35.520 = -18.360; the lines'
    # differences 0.640 + 5.000 - 24.000 = -18.360.
    assert (one.baseline_total, one.total, one.difference) == (
        D("35.520"),
        D("17.160"),
        D("-18.360"),
    )
    assert (one.line_difference, one.line_difference_status) == (D("-18.360"), Status.CALCULATED)
    assert (one.change, one.lines_changed, one.verifications_lapsed) == ("changed", 3, 0)
    assert changes.counts == {
        "added": 1,
        "removed": 1,
        "changed": 1,
        "status": 0,
        "unchanged": 0,
        "verifications_lapsed": 0,
        "items_changed": 1,
    }
    assert changes.issues == []


def test_an_unchanged_takeoff_has_no_changes():
    baseline = freeze(takeoff(BEFORE), label="Tender", created_at=WHEN)
    changes = compare(baseline, takeoff(BEFORE))
    assert (changes.items, changes.lines, changes.issues) == ([], [], [])
    assert changes.counts["unchanged"] == 2


def test_verified_lines_whose_inputs_changed_are_flagged():
    before = takeoff(BEFORE)
    review = verified(before, "R1", "R2")
    baseline = freeze(takeoff(BEFORE, review), label="Tender", created_at=WHEN)
    assert {ln.status for ln in baseline.lines} == {Status.VERIFIED}
    # The same review applied now: R1's line computes otherwise, so its verification lapsed;
    # R2's line is gone.
    changes = compare(baseline, takeoff(AFTER, review))
    lapsed = {c.change: c.verification_lapsed for c in changes.lines}
    assert lapsed == {"changed": True, "added": False, "removed": True}
    hall = changes.lines[0]
    assert (hall.baseline_status, hall.status) == (Status.VERIFIED, Status.CALCULATED)
    assert changes.counts["verifications_lapsed"] == 2
    assert changes.items[0].verifications_lapsed == 2
    [issue] = changes.issues
    assert (issue.severity, issue.code) == (Severity.WARNING, "VERIFICATION_LAPSED_SINCE_BASELINE")
    assert issue.entities == ["ML-00001", "ML-00002"]  # R1 now, R2 then
    assert "2 line(s) verified in baseline 'Tender' changed or went since" in issue.message

    # R1 verified again as it is now: no longer lapsed (still changed).
    again = takeoff(AFTER, verified(takeoff(AFTER), "R1"))
    hall = compare(baseline, again).lines[0]
    assert (hall.change, hall.status, hall.verification_lapsed) == (
        "changed",
        Status.VERIFIED,
        False,
    )


def test_a_line_verified_since_changes_only_its_status():
    baseline = freeze(takeoff(BEFORE), label="Tender", created_at=WHEN)
    changes = compare(baseline, takeoff(BEFORE, verified(takeoff(BEFORE), "R1")))
    [hall] = changes.lines
    assert (hall.change, hall.difference, hall.verification_lapsed) == ("status", D("0"), False)
    assert hall.what == ["status CALCULATED -> VERIFIED"]
    [one] = changes.items
    # Listed for its line; its total is the same (R2 is not verified: the item stays CALCULATED).
    assert (one.change, one.difference, one.lines_changed) == ("unchanged", D("0"), 1)
    assert one.status == Status.CALCULATED


def test_a_renamed_room_is_the_same_line():
    renamed = make_model(
        rooms=[vit("R1", 3600, 3200, "Lounge"), vit("R2", 4000, 3000, "Store", count=2)],
        items=[floor_item("1", "vit")],
    )
    baseline = freeze(takeoff(BEFORE), label="Tender", created_at=WHEN)
    [hall] = compare(baseline, takeoff(renamed)).lines
    assert (hall.change, hall.difference) == ("changed", D("0.000"))
    assert hall.what == ["description 'Hall (3600 X 3200)' -> 'Lounge (3600 X 3200)'"]


def test_a_line_whose_entities_changed_is_paired_by_its_text():
    # A manual line "Pit" measured from no entity before; the same text, so the same line.
    line = {"description": "Pit", "level": "GF", "nos": 1, "length_mm": 2000, "breadth_mm": 1000}
    before = make_model(items=[item("P", "manual", "Sqm", extra_lines=[line])])
    after = make_model(items=[item("P", "manual", "Sqm", extra_lines=[line | {"nos": 2}])])
    baseline = freeze(takeoff(before), label="Tender", created_at=WHEN)
    [pit_line] = compare(baseline, takeoff(after)).lines
    # 1 x 2.000 x 1.000 = 2.000 -> 2 x 2.000 x 1.000 = 4.000: +2.000.
    assert (pit_line.change, pit_line.difference) == ("changed", D("2.000"))
    assert pit_line.what == ["Nos 1 -> 2", "Qty 2.000 -> 4.000"]


def test_another_unit_or_rule_set_is_reported_not_compared(tmp_path):
    before = make_model(items=[pit("P", "Cum", 2000, 1000, 500)])
    after = make_model(items=[pit("P", "Sqm", 2000, 1000)])
    baseline = freeze(takeoff(before), label="Tender", created_at=WHEN)
    other = rules().model_copy(update={"version": "9.9.9"})
    now = run_takeoff(after, other)
    changes = compare(baseline, now)
    [p] = changes.items
    assert (p.change, p.difference) == ("changed", None)
    assert (p.line_difference, p.line_difference_status) == (D("0"), Status.MISSING_INFO)
    [line] = changes.lines
    assert line.difference is None
    assert "unit Cum -> Sqm (not compared)" in line.what
    codes = [(i.severity, i.code) for i in changes.issues]
    assert codes == [
        (Severity.WARNING, "BASELINE_RULESET_DIFFERS"),
        (Severity.WARNING, "BASELINE_UNIT_DIFFERS"),
    ]
    assert "india_pwd_default@0.10.0 then, india_pwd_default@9.9.9 now" in changes.issues[0].message
    out = write_workbook(now, tmp_path / "unit_diff.xlsx", generated_at=WHEN, changes=changes)
    ws = openpyxl.load_workbook(out)["Changes"]
    pit_row = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "P")
    assert ws.cell(pit_row, 7).value == "units differ"
    assert _recalculated(out) > 0


def test_a_baseline_is_frozen_strict_and_read_back_as_written():
    baseline = freeze(takeoff(BEFORE), label="Tender", created_at=WHEN, note="as let")
    again = Baseline.model_validate_json(baseline.model_dump_json())
    assert again == baseline
    assert (again.kind, again.label, again.note, again.rulesets) == (
        "project",
        "Tender",
        "as let",
        {"": "india_pwd_default@0.10.0"},
    )
    assert [(ln.ref, ln.quantity) for ln in again.lines] == [
        ("ML-00001", D("11.520")),
        ("ML-00002", D("24.000")),
    ]
    with pytest.raises(ValidationError):
        baseline.label = "Changed"  # never mutated
    data = baseline.model_dump(mode="json")
    data["lines"][0]["qty"] = "1"
    with pytest.raises(ValidationError, match="qty"):
        Baseline.model_validate(data)


def test_an_estimates_blocks_are_compared_block_by_block():
    baseline = freeze(run_blocks(BLOCK_A, BLOCK_B), label="Tender", created_at=WHEN)
    assert (baseline.kind, baseline.blocks) == ("estimate", ["A", "B"])
    # Block C added: one room 2500 x 2000 in vitrified tiles, 5.000.
    block_c = make_model(rooms=[vit("C-R1", 2500, 2000, "Hall")], items=[floor_item("1", "vit")])
    changes = compare(baseline, run_blocks(BLOCK_A, BLOCK_B, block_c))
    [added] = changes.lines
    assert (added.block, added.change, added.difference) == ("C", "added", D("5.000"))
    assert added.key.startswith("C:1/GF/")
    [item_c] = changes.items
    assert (item_c.block, item_c.change, item_c.difference) == ("C", "added", D("5.000"))
    assert [i.code for i in changes.issues] == ["BASELINE_BLOCK_ADDED"]
    with pytest.raises(ValueError, match="a baseline of an estimate cannot be compared"):
        compare(baseline, takeoff(BEFORE))


# -- the Changes sheet -------------------------------------------------------------------------


def _recalculated(path) -> int:
    wf = openpyxl.load_workbook(path)
    wv = openpyxl.load_workbook(path, data_only=True)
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


def _cells(ws) -> dict[str, object]:
    return {c.coordinate: c.value for row in ws.iter_rows() for c in row if c.value is not None}


def test_the_changes_sheet_links_the_takeoff_and_reproduces_the_engine(tmp_path):
    before = takeoff(BEFORE)
    review = verified(before, "R1", "R2")
    baseline = freeze(takeoff(BEFORE, review), label="Tender", created_at=WHEN)
    now = takeoff(AFTER, review)
    changes = compare(baseline, now)
    path = write_workbook(now, tmp_path / "after.xlsx", generated_at=WHEN, changes=changes)
    names = sheet_names(now, changes=True)
    assert names[-3:] == ("Changes", "Review", "Trace")
    assert sheet_names(now) == tuple(n for n in names if n != "Changes")
    book = openpyxl.load_workbook(path)
    assert book.sheetnames == list(names)
    ws = book["Changes"]
    found = _cells(ws)
    assert found["A2"] == "Changes since baseline 'Tender'"
    item_row = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "1")
    # The item: 35.520 then; now a link to its total on the Measurement sheet; =F-E.
    assert ws.cell(item_row, 5).value == pytest.approx(35.52)
    assert ws.cell(item_row, 6).value.startswith("=Measurement!$H$")
    assert ws.cell(item_row, 7).value == f"=F{item_row}-E{item_row}"
    assert ws.cell(item_row, 9).value == 2  # verifications lapsed
    hall = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 3).value == "Hall (3800 X 3200)")
    assert ws.cell(hall, 6).value.startswith("=Measurement!$H$")
    assert ws.cell(hall, 9).hyperlink.location.startswith("Measurement!A")
    assert ws.cell(hall, 10).value == "VERIFIED in the baseline; changed since: check it again"
    total = next(
        r for r in range(1, ws.max_row + 1) if ws.cell(r, 3).value == "Sum of the differences"
    )
    first = hall
    assert ws.cell(total, 7).value == f"=SUM(G{first}:G{total - 1})"
    values = openpyxl.load_workbook(path, data_only=True)["Changes"]
    # 0.640 + 5.000 - 24.000 = -18.360, as the item's own difference.
    assert values.cell(total, 7).value == pytest.approx(-18.36)
    assert values.cell(item_row, 7).value == pytest.approx(-18.36)
    assert _recalculated(path) > 0


def test_the_estimate_workbook_has_one_changes_sheet_of_all_blocks(tmp_path):
    baseline = freeze(run_blocks(BLOCK_A, BLOCK_B), label="Tender", created_at=WHEN)
    block_c = make_model(rooms=[vit("C-R1", 2500, 2000, "Hall")], items=[floor_item("1", "vit")])
    now = run_blocks(BLOCK_A, BLOCK_B, block_c)
    changes = compare(baseline, now)
    path = write_estimate_workbook(now, tmp_path / "e.xlsx", generated_at=WHEN, changes=changes)
    names = estimate_sheet_names(now, changes=True)
    assert names[-3:] == ("Changes", "Review", "Trace")
    assert "C Measurement" in names
    ws = openpyxl.load_workbook(path)["Changes"]
    row = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "C")
    assert ws.cell(row, 7).value.startswith("='C Measurement'!$H$")  # block C's total now
    assert _recalculated(path) > 0
    with pytest.raises(ValueError, match="estimate's workbook"):
        write_workbook(takeoff(BEFORE), tmp_path / "p.xlsx", changes=changes)


# -- the command line ----------------------------------------------------------------------------


def _yaml(path, model):
    path.write_text(yaml.safe_dump(model.model_dump(mode="json", exclude_none=True)), "utf-8")
    return path


def test_the_command_line_freezes_a_baseline_once_and_compares_with_it(tmp_path, capsys):
    before, after = _yaml(tmp_path / "before.yaml", BEFORE), _yaml(tmp_path / "after.yaml", AFTER)
    frozen = tmp_path / "tender.json"
    assert main(["baseline", str(before), "-o", str(frozen), "--label", "Tender"]) == 0
    assert "Baseline 'Tender': 1 item(s), 2 line(s) (0 verified)" in capsys.readouterr().out
    stored = frozen.read_bytes()
    # Never overwritten.
    assert main(["baseline", str(after), "-o", str(frozen), "--label", "Again"]) == 1
    assert "a baseline is never overwritten" in capsys.readouterr().err
    assert frozen.read_bytes() == stored

    out = tmp_path / "after.xlsx"
    assert main(["takeoff", str(after), "-o", str(out), "--baseline", str(frozen)]) == 0
    printed = capsys.readouterr().out
    assert "1 line(s) added, 1 removed, 1 changed, 0 with another status" in printed
    # 35.520 -> 17.160: -18.360.
    assert "  1: 35.520 -> 17.160 Sqm (-18.360)" in printed
    assert "Changes" in openpyxl.load_workbook(out).sheetnames

    # An estimate's baseline is not a project's.
    estimate = Path(__file__).resolve().parents[1] / "examples" / "sample_estimate.yaml"
    frozen_estimate = tmp_path / "estimate.json"
    assert main(["baseline", str(estimate), "-o", str(frozen_estimate), "--label", "T"]) == 0
    capsys.readouterr()
    assert main(["takeoff", str(after), "-o", str(out), "--baseline", str(frozen_estimate)]) == 1
    assert "cannot be compared" in capsys.readouterr().err
    book = tmp_path / "estimate.xlsx"
    assert (
        main(["estimate", str(estimate), "-o", str(book), "--baseline", str(frozen_estimate)]) == 0
    )
    assert "0 line(s) added, 0 removed, 0 changed" in capsys.readouterr().out
    assert "Changes" in openpyxl.load_workbook(book).sheetnames
