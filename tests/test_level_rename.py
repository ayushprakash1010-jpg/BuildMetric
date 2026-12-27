"""Renaming a level (audit of December 2026: changing its id in the table left everything on it,
the sample floor's 29 entries, on a level that was no longer there). The rename is one change made
by the server: everything that names the level names the new id, in the model and in what is
recorded of the drawings, and Undo brings both back. All synthetic."""

import copy
from decimal import Decimal

import pytest

from buildmetric.model.building import ProjectModel
from buildmetric.model.floors import rename_level
from buildmetric.samples import sample_data
from tests.helpers import takeoff
from tests.test_checker import Project, of
from tests.test_drawing_ownership import FLOOR_KEYS, _apply, _on, _totals


@pytest.fixture
def sample(tmp_path):
    """The sample project (synthetic): its floor plan applied to GF, and completed."""
    p = Project(tmp_path)
    p.pid = p.client.post("/api/samples/project").json()["id"]
    p.did = p.store.meta(p.pid)["drawings"][0]["id"]
    return p


def _rename(p, level="GF", to="G", **more):
    return p.client.post(p.url("/levels/rename"), json={"level": level, "to": to, **more})


def _renamed(p, level="GF", to="G", **more):
    r = _rename(p, level, to, apply=True, **more)
    assert r.status_code == 200, r.text
    return r.json()


def _undo(p):
    newest = p.client.get(p.url("/history")).json()[0]["id"]
    r = p.client.post(p.url(f"/history/{newest}/restore?undo=true"))
    assert r.status_code == 200, r.text
    return r.json()


def _names(value):
    """Every level id a model names, wherever it stands."""
    found = []
    if isinstance(value, dict):
        for key, x in value.items():
            if key == "level":
                found.append(x)
            elif key == "levels" and x and not isinstance(x[0], dict):
                found += x
            else:
                found += _names(x)
    elif isinstance(value, list):
        for x in value:
            found += _names(x)
    return found


# -- the model -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["sample_hostel.yaml", "sample_frame.yaml"])
def test_every_reference_goes_with_the_level_and_no_quantity_changes(name):
    """Rooms, openings, walls, footings, columns, beams, slabs, stairs, bars, an item's levels,
    typed and derived lines: the same quantities, on the level's new id."""
    raw = sample_data(name)
    before = takeoff(ProjectModel.model_validate(raw))
    for level in [lv["id"] for lv in raw["levels"]]:
        was = copy.deepcopy(raw)
        model = rename_level(raw, level, "X-9")
        assert raw == was  # the model given stays as it is
        assert level not in _names(model) and level not in {lv["id"] for lv in model["levels"]}
        assert _names(model).count("X-9") == _names(raw).count(level) > 0
        after = takeoff(ProjectModel.model_validate(model))
        assert [i.total for i in after.items] == [i.total for i in before.items]
        for old, new in zip(before.items, after.items, strict=True):
            assert new.level_totals == {
                {level: "X-9"}.get(k, k): v for k, v in old.level_totals.items()
            }
        assert not [i for i in after.issues if i.code not in {x.code for x in before.issues}]


def test_no_field_that_names_a_level_is_unknown_to_the_rename():
    """A new field that names a level has to be renamed too: it is called ``level`` or
    ``levels``, or ``rename_level`` is taught its name."""

    def fields(schema, at=()):
        if isinstance(schema, dict):
            for key, value in (schema.get("properties") or {}).items():
                yield key
                yield from fields(value)
            for key, value in schema.items():
                if key != "properties":
                    yield from fields(value)
        elif isinstance(schema, list):
            for value in schema:
                yield from fields(value)

    named = {f for f in fields(ProjectModel.model_json_schema()) if "level" in f.lower()}
    assert named == {"level", "levels"}


# -- the action ----------------------------------------------------------------------------------


def test_renaming_a_level_takes_everything_on_it_along(sample):
    """The reproduction: the id changed in the levels table left 29 entries on a level that was
    not there any more."""
    before, totals = sample.model(), _totals(sample)
    broken = copy.deepcopy(before)
    broken["levels"][0]["id"] = "G"
    r = sample.client.put(sample.url("/model"), json=broken)
    assert sum("unknown level 'GF'" in p for p in r.json()["problems"]) == 29
    sample.put(before)

    answer = _renamed(sample)
    assert answer["problems"] == []
    after = answer["model"]
    assert sample.model() == after
    assert [lv["id"] for lv in after["levels"]] == ["G"]
    assert after["levels"][0]["name"] == "Ground Floor"
    assert _on(after, "GF") == {key: [] for key in FLOOR_KEYS}
    assert sum(len(v) for v in _on(after, "G").values()) == 29
    # Entries keep their ids: what was recorded of each (its place on the drawing) is still its.
    assert [e["id"] for e in after["rooms"]] == [e["id"] for e in before["rooms"]]
    assert _totals(sample) == totals


def test_the_drawing_is_applied_to_the_renamed_level(sample):
    """What is recorded of the drawings names the level too: the check stays quiet, and applying
    the drawing again replaces the entries of the floor instead of adding a second one."""
    assert of(sample.check(), "DRAWING_NOT_APPLIED") == []
    _renamed(sample)
    entry = sample.store.drawing_entry(sample.pid, sample.did)
    assert (entry["level"], entry["applied"]["level"]) == ("G", "G")
    view = sample.check()
    for code in ("DRAWING_NOT_APPLIED", "DRAWING_CHANGED_SINCE_APPLIED", "DRAWING_NOT_RECORDED"):
        assert of(view, code) == []
    totals, finishes = _totals(sample), [r["finishes"] for r in sample.model()["rooms"]]
    r = _apply(sample, sample.did, "G", again=True)
    assert r.status_code == 200, r.text
    after = sample.model()
    assert sum(len(v) for v in _on(after, "G").values()) == 29
    assert [lv["id"] for lv in after["levels"]] == ["G"]
    assert [r["finishes"] for r in after["rooms"]] == finishes
    assert _totals(sample) == totals


def test_the_other_levels_of_a_drawing_and_its_columns_level(sample):
    """``applied_also`` (a typical plan on several floors) and the level a framing plan's columns
    went onto."""
    store, pid, did = sample.store, sample.pid, sample.did
    model = sample.model()
    model["levels"].append({**model["levels"][0], "id": "FF", "name": "First floor"})
    sample.put(model)
    assert _apply(sample, did, "FF").status_code == 200
    entry = store.drawing_entry(pid, did)
    assert entry["applied"]["level"] == "FF" and list(entry["applied_also"]) == ["GF"]
    applied = {**entry["applied"], "columns_level": "GF"}
    store.update_drawing(pid, did, applied=applied)

    _renamed(sample, "GF", "G")
    entry = store.drawing_entry(pid, did)
    assert entry["applied"]["level"] == "FF" and entry["applied"]["columns_level"] == "G"
    assert list(entry["applied_also"]) == ["G"]
    _renamed(sample, "FF", "1F")
    entry = store.drawing_entry(pid, did)
    assert (entry["level"], entry["applied"]["level"]) == ("1F", "1F")
    assert list(entry["applied_also"]) == ["G"]


def test_undo_brings_the_level_back_with_the_drawings_records(sample):
    before, meta = sample.model(), sample.store.meta(sample.pid)["drawings"]
    evidence = sample.store.evidence(sample.pid)
    versions = len(sample.client.get(sample.url("/history")).json())
    _renamed(sample)
    assert len(sample.client.get(sample.url("/history")).json()) == versions + 1
    log = sample.client.get(sample.url("/audit")).json()
    assert log[0]["action"] == "level renamed: GF to G"  # one entry, worded by the server
    assert [e["action"] for e in log].count("level renamed: GF to G") == 1
    assert _undo(sample)["model"] == before
    assert sample.store.meta(sample.pid)["drawings"] == meta
    assert sample.store.evidence(sample.pid) == evidence


# -- what is said first ----------------------------------------------------------------------------


def test_what_the_rename_takes_along_is_said_first_and_changes_nothing(sample):
    model = sample.model()
    model["boq_items"][0]["levels"] = ["GF"]
    model["boq_items"][1]["extra_lines"] = [
        {"description": "Return", "level": "GF", "nos": 1, "length_mm": 1000, "height_mm": 2800}
    ]
    sample.put(model)
    lines = sample.client.post(sample.url("/takeoff")).json()["items"][0]["lines"]
    marks = [ln["fingerprint"] for ln in lines][:2]
    r = sample.client.post(sample.url("/review"), json={"fingerprints": marks})
    assert r.status_code == 200, r.text
    assert sample.client.post(sample.url("/baselines"), json={"label": "Tender"}).status_code == 201
    stored, log = sample.store.model_bytes(sample.pid), sample.client.get(sample.url("/audit"))
    r = _rename(sample)
    assert r.status_code == 200, r.text
    said = r.json()
    assert said["entries"] == 29 and said["items"] == ["1", "2"] and said["drawings"] == 1
    assert said["verified"] == 2 and said["baselines"] == ["Tender"]
    text = said["text"]
    assert text.startswith("Rename GF to G: ")
    assert "29 entries" in text and "2 BOQ items" in text and "1 drawing" in text
    assert "2 verified lines" in text and "Tender" in text
    assert sample.store.model_bytes(sample.pid) == stored
    assert sample.client.get(sample.url("/audit")).json() == log.json()

    # And it is as it was said: nobody has checked a line called G, so none is shown as verified.
    _renamed(sample)
    r = sample.client.post(sample.url("/takeoff")).json()
    assert not [ln for i in r["items"] for ln in i["lines"] if ln["status"] == "VERIFIED"]
    assert of(sample.check(), "VERIFICATIONS_LAPSED")
    _undo(sample)
    r = sample.client.post(sample.url("/takeoff")).json()
    assert [ln["fingerprint"] for ln in r["items"][0]["lines"] if ln["status"] == "VERIFIED"] == (
        marks
    )


@pytest.mark.parametrize(
    ("to", "said"),
    [
        ("", "needs an id"),
        ("   ", "needs an id"),
        ("First floor", "letters, digits"),
        ("G/F", "letters, digits"),
        ("FF", "already the id of another level"),
        ("ff", "already the id of another level"),
        ("G" * 41, "40"),
    ],
)
def test_an_id_that_cannot_be_is_refused(sample, to, said):
    model = sample.model()
    model["levels"].append({"id": "FF", "name": "First floor"})
    sample.put(model)
    stored = sample.store.model_bytes(sample.pid)
    for apply in (False, True):
        r = _rename(sample, "GF", to, apply=apply)
        assert r.status_code == 400 and said in r.json()["detail"], r.text
    assert sample.store.model_bytes(sample.pid) == stored


def test_a_level_that_is_not_there_is_refused(sample):
    r = _rename(sample, "SF", "S", apply=True)
    assert r.status_code == 404 and "SF" in r.json()["detail"]


def test_two_levels_of_one_id_are_told_apart_first(sample):
    """Which of the two the entries are on is not known: the second gets an id of its own in the
    table, before either is renamed."""
    model = sample.model()
    model["levels"].append({"id": "GF", "name": "Another"})
    sample.put(model)
    r = _rename(sample, apply=True)
    assert r.status_code == 400 and "2 levels have the id GF" in r.json()["detail"]


def test_only_the_letters_case_of_an_id_can_change(sample):
    assert [lv["id"] for lv in _renamed(sample, "GF", "gf")["model"]["levels"]] == ["gf"]


def test_the_old_id_given_back_finds_the_entries_left_on_it(sample):
    """A project broken before the rename was one action: its level is called G, its entries are
    still on GF. Renaming the level to GF brings them together again, and says so."""
    model = sample.model()
    totals = _totals(sample)
    model["levels"][0]["id"] = "G"
    sample.put(model)
    said = _rename(sample, "G", "GF").json()
    assert said["entries"] == 0 and said["joins"] == 29
    assert "29 entries are on GF already" in said["text"]
    assert _renamed(sample, "G", "GF")["problems"] == []
    assert _totals(sample) == totals


def test_a_rename_from_a_page_that_is_not_the_latest_changes_nothing(sample):
    version = sample.client.get(sample.url()).json()["version"]
    model = sample.model()
    model["rooms"][0]["length_mm"] = 4321
    sample.put(model)
    stored, meta = sample.store.model_bytes(sample.pid), sample.store.meta(sample.pid)
    r = _rename(sample, version=version, apply=True)
    assert r.status_code == 409 and r.json()["detail"]["version"]
    assert sample.store.model_bytes(sample.pid) == stored
    assert sample.store.meta(sample.pid) == meta


def test_the_changes_since_a_baseline_name_both_ids(sample):
    """A baseline is never changed: it has the level's old id, so its lines are gone and the same
    lines new. The totals say that nothing was measured differently."""
    bid = sample.client.post(sample.url("/baselines"), json={"label": "T"}).json()["id"]
    _renamed(sample)
    changes = sample.client.get(sample.url(f"/baselines/{bid}/changes")).json()
    counts = changes["counts"]
    assert counts["added"] == counts["removed"] > 0 and counts["unchanged"] == 0
    assert all(Decimal(i["difference"] or 0) == 0 for i in changes["items"])
