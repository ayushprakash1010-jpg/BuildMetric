"""Finding 8: one unfinished row never stops the takeoff. What is finished is measured; each row
left out gives a MISSING_INFO line in the items that would measure it and an ERROR issue, what it
touches needs review, and nothing says less than it is. Synthetic data."""

import copy
from decimal import Decimal as D
from functools import cache
from pathlib import Path

import openpyxl
import pytest
import yaml
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.inputs import validate_model_data
from buildmetric.partial import measurable
from buildmetric.takeoff import run_takeoff
from tests.helpers import (
    item,
    item_result,
    level,
    make_model,
    opening,
    opening_type,
    room,
    rules,
    wall,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FINISHES = {"flooring": "tile", "wall_plaster": "cp"}


def data(**more) -> dict:
    """Two rooms, two walls, one door: complete."""
    model = make_model(
        items=[
            item("1", "flooring", finish="tile"),
            item("2", "wall_plaster", finish="cp"),
            item("3", "brickwork", unit="Cum", material="brick", thickness_mm=[230]),
            item("4", "openings", unit="Nos", kinds=["door"]),
        ],
        opening_types=[opening_type("D1", "door", 1000, 2100)],
        rooms=[
            room("R1", finishes=FINISHES),
            room("R2", 3000, 3000, name="Store", finishes=FINISHES),
        ],
        openings=[opening("O1", "D1", spaces=["R1"], wall="W1")],
        walls=[wall("W1", 4000, 230), wall("W2", 2000, 230)],
    ).model_dump(mode="json")
    for key, entries in more.items():
        model[key] += entries
    return model


def measured(raw: dict):
    found = measurable(raw)
    assert found.model is not None, found.problems
    return run_takeoff(found.model, rules(), partial=found.partial)


def statuses(result, code: str) -> dict[str, str]:
    return {i.item.code: str(i.status) for i in result.items}[code]


def unfinished(result) -> list:
    return [i for i in result.issues if i.code == "ROW_NOT_FINISHED"]


def test_a_complete_model_is_measured_as_before():
    raw = data()
    found = measurable(raw)
    assert (found.partial, found.problems) == (None, [])
    assert found.model == validate_model_data(raw)[0]


def test_a_blank_wall_row_leaves_the_rest_measured():
    blank = {"id": "W3", "level": "GF", "description": None, "length_mm": None,
             "thickness_mm": 230, "material": "brick", "count": 1}  # fmt: skip
    raw = data(walls=[blank])
    assert validate_model_data(raw)[0] is None  # the strict check still names it
    result = measured(raw)
    brickwork = item_result(result, "3")
    # W1 4.000 x 0.230 x 2.800 = 2.576, less its door 1.000 x 0.230 x 2.100 = 0.483, and
    # W2 2.000 x 0.230 x 2.800 = 1.288: 3.381. W3 adds nothing, and says so.
    assert (brickwork.total, brickwork.status) == (D("3.381"), "MISSING_INFO")
    (line,) = [ln for ln in brickwork.lines if ln.quantity is None]
    assert (line.sources, line.status) == (["W3"], "MISSING_INFO")
    assert "length_mm" in " ".join(line.notes)
    assert [statuses(result, c) for c in "124"] == ["CALCULATED"] * 3
    (issue,) = unfinished(result)
    assert (issue.severity, issue.entities) == ("ERROR", ["W3"])
    assert "left out" in issue.message


def test_a_wall_of_another_thickness_is_not_said_to_be_missing_from_an_item():
    raw = data(walls=[{**wall("W3", 1, 115), "length_mm": None}])
    result = measured(raw)
    assert statuses(result, "3") == "CALCULATED"  # item 3 is the 230 mm walls
    assert len(unfinished(result)) == 1  # still an error: nothing measures the row


def test_an_untagged_opening_is_missing_where_it_would_be_deducted():
    raw = data(openings=[opening("O2", None, spaces=["R2"], wall="W2")])
    result = measured(raw)
    plaster = {ln.location: ln for ln in item_result(result, "2").lines if ln.quantity is None}
    assert len(plaster) == 1 and "O2" in next(iter(plaster.values())).sources
    (gap,) = [ln for ln in item_result(result, "3").lines if ln.quantity is None]
    assert gap.sources == ["O2", "W2"]
    doors = item_result(result, "4")
    # The door known is counted; the opening without a type may be another.
    assert (doors.total, doors.status) == (D("1.000"), "MISSING_INFO")
    floor = {ln.sources[0]: str(ln.status) for ln in item_result(result, "1").lines}
    assert floor["R2"] == "NEEDS_REVIEW"  # a door's sill would add a strip to its floor
    assert floor["R1"] == "CALCULATED"
    assert [i.entities for i in unfinished(result)] == [["O2"]]


def test_an_unfinished_room_takes_its_openings_with_it_and_they_say_so():
    raw = data()
    raw["rooms"][0]["length_mm"] = None
    result = measured(raw)
    floor = item_result(result, "1")
    # R2 alone: 3.000 x 3.000 = 9.000 (R1, 3.600 x 3.200, and the sill of its door are out).
    assert (floor.total, floor.status) == (D("9.000"), "MISSING_INFO")
    assert [ln.sources for ln in floor.lines if ln.quantity is None] == [["R1"]]
    deduction = [ln for ln in item_result(result, "3").lines if "O1" in ln.sources]
    assert deduction and {str(ln.status) for ln in deduction} == {"NEEDS_REVIEW"}
    assert [i.entities for i in unfinished(result)] == [["R1"]]  # the cause, once


def test_an_unfinished_opening_marks_what_it_would_be_deducted_from():
    raw = data(openings=[{**opening("O2", "D1", spaces=["R2"], wall="W2"), "count": 0}])
    result = measured(raw)
    for code, entity in (("1", "R2"), ("2", "R2"), ("3", "W2")):
        lines = [ln for ln in item_result(result, code).lines if entity in ln.sources]
        assert lines and {str(ln.status) for ln in lines} == {"NEEDS_REVIEW"}, code
        assert any("O2" in note for ln in lines for note in ln.notes)
    assert statuses(result, "4") == "MISSING_INFO"
    assert {str(ln.status) for ln in item_result(result, "2").lines if "R1" in ln.sources} == {
        "CALCULATED"
    }


def test_boq_items_not_finished_wait_and_the_others_are_measured():
    lines = [
        {"level": "GF", "description": "Sleeves", "nos": 4},
        {"level": "GF", "description": None, "nos": 1},
        {"level": "2F", "description": "Upstairs", "nos": 3},
    ]
    raw = data()
    raw["boq_items"] += [
        {"code": "5", "description": "Skirting", "unit": "Sqm", "calculator": "skirting"},
        {"code": "6", "description": "Sleeves", "unit": "Nos", "calculator": "manual",
         "extra_lines": lines},
        {"code": "3", "description": "Another number 3", "unit": "Cum", "calculator": "manual"},
        {"code": None, "description": "No number", "unit": "Sqm", "calculator": None},
        {"code": "7", "description": "No unit", "unit": None, "calculator": None},
        {"code": "8", "description": "Filling", "unit": "Cum", "calculator": "derived",
         "derived": [{"level": "GF", "description": "From 99", "from_item": "99"}]},
        {"code": "9", "description": "Not looked at yet", "unit": "Cum", "calculator": None},
    ]  # fmt: skip
    result = measured(raw)
    items = {i.item.code: i for i in result.items}
    assert list(items) == ["1", "2", "3", "4", "5", "6", "3 (row 7)", "(row 8)", "8", "9"]
    assert (items["5"].total, items["5"].status) == (None, "MISSING_INFO")
    assert "finish" in " ".join(items["5"].lines[0].notes)
    # The line typed in full: 4. The blank one and the one on no level are left out, each said.
    assert (items["6"].total, items["6"].status) == (D("4.000"), "MISSING_INFO")
    assert sum(ln.quantity is None for ln in items["6"].lines) == 2
    assert (items["8"].total, items["8"].status) == (None, "MISSING_INFO")
    assert items["1"].status == items["4"].status == "CALCULATED"
    said = {tuple(i.entities): i.message for i in unfinished(result)}
    assert any("No unit" in m and "left out" in m for m in said.values())
    # An item nobody has mapped yet is no mistake: it only waits.
    (waiting,) = [i for i in result.issues if i.code == "ITEMS_NOT_MEASURED"]
    assert waiting.entities == ["boq:9"]


def test_items_in_a_circle_wait_and_the_rest_is_measured():
    raw = data()
    for code, other in (("5", "6"), ("6", "5")):
        raw["boq_items"].append(
            item(code, "derived", derived=[{"level": "GF", "description": "d", "from_item": other}])
        )
    result = measured(raw)
    assert [item_result(result, c).total for c in "56"] == [None, None]
    assert statuses(result, "1") == "CALCULATED"


def test_a_level_keeps_what_is_right_about_it():
    raw = data()
    raw["levels"][0].update(name=None, plaster_height_mm=0)
    raw["levels"].append({"id": None, "name": "No id"})
    raw["rooms"].append({**room("R3", finishes=FINISHES), "level": "9F"})
    result = measured(raw)
    assert result.model.levels[0].id == "GF" and len(result.model.levels) == 1
    # No plaster height: missing, never 0. The floors of R1 (3.600 x 3.200 = 11.520) and R2
    # (9.000) do not need it; R1's door sill strip is 1.000 x 0.115 = 0.115 when it is measured.
    assert item_result(result, "2").total is None
    assert item_result(result, "1").total >= D("20.520")
    assert statuses(result, "1") == "MISSING_INFO"  # R3 is on no level
    assert {tuple(i.entities) for i in unfinished(result)} == {("GF",), (), ("R3",)}


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"levels": []}, "level"),
        ({"boq_items": []}, "boq_items"),
        ({"romos": []}, "romos"),
        ({"rooms": None}, "rooms"),
        ({"schema_version": "9.9"}, "9.9"),
    ],
)
def test_what_leaves_nothing_to_measure_is_still_refused(change, says):
    found = measurable({**data(), **change})
    assert found.model is None
    assert any(says in p for p in found.problems)


@cache
def _example(name: str):
    """An example's model as written, and its takeoff (read only)."""
    raw = yaml.safe_load((EXAMPLES / f"sample_{name}.yaml").read_text(encoding="utf-8"))
    return raw, measured(raw)


def _mutations():
    """One field of one entry blanked, for every field an entry of the examples has."""
    for name in ("hostel", "frame"):
        for key, entries in _example(name)[0].items():
            if not isinstance(entries, list) or not entries:
                continue
            for n in sorted({0, len(entries) - 1}):
                for field in entries[n]:
                    yield pytest.param(name, key, n, field, id=f"{name}-{key}-{n}-{field}")


@pytest.mark.parametrize(("name", "key", "n", "field"), list(_mutations()))
def test_nothing_goes_missing_without_a_word(name, key, n, field):
    """Whatever single value is blanked: the rest is measured, and an item whose total is no
    longer what it was never says CALCULATED."""
    given, whole = _example(name)
    raw = copy.deepcopy(given)
    raw[key][n][field] = None
    found = measurable(raw)
    if found.model is None:  # the only level, or the only item
        assert found.problems and len(raw[key]) == 1
        return
    result = run_takeoff(found.model, rules(), partial=found.partial)
    now = {i.item.code: i for i in result.items}
    strict = validate_model_data(raw)[0]
    if strict is None:
        assert unfinished(result) or key == "boq_items"
        assert any(i.severity == "ERROR" for i in result.issues)
    for before in whole.items:
        after = now.get(before.item.code)
        if after is None:  # an item without its number or unit
            assert key == "boq_items" and raw[key][n].get("description") != before.item.code
            continue
        if after.total != before.total and strict is None:
            assert str(after.status) in ("MISSING_INFO", "NEEDS_REVIEW"), before.item.code


# -- in the app -----------------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path) -> TestClient:
    return TestClient(create_app(tmp_path / "data"))


def _project(client, raw: dict, name: str = "Synthetic draft") -> str:
    pid = client.post("/api/projects", json={"name": name}).json()["id"]
    assert client.put(f"/api/projects/{pid}/model", json=raw).status_code == 200
    return pid


def test_a_draft_is_measured_exported_and_checked_but_never_ready(client, tmp_path):
    raw = data(walls=[{"id": "W3", "level": "GF"}])
    pid = _project(client, raw)
    base = f"/api/projects/{pid}"
    result = client.post(f"{base}/takeoff")
    assert result.status_code == 200
    items = {i["code"]: i for i in result.json()["items"]}
    assert (items["1"]["status"], items["3"]["status"]) == ("CALCULATED", "MISSING_INFO")
    # Every line with a quantity verified, the rule set confirmed: still not to be issued.
    marks = [ln["fingerprint"] for i in items.values() for ln in i["lines"] if ln["quantity"]]
    client.post(f"{base}/review", json={"fingerprints": marks})
    who = {"confirmed_by": "A. Engineer, EE", "confirmed_on": "2026-12-26", "checked": True}
    client.post(f"{base}/ruleset/confirm", json=who)
    ready = client.get(f"{base}/preflight").json()
    assert (ready["ready"], ready["issue_ready"]) == (False, False)
    checked = client.get(f"{base}/check").json()
    (finding,) = [f for f in checked["findings"] if f["code"] == "ROW_NOT_FINISHED"]
    assert (finding["severity"], finding["targets"]) == ("block", ["W3"])
    assert not any("cannot run" in text for text in checked["not_checked"])
    book = tmp_path / "draft.xlsx"
    book.write_bytes(client.get(f"{base}/export.xlsx").content)
    wb = openpyxl.load_workbook(book, data_only=True)
    assert all("DRAFT" in (ws.oddHeader.center.text or "") for ws in wb.worksheets)
    review = [str(c.value) for row in wb["Review"].iter_rows() for c in row if c.value]
    assert any("W3" in text and "left out" in text for text in review)


def test_an_estimate_measures_a_block_with_an_unfinished_row(client):
    raw = data(walls=[{"id": "W3", "level": "GF"}])
    one, two = _project(client, data(), "Block one"), _project(client, raw, "Block two")
    body = {
        "info": {"name_of_work": "Synthetic estimate"},
        "blocks": [
            {"id": "A", "name": "Block one", "project": one},
            {"id": "B", "name": "Block two", "project": two},
        ],
    }
    made = client.post("/api/estimates", json=body)
    assert made.status_code == 201, made.json()
    eid = made.json()["meta"]["id"]
    answer = client.post(f"/api/estimates/{eid}/takeoff")
    assert answer.status_code == 200, answer.json()
    items = {i["code"]: i for i in answer.json()["items"]}
    # Block A 3.381 + block B 3.381 (without W3, which it says).
    assert items["3"]["total"] == "6.762"
    assert items["3"]["block_status"] == {"A": "CALCULATED", "B": "MISSING_INFO"}
    assert items["3"]["status"] == "MISSING_INFO"


def test_a_level_without_a_name_does_not_stop_a_tender():
    found = measurable(data() | {"levels": [level(name=None)]})
    assert found.model.levels[0].name == "GF"
