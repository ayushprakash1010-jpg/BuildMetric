"""The Check tab's one-click fixes (``checker.Fix``, ``app/fixes.py``): offered only where code
alone can do them, done only by a person's click through ``POST .../check/fix``, refused once the
finding or the fix is no longer as offered. No AI is asked."""

import pytest

from tests import drawing_builder
from tests.test_app import _complete_floor
from tests.test_checker import Project, of


@pytest.fixture
def good(tmp_path):
    p = Project(tmp_path)
    p.did = p.upload(drawing_builder.build_floor_plan(tmp_path / "gf.pdf"))
    assert p.put(_complete_floor(p.apply(p.did)))["problems"] == []
    return p


def _fix(p, finding, index=0, **changes):
    x = {**finding["fixes"][index], **changes}
    body = {"key": finding["key"], "action": x["action"], "value": x["value"]}
    return p.client.post(p.url("/check/fix"), json=body)


def test_an_item_whose_words_name_another_member_is_switched_with_a_review_note(good):
    model = good.model()
    beam = {
        "code": "2",
        "description": "Reinforced cement concrete in beams",
        "unit": "Cum",
        "calculator": "column_concrete",
    }
    model["boq_items"].append(beam)
    good.put(model)
    (found,) = of(good.check(), "ITEM_WORDS_POINT_ELSEWHERE")
    assert found["fixes"] == [
        {
            "action": "switch_calculator",
            "label": "Measure by beam_concrete",
            "value": "beam_concrete",
        }
    ]
    # Not as offered: refused, nothing changed.
    assert _fix(good, found, value="slab_concrete").status_code == 409
    assert _fix(good, {**found, "key": "0" * 16}).status_code == 404
    r = _fix(good, found)
    assert r.status_code == 200, r.text
    assert r.json()["done"] == "item 2 measured by beam_concrete (was column_concrete)"
    assert of(r.json(), "ITEM_WORDS_POINT_ELSEWHERE") == []
    item = next(i for i in good.model()["boq_items"] if i["code"] == "2")
    assert item["calculator"] == "beam_concrete"
    assert item["review_note"].startswith(
        "Calculator switched from column_concrete to beam_concrete"
    )
    audit = good.client.get(good.url("/audit")).json()
    assert any(a["action"] == "check fix" for a in audit)
    # Done once: the finding is gone, so a second click finds nothing.
    assert _fix(good, found).status_code == 404


def test_no_switch_is_offered_where_the_calculator_needs_more_than_words(good):
    model = good.model()
    model["boq_items"][0]["description"] = "Skirting of vitrified tiles 100 mm high"
    good.put(model)
    (found,) = of(good.check(), "ITEM_WORDS_POINT_ELSEWHERE")
    assert found["fixes"] == []  # skirting needs its finish key: a person gives it


def test_the_rule_set_fix_only_opens_the_confirm_panel(good):
    (found,) = of(good.check(), "RULESET_UNCONFIRMED")
    assert found["fixes"] == [
        {"action": "open_ruleset", "label": "Open the rule set to confirm it", "value": None}
    ]
    r = _fix(good, found)
    assert r.status_code == 409 and "confirmed by a person" in r.json()["detail"]


def test_a_door_sill_gets_one_of_the_boq_flooring_finishes(good):
    model = good.model()
    door = next(o for o in model["openings"] if o["type"].startswith("D"))
    door["sill_finish"] = "marble"  # no flooring item measures marble
    good.put(model)
    (found,) = [f for f in of(good.check(), "SILL_NOT_MEASURED") if f["targets"] == [door["id"]]]
    assert [x["label"] for x in found["fixes"]] == ["Set its sill finish: vitrified"]
    r = _fix(good, found)
    assert r.status_code == 200, r.text
    assert of(r.json(), "SILL_NOT_MEASURED") == [] or all(
        f["targets"] != [door["id"]] for f in of(r.json(), "SILL_NOT_MEASURED")
    )
    door = next(o for o in good.model()["openings"] if o["id"] == door["id"])
    assert door["sill_finish"] == "vitrified"


def test_a_drawing_read_again_since_applied_is_applied_again(good):
    entry = good.store.drawing_entry(good.pid, good.did)
    good.store.update_drawing(good.pid, good.did, applied={**entry["applied"], "reading": "old"})
    (found,) = of(good.check(), "DRAWING_CHANGED_SINCE_APPLIED")
    assert found["fixes"] == [
        {"action": "apply_drawing", "label": "Apply again to GF", "value": "GF"}
    ]
    r = _fix(good, found)
    assert r.status_code == 200, r.text
    assert r.json()["done"] == "Applied to GF."
    assert of(r.json(), "DRAWING_CHANGED_SINCE_APPLIED") == []
    assert good.store.drawing_entry(good.pid, good.did)["applied"]["reading"] != "old"


def test_a_drawing_not_applied_is_applied_to_the_level_its_title_names(good, tmp_path):
    model = good.model()
    model["levels"].append({"id": "FF", "name": "First floor", "plaster_height_mm": 3000})
    good.put(model)
    other = good.upload(
        drawing_builder.build_floor_plan(tmp_path / "ff.pdf", title="FIRST FLOOR PLAN")
    )
    assert good.store.drawing_entry(good.pid, other)["suggested_level"] == "FF"  # title block
    (found,) = of(good.check(), "DRAWING_NOT_APPLIED")
    assert found["fixes"] == [{"action": "apply_drawing", "label": "Apply to FF", "value": "FF"}]
    r = _fix(good, found)
    assert r.status_code == 200, r.text
    assert good.store.drawing_entry(good.pid, other)["level"] == "FF"
    assert of(r.json(), "DRAWING_NOT_APPLIED") == []


def test_a_title_that_names_no_level_of_the_model_offers_no_apply(good, tmp_path):
    other = good.upload(
        drawing_builder.build_floor_plan(tmp_path / "ff.pdf", title="FIRST FLOOR PLAN")
    )
    (found,) = of(good.check(), "DRAWING_NOT_APPLIED")
    assert found["drawing"] == other and found["fixes"] == []  # no level FF: a person chooses


def test_applying_again_never_replaces_another_drawings_entries(good, tmp_path):
    """A second plan applied to the same level: the first one's fix replaces its own entries and
    leaves what the second one drew."""
    other = good.upload(drawing_builder.build_floor_plan(tmp_path / "gf2.pdf"))
    good.apply(other, replace=True)
    drawn = _read_from(good, other)
    assert len(drawn) == 29
    entry = good.store.drawing_entry(good.pid, good.did)
    good.store.update_drawing(good.pid, good.did, applied={**entry["applied"], "reading": "old"})
    (found,) = [
        f for f in of(good.check(), "DRAWING_CHANGED_SINCE_APPLIED") if f["drawing"] == good.did
    ]
    r = _fix(good, found)
    assert r.status_code == 200, r.text
    assert _read_from(good, other) == drawn
    assert len(_read_from(good, good.did)) == 29


def _read_from(p, did):
    """The entries of the model read from a drawing (rooms, openings, walls, faces)."""
    evidence = p.store.evidence(p.pid)
    return [
        e
        for key in ("rooms", "openings", "walls", "external_faces")
        for e in p.model().get(key) or []
        if evidence.get(e["id"], {}).get("drawing") == did
    ]


def test_applying_in_one_click_asks_before_adding_beside_another_drawing(good, tmp_path):
    """A plan never applied to the level, or entries whose drawing is not known: a person
    decides, on the Drawings tab."""
    other = good.upload(drawing_builder.build_floor_plan(tmp_path / "gf2.pdf"))
    before = good.store.model_bytes(good.pid)
    r = good.client.post(good.url(f"/drawings/{other}/apply"), json={"level": "GF", "again": True})
    assert r.status_code == 409 and "already has" in r.json()["detail"]
    good.store.save_evidence(good.pid, {})
    r = good.client.post(
        good.url(f"/drawings/{good.did}/apply"), json={"level": "GF", "again": True}
    )
    assert r.status_code == 409 and "is not recorded" in r.json()["detail"]
    assert good.store.model_bytes(good.pid) == before


def test_applying_a_drawing_again_replaces_only_its_own_entries(good, tmp_path):
    """Prepare's "Accept and apply to <level>": the same route with ``again``."""
    model = good.model()
    room = model["rooms"][0]
    room["plaster_height_mm"] = 2750  # set by hand: kept when the drawing is applied again
    good.put(model)
    r = good.client.post(
        good.url(f"/drawings/{good.did}/apply"), json={"level": "GF", "again": True}
    )
    assert r.status_code == 200, r.text
    kept = next(x for x in r.json()["model"]["rooms"] if x["id"] == room["id"])
    assert kept["plaster_height_mm"] == 2750
    # Without ``again`` the same apply conflicts: the level has entries read from a drawing.
    plain = good.client.post(good.url(f"/drawings/{good.did}/apply"), json={"level": "GF"})
    assert plain.status_code == 409
    other = good.upload(drawing_builder.build_floor_plan(tmp_path / "gf2.pdf"))
    good.apply(other, replace=True)
    drawn = _read_from(good, other)
    r = good.client.post(
        good.url(f"/drawings/{good.did}/apply"), json={"level": "GF", "again": True}
    )
    assert r.status_code == 200, r.text  # the other drawing's entries on the level stay
    assert _read_from(good, other) == drawn and len(drawn) == 29
