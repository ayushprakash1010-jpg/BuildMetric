"""The Assistant (``app/assistant.py``): what is done, what one click does next and what only a
person can say, worked out from the project each time it is asked for. It changes nothing itself:
every step here goes through the route its button calls."""

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import buildmetric.takeoff
from buildmetric.ai.client import DailyLimit
from buildmetric.app import assistant as module
from buildmetric.app.api import create_app
from tests.ai_fakes import plan_answer, synthetic_plan
from tests.drawing_builder import scanned
from tests.test_ai_prepare import GOOD, App

ITEMS = [
    {"code": "1", "description": "Brick work in superstructure, 230 mm thick", "unit": "Cum"},
    {"code": "2", "description": "12 mm cement plaster on walls", "unit": "Sqm"},
    {"code": "3", "description": "Vitrified tile flooring", "unit": "Sqm"},
]
MAPPED = {
    "items": [
        {"code": "1", "calculator": "brickwork", "finish": None, "confidence": 0.9, "reason": "-"},
        {
            "code": "2",
            "calculator": "wall_plaster",
            "finish": "plaster12",
            "confidence": 0.9,
            "reason": "-",
        },
        {
            "code": "3",
            "calculator": "flooring",
            "finish": "tile",
            "confidence": 0.9,
            "reason": "-",
        },
    ]
}


class Helped(App):
    def look(self):
        r = self.client.get(self.url("/assistant"))
        assert r.status_code == 200, r.text
        return r.json()

    def cards(self, kind=None):
        return [c for c in self.look()["cards"] if kind in (None, c["kind"])]

    def items(self, items=ITEMS):
        self.model(boq_items=[{"calculator": "not_measured", **i} for i in items])

    def apply(self, step):
        r = self.client.post(
            self.url(f"/drawings/{step['drawing']}/apply"),
            json={"level": step["level"], "again": step["again"]},
        )
        assert r.status_code == 200, r.text
        return r.json()["model"]

    def edit(self, card, **edit):
        r = self.client.post(
            self.url(f"/drawings/{card['drawing']}/edits"), json={"at": [card["at"]], **edit}
        )
        assert r.status_code == 200, r.text


@pytest.fixture
def make(tmp_path):
    return lambda **answers: Helped(tmp_path, **answers)


@pytest.fixture
def plan(tmp_path, monkeypatch):
    """GROUND FLOOR PLAN; S5 (a toilet) and S7 without a name, O7 (a door) and O12 without a tag."""
    return synthetic_plan(tmp_path / "gf.pdf", monkeypatch)


def _states(view):
    return {s["id"]: s["state"] for s in view["stages"]}


def _titles(cards):
    return [c["title"] for c in cards]


def test_a_new_project_asks_for_its_drawings_and_its_boq(make):
    app = make()
    view = app.look()
    assert _titles(view["cards"]) == ["Add the drawings", "Add the BOQ"]
    assert view["next"] is None and view["filled"] == []
    assert _states(view)["files"] == "now" and _states(view)["excel"] == "todo"
    # Entered by hand: no drawing is asked for, but a floor to put things on is.
    app.model(rooms=[{"id": "R1", "level": "GF", "name": "HALL"}])
    app.items()
    assert _titles(app.cards())[0] == "Add the levels (floors)"


def test_looking_changes_and_sends_nothing(make, plan):
    app = make()
    app.upload(plan)
    app.items()
    before = (app.store.model_bytes(app.pid), app.store.meta(app.pid), app.store.audit_log(app.pid))
    app.look()
    after = (app.store.model_bytes(app.pid), app.store.meta(app.pid), app.store.audit_log(app.pid))
    assert after == before and app.fake.questions == []


def test_from_the_drawing_to_the_last_card(make, plan):
    """The whole way, each step by the route its button calls."""
    app = make(
        plan=plan_answer([("Z1", "TOILET")], [("Q1", "door", "D3")]),
        boq_mapping=MAPPED,
    )
    did = app.upload(plan)
    app.items()

    # 1. One click: the drawing into the model on the floor its title names, then the AI's reading.
    view = app.look()
    assert view["cards"] == [] or all(not c["before_next"] for c in view["cards"])
    step = view["next"]
    assert step["apply"] == [
        {"drawing": did, "title": "gf.pdf, page 1", "level": "GF", "again": False,
         "new_level": True}
    ]  # fmt: skip
    # The plan is one question, the BOQ one: what is sent is said before anything is.
    assert step["prepare"]["questions"] == 2 and step["check"] is None and step["hold"]
    assert any("no quantities, rates or amounts" in x for x in step["prepare"]["sends"])
    assert _states(view) == {
        "files": "done", "read": "now", "decide": "todo", "needs": "todo", "confirm": "todo",
        "excel": "todo",
    }  # fmt: skip
    assert [lv["id"] for lv in app.apply(step["apply"][0])["levels"]] == ["GF"]
    app.prepare()

    # 2. What it read is for a person to decide: before anything else, conflicts one by one.
    view = app.look()
    decide = [c for c in view["cards"] if c["group"] == "decide"]
    assert decide and all(c["before_next"] for c in decide)
    assert view["cards"][: len(decide)] == decide and _states(view)["decide"] == "now"
    assert sum(len(c["proposals"]) for c in decide) == 5  # a name, a tag, three items
    for card in decide:
        app.decide([p for p in card["proposals"] if p["value"]])

    # 3. What it could not read is asked of the person, on the drawing, before it is applied again.
    view = app.look()
    first = [c for c in view["cards"] if c["before_next"]]
    assert [c["kind"] for c in first] == ["name_space", "tag_opening"]
    assert first[0]["target"] == "S7" and first[1]["target"] == "O12"
    assert view["pages"][did] and first[0]["boxes"]
    app.edit(first[0], action="name_space", name="STORE")
    app.edit(first[1], action="tag_opening", tag="W1")
    view = app.look()
    assert not any(c["before_next"] for c in view["cards"])
    assert view["next"]["apply"][0]["again"] and view["next"]["prepare"] is None
    assert view["next"]["check"]["questions"] >= 1
    model = app.apply(view["next"]["apply"][0])
    names = {r["name"] for r in model["rooms"]}
    assert {"TOILET", "STORE"} <= names and None not in names

    # 4. What is left: finishes first, and what depends on them waits for them.
    view = app.look()
    assert view["next"]["apply"] == [] and not view["next"]["hold"]  # only the AI's check
    kinds = [c["kind"] for c in view["cards"]]
    assert "finishes" in kinds and "name_space" not in kinds
    model = app.model()
    for room in model["rooms"]:
        room["finishes"] = {"flooring": "tile", "wall_plaster": "plaster12"}
    app.model(rooms=model["rooms"])

    # 5. The heights the takeoff's own lines ask for: one card for the floor.
    (card,) = [c for c in app.cards("values")]
    assert card["title"] == "Heights of GF"
    assert {(a["collection"], a["id"], a["field"]) for a in card["asks"]} == {
        ("levels", "GF", "brick_height_mm"),
        ("levels", "GF", "plaster_height_mm"),
    }
    assert {tuple(a["usual"]) for a in card["asks"]} == {(1500, 12000), (1800, 12000)}
    level = {**app.model()["levels"][0], "brick_height_mm": 2700, "plaster_height_mm": 3000}
    app.model(levels=[level])
    view = app.look()
    assert "values" not in [c["kind"] for c in view["cards"]]

    # 6. Last, for a person: what was accepted is checked, then the rules, then the lines.
    last = [c for c in view["cards"] if c["group"] == "confirm"]
    assert [c["kind"] for c in last] == ["notes", "findings", "findings"]
    assert [c["findings"][0]["code"] for c in last[1:]] == ["RULESET_UNCONFIRMED", "NOT_VERIFIED"]
    assert not any(c["aside"] for c in last)
    noted = {n["id"] for n in last[0]["notes"]}
    assert {"1", "2", "3"} <= noted and len(noted) == 5  # three items, the TOILET and its door
    assert any(w.startswith("After the values to check: Item") for w in view["waiting"])
    model = app.model()
    for key in ("rooms", "openings", "boq_items"):
        for e in model[key]:
            e.pop("review_note", None)
    app.model(**{k: model[k] for k in ("rooms", "openings", "boq_items")})
    assert "notes" not in [c["kind"] for c in app.cards()]
    # Nothing of this verified a line or confirmed the rules.
    ready = app.look()["ready"]
    assert ready["counts"].get("VERIFIED", 0) == 0 and ready["ruleset"]["status"] != "CONFIRMED"


def test_without_the_ai_the_drawings_are_applied_and_the_person_is_asked(make, plan, monkeypatch):
    app = make()
    app.allow(False)
    app.upload(plan)
    app.items()
    view = app.look()
    assert view["next"]["prepare"] is None and view["ai"]["consent"] is None
    app.apply(view["next"]["apply"][0])
    kinds = [c["kind"] for c in app.cards()]
    assert kinds.count("name_space") == 2 and kinds.count("tag_opening") == 2
    assert app.look()["next"] is None and app.fake.questions == []


def test_client_data_on_a_free_key_is_never_offered_to_the_ai(make, plan):
    app = make()
    app.upload(plan)
    r = app.client.put(app.url("/ai/client-data"), json={"client_data": True})
    assert r.status_code == 200
    view = app.look()
    assert view["ai"]["blocked"] and view["next"]["prepare"] is None


def test_the_ai_is_asked_again_only_when_there_is_something_new(make, plan):
    app = make(plan=GOOD, boq_mapping=MAPPED)

    def asks():
        return ((app.look()["next"] or {}).get("prepare") or {}).get("questions")

    app.upload(plan)
    app.items()
    app.apply(app.look()["next"]["apply"][0])
    view = app.prepare()
    app.decide([p for p in view["run"]["proposals"] if p["value"]], accept=False)
    assert not asks()  # rejected is an answer: not asked again
    # Accepted names change the drawing, not what there is to ask.
    app.decide([p for p in view["run"]["proposals"] if p["kind"] == "space_name"])
    assert app.look()["next"]["apply"] and not asks()
    model = app.model()
    new = {"code": "4", "description": "Wood work", "unit": "Cum", "calculator": "not_measured"}
    app.model(boq_items=[*model["boq_items"], new])
    assert asks()


def test_while_the_ai_reads_nothing_is_asked_and_while_it_waits_the_rest_goes_on(make, plan):
    seen = {}

    def reading(question):
        seen.update(app.look())
        return GOOD

    late = DailyLimit("used up", datetime.now(UTC) + timedelta(hours=5))
    app = make(boq_mapping=[late], plan=reading)
    app.upload(plan)
    app.apply(app.look()["next"]["apply"][0])
    app.prepare()
    assert seen["ai"]["busy"] == "prepare" and seen["next"] is None
    assert next(s["text"] for s in seen["stages"] if s["id"] == "read") == "reading"
    assert not [c for c in seen["cards"] if c["group"] == "decide"]
    # The BOQ arrives, and the day's limit is reached: what was proposed before can be decided.
    app.items()
    app.fake.answers["plan"] = GOOD
    app.prepare()
    view = app.look()
    assert view["ai"]["run"]["status"] == "waiting" and view["ai"]["run"]["resume_at"]
    assert "proposals" not in view["ai"]["run"]
    assert view["next"] is None  # one run at a time


def test_a_second_drawing_of_a_floor_is_for_a_person_to_place(make, tmp_path, plan, monkeypatch):
    app = make()
    app.allow(False)
    app.upload(plan)
    other = tmp_path / "gf-again.pdf"
    other.write_bytes(plan.read_bytes())
    second = app.upload(other)
    view = app.look()
    assert [a["title"] for a in view["next"]["apply"]] == ["gf.pdf, page 1"]
    (card,) = [c for c in view["cards"] if c["kind"] == "apply"]
    assert card["title"] == "Which floor is gf-again.pdf, page 1?" and card["drawing"] == second
    assert card["items"] == ["GF"]
    app.apply(view["next"]["apply"][0])
    view = app.look()  # applying it would take the place of the first one's rooms: asked
    assert view["next"] is None
    assert [c["drawing"] for c in view["cards"] if c["kind"] == "apply"] == [second]


def test_floors_are_added_from_the_lowest(make, plan, monkeypatch):
    app = make()
    app.allow(False)
    ids = [app.upload(plan) for _ in range(3)]
    for did, level in zip(ids, ("SF", "GF", "FF"), strict=True):
        app.store.update_drawing(app.pid, did, suggested_level=level)
    assert [a["level"] for a in app.look()["next"]["apply"]] == ["GF", "FF", "SF"]


def test_a_scan_is_to_be_traced_and_looked_at_for_prices(make, plan, tmp_path):
    app = make()
    did = app.upload(scanned(plan, tmp_path / "scan.pdf"))
    cards = app.cards()
    goto = [c for c in cards if c["drawing"] == did and c["kind"] == "goto"]
    assert len(goto) == 1 and goto[0]["title"].startswith(("Set the scale of", "Trace the rooms"))


def test_outside_faces_and_finish_items_ask_for_the_word_that_joins_them(make):
    app = make()
    face = {"id": "X1", "level": "GF", "description": "Front", "length_mm": 8000}
    items = [
        {"code": "7", "description": "External plaster", "unit": "Sqm",
         "calculator": "external_plaster"},
    ]  # fmt: skip
    app.model(levels=[{"id": "GF", "name": "Ground"}], external_faces=[face], boq_items=items)
    cards = app.cards("values")
    assert _titles(cards) == ["Finish key of 1 BOQ item(s)"]
    (ask,) = cards[0]["asks"]
    assert (ask["collection"], ask["id"], ask["field"]) == ("boq_items", "7", "finish")
    assert ask["kind"] == "word" and ask["suggested"] == "external_plaster"
    app.model(boq_items=[{**items[0], "finish": "ext"}])
    (ask,) = app.cards("values")[0]["asks"]
    assert (ask["id"], ask["field"], ask["options"]) == ("X1", "finish", ["ext"])
    app.model(external_faces=[{**face, "finish": "ext"}])
    # 8 m of wall with no height: asked of the floor, once.
    (ask,) = app.cards("values")[0]["asks"]
    assert (ask["collection"], ask["id"], ask["field"]) == ("levels", "GF", "external_height_mm")
    app.model(levels=[{"id": "GF", "name": "Ground", "external_height_mm": 3150}])
    # 8.000 x 3.150 = 25.200 sqm, by the engine.
    item = app.client.post(app.url("/takeoff")).json()["items"][0]
    assert item["total"] == "25.200" and not app.cards("values")


def _messages():
    """Every text a calculator can write that says a size is unknown, as it would read with X1 for
    what it names."""
    for path in sorted(Path(buildmetric.takeoff.__file__).parent.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.JoinedStr):
                text = "".join(
                    p.value if isinstance(p, ast.Constant) else "X1" for p in node.values
                )
                if "nknown: set " in text or "_mm not given for" in text:
                    yield path.stem, text


#: What names no entry of the model by its id, or more than a size: said by its finding, with the
#: way to its row.
_NOT_ASKED = (
    "Lintel X1 unknown",
    "Lintel depth or bearing",
    "Wall thickness unknown: set a host wall",
    "PCC bed of footing type",
    "Landing thickness",
    "Prop height",
    "Length of X1 unknown",
    "Step size unknown",
    "Finish height unknown: set X1.",  # its two endings: tests of the rooms below
)


def test_every_size_a_calculator_misses_is_asked_for():
    found = list(_messages())
    assert len(found) >= 10
    for where, text in found:
        if not text.startswith(_NOT_ASKED):
            assert module._WANTED.search(text), (where, text)
    say = "Finish height unknown: set plaster_height_mm on room R 1x2 or level GF."
    at = module._WANTED.search(say).end()
    assert module._id_at(say, at, {"R", "R 1x2", "R 1x20"}) == "R 1x2"  # the id, whole
    assert module._id_at(say, at, {"R1", "R 1"}) is None  # not in the model: not guessed at


def test_heights_of_rooms_whose_ids_begin_alike(make):
    app = make()
    rooms = [
        {"id": eid, "level": "GF", "name": name, "length_mm": 3000, "breadth_mm": 2000,
         "finishes": {"skirting": "kota", "dado": "tile"}}
        for eid, name in (("R 1", "WC"), ("R 1x2", "BATH"))
    ]  # fmt: skip
    items = [
        {"code": "1", "description": "Skirting", "unit": "Sqm", "calculator": "skirting",
         "finish": "kota"},
        {"code": "2", "description": "Dado", "unit": "Sqm", "calculator": "dado",
         "finish": "tile"},
    ]  # fmt: skip
    app.model(levels=[{"id": "GF", "name": "Ground"}], rooms=rooms, boq_items=items)
    cards = app.cards("values")
    assert _titles(cards) == ["Skirting height of 2 room(s)", "Dado height of 2 room(s)"]
    assert [a["id"] for a in cards[0]["asks"]] == ["R 1", "R 1x2"]
    # Only what has a card of its own is left out of the findings.
    assert "LINES_MISSING_INFO" not in [f["code"] for c in app.cards() for f in c["findings"]]


def test_it_works_with_the_ai_helper_off(tmp_path, monkeypatch):
    monkeypatch.setenv("BUILDMETRIC_AI", "off")
    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "Synthetic"}).json()["id"]
    view = client.get(f"/api/projects/{pid}/assistant").json()
    assert view["ai"]["enabled"] is False and view["cards"]
