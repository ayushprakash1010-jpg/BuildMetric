"""Edits a person makes on the drawing, and the outside faces of the walls (synthetic plans, all
values invented).

The floor plan (tests/drawing_builder.py, FLOOR_*) is 11 790 x 8 920 mm at 1:100: 230 mm
external and corridor walls, 115 mm partitions, three rooms above an 1 800 mm corridor and three
below. Edits are made at page points, the way the app sends them.
"""

from collections import Counter

import pytest
from shapely import box

from buildmetric.drawing import extract_drawing
from buildmetric.drawing.draft import _carry_note, apply_extraction
from buildmetric.geometry.models import (
    AddOpening,
    AddRoom,
    AddWall,
    NameSpace,
    RemoveOpening,
    RemoveWall,
    SpaceKind,
    TagOpening,
)
from tests.drawing_builder import build_floor_plan, build_walls, page_pt
from tests.drawing_builder import floor_pt as fp


def fbox(x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
    return (*fp(x0, y0), *fp(x1, y1))


@pytest.fixture(scope="module")
def floor_pdf(tmp_path_factory):
    return build_floor_plan(tmp_path_factory.mktemp("edits") / "floor.pdf")


def _read(path, *edits, **kw):
    for n, edit in enumerate(edits, 1):
        edit.id = f"E{n}"
    return extract_drawing(path, edits=list(edits), **kw)


def _space(ex, name):
    (space,) = [s for s in ex.geometry.spaces if s.name == name]
    return space


# -- spaces -------------------------------------------------------------------------------------


def test_a_space_named_and_marked_by_hand(floor_pdf):
    ex = _read(
        floor_pdf,
        NameSpace(at=[fp(1130, 7190)], name="ELECTRICAL"),  # inside the TOILET
        SpaceKind(at=[fp(8710, 7190)], kind="not_room"),  # inside the STORE
    )
    names = sorted(s.name for s in ex.geometry.spaces)
    assert "TOILET" not in names
    elec = _space(ex, "ELECTRICAL")
    assert (elec.length_mm, elec.breadth_mm) == (3000, 1800)
    assert any("Named ELECTRICAL by hand (E1)" in n for n in elec.notes)
    assert _space(ex, "STORE").kind == "not_room"
    assert [(r.id, r.found, r.of) for r in ex.edit_results] == [("E1", 1, 1), ("E2", 1, 1)]
    assert ex.edit_results[0].text == "1 space(s) named ELECTRICAL"
    assert [e.id for e in ex.edits] == ["E1", "E2"]


def test_an_edit_that_finds_nothing_is_reported_not_moved(floor_pdf):
    # Clicked outside the building: no space there.
    ex = _read(floor_pdf, NameSpace(at=[fp(1130, 7190), fp(-3000, -3000)], name="PUMP"))
    (result,) = ex.edit_results
    assert (result.found, result.of) == (1, 2)
    assert any("1 edit(s) made on the drawing found nothing" in i for i in ex.issues)


NAME_NOTE = "Read from the drawing by AI (name PANTRY): check it."
TAG_NOTE = "Read from the drawing by AI (tag D1): check it."


def test_a_name_accepted_from_ai_stays_to_be_checked_on_its_room(floor_pdf):
    asked = NameSpace(at=[fp(1130, 7190)], name="PANTRY", review_note=NAME_NOTE)  # the TOILET
    ex = _read(floor_pdf, asked)
    assert _space(ex, "PANTRY").review_note == NAME_NOTE
    assert ex.edit_results[0].text == "1 space(s) named PANTRY (an AI reading, to be checked)"
    first = apply_extraction({}, ex, "GF")
    (pantry,) = [r for r in first.model["rooms"] if r["name"] == "PANTRY"]
    assert pantry["review_note"] == NAME_NOTE
    assert [r["name"] for r in first.model["rooms"] if "review_note" in r] == ["PANTRY"]

    def again(reading):
        done = apply_extraction(
            first.model, reading, "GF", replace=True, previous_evidence=first.evidence
        )
        (room,) = [r for r in done.model["rooms"] if r["name"] == "PANTRY"]
        return room.get("review_note")

    # Applied again, the doubt stays, beside one of another kind a person has not settled.
    assert again(ex) == NAME_NOTE
    pantry["review_note"] = f"Height from the notes. | {NAME_NOTE}"
    assert again(ex) == f"{NAME_NOTE} | Height from the notes."
    # Cleared by a person: it stays cleared while the reading says the same.
    del pantry["review_note"]
    assert again(ex) is None
    # A person names the space: their own reading, nothing to check.
    by_hand = _read(
        floor_pdf,
        asked.model_copy(),
        NameSpace(at=[fp(1130, 7190)], name="PANTRY"),
    )
    pantry["review_note"] = NAME_NOTE
    assert again(by_hand) is None


def test_an_opening_tagged_by_ai_doubts_the_group_it_joins(floor_pdf):
    plain = extract_drawing(floor_pdf)
    first = apply_extraction({}, plain, "GF")
    groups = {o["id"]: o for o in first.model["openings"]}
    # A window in the top wall of one room, alike another in its tag, rooms and wall but for a
    # tag read by AI: the group of two is in doubt, though the one before it never was.
    twins = [o for o in groups.values() if o["type"] == "W1"]
    assert twins and not any("review_note" in o for o in twins)
    target = next(o for o in plain.geometry.openings if o.tag == "W1")
    at = ((target.bbox[0] + target.bbox[2]) / 2, (target.bbox[1] + target.bbox[3]) / 2)
    ex = _read(floor_pdf, TagOpening(at=[at], tag="D1", review_note=TAG_NOTE))
    done = apply_extraction(first.model, ex, "GF", replace=True, previous_evidence=first.evidence)
    noted = [o for o in done.model["openings"] if o.get("review_note")]
    assert [(o["type"], o["review_note"]) for o in noted] == [("D1", TAG_NOTE)]


def test_a_cleared_doubt_returns_when_ai_reads_one_more_of_the_group():
    old = {"name": "STORE", "count": 1}
    entry = {"name": "STORE", "count": 2, "review_note": NAME_NOTE}
    _carry_note("rooms", old, entry)
    assert entry["review_note"] == NAME_NOTE  # two stores now, one of them read by AI
    entry = {"name": "STORE", "count": 1, "review_note": NAME_NOTE}
    _carry_note("rooms", old, entry)
    assert "review_note" not in entry


# -- openings -----------------------------------------------------------------------------------


def test_one_opening_of_several_given_another_tag(floor_pdf):
    # The first D2 (1000-1900 in the corridor's top wall) is a D2P; the other two stay D2.
    ex = _read(floor_pdf, TagOpening(at=[fp(1450, 3545)], tag="D2P", like="D2"))
    tags = Counter(o.tag for o in ex.geometry.openings)
    assert (tags["D2"], tags["D2P"]) == (2, 1)
    (d2p,) = [o for o in ex.geometry.openings if o.tag == "D2P"]
    assert d2p.width_mm == 900
    assert any("Tagged D2P by hand (E1); read as D2" in n for n in d2p.notes)
    assert ex.edit_results[0].text == "1 opening(s) tagged D2P (size as D2)"


def test_an_opening_removed_joins_the_spaces_either_side(floor_pdf):
    plain = extract_drawing(floor_pdf)
    (d3,) = [o for o in plain.geometry.openings if o.tag == "D3"]
    # The D3 between the corridor and the toilet (800-1550 in the corridor's lower wall) is
    # not an opening: the gap is open, and the corridor and the toilet are one space.
    ex = _read(floor_pdf, RemoveOpening(at=[fp(1175, 5575)]))
    g = ex.geometry
    assert "D3" not in {o.tag for o in g.openings}
    assert len(g.spaces) == 6
    # 20.394 (corridor 11.330 x 1.800) + 5.400 (toilet 3.0 x 1.8) + 0.1725 (gap 0.75 x 0.23)
    joined = max(g.spaces, key=lambda s: s.area_m2)
    assert joined.area_m2 == pytest.approx(25.9665, abs=0.001)
    # Its tag is set aside, not given to another opening, so no D3 is left to place.
    assert g.dismissed_tags == [d3.tag_hit]
    assert len(g.removed_openings) == 1
    assert (ex.edit_results[0].found, ex.edit_results[0].of) == (1, 1)
    assert any("1 opening(s) were removed by hand" in i for i in ex.issues)


def test_an_opening_added_in_a_wall(floor_pdf):
    # A door drawn in the partition between the top ROOM and the OFFICE (115 thick, centre
    # line x = 7602.5), jamb to jamb from y = 1000 to 1900.
    ex = _read(floor_pdf, AddOpening(a=fp(7602.5, 1000), b=fp(7602.5, 1900), tag="D2"))
    g = ex.geometry
    added = g.openings[-1]
    # 1900 - 1000 = 900 wide, in the 115 partition, with a room each side.
    assert (added.tag, added.width_mm, added.thickness_mm) == ("D2", 900, 115)
    names = {s.id: s.name for s in g.spaces}
    assert sorted(names[s] for s in added.spaces) == ["OFFICE", "ROOM"]
    assert added.id in next(w for w in g.walls if w.id == added.wall).openings


def test_an_opening_drawn_away_from_any_wall_is_reported(floor_pdf):
    ex = _read(floor_pdf, AddOpening(a=fp(1500, 1500), b=fp(2400, 1500)))  # inside a room
    (result,) = ex.edit_results
    assert (result.found, result.note) == (0, "no wall read where it was drawn")


# -- walls and rooms ----------------------------------------------------------------------------


def test_a_wall_drawn_across_the_corridor_splits_it(floor_pdf):
    # A 115 wall on x = 10 057.5 (faces at 10 000 and 10 115), clicked 140 short of each
    # corridor wall: taken to the walls, it splits the corridor (230 to 11 560, 1 800 wide).
    ex = _read(floor_pdf, AddWall(a=fp(10057.5, 3800), b=fp(10057.5, 5320), thickness_mm=115))
    spaces = [(s.name, s.length_mm, s.breadth_mm) for s in ex.geometry.spaces]
    assert len(spaces) == 8
    # Left: 10 000 - 230 = 9 770 by 1 800; right: 11 560 - 10 115 = 1 445 by 1 800.
    assert ("CORRIDOR", 9770, 1800) in spaces
    assert (None, 1800, 1445) in spaces
    (result,) = ex.edit_results
    assert (result.found, result.of) == (1, 1)
    (wall,) = [w for w in ex.geometry.walls if w.id in result.targets]
    assert (wall.thickness_mm, wall.length_mm) == (115, 1800)


def test_a_wall_removed_joins_the_rooms_either_side(floor_pdf):
    # The partition between the first two top rooms (3830-3945): one room 230 to 7545.
    ex = _read(floor_pdf, RemoveWall(box=fbox(3830, 230, 3945, 3430)))
    rooms = [s for s in ex.geometry.spaces if (s.length_mm, s.breadth_mm) == (7315, 3200)]
    # 7545 - 230 = 7 315 by 3 200; 7.315 x 3.200 = 23.408 m2
    assert [s.area_m2 for s in rooms] == [23.408]
    assert len(ex.geometry.spaces) == 6
    assert not any(
        w.thickness_mm == 115 and w.length_mm == 3200 and w.bbox[0] < fp(4000, 0)[0]
        for w in ex.geometry.walls
    )
    assert (ex.edit_results[0].found, ex.edit_results[0].of) == (1, 1)


def test_a_room_drawn_where_no_space_was_found(tmp_path):
    # A corridor 8000 x 2000 open at its right end: nothing closes it, so no space is read.
    from shapely import unary_union

    walls = unary_union(
        [box(-230, -230, 8000, 0), box(-230, 2000, 8000, 2230), box(-230, 0, 0, 2000)]
    )
    path = build_walls(tmp_path / "open.pdf", walls)
    ex = _read(
        path, AddRoom(box=(*page_pt(0, 0), *page_pt(8000, 2000)), name="PASSAGE"), known_ratio=100
    )
    (space,) = ex.geometry.spaces
    # 8.000 x 2.000 = 16.000 m2
    assert (space.name, space.length_mm, space.breadth_mm, space.area_m2) == (
        "PASSAGE",
        8000,
        2000,
        16.0,
    )
    assert space.rectangular and any("Drawn by hand (E1)" in n for n in space.notes)


def test_a_room_drawn_over_a_room_read_is_pointed_out(floor_pdf):
    ex = _read(floor_pdf, AddRoom(box=fbox(230, 230, 3830, 3430), name="HALL"))
    assert any("Room HALL drawn by hand (E1) overlaps" in i for i in ex.issues)


# -- outside faces ------------------------------------------------------------------------------


def test_outside_faces_of_the_floor_plan(floor_pdf):
    ex = extract_drawing(floor_pdf)
    (outside,) = ex.geometry.external
    # 2 x (11 790 + 8 920) = 41 420 mm round the outside of the external walls.
    assert (outside.kind, outside.length_mm, outside.open_mm) == ("outside", 41420, 0)
    tags = Counter(o.tag for o in ex.geometry.openings if o.id in outside.openings)
    # Five W1, the V1, the W2 and the corridor entrance D1: no internal door.
    assert tags == Counter({"W1": 5, "V1": 1, "W2": 1, "D1": 1})


def test_a_duct_marked_open_has_faces_of_its_own(tmp_path):
    # An 8000 x 6000 hall in a 230 ring, with a 1000 x 1000 duct inside it walled in 115.
    from shapely import unary_union

    hall = box(0, 0, 8000, 6000)
    duct = box(3000, 2000, 4000, 3000)
    walls = unary_union(
        [
            hall.buffer(230, join_style="mitre").difference(hall),
            duct.buffer(115, join_style="mitre").difference(duct),
        ]
    )
    path = build_walls(tmp_path / "duct.pdf", walls, labels=[("HALL", "8000X6000", (1500, 1500))])
    plain = extract_drawing(path, known_ratio=100)
    # Read as it is, the duct is a room inside the hall: one outline, round the outside.
    assert [x.kind for x in plain.geometry.external] == ["outside"]
    ex = _read(
        path,
        NameSpace(at=[page_pt(3500, 2500)], name="DUCT"),
        SpaceKind(at=[page_pt(3500, 2500)], kind="open"),
        known_ratio=100,
    )
    outside, inner = ex.geometry.external
    # Outside: 2 x (8460 + 6460) = 29 840. The duct: 4 x 1000 = 4 000.
    assert (outside.kind, outside.length_mm) == ("outside", 29840)
    assert (inner.kind, inner.length_mm, inner.around) == ("inner", 4000, "DUCT")
    # The hall runs round the duct: the duct and its walls are a hole in the hall, not part
    # of it (8.0 x 6.0 - 1.23 x 1.23 = 46.4871 m2).
    hall_space = _space(ex, "HALL")
    assert hall_space.holes and hall_space.area_m2 == pytest.approx(46.487, abs=0.001)


def test_outline_along_a_boundary_line_is_no_wall_face(tmp_path):
    # The corridor open at its right end, closed by a boundary line a person draws at x = 8000.
    from shapely import unary_union

    walls = unary_union(
        [box(-230, -230, 8000, 0), box(-230, 2000, 8000, 2230), box(-230, 0, 0, 2000)]
    )
    path = build_walls(tmp_path / "open.pdf", walls)
    line = (*page_pt(8000, 150), *page_pt(8000, 1850))
    ex = extract_drawing(path, known_ratio=100, boundaries=[line])
    (outside,) = ex.geometry.external
    # Round 8230 x 2460: 2 x (8230 + 2460) = 21 380, less the 2 000 along the boundary line.
    assert (outside.length_mm, outside.open_mm) == (19380, 2000)
    assert any(
        "2000 mm of this outline runs along edge or boundary lines" in n for n in outside.notes
    )
