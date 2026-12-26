"""Applying a drawing replaces only the entries read from that drawing before: another drawing's
entries on the same level stay (a schedule on a sheet of its own, one wing of a floor, a slab
layout after a footing layout), and the question asked first says what is replaced and what stays.
"""

from decimal import Decimal

import pytest

from buildmetric.app.routes.common import drawing_places
from buildmetric.app.store import starter_model
from buildmetric.drawing import DraftConflict, apply_extraction, extract_drawing
from buildmetric.drawing.draft_structure import apply_structure
from buildmetric.samples import plan
from tests import drawing_builder
from tests.test_checker import Project, of

FLOOR_KEYS = ("rooms", "openings", "walls", "external_faces")
#: Page points round each plan of ``build_floor_plan(plans=2)``.
WING_A = [30, 160, 640, 580]
WING_B = [30, 600, 640, 1020]


@pytest.fixture
def sample(tmp_path):
    """The sample project (synthetic): its floor plan applied to GF, and completed."""
    p = Project(tmp_path)
    p.pid = p.client.post("/api/samples/project").json()["id"]
    p.did = p.store.meta(p.pid)["drawings"][0]["id"]
    return p


def _apply(p, did, level="GF", **options):
    return p.client.post(p.url(f"/drawings/{did}/apply"), json={"level": level, **options})


def _totals(p):
    r = p.client.post(p.url("/takeoff"))
    assert r.status_code == 200, r.text
    return {i["code"]: Decimal(i["total"]) for i in r.json()["items"]}


def _on(model, level="GF", keys=FLOOR_KEYS):
    return {key: [e for e in model.get(key) or [] if e["level"] == level] for key in keys}


# -- a schedule on a sheet of its own ------------------------------------------------------------


@pytest.mark.parametrize("replace", [False, True])
def test_a_schedule_sheet_applied_to_a_floor_leaves_the_floor(sample, tmp_path, replace):
    """The reproduction: the same six types on a sheet of their own, and a seventh. The floor's
    29 entries (rooms, openings, walls, a face) used to be deleted."""
    before, totals = sample.model(), _totals(sample)
    rows = [*plan.SCHEDULE, ("D4", "1200X2100", "-", "2100")]
    sheet = sample.upload(drawing_builder.build_schedule_sheet(tmp_path / "schedule.pdf", rows))
    r = _apply(sample, sheet, replace=replace)
    assert r.status_code == 200, r.text  # nothing is replaced, so nothing is asked
    after = sample.model()
    assert _on(after) == _on(before)
    assert sum(len(v) for v in _on(after).values()) == 29
    assert [t["tag"] for t in after["opening_types"]] == ["D1", "D2", "D3", "W1", "W2", "V1", "D4"]
    assert _totals(sample) == totals
    assert not any("Replaced" in n for n in r.json()["notes"])
    # The floor's entries are still known by the plan they were read from.
    evidence = sample.client.get(sample.url("/evidence")).json()
    assert {evidence[e["id"]]["drawing"] for e in _on(after)["walls"]} == {sample.did}


def test_a_schedule_sheet_replaces_nothing_whoever_read_the_floor(tmp_path):
    """Called directly, with no record of which drawing gave what."""
    floor = extract_drawing(drawing_builder.build_floor_plan(tmp_path / "gf.pdf"))
    model = apply_extraction(starter_model("Synthetic"), floor, "GF").model
    sheet = extract_drawing(drawing_builder.build_schedule_sheet(tmp_path / "schedule.pdf"))
    for replace in (False, True):
        after = apply_extraction(model, sheet, "GF", replace=replace).model
        assert _on(after) == _on(model)


# -- one floor on several drawings ---------------------------------------------------------------


@pytest.fixture
def wings(tmp_path):
    """Two plans on one sheet, each cropped out and applied to GF: a floor in two parts."""
    p = Project(tmp_path)
    path = drawing_builder.build_floor_plan(tmp_path / "wings.pdf", plans=2)
    p.a = p.upload(path)
    p.b = p.client.post(p.url(f"/drawings/{p.a}/copy")).json()["entry"]["id"]
    for did, region in ((p.a, WING_A), (p.b, WING_B)):
        r = p.client.post(p.url(f"/drawings/{did}/read"), json={"region": region})
        assert r.status_code == 200, r.text
    return p


def _by_drawing(p, did):
    """The GF entries read from a drawing, by the places kept with the project."""
    evidence = p.store.evidence(p.pid)
    return {
        e["id"]: e
        for entries in _on(p.model()).values()
        for e in entries
        if evidence[e["id"]]["drawing"] == did
    }


def test_the_second_wing_is_added_beside_the_first(wings):
    model = wings.apply(wings.a)
    for room in model["rooms"]:
        room["finishes"] = {"flooring": "vitrified"}
    wings.put(model)
    first = _by_drawing(wings, wings.a)
    r = _apply(wings, wings.b)
    # Asked first, saying what happens: nothing is replaced, and what to do with a new issue.
    assert r.status_code == 409
    said = r.json()["detail"]
    assert said.startswith("Level GF already has 29 entries (rooms, openings, walls, external ")
    assert "read from wings.pdf, page 1" in said and "stay" in said
    assert "revision" in said and "replace" not in said.lower()
    r = _apply(wings, wings.b, replace=True)
    assert r.status_code == 200, r.text
    assert _by_drawing(wings, wings.a) == first  # to the last field, its finishes too
    second = _by_drawing(wings, wings.b)
    assert len(second) == 29 and not set(second) & set(first)
    names = [r["name"] for r in wings.model()["rooms"]]
    assert "ROOM" in names and "HALL" in names


def test_a_wing_applied_again_replaces_only_itself(wings):
    wings.apply(wings.a)
    wings.apply(wings.b, replace=True)
    first, second = _by_drawing(wings, wings.a), _by_drawing(wings, wings.b)
    r = _apply(wings, wings.a)
    assert r.status_code == 409
    said = r.json()["detail"]
    assert "Applying again replaces the 29 read from this drawing" in said
    assert "The 29 read from wings.pdf, page 1 stay as they are" in said
    # Neither way of applying again touches the other wing, or gives an entry another id.
    for options in ({"replace": True}, {"again": True}):
        for did in (wings.a, wings.b):
            r = _apply(wings, did, **options)
            assert r.status_code == 200, r.text
            assert _by_drawing(wings, wings.a) == first
            assert _by_drawing(wings, wings.b) == second


def test_the_check_finds_a_floor_drawn_twice(sample, tmp_path):
    """A new issue uploaded as a drawing of its own, not as a revision: both stay, so the floor
    is measured twice, and the check says so."""
    assert of(sample.check(), "DRAWN_ON_TWO_DRAWINGS") == []
    before = _totals(sample)
    path = tmp_path / "gf-R1.pdf"
    path.write_bytes(plan.sample_plan_pdf())
    other = sample.upload(path)
    model = sample.apply(other, replace=True)
    for room in model["rooms"]:
        room.setdefault("name", "ROOM")
    (found,) = of(sample.check(), "DRAWN_ON_TWO_DRAWINGS")
    assert found["severity"] == "check" and found["drawing"] == other
    assert found["text"].startswith("6 room entries on GF are drawn on both ")
    assert "gf-R1.pdf, page 1" in found["text"]
    assert any("revision" in reason for reason in found["reasons"])
    # Six entries, one of them two bedrooms alike: seven places; and the six they repeat.
    assert len(found["boxes"]) == 7 and len(found["targets"]) == 12
    assert before  # the takeoff before it was complete


def test_two_wings_are_not_a_floor_drawn_twice(wings):
    """Cropped out of one page: each part of the page is a place of its own."""
    wings.apply(wings.a)
    wings.apply(wings.b, replace=True)
    assert of(wings.check(), "DRAWN_ON_TWO_DRAWINGS") == []


# -- entries whose drawing is not known ----------------------------------------------------------


def _delete(p, did, **params):
    return p.client.delete(p.url(f"/drawings/{did}"), params=params)


def test_deleting_a_drawing_that_gave_entries_asks_first(sample):
    evidence = sample.client.get(sample.url("/evidence")).json()
    r = _delete(sample, sample.did)
    assert r.status_code == 409
    said = r.json()["detail"]
    # The floor's 29 entries (rooms, openings, walls, a face) and the schedule's six types.
    assert "29 on GF" in said and "6 type(s)" in said and "revision" in said
    assert sample.client.get(sample.url("/evidence")).json() == evidence  # nothing is deleted
    assert sample.store.meta(sample.pid)["drawings"]


def test_a_drawing_that_gave_nothing_is_deleted_at_once(sample, tmp_path):
    other = sample.upload(drawing_builder.build_floor_plan(tmp_path / "ff.pdf"))
    assert _delete(sample, other).status_code == 204
    assert of(sample.check(), "DRAWING_DELETED") == []


def test_entries_of_a_deleted_drawing_are_found_by_the_check(sample, tmp_path):
    """They are still measured, but nothing shows their place any more: it used to go unsaid."""
    before, totals = sample.model(), _totals(sample)
    title = sample.store.drawing_entry(sample.pid, sample.did)["filename"]
    assert of(sample.check(), "DRAWING_DELETED") == []
    assert _delete(sample, sample.did, confirm=True).status_code == 204
    assert sample.model() == before and _totals(sample) == totals
    (found,) = of(sample.check(), "DRAWING_DELETED")
    assert found["severity"] == "check"
    assert found["text"].startswith(f"Entries read from {title}, page 1, deleted on 20")
    assert ": 29 on GF and 6 type(s). " in found["text"]
    assert set(found["targets"]) == {
        *(e["id"] for entries in _on(before).values() for e in entries),
        *(t["tag"] for t in before["opening_types"]),
    }
    # No place on a drawing is offered for them, and the Trace says where they came from.
    assert sample.client.get(sample.url("/evidence")).json() == {}
    places = drawing_places(sample.store, sample.pid)
    assert places[before["rooms"][0]["id"]] == f"{title}, page 1 (deleted since)"
    # The drawing uploaded and applied again: they have their places back.
    path = tmp_path / "gf.pdf"
    path.write_bytes(plan.sample_plan_pdf())
    assert _apply(sample, sample.upload(path), replace=True).status_code == 200
    assert of(sample.check(), "DRAWING_DELETED") == []


def test_entries_read_from_a_drawing_not_recorded_are_found_by_the_check(sample):
    """Deleted before that was kept, or a model file drafted elsewhere."""
    assert of(sample.check(), "DRAWING_NOT_RECORDED") == []
    sample.store.save_evidence(sample.pid, {})
    (found,) = of(sample.check(), "DRAWING_NOT_RECORDED")
    assert found["severity"] == "check" and "project's: 29 on GF. " in found["text"]
    # Entries typed by hand were read from no drawing.
    model = sample.model()
    for entries in _on(model).values():
        for entry in entries:
            entry["provenance"] = "USER_INPUT"
    sample.put(model)
    assert of(sample.check(), "DRAWING_NOT_RECORDED") == []


def test_entries_of_a_deleted_drawing_are_replaced_after_asking(sample, tmp_path):
    """Delete the old issue, upload the new one, apply: the level is not doubled. Values set by
    hand are kept, and the question says whose entries go."""
    before, totals = sample.model(), _totals(sample)
    assert _delete(sample, sample.did, confirm=True).status_code == 204
    path = tmp_path / "gf-R1.pdf"
    path.write_bytes(plan.sample_plan_pdf())
    new = sample.upload(path)
    r = _apply(sample, new)
    assert r.status_code == 409
    said = r.json()["detail"]
    assert "29" in said and "a drawing that is not recorded" in said and "replaces" in said
    # Never in one click: the person is asked.
    assert _apply(sample, new, again=True).status_code == 409
    r = _apply(sample, new, replace=True)
    assert r.status_code == 200, r.text
    after = sample.model()
    ids = {key: sorted(e["id"] for e in entries) for key, entries in _on(before).items()}
    assert {key: sorted(e["id"] for e in v) for key, v in _on(after).items()} == ids
    assert _totals(sample) == totals


def test_a_schedule_sheet_leaves_entries_whose_drawing_is_not_recorded(sample, tmp_path):
    before = sample.model()
    sample.store.save_evidence(sample.pid, {})  # a project from before places were kept
    sheet = sample.upload(drawing_builder.build_schedule_sheet(tmp_path / "schedule.pdf"))
    assert _apply(sample, sheet, replace=True).status_code == 200
    assert _on(sample.model()) == _on(before)


def test_a_face_an_elevation_was_applied_to_is_still_the_plans(sample):
    """A face read from the plan whose place came from an elevation: the plan replaces it, so
    the outside is not measured twice."""
    evidence = sample.store.evidence(sample.pid)
    elevation = sample.store.add_drawing(sample.pid, "elev.pdf", b"%PDF-", kind="elevation")
    faces = [f["id"] for f in sample.model()["external_faces"] if f["id"] in evidence]
    for face in faces:
        evidence[face] = {"drawing": elevation, "page": 0, "boxes": [[1, 1, 2, 2]]}
    sample.store.save_evidence(sample.pid, evidence)
    before = _on(sample.model())["external_faces"]
    r = _apply(sample, sample.did, replace=True)
    assert r.status_code == 200, r.text
    assert len(_on(sample.model())["external_faces"]) == len(before)


# -- structural drawings -------------------------------------------------------------------------


@pytest.fixture
def frame(tmp_path):
    """A foundation layout (footings, columns) and a framing plan (columns, beams, slabs)."""
    p = Project(tmp_path)
    p.fdn = p.upload(drawing_builder.build_foundation_plan(tmp_path / "fdn.pdf"))
    p.ff = p.upload(drawing_builder.build_framing_plan(tmp_path / "ff.pdf"))
    for did in (p.fdn, p.ff):
        r = p.client.post(p.url(f"/drawings/{did}/read"), json={"kind": "structural"})
        assert r.status_code == 200, r.text
    return p


MEMBER_KEYS = ("footings", "columns", "frame_beams", "slabs")


def test_a_framing_plan_leaves_the_footings_of_the_same_level(frame):
    r = _apply(frame, frame.fdn, "L1")
    assert r.status_code == 200, r.text
    first = _on(frame.model(), "L1", MEMBER_KEYS)
    assert first["footings"] and first["columns"]
    # Beams and slabs only: nothing of the kind is there, so nothing can be drawn twice.
    r = _apply(frame, frame.ff, "L1", columns_level="")
    assert r.status_code == 200, r.text
    assert any("Kept the structural members of other drawings" in n for n in r.json()["notes"])
    both = _on(frame.model(), "L1", MEMBER_KEYS)
    assert (both["footings"], both["columns"]) == (first["footings"], first["columns"])
    assert both["frame_beams"] and both["slabs"]
    # The foundation layout applied again: the beams and slabs stay.
    assert _apply(frame, frame.fdn, "L1", replace=True).status_code == 200
    again = _on(frame.model(), "L1", MEMBER_KEYS)
    assert (again["frame_beams"], again["slabs"]) == (both["frame_beams"], both["slabs"])


def test_columns_on_two_drawings_of_one_level_are_asked_about(frame):
    """The framing plan shows the columns too: added beside the layout's, once a person says so."""
    assert _apply(frame, frame.fdn, "L1").status_code == 200
    first = _on(frame.model(), "L1", MEMBER_KEYS)
    r = _apply(frame, frame.ff, "L1", columns_level="L1")
    assert r.status_code == 409
    said = r.json()["detail"]
    assert "structural member(s) read from fdn.pdf, page 1" in said and "They stay" in said
    assert "replace" not in said.lower() and "revision" in said
    assert _apply(frame, frame.ff, "L1", columns_level="L1", replace=True).status_code == 200
    both = _on(frame.model(), "L1", MEMBER_KEYS)
    assert both["footings"] == first["footings"]
    assert [c for c in both["columns"] if c in first["columns"]] == first["columns"]
    assert len(both["columns"]) > len(first["columns"])


def test_bar_groups_of_another_level_stay(frame):
    """A framing plan for two floors: applying it to the second one, or to one of them again,
    used to delete the bar groups drafted on the other."""
    assert _apply(frame, frame.ff, "FF", columns_level="").status_code == 200
    first = [g for g in frame.model()["bar_groups"] if g["level"] == "FF"]
    assert first
    assert _apply(frame, frame.ff, "SF", columns_level="").status_code == 200
    groups = frame.model()["bar_groups"]
    assert [g for g in groups if g["level"] == "FF"] == first
    second = [g for g in groups if g["level"] == "SF"]
    assert len(second) == len(first)
    assert _apply(frame, frame.ff, "FF", columns_level="", replace=True).status_code == 200
    groups = frame.model()["bar_groups"]
    assert [g for g in groups if g["level"] == "SF"] == second
    assert len(groups) == 2 * len(first)


def test_bars_drafted_from_another_drawing_are_not_drafted_twice(frame, tmp_path):
    """The same schedules on a second drawing: its bars are for members that have bar groups
    from the first, which stay; a note says which."""
    assert _apply(frame, frame.fdn, "FDN").status_code == 200
    first = frame.model()["bar_groups"]
    other = frame.upload(drawing_builder.build_foundation_plan(tmp_path / "fdn2.pdf"))
    frame.client.post(frame.url(f"/drawings/{other}/read"), json={"kind": "structural"})
    r = _apply(frame, other, "FDN", replace=True)
    assert r.status_code == 200, r.text
    groups = r.json()["model"]["bar_groups"]
    assert [g for g in groups if g["id"] in {x["id"] for x in first}] == first
    # The second drawing's own footings and columns (added beside) get theirs; nobody's twice.
    marks = [(g["member"], g["mark"]) for g in groups]
    assert len(marks) == len(set(marks))
    assert any("fdn.pdf, page 1" in n and "bar group" in n.lower() for n in r.json()["notes"])
    # No grid lines on these two to set them over one another: found by their marks and counts.
    found = of(frame.check(), "DRAWN_ON_TWO_DRAWINGS")
    assert [f["text"].split(" on FDN ")[0] for f in found] == [
        "2 footing entries",
        "2 column entries",
    ]
    assert {f["drawing"] for f in found} == {other}
    assert all("written alike on both fdn.pdf, page 1 and fdn2.pdf" in f["text"] for f in found)


def test_the_message_without_a_record_of_drawings_is_the_old_one(tmp_path):
    ex = extract_drawing(
        drawing_builder.build_foundation_plan(tmp_path / "fdn.pdf"), kind="structural"
    )
    first = apply_structure(starter_model("Synthetic"), ex, "FDN")
    with pytest.raises(DraftConflict, match=r"member\(s\) read from a drawing and 5 bar group"):
        apply_structure(first.model, ex, "FDN")
