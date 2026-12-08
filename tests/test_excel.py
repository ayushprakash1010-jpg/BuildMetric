"""The workbook: every formula carries a cached value, and both reproduce the engine."""

import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal as D

import openpyxl
import pytest

from buildmetric.excel import SHEETS, write_workbook
from buildmetric.inputs import load_model
from buildmetric.model.enums import Status
from buildmetric.rules import load_ruleset
from buildmetric.takeoff import run_takeoff
from buildmetric.units import round_half_up
from tests.helpers import SAMPLE, item, make_model, room, takeoff

GENERATED_AT = datetime(2026, 12, 6, 9, 30)
# 1-based column numbers of the Measurement sheet.
C_SL, C_BOQ, C_DESC, C_NOS, C_L, C_B, C_H, C_QTY = range(1, 9)
C_REF, C_ITEM, C_LEVEL = 10, 13, 14


@pytest.fixture(scope="module")
def result():
    model, sha256 = load_model(SAMPLE)
    return run_takeoff(model, load_ruleset(model.ruleset), input_sha256=sha256)


@pytest.fixture(scope="module")
def path(result, tmp_path_factory):
    out = tmp_path_factory.mktemp("xlsx") / "sample.xlsx"
    write_workbook(result, out, generated_at=GENERATED_AT)
    return out


@pytest.fixture(scope="module")
def cached(path):
    """Values as stored in the file: what Excel shows without recalculating (Protected View)."""
    return openpyxl.load_workbook(path, data_only=True)


@pytest.fixture(scope="module")
def formulas(path):
    return openpyxl.load_workbook(path)


def _dec(value) -> D:
    return D(str(value))


def _is_number(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _texts(ws) -> list[str]:
    return [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]


def _total_rows(ws) -> dict[str, int]:
    """BOQ code -> row number of its "Total Qty." row on the Measurement sheet."""
    rows, code = {}, None
    for sl, boq, desc in ws.iter_rows(min_col=C_SL, max_col=C_DESC):
        if isinstance(sl.value, int) and boq.value:
            code = boq.value
        if desc.value == "Total Qty.":
            rows[code] = sl.row
    return rows


def test_sheets_in_order(cached):
    assert cached.sheetnames == list(SHEETS)


def test_every_line_formula_reproduces_the_engine(result, cached, formulas):
    engine = {ln.id: ln for ln in result.all_lines()}
    ws, wf = cached["Measurement"], formulas["Measurement"]
    seen = set()
    for r in range(1, ws.max_row + 1):
        ref = ws.cell(r, C_REF).value
        if not (isinstance(ref, str) and ref.startswith("ML-")):
            continue
        seen.add(ref)
        line, qty = engine[ref], ws.cell(r, C_QTY).value
        if line.quantity is None:
            assert qty == "MISSING", ref
            continue
        assert wf.cell(r, C_QTY).value == f"=ROUND(PRODUCT(D{r}:G{r}),3)"
        product = D(1)
        for col in (C_NOS, C_L, C_B, C_H):
            value = ws.cell(r, col).value
            if value is not None:  # PRODUCT ignores blank cells
                product *= _dec(value)
        assert round_half_up(product, 3) == _dec(qty) == line.quantity, ref
    assert seen == set(engine)


def test_item_totals_sum_their_lines(result, cached, formulas):
    ws, wf = cached["Measurement"], formulas["Measurement"]
    total_rows = _total_rows(ws)
    for item_result in result.items:
        r = total_rows[item_result.item.code]
        match = re.fullmatch(r"=ROUND\(SUM\(H(\d+):H(\d+)\),3\)", wf.cell(r, C_QTY).value)
        first, last = map(int, match.groups())
        values = [ws.cell(i, C_QTY).value for i in range(first, last + 1)]
        summed = sum((_dec(v) for v in values if _is_number(v)), D(0))
        assert round_half_up(summed, 3) == _dec(ws.cell(r, C_QTY).value) == item_result.total


def test_helper_columns_are_hidden(formulas):
    assert formulas["Measurement"].column_dimensions["M"].hidden


def test_abstract_matches_the_measurement_sheet(result, cached, formulas):
    meas = cached["Measurement"]
    sumifs: dict[tuple[str, str], D] = defaultdict(D)  # what SUMIFS adds up per item and level
    for r in range(1, meas.max_row + 1):
        code, level_id = meas.cell(r, C_ITEM).value, meas.cell(r, C_LEVEL).value
        qty = meas.cell(r, C_QTY).value
        if code is not None and _is_number(qty):
            sumifs[(code, level_id)] += _dec(qty)

    ws, wf = cached["Abstract"], formulas["Abstract"]
    level_ids = [lv.id for lv in result.model.levels]
    total_col = 5 + len(level_ids)
    total_rows = _total_rows(meas)
    by_code = {r.item.code: r for r in result.items}
    checked = 0
    for r in range(1, ws.max_row + 1):
        code = ws.cell(r, 2).value
        if code not in by_code:
            continue
        expected = by_code[code]
        for j, level_id in enumerate(level_ids):
            cell = ws.cell(r, 5 + j)
            assert wf.cell(r, 5 + j).value == (
                f'=SUMIFS(Measurement!$H:$H,Measurement!$M:$M,$B{r},Measurement!$N:$N,"{level_id}")'
            )
            assert _dec(cell.value) == expected.level_totals[level_id]
            assert round_half_up(sumifs[(code, level_id)], 3) == expected.level_totals[level_id]
        assert wf.cell(r, total_col).value == f"=Measurement!$H${total_rows[code]}"
        assert _dec(ws.cell(r, total_col).value) == expected.total
        assert ws.cell(r, total_col + 1).value == 0  # the "Check (must be 0)" column
        checked += 1
    assert checked == len(result.items)


def test_review_sheet_lists_issues_flagged_lines_and_rules(result, cached):
    texts = _texts(cached["Review"])
    assert {"TAG_NOT_IN_SCHEDULE", "RULESET_UNCONFIRMED"} <= set(texts)
    for ref in result.rules_used():
        assert ref in texts
        assert result.ruleset.citations[ref] in texts
    flagged = [ln.id for ln in result.all_lines() if ln.status != Status.CALCULATED]
    assert flagged
    assert set(flagged) <= set(texts)


def test_schedule_shows_the_unscheduled_tag(cached):
    g2 = next(row for row in cached["Schedules"].iter_rows() if row[0].value == "G2")
    assert g2[1].value == "NOT IN SCHEDULE - size unknown"


def test_summary_records_provenance(result, cached):
    texts = _texts(cached["Summary"])
    assert result.input_sha256 in texts
    assert "2026-12-06 09:30:00" in texts
    assert "india_pwd_default@0.6.0 (DRAFT_UNCONFIRMED)" in texts


def test_summary_names_who_confirmed_the_rules(tmp_path):
    from datetime import date

    from tests.helpers import rules

    model = make_model(
        rooms=[room("R", finishes={"flooring": "v"})], items=[item("5", "flooring", finish="v")]
    )
    confirmed = rules().confirmed("A. Engineer, EE", date(2026, 12, 6))
    out = write_workbook(takeoff(model, confirmed), tmp_path / "confirmed.xlsx")
    texts = _texts(openpyxl.load_workbook(out, data_only=True)["Summary"])
    assert "india_pwd_default@0.6.0 (CONFIRMED by A. Engineer, EE on 2026-12-06)" in texts

    edited = confirmed.model_copy(update={"id": "block_c", "based_on": "india_pwd_default@0.6.0"})
    out = write_workbook(takeoff(model, edited), tmp_path / "edited.xlsx")
    texts = _texts(openpyxl.load_workbook(out, data_only=True)["Summary"])
    assert (
        "block_c@0.6.0 (CONFIRMED by A. Engineer, EE on 2026-12-06), "
        "edited from india_pwd_default@0.6.0"
    ) in texts


def test_text_from_the_model_never_becomes_a_formula(tmp_path):
    model = make_model(
        rooms=[room("R", label='=HYPERLINK("http://example.invalid")', finishes={"flooring": "v"})],
        items=[item("5", "flooring", finish="v")],
    )
    out = write_workbook(takeoff(model), tmp_path / "injection.xlsx")
    ws = openpyxl.load_workbook(out)["Measurement"]
    cells = [c for row in ws.iter_rows() for c in row if str(c.value).startswith("=HYPERLINK")]
    assert cells
    assert all(c.data_type == "s" for c in cells)


def test_trace_sheet_names_what_each_line_was_measured_from(tmp_path):
    model = make_model(
        rooms=[room("R", finishes={"flooring": "v"})], items=[item("5", "flooring", finish="v")]
    )
    result = takeoff(model)
    out = write_workbook(result, tmp_path / "trace.xlsx", where={"R": "plan.pdf p.2"})
    rows = list(openpyxl.load_workbook(out)["Trace"].iter_rows(values_only=True))
    header = next(r for r in rows if r and r[0] == "Ref")
    line = next(iter(result.all_lines()))
    traced = dict(zip(header, next(r for r in rows if r and r[0] == line.id), strict=False))
    assert traced["Measured from"] == "R"
    assert traced["How obtained"] == "USER_INPUT"
    assert traced["Where read"] == "plan.pdf p.2"
    # Without drawing locations (the command line): a dash, not a blank that looks forgotten.
    plain = write_workbook(result, tmp_path / "plain.xlsx")
    rows = list(openpyxl.load_workbook(plain)["Trace"].iter_rows(values_only=True))
    assert next(r for r in rows if r and r[0] == line.id)[7] == "-"


def test_markup_labels_name_the_refs():
    from buildmetric.drawing.markup import Highlight

    refs = [f"ML-{n:05d}" for n in range(1, 7)]
    assert Highlight(0, [], "GF-R1", "room", refs).label == (
        "GF-R1: ML-00001, ML-00002, ML-00003, ML-00004 +2 more"
    )
    assert Highlight(0, [], "GF-W3", "wall", []).label == "GF-W3: no line"


def test_trace_banner_spans_every_column_and_extra_lines_say_who_entered_them(tmp_path):
    model = make_model(
        rooms=[
            room(
                "R",
                finishes={"flooring": "v"},
                extra_lines={"flooring": [{"description": "Loft", "nos": 1, "length_mm": 900}]},
            )
        ],
        items=[
            item(
                "5",
                "flooring",
                finish="v",
                extra_lines=[{"description": "Porch", "nos": 1, "length_mm": 1200, "level": "GF"}],
            )
        ],
    )
    result = takeoff(model)
    out = write_workbook(result, tmp_path / "trace.xlsx", where={"R": "plan.pdf p.1"})
    ws = openpyxl.load_workbook(out)["Trace"]
    # The title, subtitle and unconfirmed-rules banner each span all 9 columns (A:I).
    assert {str(r) for r in ws.merged_cells.ranges} >= {"A1:I1", "A2:I2", "A3:I3"}
    rows = list(ws.iter_rows(values_only=True))
    header = next(r for r in rows if r and r[0] == "Ref")
    traced = {
        r[3]: dict(zip(header, r, strict=False))
        for r in rows
        if r and isinstance(r[0], str) and r[0].startswith("ML-")
    }
    assert traced["Room (3600 X 3200)"]["How obtained"] == "USER_INPUT"
    # The room's extra line: typed in by a person, on the room read from plan.pdf.
    assert traced["Loft"]["How obtained"] == "USER_INPUT (extra line)"
    assert traced["Loft"]["Where read"] == "plan.pdf p.1"
    # The BOQ item's own extra line belongs to no drawing.
    assert traced["Porch"]["Measured from"] == "BOQ item 5"
    assert traced["Porch"]["How obtained"] == "USER_INPUT (extra line)"
    assert traced["Porch"]["Where read"] == "-"


def test_markup_labels_every_box_of_a_group_without_overlaps():
    import pymupdf

    from buildmetric.drawing.markup import Highlight, markup_pdf

    doc = pymupdf.open()
    doc.new_page(width=600, height=400)
    blank = doc.tobytes()
    # Three identical rooms in one group, side by side and narrower than their label, so the
    # first place tried (above each box) collides; and a sliver 0.5 x 0.4 pt (a wall stub a
    # few mm long) that is not worth drawing.
    rooms = Highlight(0, [(50, 100, 60, 200), (62, 100, 72, 200), (74, 100, 84, 200)],
                      "GF-R1", "room", ["ML-00001"])  # fmt: skip
    stub = Highlight(0, [(400, 300, 400.5, 300.4), (450, 120, 560, 130)], "GF-W2", "wall", [])
    page = pymupdf.open(stream=markup_pdf([(blank, [rooms, stub])]), filetype="pdf")[0]
    labels = page.search_for("GF-R1: ML-00001")
    assert len(labels) == 3
    assert labels[0].width > 10  # each label is wider than its box
    assert all(
        not (a & b).is_valid or (a & b).is_empty
        for i, a in enumerate(labels)
        for b in labels[i + 1 :]
    )
    assert len(page.search_for("GF-W2: no line")) == 1  # the wall's one visible box
    drawn = [d["rect"] for d in page.get_drawings()]
    assert not any(r.width < 1 and r.height < 1 for r in drawn)
