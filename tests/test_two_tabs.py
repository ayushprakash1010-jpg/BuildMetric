"""One project open in two windows (finding 10 of the December 2026 audit). Each window saves the
whole model, so the window that saved last took the other one's work away without a word. The server
now gives a version with every model, and a save made from an older one is refused (409), with what
differs and who saved it. Synthetic data."""

from __future__ import annotations

import io
import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from tests.drawing_builder import build_floor_plan
from tests.helpers import item, level, make_model, room
from tests.test_auth import _add, _signed_in


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path / "data")


@pytest.fixture
def client(app):
    return TestClient(app)


def _model() -> dict[str, Any]:
    model = make_model(
        levels=[level()],
        rooms=[
            room("R1", name="ONE", finishes={"flooring": "v"}),
            room("R2", name="TWO", finishes={"flooring": "v"}),
        ],
        items=[item("1", "flooring", finish="v")],
    )
    return model.model_dump(mode="json", exclude_none=True)


@pytest.fixture
def pid(client) -> str:
    made = client.post("/api/projects", json={"name": "Synthetic house"}).json()["id"]
    assert client.put(f"/api/projects/{made}/model", json=_model()).json()["problems"] == []
    return made


def _open(client, pid) -> tuple[dict[str, Any], str]:
    """The project as a window opens it."""
    got = client.get(f"/api/projects/{pid}").json()
    return got["model"], got["version"]


def _save(client, pid, model, version=None, **query):
    if version is not None:
        query["version"] = version
    return client.put(f"/api/projects/{pid}/model", json=model, params=query)


def _named(model, rid, name) -> dict[str, Any]:
    rooms = [{**r, "name": name} if r["id"] == rid else r for r in model["rooms"]]
    return {**model, "rooms": rooms}


def _names(client, pid) -> list[str]:
    return [r["name"] for r in _open(client, pid)[0]["rooms"]]


# -- the version, and a save made from an older one ------------------------------------------------


def test_a_save_from_an_older_version_is_refused_and_nothing_is_lost(client, pid):
    one, seen_by_one = _open(client, pid)
    two, seen_by_two = _open(client, pid)
    assert seen_by_one == seen_by_two
    assert _save(client, pid, _named(one, "R1", "HALL"), seen_by_one).status_code == 200

    refused = _save(client, pid, _named(two, "R2", "KITCHEN"), seen_by_two)
    assert refused.status_code == 409
    said = refused.json()["detail"]
    assert "changed since this window last saved or opened it" in said["message"]
    assert "Nothing was saved" in said["message"]
    assert said["version"] == _open(client, pid)[1]
    # Read from the stored model to this one: what saving it would change.
    assert said["changes"] == ["rooms: changed R1, R2"]
    assert said["at"] and said["by"] is None  # sign-in is off: nobody to name
    assert _names(client, pid) == ["HALL", "TWO"]


def test_one_window_goes_on_saving_with_the_version_each_save_gives(client, pid):
    model, version = _open(client, pid)
    for n in range(5):
        model = _named(model, "R1", f"HALL {n}")
        saved = _save(client, pid, model, version)
        assert saved.status_code == 200, saved.text
        assert saved.json()["version"] != version
        version = saved.json()["version"]
    assert version == _open(client, pid)[1]


def test_the_same_save_sent_again_is_no_conflict(client, pid):
    """The answer of a save got lost on the way: the window sends it again."""
    model, version = _open(client, pid)
    mine = _named(model, "R1", "HALL")
    first = _save(client, pid, mine, version)
    again = _save(client, pid, mine, version)
    assert again.status_code == 200 and again.json()["version"] == first.json()["version"]


def test_mine_is_kept_only_when_a_person_says_so_and_the_other_stays_in_the_history(client, pid):
    one, version = _open(client, pid)
    _save(client, pid, _named(one, "R1", "HALL"), version)
    mine = _named(one, "R2", "KITCHEN")
    newer = _save(client, pid, mine, version).json()["detail"]["version"]
    kept = _save(client, pid, mine, newer, reason="kept over another window's version")
    assert kept.status_code == 200
    assert _names(client, pid) == ["ONE", "KITCHEN"]
    latest = client.get(f"/api/projects/{pid}/history").json()[0]
    other = client.get(f"/api/projects/{pid}/history/{latest['id']}").json()
    assert [r["name"] for r in other["rooms"]] == ["HALL", "TWO"]


def test_a_script_that_names_no_version_saves_as_before(client, pid):
    model, _ = _open(client, pid)
    _save(client, pid, _named(model, "R1", "HALL"))
    assert _save(client, pid, _named(model, "R2", "KITCHEN")).status_code == 200


def test_the_version_alone_is_a_small_answer(client, pid):
    """What a window asks when a person comes back to it."""
    model, version = _open(client, pid)
    assert client.get(f"/api/projects/{pid}/version").json() == {"version": version}
    _save(client, pid, _named(model, "R1", "HALL"), version)
    assert client.get(f"/api/projects/{pid}/version").json() != {"version": version}
    assert client.get("/api/projects/none-000000/version").status_code == 404


def test_of_many_saves_at_once_from_one_version_exactly_one_is_made(app, client, pid):
    model, version = _open(client, pid)
    writers, start, answers = 12, threading.Barrier(12), {}

    def write(n):
        start.wait()
        answers[n] = _save(TestClient(app), pid, _named(model, "R1", f"BY {n}"), version)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(writers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    saved = [n for n, a in answers.items() if a.status_code == 200]
    assert len(answers) == writers and len(saved) == 1
    assert {a.status_code for a in answers.values()} == {200, 409}
    assert _names(client, pid) == [f"BY {saved[0]}", "TWO"]


# -- every answer that carries the model carries its version ---------------------------------------


def test_a_model_changed_on_the_server_comes_with_its_version(client, pid, tmp_path):
    """A window goes on from what an upload, a restore or a drawing applied answered."""
    url = f"/api/projects/{pid}"
    text = client.get(f"{url}/model.yaml").content
    uploaded = client.post(f"{url}/model.yaml", files={"file": ("m.yaml", io.BytesIO(text))}).json()
    assert uploaded["version"] == _open(client, pid)[1]
    assert uploaded["model"] == _open(client, pid)[0]

    hid = client.get(f"{url}/history").json()[0]["id"]
    restored = client.post(f"{url}/history/{hid}/restore").json()
    assert restored["version"] == _open(client, pid)[1]
    assert restored["model"] == _open(client, pid)[0]

    plan = build_floor_plan(tmp_path / "plan.pdf").read_bytes()
    files = {"file": ("plan.pdf", io.BytesIO(plan), "application/pdf")}
    did = client.post(f"{url}/drawings", files=files).json()["entry"]["id"]
    applied = client.post(f"{url}/drawings/{did}/apply", json={"level": "GF", "replace": True})
    assert applied.status_code == 200, applied.text
    model, version = _open(client, pid)
    assert applied.json()["version"] == version and applied.json()["model"] == model
    # Goes on from there without a conflict; from before it, not.
    assert _save(client, pid, _named(model, model["rooms"][0]["id"], "A"), version).is_success
    assert _save(client, pid, _model(), uploaded["version"]).status_code == 409


def test_undo_from_a_window_that_has_not_seen_the_last_change_is_refused(client, pid):
    """Undo goes back to the newest version kept: from a window that shows an older state, it would
    undo what somebody else just did."""
    url = f"/api/projects/{pid}"
    model, version = _open(client, pid)
    now = _save(client, pid, _named(model, "R1", "HALL"), version, reason="names").json()["version"]
    hid = client.get(f"{url}/history").json()[0]["id"]
    late = client.post(f"{url}/history/{hid}/restore", params={"undo": True, "version": version})
    assert late.status_code == 409 and "changed since" in late.json()["detail"]["message"]
    assert _names(client, pid) == ["HALL", "TWO"]
    done = client.post(f"{url}/history/{hid}/restore", params={"undo": True, "version": now})
    assert done.status_code == 200 and _names(client, pid) == ["ONE", "TWO"]


# -- who saved it ----------------------------------------------------------------------------------


def test_a_refused_save_says_who_saved_the_newer_version(tmp_path):
    app = create_app(tmp_path / "data", auth=True)
    for login, role in (("olive", "owner"), ("esha", "estimator")):
        _add(app, login, role)
    olive, esha = _signed_in(app, "olive"), _signed_in(app, "esha")
    pid = esha.post("/api/projects", json={"name": "Shared"}).json()["id"]
    olive.put(f"/api/projects/{pid}/model", json=_model())
    model, version = _open(olive, pid)
    assert _save(esha, pid, _named(model, "R1", "HALL"), version).is_success
    said = _save(olive, pid, _named(model, "R2", "KITCHEN"), version).json()["detail"]
    assert said["by"] == "esha"


# -- a rule set is confirmed as it was seen --------------------------------------------------------


def test_a_rule_set_changed_since_it_was_shown_is_not_confirmed(client, pid):
    """An engineer confirms the rules on the page before them, not a file uploaded meanwhile."""
    from buildmetric import yamlio

    url = f"/api/projects/{pid}/ruleset"
    seen = client.get(url).json()["version"]
    rules = yamlio.load(client.get(f"{url}.yaml").content)
    rules["id"] = "india_pwd_default_project"
    rules["brickwork"]["min_deductible_opening_m2"] = "0.2"
    changed = client.post(f"{url}.yaml", files={"file": ("r.yaml", yamlio.dump(rules).encode())})
    assert changed.status_code == 200, changed.text
    body = {"confirmed_by": "An Engineer", "confirmed_on": "2026-12-26", "checked": True}
    late = client.post(f"{url}/confirm", json={**body, "version": seen})
    assert late.status_code == 409 and "look at them again" in late.json()["detail"]
    assert client.get(url).json()["status"] != "CONFIRMED"
    done = client.post(f"{url}/confirm", json={**body, "version": changed.json()["version"]})
    assert done.status_code == 200 and done.json()["status"] == "CONFIRMED"


# -- estimates -------------------------------------------------------------------------------------


def _estimate(client, pid) -> dict[str, Any]:
    raw = {
        "info": {"name_of_work": "Two blocks"},
        "blocks": [{"id": "A", "name": "Block A", "project": pid}],
        "agreement": [{"code": "1", "description": "Flooring", "unit": "Sqm"}],
    }
    made = client.post("/api/estimates", json=raw)
    assert made.status_code == 201, made.text
    return made.json()


def test_an_estimate_saved_from_an_older_version_is_refused(client, pid):
    seen = _estimate(client, pid)
    eid = seen["meta"]["id"]

    def save(estimate, version):
        return client.put(f"/api/estimates/{eid}", json=estimate, params={"version": version})

    qty = {**seen["estimate"], "agreement": [{**seen["estimate"]["agreement"][0], "qty": "120.5"}]}
    first = save(qty, seen["version"])
    assert first.status_code == 200 and first.json()["version"] != seen["version"]
    charge = {"name": "GST", "percent": "18", "base": "total", "citation": "agreement"}
    late = save({**seen["estimate"], "charges": {"agreement": [charge]}}, seen["version"])
    assert late.status_code == 409
    said = late.json()["detail"]
    assert "changed since this window last saved or opened it" in said["message"]
    assert said["version"] == first.json()["version"] and said["at"]
    assert said["changes"] == ["agreement changed", "charges changed"]
    now = client.get(f"/api/estimates/{eid}").json()
    assert now["version"] == first.json()["version"]
    assert now["estimate"]["agreement"][0]["qty"] == "120.5"
    assert now["estimate"]["charges"] == {"agreement": [], "extra": []}
    # Sent again as it was saved: no conflict.
    assert save(qty, seen["version"]).status_code == 200


def test_an_agreement_started_on_the_server_gives_the_version_to_go_on_from(client, pid):
    seen = _estimate(client, pid)
    eid = seen["meta"]["id"]
    raw = {k: v for k, v in seen["estimate"].items() if k != "agreement"}
    bare = client.put(f"/api/estimates/{eid}", json=raw, params={"version": seen["version"]}).json()
    seeded = client.post(f"/api/estimates/{eid}/agreement/seed").json()["estimate"]
    assert seeded["version"] != bare["version"]
    url = f"/api/estimates/{eid}"
    late = client.put(url, json=bare["estimate"], params={"version": bare["version"]})
    assert late.status_code == 409  # it would have taken the agreement away
    on = client.put(url, json=seeded["estimate"], params={"version": seeded["version"]})
    assert on.status_code == 200
