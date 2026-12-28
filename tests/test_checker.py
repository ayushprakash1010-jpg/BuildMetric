"""The check before issue, by code (``app/checker.py``): mistakes planted in a good synthetic
project are each found, the good project raises none of them, and setting a finding aside holds
only while it stays the same. No AI is asked: these checks cost nothing and run with the AI helper
off."""

import copy

import pytest
from fastapi.testclient import TestClient

from buildmetric.app.api import create_app
from tests import drawing_builder
from tests.test_app import _complete_floor

#: What the checks by code find themselves (the takeoff's own issues are merged in too).
OWN = {
    "MODEL_INCOMPLETE",
    "LINES_MISSING_INFO",
    "LINES_NEED_REVIEW",
    "VERIFICATIONS_LAPSED",
    "DRAWING_NOT_READ",
    "DRAWING_NOT_APPLIED",
    "DRAWING_CHANGED_SINCE_APPLIED",
    "DRAWN_ON_TWO_DRAWINGS",
    "SCHEDULE_SIZE_DIFFERS",
    "SCHEDULE_ROWS_NOT_READ",
    "SPACES_UNNAMED",
    "OPENINGS_UNTAGGED",
    "OPENINGS_READ_TWICE",
    "LABELS_OUTSIDE_SPACES",
    "SCALE_DOUBT",
    "SCALE_UNITS_DOUBT",
    "MEMBERS_UNMARKED",
    "DXF_XREFS_NOT_BOUND",
    "DXF_NOT_DRAWN",
    "WALL_COLUMN_OVERLAP",
    "VALUE_UNLIKELY",
    "ITEM_WORDS_POINT_ELSEWHERE",
    "ITEM_UNIT_WORDS_DIFFER",
    "HALF_BRICK_ALL_WALLS",
    "AI_CONFLICTS_UNDECIDED",
    "AI_PROPOSALS_UNDECIDED",
    "CHANGED_SINCE_BASELINE",
}


class Project:
    def __init__(self, tmp_path, monkeypatch=None):
        self.tmp = tmp_path
        self.client = TestClient(create_app(tmp_path / "data"))
        self.store = self.client.app.state.store
        self.pid = self.client.post("/api/projects", json={"name": "Synthetic"}).json()["id"]

    def url(self, path=""):
        return f"/api/projects/{self.pid}{path}"

    def upload(self, path, **data):
        with path.open("rb") as file:
            r = self.client.post(
                self.url("/drawings"), files={"file": (path.name, file)}, data=data
            )
        assert r.status_code == 201, r.text
        return r.json()["entry"]["id"]

    def apply(self, did, level="GF", replace=False):
        r = self.client.post(
            self.url(f"/drawings/{did}/apply"), json={"level": level, "replace": replace}
        )
        assert r.status_code == 200, r.text
        return r.json()["model"]

    def put(self, model):
        r = self.client.put(self.url("/model"), json=model)
        assert r.status_code == 200, r.text
        return r.json()

    def model(self):
        return self.client.get(self.url()).json()["model"]

    def check(self):
        r = self.client.get(self.url("/check"))
        assert r.status_code == 200, r.text
        return r.json()

    def seen(self, findings, seen=True, note=None):
        body = {"keys": [f["key"] for f in findings], "seen": seen, "note": note}
        return self.client.put(self.url("/check/seen"), json=body)


def codes(view, *, open_only=True):
    return [f["code"] for f in view["findings"] if not (open_only and f["seen"])]


def of(view, code):
    return [f for f in view["findings"] if f["code"] == code]


@pytest.fixture
def good(tmp_path):
    """The synthetic floor plan, applied to GF and completed: a project ready but for its
    reviewers."""
    p = Project(tmp_path)
    p.did = p.upload(drawing_builder.build_floor_plan(tmp_path / "gf.pdf"))
    assert p.put(_complete_floor(p.apply(p.did)))["problems"] == []
    return p


def test_a_good_project_raises_none_of_the_own_findings(good):
    view = good.check()
    assert view["ready"] is True
    assert set(codes(view)) & OWN == set(), [f["text"] for f in view["findings"]]
    # What stands between it and an issue: the reviewers' part, and the takeoff's own issues.
    assert {"RULESET_UNCONFIRMED", "NOT_VERIFIED"} <= set(codes(view))
    assert of(view, "NOT_VERIFIED")[0]["text"] == "9 of 9 line(s) are not verified by a reviewer."
    # Nothing found also says what was not checked.
    assert any("only the AI's check reads these" in x for x in view["not_checked"])
    assert any("none is frozen yet" in x for x in view["not_checked"])
    assert any(x.startswith("The takeoff: 9 line(s) of 1 BOQ item(s)") for x in view["checked"])


def test_a_check_changes_nothing(good):
    model, meta = good.store.model_bytes(good.pid), good.store.meta(good.pid)
    audit = len(good.client.get(good.url("/audit")).json())
    good.check()
    good.client.get(good.url("/check/plan"))
    assert good.store.model_bytes(good.pid) == model
    assert good.store.meta(good.pid) == meta
    assert len(good.client.get(good.url("/audit")).json()) == audit


def test_planted_slips_of_the_keyboard_are_each_found(good):
    model = good.model()
    clean = copy.deepcopy(model)
    room = next(r for r in model["rooms"] if r["name"] == "TOILET")
    office = next(r for r in model["rooms"] if r["name"] == "OFFICE")
    room["skirting_height_mm"] = 1000  # 100 mm meant: outside 50-300
    room["dado_height_mm"] = 3200  # above the level's plaster height, 3000
    office.update(dado_height_mm=300, skirting_height_mm=300)  # skirting not below the dado
    model["levels"][0]["brick_height_mm"] = 28000  # 2800 meant
    window = next(t for t in model["opening_types"] if t["tag"] == "W1")
    window["sill_mm"] = 2000  # 2000 + 1500 = 3500 mm, above the 3000 mm plaster height
    good.put(model)
    found = [f["text"] for f in of(good.check(), "VALUE_UNLIKELY")]
    assert sorted(found) == sorted(
        [
            f"Room {room['id']}: skirting height 1000 mm is unlikely (50-300 mm is usual): a "
            "slip of the keyboard?",
            f"Room {room['id']}: its dado height 3200 mm is not below its plaster height 3000 mm.",
            f"Room {office['id']}: its skirting height 300 mm is not below its dado height 300 mm.",
            "Level GF: brick height 28000 mm is unlikely (1500-12000 mm is usual): a slip of the "
            "keyboard?",
            "Type W1 reaches 3500 mm above the floor, higher than the plaster height of level GF "
            "(3000 mm), where it is used.",
        ]
    )
    good.put(clean)
    assert of(good.check(), "VALUE_UNLIKELY") == []


def test_a_description_that_points_elsewhere_or_states_another_unit(good):
    model = good.model()
    item = model["boq_items"][0]
    # The words name skirting (Sqm suits it), and the item is measured by flooring.
    item["description"] = "Skirting of vitrified tiles 100 mm high"
    good.put(model)
    view = good.check()
    assert [f["text"] for f in of(view, "ITEM_WORDS_POINT_ELSEWHERE")] == [
        "Item 1: its description points to skirting, and it is measured by flooring."
    ]
    assert of(view, "ITEM_WORDS_POINT_ELSEWHERE")[0]["items"] == ["1"]
    item["description"] = "Vitrified tile flooring, paid per cu.m"
    good.put(model)
    view = good.check()
    assert of(view, "ITEM_WORDS_POINT_ELSEWHERE") == []
    assert [f["text"] for f in of(view, "ITEM_UNIT_WORDS_DIFFER")] == [
        "Item 1: its description says per Cum, and its unit is Sqm."
    ]


def test_a_half_brick_item_that_measures_every_wall(good):
    model = good.model()
    thick = sorted({w["thickness_mm"] for w in model["walls"]})
    assert thick[-1] == 230  # the synthetic plan's walls
    item = {"code": "2", "unit": "Sqm", "calculator": "brickwork"}
    item["description"] = "Half brick masonry in superstructure"
    model["boq_items"].append(item)
    good.put(model)
    (found,) = of(good.check(), "HALF_BRICK_ALL_WALLS")
    walls = ", ".join(str(t) for t in thick)
    assert found["text"] == (
        f"Item 2: its description says half brick, and it measures walls of every thickness "
        f"({walls} mm)."
    )
    assert (found["items"], found["tab"], found["severity"]) == (["2"], "boq", "check")
    item["thickness_mm"] = [115]
    good.put(model)
    assert of(good.check(), "HALF_BRICK_ALL_WALLS") == []


def test_an_incomplete_model_must_be_fixed_and_says_what_was_not_checked(good):
    model = good.model()
    room = model["rooms"][0]
    room["name"] = None
    good.put(model)
    view = good.check()
    assert view["ready"] is False
    # Finding 8: the room is left out, and the rest of the model is still measured.
    (row,) = of(view, "ROW_NOT_FINISHED")
    assert row["severity"] == "block" and "left out" in row["text"] and "name" in row["text"]
    assert row["targets"] == [room["id"]] and row["tab"] == "rooms"
    (item,) = of(view, "LINES_MISSING_INFO")
    assert item["severity"] == "block" and item["targets"] == [room["id"]]
    assert not any("the takeoff cannot run" in x for x in view["not_checked"])
    # Without a level there is nothing to measure on.
    model["levels"] = []
    good.put(model)
    view = good.check()
    blocking = [f for f in view["findings"] if f["severity"] == "block"]
    assert {f["code"] for f in blocking} == {"MODEL_INCOMPLETE"}
    assert any(f["text"].startswith("levels") and f["tab"] == "levels" for f in blocking)
    good.put({**model, "boq_items": []})
    blocking = [f for f in good.check()["findings"] if f["severity"] == "block"]
    assert {f["tab"] for f in blocking} >= {"levels", "boq"}
    good.put(model)
    blocking = [f for f in good.check()["findings"] if f["severity"] == "block"]
    assert any("the takeoff cannot run" in x for x in view["not_checked"])
    # A finding that must be fixed is not set aside.
    r = good.seen(blocking)
    assert r.status_code == 400 and "cannot be set aside" in r.json()["detail"]


def test_lines_without_a_quantity_and_lines_in_doubt(good):
    model = good.model()
    model["levels"][0].pop("plaster_height_mm")
    for room in model["rooms"]:
        room["finishes"]["wall_plaster"] = "cp12"
    model["boq_items"].append(
        {
            "code": "2",
            "description": "12 mm cement plaster to walls",
            "unit": "Sqm",
            "calculator": "wall_plaster",
            "finish": "cp12",
        }
    )
    model["rooms"][0]["review_note"] = "Name read by AI: check it"
    good.put(model)
    view = good.check()
    missing = of(view, "LINES_MISSING_INFO")
    assert [f["items"] for f in missing] == [["2"]] and missing[0]["severity"] == "block"
    assert missing[0]["text"].startswith("Item 2: ")
    assert "line(s) have no quantity (MISSING INFO)" in missing[0]["text"]
    # The noted room's flooring line is in doubt; its plaster line has no quantity at all.
    doubt = of(view, "LINES_NEED_REVIEW")
    assert [f["items"] for f in doubt] == [["1"]]
    assert doubt[0]["targets"] == [model["rooms"][0]["id"]]
    assert of(view, "REVIEW_NOTES_OPEN")  # the takeoff's own issue, merged in
    assert view["ready"] is False


def test_verifications_lapsed_and_changes_since_the_baseline(good):
    lines = good.client.post(good.url("/takeoff")).json()["items"][0]["lines"]
    first = lines[0]
    good.client.post(good.url("/review"), json={"fingerprints": [first["fingerprint"]]})
    r = good.client.post(good.url("/baselines"), json={"label": "Issue A"})
    assert r.status_code == 201, r.text
    assert of(good.check(), "CHANGED_SINCE_BASELINE") == []
    assert of(good.check(), "NOT_VERIFIED")[0]["text"].startswith("8 of 9")
    model = good.model()
    room = next(r for r in model["rooms"] if r["id"] == first["sources"][0])
    room["length_mm"] += 100
    good.put(model)
    view = good.check()
    assert [f["text"] for f in of(view, "VERIFICATIONS_LAPSED")] == [
        "1 earlier verification(s) no longer hold: those lines changed since they were checked, "
        "or have a note that was not there then."
    ]
    changed = of(view, "CHANGED_SINCE_BASELINE")
    assert len(changed) == 1 and changed[0]["severity"] == "check"  # a verified line changed
    assert changed[0]["text"].startswith("Since baseline 'Issue A' (")
    assert "1 item(s) changed; lines 0 added, 0 removed, 1 changed." in changed[0]["text"]
    assert "1 line(s) verified then are changed or removed." in changed[0]["text"]
    assert changed[0]["tab"] == "changes"


def test_a_note_after_the_verification_reopens_the_line(good):
    """The quantity stays, but the line is open again until a person has looked at the note."""
    lines = good.client.post(good.url("/takeoff")).json()["items"][0]["lines"]
    first = lines[0]
    body = {"fingerprints": [first["fingerprint"]]}
    good.client.post(good.url("/review"), json=body)
    model = good.model()
    room = next(r for r in model["rooms"] if r["id"] == first["sources"][0])
    room["review_note"] = "Changed through the copilot: check it."
    good.put(model)

    def line():
        found = good.client.post(good.url("/takeoff")).json()
        (it,) = [x for x in found["items"][0]["lines"] if x["fingerprint"] == first["fingerprint"]]
        return it, found["verifications_lapsed"]

    now, lapsed = line()
    assert (now["quantity"], now["status"], lapsed) == (first["quantity"], "NEEDS_REVIEW", 1)
    assert now["notes"][-1].startswith("Verified 20") and "check the line again" in now["notes"][-1]
    view = good.check()
    assert of(view, "VERIFICATIONS_LAPSED") and view["ready"] is True  # nothing to fix, but
    assert good.client.get(good.url("/preflight")).json()["issue_ready"] is False
    # Checked with its note: verified again, and the open note is still listed.
    assert good.client.post(good.url("/review"), json=body).json()["changed"] == 1
    now, lapsed = line()
    assert (now["status"], lapsed) == ("VERIFIED", 0)
    assert of(good.check(), "REVIEW_NOTES_OPEN")


def test_the_drawings_against_the_model(tmp_path, monkeypatch):
    """A plan with names and tags left out, a room label outside every space, a second plan not
    applied, and an edit made after applying."""
    p = Project(tmp_path)
    rooms = [*drawing_builder.FLOOR_ROOMS, (["SHED"], "3000X3000", (15000, 2000))]
    from tests.ai_fakes import synthetic_plan

    with monkeypatch.context() as patch:
        patch.setattr(drawing_builder, "FLOOR_ROOMS", rooms)
        plan = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
    did = p.upload(plan)
    other = p.upload(drawing_builder.build_floor_plan(tmp_path / "ff.pdf", title="FIRST FLOOR"))
    p.apply(did)
    view = p.check()
    assert [f["drawing"] for f in of(view, "DRAWING_NOT_APPLIED")] == [other]
    unnamed = of(view, "SPACES_UNNAMED")
    # S5 has no label at all; S7's PANTRY is not taken for a room label (see ai_fakes).
    assert [f["text"] for f in unnamed] == ["2 space(s) on gf.pdf, page 1 have no name: S5, S7."]
    assert unnamed[0]["drawing"] == did and len(unnamed[0]["boxes"]) == 2
    assert [f["text"] for f in of(view, "OPENINGS_UNTAGGED")] == [
        "2 opening(s) on gf.pdf, page 1 have no door/window tag: O7, O12."
    ]
    loose = of(view, "LABELS_OUTSIDE_SPACES")
    assert [f["text"] for f in loose] == [
        "1 room label(s) on gf.pdf, page 1 stand in no closed space: SHED."
    ]
    assert of(view, "DRAWING_CHANGED_SINCE_APPLIED") == []
    # A name given on the drawing after applying: the model does not have it until applied again.
    space = next(s for s in p.store.extraction(p.pid, did).geometry.spaces if s.id == "S5")
    edit = {"action": "name_space", "at": [list(space.point)], "name": "TOILET"}
    r = p.client.post(p.url(f"/drawings/{did}/edits"), json=edit)
    assert r.status_code == 200, r.text
    view = p.check()
    assert [f["text"] for f in of(view, "DRAWING_CHANGED_SINCE_APPLIED")] == [
        "gf.pdf, page 1 was read again since it was applied to GF (edits, accepted names or "
        "schedule rows, or a newer reader): apply it again to bring that into the model."
    ]
    assert [f["targets"] for f in of(view, "SPACES_UNNAMED")] == [["S7"]]
    p.apply(did, replace=True)
    assert of(p.check(), "DRAWING_CHANGED_SINCE_APPLIED") == []


def test_a_drawing_applied_before_the_record_is_listed_as_not_checked(good):
    entry = good.store.drawing_entry(good.pid, good.did)
    good.store.update_drawing(good.pid, good.did, applied=None)
    assert entry["applied"]["revision"] == 1 and entry["applied"]["level"] == "GF"
    view = good.check()
    assert of(view, "DRAWING_CHANGED_SINCE_APPLIED") == []
    assert any("applied before BuildMetric kept a record" in x for x in view["not_checked"])


def test_unmarked_structural_members(tmp_path):
    p = Project(tmp_path)
    did = p.upload(drawing_builder.build_foundation_plan(tmp_path / "fdn.pdf", unmarked=("F2",)))
    r = p.client.post(p.url(f"/drawings/{did}/read"), json={"kind": "structural"})
    assert r.status_code == 200, r.text
    p.client.post(p.url(f"/drawings/{did}/apply"), json={"level": "FDN"})
    found = of(p.check(), "MEMBERS_UNMARKED")
    assert len(found) == 1 and found[0]["text"].startswith("2 footing(s) on fdn.pdf, page 1")
    assert found[0]["text"].endswith("have no mark: " + ", ".join(found[0]["targets"]) + ".")


def test_setting_aside_holds_while_the_finding_stays_the_same(good):
    view = good.check()
    unverified = of(view, "NOT_VERIFIED")[0]
    r = good.seen([unverified], note="Verified on paper by the reviewer")
    assert r.status_code == 200, r.text
    after = r.json()
    kept = of(after, "NOT_VERIFIED")[0]
    assert kept["seen"]["note"] == "Verified on paper by the reviewer"
    assert after["counts"]["seen"] == 1 and "NOT_VERIFIED" not in codes(after)
    assert of(good.check(), "NOT_VERIFIED")[0]["seen"]  # kept, by its key
    actions = [a["action"] for a in good.client.get(good.url("/audit")).json()]
    assert "check findings set aside" in actions
    # A line verified since: the finding says another thing, and is open again.
    line = good.client.post(good.url("/takeoff")).json()["items"][0]["lines"][0]
    good.client.post(good.url("/review"), json={"fingerprints": [line["fingerprint"]]})
    again = of(good.check(), "NOT_VERIFIED")[0]
    assert again["key"] != unverified["key"] and again["seen"] is None
    # Brought back, and a finding no longer found is refused.
    good.seen([again])
    assert of(good.seen([again], seen=False).json(), "NOT_VERIFIED")[0]["seen"] is None
    assert good.seen([unverified]).status_code == 404


def test_preflight_is_the_check_before_issue_counted(good):
    """The Export dialog and the next-step guide read /preflight: the Check tab's findings,
    counted. Ready to issue only when every line is verified, the rule set is confirmed and
    nothing is left to check; setting findings aside hides neither unverified lines nor an
    unconfirmed rule set."""

    def preflight():
        r = good.client.get(good.url("/preflight"))
        assert r.status_code == 200, r.text
        return r.json()

    view, pre = good.check(), preflight()
    open_ = [f for f in view["findings"] if not f["seen"]]
    assert pre["ready"] is True and pre["issue_ready"] is False
    assert pre["blocking"] == []
    assert pre["warnings"] == [f["text"] for f in open_ if f["severity"] == "check"]
    assert "9 of 9 line(s) are not verified by a reviewer." in pre["warnings"]
    # 9 lines, none verified; the counts of the Check tab are kept.
    assert (pre["counts"]["lines"], pre["counts"]["unverified"]) == (9, 9)
    assert pre["counts"]["check"] == view["counts"]["check"]
    assert pre["ruleset"] == {"ref": "india_pwd_default@0.10.0", "status": "DRAFT_UNCONFIRMED"}

    # Every finding to check set aside: nothing is listed, and still not ready to issue.
    assert good.seen([f for f in open_ if f["severity"] != "block"]).status_code == 200
    pre = preflight()
    assert pre["warnings"] == [] and pre["counts"]["seen"] == len(open_)
    assert pre["ready"] is True and pre["issue_ready"] is False  # 9 unverified, a draft rule set

    lines = good.client.post(good.url("/takeoff")).json()["items"][0]["lines"]
    verified = {"fingerprints": [ln["fingerprint"] for ln in lines]}
    assert good.client.post(good.url("/review"), json=verified).status_code == 200
    assert preflight()["issue_ready"] is False  # the rule set is still a draft
    who = {"confirmed_by": "A. Engineer, EE", "confirmed_on": "2026-12-18", "checked": True}
    assert good.client.post(good.url("/ruleset/confirm"), json=who).status_code == 200
    pre = preflight()
    assert pre["issue_ready"] is True and pre["ready"] is True
    assert (pre["counts"]["VERIFIED"], pre["counts"]["unverified"]) == (9, 0)
    assert pre["ruleset"]["status"] == "CONFIRMED"

    # A line without a quantity must be fixed: neither ready nor ready to issue.
    model = good.model()
    model["levels"][0].pop("plaster_height_mm")
    model["rooms"][0]["finishes"]["wall_plaster"] = "cp12"
    model["boq_items"].append(
        {
            "code": "2",
            "description": "12 mm cement plaster to walls",
            "unit": "Sqm",
            "calculator": "wall_plaster",
            "finish": "cp12",
        }
    )
    good.put(model)
    pre = preflight()
    assert pre["ready"] is False and pre["issue_ready"] is False
    assert pre["counts"]["MISSING_INFO"] >= 1
    assert any(b.startswith("Item 2: ") and "MISSING INFO" in b for b in pre["blocking"])

    # A row not finished: the rest is measured, and it is not ready.
    model["rooms"][0]["name"] = None
    good.put(model)
    pre = preflight()
    assert pre["ready"] is False and pre["issue_ready"] is False
    assert pre["counts"]["lines"] > 0
    assert any("is not finished, and is left out" in b for b in pre["blocking"])

    # No level: the same, with nothing measured.
    model["levels"] = []
    good.put(model)
    pre = preflight()
    assert pre["ready"] is False and pre["issue_ready"] is False
    assert pre["counts"]["lines"] == 0 and pre["ruleset"] is None
    assert any(b.startswith("levels") for b in pre["blocking"])


def test_a_takeoff_issue_about_items_names_them_for_the_jump_to_their_lines(good):
    """The takeoff's issues name a BOQ item as boq:<code>: the finding lists it among its items
    (the Check and Takeoff tabs open the item's lines from them), not among its entries."""
    model = good.model()
    model["boq_items"].append(
        {
            "code": "7",
            "description": "Skirting in a finish no room has",
            "unit": "Rmt",
            "calculator": "skirting",
            "finish": "nothing-has-it",
        }
    )
    good.put(model)
    found = of(good.check(), "ITEM_SELECTS_NOTHING")
    assert len(found) == 1
    assert found[0]["items"] == ["7"] and found[0]["targets"] == []


def test_the_check_runs_with_the_ai_helper_off(good, monkeypatch):
    monkeypatch.setenv("BUILDMETRIC_AI", "off")
    # The same projects (on a memory or hosted store too), on a server with the AI helper off.
    client = TestClient(create_app(good.tmp / "data", store=good.store))
    view = client.get(f"/api/projects/{good.pid}/check").json()
    assert "NOT_VERIFIED" in codes(view)
    assert any("the AI helper is off on this server" in x for x in view["not_checked"])
    assert client.post(f"/api/projects/{good.pid}/check/ai").status_code in (403, 503)
