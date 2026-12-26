"""A BOQ item that is not measured yet (``calculator: not_measured``): it is in the takeoff, the
workbook and the check before issue as pending, never as 0. The same holds for an item none of
whose lines has a quantity, in an estimate's amounts, deviation and materials too."""

from datetime import datetime
from decimal import Decimal as D

import openpyxl
import pytest

from buildmetric.excel import write_estimate_workbook, write_workbook
from buildmetric.excel.readiness import estimate_readiness, takeoff_readiness
from buildmetric.model.estimate import Estimate
from buildmetric.model.results import BlockResult
from buildmetric.takeoff.changes import compare, freeze
from buildmetric.takeoff.estimate import combine_blocks
from tests.helpers import item, item_result, level, make_model, room, takeoff
from tests.workbook_check import excel_eval

FLOORING = item("1", "flooring", finish="tile")
PENDING = item("2", "not_measured", unit="Cum", description="Dismantling old brickwork")


def model(*items, **kw):
    kw.setdefault("rooms", [room("R1", finishes={"flooring": "tile"})])
    return make_model(items=items or [FLOORING, PENDING], **kw)


def texts(ws) -> list[str]:
    return [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]


def test_an_item_not_measured_yet_is_pending_never_zero():
    result = takeoff(model())
    # 3.600 x 3.200 = 11.520
    assert item_result(result, "1").total == D("11.520")
    pending = item_result(result, "2")
    assert pending.total is None
    assert pending.status == "MISSING_INFO"
    (line,) = pending.lines
    assert (line.quantity, line.status) == (None, "MISSING_INFO")
    assert line.description == "Not measured yet"
    (issue,) = [i for i in result.issues if i.code == "ITEMS_NOT_MEASURED"]
    assert issue.severity == "ERROR"
    assert issue.entities == ["boq:2"]
    assert "ITEM_SELECTS_NOTHING" not in {i.code for i in result.issues}


def test_lines_typed_for_an_item_not_measured_yet_are_in_its_total_and_it_stays_pending():
    lines = [{"level": "GF", "description": "Wall A", "nos": 1, "length_mm": 2000,
              "breadth_mm": 230, "height_mm": 1000}]  # fmt: skip
    result = item_result(takeoff(model(FLOORING, {**PENDING, "extra_lines": lines})), "2")
    # 2.000 x 0.230 x 1.000 = 0.460
    assert result.total == D("0.460")
    assert result.status == "MISSING_INFO"
    assert [ln.quantity for ln in result.lines] == [None, D("0.460")]


@pytest.mark.parametrize("other", ["derived", "same_as"])
def test_what_is_measured_from_an_item_not_measured_yet_is_pending_too(other):
    if other == "derived":
        third = item("3", "derived", unit="Cum", derived=[
            {"description": "Disposal", "level": "GF", "from_item": "2"}])  # fmt: skip
    else:
        third = item("3", "same_as", unit="Cum", same_as="2")
    result = item_result(takeoff(model(FLOORING, PENDING, third)), "3")
    assert result.total is None
    assert [(ln.quantity, ln.status) for ln in result.lines] == [(None, "MISSING_INFO")]


def test_a_part_cannot_be_not_measured():
    with pytest.raises(ValueError, match="a part cannot be"):
        model({**FLOORING, "also": [{"calculator": "not_measured"}]})


def test_the_workbook_says_not_measured_and_prints_as_a_draft(tmp_path):
    result = takeoff(model())
    path = write_workbook(result, tmp_path / "m.xlsx")
    wf, wv = openpyxl.load_workbook(path), openpyxl.load_workbook(path, data_only=True)
    abstract = wv["Abstract"]
    (row,) = [r for r in abstract.iter_rows() if r[1].value == "2"]
    # Description, unit, the level, the total: no 0 anywhere in the row.
    assert [c.value for c in row[2:6]] == ["Dismantling old brickwork", "Cum", None, "Not measured"]
    assert 0 not in [c.value for c in row]
    (total,) = [r for r in wv["Measurement"].iter_rows()
                if r[8].value == "Cum" and r[10].value]  # fmt: skip
    assert (total[7].value, total[10].value) == ("Not measured", "MISSING_INFO")
    ready = takeoff_readiness(result)
    assert ready.draft and ready.unmeasured == 1
    assert "1 BOQ item(s) not measured" in ready.header()
    assert "1 BOQ item(s) not measured" in " ".join(texts(wv["Summary"]))
    for ws in wf.worksheets:
        for cells in ws.iter_rows():
            for cell in cells:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cached = wv[ws.title][cell.coordinate].value
                    if isinstance(cached, int | float):
                        assert excel_eval(cell.value, wv[ws.title], wb=wv) == pytest.approx(cached)


def test_an_item_whose_every_line_misses_information_has_no_total_either():
    # No plaster height anywhere: the wall plaster cannot be measured, which is not 0.
    result = takeoff(
        model(
            item("4", "wall_plaster", finish="p"),
            levels=[level(plaster_height_mm=None)],
            rooms=[room("R1", finishes={"wall_plaster": "p"})],
        )
    )
    assert item_result(result, "4").total is None


# -- baselines and estimates -----------------------------------------------------------------------


def test_a_baseline_frozen_before_the_item_was_measured_compares():
    before = freeze(takeoff(model()), label="draft", created_at=datetime(2026, 12, 26))
    lines = [{"level": "GF", "description": "Wall A", "nos": 1, "length_mm": 2000,
              "breadth_mm": 230, "height_mm": 1000}]  # fmt: skip
    after = takeoff(model(FLOORING, {**PENDING, "calculator": "manual", "extra_lines": lines}))
    (change,) = compare(before, after).items
    assert (change.code, change.baseline_total, change.total) == ("2", None, D("0.460"))
    assert change.change == "changed" and change.difference is None


def estimate(**kw) -> Estimate:
    return Estimate.model_validate(
        {
            "info": {"name_of_work": "Two blocks"},
            "blocks": [
                {"id": "A", "name": "Block A", "model": "a.yaml"},
                {"id": "B", "name": "Block B", "model": "b.yaml"},
            ],
            **kw,
        }
    )


def combined(estimate, *models):
    blocks = [
        BlockResult(id=b.id, name=b.name, result=takeoff(m))
        for b, m in zip(estimate.blocks, models, strict=True)
    ]
    return combine_blocks(estimate, blocks)


PRICED = {
    "agreement": [
        {"code": "1", "description": "Synthetic item 1", "unit": "Sqm", "qty": 20, "rate": 100},
        {
            "code": "2",
            "description": "Dismantling old brickwork",
            "unit": "Cum",
            "qty": 5,
            "rate": 300,
        },
    ],
    "original": [{"code": "2", "qty": 4, "rate": 300}],
    "progress": [{"bill": "RA 1", "date": "2026-11-01", "quantities": {"1": 5, "2": 1}}],
    "materials": [{"id": "cement", "name": "Cement", "unit": "bags", "citation": "Synthetic"}],
    "consumption": [{"code": "2", "coefficients": {"cement": 2}, "citation": "Synthetic"}],
}


def test_blocks_that_do_not_measure_an_item_yet_leave_it_out_of_every_figure(tmp_path):
    result = combined(estimate(**PRICED), model(), model())
    (one, two) = result.items
    assert (one.total, one.status) == (D("23.040"), "CALCULATED")  # 2 x 11.520
    assert (two.total, two.block_totals) == (None, {"A": None, "B": None})
    assert two.status == "MISSING_INFO"
    codes = {i.code for i in result.issues}
    assert "AGREEMENT_ITEM_NOT_MEASURED" in codes
    assert not codes & {"BLOCK_ITEM_UNIT_DIFFERS", "CONSUMPTION_ITEM_UNITS_DIFFER"}
    priced = {ln.code: ln for ln in result.amounts.agreement.lines}
    assert (priced["2"].measured_qty, priced["2"].measured_amount) == (None, None)
    assert result.amounts.agreement.measured_status == "MISSING_INFO"
    (cement,) = result.consumption.materials
    assert (cement.total, cement.status) == (None, "MISSING_INFO")
    saving = {ln.code: ln.saving_qty for ln in result.deviation.agreement.lines}
    assert saving["2"] is None  # not "all of it saved"
    assert estimate_readiness(result).unmeasured == 2

    path = write_estimate_workbook(result, tmp_path / "e.xlsx")
    wf, wv = openpyxl.load_workbook(path), openpyxl.load_workbook(path, data_only=True)
    assert "not measured" in texts(wv["Abstract"])
    assert "UNITS DIFFER" not in texts(wv["Abstract"])
    for ws in wf.worksheets:
        for cells in ws.iter_rows():
            for cell in cells:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cached = wv[ws.title][cell.coordinate].value
                    if isinstance(cached, int | float):
                        assert excel_eval(cell.value, wv[ws.title], wb=wv) == pytest.approx(cached)


def test_an_item_measured_in_one_block_only_so_far_adds_up_as_incomplete():
    lines = [{"level": "GF", "description": "Wall A", "nos": 1, "length_mm": 2000,
              "breadth_mm": 230, "height_mm": 1000}]  # fmt: skip
    done = model(FLOORING, {**PENDING, "calculator": "manual", "extra_lines": lines})
    result = combined(estimate(), done, model())
    two = result.items[1]
    assert two.block_totals == {"A": D("0.460"), "B": None}
    assert (two.total, two.status) == (D("0.460"), "MISSING_INFO")
