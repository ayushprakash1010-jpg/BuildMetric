"""A workbook says whether it is a draft (M12b): a DRAFT page header on every sheet and the
readiness lines at the top of its Summary, counted from the takeoff; never "verified" by code.
And the template profile's choice to print the Measurement sheet's Ref, Status and Notes."""

from dataclasses import replace
from datetime import date, datetime

import openpyxl

from buildmetric.app.review import apply_review, fingerprint
from buildmetric.excel import write_estimate_workbook, write_workbook
from buildmetric.excel.profile import load_profile
from buildmetric.excel.readiness import estimate_readiness, takeoff_readiness
from buildmetric.model.estimate import Estimate
from buildmetric.model.results import BlockResult
from buildmetric.takeoff import combine_blocks
from tests.helpers import item, make_model, room, rules, takeoff

GENERATED_AT = datetime(2026, 12, 18, 10, 0)
CONFIRMED = rules().confirmed("A. Engineer, EE", date(2026, 12, 18))
# One room 3600 x 3200 in vitrified tiles: one line, 3.600 x 3.200 = 11.520 Sqm.
MODEL = make_model(
    rooms=[room("R1", 3600, 3200, finishes={"flooring": "vit"})],
    items=[item("1", "flooring", finish="vit")],
)


def _verified(result):
    """The review a person made verifying every line of the result."""
    review = {"verified": {fingerprint(ln): {} for ln in result.all_lines()}}
    reviewed, lapsed = apply_review(result, review)
    assert lapsed == 0
    return reviewed


def _header(ws) -> str | None:
    return ws.oddHeader.center.text


def _facts(ws) -> dict[str, str]:
    return {
        ws.cell(r, 1).value: ws.cell(r, 2).value
        for r in range(1, ws.max_row + 1)
        if ws.cell(r, 1).value
    }


def test_a_draft_says_so_on_every_printed_page_and_atop_the_summary(tmp_path):
    result = takeoff(MODEL)  # 3.600 x 3.200 = 11.520 Sqm, calculated, not verified
    ready = takeoff_readiness(result)
    assert (ready.lines, ready.measured, ready.verified, ready.draft) == (1, 1, 0, True)
    book = openpyxl.load_workbook(write_workbook(result, tmp_path / "d.xlsx"))
    expected = "DRAFT: 1 of 1 line(s) not verified · rule set DRAFT_UNCONFIRMED"
    assert {_header(book[name]) for name in book.sheetnames} == {expected}
    assert {book[name].oddHeader.center.font for name in book.sheetnames} == {"-,Bold"}
    summary = book["Summary"]
    # The heading and its rule-set warning stay where they were (A3); the readiness lines come
    # after them, before the facts.
    assert summary["A3"].value.startswith("Rule set india_pwd_default@0.10.0 is DRAFT")
    assert (summary["A5"].value, summary["A6"].value, summary["A8"].value) == (
        "Readiness",
        "To issue",
        "Name of work",
    )
    assert summary["B5"].value == (
        "DRAFT, not ready to issue: 1 of 1 line(s) not verified · rule set "
        "india_pwd_default@0.10.0 DRAFT_UNCONFIRMED"
    )
    assert summary["B6"].value == (
        "Before issue: have a reviewer verify every line, have the engineer-in-charge confirm "
        "the rule set; then export again."
    )


def test_verified_lines_under_a_confirmed_rule_set_make_no_draft(tmp_path):
    result = _verified(takeoff(MODEL, CONFIRMED))
    assert not takeoff_readiness(result).draft
    book = openpyxl.load_workbook(write_workbook(result, tmp_path / "v.xlsx"))
    assert {_header(book[name]) for name in book.sheetnames} == {None}
    summary = book["Summary"]
    assert summary["A3"].value is None  # no warning: the rule set is confirmed
    assert summary["A4"].value == "Readiness"
    # Facts only: who verified is the review's, who confirmed the rule set is named.
    assert summary["B4"].value == (
        "1 of 1 line(s) verified by a reviewer · rule set india_pwd_default@0.10.0 CONFIRMED by "
        "A. Engineer, EE on 2026-12-18 · no line needs review or misses information · no error"
    )
    assert "To issue" not in _facts(summary)
    assert summary["A6"].value == "Name of work"


def test_one_open_point_is_enough_for_a_draft(tmp_path):
    # Confirmed rules, but the line is not verified.
    ready = takeoff_readiness(takeoff(MODEL, CONFIRMED))
    assert ready.draft and ready.header() == '&C&"-,Bold"DRAFT: 1 of 1 line(s) not verified'
    # Verified lines, but the rule set is not confirmed.
    ready = takeoff_readiness(_verified(takeoff(MODEL)))
    assert ready.header() == '&C&"-,Bold"DRAFT: rule set DRAFT_UNCONFIRMED'
    # A room with no finish for the item's: the item measures nothing (MISSING_INFO line, no
    # quantity), so nothing is left to verify and it is still a draft.
    bare = make_model(rooms=[room("R1", 3600, 3200)], items=[item("1", "flooring", finish="vit")])
    ready = takeoff_readiness(_verified(takeoff(bare, CONFIRMED)))
    assert ready.draft
    assert ready.measured == 0
    assert ready.open_points()[0] == "no line has a quantity"


def test_the_header_names_no_rule_set_and_stays_within_excels_limit():
    ready = takeoff_readiness(takeoff(MODEL))
    many = tuple(
        (f"rule_set_{i:03d}_with_a_long_name@0.10.0", "DRAFT_UNCONFIRMED", None, None)
        for i in range(30)
    )
    every = replace(
        ready,
        measured=99999,
        verified=0,
        review=99999,
        missing=99999,
        errors=9999,
        priced=9999,
        rules=many,
    )
    assert every.header() == (
        '&C&"-,Bold"DRAFT: 99999 of 99999 line(s) not verified · 99999 line(s) missing '
        "information · 99999 line(s) need review · 9999 error(s) · 9999 priced item(s) to "
        "settle · 30 of 30 rule sets not confirmed"
    )
    assert len(every.header()) <= 255  # XlsxWriter's limit, its codes included


def _estimate(*ids):
    return Estimate.model_validate(
        {
            "info": {"name_of_work": "Synthetic campus"},
            "blocks": [{"id": b, "name": f"Block {b}", "model": f"{b}.yaml"} for b in ids],
        }
    )


def test_an_estimate_is_a_draft_while_any_block_is(tmp_path):
    a = _verified(takeoff(MODEL, CONFIRMED))
    b = takeoff(MODEL)  # not verified, rule set not confirmed
    result = combine_blocks(
        _estimate("A", "B"),
        [
            BlockResult(id="A", name="Block A", result=a),
            BlockResult(id="B", name="Block B", result=b),
        ],
    )
    ready = estimate_readiness(result)
    # Two lines, one verified; two rule sets of the same ref, one of them not confirmed.
    assert (ready.measured, ready.verified, len(ready.rules), len(ready.unconfirmed)) == (
        2,
        1,
        2,
        1,
    )
    book = openpyxl.load_workbook(
        write_estimate_workbook(result, tmp_path / "e.xlsx", generated_at=GENERATED_AT)
    )
    expected = "DRAFT: 1 of 2 line(s) not verified · 1 of 2 rule sets not confirmed"
    assert {_header(book[name]) for name in book.sheetnames} == {expected}
    assert _facts(book["Summary"])["Readiness"].startswith("DRAFT, not ready to issue: 1 of 2")

    both = combine_blocks(
        _estimate("A", "B"),
        [
            BlockResult(id="A", name="Block A", result=a),
            BlockResult(id="B", name="Block B", result=a),
        ],
    )
    assert not estimate_readiness(both).draft
    book = openpyxl.load_workbook(
        write_estimate_workbook(both, tmp_path / "e2.xlsx", generated_at=GENERATED_AT)
    )
    assert {_header(book[name]) for name in book.sheetnames} == {None}
    assert book["Summary"]["A3"].value is None
    assert _facts(book["Summary"])["Readiness"].startswith("2 of 2 line(s) verified by a reviewer")


def test_the_measurement_sheet_prints_to_the_unit_unless_a_profile_says_otherwise(tmp_path):
    result = takeoff(MODEL)
    plain = openpyxl.load_workbook(write_workbook(result, tmp_path / "p.xlsx"))["Measurement"]
    # Sl. No. (A) to Unit (I), portrait: Ref, Status and Notes are on screen only.
    assert plain.print_area.endswith("$A$1:$I$" + plain.print_area.rsplit("$", 1)[1])
    assert plain.page_setup.orientation == "portrait"
    assert load_profile("buildmetric_pwd_default").include_remarks_in_print is False

    remarks = load_profile("buildmetric_pwd_default").model_copy(
        update={"id": "with_remarks", "include_remarks_in_print": True}
    )
    out = write_workbook(result, tmp_path / "r.xlsx", profile=remarks)
    ws = openpyxl.load_workbook(out)["Measurement"]
    # Through Notes (L), landscape; the hidden columns after it stay out of print.
    assert "$A$1:$L$" in ws.print_area
    assert ws.page_setup.orientation == "landscape"
