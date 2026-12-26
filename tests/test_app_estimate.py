"""Estimates of several blocks in the local web app: stored only when valid, each block one of
the app's projects measured with its own human review, a block that cannot be measured named
with its problems, and the workbook of all blocks. Synthetic data."""

from __future__ import annotations

import io
from decimal import Decimal as D

import openpyxl
import pytest
import yaml
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.app.objects import KeyRuleError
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


def test_a_project_removed_by_hand_is_reported_by_its_block(client):
    a = _project(client, "Kept", BLOCK_A)
    gone = _project(client, "Removed later", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", gone))
    # The app has no delete: a project folder removed by hand. Its audit log is never deleted
    # through the store (M10d), so the test removes what a project is found by: its meta.json.
    store = client.app.state.store
    with pytest.raises(KeyRuleError):
        store.docs.delete_prefix(f"projects/{gone}")
    store.docs.delete(f"projects/{gone}/meta.json")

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
    assert refused(body()) == ["blocks: add at least one block"]
    assert any("not a field BuildMetric knows" in p for p in refused({**body(one), "rates": {}}))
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


def test_an_estimate_file_broken_by_hand_is_reported(client):
    a = _project(client, "One", BLOCK_A)
    eid = _estimate(client, ("A", a))
    docs, key = client.app.state.store.docs, f"estimates/{eid}/estimate.yaml"
    text = "info: {name_of_work: x}\nblocks: [{id: 'A?', name: A, project: " + a + "}]\n"
    docs.put(key, text.encode("utf-8"))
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
    docs.put(key, b"info: [")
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
    assert (rules["A"]["status"], rules["B"]["ref"]) == ("CONFIRMED", "two_decimals@0.10.0")
    assert result["rules_confirmed"] is False
    book = openpyxl.load_workbook(
        io.BytesIO(client.get(f"/api/estimates/{eid}/export.xlsx").content)
    )
    assert book["Summary"]["A3"].value.startswith(
        "Not confirmed: rule set two_decimals@0.10.0 is DRAFT_UNCONFIRMED in block(s) B."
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


# ------------------------------------------------------------------------------------------
# The agreement: a BOQ file's items with their quantities and rates, and the blocks' items


def _boq_file() -> bytes:
    """A synthetic agreement BOQ: item 1 whose amount agrees, item 2 whose amount does not,
    item 3 whose quantity is words, a row without a number, one in a unit the estimate does not
    know, and items 9 and 7 that the estimate already has."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "BOQ"
    for row in [
        ["Item No.", "Description", "Unit", "Agreement Qty", "Rate", "Amount"],
        [None, "Flooring"],
        ["1", "Vitrified tile flooring", "Sqm", 40, "512.50", 20500],
        ["2", "Kota stone flooring", "Sqm", "5.5", 400, 2250],
        [None, "Skirting:"],
        ["3", "Tile skirting", "Rmt", "as per actual", 120, None],
        [None, "An item without a number", "Sqm", 1, 1, 1],
        ["4", "Cement", "Bags", 10, 300, 3000],
        ["9", "Already in the agreement", "Sqm", 1, 2, 2],
        ["7", "An extra item of the estimate", "Nos", 1, 2, 2],
    ]:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _with_contract(client, eid):
    shown = client.get(f"/api/estimates/{eid}").json()["estimate"]
    shown["agreement"] = [
        {"code": "9", "description": "Synthetic item 9", "unit": "Sqm", "qty": "1", "rate": "2"}
    ]
    shown["extra_items"] = [
        {
            "code": "7",
            "description": "Synthetic item 7",
            "unit": "Nos",
            "rate": "15.75",
            "rate_source": "Synthetic rate analysis 7",
        }
    ]
    saved = client.put(f"/api/estimates/{eid}", json=shown)
    assert saved.status_code == 200, saved.json()


def _import(client, eid, **form):
    files = {"file": ("agreement.xlsx", io.BytesIO(_boq_file()))}
    return client.post(f"/api/estimates/{eid}/boq/import", files=files, data=form)


def test_the_agreement_has_the_text_of_the_items_its_lines_are_parts_of(client):
    eid = _estimate(client, ("A", _project(client, "Block A project", BLOCK_A)))
    text = (
        "Item No.,Description,Unit,Qty,Rate\n,FINISHING,,,\n13.4,Cement plaster of mix 1:6,,,\n"
        "13.4.1,12 mm thick,sqm,100,250\n13.4.2,15 mm thick,sqm,50,290\n14.1,Kota stone,,20,900\n"
    )
    url = f"/api/estimates/{eid}/boq/import"
    preview = client.post(url, files={"file": ("a.csv", text)}).json()["rows"]
    assert [(r["code"], r["addable"], r["why"]) for r in preview] == [
        ("13.4.1", True, None),
        ("13.4.2", True, None),
        ("14.1", False, "no unit in the file: add the item by hand"),
    ]
    done = client.post(url, files={"file": ("a.csv", text)}, data={"apply": "true"}).json()
    agreement = done["estimate"]["estimate"]["agreement"]
    assert [r.get("heading") or r["description"] for r in agreement] == [
        "FINISHING",
        "Cement plaster of mix 1:6: 12 mm thick",
        "Cement plaster of mix 1:6: 15 mm thick",
    ]
    assert [(r["code"], r["qty"], r["rate"]) for r in agreement[1:]] == [
        ("13.4.1", "100", "250"),
        ("13.4.2", "50", "290"),
    ]


def test_a_boq_file_is_previewed_for_the_agreement_without_storing_anything(client):
    a = _project(client, "Block A project", BLOCK_A)
    b = _project(client, "Block B project", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))
    _with_contract(client, eid)
    before = client.app.state.store.estimate_bytes(eid)
    response = _import(client, eid)
    assert response.status_code == 200, response.json()
    out = response.json()
    assert client.app.state.store.estimate_bytes(eid) == before
    assert out["item_decimals"] == 2
    assert "Read quantities from 'Agreement Qty', rates from 'Rate', amounts from 'Amount'" in (
        " ".join(out["notes"])
    )
    rows = {row["description"]: row for row in out["rows"]}
    one = rows["Vitrified tile flooring"]
    # The figures as the file writes them, exact: 40, 512.50, 20500.
    assert (one["qty"], one["rate"], one["amount"]) == ("40", "512.50", "20500")
    # 40 x 512.50 = 20500.00, ROUND to 2 decimals: the file's 20500 agrees.
    assert (one["computed_amount"], one["amount_differs"], one["review_note"]) == (
        "20500.00",
        False,
        None,
    )
    assert (one["key"], one["state"], one["addable"], one["heading"]) == (
        "BOQ!3",
        "new",
        True,
        "Flooring",
    )
    two = rows["Kota stone flooring"]
    # 5.5 x 400 = 2200.00, not the file's 2250: a note to check, no figure changed.
    assert (two["qty"], two["rate"], two["amount"]) == ("5.5", "400", "2250")
    assert (two["computed_amount"], two["amount_differs"]) == ("2200.00", True)
    assert two["review_note"] == (
        "Imported from sheet BOQ, row 4: the file's amount 2250 is not ROUND(5.5 x 400, 2) = "
        "2200.00, as the estimate prices it: check the quantity and the rate."
    )
    three = rows["Tile skirting"]
    assert (three["qty"], three["qty_text"], three["computed_amount"]) == (
        None,
        "as per actual",
        None,
    )
    assert three["review_note"] == (
        "Imported from sheet BOQ, row 6: the file's quantity 'as per actual' is not a number."
    )
    assert (three["heading"], three["state"], three["addable"]) == ("Skirting:", "new", True)
    states = {row["description"]: (row["state"], row["addable"]) for row in out["rows"]}
    assert states["An item without a number"] == ("no_code", False)
    assert states["Cement"] == ("unit_unknown", False)
    assert states["Already in the agreement"] == ("in_agreement", False)
    assert states["An extra item of the estimate"] == ("extra_item", False)


def test_the_rows_chosen_are_added_to_the_agreement_with_their_headings_and_notes(client):
    a = _project(client, "Block A project", BLOCK_A)
    b = _project(client, "Block B project", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))
    _with_contract(client, eid)
    response = _import(client, eid, apply="true")
    assert response.status_code == 200, response.json()
    out = response.json()
    assert out["imported"] == {"items": 3, "headings": 2, "updated": 0, "review_notes": 2}
    agreement = out["estimate"]["estimate"]["agreement"]
    assert [row.get("heading") or row["code"] for row in agreement] == [
        "9",
        "Flooring",
        "1",
        "2",
        "Skirting:",
        "3",
    ]
    one, two, three = agreement[2], agreement[3], agreement[5]
    # Exact decimal strings, stored, shown and read back alike: no float drift.
    assert one == {
        "code": "1",
        "description": "Vitrified tile flooring",
        "unit": "Sqm",
        "qty": "40",
        "rate": "512.50",
    }
    assert two["review_note"].startswith("Imported from sheet BOQ, row 4: the file's amount 2250")
    assert "qty" not in three and three["rate"] == "120" and "review_note" in three
    stored = yaml.safe_load(client.app.state.store.estimate_bytes(eid))
    assert stored["agreement"][2]["rate"] == "512.50"
    assert client.get(f"/api/estimates/{eid}").json()["estimate"]["agreement"] == agreement
    [entry] = [e for e in client.get(f"/api/estimates/{eid}/audit").json() if "BOQ" in e["action"]]
    assert entry["detail"] == [
        "agreement.xlsx: 3 item(s), 2 heading(s)",
        "2 item(s) with a review note on the file's figures",
    ]

    result = client.post(f"/api/estimates/{eid}/takeoff").json()
    found = {line["code"]: line for line in result["amounts"]["agreement"]["lines"]}
    # Item 1: 40 x 512.50 = 20500.00; measured A 3.6 x 3.2 = 11.520 + B 2 x 4.0 x 3.0 =
    # 24.000, 35.520 x 512.50 = 18204.00.
    assert (found["1"]["agreement_amount"], found["1"]["measured_amount"]) == (
        "20500.00",
        "18204.00",
    )
    assert found["1"]["status"] == "CALCULATED"
    # Item 2, noted: 5.5 x 400 = 2200.00; measured 2.5 x 2.0 = 5.000 x 400 = 2000.00. Priced,
    # but to review until the note is cleared.
    assert (found["2"]["agreement_amount"], found["2"]["measured_amount"]) == (
        "2200.00",
        "2000.00",
    )
    assert found["2"]["status"] == "NEEDS_REVIEW"
    notes = [i["entities"] for i in result["issues"] if i["code"] == "AGREEMENT_REVIEW_NOTE"]
    assert notes == [["2"], ["3"]]
    # Item 3 has no quantity: no agreement amount, never 0.
    assert (found["3"]["agreement_amount"], found["3"]["agreement_status"]) == (
        None,
        "MISSING_INFO",
    )

    # The note cleared by a person: item 2 is priced without review.
    shown = client.get(f"/api/estimates/{eid}").json()["estimate"]
    shown["agreement"][3].pop("review_note")
    assert client.put(f"/api/estimates/{eid}", json=shown).status_code == 200
    result = client.post(f"/api/estimates/{eid}/takeoff").json()
    found = {line["code"]: line for line in result["amounts"]["agreement"]["lines"]}
    assert found["2"]["status"] == "CALCULATED"


def test_rows_that_cannot_be_added_are_refused_and_nothing_is_stored(client):
    a = _project(client, "Block A project", BLOCK_A)
    eid = _estimate(client, ("A", a))
    _with_contract(client, eid)
    before = client.app.state.store.estimate_bytes(eid)
    response = _import(client, eid, apply="true", rows=["BOQ!3", "BOQ!8", "BOQ!9", "BOQ!99"])
    assert response.status_code == 422
    assert response.json()["detail"]["problems"] == [
        "row BOQ!99: not in the file as read",
        "row BOQ!8 (4): unit 'Bags' is not one the estimate knows",
        "row BOQ!9 (9): already in the agreement",
    ]
    assert client.app.state.store.estimate_bytes(eid) == before
    # Only the rows named, without headings when asked so.
    response = _import(client, eid, apply="true", rows=["BOQ!4"], headings="false")
    agreement = response.json()["estimate"]["estimate"]["agreement"]
    assert [row["code"] for row in agreement] == ["9", "2"]


def test_the_file_amounts_are_not_checked_without_amount_rules(client):
    a = _project(client, "Block A project", BLOCK_A)
    url = f"/api/projects/{a}/ruleset"
    data = yaml.safe_load(client.get(f"{url}.yaml").content)
    data["id"], data["version"] = "without_amounts", "0.6.0"
    data.pop("amounts")
    data["citations"] = {k: v for k, v in data["citations"].items() if not k.startswith("amounts.")}
    uploaded = client.post(f"{url}.yaml", files={"file": ("r.yaml", yaml.safe_dump(data))})
    assert uploaded.status_code == 200, uploaded.json()
    eid = _estimate(client, ("A", a))
    out = _import(client, eid).json()
    assert out["item_decimals"] is None
    assert out["notes"][-1].startswith("The file's amounts were not checked: ")
    two = next(row for row in out["rows"] if row["code"] == "2")
    # No rounding to check against: nothing computed, nothing claimed to differ.
    assert (two["computed_amount"], two["amount_differs"], two["review_note"]) == (
        None,
        False,
        None,
    )


def test_the_agreement_is_started_from_the_blocks_items_without_figures(client):
    a = _project(client, "Block A project", BLOCK_A)
    b = _project(client, "Block B project", BLOCK_B)
    c = _project(client, "Block C project", make_model(items=[pit("2", "Cum", 2000, 1000, 500)]))
    eid = _estimate(client, ("A", a), ("B", b))
    out = client.post(f"/api/estimates/{eid}/agreement/seed").json()
    assert (out["added"], out["skipped"]) == (["1", "2"], [])
    # Code, description and unit only: quantity and rate missing, never 0.
    assert out["estimate"]["estimate"]["agreement"] == [
        {"code": "1", "description": "Synthetic item 1", "unit": "Sqm"},
        {"code": "2", "description": "Synthetic item 2", "unit": "Sqm"},
    ]
    again = client.post(f"/api/estimates/{eid}/agreement/seed").json()
    assert again["added"] == []
    actions = [e["action"] for e in client.get(f"/api/estimates/{eid}/audit").json()]
    assert actions.count("agreement started from the blocks' BOQ items") == 1

    other = _estimate(client, ("A", a), ("B", b), ("C", c), name="Other campus")
    out = client.post(f"/api/estimates/{other}/agreement/seed").json()
    assert out["added"] == ["1"]
    assert out["skipped"] == ["2: the blocks measure it in different units"]


def _update_file() -> bytes:
    """Item 9 again (rate 2 -> 2.75, quantity left blank), item 7 is an extra item, item 8 with
    a negative rate, item 6 in a unit the agreement does not give it."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "BOQ"
    for row in [
        ["Item No.", "Description", "Unit", "Agreement Qty", "Rate", "Amount"],
        ["9", "Item 9 as the file words it", "Sqm", None, "2.75", None],
        ["6", "Item 6", "Rmt", 3, 4, 12],
        ["8", "Item 8", "Sqm", 1, -5, -5],
        ["5", "Item 5", "Sqm", "-2", 1, -2],
    ]:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_matching_agreement_items_are_updated_only_when_asked(client):
    a = _project(client, "Block A project", BLOCK_A)
    eid = _estimate(client, ("A", a))
    shown = client.get(f"/api/estimates/{eid}").json()["estimate"]
    shown["agreement"] = [
        {"heading": "Synthetic heading"},
        {"code": "9", "description": "Synthetic item 9", "unit": "Sqm", "qty": "1", "rate": "2"},
        {"code": "6", "description": "Synthetic item 6", "unit": "Sqm", "qty": "3", "rate": "4"},
    ]
    assert client.put(f"/api/estimates/{eid}", json=shown).status_code == 200

    def send(**form):
        files = {"file": ("update.xlsx", io.BytesIO(_update_file()))}
        return client.post(f"/api/estimates/{eid}/boq/import", files=files, data=form)

    states = {r["code"]: (r["state"], r["addable"], r["why"]) for r in send().json()["rows"]}
    assert states["9"] == ("in_agreement", False, "already in the agreement")
    # Negative figures are refused in the preview, before anything is applied.
    assert states["8"] == (
        "negative",
        False,
        "the file's rate -5 is negative: an agreement rate is 0 or more",
    )
    assert states["5"] == (
        "negative",
        False,
        "the file's quantity -2 is negative: an agreement quantity is 0 or more",
    )

    rows = {r["code"]: r for r in send(update="true").json()["rows"]}
    nine = rows["9"]
    assert (nine["state"], nine["addable"]) == ("update", True)
    assert (nine["current_qty"], nine["current_rate"], nine["rate"]) == ("1", "2", "2.75")
    assert nine["review_note"] == (
        "Imported from sheet BOQ, row 2: the file gives no quantity: the agreement's 1 is kept."
    )
    assert rows["6"]["state"] == "unit_differs" and not rows["6"]["addable"]
    assert rows["6"]["why"] == "unit Rmt in the file, Sqm in the agreement: not updated"

    response = send(update="true", apply="true")
    assert response.status_code == 200, response.json()
    assert response.json()["imported"] == {
        "items": 0,
        "headings": 0,
        "updated": 1,
        "review_notes": 1,
    }
    # Updated in place: description, heading and order kept; the rate is the file's text, the
    # quantity the agreement's, the note says so.
    assert response.json()["estimate"]["estimate"]["agreement"] == [
        {"heading": "Synthetic heading"},
        {
            "code": "9",
            "description": "Synthetic item 9",
            "unit": "Sqm",
            "qty": "1",
            "rate": "2.75",
            "review_note": nine["review_note"],
        },
        {"code": "6", "description": "Synthetic item 6", "unit": "Sqm", "qty": "3", "rate": "4"},
    ]
    entry = client.get(f"/api/estimates/{eid}/audit").json()[0]
    assert "1 item(s) updated from the file: 9" in entry["detail"]
    # Naming a row whose unit differs is refused, and nothing is stored.
    before = client.app.state.store.estimate_bytes(eid)
    refused = send(update="true", apply="true", rows=["BOQ!3"])
    assert refused.status_code == 422
    assert client.app.state.store.estimate_bytes(eid) == before


def _original_ts_file() -> bytes:
    """Comparative/TS sheet containing Original TS columns alongside Agreement columns."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "TS"
    for row in [
        [
            "Item No.",
            "Description",
            "Unit",
            "Original T.S. Qty",
            "Original T.S. Rate",
            "Original T.S. Amount",
            "Agreement Qty",
            "Rate",
        ],
        ["1", "Item 1", "Sqm", "30", "18.00", "540.00", "40", "20"],
        ["2", "Unknown TS item", "Sqm", "5", "10", "50", "5", "10"],
        ["9", "Wrong unit", "Cum", "2", "10", "20", "2", "10"],
        ["10", "Negative rate", "Sqm", "2", "-5", "-10", "2", "10"],
    ]:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_original_import_progress_adjustments_and_deviation_api_flow(client):
    a = _project(client, "Dev A", BLOCK_A)
    b = _project(client, "Dev B", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))
    shown = client.get(f"/api/estimates/{eid}").json()["estimate"]
    shown["agreement"] = [
        {"code": "1", "description": "Flooring", "unit": "Sqm", "qty": "40", "rate": "20"},
        {"code": "9", "description": "Wrong unit test", "unit": "Sqm", "qty": "5", "rate": "10"},
        {"code": "10", "description": "Neg rate test", "unit": "Sqm", "qty": "5", "rate": "10"},
    ]
    shown["extra_items"] = [
        {
            "code": "X1",
            "description": "Extra item",
            "unit": "Nos",
            "rate": "50",
            "rate_source": "SOR",
        }
    ]
    shown["charges"] = {
        "agreement": [{"name": "GST", "percent": "18", "base": "total", "citation": "Tax"}],
        "extra": [],
    }
    assert client.put(f"/api/estimates/{eid}", json=shown).status_code == 200

    # Preview Original T.S. import (prefers Original TS columns; blocks invalid rows).
    files = {"file": ("ts.xlsx", io.BytesIO(_original_ts_file()))}
    prev = client.post(f"/api/estimates/{eid}/original/import", files=files).json()
    states = {r["code"]: (r["state"], r["addable"], r["qty"], r["rate"]) for r in prev["rows"]}
    assert states["1"] == ("new", True, "30", "18.00")
    assert states["2"][:2] == ("not_in_agreement", False)
    assert states["9"][:2] == ("unit_differs", False)
    assert states["10"][:2] == ("negative", False)

    # Apply ticks item 1 only; rejected on unknown rows or non-addable rows.
    assert (
        client.post(
            f"/api/estimates/{eid}/original/import",
            files={"file": ("ts.xlsx", io.BytesIO(_original_ts_file()))},
            data={"apply": "true", "rows": ["TS!3"]},
        ).status_code
        == 422
    )
    applied = client.post(
        f"/api/estimates/{eid}/original/import",
        files={"file": ("ts.xlsx", io.BytesIO(_original_ts_file()))},
        data={"apply": "true"},
    )
    assert applied.status_code == 200
    assert applied.json()["imported"] == {"items": 1, "updated": 0, "review_notes": 0}

    # Add cumulative progress bills (item 1 over-executed to 50 > 35.520) and an adjustment.
    stored = applied.json()["estimate"]["estimate"]
    stored["progress"] = [
        {"bill": "RA-1", "date": "2026-11-01", "quantities": {"1": "50"}},
    ]
    stored["adjustments"] = [
        {"description": "Rebate", "amount": "-100", "applies_to": "both", "citation": "C1"}
    ]
    saved = client.put(f"/api/estimates/{eid}", json=stored)
    assert saved.status_code == 200
    log = client.get(f"/api/estimates/{eid}/audit").json()
    assert any("progress changed" in entry["detail"] for entry in log)
    assert any(entry["action"] == "original T.S. imported from a BOQ file" for entry in log)

    # Server takeoff computes full deviation breakdown; Excel exports both new sheets.
    res = client.post(f"/api/estimates/{eid}/takeoff").json()
    dev = res["deviation"]
    assert dev is not None
    assert dev["latest_bill"] == "RA-1"
    line1 = next(ln for ln in dev["agreement"]["lines"] if ln["code"] == "1")
    # Block A (11.520) + Block B (24.000) = 35.520; done = 50 -> tbd = -14.480; saving = 4.480.
    assert (line1["revised_qty"], line1["done_qty"], line1["to_be_done_qty"]) == (
        "35.520",
        "50",
        "-14.480",
    )
    assert (line1["saving_qty"], line1["excess_qty"], line1["exceeds_revised"]) == (
        "4.480",
        "0",
        True,
    )
    wb_res = client.get(f"/api/estimates/{eid}/export.xlsx")
    assert wb_res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(wb_res.content), read_only=True)
    assert "Comparative Statement" in wb.sheetnames
    assert "Revised Abstract" in wb.sheetnames


def test_materials_consumption_api_and_export_flow(client):
    a = _project(client, "Mat A", BLOCK_A)
    b = _project(client, "Mat B", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))
    shown = client.get(f"/api/estimates/{eid}").json()["estimate"]

    # Unknown material id is strictly refused by PUT with nothing stored.
    bad = {
        **shown,
        "materials": [{"id": "sand", "name": "Sand", "unit": "Cum", "citation": "DAR"}],
        "consumption": [{"code": "1", "coefficients": {"bricks": "52"}, "citation": "DAR"}],
    }
    assert client.put(f"/api/estimates/{eid}", json=bad).status_code == 422

    # Valid materials + cited coefficients (Block A 11.520 + Block B 24.000 = 35.520 Sqm).
    good = {
        **shown,
        "materials": [
            {
                "id": "bricks",
                "name": "Bricks",
                "unit": "Nos",
                "display_unit": "Thousand",
                "divisor": "1000",
                "decimals": 0,
                "display_decimals": 3,
                "citation": "CPWD DAR",
            },
            {"id": "sand", "name": "Sand", "unit": "Cum", "citation": "CPWD DAR"},
        ],
        "consumption": [
            {
                "code": "1",
                "unit": "Sqm",
                "coefficients": {"bricks": "52", "sand": "0.034"},
                "citation": "CPWD DAR",
            }
        ],
    }
    assert client.put(f"/api/estimates/{eid}", json=good).status_code == 200
    log = client.get(f"/api/estimates/{eid}/audit").json()
    assert any("materials changed" in e["detail"] for e in log)
    assert any("materials consumption changed" in e["detail"] for e in log)

    res = client.post(f"/api/estimates/{eid}/takeoff").json()
    cons = res["consumption"]
    assert cons is not None
    # 35.520 * 52 = 1847.04 -> 1847 Nos (1.847 Thousand); 35.520 * 0.034 = 1.20768 -> 1.208 Cum
    by_mat = {m["material_id"]: m for m in cons["materials"]}
    assert (by_mat["bricks"]["total"], by_mat["bricks"]["display_total"]) == ("1847", "1.847")
    assert by_mat["sand"]["total"] == "1.208"
    assert [blk["block_id"] for blk in cons["blocks"]] == ["A", "B"]

    xlsx = client.get(f"/api/estimates/{eid}/export.xlsx").content
    assert (
        "Materials Consumption"
        in openpyxl.load_workbook(io.BytesIO(xlsx), read_only=True).sheetnames
    )


def test_template_profiles_api_and_export(client):
    a = _project(client, "Prof A", BLOCK_A)
    b = _project(client, "Prof B", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))

    info = client.get("/api/info").json()
    assert info["profiles"] == ["buildmetric_pwd_default", "pwd_signoff_lakh"]
    profiles = client.get("/api/profiles").json()
    assert [p["id"] for p in profiles] == ["buildmetric_pwd_default", "pwd_signoff_lakh"]
    assert profiles[0]["status"] == "CONFIRMED"
    assert profiles[1]["status"] == "DRAFT_UNCONFIRMED"

    # Unknown or arbitrary filesystem profile path is rejected cleanly with 400.
    assert client.get(f"/api/projects/{a}/export.xlsx?profile=no_such_profile").status_code == 400
    assert client.get(f"/api/projects/{a}/export.xlsx?profile=secrets.yaml").status_code == 400
    assert (
        client.get(f"/api/estimates/{eid}/export.xlsx?profile=no_such_profile").status_code == 400
    )

    # Project export with pwd_signoff_lakh applies labels, sign-off footer, and Summary row.
    proj_res = client.get(f"/api/projects/{a}/export.xlsx?profile=pwd_signoff_lakh")
    assert proj_res.status_code == 200
    proj_wb = openpyxl.load_workbook(io.BytesIO(proj_res.content), data_only=True)
    proj_meas_vals = [
        v for row in proj_wb["Measurement"].iter_rows(values_only=True) for v in row if v
    ]
    assert "Sr. No." in proj_meas_vals
    assert "Sign-off" in proj_meas_vals
    proj_sum_vals = [v for row in proj_wb["Summary"].iter_rows(values_only=True) for v in row if v]
    assert any("pwd_signoff_lakh: DRAFT_UNCONFIRMED" in str(v) for v in proj_sum_vals)

    # Estimate export with pwd_signoff_lakh applies profile on Summary, Abstract, and blocks.
    est_res = client.get(f"/api/estimates/{eid}/export.xlsx?profile=pwd_signoff_lakh")
    assert est_res.status_code == 200
    est_wb = openpyxl.load_workbook(io.BytesIO(est_res.content), data_only=True)
    est_abs_vals = [v for row in est_wb["Abstract"].iter_rows(values_only=True) for v in row if v]
    assert "Sr. No." in est_abs_vals
    assert "Prepared by: ________________________" in est_abs_vals
    est_log = client.get(f"/api/estimates/{eid}/audit").json()
    assert any("profile pwd_signoff_lakh" in str(e["detail"]) for e in est_log)
