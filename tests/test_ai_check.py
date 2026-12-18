"""Phase 3 of the AI engine, the check before issue, through the app with a fake model: what is
asked and sent (quantities BuildMetric computed, never a rate or an amount), how code decides
each doubt's verdict or sets it aside, that a doubt changes nothing, that answers are not paid
for twice, and that a doubt no longer fitting the project is said so. Nothing reaches a network."""

import re

import pytest

from buildmetric.ai.client import DailyLimit
from buildmetric.ai.readers.common import LOOK, PRICED
from tests import drawing_builder
from tests.ai_fakes import page_of, synthetic_plan
from tests.drawing_builder import scanned
from tests.test_ai_prepare import NOTES, _field
from tests.test_ai_scans import SCALE, Scans, trace_room
from tests.test_app import _complete_floor


class Checking(Scans):
    def check(self):
        r = self.client.get(self.url("/check"))
        assert r.status_code == 200, r.text
        return r.json()

    def check_plan(self):
        r = self.client.get(self.url("/check/plan"))
        assert r.status_code == 200, r.text
        return r.json()

    def check_ai(self):
        r = self.client.post(self.url("/check/ai"))
        assert r.status_code == 200, r.text
        assert self.runs.wait(self.pid)
        return self.check()

    def good(self, tmp_path, monkeypatch=None, plan=None):
        """The synthetic floor plan (or ``plan``), applied to GF and completed."""
        self.did = self.upload(plan or drawing_builder.build_floor_plan(tmp_path / "gf.pdf"))
        r = self.client.post(self.url(f"/drawings/{self.did}/apply"), json={"level": "GF"})
        assert r.status_code == 200, r.text
        return self.model(**_complete_floor(r.json()["model"]))


@pytest.fixture
def make(tmp_path):
    return lambda **answers: Checking(tmp_path, **answers)


def ai(view):
    return [f for f in view["findings"] if f["source"] == "ai"]


def by_text(view):
    return {f["text"]: f for f in ai(view)}


def doubt(item, about, words, text, calculator=None):
    return {"item": item, "about": about, "words": words, "doubt": text, "calculator": calculator}


# -- consent, and what is asked ------------------------------------------------------------------


def test_the_ai_check_needs_the_projects_consent_and_a_click(make, tmp_path):
    app = make()
    app.good(tmp_path)
    app.allow(False)
    r = app.client.post(app.url("/check/ai"))
    assert r.status_code == 403 and "not allowed for this project" in r.json()["detail"]
    view = app.check()  # the checks by code run all the same
    assert view["ai"]["consent"] is None and ai(view) == []
    assert any("AI is not allowed for this project" in x for x in view["not_checked"])
    app.check_plan()
    assert app.fake.questions == []


def test_the_plan_says_what_would_be_sent_and_sends_nothing(make, tmp_path):
    app = make()
    app.good(tmp_path)
    plan = app.check_plan()
    steps = {s["kind"]: s for s in plan["steps"]}
    assert set(steps) == {"check_items", "check_names"}
    assert steps["check_items"]["questions"] == 1
    assert "quantities and line statuses BuildMetric computed" in steps["check_items"]["sends"]
    assert "no rates or amounts" in steps["check_items"]["sends"]
    # Every name and tag of this plan stands in its own text: nothing to ask about it.
    assert steps["check_names"]["questions"] == 0
    assert steps["check_names"]["message"] == (
        "Every name and tag on it stands in the drawing's own text."
    )
    assert plan["questions"] == 1 and app.fake.questions == []


# -- the BOQ items against what measures them ----------------------------------------------------


def test_boq_items_are_checked_against_their_measurement(make, tmp_path):
    words = "Skirting of vitrified tiles in Ground floor, @ Rs. 450/- per sqm"
    app = make(
        check_items={
            "doubts": [
                # The item's own words point to skirting too: checked.
                doubt(
                    "1", "calculator", "Skirting of vitrified tiles", "It is skirting.", "skirting"
                ),
                # It names level Ground, and the item measures every level: checked.
                doubt("1", "scope", "in Ground floor", "Only the ground floor is meant."),
                # Only the AI says so.
                doubt("1", "quantity", "Skirting", "90 sqm is a lot of skirting."),
                # Set aside by code: words not in the description, an item not asked about, a
                # calculator that measures it already, one BuildMetric does not have.
                doubt("1", "finish", "Kota stone", "Kota is described."),
                doubt("99", "unit", "per sqm", "Another item."),
                doubt("1", "calculator", "Skirting", "Flooring it is.", "flooring"),
                doubt("1", "calculator", "Skirting", "Tiling it is.", "tiling"),
            ]
        }
    )
    model = app.good(tmp_path)
    model["boq_items"][0]["description"] = words
    app.model(**model)
    before = app.store.model_bytes(app.pid)
    view = app.check_ai()
    sent = app.fake.sent("check_items")
    line = next(x for x in sent.splitlines() if x.startswith('{"item": "1"'))
    assert '"quantity": "90.698"' in line and '"by_level": {"GF": "90.698"}' in line
    assert '"lines": {"CALCULATED": 9}' in line and '"calculator": "flooring"' in line
    assert "450" not in sent and "@ (price) per sqm" in sent  # sums of money never go
    found = by_text(view)
    calc = found["Item 1: It is skirting."]
    assert calc["verdict"] == "checked" and calc["items"] == ["1"] and calc["code"] == "AI_ITEM"
    assert calc["reasons"] == [  # skirting may be in Sqm: nothing said of the unit
        'Its words: "Skirting of vitrified tiles"',
        "The item's own words point to skirting too.",
    ]
    scope = found["Item 1: Only the ground floor is meant."]
    assert scope["verdict"] == "checked"
    assert "The words name level GF; the item measures every level." in scope["reasons"]
    quantity = found["Item 1: 90 sqm is a lot of skirting."]
    assert quantity["verdict"] == "read_once" and quantity["severity"] == "check"
    assert len(ai(view)) == 3
    step = view["ai"]["run"]["steps"][0]
    assert step["message"].startswith("3 doubt(s) about 1 item(s). Set aside by BuildMetric's")
    for why in (
        "item 1: the words it quotes are not in its description",
        "a doubt about item 99, which it was not asked about",
        "item 1: it suggests a calculator that measures the item already",
        "item 1: it names no calculator BuildMetric has",
    ):
        assert why in step["message"]
    # Code's own finding stands beside the AI's, and comes first.
    codes = [f["code"] for f in view["findings"] if f["severity"] == "check"]
    assert codes.index("ITEM_WORDS_POINT_ELSEWHERE") < codes.index("AI_ITEM")
    # A doubt changes nothing.
    assert app.store.model_bytes(app.pid) == before
    actions = [a["action"] for a in app.client.get(app.url("/audit")).json()]
    assert "AI check started" in actions and "AI check done" in actions
    # Checked again, the answer is not asked for again.
    app.check_ai()
    assert app.fake.asked("check_items") == 1


def test_a_doubt_no_longer_fits_once_its_item_changed(make, tmp_path):
    app = make(check_items={"doubts": [doubt("1", "quantity", "Vitrified", "Too much.")]})
    model = app.good(tmp_path)
    view = app.check_ai()
    [found] = ai(view)
    # Set aside by a reviewer, while it stays the same.
    r = app.client.put(app.url("/check/seen"), json={"keys": [found["key"]], "seen": True})
    assert r.status_code == 200 and ai(r.json())[0]["seen"]
    model["rooms"][0]["length_mm"] += 100  # its quantity is another now
    app.model(**model)
    view = app.check()
    assert ai(view) == []
    assert [f["stale"] for f in view["no_longer"]] == ["its quantity changed since"]
    assert any("no longer fit the project" in x for x in view["not_checked"])
    model["boq_items"][0]["description"] = "Vitrified tiles in floors"
    app.model(**model)
    assert [f["stale"] for f in app.check()["no_longer"]] == ["the item changed since"]


def test_the_takeoff_must_run_before_the_items_are_checked(make, tmp_path):
    app = make()
    model = app.good(tmp_path)
    model["rooms"][0]["name"] = None
    app.model(**model)
    step = next(s for s in app.check_plan()["steps"] if s["kind"] == "check_items")
    assert step["questions"] == 0
    assert step["message"].startswith("The takeoff cannot run yet (1 problem(s) in the model)")


# -- the notes against the model -----------------------------------------------------------------


def _notes_answer():
    return {
        "fields": [
            _field("storey_height_mm", 3300, "FLOOR TO FLOOR HEIGHT 3300 MM."),
            _field("skirting_height_mm", 100, "SKIRTING SHALL BE 100 MM HIGH EXCEPT IN TOILETS."),
            _field("toilet_dado_height_mm", 1500, "DADO IN TOILETS 2100 MM HIGH."),
            _field("lintel_level_mm", 2100, "LINTEL AT 2100 MM."),
        ]
    }


def test_the_notes_against_the_model_are_paid_for_once(make, tmp_path):
    app = make(notes=_notes_answer())
    notes = app.upload(
        page_of(tmp_path / "notes.pdf", [*NOTES, (100, 163, "5. LINTEL AT 2100 MM.", 7)])
    )
    app.model(
        levels=[{"id": "GF", "name": "Ground Floor", "storey_height_mm": 3000}],
        rooms=[
            {"id": "R1", "level": "GF", "name": "HALL", "length_mm": 4000, "breadth_mm": 3000,
             "skirting_height_mm": 150},
            {"id": "R2", "level": "GF", "name": "OFFICE", "length_mm": 4000, "breadth_mm": 3000,
             "skirting_height_mm": 150},
            {"id": "R3", "level": "GF", "name": "STORE", "length_mm": 4000, "breadth_mm": 3000,
             "skirting_height_mm": 100},
        ],
    )  # fmt: skip
    app.prepare()  # preparing asks the notes once
    assert app.fake.asked("notes") == 1
    view = app.check_ai()
    assert app.fake.asked("notes") == 1  # the check's question is the same one: not sent again
    found = by_text(view)
    storey = found["The notes say floor to floor height 3300 mm; level GF has 3000 mm."]
    assert storey["verdict"] == "checked" and storey["targets"] == ["GF"]
    assert storey["drawing"] == notes and storey["boxes"]
    assert "The quote stands in the drawing's own text." in storey["reasons"]
    skirting = found["The notes say height of skirting 100 mm; 2 rooms have 150 mm: R1, R2."]
    assert "The note has an exception: it may not hold for every entry." in skirting["reasons"]
    step = next(s for s in view["ai"]["run"]["steps"] if s["kind"] == "check_notes")
    message = step["message"]
    assert "not compared with the model: lintel bottom above floor level 2100 mm" in message
    assert (
        "height of wall tiles (dado) in toilets above the floor (The words it quotes do not say "
        "1500)" in step["message"]
    )
    # The model set as the notes say: the doubt no longer fits.
    model = app.model()
    model["levels"][0]["storey_height_mm"] = 3300
    app.model(**model)
    assert [f["stale"] for f in app.check()["no_longer"]] == ["GF has another value now"]


def test_priced_notes_are_never_sent(make, tmp_path):
    app = make()
    app.upload(page_of(tmp_path / "notes.pdf", [*NOTES, (300, 100, "RATE   AMOUNT", 7)]))
    app.model(levels=[{"id": "GF", "name": "Ground Floor", "storey_height_mm": 3000}])
    view = app.check_ai()
    step = next(s for s in view["ai"]["run"]["steps"] if s["kind"] == "check_notes")
    assert step["message"] == PRICED and app.fake.questions == []


# -- names and tags against the picture ----------------------------------------------------------


def test_names_and_tags_no_text_confirms_are_looked_at_again(make, tmp_path, monkeypatch):
    """S5 has nothing printed in it, S7 has PANTRY printed (not a room label), O7 no tag: a person
    names S5 TOILET and S7 KITCHEN, and tags O7 D2, by hand."""

    def answer(question):
        held = dict(re.findall(r"^([A-Z]\d+) = (\S+)$", question.parts[0], re.MULTILINE))
        printed = {"TOILET": None, "KITCHEN": "PANTRY", "D2": "D3"}
        return {
            "marks": [
                {"id": label, "same": name == "TOILET", "printed": printed[name], "unsure": False}
                for label, name in held.items()
            ]
        }

    app = make(check_names=answer)
    plan = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
    did = app.upload(plan)
    geometry = app.store.extraction(app.pid, did).geometry
    point = {s.id: list(s.point) for s in geometry.spaces}
    door = next(o for o in geometry.openings if o.id == "O7").bbox
    for edit in (
        {"action": "name_space", "at": [point["S5"]], "name": "TOILET"},
        {"action": "name_space", "at": [point["S7"]], "name": "KITCHEN"},
        {"action": "tag_opening", "at": [[(door[0] + door[2]) / 2, (door[1] + door[3]) / 2]],
         "tag": "D2"},
    ):  # fmt: skip
        assert app.client.post(app.url(f"/drawings/{did}/edits"), json=edit).status_code == 200
    # Not applied to a level: its names are not the model's, and nothing is asked about them.
    assert all(s["kind"] != "check_names" for s in app.check_plan()["steps"])
    app.client.post(app.url(f"/drawings/{did}/apply"), json={"level": "GF"})
    plan_step = next(s for s in app.check_plan()["steps"] if s["kind"] == "check_names")
    assert plan_step["questions"] == 1
    assert "2 space(s) and 1 opening(s) that no text on the drawing confirms" in plan_step["sends"]
    view = app.check_ai()
    [question] = [q for q in app.fake.questions if q.task == "check_names"]
    assert len(question.parts) == 3  # the prompt, the plan as drawn and with our marks
    found = by_text(view)
    kitchen = found["S7 is named KITCHEN; the AI reads PANTRY printed in it."]
    assert kitchen["verdict"] == "checked" and kitchen["targets"] == ["S7"]
    assert kitchen["reasons"] == ["The drawing's own text says PANTRY here."]
    tag = found["O7 is tagged D2; the AI reads D3 printed beside it."]
    assert tag["verdict"] == "read_once" and tag["drawing"] == did
    step = next(s for s in view["ai"]["run"]["steps"] if s["kind"] == "check_names")
    assert step["message"] == "2 doubt(s); the AI reads 1 as held."
    # The name changed on the drawing since: those doubts no longer fit.
    edits = app.store.drawing_entry(app.pid, did)["edits"]
    app.client.delete(app.url(f"/drawings/{did}/edits/{edits[1]['id']}"))
    stale = {f["text"]: f["stale"] for f in app.check()["no_longer"]}
    assert stale[kitchen["text"]] == "the drawing was read again since"


def test_a_scan_is_looked_at_for_prices_before_its_names_are_checked(make, tmp_path):
    app = make()
    blank = page_of(tmp_path / "blank.pdf", [(80, 60, "GROUND FLOOR PLAN", 12)])
    did = app.upload(scanned(blank, tmp_path / "scan.pdf"))
    app.read(did, scale=SCALE)
    (space,) = trace_room(app, did)["extraction"]["geometry"]["spaces"]
    app.edit(did, {"action": "name_space", "at": [space["point"]], "name": "BEDROOM"})
    app.client.post(app.url(f"/drawings/{did}/apply"), json={"level": "GF"})
    step = next(s for s in app.check_plan()["steps"] if s["kind"] == "check_names")
    assert (step["look"], step["message"], step["questions"]) == ("needed", LOOK, 0)
    app.look(did)
    step = next(s for s in app.check_plan()["steps"] if s["kind"] == "check_names")
    assert (step["look"], step["questions"]) == ("done", 1)
    assert "1 space(s) and 0 opening(s)" in step["sends"]


# -- runs ----------------------------------------------------------------------------------------


def test_one_run_at_a_time_and_waiting_for_the_daily_limit(make, tmp_path):
    from datetime import UTC, datetime, timedelta

    until = datetime.now(UTC) + timedelta(hours=3)
    app = make(check_items=[DailyLimit("the day's limit", until), {"doubts": []}])
    app.good(tmp_path)
    r = app.client.post(app.url("/check/ai"))
    assert r.status_code == 200
    assert app.runs.wait(app.pid)
    view = app.check()
    assert view["ai"]["run"]["status"] == "waiting" and view["ai"]["live"]
    # Preparing waits for the check.
    r = app.client.post(app.url("/ai/prepare"))
    assert r.status_code == 409 and "checking this project" in r.json()["detail"]
    assert app.client.get(app.url("/ai")).json()["run"] is None  # the check is not a prepare run
    r = app.client.post(app.url("/check/ai/resume"))
    assert r.status_code == 200
    assert app.runs.wait(app.pid)
    done = app.check()["ai"]["run"]
    assert done["status"] == "done" and done["purpose"] == "check"
    assert app.fake.asked("check_items") == 2
