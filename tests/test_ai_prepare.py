"""Preparing a project with AI, through the app, with a fake model: what is asked and sent, how far
each answer is checked, what accepting does, and how a run waits, stops and goes on."""

import re
from datetime import UTC, datetime, timedelta

import pymupdf
import pytest
from fastapi.testclient import TestClient

from buildmetric.ai.client import AIBusy, AIError, AIRefused, DailyLimit
from buildmetric.app import backup, jobs
from buildmetric.app.api import create_app
from buildmetric.app.objects import MemoryObjects
from buildmetric.app.store import Store
from tests.ai_fakes import FakeClient, page_of, plan_answer, synthetic_plan, write_on
from tests.drawing_builder import scanned

#: The plan's answers: Z1 is the empty room (S5), Z2 the PANTRY (S7); Q1 the 750 mm door (O7),
#: Q2 the 1500 mm window (O12). See ai_fakes.synthetic_plan.
GOOD = plan_answer(
    [("Z1", "TOILET"), ("Z2", "PANTRY")], [("Q1", "door", "D3"), ("Q2", "window", "W1")]
)


class App:
    """A project of the app with AI allowed, and the fake it asks."""

    def __init__(self, tmp_path, **answers):
        self.client = TestClient(create_app(tmp_path / "data"))
        self.fake = FakeClient(**answers)
        self.client.app.state.ai_model = self.fake
        self.runs = self.client.app.state.ai_runs
        self.store = self.client.app.state.store
        self.pid = self.client.post("/api/projects", json={"name": "Synthetic"}).json()["id"]
        self.allow()

    def url(self, path=""):
        return f"/api/projects/{self.pid}{path}"

    def allow(self, allowed=True):
        r = self.client.put(self.url("/ai/consent"), json={"allowed": allowed})
        assert r.status_code == 200
        return r.json()

    def upload(self, path, **data):
        with path.open("rb") as file:
            r = self.client.post(
                self.url("/drawings"), files={"file": (path.name, file)}, data=data
            )
        assert r.status_code == 201, r.text
        return r.json()["entry"]["id"]

    def model(self, **changes):
        model = self.client.get(self.url()).json()["model"]
        if changes:
            model.update(changes)
            assert self.client.put(self.url("/model"), json=model).status_code == 200
        return model

    def prepare(self):
        r = self.client.post(self.url("/ai/prepare"))
        assert r.status_code == 200, r.text
        assert self.runs.wait(self.pid)
        return self.view()

    def view(self):
        return self.client.get(self.url("/ai")).json()

    def decide(self, proposals, accept=True):
        r = self.client.post(
            self.url("/ai/decide"), json={"keys": [p["key"] for p in proposals], "accept": accept}
        )
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
def make(tmp_path):
    return lambda **answers: App(tmp_path, **answers)


def _by_text(view):
    return {p["text"]: p for p in view["run"]["proposals"]}


def _of(view, kind):
    return [p for p in view["run"]["proposals"] if p["kind"] == kind]


def _step(view, kind):
    return next(s for s in view["run"]["steps"] if s["kind"] == kind)


# -- consent ----------------------------------------------------------------------------------


def test_ai_is_off_for_a_project_until_allowed(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    fake = client.app.state.ai_model = FakeClient()
    pid = client.post("/api/projects", json={"name": "Synthetic"}).json()["id"]
    assert client.get(f"/api/projects/{pid}/ai").json()["consent"] is None
    for path in ("/ai/prepare", "/ai/resume", "/ai/boq", "/ai/finishes"):
        r = client.post(f"/api/projects/{pid}{path}")
        assert r.status_code == 403 and "not allowed for this project" in r.json()["detail"], path
    allowed = client.put(f"/api/projects/{pid}/ai/consent", json={"allowed": True}).json()
    assert allowed["consent"]["at"]
    # Another project stays off.
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    assert client.get(f"/api/projects/{other}/ai").json()["consent"] is None
    client.put(f"/api/projects/{pid}/ai/consent", json={"allowed": False})
    assert client.post(f"/api/projects/{pid}/ai/finishes").status_code == 403
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert "AI allowed for this project" in actions and "AI no longer allowed" in actions
    assert fake.questions == []


def test_the_plan_says_what_would_be_sent_and_sends_nothing(make, tmp_path, monkeypatch):
    app = make()
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    plan = app.client.get(app.url("/ai/plan")).json()
    (step,) = plan["steps"]
    assert plan["questions"] == step["questions"] == 1
    assert "2 space(s) without a name, 2 opening(s) without a tag" in step["sends"]
    assert app.fake.questions == []


def test_a_project_with_nothing_to_read(make):
    app = make()
    r = app.client.post(app.url("/ai/prepare"))
    assert r.status_code == 409 and "upload drawings or a BOQ" in r.json()["detail"]


# -- a plan -----------------------------------------------------------------------------------


def test_names_and_tags_are_checked_against_the_drawing(make, tmp_path, monkeypatch):
    app = make(plan=GOOD)
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    view = app.prepare()
    assert (view["run"]["status"], view["live"]) == ("done", False)
    found = _by_text(view)
    # The word stands in the PDF's own text inside that space.
    assert found["S7 is PANTRY"]["verdict"] == "checked"
    # Nothing is printed in the empty room: only the AI says so.
    assert found["S5 is TOILET"]["verdict"] == "read_once"
    # D3 is 750 mm wide in the schedule and the gap is 750 mm; but no D3 is printed beside it.
    assert found["O7 is D3"]["verdict"] == "read_once"
    assert found["O12 is W1"]["verdict"] == "read_once"
    (question,) = app.fake.questions
    assert [type(p).__name__ for p in question.parts] == ["str", "Picture", "Picture"]
    assert "Z1, Z2, Q1, Q2" in question.parts[0]
    assert view["requests_last_day"] == 1


def test_wrong_readings_are_conflicts_and_come_first(make, tmp_path, monkeypatch):
    wrong = plan_answer(
        [("Z1", "PANTRY"), ("Z2", "PANTRY")], [("Q1", "door", "D1"), ("Q2", "window", "W2")]
    )
    app = make(plan=wrong)
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    view = app.prepare()
    found = _by_text(view)
    assert found["S5 is PANTRY"]["verdict"] == "conflict"  # that word is printed in S7
    assert found["O7 is D1"]["verdict"] == "conflict"  # D1 is 1000 mm, the gap 750 mm
    assert found["O12 is W2"]["verdict"] == "conflict"  # W2 is 1200 mm, the gap 1500 mm
    verdicts = [p["verdict"] for p in view["run"]["proposals"]]
    assert verdicts == sorted(verdicts, key=["conflict", "read_once", "checked"].index)


def test_not_a_room_and_kinds_are_advice_only(make, tmp_path, monkeypatch):
    app = make(
        plan=plan_answer(
            [("Z1", None, False), ("Z2", "PANTRY", False)],
            [("Q1", "not_an_opening", None), ("Q2", "window", None)],
        )
    )
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    view = app.prepare()
    advice = _of(view, "advice")
    assert [p["value"] for p in advice] == [None] * len(advice)
    texts = " ".join(p["text"] for p in advice)
    assert "S5, S7 may not be rooms" in texts
    assert "May not be an opening: O7" in texts
    assert "Looks like a window, with no tag printed beside it: O12" in texts
    done = app.decide(advice[:1])["done"]
    assert done["accepted"] == [] and "nothing to accept" in done["refused"][0]["why"]


def test_what_the_ai_leaves_out_is_listed_as_unread(make, tmp_path, monkeypatch):
    app = make(plan=plan_answer([("Z1", None), ("Z9", "INVENTED")], [("Q1", "door", "D3")]))
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    view = app.prepare()
    unread = " ".join(_step(view, "plan")["unread"])
    assert "S5: the AI found no name" in unread
    assert "S7: the AI gave no answer" in unread and "O12: the AI gave no answer" in unread
    assert "INVENTED" not in str(view["run"]["proposals"])


def test_accepted_names_reach_the_model_to_be_checked(make, tmp_path, monkeypatch):
    app = make(plan=GOOD)
    did = app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    view = app.prepare()
    before = app.model()
    result = app.decide([p for p in view["run"]["proposals"] if p["value"]])
    assert len(result["done"]["accepted"]) == 4 and result["done"]["drawings"] == [did]
    assert app.model() == before  # the model changes when the drawing is applied
    assert {p["decision"] for p in result["run"]["proposals"]} == {"accepted"}

    app.model(levels=[{"id": "GF", "name": "Ground Floor", "plaster_height_mm": 3000}])
    applied = app.client.post(
        app.url(f"/drawings/{did}/apply"), json={"level": "GF", "replace": False}
    )
    assert applied.status_code == 200, applied.text
    model = applied.json()["model"]
    rooms = {r["name"]: r for r in model["rooms"]}
    assert rooms["TOILET"]["review_note"].startswith("Read from the drawing by AI")
    assert "review_note" not in rooms["OFFICE"] or rooms["OFFICE"]["review_note"] is None
    by_type = {o["type"]: o for o in model["openings"] if o.get("review_note")}
    assert set(by_type) <= {"D3", "W1"} and "D3" in by_type

    # Every quantity measured from them waits for a person.
    model["boq_items"] = [
        {
            "code": "1",
            "description": "Tile flooring",
            "unit": "Sqm",
            "calculator": "flooring",
            "finish": "tile",
        }
    ]
    for room in model["rooms"]:
        room["finishes"] = {"flooring": "tile"}
    app.model(**model)
    result = app.client.post(app.url("/takeoff"))
    assert result.status_code == 200, result.text
    lines = {line["description"]: line for item in result.json()["items"] for line in item["lines"]}
    toilet = next(v for k, v in lines.items() if k.startswith("TOILET"))
    office = next(v for k, v in lines.items() if k.startswith("OFFICE"))
    assert (toilet["status"], office["status"]) == ("NEEDS_REVIEW", "CALCULATED")


def test_a_place_changed_since_is_refused(make, tmp_path, monkeypatch):
    app = make(plan=GOOD)
    did = app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    toilet = _by_text(app.prepare())["S5 is TOILET"]
    edit = {"action": "name_space", "at": [toilet["value"]["at"]], "name": "BATH"}
    assert app.client.post(app.url(f"/drawings/{did}/edits"), json=edit).status_code == 200
    done = app.decide([toilet])["done"]
    assert done["accepted"] == [] and "named BATH now" in done["refused"][0]["why"]
    # A new revision makes every proposal about the old one stale.
    with (tmp_path / "gf.pdf").open("rb") as file:
        r = app.client.post(app.url(f"/drawings/{did}/revision"), files={"file": ("r1.pdf", file)})
    assert r.status_code < 300, r.text
    view = app.view()
    assert {p["stale"] for p in view["run"]["proposals"]} == {
        "the drawing has a new revision since"
    }


def test_rejected_stays_rejected_in_a_later_run(make, tmp_path, monkeypatch):
    app = make(plan=GOOD)
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    first = _by_text(app.prepare())["S5 is TOILET"]
    app.decide([first], accept=False)
    again = _by_text(app.prepare())["S5 is TOILET"]
    assert (again["key"], again["decision"]) == (first["key"], "rejected")
    assert app.fake.asked("plan") == 1  # the same question is never sent twice
    assert (
        app.client.post(app.url("/ai/decide"), json={"keys": ["nope"], "accept": True}).status_code
        == 404
    )


def test_a_plan_without_a_scale_is_listed_not_left_out(make, tmp_path):
    path = tmp_path / "noscale.pdf"
    doc = pymupdf.open()
    sheet = doc.new_page(width=600, height=400)
    for i in range(40):
        sheet.draw_line((50, 50 + 5 * i), (300, 50 + 5 * i))
    doc.save(path)
    doc.close()
    app = make()
    app.upload(path)
    view = app.prepare()
    step = _step(view, "plan")
    assert (step["status"], step["questions"]) == ("nothing_to_ask", 0)
    assert "no scale yet" in step["message"]
    assert app.fake.questions == []


def test_another_page_without_text_is_not_sent(make, tmp_path, monkeypatch):
    """A scan could be a priced sheet: nothing on it can be checked."""
    path = synthetic_plan(tmp_path / "set.pdf", monkeypatch)
    scan = scanned(path, tmp_path / "scan.pdf")
    doc = pymupdf.open(path)
    doc.insert_pdf(pymupdf.open(scan))
    data = doc.tobytes()
    doc.close()
    path.write_bytes(data)
    app = make(plan=GOOD)
    app.upload(path)
    view = app.prepare()
    assert app.fake.asked("sheets") == 0
    assert "Page 2: not sent, it has no text of its own" in _step(view, "sheets")["unread"][0]


# -- a schedule -------------------------------------------------------------------------------

#: Sizes in metres in separate columns under headings the reader does not know.
TABLE = [
    (700, 100, "SCHEDULE OF DOORS", 9),
    (700, 120, "MARK", 7), (760, 120, "CLEAR", 7), (820, 120, "TALL", 7),
    (700, 140, "D1", 7), (760, 140, "1.00", 7), (820, 140, "2.10", 7),
    (700, 160, "D2", 7), (760, 160, "0.90", 7), (820, 160, "2.10", 7),
]  # fmt: skip


def _rows(*rows, unit="m"):
    keys = ("tag", "width", "height", "sill", "lintel")
    return {"unit": unit, "rows": [{**dict(zip(keys, r, strict=True)), "unsure": []} for r in rows]}


def test_a_schedule_the_reader_could_not_read(make, tmp_path):
    app = make(
        schedule=_rows(
            ("D1", 1.0, 2.1, None, None), ("D2", 0.9, 2.4, None, None), ("?", 1, 2, 0, 2)
        )
    )
    app.upload(page_of(tmp_path / "sched.pdf", TABLE))
    view = app.prepare()
    types = {p["value"]["tag"]: p for p in _of(view, "opening_type")}
    assert types["D1"]["value"] == {
        "tag": "D1",
        "kind": "door",
        "width_mm": 1000,  # 1.00 m
        "height_mm": 2100,  # 2.10 m
        "sill_mm": 0,
    }
    assert types["D1"]["verdict"] == "checked"  # 1.00 and 2.10 stand on D1's line
    assert types["D2"]["verdict"] == "conflict"  # 2.40 does not stand on D2's line
    assert "A row whose tag was read as '?'" in " ".join(_step(view, "schedule")["unread"])

    app.model(
        opening_types=[
            {"tag": "D2", "kind": "door", "width_mm": 900, "height_mm": 2100, "leaves": 2}
        ]
    )
    app.decide(list(types.values()))
    model = {t["tag"]: t for t in app.model()["opening_types"]}
    assert model["D1"]["provenance"] == model["D2"]["provenance"] == "AI_INFERRED"
    assert model["D1"]["review_note"].startswith("Schedule row read by AI")
    assert (model["D2"]["height_mm"], model["D2"]["leaves"]) == (2400, 2)


# -- the notes --------------------------------------------------------------------------------

NOTES = [
    (100, 100, "GENERAL NOTES", 9),
    (100, 115, "1. ALL DIMENSIONS ARE IN MM.", 7),
    (100, 127, "2. FLOOR TO FLOOR HEIGHT 3300 MM.", 7),
    (100, 139, "3. SKIRTING SHALL BE 100 MM HIGH EXCEPT IN TOILETS.", 7),
    (100, 151, "4. DADO IN TOILETS 2100 MM HIGH.", 7),
]


def _field(name, value, quote):
    return {"field": name, "value": value, "quote": quote, "unsure": False}


def test_heights_in_the_notes_are_quoted_and_set_only_where_empty(make, tmp_path):
    app = make(
        notes={
            "fields": [
                _field("storey_height_mm", 3300, "FLOOR TO FLOOR HEIGHT 3300 MM."),
                _field(
                    "skirting_height_mm", 100, "SKIRTING SHALL BE 100 MM HIGH EXCEPT IN TOILETS."
                ),
                _field("toilet_dado_height_mm", 1500, "DADO IN TOILETS 2100 MM HIGH."),
                _field("parapet_height_mm", None, None),
            ]
        }
    )
    app.upload(page_of(tmp_path / "notes.pdf", NOTES))
    app.model(
        levels=[
            {"id": "GF", "name": "Ground Floor", "storey_height_mm": 3000},
            {"id": "FF", "name": "First Floor"},
        ]
    )
    view = app.prepare()
    assert all(isinstance(part, str) for part in app.fake.questions[0].parts)  # no picture
    storey, skirting, dado = sorted(
        _of(view, "note"), key=lambda p: ["Flo", "Hei"].index(p["text"][:3])
    )
    if "skirting" not in skirting["text"]:
        skirting, dado = dado, skirting
    assert storey["verdict"] == "checked"
    assert skirting["value"] is None  # "EXCEPT": a person sets those
    assert dado["verdict"] == "conflict"  # the quote says 2100, not 1500
    app.decide([storey])
    ground, first = app.model()["levels"]
    assert (ground["storey_height_mm"], ground.get("review_note")) == (3000, None)
    assert first["storey_height_mm"] == 3300
    assert "general notes: check it" in first["review_note"]
    # The model has no toilet to set the dado on.
    done = app.decide([dado])["done"]
    assert "no toilet yet" in done["refused"][0]["why"]


def test_wall_plaster_height_in_notes_applies_to_empty_levels(make, tmp_path):
    notes = [*NOTES, (100, 163, "5. INTERNAL WALL PLASTER 3000 MM HIGH.", 7)]
    app = make(
        notes={
            "fields": [
                _field("wall_plaster_height_mm", 3000, "INTERNAL WALL PLASTER 3000 MM HIGH.")
            ]
        }
    )
    app.upload(page_of(tmp_path / "notes.pdf", notes))
    app.model(
        levels=[
            {"id": "GF", "name": "Ground Floor", "plaster_height_mm": 3200},
            {"id": "FF", "name": "First Floor"},
        ]
    )
    view = app.prepare()
    (plaster,) = _of(view, "note")
    assert plaster["verdict"] == "checked"
    assert plaster["value"] == {"where": "levels", "field": "plaster_height_mm", "mm": 3000}
    app.decide([plaster])
    ground, first = app.model()["levels"]
    assert (ground["plaster_height_mm"], ground.get("review_note")) == (3200, None)
    assert first["plaster_height_mm"] == 3000
    assert "plaster height 3000 mm in the general notes" in first["review_note"]


def test_text_steps_run_before_vision_tiles_when_vision_is_busy(make, tmp_path, monkeypatch):
    """Cheap text steps (notes, boq) run before vision tiles (plan, members) so useful
    proposals arrive immediately even if image vision hits a transient 503 busy pause."""
    app = make(
        notes={"fields": [_field("storey_height_mm", 3300, "FLOOR TO FLOOR HEIGHT 3300 MM.")]},
        boq_mapping=_boq({"code": "1", "calculator": "flooring", "finish": "tile"}),
        plan=lambda _q: AIBusy("busy"),
    )
    app.upload(page_of(tmp_path / "notes.pdf", NOTES))
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    app.model(boq_items=[{"code": "1", "unit": "Sqm", "description": "Tile flooring"}])
    plan = app.client.get(app.url("/ai/plan")).json()
    kinds = [s["kind"] for s in plan["steps"]]
    assert kinds.index("notes") < kinds.index("plan")
    assert kinds.index("boq") < kinds.index("plan")
    view = app.prepare()
    assert (view["run"]["status"], view["live"]) == ("waiting", True)
    assert _step(view, "notes")["status"] == "done"
    assert _step(view, "boq")["status"] == "done"
    assert _step(view, "plan")["status"] == "todo"
    assert {p["kind"] for p in view["run"]["proposals"]} == {"note", "boq_item"}
    app.client.post(app.url("/ai/stop"))


# -- the BOQ ----------------------------------------------------------------------------------


def _boq(*items):
    return {"items": [{"finish": None, "confidence": 0.9, "reason": "r", **item} for item in items]}


def test_boq_items_without_a_calculator(make):
    app = make(
        boq_mapping=_boq(
            {"code": "1", "calculator": "flooring", "finish": "tile"},
            {"code": "2", "calculator": "wall_plaster", "finish": "cp12"},
            {"code": "3", "calculator": "none"},
        )
    )
    items = [
        {"code": "1", "unit": "Sqm", "description": "Tile flooring @ Rs. 1,250/- per sqm"},
        {"code": "2", "unit": "Cum", "description": "Brick work in superstructure 230 mm"},
        {"code": "3", "unit": "Nos", "description": "Wash basin"},
        {"code": "4", "unit": "Sqm", "description": "Skirting", "calculator": "skirting"},
        {"code": "5", "unit": "Sqm", "description": "Sundry work"},
    ]
    app.model(boq_items=items)
    view = app.prepare()
    sent = app.fake.sent("boq_mapping")
    assert "1,250" not in sent and "(price)" in sent  # never a rate
    assert "Skirting" not in sent.split("Items")[-1]  # measured already
    found = {p["value"]["code"]: p for p in _of(view, "boq_item")}
    assert found["1"]["verdict"] == "checked"
    assert found["2"]["verdict"] == "conflict"  # its words name brickwork
    assert "item(s) 3" in _of(view, "advice")[-1]["text"]
    assert _step(view, "boq")["unread"] == ["Item 5: the AI gave no answer."]
    app.decide([found["1"]])
    item = app.model()["boq_items"][0]
    assert (item["calculator"], item["finish"]) == ("flooring", "tile")
    assert item["review_note"].startswith("Calculator chosen by AI")


def test_what_else_a_boq_items_words_say_is_filled_in_by_code(make):
    app = make(
        boq_mapping=_boq(
            {"code": "1", "calculator": "beam_formwork"},
            {"code": "2", "calculator": "reinforcement"},
            {"code": "3", "calculator": "column_concrete"},
        )
    )
    shuttering = "Centering and shuttering for lintels, beams, plinth beams and girders"
    items = [
        {"code": "1", "unit": "Sqm", "description": shuttering + ". All work up to plinth level"},
        {"code": "2", "unit": "MT", "description": "TMT bars Fe 500D of 8 mm and 12 mm dia"},
        {"code": "3", "unit": "Cum", "description": "RCC in columns, above plinth level"},
    ]
    levels = [{"id": "FDN", "name": "Foundation"}, {"id": "GF", "name": "Ground floor"}]
    app.model(levels=levels, boq_items=items)
    view = app.prepare()
    assert app.fake.asked("boq_mapping") == 1  # the words cost no request of their own
    found = {p["value"]["code"]: p for p in _of(view, "boq_item")}
    one = found["1"]
    assert one["verdict"] == "checked"
    assert one["value"]["also"] == [{"calculator": "lintel_formwork"}]
    assert one["value"]["levels"] == ["FDN"]
    assert "Read from its words by code: also lintel_formwork; levels FDN." in one["reasons"]
    assert found["2"]["value"]["diameters"] == [8, 12]
    assert found["3"]["value"]["levels"] == ["GF"]
    app.decide(list(found.values()))
    by_code = {i["code"]: i for i in app.model()["boq_items"]}
    assert by_code["1"]["also"] == [{"calculator": "lintel_formwork"}]
    assert by_code["1"]["levels"] == ["FDN"]
    assert by_code["1"]["review_note"].endswith("also, levels read from its words: check them")
    assert by_code["2"]["diameters"] == [8, 12]
    assert by_code["3"]["levels"] == ["GF"]


def test_levels_from_words_need_levels_that_say_which(make):
    app = make(boq_mapping=_boq({"code": "1", "calculator": "column_concrete"}))
    app.model(
        levels=[{"id": "GF", "name": "Ground floor"}, {"id": "FF", "name": "First floor"}],
        boq_items=[{"code": "1", "unit": "Cum", "description": "RCC in columns up to plinth"}],
    )
    (one,) = _of(app.prepare(), "boq_item")
    assert "levels" not in one["value"]
    assert any("no level's name tells which" in r for r in one["reasons"])


HALF = {"code": "2", "unit": "Sqm", "description": "Half brick masonry in superstructure"}
WHOLE = {"code": "1", "unit": "Cum", "description": "Brick work in superstructure in CM 1:6"}


def _bricks(app, *thicknesses, items=(WHOLE, HALF)):
    """A project with a wall of each thickness, prepared; its brickwork proposals by code."""
    walls = [
        {"id": f"W{n}", "level": "GF", "length_mm": 4000, "thickness_mm": t, "material": "brick",
         "description": f"Wall {n}"}
        for n, t in enumerate(thicknesses, 1)
    ]  # fmt: skip
    levels = [{"id": "GF", "name": "Ground floor", "brick_height_mm": 3000}]
    app.model(levels=levels, walls=walls, boq_items=list(items))
    return {p["value"]["code"]: p for p in _of(app.prepare(), "boq_item")}


BRICKS = _boq({"code": "1", "calculator": "brickwork"}, {"code": "2", "calculator": "brickwork"})


def test_half_brick_measures_the_half_brick_walls_and_the_other_item_the_rest(make):
    app = make(boq_mapping=BRICKS)
    found = _bricks(app, 230, 115, 230)
    # No thickness is printed in either: taken from the project's own walls, by code.
    assert found["2"]["value"]["thickness_mm"] == [115]
    assert found["1"]["value"]["thickness_mm"] == [230]
    assert found["2"]["text"] == "Item 2: brickwork (half brick, walls of 115 mm)"
    app.decide(list(found.values()))
    items = {i["code"]: i for i in app.model()["boq_items"]}
    assert items["2"]["review_note"].endswith("thickness_mm read from its words: check them")
    result = app.client.post(app.url("/takeoff")).json()
    # Each wall once: 2 x 4.0 x 0.230 x 3.0 = 5.520 cum, and 1 x 4.0 x 3.0 = 12.000 sqm.
    assert [i["total"] for i in result["items"]] == ["5.520", "12.000"]
    assert not [i for i in result["issues"] if i["code"].startswith("WALL_")]


def test_half_brick_without_one_such_wall_is_left_to_a_person(make):
    two = _bricks(make(boq_mapping=BRICKS), 230, 115, 100)
    assert two["2"]["value"]["thickness_mm"] is None
    assert any(
        r == "Its words say half brick, and the walls here are 100, 115, 230 mm: choose its "
        "thickness."
        for r in two["2"]["reasons"]
    )
    assert two["1"]["value"]["thickness_mm"] == [230]
    none = _bricks(make(boq_mapping=BRICKS))
    assert none["2"]["value"]["thickness_mm"] is None and "no wall is known yet" in str(none["2"])
    thin = _bricks(make(boq_mapping=BRICKS), 115)
    assert thin["1"]["value"]["thickness_mm"] is None
    assert "Item 2 measures the half brick walls" in str(thin["1"]["reasons"])


def test_a_printed_thickness_the_ai_left_out_is_read_by_code(make):
    printed = {**WHOLE, "description": "Brick work in superstructure, 230 mm thick"}
    found = _bricks(make(boq_mapping=BRICKS), 230, 115, items=[printed, HALF])
    assert found["1"]["value"]["thickness_mm"] == [230]
    # Items not mapped yet may say so in any way the BOQ import does.
    half = {**HALF, "calculator": "not_measured"}
    found = _bricks(make(boq_mapping=BRICKS), 230, 115, items=[WHOLE, half])
    assert found["1"]["value"]["thickness_mm"] == [230]


def test_a_thickness_the_ai_read_is_kept_and_a_lone_item_measures_every_wall(make):
    said = _boq({"code": "2", "calculator": "brickwork", "thickness_mm": [100]})
    assert _bricks(make(boq_mapping=said), 230, 115)["2"]["value"]["thickness_mm"] == [100]
    lone = _bricks(make(boq_mapping=BRICKS), 230, 115, items=[WHOLE])
    assert lone["1"]["value"]["thickness_mm"] is None  # no half brick item: every wall is its own


# -- the other pages of a file ------------------------------------------------------------------


def test_other_pages_are_offered_and_priced_pages_never_sent(make, tmp_path, monkeypatch):
    def sheets(question):
        ids = [p for p in question.parts if isinstance(p, str) and p.startswith("Sheet ")]
        assert ids == ["Sheet P2:", "Sheet P4:"]
        base = {"drawing_no": None, "level": "Ground", "unsure": False}
        return {
            "sheets": [
                {"id": "P2", "kind": "floor_plan", "title": "GROUND FLOOR PLAN", **base},
                {"id": "P4", "kind": "section", "title": None, **base},
            ]
        }

    app = make(sheets=sheets, plan=GOOD)
    path = synthetic_plan(tmp_path / "set.pdf", monkeypatch, pages=4)
    write_on(path, [(60, 60, "S.NO  DESCRIPTION  QTY  RATE  AMOUNT", 8)], page=2)
    app.upload(path)
    view = app.prepare()
    (sheet,) = _of(view, "sheet")
    assert sheet["value"] == {"page": 1, "kind": "architectural"}
    assert "Page 3: not sent, it shows rates, prices or amounts." in _step(view, "sheets")["unread"]
    added = app.decide([sheet])["done"]["added"]
    entries = {d["id"]: d for d in app.client.get(app.url()).json()["meta"]["drawings"]}
    assert entries[added[0]]["page"] == 1 and len(entries) == 2
    # The page joined the project: the next run reads it, and does not offer it again.
    plan = app.client.get(app.url("/ai/plan")).json()
    assert sum(1 for s in plan["steps"] if s["kind"] == "plan") == 2


def test_a_priced_page_is_never_sent(make, tmp_path, monkeypatch):
    app = make()
    texts = [(60, 60, "ITEM  QTY  RATE  AMOUNT", 8)]
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch, texts=texts))
    view = app.prepare()
    assert app.fake.questions == []
    assert "priced sheets never go to the AI" in _step(view, "plan")["message"]


# -- waiting, stopping, going on ------------------------------------------------------------------


def test_the_daily_limit_waits_and_goes_on_by_itself(make, tmp_path, monkeypatch):
    app = make(
        plan=[DailyLimit("used up", datetime.now(UTC) + timedelta(hours=1)), GOOD],
        boq_mapping=_boq({"code": "1", "calculator": "flooring", "finish": "tile"}),
    )
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    app.model(boq_items=[{"code": "1", "unit": "Sqm", "description": "Tile flooring"}])
    view = app.prepare()
    assert (view["run"]["status"], view["live"]) == ("waiting", True)
    assert view["run"]["resume_at"] and view["run"]["message"] == "used up."
    assert app.client.post(app.url("/ai/prepare")).status_code == 409  # one run at a time
    # Its time comes.
    later = datetime.now(UTC) + timedelta(hours=2)
    monkeypatch.setattr(app.runs, "_now", lambda: later)
    with app.runs._changed:
        app.runs._changed.notify_all()
        app.runs._changed.wait_for(lambda: app.pid not in app.runs._jobs, timeout=30)
    view = app.view()
    assert view["run"]["status"] == "done"
    assert len(_of(view, "space_name")) == 2 and len(_of(view, "boq_item")) == 1


def test_a_busy_service_ends_the_run_after_six_waits(make, tmp_path, monkeypatch):
    app = make(plan=lambda question: AIBusy("busy"))
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    monkeypatch.setattr(jobs, "BUSY_WAIT", timedelta(0))
    app.client.post(app.url("/ai/prepare"))
    with app.runs._changed:
        assert app.runs._changed.wait_for(lambda: app.pid not in app.runs._jobs, timeout=30)
    view = app.view()
    assert view["run"]["status"] == "stopped" and "resume it later" in view["run"]["message"]
    assert app.fake.asked("plan") == 6
    assert _step(view, "plan")["status"] == "todo"
    app.fake.answers["plan"] = GOOD
    assert app.client.post(app.url("/ai/resume")).status_code == 200
    assert app.runs.wait(app.pid)
    assert app.view()["run"]["status"] == "done"


def test_a_failed_step_shows_and_the_others_go_on(make, tmp_path, monkeypatch):
    app = make(
        plan=AIError("the model's answer was not valid JSON"),
        boq_mapping=_boq({"code": "1", "calculator": "flooring", "finish": "tile"}),
    )
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    app.model(boq_items=[{"code": "1", "unit": "Sqm", "description": "Tile flooring"}])
    view = app.prepare()
    assert _step(view, "plan")["status"] == "failed"
    assert "not valid JSON" in _step(view, "plan")["message"]
    assert _step(view, "boq")["status"] == "done"
    assert view["run"]["message"] == "1 step(s) failed: resume it."
    app.fake.answers["plan"] = GOOD
    app.client.post(app.url("/ai/resume"))
    assert app.runs.wait(app.pid)
    assert app.fake.asked("boq_mapping") == 1  # only what failed is done again


def test_a_refused_key_ends_the_run(make, tmp_path, monkeypatch):
    app = make(plan=AIRefused("the AI service refused the API key (check it in Settings)"))
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    view = app.prepare()
    assert view["run"]["status"] == "failed" and "refused the API key" in view["run"]["message"]


def test_withdrawing_consent_ends_a_waiting_run(make, tmp_path, monkeypatch):
    app = make(plan=DailyLimit("used up", datetime.now(UTC) + timedelta(hours=1)))
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    assert app.prepare()["run"]["status"] == "waiting"
    view = app.allow(False)
    assert (view["run"]["status"], view["live"]) == ("stopped", False)
    assert view["run"]["message"] == "AI is no longer allowed for this project."


def test_a_run_cut_off_by_closing_the_app_is_resumed_by_a_person(make, tmp_path, monkeypatch):
    app = make(plan=GOOD)
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    view = app.prepare()
    run = app.store.ai_run(app.pid)
    run.update(status="running", ended=None, proposals=[])
    run["steps"][0]["status"] = "running"
    app.store.save_ai_run(app.pid, run)  # as the last thing written before the app closed
    view = app.view()
    assert (view["run"]["status"], view["live"]) == ("running", False)
    app.client.post(app.url("/ai/resume"))
    assert app.runs.wait(app.pid)
    view = app.view()
    assert view["run"]["status"] == "done" and len(_of(view, "space_name")) == 2
    assert app.fake.asked("plan") == 1  # its answer had been kept


def test_the_run_never_changes_the_model_or_the_drawing(make, tmp_path, monkeypatch):
    app = make(plan=GOOD)
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    meta, model = app.store.meta(app.pid), app.store.model(app.pid)
    app.prepare()
    assert app.store.meta(app.pid) == meta and app.store.model(app.pid) == model


def test_what_is_kept_names_no_key_and_the_log_no_content(make, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key-0123456789")
    app = make(plan=GOOD)
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    app.prepare()
    (entry,) = app.store.ai_requests(app.pid, datetime.now(UTC))
    assert entry["task"] == "plan" and not re.search("TOILET|PANTRY", str(entry))
    assert "synthetic-key" not in str(app.store.ai_run(app.pid))


def test_a_backup_holds_the_ai_records(make, tmp_path, monkeypatch):
    app = make(plan=GOOD)
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch))
    app.decide([_by_text(app.prepare())["S5 is TOILET"]], accept=False)
    archive = tmp_path / "one.zip"
    backup.create_backup(app.store.docs, app.store.blobs, archive, project_ids=[app.pid])
    docs, blobs = MemoryObjects(), MemoryObjects()
    backup.restore_backup(archive, docs, blobs)
    restored = Store(docs=docs, blobs=blobs)
    assert restored.ai_run(app.pid) == app.store.ai_run(app.pid)
    assert restored.ai_decisions(app.pid) == app.store.ai_decisions(app.pid) != {}
    assert restored.ai_consent(app.pid) == app.store.ai_consent(app.pid)
    now = datetime.now(UTC)
    assert len(restored.ai_requests(app.pid, now)) == 1


def test_the_latest_run_is_the_one_started_last_within_the_same_tick():
    """Run ids sort as the runs were started, though the clock did not move between them; an id
    stamped to the second only (before microseconds) sorts before a later one of that second."""
    tick = datetime(2026, 12, 18, 10, 10, 10, tzinfo=UTC)
    runs = jobs.Runs(
        Store(docs=MemoryObjects(), blobs=MemoryObjects()), FakeClient, now=lambda: tick
    )
    first, second, third = (runs._stamp().strftime("%Y%m%dT%H%M%S%f") for _ in range(3))
    assert first == "20261218T101010000000"
    assert first < second < third == "20261218T101010000002"
    assert f"{first}-0000" > "20261218T101010-ffff"
