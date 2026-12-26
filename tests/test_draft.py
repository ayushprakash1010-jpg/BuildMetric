"""Turning a drawing extraction into draft model entries."""

from decimal import Decimal

import pytest

from buildmetric.app.store import starter_model
from buildmetric.drawing import DraftConflict, apply_extraction, extract_drawing
from buildmetric.inputs import validate_model_data
from tests.drawing_builder import build_floor_plan, build_plan, build_walls


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    return extract_drawing(build_plan(tmp_path_factory.mktemp("dwg") / "plan.pdf"))


def test_draft_entries(plan):
    draft = apply_extraction(starter_model("Synthetic"), plan, "GF")
    model, notes = draft.model, draft.notes
    assert model["levels"] == [{"id": "GF", "name": "GF"}]
    assert [
        (t["tag"], t["kind"], t["sill_mm"], t["provenance"]) for t in model["opening_types"]
    ] == [
        ("D1", "door", 0, "SCHEDULE_TABLE"),
        ("D2", "door", 0, "SCHEDULE_TABLE"),
        ("W1", "window", 900, "SCHEDULE_TABLE"),
        ("V1", "ventilator", 2100, "SCHEDULE_TABLE"),
        ("W2", "window", 900, "SCHEDULE_TABLE"),
    ]
    assert [(r["id"], r["name"], r["count"]) for r in model["rooms"]] == [
        ("GF-UNNAMED-2600x2100", None, 1),
        ("GF-ROOM-3900x3100", "ROOM", 3),
        ("GF-STAFF-ROOM-3300x2900", "STAFF ROOM", 1),
        ("GF-TOILET-1700x1400", "TOILET", 1),
        ("GF-W-C-1400x1100", "W.C.", 2),
    ]
    assert all(r["finishes"] == {} and r["provenance"] == "CAD_TEXT" for r in model["rooms"])
    assert [(o["id"], o["type"], o["count"], o["spaces"]) for o in model["openings"]] == [
        ("GF-D1", "D1", 2, []),
        ("GF-D2", "D2", 3, []),
        ("GF-D9", "D9", 1, []),
        ("GF-G5", "G5", 2, []),
        ("GF-V1", "V1", 1, []),
        ("GF-W1", "W1", 4, []),
        ("GF-W2", "W2", 1, []),
    ]
    assert (
        "Added 5 room group(s) from 8 size label(s) and 7 opening group(s) from 14 tag(s)." in notes
    )
    assert "1 room group(s) have no name: enter one." in notes


def test_unknowns_stay_unknown_so_validation_fails_loudly(plan):
    model = apply_extraction(starter_model("Synthetic"), plan, "GF").model
    _, problems = validate_model_data(model)
    assert "rooms[0] GF-UNNAMED-2600x2100 > name: Input should be a valid string" in problems
    assert "boq_items: List should have at least 1 item after validation, not 0" in problems


def test_reapplying_needs_confirmation_and_keeps_user_entries(plan):
    model = apply_extraction(starter_model("Synthetic"), plan, "GF").model
    model["rooms"].append(
        {"id": "MY-ROOM", "level": "GF", "name": "Lobby", "length_mm": 5000, "breadth_mm": 4000}
    )
    with pytest.raises(DraftConflict, match=r"already has 12 entries \(rooms, openings"):
        apply_extraction(model, plan, "GF")

    redo = apply_extraction(model, plan, "GF", replace=True)
    again, notes = redo.model, redo.notes
    assert len(again["rooms"]) == 6  # 5 from the drawing again, plus the user's own room
    assert "MY-ROOM" in {r["id"] for r in again["rooms"]}
    assert len(again["openings"]) == 7
    assert notes[0] == "Replaced 12 entries read earlier from a drawing on GF."


def test_existing_opening_types_win(plan):
    model = starter_model("Synthetic")
    model["opening_types"] = [
        {"tag": "D1", "kind": "door", "width_mm": 1200, "height_mm": 2100, "sill_mm": 0}
    ]
    draft = apply_extraction(model, plan, "FF")
    out, notes = draft.model, draft.notes
    d1 = [t for t in out["opening_types"] if t["tag"] == "D1"]
    entered = {"tag": "D1", "kind": "door", "width_mm": 1200, "height_mm": 2100, "sill_mm": 0}
    read = {"kind": "door", "width_mm": 1000, "height_mm": 2100, "sill_mm": 0}
    assert d1 == [{**entered, "as_read": read}]
    assert "Opening type D1 kept as entered; the schedule says width_mm=1000." in notes


def test_level_id_is_checked(plan):
    with pytest.raises(ValueError, match="level id"):
        apply_extraction(starter_model("Synthetic"), plan, "../GF")


def test_label_evidence(plan):
    draft = apply_extraction(starter_model("Synthetic"), plan, "GF")
    assert len(draft.evidence["GF-ROOM-3900x3100"]) == 3  # one box per label
    assert len(draft.evidence["GF-W1"]) == 4  # one box per tag
    assert len(draft.evidence["W1"]) == 1  # the schedule row


# -- with wall geometry (the FLOOR_* plan) ------------------------------------------------------


@pytest.fixture(scope="module")
def floor(tmp_path_factory):
    return extract_drawing(build_floor_plan(tmp_path_factory.mktemp("floor") / "floor.pdf"))


@pytest.fixture(scope="module")
def floor_draft(floor):
    return apply_extraction(starter_model("Synthetic"), floor, "GF")


def test_rooms_from_spaces(floor_draft):
    rooms = floor_draft.model["rooms"]
    assert [(r["id"], r["count"], r["provenance"]) for r in rooms] == [
        ("GF-CORRIDOR-11330x1800", 1, "CAD_GEOMETRY"),
        ("GF-OFFICE-3900x3200", 1, "CAD_GEOMETRY"),
        ("GF-ROOM-3600x3200", 2, "CAD_GEOMETRY"),  # labelled 3600X3200 and 3200X3600
        ("GF-ROOM-3600x3000", 1, "CAD_GEOMETRY"),
        ("GF-STORE-5700x3000", 1, "CAD_GEOMETRY"),
        ("GF-TOILET-3000x1800", 1, "CAD_GEOMETRY"),
    ]
    assert all("cutouts" not in r and "wall_lengths_mm" not in r for r in rooms)


def test_walls_from_geometry(floor_draft):
    walls = floor_draft.model["walls"]
    assert len(walls) == 10
    assert {w["provenance"] for w in walls} == {"CAD_GEOMETRY"}
    # Same wall area as the drawing: 15 952 800 mm2 (see test_geometry).
    assert sum(w["length_mm"] * w["thickness_mm"] for w in walls) == 15_952_800
    assert "material" not in walls[0]  # brick unless a human says otherwise


def test_openings_know_their_rooms_and_wall(floor_draft):
    model = floor_draft.model
    walls = {w["id"]: w["description"] for w in model["walls"]}
    found = sorted(
        (o["type"], o["count"], tuple(o["spaces"]), walls[o["wall"]]) for o in model["openings"]
    )
    corridor, office, room, room2, store, toilet = (
        "GF-CORRIDOR-11330x1800",
        "GF-OFFICE-3900x3200",
        "GF-ROOM-3600x3200",
        "GF-ROOM-3600x3000",
        "GF-STORE-5700x3000",
        "GF-TOILET-3000x1800",
    )
    assert found == [
        ("D1", 1, (corridor,), "Grid no. - 1/A to D"),  # entrance
        ("D1", 1, (corridor, office), "Grid no. - B/1 to 4"),
        ("D1", 1, (corridor, store), "Grid no. - C/1 to 4"),
        ("D2", 1, (corridor, room2), "Grid no. - C/1 to 4"),
        ("D2", 2, (corridor, room), "Grid no. - B/1 to 4"),  # both rooms of the group
        ("D3", 1, (corridor, toilet), "Grid no. - C/1 to 4"),
        ("V1", 1, (toilet,), "Grid no. - D/1 to 4"),
        ("W1", 1, (office,), "Grid no. - A/1 to 4"),
        ("W1", 1, (room2,), "Grid no. - D/1 to 4"),
        ("W1", 1, (store,), "Grid no. - D/1 to 4"),
        ("W1", 2, (room,), "Grid no. - A/1 to 4"),
        ("W2", 1, (corridor,), "Grid no. - 4/A to D"),
    ]
    # Every tag on the plan is accounted for: 3 D1, 3 D2, 1 D3, 1 V1, 5 W1, 1 W2.
    assert sum(o["count"] for o in model["openings"]) == 14
    assert not any("UNPLACED" in o["id"] for o in model["openings"])


def test_geometry_evidence(floor_draft):
    ev = floor_draft.evidence
    assert len(ev["GF-ROOM-3600x3200"]) == 2  # both rooms of the group
    assert len(ev["GF-W1"]) == 1
    d2 = next(
        o["id"] for o in floor_draft.model["openings"] if o["count"] == 2 and o["type"] == "D2"
    )
    assert len(ev[d2]) == 4  # two openings and their two tags


def test_completed_geometry_draft_takes_off(floor_draft):
    from tests.helpers import item, item_result, takeoff

    model = floor_draft.model
    model["levels"] = [
        {"id": "GF", "name": "Ground", "plaster_height_mm": 3000, "brick_height_mm": 2800}
    ]
    for r in model["rooms"]:
        r["finishes"] = {"flooring": "vitrified"}
    model["boq_items"] = [item("5", "flooring", finish="vitrified")]
    valid, problems = validate_model_data(model)
    assert problems == []
    result = item_result(takeoff(valid), "5")
    # Rooms: 2 x 11.52 + 12.48 + 20.394 + 5.4 + 10.8 + 17.1 = 89.214
    # Door sills (x 0.230 wall): D1 3 x 1.000 = 0.690; D2 2 x 0.900 = 0.414 and 0.207;
    # D3 0.750 -> 0.1725 = 0.173 (3 decimals, half up): 0.690 + 0.621 + 0.173 = 1.484
    assert result.total == Decimal("90.698")  # 89.214 + 1.484


def test_l_shaped_room_gets_cutouts_and_wall_lengths(tmp_path):
    from shapely import box, unary_union

    inside = unary_union([box(0, 0, 6000, 2000), box(0, 2000, 3000, 4000)])
    region = inside.buffer(230, join_style="mitre").difference(inside)
    ex = extract_drawing(
        build_walls(tmp_path / "l.pdf", region, labels=[("HALL", "6000X4000", (1500, 1000))]),
        known_ratio=100,
    )
    draft = apply_extraction(starter_model("Synthetic"), ex, "GF")
    (hall,) = draft.model["rooms"]
    assert (hall["name"], hall["length_mm"], hall["breadth_mm"]) == ("HALL", 6000, 4000)
    assert hall["cutouts"] == [{"length_mm": 3000, "breadth_mm": 2000}]
    assert sorted(hall["wall_lengths_mm"]) == [2000, 2000, 3000, 3000, 4000, 6000]
    assert any("is not rectangular" in n for n in draft.notes)


def test_reapply_replaces_geometry_entries(floor, floor_draft):
    # 6 rooms + 12 openings + 10 walls + 1 external face outline = 29
    with pytest.raises(DraftConflict, match="already has 29 entries"):
        apply_extraction(floor_draft.model, floor, "GF")
    again = apply_extraction(floor_draft.model, floor, "GF", replace=True)
    assert len(again.model["walls"]) == 10
    assert len(again.model["rooms"]) == 6


def _walled(tmp_path, name, inside, extra=(), cut=(), labels=()):
    from shapely import unary_union

    region = unary_union([inside.buffer(230, join_style="mitre").difference(inside), *extra])
    for hole in cut:
        region = region.difference(hole)
    return extract_drawing(build_walls(tmp_path / name, region, labels=labels), known_ratio=100)


def test_label_smaller_than_the_outline_is_used(tmp_path):
    from shapely import box, unary_union

    # A 4200 x 3000 room with a 720 x 600 cupboard recess in one wall.
    inside = unary_union([box(0, 0, 4200, 3000), box(1000, 3000, 1720, 3600)])
    ex = _walled(tmp_path, "recess.pdf", inside, labels=[("ROOM", "4200X3000", (2100, 1500))])
    assert ex.geometry.openings == []  # the recess mouth is not a way through the wall
    assert any("1 recess(es)" in issue for issue in ex.issues)
    draft = apply_extraction(starter_model("Synthetic"), ex, "GF")
    (room,) = draft.model["rooms"]
    # The written size governs, as the engineer measures it; the recess is pointed out.
    assert (room["length_mm"], room["breadth_mm"], room["count"]) == (4200, 3000, 1)
    assert "cutouts" not in room and "wall_lengths_mm" not in room
    (note,) = [n for n in draft.notes if "not a plain rectangle" in n]
    assert "4200 x 3600 overall, 13.032 m2" in note  # 4.2 x 3.0 + 0.72 x 0.6 = 13.032


def test_door_between_two_rooms_of_one_group(tmp_path):
    from shapely import box

    inside = box(0, 0, 6115, 3000)
    labels = [("ROOM", "3000X3000", (1500, 1500)), ("ROOM", "3000X3000", (4615, 1500))]
    ex = _walled(
        tmp_path,
        "twins.pdf",
        inside,
        extra=[box(3000, 0, 3115, 3000)],
        cut=[box(3000, 1000, 3115, 1900)],  # a 900 door in the partition
        labels=labels,
    )
    model = apply_extraction(starter_model("Synthetic"), ex, "GF").model
    (room,) = model["rooms"]
    assert (room["id"], room["count"]) == ("GF-ROOM-3000x3000", 2)
    (door,) = model["openings"]
    assert door["spaces"] == ["GF-ROOM-3000x3000", "GF-ROOM-3000x3000"]


def test_label_much_larger_than_its_space_is_pointed_out(tmp_path):
    from shapely import box

    # A toilet-block label written inside one 1500 x 1200 cubicle.
    ex = _walled(
        tmp_path, "block.pdf", box(0, 0, 1500, 1200), labels=[("TOILET", "7760X4730", (750, 600))]
    )
    draft = apply_extraction(starter_model("Synthetic"), ex, "GF")
    (note,) = [n for n in draft.notes if "much larger" in n]
    assert "(36.705 m2) is much larger than the closed space it sits in (1.800 m2)" in note


def test_column_notch_in_an_unlabelled_space_is_a_cutout(tmp_path):
    from shapely import box

    # A 4200 x 3600 space with a 300 x 300 column in one corner (0.09 m2, 0.6 % of the box):
    # small, but measuring the full box would overstate the floor silently.
    inside = box(0, 0, 4200, 3600).difference(box(3900, 3300, 4200, 3600))
    ex = _walled(tmp_path, "column.pdf", inside, extra=[box(3900, 3300, 4200, 3600)])
    (space,) = ex.geometry.spaces
    assert not space.rectangular
    draft = apply_extraction(starter_model("Synthetic"), ex, "GF")
    (room,) = draft.model["rooms"]
    assert (room["length_mm"], room["breadth_mm"]) == (4200, 3600)
    assert room["cutouts"] == [{"length_mm": 300, "breadth_mm": 300}]


def test_rooms_with_piers_beside_their_windows_are_one_group(tmp_path):
    from shapely import box

    # Two 4000 x 3000 rooms, each with a 900 window in the 230 wall and a 115 x 115 pier
    # against the inner face beside each jamb; the windows sit at different places. The piers
    # are features of the walls, not the shape of the rooms: the written size governs, and the
    # identical rooms are one group.
    inside = box(0, 0, 8115, 3000)
    windows = [box(1000, -230, 1900, 0), box(6000, -230, 6900, 0)]
    piers = [(885, 0, 1000, 115), (1900, 0, 2015, 115), (5885, 0, 6000, 115), (6900, 0, 7015, 115)]
    region = inside.buffer(230, join_style="mitre").difference(inside)
    region = region.union(box(4000, 0, 4115, 3000))
    for window in windows:
        region = region.difference(window)
    labels = [("ROOM", "4000X3000", (2000, 1500)), ("ROOM", "4000X3000", (6057, 1500))]
    path = build_walls(tmp_path / "piers.pdf", region, labels=labels, rectangles=piers)
    ex = extract_drawing(path, known_ratio=100)
    assert all(not s.rectangular for s in ex.geometry.spaces)  # the piers notch both rooms
    draft = apply_extraction(starter_model("Synthetic"), ex, "GF")
    (room,) = draft.model["rooms"]
    assert (room["name"], room["length_mm"], room["breadth_mm"], room["count"]) == (
        "ROOM",
        4000,
        3000,
        2,
    )
    assert "cutouts" not in room and "wall_lengths_mm" not in room
    (note,) = [n for n in draft.notes if "not a plain rectangle" in n]
    # Each room: 4.0 x 3.0 less two piers of 0.115 x 0.115 = 12 - 0.026 = 11.974 m2
    assert "4000 x 3000 overall, 11.974 m2" in note
    # Both windows are in the 230 wall.
    found = sorted((o.width_mm, o.thickness_mm) for o in ex.geometry.openings)
    assert found == [(900, 230), (900, 230)]


# -- edits made on the drawing, and external faces ---------------------------------------------


def test_external_faces_entry(floor_draft):
    (face,) = floor_draft.model["external_faces"]
    # 2 x (11 790 + 8 920) = 41 420 mm round the outside (see test_drawing_edits).
    assert (face["id"], face["description"], face["length_mm"], face["provenance"]) == (
        "GF-X1",
        "Outside faces",
        41420,
        "CAD_GEOMETRY",
    )
    types = {o["id"]: o["type"] for o in floor_draft.model["openings"]}
    # The entrance D1, the W2, the V1 and the W1 groups: one entry each, no internal door.
    assert sorted(types[o] for o in face["openings"]) == ["D1", "V1", "W1", "W1", "W1", "W1", "W2"]
    assert any("Added 1 external face outline(s) (41420 mm" in n for n in floor_draft.notes)
    assert floor_draft.evidence["GF-X1"]


def test_a_tag_given_like_a_schedule_type(tmp_path):
    from buildmetric.geometry.models import TagOpening
    from tests.drawing_builder import floor_pt

    path = build_floor_plan(tmp_path / "floor.pdf")
    edit = TagOpening(id="E1", at=[floor_pt(1450, 3545)], tag="D2P", like="D2")
    draft = apply_extraction(starter_model("Synthetic"), extract_drawing(path, edits=[edit]), "GF")
    types = {t["tag"]: t for t in draft.model["opening_types"]}
    d2, d2p = types["D2"], types["D2P"]
    assert (d2p["kind"], d2p["width_mm"], d2p["height_mm"], d2p["sill_mm"]) == (
        d2["kind"],
        d2["width_mm"],
        d2["height_mm"],
        d2["sill_mm"],
    )
    assert d2p["provenance"] == "USER_INPUT"
    counts = {}
    for o in draft.model["openings"]:
        counts[o["type"]] = counts.get(o["type"], 0) + o["count"]
    assert (counts["D2"], counts["D2P"]) == (2, 1)  # 3 D2 on the plan, one made a D2P
    assert any("Added opening type D2P with the size of D2" in n for n in draft.notes)


def test_spaces_that_are_not_rooms_are_left_out(tmp_path):
    from buildmetric.geometry.models import SpaceKind
    from tests.drawing_builder import floor_pt

    path = build_floor_plan(tmp_path / "floor.pdf")
    edit = SpaceKind(id="E1", at=[floor_pt(8710, 7190)], kind="not_room")  # the STORE
    draft = apply_extraction(starter_model("Synthetic"), extract_drawing(path, edits=[edit]), "GF")
    assert not any(r["name"] == "STORE" for r in draft.model["rooms"])
    # Its door now opens from the corridor only: with the entrance, two D1 with one room each.
    d1 = [o for o in draft.model["openings"] if o["type"] == "D1"]
    assert sorted((o["count"], tuple(o["spaces"])) for o in d1) == [
        (1, ("GF-CORRIDOR-11330x1800",)),
        (1, ("GF-CORRIDOR-11330x1800",)),
        (1, ("GF-CORRIDOR-11330x1800", "GF-OFFICE-3900x3200")),
    ]
    assert any("1 space(s) were marked on the drawing as not rooms" in n for n in draft.notes)


def test_values_set_by_hand_survive_a_room_named_on_the_drawing(tmp_path):
    from buildmetric.geometry.models import NameSpace
    from tests.drawing_builder import floor_pt

    path = build_floor_plan(tmp_path / "floor.pdf")
    first = apply_extraction(starter_model("Synthetic"), extract_drawing(path), "GF")
    model = first.model
    toilet = next(r for r in model["rooms"] if r["name"] == "TOILET")
    toilet["finishes"] = {"flooring": "anti-skid"}
    toilet["dado_height_mm"] = 2100
    model["external_faces"][0]["finish"] = "ext-plaster"
    model["beams"] = [{"id": "B1", "room": toilet["id"], "length_mm": 1800, "depth_mm": 300}]

    # The toilet is named on the drawing: read again, its entry has a new id.
    edit = NameSpace(id="E1", at=[floor_pt(1130, 7190)], name="WASH")
    again = apply_extraction(
        model,
        extract_drawing(path, edits=[edit]),
        "GF",
        replace=True,
        previous_evidence=first.evidence,
    )
    wash = next(r for r in again.model["rooms"] if r["name"] == "WASH")
    assert wash["id"] == "GF-WASH-3000x1800"
    assert (wash["finishes"], wash["dado_height_mm"]) == ({"flooring": "anti-skid"}, 2100)
    assert again.model["beams"][0]["room"] == "GF-WASH-3000x1800"
    assert again.model["external_faces"][0]["finish"] == "ext-plaster"
    assert any("read again under a new id" in n for n in again.notes)
    _, problems = validate_model_data(again.model)
    assert not [p for p in problems if "WASH" in p or "beams" in p]
