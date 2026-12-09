"""Baselines in the app: frozen with the verified lines, written once, compared with the
takeoff now (a project's and an estimate's), and the workbook's Changes sheet. Synthetic data."""

from __future__ import annotations

import io

import openpyxl
import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.app.objects import KeyRuleError
from tests.test_app_estimate import _estimate, _project
from tests.test_changes import AFTER, BEFORE
from tests.test_estimate import BLOCK_A, BLOCK_B


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def client(data_dir):
    return TestClient(create_app(data_dir))


def _verify_all(client, pid):
    result = client.post(f"/api/projects/{pid}/takeoff").json()
    marks = [ln["fingerprint"] for item in result["items"] for ln in item["lines"]]
    assert (
        client.post(f"/api/projects/{pid}/review", json={"fingerprints": marks}).status_code == 200
    )


def _put(client, pid, model):
    body = model.model_dump(mode="json", exclude_none=True)
    assert client.put(f"/api/projects/{pid}/model", json=body).json()["problems"] == []


def test_a_projects_baseline_is_frozen_once_and_compared_with_the_takeoff_now(client):
    pid = _project(client, "Synthetic hall", BEFORE)
    _verify_all(client, pid)
    made = client.post(f"/api/projects/{pid}/baselines", json={"label": "Tender", "note": "as let"})
    assert made.status_code == 201, made.json()
    entry = made.json()
    assert (entry["label"], entry["note"], entry["kind"]) == ("Tender", "as let", "project")
    assert (entry["items"], entry["lines"], entry["verified"]) == (1, 2, 2)
    bid = entry["id"]
    assert bid.endswith("-tender")
    assert client.get(f"/api/projects/{pid}/baselines").json() == [entry]
    docs, key = client.app.state.store.docs, f"projects/{pid}/baselines/{bid}.json"
    frozen = docs.get(key)
    assert frozen

    _put(client, pid, AFTER)
    changes = client.get(f"/api/projects/{pid}/baselines/{bid}/changes").json()
    assert changes["baseline"] == bid
    assert changes["counts"]["verifications_lapsed"] == 2
    [item] = changes["items"]
    # 35.520 -> 17.160: -18.360, as exact decimal strings.
    assert (item["baseline_total"], item["total"], item["difference"]) == (
        "35.520",
        "17.160",
        "-18.360",
    )
    hall = changes["lines"][0]
    # R1: 11.520 -> 12.160 = +0.640; verified then, computed otherwise now.
    assert (hall["change"], hall["difference"], hall["verification_lapsed"]) == (
        "changed",
        "0.640",
        True,
    )
    assert (hall["ref"], hall["status"]) == ("ML-00001", "CALCULATED")
    codes = [i["code"] for i in changes["issues"]]
    assert codes == ["VERIFICATION_LAPSED_SINCE_BASELINE"]

    # The baseline file is never touched by comparing, and has no route to change it.
    assert docs.get(key) == frozen
    for method in ("PUT", "DELETE"):
        assert client.request(method, f"/api/projects/{pid}/baselines/{bid}").status_code == 405

    # A second baseline of the same name gets its own id; the first stays.
    again = client.post(f"/api/projects/{pid}/baselines", json={"label": "Tender"}).json()
    assert again["id"] != bid and docs.get(key) == frozen
    listed = [b["id"] for b in client.get(f"/api/projects/{pid}/baselines").json()]
    assert set(listed) == {bid, again["id"]}

    exported = client.get(f"/api/projects/{pid}/export.xlsx", params={"baseline": bid})
    assert exported.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(exported.content))
    assert book.sheetnames[-3:] == ["Changes", "Review", "Trace"]
    plain = openpyxl.load_workbook(
        io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx").content)
    )
    assert "Changes" not in plain.sheetnames
    actions = [(a["action"], a["detail"]) for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert ("baseline frozen", ["Tender: 1 item(s), 2 line(s), 2 verified"]) in actions
    assert any("with the changes since baseline 'Tender'" in str(d) for _, d in actions)


def test_baselines_refuse_what_they_cannot_be(client):
    pid = _project(client, "Synthetic hall", BEFORE)
    assert client.post(f"/api/projects/{pid}/baselines", json={"label": " "}).status_code == 422
    assert (
        client.post(f"/api/projects/{pid}/baselines", json={"label": "T", "x": 1}).status_code
        == 422
    )
    assert client.get(f"/api/projects/{pid}/baselines/nope/changes").status_code == 404
    bid = client.post(f"/api/projects/{pid}/baselines", json={"label": "T"}).json()["id"]
    # A baseline is never written over, even through the store (M10d)...
    docs, key = client.app.state.store.docs, f"projects/{pid}/baselines/{bid}.json"
    with pytest.raises(KeyRuleError):
        docs.put(key, b'{"kind": "project"}')
    # ...but a file that does not read as a baseline (put there by hand) is reported, never read.
    odd = f"{bid}-9"
    assert docs.create(f"projects/{pid}/baselines/{odd}.json", b'{"kind": "project"}')
    broken = client.get(f"/api/projects/{pid}/baselines/{odd}/changes")
    assert broken.status_code == 422
    assert "is not readable" in broken.json()["detail"]["message"]
    listed = {b["id"]: b for b in client.get(f"/api/projects/{pid}/baselines").json()}
    assert set(listed) == {odd, bid}
    assert "broken" in listed[odd] and "broken" not in listed[bid]
    # A model not complete cannot be frozen.
    draft = client.post("/api/projects", json={"name": "Draft"}).json()["id"]
    assert client.post(f"/api/projects/{draft}/baselines", json={"label": "T"}).status_code == 422


def test_an_estimates_baseline_covers_every_block(client):
    a = _project(client, "Block A project", BLOCK_A)
    b = _project(client, "Block B project", BLOCK_B)
    eid = _estimate(client, ("A", a), ("B", b))
    made = client.post(f"/api/estimates/{eid}/baselines", json={"label": "Tender"})
    assert made.status_code == 201, made.json()
    entry = made.json()
    # A: 1 line; B: B-R1 (two alike: one line of Nos 2) and B-R2 = 2 lines; items A1, B1, B2.
    assert (entry["kind"], entry["blocks"], entry["items"], entry["lines"]) == (
        "estimate",
        ["A", "B"],
        3,
        3,
    )
    # Block B's project changed: B-R2 (2500 x 2000 in kota) is now 3000 x 2000.
    model = BLOCK_B.model_dump(mode="json", exclude_none=True)
    model["rooms"][1]["length_mm"] = 3000
    assert client.put(f"/api/projects/{b}/model", json=model).json()["problems"] == []
    changes = client.get(f"/api/estimates/{eid}/baselines/{entry['id']}/changes").json()
    [line] = changes["lines"]
    # 2.5 x 2.0 = 5.000 -> 3.0 x 2.0 = 6.000: +1.000, in block B, item 2.
    assert (line["block"], line["item_code"], line["difference"]) == ("B", "2", "1.000")
    [item] = changes["items"]
    assert (item["block"], item["code"], item["difference"]) == ("B", "2", "1.000")
    exported = client.get(f"/api/estimates/{eid}/export.xlsx", params={"baseline": entry["id"]})
    book = openpyxl.load_workbook(io.BytesIO(exported.content))
    assert "Changes" in book.sheetnames
    # A project's baseline is not the estimate's.
    pbid = client.post(f"/api/projects/{a}/baselines", json={"label": "P"}).json()["id"]
    assert client.get(f"/api/estimates/{eid}/baselines/{pbid}/changes").status_code == 404
