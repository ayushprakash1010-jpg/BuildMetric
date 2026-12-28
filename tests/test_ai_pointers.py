"""Names and tags written beside the plan with a thin line to what they name: the picture sent
holds them whole, and a reading of them is checked against where the line ends, by code."""

from itertools import pairwise

import pymupdf
import pytest

from buildmetric.ai import pictures
from buildmetric.ai.readers import plan
from buildmetric.drawing import pointers
from buildmetric.drawing.extract import extract_drawing
from buildmetric.drawing.pdf import read_page
from buildmetric.geometry.models import NameSpace
from tests.ai_fakes import FakeClient, plan_answer, synthetic_plan
from tests.test_ai_prepare import App, _by_text, _step


@pytest.fixture
def make(tmp_path):
    return lambda **answers: App(tmp_path, **answers)


def _beside(path, *labels):
    """Writes labels beside the plan: (text, (x, y), the points of its line)."""
    doc = pymupdf.open(path)
    page = doc[0]
    for text, at, line in labels:
        page.insert_text(at, text, fontsize=6)
        for a, b in pairwise(line):
            page.draw_line(a, b, width=0.4)
    data = doc.tobytes()
    doc.close()
    path.write_bytes(data)
    return path


def _at(path):
    """Where things are on the synthetic plan: the middle of each space and opening."""
    g = extract_drawing(path).geometry
    return {
        s.id: ((s.bbox[0] + s.bbox[2]) / 2, (s.bbox[1] + s.bbox[3]) / 2)
        for s in (*g.spaces, *g.openings)
    }


@pytest.fixture
def hard(tmp_path, monkeypatch):
    """TOILET (S5) and D3 (its door O7) named left of the plan, 120 pt away, TOILET's line bent;
    BALCONY without a line."""
    path = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
    at = _at(path)
    left = min(x for x, _ in at.values()) - 160
    (x5, y5), (x7, y7) = at["S5"], at["O7"]
    return _beside(
        path,
        ("TOILET", (left, y5 + 62), [(left + 23, y5 + 60), (left + 60, y5 + 60), (x5, y5 + 10)]),
        ("D3", (left, y7 - 30), [(left + 10, y7 - 32), (x7, y7 - 3)]),
        ("BALCONY", (left, y5 + 120), []),
    )


def _found(path):
    ex, content = extract_drawing(path), read_page(path)
    return ex, plan._labels_outside(ex, content)


def test_a_line_is_followed_from_a_text_to_what_it_names(hard):
    _, found = _found(hard)
    to = {label.text: label.to for label in found if label.text in ("TOILET", "D3", "BALCONY")}
    assert "S5" in to["TOILET"] and "S7" not in to["TOILET"]
    assert "O7" in to["D3"]
    assert to["BALCONY"] == ()
    assert pointers.names_to(found, "S5") == ["TOILET"]
    assert pointers.tags_to(found, "O7") == ["D3"]


def test_the_picture_holds_the_whole_text(hard):
    ex, found = _found(hard)
    asked = plan._asked(ex)
    boxes = {label.text: label.box for label in found if label.to}
    (tile,) = plan._tiles(asked, found)
    x0, y0, x1, y1 = tile.clip
    for box in boxes.values():
        assert x0 <= box[0] and y0 <= box[1] and box[2] <= x1 and box[3] <= y1
    # Without following the lines, both texts are left out: that is what this is for.
    (before,) = pictures.tiles(asked)
    assert all(box[0] < before.clip[0] for box in boxes.values())


def test_a_text_at_the_edge_is_shown_whole_or_not_at_all():
    shape = pictures.Shape("S1", (100, 100, 200, 200), True)  # its picture: 40 to 260
    half, far, inside = (250, 120, 290, 128), (300, 120, 330, 128), (210, 120, 240, 128)
    (tile,) = pictures.tiles([shape], None, [half, far, inside])
    assert tile.clip == (40, 40, 290 + pictures.TEXT_PT, 260)


def test_a_reading_the_line_confirms_is_checked(make, hard):
    app = make(plan=plan_answer([("Z1", "TOILET")], [("Q1", "door", "D3")]))
    app.upload(hard)
    found = _by_text(app.prepare())
    assert found["S5 is TOILET"]["verdict"] == "checked"
    assert "with a line to this space" in found["S5 is TOILET"]["reasons"][0]
    assert found["O7 is D3"]["verdict"] == "checked"
    assert "follow the line to its end" in app.fake.sent("plan")


def test_a_reading_the_line_does_not_confirm(make, hard):
    app = make(plan=plan_answer([("Z1", "BALCONY"), ("Z2", "TOILET")]))
    app.upload(hard)
    view = app.prepare()
    found = _by_text(view)
    # The line from TOILET runs to S5: given to S7, where PANTRY is written.
    assert found["S7 is TOILET"]["verdict"] == "conflict"
    assert found["S5 is BALCONY"]["verdict"] == "read_once"
    assert "no line from it to this space was found" in found["S5 is BALCONY"]["reasons"][0]


def test_a_name_in_an_empty_space_whose_line_runs_elsewhere_is_a_conflict(
    make, tmp_path, monkeypatch
):
    path = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
    at = _at(path)
    x7, y7 = at["S7"]
    right = max(x for x, _ in at.values()) + 90
    _beside(path, ("STORE", (right, y7 + 20), [(right - 2, y7 + 18), (x7 + 20, y7)]))
    app = make(plan=plan_answer([("Z1", "STORE")]))
    app.upload(path)
    found = _by_text(app.prepare())["S5 is STORE"]
    assert found["verdict"] == "conflict"
    assert "its line runs to S7, not here" in found["reasons"][0]


def test_what_the_ai_left_out_but_a_line_names_is_said(make, hard):
    app = make(plan=plan_answer([("Z1", None), ("Z2", "PANTRY")], [("Q1", "door", None)]))
    app.upload(hard)
    unread = " ".join(_step(app.prepare(), "plan")["unread"])
    assert "S5: the AI found no name for it, but a line on the drawing runs from TOILET" in unread
    assert "O7: the AI read no tag, but a line on the drawing runs from D3 to it" in unread


def test_a_wall_is_not_a_pointer(tmp_path, monkeypatch):
    # A text just outside a wall: the wall's own faces start beside it and end at openings.
    path = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
    g = extract_drawing(path).geometry
    wall = next(w for w in g.walls if not w.horizontal)
    _beside(path, ("LOBBY", (wall.bbox[0] - 26, wall.bbox[1] + 4), []))
    _, found = _found(path)
    assert [label.to for label in found if label.text == "LOBBY"] == [()]


def _applied(app, did):
    r = app.client.post(app.url(f"/drawings/{did}/apply"), json={"level": "GF", "replace": False})
    assert r.status_code == 200, r.text
    return r.json()


def _openings(model, tag):
    return {o["id"]: o["count"] for o in model["openings"] if o["type"] == tag}


def test_a_door_tagged_as_its_label_says_is_counted_once(make, hard):
    app = make(plan=plan_answer([("Z1", "TOILET")], [("Q1", "door", "D3")]))
    did = app.upload(hard)
    # Before anybody tags the door, the label keeps its count, to be placed by hand.
    before = _openings(_applied(app, did)["model"], "D3")
    assert before == {"GF-D3-UNPLACED": 1}
    app.decide([p for p in app.prepare()["run"]["proposals"] if p["value"]])
    r = app.client.post(app.url(f"/drawings/{did}/apply"), json={"level": "GF", "again": True})
    assert r.status_code == 200, r.text
    model = r.json()["model"]
    # The line runs from the label to the door: one D3, in its wall, with its rooms.
    assert _openings(model, "D3") == {"GF-D3": 1}
    door = next(o for o in model["openings"] if o["id"] == "GF-D3")
    assert door["wall"] and len(door["spaces"]) == 2


def test_a_label_without_a_line_to_the_door_is_kept_and_said(make, tmp_path, monkeypatch):
    path = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
    x7, y7 = _at(path)["O7"]
    _beside(path, ("D3", (x7 - 160, y7), []))
    app = make(plan=plan_answer([], [("Q1", "door", "D3")]))
    did = app.upload(path)
    app.decide([p for p in app.prepare()["run"]["proposals"] if p["value"]])
    applied = _applied(app, did)
    assert _openings(applied["model"], "D3") == {"GF-D3": 1, "GF-D3-UNPLACED": 1}
    notes = " ".join(applied["notes"])
    assert "delete GF-D3-UNPLACED, or they are counted twice" in notes


def test_a_room_named_as_its_label_says_is_measured_once(tmp_path, monkeypatch):
    path = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
    g = extract_drawing(path).geometry
    toilet = next(s for s in g.spaces if s.id == "S5")
    x5, y5 = _at(path)["S5"]
    left = min(s.bbox[0] for s in g.spaces) - 120
    size = f"{toilet.length_mm}X{toilet.breadth_mm}"
    line = [(left + 34, y5 + 6), (x5, y5)]
    _beside(path, ("TOILET", (left, y5), []), (size, (left, y5 + 8), line))
    loose = extract_drawing(path)
    at = [i for i, r in enumerate(loose.rooms) if r.name == "TOILET"]
    assert len(at) == 1 and at[0] not in {i for s in loose.geometry.spaces for i in s.labels}
    edit = NameSpace(id="E1", at=[list(toilet.point)], name="TOILET")
    placed = extract_drawing(path, edits=[edit]).geometry
    space = next(s for s in placed.spaces if s.id == "S5")
    assert (space.label, space.labels) == (at[0], at)
    # Named otherwise, the label is not this space's.
    other = NameSpace(id="E1", at=[list(toilet.point)], name="BATH")
    space = next(s for s in extract_drawing(path, edits=[other]).geometry.spaces if s.id == "S5")
    assert space.labels == []


def test_the_ai_check_does_not_ask_about_a_name_its_line_confirms(make, hard):
    app = make(plan=plan_answer([("Z1", "TOILET")], [("Q1", "door", "D3")]))
    did = app.upload(hard)
    app.decide([p for p in app.prepare()["run"]["proposals"] if p["value"]])
    app.model(levels=[{"id": "GF", "name": "Ground Floor", "plaster_height_mm": 3000}])
    r = app.client.post(app.url(f"/drawings/{did}/apply"), json={"level": "GF", "replace": False})
    assert r.status_code == 200, r.text
    plan_of = app.client.get(app.url("/check/plan")).json()
    (step,) = [s for s in plan_of["steps"] if s["kind"] == "check_names"]
    assert step["message"] == "Every name and tag on it stands in the drawing's own text."
    assert isinstance(app.fake, FakeClient)
