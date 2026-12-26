"""Sizes, counts and types a person changes after a drawing gave them: the entry keeps what the
drawing said, the Trace says what is by hand, and applying the drawing again keeps it, asking
where the drawing says something else now. All synthetic."""

import copy
import io

import openpyxl
import pytest

from buildmetric.app.store import starter_model
from buildmetric.drawing import extract_drawing
from buildmetric.drawing.draft_structure import apply_structure
from buildmetric.model import hand
from buildmetric.model.building import ProjectModel
from buildmetric.samples import plan
from tests import drawing_builder
from tests.test_checker import Project, of
from tests.test_drawing_ownership import _apply, _totals
from tests.test_stale_levels import SIZES, _fix, _moved_wall, _revise, _window

STORE = "GF-STORE-5700x3000"


@pytest.fixture
def sample(tmp_path):
    """The sample project (synthetic): its floor plan applied to GF, and completed."""
    p = Project(tmp_path)
    p.pid = p.client.post("/api/samples/project").json()["id"]
    p.did = p.store.meta(p.pid)["drawings"][0]["id"]
    return p


def _entry(model, key, entry_id):
    name = "tag" if key.endswith("_types") else "id"
    return next(e for e in model[key] if e[name] == entry_id)


def _change(p, key, entry_id, **values):
    """What a person does on a tab: other values in one row, saved."""
    model = p.model()
    _entry(model, key, entry_id).update(values)
    assert p.put(model)["problems"] == []


def _room(p, name="STORE"):
    return next(r for r in p.model()["rooms"] if r["name"] == name)


def _trace(p):
    """The Trace sheet as [(sources, how obtained)]."""
    r = p.client.get(p.url("/export.xlsx"))
    assert r.status_code == 200, r.text
    rows = list(openpyxl.load_workbook(io.BytesIO(r.content))["Trace"].iter_rows(values_only=True))
    head = next(i for i, r in enumerate(rows) if "How obtained" in r)
    sources, how = (rows[head].index(x) for x in ("Measured from", "How obtained"))
    return [(r[sources] or "", r[how] or "") for r in rows[head + 1 :]]


def _of(trace, source):
    """How the Trace says one source was obtained, on every line measured from it."""
    said = set()
    for sources, how in trace:
        names = sources.split(", ")
        if source in names:
            said.add(how if len(names) == 1 else (how, names.index(source)))
    return said


# -- the reproduction ----------------------------------------------------------------------------


def test_a_size_typed_over_a_read_one_is_said_to_be_by_hand(sample):
    """STORE read as 5700 and typed as 5500 used to be traced as CAD_GEOMETRY, p.1."""
    assert not any("by hand:" in how for _, how in _trace(sample))
    _change(sample, "rooms", STORE, length_mm=5500)
    trace = _trace(sample)
    changed = "CAD_GEOMETRY [by hand: length_mm 5500 (read 5700)]"
    mine = [how for sources, how in trace if STORE in sources.split(", ")]
    assert mine and all(changed in how for how in mine)
    assert not any("by hand:" in how for sources, how in trace if STORE not in sources.split(", "))
    # Typed back, it is the drawing's again.
    _change(sample, "rooms", STORE, length_mm=5700)
    assert not any("by hand:" in how for _, how in _trace(sample))


def test_a_size_typed_over_a_read_one_survives_applying_again(sample):
    """The reproduction: applying the same drawing again brought 5700 back, with a note that
    said sizes come from the drawing and did not name the room."""
    before = _totals(sample)
    _change(sample, "rooms", STORE, length_mm=5500)
    typed = _totals(sample)
    assert typed != before
    r = _apply(sample, sample.did, replace=True)
    assert r.status_code == 200, r.text
    assert _room(sample)["length_mm"] == 5500 and _totals(sample) == typed
    assert (
        f"Changed by hand, and kept: {STORE}: length_mm 5500 (the drawing says 5700)."
        in r.json()["notes"]
    )
    assert "review_note" not in _room(sample)  # the drawing says nothing new: nothing to decide
    # However often, and the drawing's own value is still known.
    assert _apply(sample, sample.did, again=True).status_code == 200
    assert hand.by_hand(_room(sample)) == {"length_mm": (5500, 5700)}


# -- the drawing says something else now ---------------------------------------------------------


def test_a_value_by_hand_and_a_revision_ask_the_person(sample, monkeypatch):
    _change(sample, "rooms", STORE, length_mm=5500)
    _revise(sample, monkeypatch, **_moved_wall())
    r = _apply(sample, sample.did, replace=True)
    assert r.status_code == 200, r.text
    store = _room(sample)
    assert store["length_mm"] == 5500
    assert store["review_note"] == (
        "Set by hand: length_mm 5500 (the drawing says 5100 now, 5700 before). Keep it, or enter "
        "the drawing's; then clear this note"
    )
    assert any(
        n.startswith(f"To decide (each has a review note): {store['id']}")
        for n in r.json()["notes"]
    )
    lines = [
        ln
        for item in sample.client.post(sample.url("/takeoff")).json()["items"]
        for ln in item["lines"]
        if store["id"] in ln["sources"]
    ]
    assert lines and {ln["status"] for ln in lines} == {"NEEDS_REVIEW"}
    # What nobody changed is the revision's, without a question: the bedroom beside it.
    bedroom = next(r for r in sample.model()["rooms"] if r["length_mm"] == 4200)
    assert "review_note" not in bedroom and hand.by_hand(bedroom) == {}

    # Applied again before it is decided, the question stays; cleared, it stays cleared.
    assert _apply(sample, sample.did, again=True).status_code == 200
    assert _room(sample)["review_note"] == store["review_note"]
    _change(sample, "rooms", store["id"], review_note=None)
    assert _apply(sample, sample.did, again=True).status_code == 200
    assert _room(sample)["length_mm"] == 5500 and not _room(sample).get("review_note")
    # And the drawing's value entered is the drawing's.
    _change(sample, "rooms", store["id"], length_mm=5100)
    assert hand.by_hand(_room(sample)) == {}


def test_counts_walls_faces_and_tags_changed_by_hand_are_kept(sample):
    model = sample.model()
    rooms, openings = model["rooms"], model["openings"]
    twice = next(r for r in rooms if r["count"] == 2)
    twice["count"] = 3
    wall = _entry(model, "walls", "GF-W1")
    wall.update(length_mm=8400, thickness_mm=250)
    face = model["external_faces"][0]
    face["length_mm"] = 41000
    door = next(o for o in openings if o["type"] == "D3")
    door["type"] = "D2"
    # A door leads from the store, not from the corridor alone, and stands in another wall.
    entrance = next(o for o in openings if len(o["spaces"]) == 1 and o["type"] == "D1")
    entrance.update(spaces=[*entrance["spaces"], STORE], wall="GF-W2")
    assert sample.put(model)["problems"] == []
    assert _apply(sample, sample.did, replace=True).status_code == 200
    after = sample.model()
    assert _entry(after, "rooms", twice["id"])["count"] == 3
    assert hand.by_hand(_entry(after, "walls", "GF-W1")) == {
        "length_mm": (8400, 8460),
        "thickness_mm": (250, 230),
    }
    assert after["external_faces"][0]["length_mm"] == 41000
    assert _entry(after, "openings", door["id"])["type"] == "D2"
    kept = _entry(after, "openings", entrance["id"])
    assert (kept["spaces"], kept["wall"]) == (entrance["spaces"], "GF-W2")


def test_rooms_chosen_by_hand_follow_the_rooms_and_go_with_them(sample, monkeypatch):
    """The rooms of an opening chosen by hand: under their new ids after a revision, and the
    drawing's again where a chosen room is no longer in the model."""
    model = sample.model()
    entrance = next(o for o in model["openings"] if len(o["spaces"]) == 1 and o["type"] == "D1")
    entrance["spaces"] = [*entrance["spaces"], STORE]
    assert sample.put(model)["problems"] == []
    _revise(sample, monkeypatch, **_moved_wall())
    assert _apply(sample, sample.did, replace=True).status_code == 200
    now = _room(sample)["id"]
    assert now == "GF-STORE-5100x3000"
    assert now in _entry(sample.model(), "openings", entrance["id"])["spaces"]

    model = sample.model()
    model["rooms"] = [r for r in model["rooms"] if r["id"] != now]
    extra = {"id": "ANNEXE", "level": "GF", "name": "Annexe", "length_mm": 3000, "breadth_mm": 3000}
    model["rooms"].append(extra)
    _entry(model, "openings", entrance["id"])["spaces"] = [entrance["spaces"][0], "ANNEXE"]
    sample.put(model)
    model = sample.model()
    model["rooms"] = [r for r in model["rooms"] if r["id"] != "ANNEXE"]
    sample.put(model)
    assert _apply(sample, sample.did, replace=True).status_code == 200
    assert _entry(sample.model(), "openings", entrance["id"])["spaces"] == [entrance["spaces"][0]]


def test_values_by_hand_on_an_entry_not_read_again_are_named(sample, monkeypatch):
    _change(sample, "rooms", STORE, length_mm=5500)
    gone = [r for r in plan.ROOMS if r[0] != "STORE"]
    walls = [w for w in plan.WALLS if w != (0, 8690, 11790, 8920)]  # no wall closes the rooms below
    _revise(sample, monkeypatch, ROOMS=gone, WALLS=walls)
    r = _apply(sample, sample.did, replace=True)
    assert r.status_code == 200, r.text
    assert any(
        n.startswith("Not read again") and f"{STORE}: length_mm 5500 (read 5700)" in n
        for n in r.json()["notes"]
    )


# -- projects applied before what a drawing gave was kept -----------------------------------------


def _older(p):
    """The project as an older BuildMetric left it: no entry says what the drawing gave it."""
    model = p.store.model(p.pid)
    for entries in model.values():
        for e in entries if isinstance(entries, list) else []:
            e.pop("as_read", None)
    p.store.save_model(p.pid, model, reason="as an older BuildMetric saved it")


def test_an_older_project_keeps_what_differs_from_the_same_reading(sample):
    _older(sample)
    _change(sample, "rooms", STORE, length_mm=5500)
    assert _apply(sample, sample.did, replace=True).status_code == 200
    # The drawing reads as it did when it was applied: only a person can have changed it.
    assert _room(sample)["length_mm"] == 5500
    assert hand.by_hand(_room(sample)) == {"length_mm": (5500, 5700)}


def test_an_older_project_asks_where_nobody_knows(sample, monkeypatch):
    _older(sample)
    _change(sample, "rooms", STORE, length_mm=5500)
    _revise(sample, monkeypatch, **_moved_wall())
    assert _apply(sample, sample.did, replace=True).status_code == 200
    store = _room(sample)
    assert store["length_mm"] == 5100
    assert store["review_note"] == (
        "Taken from the drawing again: length_mm 5100 (the model had 5500). If the earlier value "
        "was set by hand, enter it again; then clear this note"
    )


# -- door and window types -----------------------------------------------------------------------


def test_a_window_type_changed_by_hand_is_traced_and_kept(sample, monkeypatch):
    _change(sample, "opening_types", "W1", height_mm=1400)
    trace = _trace(sample)
    windows = [e["id"] for e in sample.model()["openings"] if e["type"] == "W1"]
    said = [how for sources, how in trace if set(windows) & set(sources.split(", "))]
    assert said and all("type W1 by hand: height_mm 1400 (read 1500)" in how for how in said)
    assert _apply(sample, sample.did, replace=True).status_code == 200
    assert _entry(sample.model(), "opening_types", "W1")["height_mm"] == 1400

    # The schedule's size taken on the Check tab is the drawing's again.
    (found,) = of(sample.check(), SIZES)
    assert _fix(sample, found).status_code == 200
    assert hand.by_hand(_entry(sample.model(), "opening_types", "W1")) == {}
    assert not any("by hand:" in how for _, how in _trace(sample))

    # Kept from the first issue when the schedule changes, it was read, not typed.
    _revise(sample, monkeypatch, **_window("1500X1200", "2100"))
    assert _apply(sample, sample.did, replace=True).status_code == 200
    kept = _entry(sample.model(), "opening_types", "W1")
    assert kept["height_mm"] == 1500 and hand.by_hand(kept) == {}
    assert len(of(sample.check(), SIZES)) == 1


def test_a_type_a_person_entered_is_not_said_to_be_the_drawings(sample):
    """An opening drawn with a tag the schedule does not have: its size is a person's."""
    model = sample.model()
    window = next(o for o in model["openings"] if o["type"] == "W2")
    w2 = _entry(model, "opening_types", "W2")
    typed = {k: w2[k] for k in ("kind", "width_mm", "height_mm", "sill_mm")}
    model["opening_types"].append({"tag": "W9", **typed, "provenance": "USER_INPUT"})
    window["type"] = "W9"
    window.pop("as_read")  # as if the drawing had tagged it W9
    assert sample.put(model)["problems"] == []
    said = [how for sources, how in _trace(sample) if window["id"] in sources.split(", ")]
    assert said and all("[type W9 entered by hand]" in how for how in said)


# -- structure ------------------------------------------------------------------------------------


@pytest.fixture
def foundation(tmp_path):
    return extract_drawing(
        drawing_builder.build_foundation_plan(tmp_path / "fdn.pdf"), kind="structural"
    )


@pytest.fixture
def framing(tmp_path):
    return extract_drawing(
        drawing_builder.build_framing_plan(tmp_path / "ff.pdf"), kind="structural"
    )


def _again(draft, ex, level, **options):
    return apply_structure(
        draft.model, ex, level, replace=True, previous_evidence=draft.evidence, **options
    )


def _with_row(ex, kind, tag, **values):
    """The same drawing with other values in one schedule row."""
    changed = ex.model_copy(deep=True)
    for schedule in changed.structural_schedules:
        rows = getattr(schedule, kind)
        for i, row in enumerate(rows):
            if row.tag == tag:
                rows[i] = row.model_copy(update=values)
    return changed


def test_a_footing_type_changed_by_hand_is_kept(foundation):
    """F2's schedule says 2000 x 1800 x 450; a person made it 500 deep. Applying again used to
    write 450 over it."""
    draft = apply_structure(starter_model("Synthetic"), foundation, "FDN")
    _entry(draft.model, "footing_types", "F2")["depth_mm"] = 500
    again = _again(draft, foundation, "FDN")
    f2 = _entry(again.model, "footing_types", "F2")
    assert f2["depth_mm"] == 500 and "review_note" not in f2
    assert any("type F2: depth_mm 500 (the drawing says 450)" in n for n in again.notes)
    assert not any("replaced by the schedule's values" in n for n in again.notes)
    # A new issue of the schedule: the type nobody changed follows it, the other one asks.
    revised = _with_row(foundation, "footings", "F2", depth_mm=600)
    f2 = _entry(_again(again, revised, "FDN").model, "footing_types", "F2")
    assert f2["depth_mm"] == 500
    assert f2["review_note"].startswith(
        "Set by hand: depth_mm 500 (the drawing says 600 now, 450 before)."
    )
    untouched = _again(apply_structure(starter_model("S"), foundation, "FDN"), revised, "FDN")
    assert _entry(untouched.model, "footing_types", "F2")["depth_mm"] == 600
    assert "Type F2: depth_mm 450 replaced by the schedule's values." in untouched.notes


def test_a_type_entered_before_its_schedule_was_read_is_kept_and_asked(foundation):
    model = starter_model("Synthetic")
    typed = {"tag": "F2", "length_mm": 2000, "breadth_mm": 1800, "depth_mm": 500}
    model["footing_types"] = [{**typed, "provenance": "USER_INPUT"}]
    draft = apply_structure(model, foundation, "FDN")
    f2 = _entry(draft.model, "footing_types", "F2")
    assert f2["depth_mm"] == 500
    assert "Set by hand: depth_mm 500 (the drawing says 450)." in f2["review_note"]


def test_a_column_made_rectangular_by_hand_stays_so(foundation):
    """C2 is scheduled 450 dia. Its size is one value: a rectangle by hand is not given the
    drawing's diameter besides."""
    draft = apply_structure(starter_model("Synthetic"), foundation, "FDN")
    c2 = _entry(draft.model, "column_types", "C2")
    c2.pop("diameter_mm")
    c2.update(width_mm=400, depth_mm=450)
    c1 = _entry(draft.model, "column_types", "C1")
    c1["depth_mm"] = 500
    again = _again(draft, foundation, "FDN")
    c2 = _entry(again.model, "column_types", "C2")
    assert (c2["width_mm"], c2["depth_mm"], c2.get("diameter_mm")) == (400, 450, None)
    assert _entry(again.model, "column_types", "C1")["depth_mm"] == 500
    # Applied to another storey, the schedule says the same C1 as it did: no type C1-GF is made.
    upper = apply_structure(again.model, foundation, "GF", bars=False)
    assert [t["tag"] for t in upper.model["column_types"]] == ["C1", "C2"]
    assert _entry(upper.model, "column_types", "C1")["depth_mm"] == 500


def test_beams_and_slabs_changed_by_hand_are_kept(framing):
    draft = apply_structure(starter_model("Synthetic"), framing, "FF", columns_level="GF")
    beam = _entry(draft.model, "frame_beams", "FF-FB1")
    beam.update(depth_mm=500, description="Beam (FB1) 230 X 500", count=5)
    slab = _entry(draft.model, "slabs", "FF-S1")
    slab.update(thickness_mm=150, openings=[])  # the duct is closed
    again = _again(draft, framing, "FF", columns_level="GF")
    beam = _entry(again.model, "frame_beams", "FF-FB1")
    assert (beam["depth_mm"], beam["count"], beam["length_mm"]) == (500, 5, 3700)
    assert beam["description"] == "Beam (FB1) 230 X 500"
    slab = _entry(again.model, "slabs", "FF-S1")
    assert slab["thickness_mm"] == 150 and not slab.get("openings")


def test_a_duct_a_revision_takes_out_goes_unless_it_is_by_hand(framing):
    """The slab's cut-out was read; the new issue has none. It used to stay, as if by hand."""
    closed = framing.model_copy(deep=True)
    for s in closed.structure.slabs:
        s.openings = []
    draft = apply_structure(starter_model("Synthetic"), framing, "FF", columns_level="GF")
    assert _entry(draft.model, "slabs", "FF-S1")["openings"]
    after = _again(draft, closed, "FF", columns_level="GF")
    assert not any(s.get("openings") for s in after.model["slabs"])


def test_bars_changed_by_hand_are_kept(foundation):
    """F2's schedule gives 16 dia at 150 c/c; a person made it 12 bars of 20 dia."""
    draft = apply_structure(starter_model("Synthetic"), foundation, "FDN")
    bars = _entry(draft.model, "bar_groups", "FDN-F2-R1")
    bars.pop("spacing_mm")
    bars.pop("review_note")
    bars.update(dia_mm=20, per_member=12, mark="F2 20Ø")
    bars["from_member"]["along"] = "length"
    again = _again(draft, foundation, "FDN")
    bars = _entry(again.model, "bar_groups", "FDN-F2-R1")
    assert (bars["dia_mm"], bars["per_member"], bars.get("spacing_mm")) == (20, 12, None)
    assert (bars["mark"], bars["from_member"]["along"]) == ("F2 20Ø", "length")
    assert "review_note" not in bars  # cleared, and the schedule says the same
    said = hand.by_hand_text(bars)
    assert "dia_mm 20 (read 16)" in said and "spacing_mm none (read 150)" in said


# -- the record itself ----------------------------------------------------------------------------


def test_what_a_drawing_gave_travels_with_the_model_and_is_nobodys_to_change(sample):
    """It is in the model, so the history, a restored version and an exported file keep it."""
    _change(sample, "rooms", STORE, length_mm=5500)
    r = sample.client.post(sample.url(f"/history/{_latest(sample)}/restore?undo=true"))
    assert r.status_code == 200, r.text
    assert hand.by_hand(_room(sample)) == {}
    r = sample.client.post(sample.url(f"/history/{_latest(sample)}/restore?undo=true"))
    assert r.status_code == 200, r.text
    assert hand.by_hand(_room(sample)) == {"length_mm": (5500, 5700)}
    model = ProjectModel.model_validate(sample.model())
    room = next(r for r in model.rooms if r.id == STORE)
    assert hand.by_hand_text(room) == "length_mm 5500 (read 5700)"


def _latest(p):
    return p.client.get(p.url("/history")).json()[0]["id"]


def test_values_written_otherwise_are_not_by_hand():
    entry = {
        "length_mm": 5000,
        "cutouts": [{"description": "Column notch", "length_mm": 300, "breadth_mm": 200}],
        "wall_lengths_mm": [3000, 5000],
    }
    hand.record("rooms", entry)
    entry["cutouts"] = [{"length_mm": 300, "breadth_mm": 200, "count": 1, "description": "Notch"}]
    entry["wall_lengths_mm"] = [5000, 3000]
    assert hand.by_hand(entry) == {}
    # Read again, the words a person gave the cut-out stay.
    new = copy.deepcopy(entry) | {"cutouts": [{"length_mm": 300, "breadth_mm": 200}]}
    hand.record("rooms", new)
    assert hand.carry("rooms", entry, new).kept == []
    assert new["cutouts"][0]["description"] == "Notch"
    entry["cutouts"].append({"length_mm": 100, "breadth_mm": 100, "count": 2})
    assert hand.by_hand_text(entry) == ("cutouts 100 x 100 (2 nos) + 300 x 200 (read 300 x 200)")
