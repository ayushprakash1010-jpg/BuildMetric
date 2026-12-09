"""Estimates of several blocks in the local web app: stored only when valid, each block one of
the app's projects measured with its own human review, a block that cannot be measured named
with its problems, and the workbook of all blocks. Synthetic data."""

from __future__ import annotations

import io
import shutil
from decimal import Decimal as D

import openpyxl
import pytest
import yaml
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from tests.helpers import make_model
from tests.test_app import _complete_floor, _floor, _upload
from tests.test_estimate import BLOCK_A, BLOCK_B, pit


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def client(data_dir):
    return TestClient(create_app(data_dir))


def _project(client, name, model=None) -> str:
    pid = client.post("/api/projects", json={"name": name}).json()["id"]
    if model is not None:
        saved = client.put(
            f"/api/projects/{pid}/model", json=model.model_dump(mode="json", exclude_none=True)
        )
        assert saved.json()["problems"] == []
    return pid


def _estimate(client, *blocks, name="Synthetic campus"):
    """blocks: (id, project id) pairs."""
    body = {
        "info": {"name_of_work": name},
        "blocks": [{"id": b, "name": f"Block {b}", "project": pid} for b, pid in blocks],
    }
    response = client.post("/api/estimates", json=body)
    assert response.status_code == 201, response.json()
    return response.json()["meta"]["id"]


def _items(result):
    return {i["code"]: i for i in result["items"]}


def _lines(client, pid):
    result = client.post(f"/api/projects/{pid}/takeoff").json()
    return [ln for item in result["items"] for ln in item["lines"]]


def test_an_estimate_of_two_projects(client):
    a = _project(client, "Block A project", BLOCK_A)
    b = _project(client, "Block B project", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))
    assert [e["id"] for e in client.get("/api/estimates").json()] == [eid]
    shown = client.get(f"/api/estimates/{eid}").json()
    assert shown["meta"]["blocks"] == 2
    assert [(s["id"], s["project_name"], s["problems"]) for s in shown["blocks"]] == [
        ("A", "Block A project", []),
        ("B", "Block B project", []),
    ]
    assert shown["sheets"] == {"A": "A", "B": "B"}

    result = client.post(f"/api/estimates/{eid}/takeoff").json()
    items = _items(result)
    # Item 1: A 1 x 3.6 x 3.2 = 11.520; B 2 x 4.0 x 3.0 = 24.000; 11.520 + 24.000 = 35.520.
    assert {k: D(v) for k, v in items["1"]["block_totals"].items()} == {
        "A": D("11.520"),
        "B": D("24.000"),
    }
    assert D(items["1"]["total"]) == D("35.520")
    # Item 2, only in B: 1 x 2.5 x 2.0 = 5.000.
    assert {k: D(v) for k, v in items["2"]["block_totals"].items()} == {"B": D("5.000")}
    assert D(items["2"]["total"]) == D("5.000")
    assert items["1"]["block_status"] == {"A": "CALCULATED", "B": "CALCULATED"}
    blocks = {blk["id"]: blk for blk in result["blocks"]}
    assert (blocks["A"]["project"], blocks["A"]["lines"], blocks["B"]["lines"]) == (a, 1, 2)
    assert blocks["A"]["verifications_lapsed"] == 0
    # Neither block's rule set is confirmed: each block says so, and so does the estimate.
    assert result["rules_confirmed"] is False
    unconfirmed = [i["block"] for i in result["issues"] if i["code"] == "RULESET_UNCONFIRMED"]
    assert unconfirmed == ["A", "B"]


def test_each_blocks_review_carries_into_the_estimate_and_its_workbook(client):
    a = _project(client, "Block A project", BLOCK_A)
    b = _project(client, "Block B project", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))
    # A reviewer verifies A's line and B's item-1 line in each project.
    for pid in (a, b):
        line = next(ln for ln in _lines(client, pid) if ln["item_code"] == "1")
        verified = client.post(
            f"/api/projects/{pid}/review", json={"fingerprints": [line["fingerprint"]]}
        )
        assert verified.json()["changed"] == 1
    result = client.post(f"/api/estimates/{eid}/takeoff").json()
    items = _items(result)
    assert items["1"]["block_status"] == {"A": "VERIFIED", "B": "VERIFIED"}
    assert items["1"]["status"] == "VERIFIED"  # both blocks' lines of item 1 verified
    assert items["2"]["status"] == "CALCULATED"  # B's item 2 not yet
    blocks = {blk["id"]: blk for blk in result["blocks"]}
    assert (blocks["A"]["verified"], blocks["B"]["verified"]) == (1, 1)

    book = openpyxl.load_workbook(
        io.BytesIO(client.get(f"/api/estimates/{eid}/export.xlsx").content)
    )
    statuses = [r[10] for r in book["A Measurement"].iter_rows(values_only=True) if r[9]]
    assert "VERIFIED" in statuses
    abstract = {r[1]: r for r in book["Abstract"].iter_rows(values_only=True) if r[1] == "1"}
    assert abstract["1"][-1] == "VERIFIED"
    table = _summary_blocks(book["Summary"])
    assert (table["A"]["Verified"], table["A"]["Verifications lapsed"]) == (1, 0)

    # A's room is made longer: its line changes, its verification lapses.
    model = client.get(f"/api/projects/{a}").json()["model"]
    model["rooms"][0]["length_mm"] = 3700
    client.put(f"/api/projects/{a}/model", json=model)
    again = client.post(f"/api/estimates/{eid}/takeoff").json()
    items = _items(again)
    assert items["1"]["block_status"] == {"A": "CALCULATED", "B": "VERIFIED"}
    assert items["1"]["status"] == "CALCULATED"
    # A: 1 x 3.7 x 3.2 = 11.840; 11.840 + 24.000 = 35.840
    assert D(items["1"]["total"]) == D("35.840")
    lapsed = {blk["id"]: blk["verifications_lapsed"] for blk in again["blocks"]}
    assert lapsed == {"A": 1, "B": 0}
    book = openpyxl.load_workbook(
        io.BytesIO(client.get(f"/api/estimates/{eid}/export.xlsx").content)
    )
    table = _summary_blocks(book["Summary"])
    assert (table["A"]["Verified"], table["A"]["Verifications lapsed"]) == (0, 1)
    assert (table["B"]["Verified"], table["B"]["Verifications lapsed"]) == (1, 0)
    actions = [x["action"] for x in client.get(f"/api/estimates/{eid}/audit").json()]
    assert actions.count("workbook exported") == 2


def _summary_blocks(ws):
    """The Summary's Blocks table: block id -> {header: value}."""
    rows = list(ws.iter_rows(values_only=True))
    start = next(i for i, r in enumerate(rows) if r[0] == "Block" and "Verified" in r)
    header = rows[start]
    table = {}
    for r in rows[start + 1 :]:
        if not r[0]:
            break
        table[r[0]] = dict(zip(header, r, strict=False))
    return table


def test_the_trace_sheet_says_where_each_blocks_entries_were_read(client, tmp_path):
    pid = _project(client, "From a drawing")
    did = _upload(client, pid, _floor(tmp_path)).json()["entry"]["id"]
    model = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"})
    client.put(f"/api/projects/{pid}/model", json=_complete_floor(model.json()["model"]))
    other = _project(client, "Typed by hand", BLOCK_A)
    eid = _estimate(client, ("PLAN", pid), ("A", other))
    book = openpyxl.load_workbook(
        io.BytesIO(client.get(f"/api/estimates/{eid}/export.xlsx").content), data_only=True
    )
    rows = list(book["Trace"].iter_rows(values_only=True))
    header = next(r for r in rows if r and r[0] == "Block")
    traced = [dict(zip(header, r, strict=False)) for r in rows[rows.index(header) + 1 :]]
    store = next(t for t in traced if t["Measured from"] == "GF-STORE-5700x3000")
    assert (store["Block"], store["Where read"]) == ("PLAN", "plan.pdf p.1")
    typed = next(t for t in traced if t["Block"] == "A")
    assert typed["Where read"] == "-"  # typed by hand: read from no drawing
    # Block PLAN's item 1 is the drawing's flooring (see test_app: 90.698); A's 11.520.
    abstract = next(r for r in book["Abstract"].iter_rows(values_only=True) if r[1] == "1")
    assert (D(str(abstract[4])), D(str(abstract[5])), D(str(abstract[6]))) == (
        D("90.698"),
        D("11.52"),
        D("102.218"),  # 90.698 + 11.520
    )


def test_a_block_that_cannot_be_measured_is_named_with_its_problems(client):
    a = _project(client, "Complete", BLOCK_A)
    draft = _project(client, "Still a draft")  # the starter model: no levels, no BOQ items
    eid = _estimate(client, ("A", a), ("B", draft))
    shown = client.get(f"/api/estimates/{eid}").json()
    states = {s["id"]: s for s in shown["blocks"]}
    assert states["A"]["problems"] == []
    assert any(p.startswith("levels") for p in states["B"]["problems"])

    for response in (
        client.post(f"/api/estimates/{eid}/takeoff"),
        client.get(f"/api/estimates/{eid}/export.xlsx"),
    ):
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["message"] == "block(s) B cannot be measured yet"
        assert list(detail["blocks"]) == ["B"]
        assert detail["blocks"]["B"]["project"] == draft
        assert detail["blocks"]["B"]["message"] == "the model is not complete"
        assert all(p.startswith("B: ") for p in detail["problems"])
        assert any(p.startswith("B: boq_items") for p in detail["problems"])


def test_a_project_removed_by_hand_is_reported_by_its_block(client, data_dir):
    a = _project(client, "Kept", BLOCK_A)
    gone = _project(client, "Removed later", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", gone))
    shutil.rmtree(data_dir / "projects" / gone)  # the app has no delete: a folder removed

    states = {s["id"]: s for s in client.get(f"/api/estimates/{eid}").json()["blocks"]}
    assert states["B"]["missing"] is True
    assert states["B"]["problems"] == [f"project {gone} not found: it was deleted or moved"]
    response = client.post(f"/api/estimates/{eid}/takeoff")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["blocks"]["B"]["message"] == "project not found"
    assert detail["problems"] == [
        f"B: project {gone} not found: it was deleted or moved; remove the block from the estimate"
    ]
    # Saved again with the block still in it: refused, naming the block.
    estimate = client.get(f"/api/estimates/{eid}").json()["estimate"]
    kept = client.put(f"/api/estimates/{eid}", json=estimate)
    assert kept.status_code == 422
    assert kept.json()["detail"]["problems"] == [f"block B: project {gone} not found"]
    # Without it, the estimate is saved and measures again.
    estimate["blocks"] = estimate["blocks"][:1]
    assert client.put(f"/api/estimates/{eid}", json=estimate).status_code == 200
    result = client.post(f"/api/estimates/{eid}/takeoff").json()
    assert [blk["id"] for blk in result["blocks"]] == ["A"]
    actions = client.get(f"/api/estimates/{eid}/audit").json()
    assert actions[0]["detail"] == [f"block B (Block B): project {gone} removed"]


def test_an_estimate_is_stored_only_when_valid(client, tmp_path):
    a = _project(client, "One", BLOCK_A)
    b = _project(client, "Two", BLOCK_B)

    def refused(body, *, eid=None):
        if eid is None:
            response = client.post("/api/estimates", json=body)
        else:
            response = client.put(f"/api/estimates/{eid}", json=body)
        assert response.status_code == 422, response.json()
        return response.json()["detail"]["problems"]

    def body(*blocks, **info):
        return {"info": {"name_of_work": "Campus", **info}, "blocks": list(blocks)}

    one = {"id": "A", "name": "Block A", "project": a}
    # Ids that differ only in case would give two sheets Excel takes for one.
    same = refused(body(one, {"id": "a", "name": "Block a", "project": b}))
    assert same == ["block ids 'A' and 'a' are the same (Excel ignores case in sheet names)"]
    # A file on this machine is never read by the app: blocks are its projects.
    path = refused(body({"id": "F", "name": "File", "model": str(tmp_path / "m.yaml")}))
    assert path == [
        "block F: in the app a block is one of its projects (project: id); a building model "
        "file (model: path) is read only by the command line"
    ]
    assert refused(body({"id": "X", "name": "X", "project": "no-such-project"})) == [
        "block X: project no-such-project not found"
    ]
    assert refused(body()) == ["blocks: List should have at least 1 item after validation, not 0"]
    assert any("Extra inputs" in p for p in refused({**body(one), "rates": {}}))
    colon = refused(body({**one, "id": "A:1"}))
    assert colon[0].endswith("Excel does not allow them in sheet names")
    assert client.get("/api/estimates").json() == []  # nothing was stored

    eid = _estimate(client, ("A", a))
    stored = client.get(f"/api/estimates/{eid}").json()["estimate"]
    # The same project twice; a block without its id: refused, the stored estimate unchanged.
    twice = {**stored, "blocks": [*stored["blocks"], {**stored["blocks"][0], "id": "B"}]}
    assert refused(twice, eid=eid) == ["an app project can be only one block of an estimate"]
    assert any(p.startswith("blocks[0]") for p in refused(body({"name": "?"}), eid=eid))
    assert client.get(f"/api/estimates/{eid}").json()["estimate"] == stored

    # Valid changes are stored, and the audit log says what changed.
    changed = {
        "info": {"name_of_work": "Campus, phase 2", "client": "Synthetic client"},
        "blocks": [
            {"id": "TWO", "name": "Second", "project": b},
            {"id": "ONE", "name": "Block A", "project": a},
        ],
    }
    shown = client.put(f"/api/estimates/{eid}", json=changed).json()
    assert shown["meta"]["name"] == "Campus, phase 2"
    assert shown["estimate"]["blocks"][0] == {"id": "TWO", "name": "Second", "project": b}
    log = client.get(f"/api/estimates/{eid}/audit").json()
    assert log[0]["action"] == "estimate changed"
    assert log[0]["detail"] == [
        "name of work changed",
        "client changed",
        f"block TWO (Second): project {b} added",
        "block A renamed ONE",
    ]
    changed["blocks"].reverse()
    client.put(f"/api/estimates/{eid}", json=changed)
    log = client.get(f"/api/estimates/{eid}/audit").json()
    assert log[0]["detail"] == ["blocks reordered"]
    assert log[-1]["action"] == "estimate created"
    assert shown["estimate"]["info"]["client"] == "Synthetic client"


def test_unknown_or_unsafe_estimate_ids_are_not_found(client):
    assert client.get("/api/estimates/nope").status_code == 404
    assert client.get("/api/estimates/..%2F..%2Fprojects").status_code == 404
    assert client.post("/api/estimates/NOPE/takeoff").status_code == 404
    assert client.put("/api/estimates/NOPE", json={}).status_code == 404
    assert client.get("/api/estimates/nope/export.xlsx").status_code == 404


def test_an_estimate_file_broken_by_hand_is_reported(client, data_dir):
    a = _project(client, "One", BLOCK_A)
    eid = _estimate(client, ("A", a))
    (data_dir / "estimates" / eid / "estimate.yaml").write_text(
        "info: {name_of_work: x}\nblocks: [{id: 'A?', name: A, project: " + a + "}]\n",
        encoding="utf-8",
    )
    response = client.get(f"/api/estimates/{eid}")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["message"] == f"the stored estimate {eid} is not valid"
    assert "Excel does not allow them in sheet names" in detail["problems"][0]
    assert client.post(f"/api/estimates/{eid}/takeoff").status_code == 422
    # Saving a valid estimate over it mends it.
    fixed = {"info": {"name_of_work": "x"}, "blocks": [{"id": "A", "name": "A", "project": a}]}
    assert client.put(f"/api/estimates/{eid}", json=fixed).status_code == 200
    log = client.get(f"/api/estimates/{eid}/audit").json()
    assert log[0]["detail"] == ["the stored estimate was not valid: replaced"]
    # Not even YAML: said so, and mended the same way.
    (data_dir / "estimates" / eid / "estimate.yaml").write_text("info: [", encoding="utf-8")
    broken = client.get(f"/api/estimates/{eid}").json()["detail"]
    assert broken["problems"][0].startswith("not valid YAML")
    assert client.put(f"/api/estimates/{eid}", json=fixed).status_code == 200


def test_blocks_measured_by_other_rules_or_units_need_review(client):
    a = _project(client, "One", make_model(items=[pit("9", "Cum", 2000, 1000, 500)]))
    b = _project(client, "Two", make_model(items=[pit("9", "Sqm", 2000, 1500)]))
    eid = _estimate(client, ("A", a), ("B", b))
    result = client.post(f"/api/estimates/{eid}/takeoff").json()
    nine = _items(result)["9"]
    # A: 1 x 2.0 x 1.0 x 0.5 = 1.000 Cum; B: 1 x 2.0 x 1.5 = 3.000 Sqm: not added up.
    assert {k: D(v) for k, v in nine["block_totals"].items()} == {"A": D("1"), "B": D("3")}
    assert (nine["total"], nine["status"]) == (None, "NEEDS_REVIEW")
    own = [(i["block"], i["code"]) for i in result["issues"] if i["block"] is None]
    assert own == [(None, "BLOCK_ITEM_UNIT_DIFFERS")]

    # B's rule set edited (2 decimals) under its own id: the blocks' rules differ.
    url = f"/api/projects/{b}/ruleset"
    data = yaml.safe_load(client.get(f"{url}.yaml").content)
    data["id"] = "two_decimals"
    data["rounding"]["quantity_decimals"] = 2
    uploaded = client.post(f"{url}.yaml", files={"file": ("r.yaml", yaml.safe_dump(data))})
    assert uploaded.status_code == 200
    # A's rule set confirmed by a named engineer; B's still a draft.
    who = {"confirmed_by": "A. Engineer, EE", "confirmed_on": "2026-12-09", "checked": True}
    client.post(f"/api/projects/{a}/ruleset/confirm", json=who)
    result = client.post(f"/api/estimates/{eid}/takeoff").json()
    codes = [i["code"] for i in result["issues"] if i["block"] is None]
    assert codes == ["BLOCK_RULESETS_DIFFER", "BLOCK_ITEM_UNIT_DIFFERS"]
    rules = {blk["id"]: blk["ruleset"] for blk in result["blocks"]}
    assert (rules["A"]["status"], rules["B"]["ref"]) == ("CONFIRMED", "two_decimals@0.7.0")
    assert result["rules_confirmed"] is False
    book = openpyxl.load_workbook(
        io.BytesIO(client.get(f"/api/estimates/{eid}/export.xlsx").content)
    )
    assert book["Summary"]["A3"].value.startswith(
        "Not confirmed: rule set two_decimals@0.7.0 is DRAFT_UNCONFIRMED in block(s) B."
    )


def test_a_priced_estimate_in_the_app(client):
    """The agreement, extra items and charges are kept with the estimate (stored, shown, saved
    back by the app as it loaded them), audited when they change, priced by the engine and
    exported in the workbook's priced Abstract and Extra Items sheet."""
    a = _project(client, "Block A project", BLOCK_A)
    b = _project(client, "Block B project", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))
    shown = client.get(f"/api/estimates/{eid}").json()["estimate"]
    shown["agreement"] = [
        {"heading": "Flooring"},
        {"code": "1", "description": "Synthetic item 1", "unit": "Sqm", "qty": 40, "rate": "512.5"},
    ]
    shown["extra_items"] = [
        {
            "code": "2",
            "description": "Synthetic item 2",
            "unit": "Sqm",
            "rate": 300,
            "rate_source": "Synthetic rate analysis 1",
        },
    ]
    shown["charges"] = {
        "agreement": [{"name": "Premium", "percent": "2.5", "base": "total", "citation": "S"}]
    }
    saved = client.put(f"/api/estimates/{eid}", json=shown)
    assert saved.status_code == 200, saved.json()
    # As the app loads it and saves it back unchanged (the Blocks tab's draft): nothing lost.
    again = saved.json()["estimate"]
    assert again["agreement"][1]["rate"] == "512.5"
    assert client.put(f"/api/estimates/{eid}", json=again).json()["estimate"] == again
    stored = yaml.safe_load(client.app.state.store.estimate_bytes(eid))
    assert stored["charges"]["agreement"][0]["base"] == "total"
    changes = [entry["detail"] for entry in client.get(f"/api/estimates/{eid}/audit").json()]
    assert any("agreement changed" in str(d) and "charges changed" in str(d) for d in changes)

    amounts = client.post(f"/api/estimates/{eid}/takeoff").json()["amounts"]
    [one] = amounts["agreement"]["lines"]
    # Item 1: agreement 40 x 512.5 = 20500.00; measured 35.520 x 512.5 = 18204.00.
    assert (D(one["agreement_amount"]), D(one["measured_amount"])) == (D("20500.00"), D("18204.00"))
    # Premium 2.5 % of 20500.00 = 512.50 and of 18204.00 = 455.10.
    [premium] = amounts["agreement"]["charges"]
    assert (D(premium["agreement"]), D(premium["measured"])) == (D("512.50"), D("455.10"))
    # Extra item 2: 5.000 x 300 = 1500.00. Grand totals: ROUND(20500.00 + 512.50, 0) = 21013;
    # ROUND(18204.00 + 455.10 + 1500.00, 0) = ROUND(20159.10, 0) = 20159.
    assert D(amounts["extra"]["measured_total"]) == D("1500.00")
    assert D(amounts["agreement_grand_total"]) == D("21013")
    assert D(amounts["measured_grand_total"]) == D("20159")

    exported = client.get(f"/api/estimates/{eid}/export.xlsx")
    assert exported.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(exported.content), data_only=True)
    assert book.sheetnames[:3] == ["Summary", "Abstract", "Extra Items"]
    assert book["Abstract"]["A2"].value == "Abstract of Cost - all blocks"
