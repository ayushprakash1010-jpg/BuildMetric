"""Revisions and the quantities already in the model: a drawing applied to several levels is out
of date on each of them until it is applied there again, and a schedule that says another size
than the model's opening type is found by the check, for a person to choose. All synthetic."""

from decimal import Decimal

import pytest

from buildmetric.samples import plan
from tests import drawing_builder
from tests.test_checker import Project, of
from tests.test_drawing_ownership import _apply

STALE = "DRAWING_CHANGED_SINCE_APPLIED"
SIZES = "SCHEDULE_SIZE_DIFFERS"


@pytest.fixture
def typical(tmp_path):
    """The sample plan as a typical floor: applied to GF (completed), FF and SF."""
    p = Project(tmp_path)
    p.pid = p.client.post("/api/samples/project").json()["id"]
    p.did = p.store.meta(p.pid)["drawings"][0]["id"]
    model = p.model()
    ground = model["levels"][0]
    for level, name in (("FF", "First floor"), ("SF", "Second floor")):
        model["levels"].append({**ground, "id": level, "name": name})
    p.put(model)
    for level in ("FF", "SF"):
        assert _apply(p, p.did, level).status_code == 200
    return p


def _revise(p, monkeypatch, **changes):
    """The sample plan drawn again with ``changes`` (its module's tables), as a revision."""
    for name, value in changes.items():
        monkeypatch.setattr(plan, name, value)
    r = p.client.post(
        p.url(f"/drawings/{p.did}/revision"),
        files={"file": ("plan-R1.pdf", plan.sample_plan_pdf(), "application/pdf")},
    )
    assert r.status_code == 200, r.text
    return r.json()


def _moved_wall():
    """The partition beside STORE moved 600 mm: STORE is 5100 long, not 5700."""
    rooms = [
        (name, {"5700X3000": "5100X3000"}.get(size, size), at)
        if name == "STORE"
        else (name, "4200X3000" if size == "3600X3000" else size, at)
        for name, size, at in plan.ROOMS
    ]
    return {"WALLS": [*plan.WALLS[:-1], (6345, 5690, 6460, 8690)], "ROOMS": rooms}


def _window(size, lintel="2400"):
    """The schedule with window W1 of another size."""
    return {
        "SCHEDULE": [
            (tag, size if tag == "W1" else s, sill, lintel if tag == "W1" else top)
            for tag, s, sill, top in plan.SCHEDULE
        ]
    }


def _stores(p):
    return {r["level"]: r["length_mm"] for r in p.model()["rooms"] if r["name"] == "STORE"}


def _fix(p, finding, index=0):
    x = finding["fixes"][index]
    body = {"key": finding["key"], "action": x["action"], "value": x["value"]}
    return p.client.post(p.url("/check/fix"), json=body)


# -- every level a drawing is applied to ---------------------------------------------------------


def test_a_revised_typical_floor_is_out_of_date_on_every_level(typical, monkeypatch):
    """The reproduction: the one-click fix brought SF to 5100, GF and FF stayed 5700 and the
    check fell silent."""
    assert of(typical.check(), STALE) == []
    carried = _revise(typical, monkeypatch, **_moved_wall())["carried"]
    assert carried["levels"] == ["GF", "FF", "SF"]
    found = of(typical.check(), STALE)
    assert [f["text"].split(" (")[0] for f in found] == [
        f"plan-R1.pdf, page 1 was read again since it was applied to {level}"
        for level in ("GF", "FF", "SF")
    ]
    assert [[(x["label"], x["value"]) for x in f["fixes"]] for f in found] == [
        [(f"Apply again to {level}", level)] for level in ("GF", "FF", "SF")
    ]
    assert len({f["key"] for f in found}) == 3  # each set aside or fixed on its own
    assert _stores(typical) == {"GF": 5700, "FF": 5700, "SF": 5700}

    # Applied again to one level: the other two are still named, until each is applied.
    assert _fix(typical, found[1]).status_code == 200
    assert _stores(typical) == {"GF": 5700, "FF": 5100, "SF": 5700}
    left = of(typical.check(), STALE)
    assert [f["fixes"][0]["value"] for f in left] == ["GF", "SF"]
    assert [f["key"] for f in left] == [found[0]["key"], found[2]["key"]]
    for finding in left:
        assert _fix(typical, finding).status_code == 200
    assert _stores(typical) == {"GF": 5100, "FF": 5100, "SF": 5100}
    assert of(typical.check(), STALE) == []


def test_setting_one_level_aside_leaves_the_others_open(typical, monkeypatch):
    _revise(typical, monkeypatch, **_moved_wall())
    first = of(typical.check(), STALE)[0]
    r = typical.seen([first], note="GF is built as the first issue shows")
    assert r.status_code == 200, r.text
    assert [f["seen"] is not None and bool(f["seen"]) for f in of(r.json(), STALE)] == [
        True,
        False,
        False,
    ]


def test_levels_applied_before_each_was_recorded_are_found_by_what_was_read_there(
    typical, monkeypatch
):
    """An older project knows only the last level a drawing was applied to; the entries of the
    others still say which drawing they came from."""
    entry = typical.store.drawing_entry(typical.pid, typical.did)
    assert entry["applied"]["level"] == "SF"
    typical.store.update_drawing(typical.pid, typical.did, applied_also=None)
    # As it was read: what GF and FF were applied from is not known, and said so.
    view = typical.check()
    assert of(view, STALE) == []
    assert any(
        "applied before BuildMetric kept a record" in x and "GF, FF" in x
        for x in view["not_checked"]
    )
    _revise(typical, monkeypatch, **_moved_wall())
    found = of(typical.check(), STALE)
    assert [f["fixes"][0]["value"] for f in found] == ["GF", "FF", "SF"]
    # The last level applied again: the older ones stay out of date, and are still found.
    assert _fix(typical, found[2]).status_code == 200
    left = of(typical.check(), STALE)
    assert [f["fixes"][0]["value"] for f in left] == ["GF", "FF"]
    for finding in left:
        assert _fix(typical, finding).status_code == 200
    assert _stores(typical) == {"GF": 5100, "FF": 5100, "SF": 5100}
    assert of(typical.check(), STALE) == []


def test_a_level_taken_out_of_the_model_is_not_asked_for(typical, monkeypatch):
    model = typical.model()
    model["levels"] = [lv for lv in model["levels"] if lv["id"] != "FF"]
    for key in ("rooms", "openings", "walls", "external_faces"):
        model[key] = [e for e in model[key] if e["level"] != "FF"]
    typical.put(model)
    _revise(typical, monkeypatch, **_moved_wall())
    assert [f["fixes"][0]["value"] for f in of(typical.check(), STALE)] == ["GF", "SF"]


def _undo(p):
    newest = p.client.get(p.url("/history")).json()[0]["id"]
    r = p.client.post(p.url(f"/history/{newest}/restore?undo=true"))
    assert r.status_code == 200, r.text
    return r.json()


def test_undoing_an_application_undoes_what_is_recorded_of_it(typical, monkeypatch):
    """The model went back to the earlier reading while the drawing stayed recorded as applied
    with the newer one: the check took FF as up to date with a room of the wrong size."""
    _revise(typical, monkeypatch, **_moved_wall())
    before = typical.client.get(typical.url("/evidence")).json()
    ff = of(typical.check(), STALE)[1]
    assert _fix(typical, ff).status_code == 200
    assert _stores(typical)["FF"] == 5100
    assert [f["fixes"][0]["value"] for f in of(typical.check(), STALE)] == ["GF", "SF"]
    answer = _undo(typical)
    assert _stores(typical)["FF"] == 5700
    view = typical.check()
    assert [f["fixes"][0]["value"] for f in of(view, STALE)] == ["GF", "FF", "SF"]
    # Every entry has its place on the drawing again, the room of the earlier size too.
    assert typical.client.get(typical.url("/evidence")).json() == before
    assert of(view, "DRAWING_NOT_RECORDED") == []
    assert answer["meta"]["drawings"] == typical.store.meta(typical.pid)["drawings"]
    # Undone once more: applied, and up to date on FF.
    _undo(typical)
    assert _stores(typical)["FF"] == 5100
    assert [f["fixes"][0]["value"] for f in of(typical.check(), STALE)] == ["GF", "SF"]


def test_undoing_the_first_application_leaves_a_drawing_not_applied(tmp_path):
    p = Project(tmp_path)
    did = p.upload(drawing_builder.build_floor_plan(tmp_path / "gf.pdf"))
    assert _apply(p, did).status_code == 200
    assert of(p.check(), "DRAWING_NOT_APPLIED") == []
    _undo(p)
    entry = p.store.drawing_entry(p.pid, did)
    assert "applied" not in entry and "level" not in entry
    assert len(of(p.check(), "DRAWING_NOT_APPLIED")) == 1


def test_a_version_from_before_a_drawing_was_deleted_says_so(typical):
    title = typical.store.drawing_entry(typical.pid, typical.did)["filename"]
    r = typical.client.delete(typical.url(f"/drawings/{typical.did}"), params={"confirm": True})
    assert r.status_code == 204
    _undo(typical)  # SF not applied yet, the drawing still there then
    (found,) = of(typical.check(), "DRAWING_DELETED")
    assert found["text"].startswith(f"Entries read from {title}, page 1, deleted on 20")
    assert of(typical.check(), "DRAWING_NOT_RECORDED") == []


def test_a_version_kept_before_places_were_is_restored_as_it_was(typical):
    folder = f"projects/{typical.pid}/history"
    for info in typical.store.docs.files(folder):
        if info.name.endswith(".json"):
            typical.store.docs.delete(f"{folder}/{info.name}")
    entry = typical.store.drawing_entry(typical.pid, typical.did)
    _undo(typical)
    assert typical.store.drawing_entry(typical.pid, typical.did) == entry


def test_a_level_with_nothing_left_of_a_drawing_is_said_to_be(typical, monkeypatch):
    """Applied to SF by mistake and taken out again by hand."""
    model = typical.model()
    for key, entries in model.items():
        if isinstance(entries, list):
            model[key] = [e for e in entries if e.get("level") != "SF"]
    typical.put(model)
    assert "SF" not in {r["level"] for r in typical.model()["rooms"]}
    _revise(typical, monkeypatch, **_moved_wall())
    view = typical.check()
    assert [f["fixes"][0]["value"] for f in of(view, STALE)] == ["GF", "FF"]
    assert any("applied to SF" in x and "none of" in x for x in view["not_checked"])


def test_a_structural_plan_is_applied_again_to_each_level_as_it_was(tmp_path):
    """Its columns go to another level on each floor: each is applied again with its own."""
    p = Project(tmp_path)
    did = p.upload(drawing_builder.build_framing_plan(tmp_path / "typ.pdf"))
    p.client.post(p.url(f"/drawings/{did}/read"), json={"kind": "structural"})
    for level, columns, bars in (("FF", "GF", True), ("SF", "", False)):
        r = _apply(p, did, level, columns_level=columns, bars=bars)
        assert r.status_code == 200, r.text
    before = p.model()
    entry = p.store.drawing_entry(p.pid, did)
    old = {**entry["applied"], "reading": "old"}
    also = {k: {**v, "reading": "old"} for k, v in entry["applied_also"].items()}
    p.store.update_drawing(p.pid, did, applied=old, applied_also=also)
    found = of(p.check(), STALE)
    assert [f["fixes"][0]["value"] for f in found] == ["FF", "SF"]
    for finding in found:
        r = _fix(p, finding)
        assert r.status_code == 200, r.text
    after = p.model()
    assert {c["level"] for c in after["columns"]} == {"GF"}  # none on SF, none lost on GF
    for key in ("columns", "frame_beams", "slabs", "bar_groups"):
        assert sorted(e["id"] for e in after[key]) == sorted(e["id"] for e in before[key]), key
    assert {g["level"] for g in after["bar_groups"]} == {"FF"}  # SF without bars, as before
    assert of(p.check(), STALE) == []


def test_the_columns_a_framing_plan_gave_its_own_level_are_applied_again(tmp_path):
    """Applied to the ground floor with the columns' level left to the drawing: they went there.
    With a column typed on another level since, the plan was taken for the one of the floor above
    when it was applied again, and its columns stayed as they were, unsaid."""
    p = Project(tmp_path)
    did = p.upload(drawing_builder.build_framing_plan(tmp_path / "gf.pdf"))
    p.client.post(p.url(f"/drawings/{did}/read"), json={"kind": "structural"})
    assert _apply(p, did, "GF").status_code == 200
    model = p.model()
    (columns,) = [c for c in model["columns"] if c["level"] == "GF"]
    columns["count"] = columns["as_read"]["count"] = 5  # as an earlier reading had it
    model["levels"].append({"id": "FF", "name": "First floor"})
    model["columns"].append({"id": "typed", "level": "FF", "type": "C1", "count": 4})
    p.put(model)
    entry = p.store.drawing_entry(p.pid, did)
    p.store.update_drawing(p.pid, did, applied={**entry["applied"], "reading": "old"})
    (finding,) = of(p.check(), STALE)
    assert _fix(p, finding).status_code == 200
    assert {c["id"]: c["count"] for c in p.model()["columns"]} == {columns["id"]: 6, "typed": 4}


# -- a schedule that says another size -----------------------------------------------------------


def _total(p, code):
    items = p.client.post(p.url("/takeoff")).json()["items"]
    return next(Decimal(i["total"]) for i in items if i["code"] == code)


def _type(p, tag="W1"):
    return next(t for t in p.model()["opening_types"] if t["tag"] == tag)


def test_a_schedule_size_that_changed_is_found_until_a_person_chooses(typical, monkeypatch):
    """The reproduction: W1 went from 1500 x 1500 to 1500 x 1200 on the revision. The model kept
    the old size and only a note after applying said so."""
    assert of(typical.check(), SIZES) == []
    before = _total(typical, "11")
    _revise(typical, monkeypatch, **_window("1500X1200", "2100"))
    # Found as soon as the revision is read, and still after it is applied to every level.
    (found,) = of(typical.check(), SIZES)
    assert found["severity"] == "check" and found["targets"] == ["W1"]
    assert found["text"] == (
        "W1: the schedule on plan-R1.pdf, page 1 says 1500 x 1200 mm; the model has 1500 x 1500 mm."
    )
    assert found["drawing"] == typical.did and len(found["boxes"]) == 1
    for finding in of(typical.check(), STALE):
        assert _fix(typical, finding).status_code == 200
    assert (_type(typical)["width_mm"], _type(typical)["height_mm"]) == (1500, 1500)
    (still,) = of(typical.check(), SIZES)
    assert still["key"] == found["key"]
    ready = typical.client.get(typical.url("/preflight")).json()
    assert ready["issue_ready"] is False

    # Its fix takes the schedule's size, on a person's click.
    assert still["fixes"] == [
        {
            "action": "take_schedule_size",
            "label": "Use the schedule's size: 1500 x 1200 mm",
            "value": "W1",
        }
    ]
    r = _fix(typical, still)
    assert r.status_code == 200, r.text
    assert r.json()["done"] == "W1 is 1500 x 1200 mm now, as the schedule says"
    assert of(r.json(), SIZES) == []
    # The Trace names the row it came from.
    place = typical.store.evidence(typical.pid)["W1"]
    assert (place["drawing"], place["boxes"]) == (typical.did, still["boxes"])
    # 5 windows W1 on each of 3 floors, 0.3 m lower: 15 x 1.5 x 0.3 = 6.750 less.
    assert before - _total(typical, "11") == Decimal("6.750")
    # The size it had is in the history, like every change.
    assert typical.client.get(typical.url("/history")).json()[0]["reason"].startswith("check tab")


def test_a_size_kept_on_purpose_is_set_aside_until_either_changes(typical, monkeypatch):
    _revise(typical, monkeypatch, **_window("1500X1200", "2100"))
    (found,) = of(typical.check(), SIZES)
    r = typical.seen([found], note="Windows are made as the first issue")
    assert r.status_code == 200, r.text
    assert of(typical.check(), SIZES)[0]["seen"]
    # Another size on the next revision is another question.
    _revise(typical, monkeypatch, **_window("1500X1350", "2250"))
    (again,) = of(typical.check(), SIZES)
    assert not again["seen"] and "1500 x 1350" in again["text"]


def test_a_size_a_person_typed_is_never_overwritten_by_the_schedule(typical, monkeypatch):
    model = typical.model()
    next(t for t in model["opening_types"] if t["tag"] == "D2")["width_mm"] = 950
    typical.put(model)
    (found,) = of(typical.check(), SIZES)
    assert found["text"].endswith("says 900 x 2100 mm; the model has 950 x 2100 mm.")
    for level in ("GF", "FF", "SF"):
        assert _apply(typical, typical.did, level, replace=True).status_code == 200
    assert _type(typical, "D2")["width_mm"] == 950
    assert [f["key"] for f in of(typical.check(), SIZES)] == [found["key"]]


def test_the_sill_and_the_kind_are_compared_too(typical):
    model = typical.model()
    window = next(t for t in model["opening_types"] if t["tag"] == "V1")
    window.update(sill_mm=2000, kind="window")
    typical.put(model)
    (found,) = of(typical.check(), SIZES)
    assert found["text"].endswith(
        "says 600 x 600 mm, ventilator, sill 2100; the model has 600 x 600 mm, window, sill 2000."
    )
    assert _fix(typical, found).status_code == 200
    assert (_type(typical, "V1")["sill_mm"], _type(typical, "V1")["kind"]) == (2100, "ventilator")


def test_two_drawings_that_disagree_are_both_heard(typical, tmp_path):
    """A schedule sheet with another W1: the plan agrees with the model, the sheet does not."""
    rows = [
        (tag, "1800X1500" if tag == "W1" else size, sill, lintel)
        for tag, size, sill, lintel in plan.SCHEDULE
    ]
    sheet = typical.upload(drawing_builder.build_schedule_sheet(tmp_path / "doors.pdf", rows))
    assert of(typical.check(), SIZES) == []  # not applied: it says nothing of this model yet
    assert _apply(typical, sheet).status_code == 200
    (found,) = of(typical.check(), SIZES)
    assert found["drawing"] == sheet and "doors.pdf, page 1 says 1800 x 1500" in found["text"]
    assert _fix(typical, found).status_code == 200
    (other,) = of(typical.check(), SIZES)
    assert other["drawing"] == typical.did and "says 1500 x 1500" in other["text"]
