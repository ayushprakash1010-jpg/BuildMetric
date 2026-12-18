"""Phase 4 of the AI engine, the project copilot, through the app with a fake model: what is looked
up by code and sent (never a rate or an amount), how many requests a question takes, how its
answer is checked (cites, figures, lists shown as BuildMetric's own rows), that a proposed change
changes nothing until a person applies it, and then only with a review note. Nothing reaches a
network."""

import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from buildmetric.ai.client import AIBusy, DailyLimit
from buildmetric.app import backup
from buildmetric.app.api import create_app
from buildmetric.app.measure import take_off
from buildmetric.app.objects import MemoryObjects
from buildmetric.app.store import Store
from buildmetric.model import notes
from tests.ai_fakes import synthetic_plan
from tests.test_ai_check import Checking

STORE = "GF-STORE-5700x3000"


class Asking(Checking):
    @property
    def copilot(self):
        return self.client.app.state.copilot

    def ask(self, question, conversation=None, status=200):
        r = self.client.post(
            self.url("/copilot"), json={"question": question, "conversation": conversation}
        )
        assert r.status_code == status, r.text
        if status != 200:
            return r.json()
        assert self.copilot.wait(self.pid)
        cid = r.json()["conversation"]["id"]
        return self.conversation(cid)

    def conversation(self, cid):
        r = self.client.get(self.url(f"/copilot/{cid}"))
        assert r.status_code == 200, r.text
        return r.json()["conversation"]

    def decide(self, conversation, changes, apply=True, status=200):
        r = self.client.post(
            self.url(f"/copilot/{conversation['id']}/decide"),
            json={"keys": [c["key"] for c in changes], "apply": apply},
        )
        assert r.status_code == status, r.text
        return r.json()

    def audit(self):
        return self.client.get(self.url("/audit")).json()


@pytest.fixture
def make(tmp_path):
    return lambda **answers: Asking(tmp_path, **answers)


def last(conversation):
    return conversation["turns"][-1]


def said(answer, **more):
    return {"answer": answer, "cites": [], **more}


# -- consent, and the switch ---------------------------------------------------------------------


def test_the_copilot_needs_the_projects_consent(make, tmp_path):
    app = make()
    app.good(tmp_path)
    app.allow(False)
    r = app.client.post(app.url("/copilot"), json={"question": "Which rooms are there?"})
    assert r.status_code == 403 and "not allowed for this project" in r.json()["detail"]
    view = app.client.get(app.url("/copilot")).json()
    assert view["conversations"] == [] and view["ai"]["consent"] is None
    assert app.fake.questions == []


def test_the_copilot_is_off_with_the_ai_helper(tmp_path):
    client = TestClient(create_app(tmp_path / "data", ai_enabled=False))
    pid = client.post("/api/projects", json={"name": "Synthetic"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/copilot", json={"question": "Which rooms?"})
    assert r.status_code == 403 and "turned off" in r.json()["detail"]
    assert client.get(f"/api/projects/{pid}/copilot").json()["ai"]["enabled"] is False


# -- answers -------------------------------------------------------------------------------------


def test_a_question_about_a_line_takes_one_request_and_is_checked(make, tmp_path):
    app = make(
        copilot=said(
            # 5.7, 3 and 17.100 stand in what was sent; 99.99 does not (the AI's own figure).
            "ML-00005 is the STORE: 1 x 5.7 x 3 = 17.100 sqm. With skirting it is 99.99.",
            cites=["ML-00005", STORE, "ML-99999"],
        )
    )
    model = app.good(tmp_path)
    model["boq_items"][0]["description"] = "Vitrified tile flooring @ Rs. 450/- per sqm"
    app.model(**model)
    turn = last(app.ask("How was ML-00005 worked out? The contractor quoted Rs. 999 for it."))
    assert turn["status"] == "answered"
    assert turn["requests"] == 1 and turn["kept"] == 0
    assert app.fake.asked("copilot") == 1 and app.fake.asked("copilot_more") == 0
    sent = app.fake.sent()
    # Code looked the line up from the question's own words and sent it with its sources.
    assert "## Line ML-00005" in sent and STORE in sent and '"quantity":"17.100"' in sent
    # No sum of money: the description's rate and the question's figure are blanked.
    assert "450" not in sent and "999" not in sent and "(price)" in sent
    assert [(c["ref"], c["kind"]) for c in turn["cites"]] == [
        ("ML-00005", "line"),
        (STORE, "entry"),
    ]
    assert turn["cites_dropped"] == ["ML-99999"]
    assert turn["figures"] == ["99.99"]
    assert [f["title"] for f in turn["looked"]] == ["Line ML-00005"]
    assert all(f["data"] is None for f in turn["looked"])  # what was sent is not kept
    assert {s["what"] for s in turn["sent"]} >= {
        "An overview of the project",
        "Your question",
        "Line ML-00005",
    }
    assert turn["changes"] == [] and turn["by"] is None
    assert "Copilot asked" in {e["action"] for e in app.audit()}


def test_a_list_is_run_by_code_and_shown_as_buildmetrics_rows(make, tmp_path):
    wanted = {
        "lookup": "list",
        "collection": "rooms",
        "where": [{"field": "finishes.skirting", "op": "missing"}],
    }
    app = make(
        copilot={"answer": "", "lookups": [wanted]},
        copilot_more=said("These rooms have no skirting finish.", show=[wanted]),
    )
    model = app.good(tmp_path)
    for room in model["rooms"]:
        if room["name"] in ("OFFICE", "STORE"):
            room["finishes"]["skirting"] = "vitrified"
    app.model(**model)
    turn = last(app.ask("Which rooms have no skirting?"))
    assert turn["requests"] == 2
    first, second = app.fake.questions
    assert "lookups" in first.schema["properties"]
    assert "lookups" not in second.schema["properties"]  # then it must answer
    bare = [r["id"] for r in model["rooms"] if r["name"] not in ("OFFICE", "STORE")]
    assert len(bare) == 4
    assert all(i in app.fake.sent("copilot_more") for i in bare)
    (shown,) = turn["shown"]
    assert [row[0] for row in shown["table"]["rows"]] == bare
    assert [o["ref"] for o in shown["table"]["opens"]] == bare
    assert shown["data"] is None and turn["figures"] == []


def test_a_lookup_the_ai_names_wrongly_is_said_not_guessed(make, tmp_path):
    app = make(
        copilot={
            "answer": "",
            "lookups": [
                {
                    "lookup": "list",
                    "collection": "rooms",
                    "where": [{"field": "colour", "op": "missing"}],
                },
                {"lookup": "teleport"},
            ],
        },
        copilot_more=said("The rooms have no colour field."),
    )
    app.good(tmp_path)
    turn = last(app.ask("Which rooms have no colour?"))
    assert "rooms have no field colour" in app.fake.sent("copilot_more")
    assert [s["why"] for s in turn["set_aside"]] == ["not a lookup BuildMetric has"]


def test_the_same_question_is_answered_from_the_kept_answer(make, tmp_path):
    app = make(copilot=said("The project has six rooms."))
    app.good(tmp_path)
    app.ask("How many rooms are there?")
    turn = last(app.ask("How many rooms are there?"))  # a new conversation, the same data
    assert turn["requests"] == 0 and turn["kept"] == 1
    assert app.fake.asked("copilot") == 1


def test_a_conversation_sends_its_last_turns(make, tmp_path):
    app = make(copilot=[said("The STORE is 5700 x 3000."), said("It has flooring only.")])
    app.good(tmp_path)
    one = app.ask("How big is the STORE?")
    two = app.ask("And its finishes?", one["id"])
    assert [t["status"] for t in two["turns"]] == ["answered", "answered"]
    assert two["id"] == one["id"]
    assert "Earlier in this conversation" not in app.fake.questions[0].parts[-1]
    later = "\n".join(app.fake.questions[1].parts)
    assert "Q: How big is the STORE?\nA: The STORE is 5700 x 3000." in later
    listed = app.client.get(app.url("/copilot")).json()["conversations"]
    assert [(c["id"], c["questions"]) for c in listed] == [(one["id"], 2)]


# -- changes -------------------------------------------------------------------------------------


def _set(target, field, value, collection=None):
    out = {"op": "set", "target": target, "field": field, "value": value, "why": "asked"}
    return out if collection is None else {**out, "collection": collection}


def test_a_change_is_checked_and_changes_nothing_until_applied(make, tmp_path):
    app = make(
        copilot=said(
            "Proposed.",
            changes=[
                _set(STORE, "length_mm", "5800", "rooms"),
                _set("GF", "plaster_height_mm", "13000"),
                _set("GF", "brick_height_mm", "3.2 m"),
                _set("GF", "id", "G"),
                _set("GF-NOPE", "length_mm", "1000"),
                _set("D1", "width_mm", "1000", "opening_types"),
                _set("GF", "colour", "red"),
            ],
        )
    )
    app.good(tmp_path)
    before = app.store.model_bytes(app.pid)
    conversation = app.ask("Make the store 5800 long and the plaster 13000 high")
    turn = last(conversation)
    assert app.store.model_bytes(app.pid) == before  # asking changed nothing
    room, level = turn["changes"]
    assert room["text"] == f"Room {STORE}: length 5700 mm -> 5800 mm"
    assert (room["before"], room["value"], room["status"]) == (5700, 5800, "proposed")
    assert level["warnings"] == ["13000 mm is unusual for this (1800-12000 mm is usual)"]
    assert {s["why"] for s in turn["set_aside"]} == {
        "'3.2 m' is not a value brick_height_mm can take (give sizes in mm)",
        "id is not changed through the copilot",
        "GF-NOPE is not in the model",
        "it is 1000 mm already",
        "levels have no field 'colour'",
    }

    done = app.decide(conversation, [room])
    assert done["done"]["applied"] == [room["key"]] and done["done"]["model_changed"]
    changed = next(r for r in app.model()["rooms"] if r["id"] == STORE)
    assert changed["length_mm"] == 5800
    assert changed["review_note"].startswith(
        'Changed through the copilot: length 5800 mm (was 5700 mm), asked "Make the store'
    )
    result = take_off(app.store, app.pid).result
    line = next(ln for ln in result.all_lines() if STORE in ln.sources)
    # 1 x 5.8 x 3.0 = 17.400 sqm, measured by the engine; NEEDS_REVIEW until the note is cleared.
    assert str(line.quantity) == "17.400" and line.status.value == "NEEDS_REVIEW"
    # 90.698 - 17.100 + 17.400 = 90.998
    assert str(result.items[0].total) == "90.998"
    shown = last(app.conversation(conversation["id"]))["changes"]
    assert [c["status"] for c in shown] == ["applied", "proposed"]
    assert "Copilot changes applied" in {e["action"] for e in app.audit()}
    again = app.decide(conversation, [room])
    assert again["done"]["refused"] == {room["key"]: "it was applied already"}


def test_a_change_whose_entry_changed_since_is_refused(make, tmp_path):
    app = make(copilot=said("Proposed.", changes=[_set(STORE, "length_mm", "5800")]))
    app.good(tmp_path)
    conversation = app.ask("Make the store 5800 long")
    (change,) = last(conversation)["changes"]
    model = app.model()
    next(r for r in model["rooms"] if r["id"] == STORE)["length_mm"] = 5750
    app.model(**model)
    done = app.decide(conversation, [change])
    assert done["done"]["refused"] == {change["key"]: "it is 5750 mm now, not 5700 mm: ask again"}
    assert next(r for r in app.model()["rooms"] if r["id"] == STORE)["length_mm"] == 5750
    assert last(app.conversation(conversation["id"]))["changes"][0]["status"] == "refused"


def test_dismissing_a_change_changes_nothing(make, tmp_path):
    app = make(copilot=said("Proposed.", changes=[_set(STORE, "length_mm", "5800")]))
    app.good(tmp_path)
    conversation = app.ask("Make the store 5800 long")
    before = app.store.model_bytes(app.pid)
    app.decide(conversation, last(conversation)["changes"], apply=False)
    assert app.store.model_bytes(app.pid) == before
    assert last(app.conversation(conversation["id"]))["changes"][0]["status"] == "dismissed"
    assert "Copilot changes dismissed" in {e["action"] for e in app.audit()}
    r = app.client.post(
        app.url(f"/copilot/{conversation['id']}/decide"), json={"keys": ["nope"], "apply": True}
    )
    assert r.status_code == 404


def test_names_and_tags_go_onto_the_drawing_with_a_note(make, tmp_path, monkeypatch):
    app = make(
        copilot=said(
            "Proposed.",
            changes=[
                {"op": "name_space", "target": "S5", "value": "TOILET"},
                {"op": "tag_opening", "target": "O7", "value": "D3"},
                {"op": "name_space", "target": "S3", "value": "STORE"},
                {"op": "name_space", "target": "S99", "value": "HALL"},
            ],
        )
    )
    app.good(tmp_path, plan=synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    conversation = app.ask("Name S5 TOILET, tag O7 D3 and call S3 STORE")
    turn = last(conversation)
    # Code looked the shapes up from the question's own words.
    assert {"S5 on the drawings", "O7 on the drawings"} <= {f["title"] for f in turn["looked"]}
    space, tag = turn["changes"]
    assert space["text"].endswith(": name space S5 TOILET") and space["drawing"] == app.did
    assert {s["why"] for s in turn["set_aside"]} == {
        "it is named OFFICE already: rename it on the Drawings tab",
        "no drawing has S99",
    }
    assert app.entry(app.did).get("edits") in (None, [])
    done = app.decide(conversation, [space, tag])
    assert sorted(done["done"]["applied"]) == sorted([space["key"], tag["key"]])
    assert done["done"]["drawings"] == [app.did]
    edits = app.entry(app.did)["edits"]
    assert [(e["action"], e.get("name") or e.get("tag")) for e in edits] == [
        ("name_space", "TOILET"),
        ("tag_opening", "D3"),
    ]
    assert all(
        e["review_note"].startswith(f"{notes.FROM_DRAWING} (asked of the copilot): check the")
        for e in edits
    )
    reading = app.store.extraction(app.pid, app.did)
    assert next(s for s in reading.geometry.spaces if s.id == "S5").name == "TOILET"
    assert "Copilot changes applied on a drawing" in {e["action"] for e in app.audit()}


# -- failures, one question at a time, and what is kept ------------------------------------------


def test_a_failure_is_said_and_the_next_question_can_be_asked(make, tmp_path):
    until = datetime.now(UTC) + timedelta(hours=3)
    app = make(
        copilot=[
            DailyLimit("the day's free requests are used up", until),
            AIBusy("busy"),
            said("Six rooms."),
        ]
    )
    app.good(tmp_path)
    one = last(app.ask("How many rooms?"))
    assert one["status"] == "failed" and one["message"].startswith("The day's free requests")
    two = last(app.ask("How many rooms?"))
    assert two["message"] == "The AI service is busy: ask again in a few minutes."
    assert last(app.ask("How many rooms?"))["answer"] == "Six rooms."


def test_one_question_of_a_project_at_a_time(make, tmp_path):
    go = threading.Event()

    def slow(question):
        assert go.wait(10)
        return said("Done.")

    app = make(copilot=slow)
    app.good(tmp_path)
    r = app.client.post(app.url("/copilot"), json={"question": "How many rooms?"})
    assert r.status_code == 200 and r.json()["asking"] is True
    busy = app.ask("And walls?", status=409)
    assert "still answering" in busy["detail"]
    go.set()
    assert app.copilot.wait(app.pid)
    cid = r.json()["conversation"]["id"]
    assert last(app.conversation(cid))["answer"] == "Done."


def test_a_question_left_unanswered_by_a_restart_is_said_so(make, tmp_path):
    app = make()
    app.good(tmp_path)
    cid = "20260101T000000000000-abcdef"
    app.store.save_copilot_conversation(
        app.pid,
        {"id": cid, "title": "x", "turns": [{"id": "t1", "question": "x", "status": "asking"}]},
    )
    assert last(app.conversation(cid))["status"] == "interrupted"
    r = app.client.get(app.url("/copilot/../../settings"))
    assert r.status_code == 404
    assert app.client.get(app.url("/copilot/nope")).status_code == 404


def test_conversations_are_kept_in_the_project_and_its_backup(make, tmp_path):
    app = make(copilot=said("Six rooms."))
    app.good(tmp_path)
    cid = app.ask("How many rooms?")["id"]
    archive = tmp_path / "one.zip"
    backup.create_backup(app.store.docs, app.store.blobs, archive, project_ids=[app.pid])
    docs, blobs = MemoryObjects(), MemoryObjects()
    backup.restore_backup(archive, docs, blobs)
    restored = Store(docs=docs, blobs=blobs)
    assert restored.copilot_conversation(app.pid, cid) == app.store.copilot_conversation(
        app.pid, cid
    )
