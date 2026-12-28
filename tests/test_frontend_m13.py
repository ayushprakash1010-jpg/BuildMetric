"""M13: the project's tabs in four stages and More, no blocking browser popups, and Undo last change
(the History restore route, audited as an undo). The page itself is tested in test_e2e.py; these
read the static files and call the routes."""

import re

from fastapi.testclient import TestClient

from buildmetric.app import create_app
from tests.frontend import STATIC, constant, scripts
from tests.test_app import _complete_floor, _create, _floor, _upload


def test_every_tab_is_in_one_stage_and_has_its_link():
    tabs = re.findall(r'"([a-z]+)"', constant("TABS", r"\[(.*?)\]"))
    assert len(tabs) > 10
    block = constant("STAGES", r"\{(.*?)\n\}")
    stages = {
        stage: re.findall(r'"([a-z]+)"', members)
        for stage, members in re.findall(r"(\w+): \[([^\]]*)\]", block)
    }
    assert list(stages) == ["assistant", "drawings", "boq", "model", "takeoff", "more"]
    staged = [tab for members in stages.values() for tab in members]
    assert sorted(staged) == sorted(tabs)  # each tab once, none left out
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    links = re.findall(r'<a data-tab="([a-z]+)" data-stage="([a-z]+)">', html)
    assert sorted(t for t, _ in links) == sorted(tabs)
    assert all(tab in stages[stage] for tab, stage in links)
    assert re.findall(r'<a data-stage="([a-z]+)">', html) == list(stages)


def test_no_blocking_browser_popups_are_left():
    # Comments aside, the page never calls alert(), confirm() or prompt(), in any of its modules.
    for path, text in scripts().items():
        code = "\n".join(line.split("//")[0] for line in text.splitlines())
        assert re.findall(r"(?<![\w.])(alert|confirm|prompt)\(", code) == [], path
        assert "window.alert" not in code and "window.confirm" not in code, path


def test_undo_restores_the_newest_version_and_says_so_in_the_audit(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    pid = _create(client)
    did = _upload(client, pid, _floor(tmp_path)).json()["entry"]["id"]
    applied = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"})
    model = applied.json()["model"]
    assert model["rooms"]
    client.put(f"/api/projects/{pid}/model", json=_complete_floor(model))
    latest = client.get(f"/api/projects/{pid}/history").json()[0]
    assert latest["reason"].startswith("drawing applied to gf")
    r = client.post(f"/api/projects/{pid}/history/{latest['id']}/restore?undo=true")
    assert r.status_code == 200
    assert r.json()["model"]["rooms"] == []  # as before the drawing was applied
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert actions[0] == f"undo: back to version {latest['id'][:15]}"
    # The model before the undo is kept: undoing again brings it back.
    again = client.get(f"/api/projects/{pid}/history").json()[0]
    back = client.post(f"/api/projects/{pid}/history/{again['id']}/restore?undo=true").json()
    assert back["model"]["rooms"] and back["model"]["boq_items"]
