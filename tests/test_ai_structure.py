"""Phase 2 of the AI engine on structural drawings, through the app with a fake model: schedules the
drawing reader missed (an unusual heading, a schedule drawn as lines), their bars, and the marks of
members found without one. What is asked, how each answer is checked by code, and what accepting
does. All values invented; nothing reaches a network."""

import pytest

from buildmetric.ai.readers.common import PRICED
from buildmetric.ai.readers.tables import AGAIN
from buildmetric.model.notes import FROM_DRAWING
from tests.ai_fakes import write_on
from tests.drawing_builder import build_foundation_plan
from tests.test_ai_prepare import App


def footing(mark, size, depth, edge=None, bars=None, **kw):
    """A footing row as the AI transcribes it (text as printed)."""
    cells = dict.fromkeys(
        ("levels", "length", "breadth", "width", "diameter", "thickness", "slab_thickness")
    )
    return {
        **cells,
        "location": None,
        "mark": mark,
        "size": size,
        "depth": depth,
        "edge_depth": edge,
        "bars": [{"heading": "REINFORCEMENT", "text": bars}] if bars else [],
        "unsure": [],
        **kw,
    }


F1 = footing("F1", "1500 X 1500", "550", "300", "12 @ 150 C/C")
F2 = footing("F2", "2000 X 1800", "450", bars="16 @ 150 C/C")


def rows(*found, unit="mm"):
    return {"unit": unit, "rows": list(found)}


class Structural(App):
    def structural(self, path, **scale):
        did = self.upload(path)
        body = {"kind": "structural", **({"scale": scale} if scale else {})}
        r = self.client.post(self.url(f"/drawings/{did}/read"), json=body)
        assert r.status_code == 200, r.text
        return did

    def plan(self):
        return self.client.get(self.url("/ai/plan")).json()

    def entry(self, did):
        return next(d for d in self.client.get(self.url()).json()["meta"]["drawings"]
                    if d["id"] == did)  # fmt: skip


@pytest.fixture
def make(tmp_path):
    return lambda **answers: Structural(tmp_path, **answers)


def _of(view, kind):
    return {p["text"].split(":")[0]: p for p in view["run"]["proposals"] if p["kind"] == kind}


def _step(view, kind):
    return next(s for s in view["run"]["steps"] if s["kind"] == kind)


def test_a_schedule_under_an_unusual_heading_is_transcribed_and_checked(make, tmp_path):
    odd = footing("F2", "2000 X 1800", "430", bars="16 @ 150 C/C")
    app = make(structure=rows(F1, odd, footing("??", "1 X 1", "1")))
    did = app.structural(
        build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS")
    )
    plan = app.plan()
    (step,) = plan["steps"]
    assert (step["kind"], step["questions"]) == ("structure", 1)
    assert "FOOTING DETAILS" in step["sends"] and step["look"] is None
    view = app.prepare()
    assert app.fake.asked("structure") == 1
    assert 'headed "FOOTING DETAILS"' in app.fake.sent("structure")
    found = _of(view, "structure_row")
    f1, f2 = found["F1"], found["F2"]
    # F1: the PDF's own text has its numbers on its line, and the footings are drawn so.
    assert f1["verdict"] == "checked", f1["reasons"]
    assert f1["text"].startswith("F1: footing 1500 x 1500, depth 300 (overall 550) mm")
    assert any("F1 is drawn 1500 x 1500" in r for r in f1["reasons"])
    # F2 was read 430 deep; the drawing's text says 450 on its line.
    assert f2["verdict"] == "conflict"
    assert "Not on F2's line in the drawing's text: 430." in f2["reasons"]
    assert any("'??'" in u for u in _step(view, "structure")["unread"])
    # Accepted: kept with the drawing, read with it, and a hint that no F1 is in the model yet.
    done = app.decide([f1])["done"]
    assert done["accepted"] == [f1["key"]] and done["drawings"] == [did]
    assert "No footing marked F1 is in the model yet" in done["hints"][0]
    (kept,) = app.entry(did)["ai_rows"]
    assert kept["tag"] == "F1" and kept["cells"]["size"] == "1500 X 1500"
    assert kept["review_note"].startswith(f"{FROM_DRAWING}: check the footing schedule row F1")
    reading = app.client.get(app.url(f"/drawings/{did}")).json()["extraction"]
    rows_read = [r for s in reading["structural_schedules"] for r in s["footings"]]
    assert [(r["tag"], r["depth_mm"], r["total_depth_mm"]) for r in rows_read] == [("F1", 300, 550)]
    r = app.client.post(app.url(f"/drawings/{did}/apply"), json={"level": "FDN"})
    assert r.status_code == 200, r.text
    f1_type = next(t for t in app.model()["footing_types"] if t["tag"] == "F1")
    assert f1_type["provenance"] == "AI_INFERRED"
    assert f1_type["review_note"].startswith(FROM_DRAWING)
    # Asked again: answered from what was kept (no request); F1 is on the drawing already, the
    # conflict about F2 is still there to decide.
    again = app.prepare()
    assert app.fake.asked("structure") == 1
    assert set(_of(again, "structure_row")) == {"F2"}
    assert "1 row(s) are on the drawing already" in _step(again, "structure")["message"]


def test_rows_transcribed_from_one_revision_are_not_carried_to_the_next(make, tmp_path):
    app = make(structure=rows(F1, F2))
    path = build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS")
    did = app.structural(path)
    view = app.prepare()
    app.decide(list(_of(view, "structure_row").values()))
    assert len(app.entry(did)["ai_rows"]) == 2
    with path.open("rb") as file:
        r = app.client.post(app.url(f"/drawings/{did}/revision"), files={"file": ("r2.pdf", file)})
    assert r.status_code == 200, r.text
    assert r.json()["carried"]["ai_rows_dropped"] == 2
    assert app.entry(did)["ai_rows"] == []
    stale = {p["stale"] for p in app.view()["run"]["proposals"]}
    assert stale == {"the drawing has a new revision since"}


def test_a_schedule_drawn_as_lines_is_found_with_a_grid_and_read_twice(make, tmp_path):
    tables = {
        "tables": [
            {
                "kind": "footing_schedule",
                "heading": "FOOTING SCHEDULE",
                "first": "F1",
                "last": "G2",
            },
            # Read in full by the drawing reader: not asked about again.
            {"kind": "column_schedule", "heading": "COLUMN SCHEDULE", "first": "F2", "last": "G3"},
        ]
    }
    second = footing("F2", "2000 X 1800", "430", bars="16 @ 150 C/C")
    app = make(tables=tables, structure=[rows(F1, F2), rows(F1, second)])
    did = app.structural(build_foundation_plan(tmp_path / "fdn.pdf", footing_strokes=True))
    # The rest of the sheet has text, but nobody can tell here what the lines say: not prices, a
    # person must confirm.
    (step,) = app.plan()["steps"]
    assert (step["look"], step["questions"]) == ("needed", 0)
    app.client.put(app.url(f"/ai/scans/{did}"), json={"looked": True})
    (step,) = app.plan()["steps"]
    # One question to find the tables, two for each of at most four tables found.
    assert step["questions"] == 9 and "our grid" in step["sends"]
    view = app.prepare()
    assert (app.fake.asked("tables"), app.fake.asked("structure")) == (1, 2)
    assert AGAIN.strip() in app.fake.questions[-1].parts[0]
    found = _of(view, "structure_row")
    assert found["F1"]["verdict"] == "checked"  # alike twice, and drawn 1500 x 1500
    assert "Read twice, from two pictures, alike." in found["F1"]["reasons"]
    assert found["F2"]["verdict"] == "conflict"
    assert "Read twice, differently: depth '450' / '430'." in found["F2"]["reasons"]


def test_bars_and_sizes_are_parsed_by_buildmetric_and_doubts_flagged(make, tmp_path):
    odd = footing("F1", "150 X 150", "550", "300", "4-15Ø")
    app = make(structure=rows(odd, F2))
    app.structural(build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS"))
    f1 = _of(app.prepare(), "structure_row")["F1"]
    assert f1["verdict"] == "conflict"
    reasons = " ".join(f1["reasons"])
    assert "A length of 150 mm is unlikely for a footing." in reasons
    assert "15 mm is not an IS 1786 nominal bar size" in reasons
    assert "F1 is drawn 1500 x 1500" in reasons  # the drawing says otherwise too


def test_marks_of_members_without_one_are_proposed_and_accepted_as_edits(make, tmp_path):
    members = {
        "members": [
            {"id": "Z1", "mark": "F2", "unsure": False},
            {"id": "Z2", "mark": "C1", "unsure": False},
        ]
    }
    app = make(members=members)
    did = app.structural(build_foundation_plan(tmp_path / "fdn.pdf", unmarked=("F2",)))
    (step,) = app.plan()["steps"]
    assert (step["kind"], step["questions"]) == ("members", 1)
    assert "2 member(s) without a mark" in step["sends"]
    view = app.prepare()
    assert "Z labels are footings" in app.fake.sent("members")
    found = {p["targets"][0]: p for p in view["run"]["proposals"]}
    top, bottom = found["FG1"], found["FG4"]
    assert top["text"] == "FG1 is footing F2" and top["verdict"] == "read_once"
    assert "Its drawn size, 1800 x 2000, suits F2 (1800 x 2000)." in top["reasons"]
    assert bottom["verdict"] == "conflict"
    assert "C1 reads as a column mark, and this is a footing." in bottom["reasons"]
    done = app.decide([top])["done"]
    assert done["drawings"] == [did]
    (edit,) = app.entry(did)["edits"]
    assert (edit["action"], edit["element"], edit["tag"]) == ("tag_structure", "footing", "F2")
    assert edit["review_note"] == f"{FROM_DRAWING}: check the mark"
    reading = app.client.get(app.url(f"/drawings/{did}")).json()["extraction"]
    fg1 = next(f for f in reading["structure"]["footings"] if f["id"] == "FG1")
    assert (fg1["tag"], fg1["review_note"]) == ("F2", edit["review_note"])
    app.client.post(app.url(f"/drawings/{did}/apply"), json={"level": "FDN"})
    f2 = next(f for f in app.model()["footings"] if f["type"] == "F2")
    assert (f2["count"], f2["review_note"]) == (1, edit["review_note"])
    # Accepted twice: nothing more is done.
    assert app.decide([top])["done"]["accepted"] == []
    assert len(app.entry(did)["edits"]) == 1
    # A member a person marked by hand meanwhile is left as they marked it.
    at = bottom["value"]["at"]
    hand = {"action": "tag_structure", "element": "footing", "at": [at], "tag": "F4"}
    assert app.client.post(app.url(f"/drawings/{did}/edits"), json=hand).status_code == 200
    (refused,) = app.decide([bottom])["done"]["refused"]
    assert refused["why"] == "it is marked F4 now"


def test_sizes_without_foot_marks_on_a_feet_and_inches_schedule_are_not_trusted(make, tmp_path):
    app = make(structure=rows(F1, unit="ft_in"))
    app.structural(build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS"))
    f1 = _of(app.prepare(), "structure_row")["F1"]
    assert f1["verdict"] == "conflict"
    assert any(r.startswith("Printed in feet and inches, but its sizes have no foot") for r in
               f1["reasons"])  # fmt: skip


def test_a_structural_sheet_with_rates_and_amounts_is_never_sent(make, tmp_path):
    path = build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS")
    write_on(
        path,
        [(60, 800, "ITEM   QTY   RATE   AMOUNT", 8), (60, 812, "PCC 12.50 4500.00 56250.00", 8)],
    )
    app = make()
    app.structural(path)
    view = app.prepare()
    assert app.fake.questions == []
    assert _step(view, "structure")["message"] == PRICED
