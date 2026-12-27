"""Repeating a finished floor on others (audit of December 2026: a typical floor had to be entered,
or its drawing applied and its finishes filled in, again on every level). Each floor gets entries
of its own, measured line by line on its own level: one room of one floor can be changed without
the others, and what a person verified on the floor repeated is not verified on its copies.

A floor read from a drawing is a typical floor of that drawing: the drawing is recorded as applied
to the copies too, so a revision makes each of them out of date. Copies of anything else claim no
drawing. All synthetic."""

import copy
import io
from decimal import Decimal

import openpyxl
import pytest

from buildmetric.drawing.models import ColumnScheduleRow, StructuralSchedule
from buildmetric.model.building import ProjectModel
from buildmetric.model.floors import ON_LEVEL
from buildmetric.model.repeat import PARTS, repeat_level
from buildmetric.samples import sample_data
from tests import drawing_builder
from tests.helpers import item, level, make_model, opening, opening_type, room, takeoff, wall
from tests.test_checker import Project, of
from tests.test_drawing_ownership import FLOOR_KEYS, _apply, _on, _totals
from tests.test_hand_values import _of, _trace
from tests.test_level_rename import _renamed, _undo
from tests.test_stale_levels import STALE, _fix, _moved_wall, _revise, _stores
from tests.workbook_check import excel_eval

FLOOR, FRAME = ("floor",), ("frame",)
FRAME_KEYS = ("columns", "frame_beams", "slabs", "staircases", "extra_height_areas", "bar_groups")


@pytest.fixture
def sample(tmp_path):
    """The sample project (synthetic): its floor plan applied to GF, and completed."""
    p = Project(tmp_path)
    p.pid = p.client.post("/api/samples/project").json()["id"]
    p.did = p.store.meta(p.pid)["drawings"][0]["id"]
    return p


def _repeat(p, source="GF", targets=("FF",), **more):
    body = {"level": source, "targets": [{"id": t} for t in targets], **more}
    return p.client.post(p.url("/levels/repeat"), json=body)


def _repeated(p, source="GF", targets=("FF",), **more):
    r = _repeat(p, source, targets, apply=True, **more)
    assert r.status_code == 200, r.text
    return r.json()


def _measured(model):
    return takeoff(ProjectModel.model_validate(model))


# -- the model -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "source", "parts"),
    [
        ("sample_hostel.yaml", "GF", FLOOR),
        # Its lintels are measured over the openings of the floor.
        ("sample_frame.yaml", "GF", FLOOR + FRAME),
        ("sample_frame.yaml", "FF", FRAME),
    ],
)
def test_a_repeated_floor_measures_as_the_floor_it_was_repeated_from(name, source, parts):
    """Every line of the floor again, on the new level: the same quantity for each item, and
    nothing of the other levels changed."""
    raw = sample_data(name)
    was, before = copy.deepcopy(raw), _measured(raw)
    done = repeat_level(raw, source, "TYP", parts=parts, name="Typical", at="2026-12-27T10:00:00")
    assert raw == was  # the model given stays as it is
    model = done.model
    at = [lv["id"] for lv in model["levels"]].index("TYP")
    assert model["levels"][at - 1]["id"] == source and model["levels"][at]["name"] == "Typical"
    after = _measured(model)
    for old, new in zip(before.items, after.items, strict=True):
        assert new.level_totals["TYP"] == old.level_totals[source], new.item.code
        for lv, total in old.level_totals.items():
            assert new.level_totals[lv] == total, (new.item.code, lv)
        lines = [ln for ln in new.lines if ln.level == "TYP"]
        assert [(ln.description, ln.nos, ln.quantity) for ln in lines] == [
            (ln.description, ln.nos, ln.quantity) for ln in old.lines if ln.level == source
        ]
    assert {i.code for i in after.issues} - {i.code for i in before.issues} == {"FLOORS_REPEATED"}


NICHE = {"description": "Niche", "nos": 1, "length_mm": 600, "breadth_mm": 1000}


def _typed():
    """A floor typed by hand: two rooms, a door between them, a wall, a beam, an outside face with
    steps, lines typed on it; 1F and 3F, and an item for 1F alone."""
    return make_model(
        levels=[level("1F", "First Floor", external_height_mm=3200), level("3F", "Third Floor")],
        opening_types=[opening_type("D1", "door", 900, 2100), opening_type("W1", "window", 1, 1)],
        rooms=[
            room(
                "1F-R1",
                level="1F",
                name="Hall",
                finishes={"flooring": "tile", "ceiling_plaster": "cp6"},
                extra_lines={"flooring": [NICHE]},
                review_note="Read twice",
            ),
            room("store", 2000, 1500, level="1F", name="Store", finishes={"flooring": "tile"}),
        ],
        walls=[wall("1F-W1", 3600, 230, level="1F", material="block", height_mm=2100)],
        openings=[
            opening("1F-D1", "D1", spaces=["1F-R1", "store"], level="1F", wall="1F-W1"),
            opening("1F-W", "W1", spaces=["1F-R1"], level="1F"),
        ],
        beams=[{"id": "B1", "room": "1F-R1", "length_mm": 3600, "depth_mm": 300}],
        external_faces=[
            {
                "id": "1F-E1",
                "level": "1F",
                "description": "Round the building",
                "length_mm": 9000,
                "finish": "ext",
                "openings": [],
                "steps": [{"length_mm": 9000, "height_mm": 3000, "openings": ["1F-W"]}],
            }
        ],
        items=[
            item("1", "flooring", finish="tile", levels=["1F"]),
            item("2", "ceiling_plaster", finish="cp6"),
            item("3", "external_plaster", finish="ext"),
            item(
                "4",
                "manual",
                unit="Rmt",
                extra_lines=[
                    {"level": "1F", "description": "Railing", "nos": 1, "length_mm": 4000},
                    {"level": "3F", "description": "Parapet", "nos": 1, "length_mm": 7000},
                ],
            ),
            item(
                "5",
                "derived",
                derived=[{"description": "Of item 2", "level": "1F", "from_item": "2"}],
            ),
        ],
    ).model_dump(mode="json", exclude_defaults=True)


def test_each_floor_has_entries_of_its_own_that_name_each_other():
    raw = _typed()
    done = repeat_level(raw, "1F", "2F", at="2026-12-27T10:00:00")
    model = ProjectModel.model_validate(done.model)
    rooms = {r.id: r for r in model.rooms if r.level == "2F"}
    # The level's part of an id gives way to the new one's; an id without it gets it.
    assert list(rooms) == ["2F-R1", "2F-store"]
    hall = rooms["2F-R1"]
    assert (hall.name, hall.copy_of) == ("Hall", "1F-R1")
    assert hall.finishes == {"flooring": "tile", "ceiling_plaster": "cp6"}
    assert hall.extra_lines["flooring"][0].description == "Niche"
    assert hall.review_note == "Read twice"  # a doubt is repeated with the entry
    (door, window) = [o for o in model.openings if o.level == "2F"]
    assert (door.id, door.spaces, door.wall) == ("2F-D1", ["2F-R1", "2F-store"], "2F-W1")
    (w1,) = [w for w in model.walls if w.level == "2F"]
    assert (w1.id, w1.material, w1.height_mm, w1.copy_of) == ("2F-W1", "block", 2100, "1F-W1")
    (beam,) = [b for b in model.beams if b.room == "2F-R1"]
    assert (beam.id, beam.copy_of) == ("2F-B1", "B1")
    (face,) = [f for f in model.external_faces if f.level == "2F"]
    assert (face.id, face.steps[0].openings) == ("2F-E1", [window.id])
    second = next(lv for lv in model.levels if lv.id == "2F")
    assert (second.plaster_height_mm, second.external_height_mm) == (3000, 3200)
    # The items that measure 1F only measure 2F too; the lines typed on 1F are typed on 2F.
    items = {i.code: i for i in model.boq_items}
    assert items["1"].levels == ["1F", "2F"]
    assert [(x.level, x.description) for x in items["4"].extra_lines] == [
        ("1F", "Railing"),
        ("3F", "Parapet"),
        ("2F", "Railing"),
    ]
    # A line from another item's whole total takes the new floor in already: not a second time.
    assert [x.level for x in items["5"].derived] == ["1F"]
    result = takeoff(model)
    # 3.6 x 3.2 + the niche 0.6 x 1.0 + 2.0 x 1.5 + the door's sill 0.9 x 0.23
    # = 11.52 + 0.6 + 3.0 + 0.207 = 15.327 on each floor.
    flooring = next(i for i in result.items if i.item.code == "1")
    assert flooring.level_totals["1F"] == flooring.level_totals["2F"] == Decimal("15.327")


def test_no_list_of_entries_on_a_level_is_unknown_to_the_repeat():
    """A new list has to be put in a part, or said here to be left out, as footings are."""
    assert {key for keys in PARTS.values() for key in keys} == set(ON_LEVEL) - {"footings"}


def test_an_id_that_is_taken_is_never_given_twice():
    raw = _typed()
    raw["walls"].append({**raw["walls"][0], "id": "2F-R1"})  # another list's entry, on 1F
    model = repeat_level(raw, "1F", "2F", at="x").model
    ids = [e["id"] for key in FLOOR_KEYS for e in model[key]] + [b["id"] for b in model["beams"]]
    assert len(ids) == len(set(ids))
    assert next(o["spaces"] for o in model["openings"] if o["level"] == "2F")[0] == "2F-R1-2"
    ProjectModel.model_validate(model)


def test_footings_and_ground_beams_are_not_repeated():
    """The frame sample's FDN: 4 footings, 2 columns, 1 ground beam and their 17 bar groups."""
    raw = sample_data("sample_frame.yaml")
    assert [b["id"] for b in raw["frame_beams"] if b.get("on_ground")] == [
        b["id"] for b in raw["frame_beams"] if b["level"] == "FDN"
    ]
    done = repeat_level(raw, "FDN", "F2", parts=FRAME, at="x")
    on = _on(done.model, "F2", ("footings", *FRAME_KEYS))
    columns = {c["id"] for c in on["columns"]}
    assert len(columns) == 2
    assert [on[k] for k in ("footings", "frame_beams", "slabs", "staircases")] == [[], [], [], []]
    assert on["bar_groups"] and {g["member"] for g in on["bar_groups"]} == columns
    said = " ".join(done.left)
    assert "4 footings" in said and "1 beam cast on the ground" in said and "bar group" in said


def test_an_item_split_by_level_is_not_made_to_measure_a_floor_twice():
    """One item up to 1F, another of the same finish above it, 2F named already: adding 2F to the
    first too would measure its rooms twice."""
    raw = _typed()
    raw["levels"].append({"id": "2F", "name": "Second Floor", "plaster_height_mm": 2700})
    twin = {**raw["boq_items"][0], "code": "1b", "levels": ["2F", "3F"]}
    raw["boq_items"].insert(1, twin)
    done = repeat_level(raw, "1F", "2F", at="x")
    items = {i["code"]: i for i in done.model["boq_items"]}
    assert items["1"]["levels"] == ["1F"] and items["1b"]["levels"] == ["2F", "3F"]
    # A person may decide otherwise.
    done = repeat_level(raw, "1F", "2F", at="x", items=["1"])
    assert done.model["boq_items"][0]["levels"] == ["1F", "2F"]


def _split(first, second, types=()):
    """The items that take FF too when GF is repeated there: ``first`` measures GF alone,
    ``second`` FF."""
    items = [item("1", levels=["GF"], **first), item("2", levels=["FF"], **second)]
    raw = {"levels": [level("GF"), level("FF")], "boq_items": items, "opening_types": list(types)}
    done = repeat_level(raw, "GF", "FF", at="x")
    return [i["code"] for i in done.model["boq_items"] if i["levels"] == ["GF", "FF"]]


def test_a_part_of_an_item_split_by_level_is_not_measured_twice_either():
    """RCC up to plinth (columns among its parts) and RCC above it, whose first part is columns:
    the first on FF too would measure the columns of FF twice."""
    up = {
        "calculator": "footing_concrete",
        "unit": "Cum",
        "also": [{"calculator": "column_concrete"}],
    }
    above = {
        "calculator": "slab_concrete",
        "unit": "Cum",
        "also": [{"calculator": "column_concrete"}],
    }
    assert _split(up, above) == []
    assert _split(up, {"calculator": "slab_concrete", "unit": "Cum"}) == ["1"]

    raw = sample_data("sample_frame.yaml")
    done = repeat_level(raw, "FDN", "FF", at="x")
    items = {i["code"]: i.get("levels") for i in done.model["boq_items"]}
    assert (items["RCC-1"], items["RCC-2"]) == (["FDN"], ["GF", "FF"])


@pytest.mark.parametrize(
    ("one", "other", "twice"),
    [
        # Every brick wall, and those of 230 mm: the 230 mm walls would be in both.
        (("brickwork", {}), ("brickwork", {"thickness_mm": [230]}), True),
        (("brickwork", {"thickness_mm": [115]}), ("brickwork", {"thickness_mm": [230]}), False),
        (("flooring", {"finish": "tile"}), ("flooring", {"finish": "kota"}), False),
        # D1 is a door.
        (("openings", {"tags": ["D1"]}), ("openings", {"kinds": ["door"]}), True),
        (("openings", {"tags": ["D1"]}), ("openings", {"kinds": ["window"]}), False),
        # The frame of a door is not its shutter.
        (("openings", {"tags": ["D1"]}), ("openings", {"tags": ["D1"], "frame_mm": 60}), False),
        # The steel of one item in tonnes, of the other in kg.
        (("reinforcement", {"unit": "MT"}), ("reinforcement", {"unit": "Kg"}), True),
        (("openings", {"tags": ["D1"]}), ("openings", {"tags": ["D1"], "unit": "Nos"}), False),
    ],
)
def test_items_that_share_some_of_what_they_measure_are_not_doubled(one, other, twice):
    first, second = ({"calculator": name, **more} for name, more in (one, other))
    door = opening_type("D1", "door", 900, 2100)
    assert _split(first, second, [door]) == ([] if twice else ["1"])


def test_items_that_measure_a_floor_together_measure_its_copy_together():
    """Shutters of GF alone, fittings (as many) of every floor named: not one work split by level.
    The shutters of FF are not left out for the fittings."""
    shutters = item("1", "openings", "Nos", tags=["D1"], levels=["GF"])
    fittings = item("2", "openings", "Nos", tags=["D1"], levels=["GF", "FF"])
    raw = {"levels": [level("GF"), level("FF")], "boq_items": [shutters, fittings]}
    for of_all in (["GF", "FF"], None):
        fittings["levels"] = of_all
        done = repeat_level(raw, "GF", "FF", at="x")
        assert done.model["boq_items"][0]["levels"] == ["GF", "FF"]


def test_a_level_that_is_there_keeps_its_own_heights():
    raw = _typed()
    raw["levels"][1] = {"id": "3F", "name": "Third Floor", "plaster_height_mm": 2700}
    third = repeat_level(raw, "1F", "3F", at="x").model["levels"][1]
    assert third["plaster_height_mm"] == 2700
    assert (third["brick_height_mm"], third["external_height_mm"]) == (2800, 3200)  # were blank


# -- the action ----------------------------------------------------------------------------------


def test_a_floor_is_repeated_on_three_levels_in_one_action(sample):
    before, totals = sample.model(), _totals(sample)
    look = _repeat(sample, targets=("FF", "SF", "TF")).json()
    assert sample.model() == before  # looking changes nothing
    assert [(t["id"], t["new"], t["entries"]) for t in look["targets"]] == [
        ("FF", True, 0),
        ("SF", True, 0),
        ("TF", True, 0),
    ]
    assert look["copied"] == "6 rooms, 12 openings, 10 walls and 1 outside face"
    answer = _repeated(sample, targets=("FF", "SF", "TF"))
    assert answer["problems"] == []
    after = answer["model"]
    assert sample.model() == after
    assert [lv["id"] for lv in after["levels"]] == ["GF", "FF", "SF", "TF"]
    assert _on(after, "GF") == _on(before, "GF")
    for lv in ("FF", "SF", "TF"):
        assert sum(len(v) for v in _on(after, lv).values()) == 29
    # Four floors alike.
    assert _totals(sample) == {code: 4 * total for code, total in totals.items()}


def test_one_floor_is_changed_without_the_others(sample):
    model = _repeated(sample, targets=("FF", "SF"))["model"]
    store = next(r for r in model["rooms"] if r["level"] == "SF" and r["name"] == "STORE")
    store["finishes"]["flooring"] = "vitrified"
    sample.put(model)
    items = sample.client.post(sample.url("/takeoff")).json()["items"]
    vitrified = next(i for i in items if i["code"] == "5")["level_totals"]
    # STORE is 5.7 x 3.0 = 17.1 m2.
    assert vitrified["GF"] == vitrified["FF"]
    assert Decimal(vitrified["SF"]) - Decimal(vitrified["FF"]) == Decimal("17.100")


def test_undo_takes_the_whole_repeat_back(sample):
    before = sample.model()
    meta = sample.store.meta(sample.pid)["drawings"]
    evidence = sample.store.evidence(sample.pid)
    lines = len(sample.store.audit_log(sample.pid))
    _repeated(sample, targets=("FF", "SF", "TF"))
    log = sample.store.audit_log(sample.pid)
    assert len(log) == lines + 1
    assert log[0]["action"] == "floor repeated: GF to FF, SF, TF"
    assert sample.store.evidence(sample.pid) != evidence
    _undo(sample)
    assert sample.model() == before
    assert sample.store.meta(sample.pid)["drawings"] == meta
    assert sample.store.evidence(sample.pid) == evidence
    _undo(sample)  # undo again brings the floors back, with what is recorded of them
    assert len(sample.model()["levels"]) == 4
    assert set(sample.store.drawing_entry(sample.pid, sample.did)["applied_also"]) == {
        "FF",
        "SF",
        "TF",
    }


def test_a_level_with_entries_is_asked_about_first(sample):
    _repeated(sample)
    model = sample.model()
    next(r for r in model["rooms"] if r["level"] == "FF")["plaster_height_mm"] = 2500
    sample.put(model)
    look = _repeat(sample, targets=("FF", "SF")).json()
    assert [(t["id"], t["entries"]) for t in look["targets"]] == [("FF", 29), ("SF", 0)]
    assert look["targets"][0]["there"] == "6 rooms, 12 openings, 10 walls and 1 outside face"
    r = _repeat(sample, targets=("FF", "SF"), apply=True)
    assert r.status_code == 409
    assert r.json()["detail"].startswith("FF is not empty: 6 rooms, 12 openings, 10 walls and 1")
    assert sample.model() == model  # nothing of it was done, SF not either
    after = _repeated(sample, targets=("FF", "SF"), replace=True)["model"]
    assert sum(len(v) for v in _on(after, "FF").values()) == 29
    assert not any(r.get("plaster_height_mm") == 2500 for r in after["rooms"])


def test_what_is_on_a_level_that_is_not_in_the_model_counts_too(sample):
    """Entries left on an id no level has: a new level of that id would have them."""
    model = sample.model()
    model["rooms"].append({**model["rooms"][0], "id": "lost", "level": "FF"})
    sample.put(model)
    r = _repeat(sample, apply=True)
    assert r.status_code == 409 and "FF is not empty: 1 room" in r.json()["detail"]


def test_what_cannot_be_repeated_is_refused_and_nothing_changes(sample):
    before = sample.model()
    for body, said in (
        ({"source": "XX"}, "level XX"),
        ({"targets": ("GF",)}, "GF cannot be repeated on itself"),
        ({"targets": ("FF", "FF")}, "FF is named twice"),
        ({"targets": ("ff", "FF")}, "FF is named twice"),
        ({"targets": ("gf",)}, "GF is already the id of another level"),
        ({"targets": ("1 F",)}, "cannot be a level's id"),
        ({"targets": ("",)}, "needs an id"),
        ({"parts": ["frame"]}, "nothing of that on GF"),
    ):
        for apply in (False, True):
            r = _repeat(sample, apply=apply, **body)
            assert r.status_code == (404 if body.get("source") else 400), (body, r.text)
            assert said in r.json()["detail"], (body, r.text)
    assert sample.model() == before


def test_a_repeat_made_from_an_older_model_is_refused(sample):
    version = sample.client.get(sample.url()).json()["version"]
    model = sample.model()
    model["rooms"][0]["name"] = "Changed meanwhile"
    sample.put(model)
    r = _repeat(sample, apply=True, version=version)
    assert r.status_code == 409 and "was changed since" in r.json()["detail"]["message"]
    assert sample.model() == model


def test_unfinished_rows_are_said_and_repeated_as_they_are(sample):
    model = sample.model()
    model["rooms"][0]["length_mm"] = None
    sample.put(model)
    look = _repeat(sample).json()
    assert any("1 entry of GF is not finished" in n for n in look["notes"]), look["notes"]
    after = _repeated(sample)["model"]
    assert next(r["length_mm"] for r in after["rooms"] if r["level"] == "FF") is None


# -- verification --------------------------------------------------------------------------------


def test_a_copy_is_never_verified_by_the_floor_it_was_copied_from(sample):
    lines = [
        ln
        for i in sample.client.post(sample.url("/takeoff")).json()["items"]
        for ln in i["lines"]
        if ln["quantity"] is not None
    ]
    prints = [ln["fingerprint"] for ln in lines]
    r = sample.client.post(sample.url("/review"), json={"fingerprints": prints})
    assert r.json()["changed"] == len(lines) > 50
    _repeated(sample)
    shown = [
        ln
        for i in sample.client.post(sample.url("/takeoff")).json()["items"]
        for ln in i["lines"]
        if ln["quantity"] is not None
    ]
    by_level = {lv: {ln["status"] for ln in shown if ln["level"] == lv} for lv in ("GF", "FF")}
    assert by_level["GF"] == {"VERIFIED"}  # nothing of GF changed
    assert "VERIFIED" not in by_level["FF"]


def test_a_doubt_is_repeated_with_the_entry(sample):
    model = sample.model()
    room_ = model["rooms"][0]
    room_["review_note"] = "Name read once by AI"
    sample.put(model)
    look = _repeat(sample).json()
    assert any("1 review note" in n for n in look["notes"]), look["notes"]
    after = _repeated(sample)["model"]
    (copied,) = [r for r in after["rooms"] if r.get("copy_of") == room_["id"]]
    assert copied["review_note"] == "Name read once by AI"
    shown = sample.client.post(sample.url("/takeoff")).json()["items"]
    status = {ln["status"] for i in shown for ln in i["lines"] if copied["id"] in ln["sources"]}
    assert status == {"NEEDS_REVIEW"}


# -- whose the copies are ------------------------------------------------------------------------


def test_the_copies_are_recorded_as_a_typical_floor_of_the_drawing(sample):
    first = sample.store.drawing_entry(sample.pid, sample.did)["applied"]
    model = _repeated(sample, targets=("FF", "SF"))["model"]
    entry = sample.store.drawing_entry(sample.pid, sample.did)
    assert (entry["level"], entry["applied"]) == ("GF", first)
    for lv in ("FF", "SF"):
        record = entry["applied_also"][lv]
        assert record["repeated_from"] == "GF"
        assert (record["reading"], record["revision"]) == (first["reading"], first["revision"])
        assert record["entries"] == 29
    evidence = sample.store.evidence(sample.pid)
    for e in (e for key in FLOOR_KEYS for e in _on(model, "FF")[key]):
        assert e["as_read"] and e["provenance"].startswith("CAD_")
        assert evidence[e["id"]] == evidence[e["copy_of"]]
        assert evidence[e["id"]]["drawing"] == sample.did


def test_copies_of_what_no_drawing_gave_claim_none(sample):
    """A room typed by hand, and a floor whose drawing was deleted since."""
    model = sample.model()
    hand = {"id": "GF-X", "level": "GF", "name": "Lobby", "length_mm": 2000, "breadth_mm": 1000}
    model["rooms"].append(hand)
    sample.put(model)
    after = _repeated(sample)["model"]
    (lobby,) = [r for r in after["rooms"] if r.get("copy_of") == "GF-X"]
    assert "as_read" not in lobby and lobby.get("provenance") in (None, "USER_INPUT")
    assert lobby["id"] not in sample.store.evidence(sample.pid)

    r = sample.client.delete(sample.url(f"/drawings/{sample.did}?confirm=true"))
    assert r.status_code == 204, r.text
    after = _repeated(sample, targets=("SF",))["model"]
    evidence = sample.store.evidence(sample.pid)
    for e in (e for key in FLOOR_KEYS for e in _on(after, "SF")[key]):
        assert e["copy_of"] and "as_read" not in e
        assert e.get("provenance") in (None, "USER_INPUT")
        assert e["id"] not in evidence


def test_a_drawing_of_a_replaced_floor_is_not_said_to_be_applied_there(sample, tmp_path):
    """Another plan was applied to FF; GF repeated over it takes its entries away."""
    other = sample.upload(drawing_builder.build_floor_plan(tmp_path / "ff.pdf"))
    assert _apply(sample, other, "FF").status_code == 200
    _repeated(sample, replace=True)
    entry = sample.store.drawing_entry(sample.pid, other)
    assert not entry.get("applied") and not entry.get("applied_also") and not entry.get("level")
    assert "FF" in sample.store.drawing_entry(sample.pid, sample.did)["applied_also"]


def test_a_repeated_floor_and_its_source_can_be_renamed(sample):
    """What names either level is renamed with it, so the two are still known to be alike."""
    _repeated(sample)
    _renamed(sample, "GF", "G")
    model = _renamed(sample, "FF", "1F")["model"]
    entry = sample.store.drawing_entry(sample.pid, sample.did)
    assert entry["applied"]["level"] == "G" and list(entry["applied_also"]) == ["1F"]
    assert entry["applied_also"]["1F"]["repeated_from"] == "G"
    assert [r["level"] for r in model["levels"][1]["repeats"]] == ["G"]


# -- the drawing revised, or applied elsewhere ---------------------------------------------------


def test_a_revised_typical_floor_is_out_of_date_on_every_copy(sample, monkeypatch):
    """The plan is revised: each repeated floor is named, and brought up to date on its own with
    what a person set on it."""
    model = _repeated(sample, targets=("FF", "SF"))["model"]
    for r in model["rooms"]:
        if r["level"] == "SF" and r["name"] == "STORE":
            r["finishes"]["flooring"] = "vitrified"
    sample.put(model)
    assert of(sample.check(), STALE) == []
    _revise(sample, monkeypatch, **_moved_wall())
    found = of(sample.check(), STALE)
    assert [f["fixes"][0]["value"] for f in found] == ["GF", "FF", "SF"]
    assert "since it was applied to GF (" in found[0]["text"]
    assert "since FF was repeated from GF (it has revision 2 now): " in found[1]["text"]
    # Applied to the floor repeated: the copies stay as they are, and are still named.
    assert _fix(sample, found[0]).status_code == 200
    assert _stores(sample) == {"GF": 5100, "FF": 5700, "SF": 5700}
    left = of(sample.check(), STALE)
    assert [f["fixes"][0]["value"] for f in left] == ["FF", "SF"]
    for finding in left:
        assert _fix(sample, finding).status_code == 200
    assert _stores(sample) == {"GF": 5100, "FF": 5100, "SF": 5100}
    assert of(sample.check(), STALE) == []
    # One floor each, with SF's own finish; and still said to be copies.
    after = sample.model()
    assert {len(_on(after, lv)["rooms"]) for lv in ("GF", "FF", "SF")} == {6}
    stores = {r["level"]: r for r in after["rooms"] if r["name"] == "STORE"}
    assert {lv: r["finishes"]["flooring"] for lv, r in stores.items()} == {
        "GF": "kota",
        "FF": "kota",
        "SF": "vitrified",
    }
    assert stores["SF"]["copy_of"] == stores["GF"]["id"]
    assert all(r.get("copy_of") for r in _on(after, "FF")["rooms"])


def _delete_drawing(p):
    r = p.client.delete(p.url(f"/drawings/{p.did}?confirm=true"))
    assert r.status_code == 204, r.text


def test_deleting_the_drawing_asks_and_leaves_every_floor(sample):
    _repeated(sample)
    totals = _totals(sample)
    r = sample.client.delete(sample.url(f"/drawings/{sample.did}"))
    assert r.status_code == 409 and "29 on GF, 29 on FF" in r.json()["detail"]
    _delete_drawing(sample)
    assert _totals(sample) == totals
    (gone,) = of(sample.check(), "DRAWING_DELETED")
    assert "29 on GF, 29 on FF" in gone["text"]


def test_a_floors_own_plan_is_not_added_to_the_repeated_one_unasked(sample, tmp_path):
    """The plan of FF arrives after GF was repeated there. Its entries are asked about, also
    those of a floor that claims no drawing: they would be measured twice."""
    _repeated(sample)
    own = sample.upload(drawing_builder.build_floor_plan(tmp_path / "ff.pdf"))
    r = _apply(sample, own, "FF")
    assert r.status_code == 409
    assert "FF was repeated from GF" in r.json()["detail"], r.text

    _delete_drawing(sample)
    _repeated(sample, targets=("SF",))
    r = _apply(sample, own, "SF")
    assert r.status_code == 409
    assert "SF was repeated from GF" in r.json()["detail"], r.text
    assert _apply(sample, own, "SF", replace=True).status_code == 200  # a person was asked


# -- structural drawings -------------------------------------------------------------------------


@pytest.fixture
def frame(tmp_path):
    """A framing plan, read: 6 columns, beams and slabs."""
    p = Project(tmp_path)
    p.did = p.upload(drawing_builder.build_framing_plan(tmp_path / "typ.pdf"))
    r = p.client.post(p.url(f"/drawings/{p.did}/read"), json={"kind": "structural"})
    assert r.status_code == 200, r.text
    return p


MEMBERS = ("columns", "frame_beams", "slabs")


def _members(model, lv):
    """How many columns, beams and slabs a level has."""
    on = _on(model, lv, MEMBERS)
    return {key: sum(e.get("count", 1) for e in on[key]) for key in MEMBERS}


def _again(p, *levels):
    """The drawing read again since: applied again to the levels by the check's fixes."""
    entry = p.store.drawing_entry(p.pid, p.did)
    old = {**entry["applied"], "reading": "old"}
    also = {k: {**v, "reading": "old"} for k, v in entry["applied_also"].items()}
    p.store.update_drawing(p.pid, p.did, applied=old, applied_also=also)
    for lv in levels:
        found = of(p.check(), STALE)
        r = _fix(p, next(f for f in found if f["fixes"][0]["value"] == lv))
        assert r.status_code == 200, r.text


@pytest.mark.parametrize("columns_level", [None, "GF"])
def test_a_repeated_frame_is_applied_again_with_its_columns(frame, columns_level):
    """The plan's columns stand on the floor itself: on each copy they are its own. Left to
    itself, a framing plan with columns on other levels is taken for the one of the floor above,
    and its columns are left out: applied again as before, they are not."""
    more = {} if columns_level is None else {"columns_level": columns_level}
    assert _apply(frame, frame.did, "GF", **more).status_code == 200
    _repeated(frame, targets=("FF", "SF"))
    entry = frame.store.drawing_entry(frame.pid, frame.did)
    assert {lv: r["columns_level"] for lv, r in entry["applied_also"].items()} == {
        "FF": "FF",
        "SF": "SF",
    }
    before = _members(frame.model(), "GF")
    assert before["columns"] == 6
    assert _members(frame.model(), "FF") == _members(frame.model(), "SF") == before
    model = frame.model()
    for c in model["columns"]:
        c["as_read"]["count"] = c["count"] = 5  # as an earlier reading had it
    frame.put(model)
    _again(frame, "GF", "FF")
    after = frame.model()
    assert _members(after, "GF") == _members(after, "FF") == before
    assert _members(after, "SF")["columns"] == 5


def test_columns_that_came_with_the_floor_above_claim_no_drawing(frame):
    """The plan of FF put its columns on GF, the storey below. GF repeated: the copies of those
    columns are no application of the plan, so a revision is not said to reach them."""
    assert _apply(frame, frame.did, "FF", columns_level="GF").status_code == 200
    model = _repeated(frame, "GF", ("SF",))["model"]
    columns = _on(model, "SF", MEMBERS)["columns"]
    assert columns and all("as_read" not in c and c["copy_of"] for c in columns)
    assert {c["provenance"] for c in columns} == {"USER_INPUT"}
    entry = frame.store.drawing_entry(frame.pid, frame.did)
    assert "SF" not in entry["applied_also"]
    assert not {c["id"] for c in columns} & set(frame.store.evidence(frame.pid))


def test_columns_scheduled_by_floor_are_not_claimed_for_another_floor(frame):
    """The schedule gives C1 a size from GF to FF: what it is on SF is for a person to say. The
    beams and slabs are the plan's on SF too."""
    ex = frame.store.extraction(frame.pid, frame.did)
    box = (0, 0, 9, 9)
    row = ColumnScheduleRow(tag="C1", bbox=box, width_mm=300, depth_mm=300, levels="GF TO FF")
    ex.structural_schedules.append(
        StructuralSchedule(kind="column", heading="COLUMN SCHEDULE", bbox=box, columns=[row])
    )
    frame.store.save_extraction(frame.pid, frame.did, ex)
    assert _apply(frame, frame.did, "GF", columns_level="GF").status_code == 200
    on = _on(_repeated(frame, targets=("SF",))["model"], "SF", MEMBERS)
    assert on["columns"] and all("as_read" not in c for c in on["columns"])
    assert all(e["as_read"] for key in ("frame_beams", "slabs") for e in on[key])
    record = frame.store.drawing_entry(frame.pid, frame.did)["applied_also"]["SF"]
    assert record["columns_level"] == ""


def test_a_column_takes_the_type_its_mark_has_on_the_floor():
    raw = sample_data("sample_frame.yaml")
    mark = next(c for c in raw["columns"] if c["level"] == "GF")["type"]
    size = next(t for t in raw["column_types"] if t["tag"] == mark)
    raw["column_types"].append({**size, "tag": f"{mark}-F2"})
    on = _on(repeat_level(raw, "GF", "F2", parts=FRAME, at="x").model, "F2", ("columns",))
    assert f"{mark}-F2" in {c["type"] for c in on["columns"]}


# -- the floor repeated is changed after ---------------------------------------------------------

CHANGED = "FLOOR_CHANGED_SINCE_REPEATED"


def _room(model, lv, name="STORE"):
    return next(r for r in model["rooms"] if r["level"] == lv and r["name"] == name)


def test_a_change_on_the_floor_repeated_is_found_on_every_copy(sample):
    """STORE of GF gets another floor finish after GF was repeated: FF and SF still have the old
    one, and nobody would know."""
    _repeated(sample, targets=("FF", "SF"))
    assert of(sample.check(), CHANGED) == []
    model = sample.model()
    _room(model, "GF")["finishes"]["flooring"] = "vitrified"
    sample.put(model)
    found = of(sample.check(), CHANGED)
    ids = [_room(model, lv)["id"] for lv in ("GF", "FF", "SF")]
    assert [f["text"] for f in found] == [
        f"GF was changed since {lv} was repeated from it: STORE ({ids[0]}) changed."
        for lv in ("FF", "SF")
    ]
    assert [(f["severity"], f["tab"], f["targets"]) for f in found] == [
        ("check", "levels", [ids[1]]),
        ("check", "levels", [ids[2]]),
    ]
    # The same change made on FF: FF is alike again. SF is left as it is, by a person's word.
    _room(model, "FF")["finishes"]["flooring"] = "vitrified"
    sample.put(model)
    (left,) = of(sample.check(), CHANGED)
    assert left["key"] == found[1]["key"]
    assert sample.seen([left], note="SF keeps kota").status_code == 200
    assert of(sample.check(), CHANGED)[0]["seen"]
    # Changed once more: another finding, open.
    _room(model, "GF")["finishes"]["flooring"] = "ceramic"
    sample.put(model)
    assert [bool(f["seen"]) for f in of(sample.check(), CHANGED)] == [False, False]


def test_a_floor_made_to_differ_is_not_a_change(sample):
    model = _repeated(sample)["model"]
    room_ = _room(model, "FF")
    room_["finishes"]["flooring"] = "vitrified"
    room_["length_mm"] = 5000
    model["levels"][1]["plaster_height_mm"] = 2700
    model["rooms"].append(
        {"id": "x", "level": "FF", "name": "Lobby", "length_mm": 1, "breadth_mm": 1}
    )
    model["walls"] = [w for n, w in enumerate(model["walls"]) if w["level"] != "FF" or n % 3]
    sample.put(model)
    assert of(sample.check(), CHANGED) == []


def test_entries_added_removed_and_heights_and_lines_changed_are_said(sample):
    model = sample.model()
    railing = {"level": "GF", "description": "Railing", "nos": 1, "length_mm": 4000}
    model["boq_items"][0]["extra_lines"] = [{**railing, "breadth_mm": 230, "height_mm": 900}]
    sample.put(model)
    model = _repeated(sample)["model"]
    gone = _on(model, "GF")["walls"][0]
    model["walls"] = [w for w in model["walls"] if w["id"] != gone["id"]]
    for o in model["openings"]:
        if o.get("wall") == gone["id"]:
            o["wall"] = None
    model["rooms"].append(
        {"id": "new", "level": "GF", "name": "Lobby", "length_mm": 1, "breadth_mm": 1}
    )
    model["levels"][0]["plaster_height_mm"] = 3100
    model["boq_items"][0]["extra_lines"][0]["length_mm"] = 5000
    # What a person measured on the drawing's own entry is not brought by applying the drawing.
    _room(model, "GF")["length_mm"] = 5650
    sample.put(model)
    (found,) = of(sample.check(), CHANGED)
    text = found["text"]
    assert text.startswith("GF was changed since FF was repeated from it: STORE (")
    for said in (
        ") changed",
        f"{gone['id']} is not on it now",
        "Lobby (new) added",
        "its heights changed",
        "the lines typed for item 1 changed",
    ):
        assert said in text, text


def test_what_a_revision_changes_is_left_to_the_drawings_own_finding(sample, monkeypatch):
    """The plan revised and applied to GF: FF is out of date by the drawing, and is said to be so
    once, not twice."""
    _repeated(sample)
    _revise(sample, monkeypatch, **_moved_wall())
    assert _fix(sample, of(sample.check(), STALE)[0]).status_code == 200
    view = sample.check()
    assert [f["fixes"][0]["value"] for f in of(view, STALE)] == ["FF"]
    assert of(view, CHANGED) == [], of(view, CHANGED)
    assert _fix(sample, of(view, STALE)[0]).status_code == 200
    assert of(sample.check(), CHANGED) == []


def test_copies_that_claim_no_drawing_are_told_of_its_revision(frame):
    """The columns that came with the plan of the floor above are copied as typed. The plan read
    again with one column fewer, and applied: the copies are found by comparing the floors."""
    assert _apply(frame, frame.did, "FF", columns_level="GF").status_code == 200
    model = _repeated(frame, "GF", ("SF",))["model"]
    column = _on(model, "GF", MEMBERS)["columns"][0]
    column["count"] = column["as_read"]["count"] = 5  # as a new reading gives it
    frame.put(model)
    (found,) = of(frame.check(), CHANGED)
    assert f"{column['id']} changed" in found["text"]


def test_a_floor_whose_source_is_gone_is_said_not_to_be_compared(sample):
    model = _repeated(sample)["model"]
    model["levels"] = model["levels"][1:]
    for key in FLOOR_KEYS:
        model[key] = [e for e in model[key] if e["level"] != "GF"]
    sample.put(model)
    view = sample.check()
    assert of(view, CHANGED) == []
    assert any(
        x.startswith("FF was repeated from GF, which is not in the model")
        for x in view["not_checked"]
    )


def test_repeated_again_a_floor_is_up_to_date(sample):
    _repeated(sample)
    model = sample.model()
    _room(model, "GF")["finishes"]["flooring"] = "vitrified"
    sample.put(model)
    assert len(of(sample.check(), CHANGED)) == 1
    after = _repeated(sample, replace=True)["model"]
    assert _room(after, "FF")["finishes"]["flooring"] == "vitrified"
    assert of(sample.check(), CHANGED) == [] == of(sample.check(), STALE)
    assert len(after["levels"][1]["repeats"]) == 1


# -- the workbook and the baselines --------------------------------------------------------------


def test_the_workbook_measures_and_sums_every_floor(sample):
    """Every sheet with the copies: their own lines on the Measurement sheet, a column each on the
    Abstract, the schedules, and every formula recalculated as Excel does."""
    totals = _totals(sample)
    r = sample.client.post(
        sample.url("/levels/repeat"),
        json={
            "level": "GF",
            "targets": [{"id": "1F", "name": "First Floor"}, {"id": "2F", "name": "Second Floor"}],
            "apply": True,
        },
    )
    assert r.status_code == 200, r.text
    data = sample.client.get(sample.url("/export.xlsx")).content
    wf = openpyxl.load_workbook(io.BytesIO(data))
    wv = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    formulas = 0
    for ws in wf.worksheets:
        for cell in (c for cells in ws.iter_rows() for c in cells):
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cached = wv[ws.title][cell.coordinate].value
                if isinstance(cached, int | float):
                    got = excel_eval(cell.value, wv[ws.title], cell.row, wv)
                    assert got == pytest.approx(cached), (ws.title, cell.coordinate)
                    formulas += 1
    assert formulas > 400
    rows = list(wv["Abstract"].iter_rows(min_row=5, values_only=True))
    assert rows[0][4:8] == ("Ground Floor", "First Floor", "Second Floor", "Total")
    for row in rows[1:]:
        if row[1] in totals:
            # Three floors alike: a third of the total each.
            one = float(totals[row[1]])
            assert row[4:7] == pytest.approx((one, one, one)), row[1]
            assert row[7] == pytest.approx(3 * one) and row[8] == pytest.approx(0)
    schedules = [
        tuple(c for c in r if c is not None) for r in wv["Schedules"].iter_rows(values_only=True)
    ]
    assert ("D1", "Door", 1000, 2100, 0, 2100, 2.1, 3, 3, 3, 9) in schedules
    assert sum(1 for r in schedules if r[1:2] == ("Second Floor",)) == 6  # its rooms
    review = " ".join(str(c) for r in wv["Review"].iter_rows(values_only=True) for c in r if c)
    assert "First Floor (1F) and Second Floor (2F) were repeated from Ground Floor (GF)" in review


def test_the_trace_says_what_a_copy_was_made_from(sample):
    model = sample.model()
    hand = {"id": "GF-X", "level": "GF", "name": "Lobby", "length_mm": 2000, "breadth_mm": 1000}
    model["rooms"].append({**hand, "finishes": {"flooring": "kota"}})
    sample.put(model)
    model = _repeated(sample)["model"]
    _room(model, "FF")["length_mm"] = 5500
    sample.put(model)
    trace = _trace(sample)
    store, lobby = (_room(model, "GF", name)["id"] for name in ("STORE", "Lobby"))
    assert "CAD_GEOMETRY" in _of(trace, store)
    assert not any("copy of" in how for sources, how in trace if "FF-" not in sources)
    copied = f"CAD_GEOMETRY [copy of {store}; by hand: length_mm 5500 (read 5700)]"
    assert copied in _of(trace, _room(model, "FF")["id"])
    assert _of(trace, _room(model, "FF", "Lobby")["id"]) == {f"USER_INPUT [copy of {lobby}]"}


def test_changes_lists_the_repeated_floor_as_added(sample):
    made = sample.client.post(sample.url("/baselines"), json={"label": "Before"}).json()
    totals = _totals(sample)
    _repeated(sample)
    r = sample.client.get(sample.url(f"/baselines/{made['id']}/changes"))
    assert r.status_code == 200, r.text
    lines = r.json()["lines"]
    assert lines and {(ln["change"], ln["level"]) for ln in lines} == {("added", "FF")}
    assert {i["code"]: Decimal(i["difference"]) for i in r.json()["items"]} == totals
