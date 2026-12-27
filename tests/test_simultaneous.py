"""Two changes at the same moment (finding 10 of the December 2026 audit): a record is read, changed
and written whole, so two requests at once wrote back what the other had just changed, and one
person's work was gone without a word. Each test makes the two overlap exactly: the second starts
when the first is about to write. Synthetic data."""

from __future__ import annotations

import io
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.app.floors import rename_level
from buildmetric.app.objects import MemoryObjects
from buildmetric.app.repeat import repeat_level
from buildmetric.app.store import Store
from tests.drawing_builder import build_floor_plan
from tests.drawing_builder import floor_pt as fp
from tests.helpers import item, level, make_model, room

#: How long the first change waits for the second. A second one that has to wait for the first goes
#: on after it; one that does not is done long before.
MOMENT = 0.6


@contextmanager
def meanwhile(objects: Any, key: str, other: Callable[[], Any]) -> Iterator[list[Any]]:
    """Runs ``other`` in a thread of its own when an object whose key matches ``key`` is about to
    be written for the first time in the block: what the writer writes is what it read before. Ends
    when both are done; gives what ``other`` returned."""
    real, found, answers = objects.put, re.compile(key), []
    errors: list[BaseException] = []
    started: list[threading.Thread] = []

    def run() -> None:
        try:
            answers.append(other())
        except BaseException as exc:
            errors.append(exc)

    def put(k: str, data: bytes) -> None:
        if not started and found.fullmatch(k):
            started.append(threading.Thread(target=run, daemon=True))
            started[0].start()
            started[0].join(MOMENT)
        real(k, data)

    objects.put = put
    try:
        yield answers
        assert started, f"nothing was written under {key}"
        started[0].join(20)
        assert not started[0].is_alive(), "the other change never came to an end"
    finally:
        del objects.put
    if errors:
        raise errors[0]


@pytest.fixture
def store():
    return Store(docs=MemoryObjects(), blobs=MemoryObjects())


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path / "data")


def _another(app) -> TestClient:
    """Another browser."""
    return TestClient(app)


def _project(client, model=None) -> str:
    pid = client.post("/api/projects", json={"name": "Synthetic house"}).json()["id"]
    if model is not None:
        body = model.model_dump(mode="json", exclude_none=True)
        assert client.put(f"/api/projects/{pid}/model", json=body).json()["problems"] == []
    return pid


META = r"projects/[^/]+/meta\.json"
MODEL = r"projects/[^/]+/model\.yaml"


# -- a project's own record: its drawings, and what an owner decided about it ----------------------


def test_an_autosave_brings_back_nothing_an_owner_just_changed(store):
    pid = store.create_project("P")["id"]
    store.set_ai_consent(pid, True)

    def owner():
        store.set_ai_consent(pid, False)
        store.set_client_data(pid, True)

    with meanwhile(store.docs, META, owner):
        store.save_model(pid, {**store.model(pid), "ruleset": "other"})
    assert store.ai_consent(pid) is None  # withdrawn stays withdrawn
    assert store.client_data(pid) is not None  # and the mark that keeps the project off a free key
    assert store.model(pid)["ruleset"] == "other"


def test_a_mark_set_during_an_upload_stays_and_so_does_the_drawing(store):
    pid = store.create_project("P")["id"]
    with meanwhile(store.docs, META, lambda: store.add_drawing(pid, "two.pdf", b"%PDF two")):
        store.add_drawing(pid, "one.pdf", b"%PDF one")
    assert sorted(d["filename"] for d in store.meta(pid)["drawings"]) == ["one.pdf", "two.pdf"]
    with meanwhile(store.docs, META, lambda: store.add_drawing(pid, "three.pdf", b"%PDF three")):
        store.set_client_data(pid, True)
    assert store.client_data(pid) is not None and len(store.meta(pid)["drawings"]) == 3


def test_every_change_of_the_record_waits_for_the_one_before(store):
    """Each way of changing meta.json, met by a drawing being added."""
    pid = store.create_project("P")["id"]
    did = store.add_drawing(pid, "one.pdf", b"%PDF one")
    gone = store.add_drawing(pid, "gone.pdf", b"%PDF gone")
    hid = store.snapshot(pid, "before")
    changes = {
        "consent": lambda: store.set_ai_consent(pid, True),
        "consultant": lambda: store.set_consultant(pid, "consultant-a"),
        "a drawing's field": lambda: store.update_drawing(pid, did, level="GF"),
        "a drawing deleted": lambda: store.delete_drawing(pid, gone, title="gone"),
        "a version restored": lambda: store.restore_version(pid, hid, reason="restored"),
    }
    for n, (what, change) in enumerate(changes.items()):
        name = f"{n}.pdf"
        with meanwhile(
            store.docs, META, lambda name=name: store.add_drawing(pid, name, b"%PDF another")
        ):
            change()
        assert name in {d["filename"] for d in store.meta(pid)["drawings"]}, what
    meta = store.meta(pid)
    assert meta["ai"] and meta["consultant"]["id"] == "consultant-a"
    assert gone in meta["drawings_deleted"]


def test_two_levels_renamed_at_once_are_both_renamed(store):
    """The model, and then what is recorded of the drawings: one change, whole."""
    pid = store.create_project("P")["id"]
    did = store.add_drawing(pid, "one.pdf", b"%PDF one")
    levels = [{"id": "GF", "name": "Ground"}, {"id": "FF", "name": "First"}]
    rooms = [{"id": "R1", "level": "GF"}, {"id": "R2", "level": "FF"}]
    store.save_model(pid, {**store.model(pid), "levels": levels, "rooms": rooms})
    applied = {"level": "FF", "columns_level": "GF"}
    store.update_drawing(pid, did, level="FF", applied=applied, applied_also={"GF": {}})
    with meanwhile(store.docs, MODEL, lambda: rename_level(store, pid, "FF", "1F")):
        rename_level(store, pid, "GF", "0F")
    model, entry = store.model(pid), store.drawing_entry(pid, did)
    assert [lv["id"] for lv in model["levels"]] == ["0F", "1F"]
    assert [r["level"] for r in model["rooms"]] == ["0F", "1F"]
    assert entry["level"] == "1F" and entry["applied"] == {"level": "1F", "columns_level": "0F"}
    assert entry["applied_also"] == {"0F": {}}


def test_two_floors_repeated_at_once_are_both_there(store):
    pid = store.create_project("P")["id"]
    did = store.add_drawing(pid, "one.pdf", b"%PDF one")
    rooms = [{"id": "R1", "level": "GF", "provenance": "CAD_GEOMETRY", "as_read": {}}]
    levels = [{"id": "GF", "name": "Ground"}]
    store.save_model(pid, {**store.model(pid), "levels": levels, "rooms": rooms})
    store.save_evidence(pid, {"R1": {"drawing": did, "page": 0, "boxes": [[0, 0, 9, 9]]}})
    store.update_drawing(
        pid, did, level="GF", applied={"level": "GF", "reading": "r", "entries": 1}
    )

    def repeat(level):
        repeat_level(store, pid, "GF", [(level, None)], ["floor"])

    with meanwhile(store.docs, MODEL, lambda: repeat("SF")):
        repeat("FF")
    model, entry = store.model(pid), store.drawing_entry(pid, did)
    assert {r["level"] for r in model["rooms"]} == {"GF", "FF", "SF"}
    assert set(entry["applied_also"]) == {"FF", "SF"}
    assert set(store.evidence(pid)) == {r["id"] for r in model["rooms"]}


# -- people at work on one project -----------------------------------------------------------------


def test_two_reviewers_at_once_both_keep_what_they_verified(app):
    client = _another(app)
    model = make_model(
        levels=[level()],
        rooms=[room(f"R{n}", 4000 + n, 3000, finishes={"flooring": "v"}) for n in range(6)],
        items=[item("1", "flooring", finish="v")],
    )
    pid = _project(client, model)
    lines = client.post(f"/api/projects/{pid}/takeoff").json()["items"][0]["lines"]
    prints = [line["fingerprint"] for line in lines]

    def verify(part):
        answer = _another(app).post(f"/api/projects/{pid}/review", json={"fingerprints": part})
        assert answer.status_code == 200
        return answer.json()

    with meanwhile(
        app.state.store.docs, r"projects/[^/]+/review\.json", lambda: verify(prints[3:])
    ):
        assert verify(prints[:3])["changed"] == 3
    lines = client.post(f"/api/projects/{pid}/takeoff").json()["items"][0]["lines"]
    assert [line["status"] for line in lines] == ["VERIFIED"] * 6


def test_two_changes_of_the_model_on_the_server_both_stay(app):
    """Changes the server makes itself (a fix, a proposal accepted, an answer of the copilot) read
    the model, change an entry and save the whole."""
    from buildmetric.ai.copilot import Change
    from buildmetric.app.copilot import apply_changes

    model = make_model(
        levels=[level()],
        rooms=[
            room("R1", name="ONE", finishes={"flooring": "v"}),
            room("R2", name="TWO", finishes={"flooring": "v"}),
        ],
        items=[item("1", "flooring", finish="v")],
    )
    pid = _project(_another(app), model)
    store = app.state.store

    def name(rid: str, was: str, said: str):
        change = Change(
            op="set", collection="rooms", target=rid, field="name", before=was,
            value=said, text=f"{rid}: {said}", key=rid,
        )  # fmt: skip
        done = apply_changes(store, pid, [change], "names")
        assert done.applied == [rid], done.refused

    with meanwhile(store.docs, MODEL, lambda: name("R2", "TWO", "KITCHEN")):
        name("R1", "ONE", "HALL")
    assert [r["name"] for r in store.model(pid)["rooms"]] == ["HALL", "KITCHEN"]


@pytest.fixture
def plan(tmp_path):
    return build_floor_plan(tmp_path / "plan.pdf").read_bytes()


def _upload(client, pid, plan) -> str:
    files = {"file": ("plan.pdf", io.BytesIO(plan), "application/pdf")}
    added = client.post(f"/api/projects/{pid}/drawings", files=files)
    assert added.status_code == 201, added.text
    return added.json()["entry"]["id"]


def _names(client, pid, did) -> set[str]:
    reading = client.get(f"/api/projects/{pid}/drawings/{did}").json()["extraction"]
    return {s["name"] for s in reading["geometry"]["spaces"]}


def test_two_edits_of_one_drawing_are_both_kept_and_both_read(app, plan):
    client = _another(app)
    pid = _project(client)
    did = _upload(client, pid, plan)
    url = f"/api/projects/{pid}/drawings/{did}/edits"

    def name(at, said):
        edit = {"action": "name_space", "at": [at], "name": said}
        answer = _another(app).post(url, json=edit)
        assert answer.status_code == 200, answer.text

    with meanwhile(app.state.store.docs, META, lambda: name(fp(8710, 7190), "PANTRY")):
        name(fp(1130, 7190), "ELECTRICAL")
    entry = client.get(f"/api/projects/{pid}/drawings/{did}").json()["entry"]
    assert sorted(e["name"] for e in entry["edits"]) == ["ELECTRICAL", "PANTRY"]
    assert sorted(e["id"] for e in entry["edits"]) == ["E1", "E2"]
    assert {"ELECTRICAL", "PANTRY"} <= _names(client, pid, did)


def test_a_reading_is_kept_only_while_the_drawing_is_as_it_was_read(app, plan):
    """Reading takes seconds. An edit made on the drawing meanwhile is read before this one is kept:
    else the drawing would list an edit that its reading does not have."""
    client = _another(app)
    pid = _project(client)
    did = _upload(client, pid, plan)
    url = f"/api/projects/{pid}/drawings/{did}"

    def edit():
        body = {"action": "name_space", "at": [fp(1130, 7190)], "name": "ELECTRICAL"}
        assert _another(app).post(f"{url}/edits", json=body).status_code == 200

    # Read again as it is: when its reading is about to be kept, the edit arrives.
    from buildmetric.app import reading

    real, met = reading.extract_with_entry, []

    def slow(*args, **kwargs):
        got = real(*args, **kwargs)
        if not met:
            met.append(True)
            thread = threading.Thread(target=edit)
            thread.start()
            thread.join(20)
        return got

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(reading, "extract_with_entry", slow)
        assert client.post(f"{url}/read").status_code == 200
    assert met and "ELECTRICAL" in _names(client, pid, did)


def test_a_revision_read_while_the_drawing_was_edited_is_refused(app, plan):
    client = _another(app)
    pid = _project(client)
    did = _upload(client, pid, plan)
    url = f"/api/projects/{pid}/drawings/{did}"
    from buildmetric.app.routes import revisions

    real = revisions.extract_with_entry

    def slow(*args, **kwargs):
        got = real(*args, **kwargs)
        body = {"action": "name_space", "at": [fp(1130, 7190)], "name": "ELECTRICAL"}
        assert _another(app).post(f"{url}/edits", json=body).status_code == 200
        return got

    files = {"file": ("plan-r2.pdf", io.BytesIO(plan), "application/pdf")}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(revisions, "extract_with_entry", slow)
        answer = client.post(f"{url}/revision", files=files)
    assert answer.status_code == 409
    assert "changed while the new file was read" in answer.json()["detail"]
    entry = client.get(url).json()["entry"]
    assert entry.get("revision", 1) == 1 and len(entry["edits"]) == 1  # nothing was replaced
    files = {"file": ("plan-r2.pdf", io.BytesIO(plan), "application/pdf")}
    assert client.post(f"{url}/revision", files=files).status_code == 200


def test_changes_of_two_projects_never_wait_for_each_other(store):
    """The lock is a project's own: a colleague's work on another project is not held up."""
    one, two = store.create_project("One")["id"], store.create_project("Two")["id"]
    done = threading.Event()

    def other():
        store.set_client_data(two, True)
        done.set()

    with store.changing(one):
        threading.Thread(target=other, daemon=True).start()
        assert done.wait(10)
    assert store.client_data(two) is not None


def test_a_page_drawn_while_a_revision_came_is_not_kept_for_it(app, plan, tmp_path):
    client = _another(app)
    pid = _project(client)
    did = _upload(client, pid, plan)
    url = f"/api/projects/{pid}/drawings/{did}"
    from buildmetric.app.routes import drawings

    real, met = drawings.render_png, []

    def slow(*args):
        png = real(*args)
        if not met:
            met.append(png)
            new = build_floor_plan(tmp_path / "r2.pdf", title="FIRST FLOOR PLAN").read_bytes()
            files = {"file": ("plan-r2.pdf", io.BytesIO(new), "application/pdf")}
            assert _another(app).post(f"{url}/revision", files=files).status_code == 200
        return png

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(drawings, "render_png", slow)
        client.get(f"{url}/page.png")
        shown = client.get(f"{url}/page.png").content
    assert met and shown != met[0]  # the new revision's page, not the one drawn before it came


# -- an estimate ----------------------------------------------------------------------------------


def test_two_imports_into_one_estimate_are_both_kept(app):
    client = _another(app)
    model = make_model(
        rooms=[room("R1", finishes={"flooring": "v"})], items=[item("1", "flooring", finish="v")]
    )
    pid = _project(client, model)
    body = {
        "info": {"name_of_work": "Synthetic campus"},
        "blocks": [{"id": "A", "name": "Block A", "project": pid}],
        "agreement": [{"code": "1", "description": "Flooring", "unit": "Sqm"}],
    }
    eid = client.post("/api/estimates", json=body).json()["meta"]["id"]
    sheet = b"Item No,Description,Unit,Qty,Rate\n{code},Synthetic item {code},Sqm,10,100\n"

    def add(code: bytes):
        files = {"file": ("boq.csv", io.BytesIO(sheet.replace(b"{code}", code)), "text/csv")}
        url = f"/api/estimates/{eid}/boq/import"
        answer = _another(app).post(url, files=files, data={"apply": "true"})
        assert answer.status_code == 200, answer.text

    stored = r"estimates/[^/]+/estimate\.yaml"
    with meanwhile(app.state.store.docs, stored, lambda: add(b"8.2")):
        add(b"7.1")
    estimate = client.get(f"/api/estimates/{eid}").json()["estimate"]
    assert [row["code"] for row in estimate["agreement"] if row.get("code")] == ["1", "7.1", "8.2"]
