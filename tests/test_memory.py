"""Phase 5 of the AI engine, through the app with a fake model: the consultant memory (what a
person remembers from a checked project, proposed on the next one by code, never applied until a
person accepts it, and then with a review note) and AI across an estimate's blocks (one worker,
answers shared, the day's limit found once). Nothing reaches a network; all values invented."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from buildmetric.ai.client import DailyLimit
from buildmetric.app import backup, memory
from buildmetric.app.api import create_app
from buildmetric.app.objects import MemoryObjects
from buildmetric.app.store import Store
from buildmetric.model import notes
from tests import drawing_builder
from tests.ai_fakes import FakeClient, page_of
from tests.test_ai_prepare import NOTES, _boq, _field
from tests.test_app import _complete_floor

FIRM = "Synthetic Architects"
FROM_MEMORY = f"From the consultant memory ({FIRM})"


class Firm:
    """The app, with a fake model, and the projects of one design consultant."""

    def __init__(self, tmp_path, ai=True, **answers):
        self.tmp = tmp_path
        self.client = TestClient(create_app(tmp_path / "data", ai_enabled=ai))
        self.fake = FakeClient(**answers)
        self.client.app.state.ai_model = self.fake
        self.runs = self.client.app.state.ai_runs
        self.store = self.client.app.state.store

    def project(self, name, *, allow=False):
        pid = self.client.post("/api/projects", json={"name": name}).json()["id"]
        if allow:
            r = self.client.put(self.url(pid, "/ai/consent"), json={"allowed": True})
            assert r.status_code == 200, r.text
        return pid

    def url(self, pid, path=""):
        return f"/api/projects/{pid}{path}"

    def upload(self, pid, path):
        with path.open("rb") as file:
            r = self.client.post(self.url(pid, "/drawings"), files={"file": (path.name, file)})
        assert r.status_code == 201, r.text
        return r.json()["entry"]["id"]

    def plan(self, pid):
        """The synthetic floor plan uploaded and applied to GF: its id and the model."""
        did = self.upload(pid, drawing_builder.build_floor_plan(self.tmp / f"{pid}.pdf"))
        r = self.client.post(self.url(pid, f"/drawings/{did}/apply"), json={"level": "GF"})
        assert r.status_code == 200, r.text
        return did, r.json()["model"]

    def model(self, pid, model=None, **changes):
        current = model if model is not None else self.client.get(self.url(pid)).json()["model"]
        if model is not None or changes:
            current.update(changes)
            r = self.client.put(self.url(pid, "/model"), json=current)
            assert r.status_code == 200, r.text
        return current

    def memory(self, pid, against=None):
        r = self.client.get(
            self.url(pid, "/memory"), params={"consultant": against} if against else None
        )
        assert r.status_code == 200, r.text
        return r.json()

    def remember(self, pid, keys=None, *, consultant=None, name=None, status=200):
        if keys is None:
            keys = [c["key"] for c in self.memory(pid, consultant)["candidates"]]
        body = {"keys": keys, "consultant": consultant, "name": name}
        r = self.client.post(self.url(pid, "/memory/remember"), json=body)
        assert r.status_code == status, r.text
        return r.json()

    def choose(self, pid, consultant):
        r = self.client.put(self.url(pid, "/memory/consultant"), json={"consultant": consultant})
        assert r.status_code == 200, r.text
        return r.json()

    def decide(self, pid, recalls, accept=True):
        body = {"keys": [x["key"] for x in recalls], "accept": accept}
        r = self.client.post(self.url(pid, "/memory/decide"), json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def lines(self, pid, code):
        r = self.client.post(self.url(pid, "/takeoff"))
        assert r.status_code == 200, r.text
        item = next(i for i in r.json()["items"] if i["code"] == code)
        return {tuple(line["sources"]): line["status"] for line in item["lines"]}

    def estimate(self, *blocks):
        body = {
            "info": {"name_of_work": "Synthetic campus"},
            "blocks": [{"id": b, "name": f"Block {b}", "project": pid} for b, pid in blocks],
        }
        r = self.client.post("/api/estimates", json=body)
        assert r.status_code == 201, r.text
        return r.json()["meta"]["id"]


def proposed(view, kind=None):
    return {
        r["text"]: r
        for r in view["recalls"]
        if r["status"] == "proposed" and kind in (None, r["kind"])
    }


def taught(firm):
    """Project A, its floor plan completed and checked, everything remembered into a new
    consultant's memory. Returns (A, the consultant's id)."""
    a = firm.project("Hostel A")
    _, model = firm.plan(a)
    firm.model(a, _complete_floor(model))
    done = firm.remember(a, name=FIRM)["done"]
    assert done["name"] == FIRM and done["remembered"] > 10
    return a, done["consultant"]


# -- what a project can teach --------------------------------------------------------------------


def test_a_project_teaches_only_what_stands_checked_and_only_when_ticked(tmp_path):
    firm = Firm(tmp_path)
    a = firm.project("Hostel A")
    _, model = firm.plan(a)
    model = _complete_floor(model)
    next(r for r in model["rooms"] if r["name"] == "OFFICE")["review_note"] = "Check the floor"
    next(t for t in model["opening_types"] if t["tag"] == "D2")["review_note"] = "Check the row"
    model["boq_items"] += [
        {"code": "2", "description": "Granite flooring", "unit": "Sqm", "calculator": "flooring",
         "finish": "granite", "review_note": "Calculator chosen by AI: check it"},
        {"code": "3", "description": "Sundry work", "unit": "Sqm"},
    ]  # fmt: skip
    firm.model(a, model)
    found = {c["text"]: c for c in firm.memory(a)["candidates"]}
    assert found["Type D1: door 1000 x 2100 mm, sill 0 mm"]["why"] == (
        "read from the drawing's schedule"
    )
    assert found["Rooms named STORE: flooring: vitrified"]["why"] == (
        "set on the project, no review note open"
    )
    assert "Level GF: plaster height: 3000 mm" in found
    assert "Level GF: brick height: 2800 mm" in found
    assert "Item (Sqm) VITRIFIED TILE FLOORING: flooring, finish vitrified" in found
    # Open review notes: the OFFICE's finish, the type D2, item 2. Item 3 has no calculator.
    assert not [t for t in found if "OFFICE" in t or "D2" in t or "GRANITE" in t or "SUNDRY" in t]
    assert {c["status"] for c in found.values()} == {"new"}
    assert firm.store.consultants() == []  # nothing remembered until a person ticks it


def test_remembering_names_the_consultant_and_keeps_where_each_value_came_from(tmp_path):
    firm = Firm(tmp_path)
    a, mid = taught(firm)
    assert firm.store.meta(a)["consultant"]["id"] == mid  # its consultant now
    shown = firm.client.get(f"/api/memory/{mid}").json()
    assert shown["name"] == FIRM and shown["projects"] == [{"id": a, "name": "Hostel A"}]
    rooms = next(k for k in shown["kinds"] if k["kind"] == "room")["conventions"]
    store_room = next(c for c in rooms if c["label"] == "Rooms named STORE: flooring")
    ((variant),) = store_room["variants"]
    assert variant["text"] == "vitrified" and variant["sources"][0]["name"] == "Hostel A"
    assert shown["prefixes"] == ["SYN"] and shown["layers"] == 8
    listed = firm.client.get("/api/memory").json()
    assert [(c["id"], c["projects"]) for c in listed] == [(mid, 1)]
    # Remembered again: nothing new, every candidate is this project's already.
    again = firm.memory(a)
    assert {c["status"] for c in again["candidates"]} == {"here"}
    assert firm.remember(a, consultant=mid)["done"]["already"] == len(again["candidates"])
    audit = [e["action"] for e in firm.client.get(firm.url(a, "/audit")).json()]
    assert f"Remembered for {FIRM}" in audit


def test_the_next_project_gets_proposals_that_change_nothing_until_accepted(tmp_path):
    firm = Firm(tmp_path)
    _, mid = taught(firm)
    b = firm.project("Hostel B")
    _, model = firm.plan(b)
    model["levels"] = [{"id": "GF", "name": "Ground"}]
    model["boq_items"] = [{"code": "7", "description": "Vitrified tile  flooring", "unit": "Sqm"}]
    next(r for r in model["rooms"] if r["name"] == "STORE")["finishes"] = {"flooring": "granite"}
    firm.model(b, model)
    view = firm.memory(b)
    assert view["consultant"] is None and view["recalls"] == []  # none until one is chosen
    (suggested,) = view["suggested"]
    assert suggested["id"] == mid
    assert suggested["why"] == [
        "8 of this project's 8 layer names are theirs",
        "drawing numbers start SYN, as theirs do",
    ]
    before = firm.store.model(b)
    view = firm.choose(b, mid)
    assert firm.store.model(b) == before  # choosing a consultant changes nothing
    found = proposed(view)
    assert set(found) == {
        "Rooms named CORRIDOR (1): flooring vitrified",
        "Rooms named OFFICE (1): flooring vitrified",
        "Rooms named ROOM (2): flooring vitrified",
        "Rooms named TOILET (1): flooring vitrified",
        "Level GF: plaster height 3000 mm",
        "Level GF: brick height 2800 mm",
        "Item 7: flooring, finish vitrified",
    }  # not the STORE: its flooring is this project's own; no type: the schedule was read
    assert found["Item 7: flooring, finish vitrified"]["reasons"] == [
        f"Remembered from 1 project(s) of {FIRM}."
    ]
    # Rejected: it stays rejected.
    firm.decide(b, [found["Level GF: brick height 2800 mm"]], accept=False)
    accepted = [r for t, r in found.items() if "brick" not in t]
    done = firm.decide(b, accepted)["done"]
    assert sorted(done["accepted"]) == sorted(r["key"] for r in accepted)
    assert done["model_changed"] and done["refused"] == {}
    view = firm.memory(b)
    assert proposed(view) == {}
    assert [r["text"] for r in view["recalls"]] == ["Level GF: brick height 2800 mm"]
    model = firm.model(b)
    rooms = {r["id"]: r for r in model["rooms"]}
    corridor = rooms["GF-CORRIDOR-11330x1800"]
    assert corridor["finishes"] == {"flooring": "vitrified"}
    assert corridor["review_note"] == f"{FROM_MEMORY}: check the flooring on this project"
    assert not notes.from_drawing(corridor["review_note"])  # reading the plan again keeps it
    assert rooms["GF-STORE-5700x3000"]["finishes"] == {"flooring": "granite"}  # never overwritten
    assert "review_note" not in rooms["GF-STORE-5700x3000"]
    level = model["levels"][0]
    assert (level["plaster_height_mm"], level.get("brick_height_mm")) == (3000, None)
    item = model["boq_items"][0]
    assert (item["calculator"], item["finish"]) == ("flooring", "vitrified")
    assert item["review_note"].startswith(f"{FROM_MEMORY}: check the calculator (flooring)")
    # Accepted again: it no longer applies.
    again = firm.decide(b, accepted[:1])["done"]
    assert "no longer applies" in again["refused"][accepted[0]["key"]]
    # Its lines stay NEEDS_REVIEW until a person checks each value on this project.
    model["levels"][0]["brick_height_mm"] = 2800
    firm.model(b, model)
    lines = firm.lines(b, "7")
    assert lines and set(lines.values()) == {"NEEDS_REVIEW"}
    for entry in [*model["rooms"], *model["levels"], *model["boq_items"]]:
        entry.pop("review_note", None)
    firm.model(b, model)
    rooms_now = {k: v for k, v in firm.lines(b, "7").items() if k[0] in rooms}
    assert len(rooms_now) == 5 and set(rooms_now.values()) == {"CALCULATED"}


def test_a_type_the_project_lacks_is_proposed_from_memory(tmp_path):
    firm = Firm(tmp_path)
    _, mid = taught(firm)
    b = firm.project("Hostel B")
    _, model = firm.plan(b)
    model["opening_types"] = [t for t in model["opening_types"] if t["tag"] != "D1"]
    d2 = next(t for t in model["opening_types"] if t["tag"] == "D2")
    d2["width_mm"] = None  # read without its width
    firm.model(b, model)
    found = proposed(firm.choose(b, mid), "opening_type")
    assert set(found) == {
        "Type D1: door 1000 x 2100 mm, sill 0 mm",
        "Type D2: fill in door 900 x 2100 mm, sill 0 mm",
    }
    firm.decide(b, list(found.values()))
    types = {t["tag"]: t for t in firm.model(b)["opening_types"]}
    assert types["D1"]["provenance"] == "MEMORY"
    assert (types["D1"]["width_mm"], types["D1"]["height_mm"]) == (1000, 2100)
    assert types["D1"]["review_note"].startswith(f"{FROM_MEMORY}: check the kind and sizes")
    assert types["D2"]["width_mm"] == 900 and types["D2"]["provenance"] == "SCHEDULE_TABLE"
    assert types["D2"]["review_note"].startswith(FROM_MEMORY)


def test_every_value_is_kept_and_the_one_most_projects_had_is_proposed(tmp_path):
    firm = Firm(tmp_path)
    a, mid = taught(firm)

    def with_store_flooring(name, flooring):
        pid = firm.project(name)
        _, model = firm.plan(pid)
        model = _complete_floor(model)
        room = next(r for r in model["rooms"] if r["name"] == "STORE")
        room["finishes"] = {} if flooring is None else {"flooring": flooring}
        firm.model(pid, model)
        return pid

    c = with_store_flooring("Hostel C", "granite")
    candidate = next(
        x for x in firm.memory(c, mid)["candidates"] if x["label"] == "Rooms named STORE: flooring"
    )
    assert (candidate["status"], candidate["remembered"]) == ("differs", "vitrified")
    firm.remember(c, [candidate["key"]], consultant=mid)
    d = with_store_flooring("Hostel D", None)
    (recall,) = proposed(firm.choose(d, mid), "room").values()
    # One project each: the one remembered last.
    assert recall["text"] == "Rooms named STORE (1): flooring granite"
    assert recall["reasons"][-1] == "Other values remembered: vitrified (1 project(s))."
    # A changes its mind and is remembered again: its earlier value goes with it.
    model = firm.model(a)
    next(r for r in model["rooms"] if r["name"] == "STORE")["finishes"] = {"flooring": "granite"}
    firm.model(a, model)
    changed = next(
        x for x in firm.memory(a)["candidates"] if x["label"] == "Rooms named STORE: flooring"
    )
    firm.remember(a, [changed["key"]], consultant=mid)
    (recall,) = proposed(firm.memory(d), "room").values()
    assert recall["varies"] == [] and recall["projects"] == 2


def test_layer_roles_a_person_set_are_remembered_and_proposed(tmp_path):
    firm = Firm(tmp_path)
    a = firm.project("Hostel A")
    did, _ = firm.plan(a)
    r = firm.client.post(
        firm.url(a, f"/drawings/{did}/read"), json={"profile": {"A-DIMS": "other"}}
    )
    assert r.status_code == 200, r.text
    layer = next(c for c in firm.memory(a)["candidates"] if c["kind"] == "layer_role")
    assert (layer["text"], layer["why"]) == (
        "Layer A-DIMS: other",
        "set by hand in a drawing's layers",
    )
    mid = firm.remember(a, [layer["key"]], name=FIRM)["done"]["consultant"]
    b = firm.project("Hostel B")
    other, _ = firm.plan(b)
    (recall,) = proposed(firm.choose(b, mid), "layer_role").values()
    assert recall["text"] == "Layer A-DIMS: read as other (on 1 drawing(s))"
    assert firm.store.drawing_entry(b, other).get("profile") in (None, {})
    done = firm.decide(b, [recall])["done"]
    assert done["drawings"] == [other] and not done["model_changed"]
    assert firm.store.drawing_entry(b, other)["profile"] == {"A-DIMS": "other"}
    assert firm.store.extraction(b, other).layer_profile["A-DIMS"] == "other"  # read again
    assert proposed(firm.memory(b)) == {}
    audit = [e["action"] for e in firm.client.get(firm.url(b, "/audit")).json()]
    assert "layer roles changed" in audit
    # Its role is known: the AI is not asked about that layer (the others it is).
    assert memory.covered(firm.store, b, "layers") == {"A-DIMS"}


# -- fewer questions for the AI ------------------------------------------------------------------


def test_memory_spares_the_ai_the_questions_people_answered_before(tmp_path):
    firm = Firm(
        tmp_path,
        notes={"fields": [_field("storey_height_mm", 3300, "FLOOR TO FLOOR HEIGHT 3300 MM.")]},
        boq_mapping=_boq({"code": "1", "calculator": "flooring", "finish": "tile"}),
    )
    levels = [
        {"id": "GF", "name": "Ground", "storey_height_mm": 3000},
        {"id": "FF", "name": "First"},
    ]
    items = [{"code": "1", "unit": "Sqm", "description": "Tile flooring"}]
    a = firm.project("Hostel A", allow=True)
    firm.upload(a, page_of(tmp_path / "a-notes.pdf", NOTES))
    firm.model(a, levels=levels, boq_items=items)
    assert firm.client.post(firm.url(a, "/ai/prepare")).status_code == 200
    assert firm.runs.wait(a)
    run = firm.client.get(firm.url(a, "/ai")).json()["run"]
    chosen = [
        p for p in run["proposals"] if p["kind"] == "boq_item" or p["text"].startswith("Floor")
    ]
    assert len(chosen) == 2
    r = firm.client.post(
        firm.url(a, "/ai/decide"), json={"keys": [p["key"] for p in chosen], "accept": True}
    )
    assert r.status_code == 200, r.text
    # Unchecked yet: nothing of the AI's can be remembered.
    assert not [c for c in firm.memory(a)["candidates"] if c["kind"] in ("notes", "boq_item")]
    model = firm.model(a)
    for entry in [*model["levels"], *model["boq_items"]]:
        entry.pop("review_note", None)  # a person checked them
    firm.model(a, model)
    found = {c["kind"]: c for c in firm.memory(a)["candidates"]}
    assert found["notes"]["text"].endswith("storey height 3300 mm")
    assert found["boq_item"]["why"] == "chosen on the BOQ tab, checked"
    mid = firm.remember(a, name=FIRM)["done"]["consultant"]
    asked = len(firm.fake.questions)

    b = firm.project("Hostel B", allow=True)
    did = firm.upload(b, page_of(tmp_path / "b-notes.pdf", NOTES))
    firm.model(b, levels=levels, boq_items=items)
    firm.choose(b, mid)
    plan = firm.client.get(firm.url(b, "/ai/plan")).json()
    assert not [s for s in plan["steps"] if s["kind"] in ("notes", "boq")]
    r = firm.client.post(firm.url(b, "/ai/prepare"))
    assert r.status_code == 409 and "nothing for the AI to read" in r.json()["detail"]
    assert len(firm.fake.questions) == asked  # nothing asked again
    found = proposed(firm.memory(b))
    notes_recall = found["General notes of b-notes.pdf: storey height 3300 mm (1 entries)"]
    assert notes_recall["drawing"] == did and notes_recall["targets"] == ["FF"]
    firm.decide(b, list(found.values()))
    model = firm.model(b)
    first = model["levels"][1]
    assert first["storey_height_mm"] == 3300
    assert first["review_note"] == (
        f'{FROM_MEMORY}: the general notes say "FLOOR TO FLOOR HEIGHT 3300 MM.": check the '
        "storey height in the general notes"
    )
    assert model["levels"][0]["storey_height_mm"] == 3000  # its own value
    assert model["boq_items"][0]["calculator"] == "flooring"


def test_rooms_and_layers_memory_proposes_are_not_sent_to_the_ai(tmp_path):
    firm = Firm(
        tmp_path,
        room_finishes={"rooms": []},
        layer_roles={"layers": []},
    )
    _, mid = taught(firm)
    b = firm.project("Hostel B", allow=True)
    did, model = firm.plan(b)
    model["rooms"] = [{**r, "finishes": {}} for r in model["rooms"]]
    firm.model(b, model)
    firm.choose(b, mid)
    r = firm.client.post(firm.url(b, "/ai/finishes"))
    assert r.status_code == 200, r.text
    assert r.json()["remembered"] == 5  # CORRIDOR, OFFICE, ROOM, STORE, TOILET
    assert firm.fake.asked("room_finishes") == 0
    r = firm.client.post(firm.url(b, f"/drawings/{did}/ai/layers"))
    assert r.status_code == 200, r.text
    assert firm.fake.asked("layer_roles") == 1  # no layer role was remembered


# -- forgetting, deleting, the store -------------------------------------------------------------


def test_owners_forget_and_delete_and_projects_keep_what_they_accepted(tmp_path):
    firm = Firm(tmp_path)
    a, mid = taught(firm)
    shown = firm.client.get(f"/api/memory/{mid}").json()
    levels = next(k for k in shown["kinds"] if k["kind"] == "level")["conventions"]
    r = firm.client.post(f"/api/memory/{mid}/forget", json={"keys": [c["key"] for c in levels]})
    assert r.status_code == 200 and r.json()["forgotten"] == 2
    assert r.json()["counts"]["level"] == 0
    r = firm.client.patch(f"/api/memory/{mid}", json={"name": "Renamed Architects"})
    assert r.json()["name"] == "Renamed Architects"
    r = firm.client.post(f"/api/memory/{mid}/forget", json={"project": a})
    assert r.json()["counts"] == dict.fromkeys(memory.KIND_WORDS, 0)
    assert [line["what"] for line in r.json()["log"][:3]] == [
        "Forgot what came from a project (12 convention(s))",
        "Renamed from Synthetic Architects",
        "Forgot 2 convention(s)",
    ]
    assert firm.client.delete(f"/api/memory/{mid}").status_code == 200
    assert firm.client.get(f"/api/memory/{mid}").status_code == 404
    view = firm.memory(a)
    assert view["consultant"]["missing"] and view["recalls"] == []
    assert firm.client.get("/api/memory/not-an-id").status_code == 404


def test_memory_is_in_a_full_backup_and_left_out_of_a_selective_one(tmp_path):
    firm = Firm(tmp_path)
    _, mid = taught(firm)
    b = firm.project("Hostel B")
    firm.plan(b)
    found = proposed(firm.choose(b, mid))
    firm.decide(b, list(found.values())[:1], accept=False)
    whole = tmp_path / "whole.zip"
    backup.create_backup(firm.store.docs, firm.store.blobs, whole)
    docs, blobs = MemoryObjects(), MemoryObjects()
    backup.restore_backup(whole, docs, blobs)
    restored = Store(docs=docs, blobs=blobs)
    assert restored.consultant(mid) == firm.store.consultant(mid)
    assert restored.memory_decisions(b) == firm.store.memory_decisions(b) != {}
    assert memory.recalls(restored, b) == memory.recalls(firm.store, b)
    one = tmp_path / "one.zip"
    report = backup.create_backup(firm.store.docs, firm.store.blobs, one, project_ids=[b])
    assert ("memory/", "consultants' memory: not included in a selective backup") in report.skipped
    docs, blobs = MemoryObjects(), MemoryObjects()
    backup.restore_backup(one, docs, blobs)
    restored = Store(docs=docs, blobs=blobs)
    assert restored.consultants() == [] and restored.memory_decisions(b) != {}
    assert memory.project_view(restored, b)["consultant"]["missing"]


def test_a_consultant_record_edited_by_hand_is_not_read(tmp_path):
    firm = Firm(tmp_path)
    a, mid = taught(firm)
    record = firm.store.consultant(mid)
    record["conventions"]["x"] = {"typo": True}
    firm.store.save_consultant(record)
    assert memory.load(firm.store, mid) is None
    assert firm.client.get("/api/memory").json() == [{"id": mid, "name": FIRM, "broken": True}]
    assert firm.memory(a)["recalls"] == []
    assert firm.client.get(f"/api/memory/{mid}").status_code == 404
    # a record whose id is not its file's is not listed at all (nor does it break the list)
    firm.store._put_json("memory/c-0123456789.json", {"name": "Copied by hand"})
    assert [c["id"] for c in firm.client.get("/api/memory").json()] == [mid]
    assert firm.client.get("/api/memory/c-0123456789").status_code == 404
    # an owner can still delete what cannot be read
    assert firm.client.delete(f"/api/memory/{mid}").json() == {"deleted": mid}
    assert firm.client.delete(f"/api/memory/{mid}").status_code == 404
    assert [c["id"] for c in firm.client.get("/api/memory").json()] == []


# -- AI across an estimate's blocks --------------------------------------------------------------

ITEMS = [{"code": "1", "unit": "Sqm", "description": "Tile flooring"}]


def test_an_estimate_prepares_its_blocks_on_one_worker_sharing_answers(tmp_path):
    firm = Firm(tmp_path, boq_mapping=_boq({"code": "1", "calculator": "flooring", "finish": "t"}))
    a = firm.project("Block A", allow=True)
    b = firm.project("Block B", allow=True)
    c = firm.project("Block C")  # AI not allowed for it
    for pid in (a, b, c):
        firm.model(pid, boq_items=ITEMS)
    eid = firm.estimate(("A", a), ("B", b), ("C", c))
    plan = firm.client.get(f"/api/estimates/{eid}/ai/plan").json()
    assert [(x["id"], x["questions"]) for x in plan["blocks"]] == [("A", 1), ("B", 1), ("C", 1)]
    assert firm.fake.questions == []  # the plan sends nothing
    r = firm.client.post(f"/api/estimates/{eid}/ai/prepare")
    assert r.status_code == 200, r.text
    assert r.json()["started"] == ["A", "B"]
    assert "not allowed for its project" in r.json()["skipped"]["C"]
    assert firm.runs.wait(a) and firm.runs.wait(b)
    # One request: block B's identical question took block A's answer.
    assert firm.fake.asked("boq_mapping") == 1
    copies = [
        firm.store.ai_answer(b, info.name.removesuffix(".json"))
        for info in firm.store.docs.files(f"projects/{b}/ai/answers")
    ]
    assert [x["from_project"] for x in copies] == [a]
    view = firm.client.get(f"/api/estimates/{eid}/ai").json()
    blocks = {x["id"]: x for x in view["blocks"]}
    for block in ("A", "B"):
        run = blocks[block]["prepare"]
        assert (run["status"], run["undecided"], run["estimate"]) == ("done", 1, eid)
    assert blocks["C"]["consent"] is None and blocks["C"]["prepare"] is None
    assert view["requests_last_day"] == 1 and blocks["B"]["requests_last_day"] == 0
    assert blocks["A"]["check"]["ready"] is False  # the check by code, without AI
    audit = [e["action"] for e in firm.client.get(f"/api/estimates/{eid}/audit").json()]
    assert "AI runs started for the blocks" in audit


def test_the_days_limit_one_block_found_holds_the_others_without_asking(tmp_path):
    until = datetime.now(UTC) + timedelta(hours=1)
    firm = Firm(tmp_path, boq_mapping=[DailyLimit("used up", until)])
    a = firm.project("Block A", allow=True)
    b = firm.project("Block B", allow=True)
    firm.model(a, boq_items=ITEMS)
    firm.model(b, boq_items=[{"code": "9", "unit": "Sqm", "description": "Granite flooring"}])
    eid = firm.estimate(("A", a), ("B", b))
    assert firm.client.post(f"/api/estimates/{eid}/ai/prepare").json()["started"] == ["A", "B"]
    assert firm.runs.wait(a) and firm.runs.wait(b)
    assert firm.fake.asked("boq_mapping") == 1  # B never spent a failed request on it
    blocks = {x["id"]: x for x in firm.client.get(f"/api/estimates/{eid}/ai").json()["blocks"]}
    assert blocks["A"]["prepare"]["status"] == blocks["B"]["prepare"]["status"] == "waiting"
    assert "another run found it" in blocks["B"]["prepare"]["message"]
    light = firm.client.get(f"/api/estimates/{eid}/ai", params={"light": True}).json()
    assert [x["prepare"]["status"] for x in light["blocks"]] == ["waiting", "waiting"]
    assert "check" not in light["blocks"][0]  # nothing measured while runs are followed
    view = firm.client.post(f"/api/estimates/{eid}/ai/stop").json()
    assert {x["prepare"]["status"] for x in view["blocks"]} == {"stopped"}


def test_one_consultant_for_every_block_of_an_estimate(tmp_path):
    firm = Firm(tmp_path, ai=False)
    _, mid = taught(firm)
    b = firm.project("Block B")
    c = firm.project("Block C")
    firm.plan(b)
    eid = firm.estimate(("B", b), ("C", c))
    view = firm.client.put(f"/api/estimates/{eid}/consultant", json={"consultant": mid}).json()
    assert view["enabled"] is False  # memory works with the AI helper off
    assert [(x["id"], x["consultant"]["name"]) for x in view["blocks"]] == [
        ("B", FIRM),
        ("C", FIRM),
    ]
    blocks = {x["id"]: x for x in view["blocks"]}
    assert blocks["B"]["recalls"] > 0 and blocks["C"]["recalls"] == 0
    r = firm.client.post(f"/api/estimates/{eid}/ai/prepare")
    assert r.status_code == 403 and "turned off" in r.json()["detail"]
    r = firm.client.put(f"/api/estimates/{eid}/consultant", json={"consultant": "c-0000000000"})
    assert r.status_code == 404
    firm.client.put(f"/api/estimates/{eid}/consultant", json={"consultant": None})
    assert "consultant" not in firm.store.meta(b)
