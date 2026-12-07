"""Walls, room shapes and openings read from wall lines (synthetic plans, all values invented).

The floor plan (tests/drawing_builder.py, FLOOR_*) is 11 790 x 8 920 mm: 230 mm external and
corridor walls, 115 mm partitions, three rooms above an 1 800 mm corridor and three below.
"""

from collections import Counter

import pytest
from shapely import box, unary_union

from buildmetric.drawing import extract_drawing
from tests.drawing_builder import (
    FLOOR_WALLS,
    PLAN_STEP,
    build_floor_plan,
    build_walls,
    plotted_rotated,
    scanned,
)


@pytest.fixture(scope="module")
def floor_pdf(tmp_path_factory):
    return build_floor_plan(tmp_path_factory.mktemp("floor") / "floor.pdf", pages=2)


@pytest.fixture(scope="module")
def floor(floor_pdf):
    return extract_drawing(floor_pdf)


def _rooms_of(ex, opening):
    names = {s.id: s.name for s in ex.geometry.spaces}
    return tuple(sorted(names[s] or "?" for s in opening.spaces))


def test_title_block_and_scale(floor):
    tb = floor.title_block
    assert (tb.drawing_no, tb.title, tb.revision, tb.level) == (
        "SYN/A/101",
        "GROUND FLOOR PLAN",
        "R0",
        "GF",
    )
    assert floor.scale.ratio == 100.0
    assert floor.layer_profile["A-WALL"] == "wall"
    assert floor.layer_profile["A-GRID"] == "grid"


def test_spaces_match_the_rooms(floor):
    spaces = sorted(
        (s.name, s.length_mm, s.breadth_mm, s.area_m2, s.rectangular) for s in floor.geometry.spaces
    )
    assert spaces == [
        ("CORRIDOR", 11330, 1800, 20.394, True),  # 11.330 x 1.800 = 20.394
        ("OFFICE", 3900, 3200, 12.48, True),  # 3.9 x 3.2 = 12.48
        ("ROOM", 3600, 3000, 10.8, True),  # 3.6 x 3.0 = 10.8
        ("ROOM", 3600, 3200, 11.52, True),  # 3.6 x 3.2 = 11.52 (label written 3200X3600)
        ("ROOM", 3600, 3200, 11.52, True),
        ("STORE", 5700, 3000, 17.1, True),  # 5.7 x 3.0 = 17.1
        ("TOILET", 3000, 1800, 5.4, True),  # 3.0 x 1.8 = 5.4
    ]
    assert all(not s.notes for s in floor.geometry.spaces)


def test_walls(floor):
    walls = sorted(
        (w.description, w.length_mm, w.thickness_mm, len(w.openings)) for w in floor.geometry.walls
    )
    assert walls == [
        ("Grid no. - 1/A to D", 8460, 230, 1),  # 8920 - 2 x 230: the corners go to A and D
        ("Grid no. - 2/A to B", 3200, 115, 0),  # 3430 - 230
        ("Grid no. - 3/A to B", 3200, 115, 0),
        ("Grid no. - 4/A to D", 8460, 230, 1),
        ("Grid no. - A/1 to 4", 11790, 230, 3),  # full length, both corner squares
        ("Grid no. - B/1 to 4", 11330, 230, 3),  # 11790 - 2 x 230, between the outer walls
        ("Grid no. - C to D, at 2 - 1.80 m", 3000, 115, 0),  # 2087.5 - 3887.5 (grid 2 nearest)
        ("Grid no. - C to D, at 3 - 1.80 m", 3000, 115, 0),  # centre 5802.5 - grid 3 at 7602.5
        ("Grid no. - C/1 to 4", 11330, 230, 3),
        ("Grid no. - D/1 to 4", 11790, 230, 3),
    ]


def test_wall_area_is_counted_once(floor):
    # 2 x 11790 x 230 + 2 x 8460 x 230 + 2 x 11330 x 230 + 2 x 3200 x 115 + 2 x 3000 x 115
    # = 5 423 400 + 3 891 600 + 5 211 800 + 736 000 + 690 000 = 15 952 800 mm2
    read = sum(w.length_mm * w.thickness_mm for w in floor.geometry.walls)
    assert read == 15_952_800
    assert unary_union([box(*w) for w in FLOOR_WALLS]).area == pytest.approx(read)


def test_openings_and_their_rooms(floor):
    found = Counter(
        (o.tag, o.width_mm, o.thickness_mm, _rooms_of(floor, o)) for o in floor.geometry.openings
    )
    assert found == Counter(
        {
            ("W1", 1500, 230, ("ROOM",)): 3,  # two rooms above, one below
            ("W1", 1500, 230, ("OFFICE",)): 1,
            ("W1", 1500, 230, ("STORE",)): 1,
            ("D2", 900, 230, ("CORRIDOR", "ROOM")): 3,
            ("D1", 1000, 230, ("CORRIDOR", "OFFICE")): 1,
            ("D1", 1000, 230, ("CORRIDOR", "STORE")): 1,
            ("D1", 1000, 230, ("CORRIDOR",)): 1,  # entrance in the external wall
            ("D3", 750, 230, ("CORRIDOR", "TOILET")): 1,
            ("V1", 600, 230, ("TOILET",)): 1,
            ("W2", 1200, 230, ("CORRIDOR",)): 1,
        }
    )
    assert all(o.wall for o in floor.geometry.openings)
    assert all(not o.notes for o in floor.geometry.openings)


def test_no_false_gaps(floor):
    # The D3 and V1 jambs both lie on x = 800 mm; the 3 000 mm between them is not a wall gap.
    assert floor.geometry.unexplained_gaps == []
    assert not [i for i in floor.issues if i.startswith("Geometry")]


def test_grid(floor):
    assert sorted(g.label for g in floor.geometry.grid) == ["1", "2", "3", "4", "A", "B", "C", "D"]


def test_second_page_is_read_on_its_own(floor_pdf):
    ex = extract_drawing(floor_pdf, page=1)
    assert ex.page_count == 2
    assert ex.title_block.level == "FF"
    assert ex.title_block.drawing_no == "SYN/A/102"
    assert sorted(s.name for s in ex.geometry.spaces).count("HALL") == 3


def test_rotated_plot_reads_the_same(floor_pdf, floor, tmp_path):
    ex = extract_drawing(plotted_rotated(floor_pdf, tmp_path / "rotated.pdf"))
    assert ex.scale.ratio == 100.0
    assert sorted((s.name, s.area_m2) for s in ex.geometry.spaces) == sorted(
        (s.name, s.area_m2) for s in floor.geometry.spaces
    )
    assert sorted(w.description for w in ex.geometry.walls) == sorted(
        w.description for w in floor.geometry.walls
    )


@pytest.fixture(scope="module")
def sheet_pdf(tmp_path_factory):
    """Two plans on one sheet, one above the other, with one schedule and title block."""
    return build_floor_plan(tmp_path_factory.mktemp("sheet") / "sheet.pdf", plans=2)


def _plan_region(copy: int) -> tuple[float, float, float, float]:
    """Page points around plan ``copy`` of the sheet: its dimensions, grid bubbles and title."""
    oy = 260 + PLAN_STEP * copy
    return (40.0, oy - 100, 520.0, oy + 300)


def test_a_cropped_plan_reads_like_a_plan_on_its_own(sheet_pdf, floor):
    ex = extract_drawing(sheet_pdf, region=_plan_region(1))
    assert ex.region == _plan_region(1)
    g, alone = ex.geometry, floor.geometry
    # The second plan names its rooms HALL instead of ROOM; the shapes are the same.
    assert sorted(s.area_m2 for s in g.spaces) == sorted(s.area_m2 for s in alone.spaces)
    assert sorted(s.name for s in g.spaces).count("HALL") == 3
    assert sorted((w.thickness_mm, w.length_mm) for w in g.walls) == sorted(
        (w.thickness_mm, w.length_mm) for w in alone.walls
    )
    assert sorted((o.tag, o.width_mm) for o in g.openings) == sorted(
        (o.tag, o.width_mm) for o in alone.openings
    )
    assert ex.tag_counts() == floor.tag_counts()
    # The schedule and the title block sit outside the crop and are still read; the plan's own
    # title, under it, names the level.
    assert len(ex.schedule_rows) == 6
    assert ex.title_block.drawing_no == "SYN/A/101"
    assert (ex.title_block.title, ex.title_block.level) == ("FIRST FLOOR PLAN", "FF")
    assert (ex.scale.ratio, ex.scale.stated) == (100.0, ["1:100"])
    assert ex.issues[0].startswith("Only the cropped region of the page was read")


def test_the_first_plan_of_the_sheet_and_the_whole_sheet(sheet_pdf):
    first = extract_drawing(sheet_pdf, region=_plan_region(0))
    assert (first.title_block.title, first.title_block.level) == ("GROUND FLOOR PLAN", "GF")
    assert sorted(s.name for s in first.geometry.spaces).count("ROOM") == 3
    whole = extract_drawing(sheet_pdf)
    assert whole.region is None
    assert len(whole.geometry.spaces) == 2 * len(first.geometry.spaces)
    assert len(whole.tags) == 2 * len(first.tags)


def test_layer_roles_can_be_overridden(floor_pdf):
    ex = extract_drawing(floor_pdf, profile={"A-WALL": "other"})
    assert ex.layer_profile["A-WALL"] == "other"
    assert ex.geometry is None


def test_scan_is_reported(floor_pdf, tmp_path):
    ex = extract_drawing(scanned(floor_pdf, tmp_path / "scan.pdf"))
    assert ex.images == 1
    assert (ex.text_spans, ex.vector_lines) == (0, 0)
    assert len(ex.issues) == 1
    assert "looks like a scan" in ex.issues[0]


def test_known_ratio_is_used_and_cross_checked(floor_pdf):
    ex = extract_drawing(floor_pdf, known_ratio=100)
    assert ex.scale.note == "1:100 from the drawing units (exact)."
    wrong = extract_drawing(floor_pdf, known_ratio=50)
    assert wrong.scale.ratio == 50
    assert any("suggests 1:100" in i for i in wrong.issues)


def test_l_shaped_room(tmp_path):
    inside = unary_union([box(0, 0, 6000, 2000), box(0, 2000, 3000, 4000)])
    region = inside.buffer(230, join_style="mitre").difference(inside)
    ex = extract_drawing(
        build_walls(tmp_path / "l.pdf", region, labels=[("HALL", "6000X4000", (1500, 1000))]),
        known_ratio=100,
    )
    (space,) = ex.geometry.spaces
    assert space.name == "HALL"
    assert space.area_m2 == 18.0  # 6 x 2 + 3 x 2
    assert not space.rectangular
    assert sorted(space.edges_mm) == [2000, 2000, 3000, 3000, 4000, 6000]
    assert "Not rectangular" in space.notes[0]
    assert space.cutouts_mm == [(3000, 2000)]  # 6000 x 4000 box minus the L
    # Each part of the wall is counted once: 230-thick ring around the L.
    read = sum(w.length_mm * w.thickness_mm for w in ex.geometry.walls)
    assert read == pytest.approx(region.area, abs=1)


def test_gap_in_one_face_is_reported(tmp_path):
    inside = box(0, 0, 4000, 3000)
    region = inside.buffer(230, join_style="mitre").difference(inside)
    region = region.difference(box(1000, -100, 2000, 0.5))  # notch in the inner face only
    ex = extract_drawing(
        build_walls(tmp_path / "gap.pdf", region, labels=[("ROOM", "4000X3000", (2000, 1500))]),
        known_ratio=100,
    )
    assert len(ex.geometry.unexplained_gaps) == 1
    assert any("not recognised as openings" in i for i in ex.issues)


# -- drafting habits seen on real plans (reproduced synthetically) -----------------------------


def test_door_beside_a_t_junction(tmp_path):
    inside = box(0, 0, 6000, 4000)
    ring = inside.buffer(230, join_style="mitre").difference(inside)
    partition = box(3000, 0, 3115, 4000)
    cross = box(0, 2000, 3000, 2115)  # meets the partition from the left: a T junction
    door = box(3000, 2115, 3115, 2865)  # 750 door right beside the junction
    region = unary_union([ring, partition, cross]).difference(door)
    g = extract_drawing(build_walls(tmp_path / "t.pdf", region), known_ratio=100).geometry
    # The left face's gap runs on over the joining wall (2000 to 2865, 865 mm); the right
    # face's gap is the door (2115 to 2865, 750 mm). The opening is the part both leave open.
    (op,) = g.openings
    assert (op.width_mm, op.thickness_mm) == (750, 115)
    areas = sorted(next(s.area_m2 for s in g.spaces if s.id == sid) for sid in op.spaces)
    assert areas == [5.655, 11.54]  # 3.000 x 1.885 above the cross wall; 2.885 x 4.000
    assert g.unexplained_gaps == []


def test_walls_drawn_as_overlapping_rectangles_are_counted_once(tmp_path):
    # Each wall drawn as its own rectangle from outer face to outer face: the ring's corners,
    # the partition's ends (T junctions), the cross wall's ends and the crossing in the middle
    # are each drawn inside both walls that meet there.
    rects = [
        (-230, -230, 6345, 0),  # top
        (-230, 3115, 6345, 3345),  # bottom
        (-230, -230, 0, 3345),  # left
        (6115, -230, 6345, 3345),  # right
        (3000, -230, 3115, 3345),  # partition, through both ring walls
        (-230, 1500, 6345, 1615),  # cross wall, through the ring and the partition
    ]
    labels = [
        ("ROOM", "3000X1500", (1500, 750)),
        ("ROOM", "3000X1500", (4615, 750)),
        ("ROOM", "3000X1500", (1500, 2365)),
        ("ROOM", "3000X1500", (4615, 2365)),
    ]
    path = build_walls(tmp_path / "rects.pdf", unary_union([]), labels=labels, rectangles=rects)
    ex = extract_drawing(path, known_ratio=100)
    g = ex.geometry
    assert sorted((s.length_mm, s.breadth_mm) for s in g.spaces) == [(3000, 1500)] * 4
    # Ring: 6575 x 3575 - 6115 x 3115 = 23 505 625 - 19 048 225 = 4 457 400
    # Partition inside the ring: 3115 x 115 = 358 225
    # Cross wall inside the ring, less the crossing: 6115 x 115 - 115 x 115 = 690 000
    # Total 4 457 400 + 358 225 + 690 000 = 5 505 625 mm2
    read = sum(w.length_mm * w.thickness_mm for w in g.walls)
    assert read == 5_505_625
    assert unary_union([box(*r) for r in rects]).area == pytest.approx(read)
    k = g.mm_per_pt
    for i, w in enumerate(g.walls):
        for o in g.walls[i + 1 :]:
            assert box(*w.bbox).intersection(box(*o.bbox)).area * k * k < 1.0, (w.id, o.id)
    # 4 corners, 2 partition ends, 2 cross-wall ends and the crossing.
    assert any("9 wall junction(s) were drawn inside both walls" in i for i in ex.issues)


def test_doors_and_windows_drawn_where_the_faces_do_not_line_up(tmp_path):
    from shapely import Polygon

    inside = box(0, 0, 4115, 3000)
    ring = inside.buffer(230, join_style="mitre").difference(inside)
    partition = box(2000, 0, 2115, 3000)
    # Jambs drawn out of square: the two faces of each opening break over different stretches
    # (door: 1000-1950 on the left face, 1050-1900 on the right; window: 2500-3700 on the
    # inner face, 2600-3800 on the outer), so the faces alone do not make an opening.
    door_cut = Polygon([(2000, 1000), (2000, 1950), (2115, 1900), (2115, 1050)])
    window_cut = Polygon([(2500, 0), (3700, 0), (3800, -230), (2600, -230)])
    region = unary_union([ring, partition]).difference(door_cut).difference(window_cut)
    labels = [("LEFT", "2000X3000", (1000, 1500)), ("RIGHT", "2000X3000", (3115, 1500))]
    path = build_walls(
        tmp_path / "symbols.pdf",
        region,
        labels=labels,
        windows=[(2600, -230, 3700, 0)],  # frame 1100 wide, inside both face gaps
        doors=[((2115, 1050), (2965, 1050), (2115, 1900))],  # 850 leaf hinged on the right
    )
    ex = extract_drawing(path, known_ratio=100)
    g = ex.geometry
    # Each opening closes both rooms: two rooms, not one space with two labels.
    assert sorted((s.name, s.length_mm, s.breadth_mm) for s in g.spaces) == [
        ("LEFT", 3000, 2000),
        ("RIGHT", 3000, 2000),
    ]
    names = {s.id: s.name for s in g.spaces}
    found = sorted(
        (o.width_mm, o.thickness_mm, tuple(sorted(names[s] for s in o.spaces))) for o in g.openings
    )
    assert found == [(850, 115, ("LEFT", "RIGHT")), (1100, 230, ("RIGHT",))]
    assert all("Found from the drawing on layer" in o.notes[0] for o in g.openings)
    assert g.unexplained_gaps == []
    assert any("2 opening(s) were found from the door/window layers" in i for i in ex.issues)
    # The partition runs through the door and hosts it: 3000 long.
    (partition_wall,) = [w for w in g.walls if w.thickness_mm == 115]
    assert (partition_wall.length_mm, len(partition_wall.openings)) == (3000, 1)


def test_thin_lines_on_the_wall_layer_are_not_wall_faces(tmp_path):
    inside = box(0, 0, 4000, 3000)
    region = inside.buffer(230, join_style="mitre").difference(inside)
    beam = [((0, 160), (4000, 160))]  # a beam outline seen beyond the cut, thin pen
    path = build_walls(tmp_path / "pen.pdf", region, thin=beam)
    ex = extract_drawing(path, known_ratio=100)
    (space,) = ex.geometry.spaces
    # Read as a wall face, the thin line would make a 160 mm "wall" and a 4000 x 2840 room.
    assert (space.length_mm, space.breadth_mm) == (4000, 3000)
    assert {w.thickness_mm for w in ex.geometry.walls} == {230}
    assert any("1 thin line(s)" in issue for issue in ex.issues)


def test_a_wall_stopping_just_short_still_closes_the_rooms(tmp_path):
    inside = box(0, 0, 6115, 3000)
    ring = inside.buffer(230, join_style="mitre").difference(inside)
    partition = box(3000, 4, 3115, 3000)  # stops 4 mm short of the wall it meets
    labels = [("ROOM", "3000X3000", (1500, 1500)), ("STORE", "3000X3000", (4615, 1500))]
    path = build_walls(tmp_path / "snap.pdf", unary_union([ring, partition]), labels=labels)
    g = extract_drawing(path, known_ratio=100).geometry
    assert sorted((s.name, s.length_mm, s.breadth_mm) for s in g.spaces) == [
        ("ROOM", 3000, 3000),
        ("STORE", 3000, 3000),
    ]


def test_cutouts_of_an_outline_with_fractional_coordinates():
    from shapely import Polygon

    from buildmetric.geometry.floor import _cutouts

    # An L whose corner sits at 3000.04 / 2000.03 mm, as real coordinates do after scaling.
    face = Polygon([(0, 0), (6000.37, 0), (6000.37, 2000.03), (3000.04, 2000.03),
                    (3000.04, 4000.11), (0, 4000.11)])  # fmt: skip
    assert _cutouts(face) == [(3000, 2000)]  # 3000.33 x 2000.08, rounded


def test_a_column_notch_is_a_cutout_but_slop_is_not():
    from shapely import Polygon

    from buildmetric.geometry.floor import _cutouts, _edges, _notches

    # 4200 x 3600 room with a 300 x 300 column in one corner: 0.09 m2, 0.6 % of the box.
    notched = Polygon([(0, 0), (3900, 0), (3900, 300), (4200, 300), (4200, 3600), (0, 3600)])
    assert _cutouts(notched) == [(300, 300)]
    # The same room with one face 4 mm out of line over 2500 mm: slop, so rectangular.
    slop = Polygon([(0, 0), (2500, 0), (2500, 4), (4200, 4), (4200, 3600), (0, 3600)])
    assert _notches(slop) == []
    assert _cutouts(slop) == []
    assert sorted(_edges(slop)) == [3600, 3600, 4200, 4200]  # no 4 mm edges
    # Both: the notch is kept, the slop beside it dropped.
    both = Polygon([(0, 0), (2500, 0), (2500, 4), (3900, 4), (3900, 300), (4200, 300),
                    (4200, 3600), (0, 3600)])  # fmt: skip
    assert _cutouts(both) == [(300, 300)]
    # Wall faces: 3900 + 300 + 300 + 3300 + 4200 + 3600 (the notch kept, the slop closed).
    assert sorted(_edges(both)) == [300, 300, 3300, 3600, 3900, 4200]
    # A chamfered corner (a sloping side) is not a set of rectangles.
    chamfer = Polygon([(0, 0), (3600, 0), (4200, 600), (4200, 3600), (0, 3600)])
    assert _cutouts(chamfer) is None


def test_an_l_corner_goes_to_the_thicker_wall(tmp_path):
    # Walls drafted as rectangles, outer face to outer face: a 115 mm wall along the top meets
    # 230 mm walls at both top corners; the bottom corners join walls of one thickness.
    rects = [
        (-230, -115, 4230, 0),  # top, 115
        (-230, -115, 0, 3230),  # left, 230
        (4000, -115, 4230, 3230),  # right, 230
        (-230, 3000, 4230, 3230),  # bottom, 230
    ]
    labels = [("STORE", "4000X3000", (2000, 1500))]
    path = build_walls(tmp_path / "l.pdf", unary_union([]), labels=labels, rectangles=rects)
    ex = extract_drawing(path, known_ratio=100)
    g = ex.geometry
    # Top corners: the 230 walls run through the 230 x 115 squares, so the 115 wall is the
    # 4000 between them (4460 - 2 x 230). Bottom corners (230 meets 230): the horizontal wall
    # keeps them, so the side walls run from the top's outer face to the bottom's inner face:
    # 115 + 3000 = 3115.
    assert sorted((w.thickness_mm, w.length_mm) for w in g.walls) == [
        (115, 4000),
        (230, 3115),
        (230, 3115),
        (230, 4460),
    ]
    # 4000 x 115 + 2 x 3115 x 230 + 4460 x 230 = 460 000 + 1 432 900 + 1 025 800 = 2 918 700,
    # which is the drawn area: 4460 x 3345 - 4000 x 3000 = 14 918 700 - 12 000 000.
    assert sum(w.length_mm * w.thickness_mm for w in g.walls) == 2_918_700
    assert any("4 wall junction(s)" in i and "in the thicker wall" in i for i in ex.issues)


def test_wall_pieces_left_past_a_junction_are_not_walls(tmp_path):
    ring = [
        (-230, -230, 4230, 0),
        (-230, 3000, 4230, 3230),
        (-230, -230, 0, 3230),
        (4000, -230, 4230, 3230),
    ]
    # The partition's rectangle was drawn 30 mm past the outer face of the top wall.
    partition = (2000, -260, 2115, 3000)
    labels = [("ROOM", "2000X3000", (1000, 1500)), ("ROOM", "1885X3000", (3057, 1500))]
    path = build_walls(
        tmp_path / "stub.pdf", unary_union([]), labels=labels, rectangles=[*ring, partition]
    )
    ex = extract_drawing(path, known_ratio=100)
    walls = sorted((w.thickness_mm, w.length_mm) for w in ex.geometry.walls)
    # The 30 mm stub beyond the wall is drawing slop, not a 115 mm wall 30 mm long.
    assert walls == [(115, 3000), (230, 3000), (230, 3000), (230, 4460), (230, 4460)]
    assert any("1 piece(s) of wall shorter than 50 mm" in i for i in ex.issues)


def test_an_opening_of_a_dropped_wall_moves_to_the_wall_holding_it():
    from buildmetric.geometry.floor import _Opening, _resolve_overlaps, _Wall

    # A 460 mm deep horizontal wall, and a vertical "wall" no longer than that depth lying
    # inside it: the vertical one is nothing but a junction square and is dropped. The opening
    # it carried now lies in the horizontal wall.
    opening = _Opening(False, 500, 615, 20, 440)
    through = _Wall(True, 0, 460, -1000, 2000)
    stub = _Wall(False, 500, 615, 0, 460, openings=[0])
    issues: list[str] = []
    walls = _resolve_overlaps([through, stub], [opening], issues)
    assert walls == [through]
    assert through.openings == [0]


def test_openings_drawn_across_faces_that_run_on_unbroken(tmp_path):
    # Wall faces drawn straight through a window (sill lines on the wall layer) and through a
    # door (threshold lines): no gap in either face. The window frame lies inside the outer
    # wall; the door leaf is drawn across the partition, its swing in the room to the right.
    inside = box(0, 0, 4115, 3000)
    ring = inside.buffer(230, join_style="mitre").difference(inside)
    partition = box(2000, 0, 2115, 3000)
    labels = [("LEFT", "2000X3000", (1000, 1500)), ("RIGHT", "2000X3000", (3115, 1500))]
    path = build_walls(
        tmp_path / "unbroken.pdf",
        unary_union([ring, partition]),
        labels=labels,
        windows=[(2600, -230, 3800, 0)],  # 1200 wide
        doors=[((2000, 1000), (2850, 1000), (2000, 1850))],  # 850 leaf hinged on the far face
    )
    ex = extract_drawing(path, known_ratio=100)
    g = ex.geometry
    found = sorted((o.width_mm, o.thickness_mm) for o in g.openings)
    assert found == [(850, 115), (1200, 230)]
    assert all("faces run on unbroken" in o.notes[0] for o in g.openings)
    hosts = {o.wall for o in g.openings}
    assert None not in hosts and len(hosts) == 2
    assert any("2 opening(s) were found from the door/window layers across" in i for i in ex.issues)


def test_a_chajja_beyond_the_wall_does_not_widen_a_window(tmp_path):
    from shapely import Polygon

    inside = box(0, 0, 4000, 3000)
    ring = inside.buffer(230, join_style="mitre").difference(inside)
    # The window's faces break over different stretches (inner 2500-3700, outer 2600-3800),
    # so the window is found from its drawing. Its frame is 1100 wide (2600-3700); the chajja
    # drawn on the same layer beyond the outer face is 1400 wide (2450-3850).
    cut = Polygon([(2500, 0), (3700, 0), (3800, -230), (2600, -230)])
    path = build_walls(
        tmp_path / "chajja.pdf",
        ring.difference(cut),
        labels=[("ROOM", "4000X3000", (2000, 1500))],
        windows=[(2600, -230, 3700, 0), (2450, -830, 3850, -230)],
    )
    (window,) = extract_drawing(path, known_ratio=100).geometry.openings
    # Inside the wall only the frame (2600-3700) is drawn: 1100, not the gap (1200 or more) and
    # not the chajja (1400).
    assert window.width_mm == 1100


def test_an_outline_folded_by_snapping_is_repaired():
    from shapely import Polygon

    from buildmetric.geometry.floor import _edges, _spaces, _tidy_outline

    # A 3000 x 2000 room whose bottom face has a 10 mm wide slot 500 mm deep drawn in it.
    # Snapping x = 1000 and x = 1010 together folds the slot into a spike; the repaired
    # outline is the room itself.
    slot = Polygon(
        [(0, 0), (1000, 0), (1000, -500), (1010, -500), (1010, 0), (3000, 0), (3000, 2000),
         (0, 2000)]
    )  # fmt: skip
    assert _tidy_outline(slot).area == 3000 * 2000
    assert sorted(_edges(slot)) == [2000, 2000, 3000, 3000]

    # Two 1000 x 1000 rooms joined by a 10 mm wide neck: snapping would cut it in two, so the
    # lengths stay as drawn and the space says so.
    neck = Polygon(
        [(0, 0), (1000, 0), (1000, 495), (1500, 495), (1500, 0), (2500, 0), (2500, 1000),
         (1500, 1000), (1500, 505), (1000, 505), (1000, 1000), (0, 1000)]
    )  # fmt: skip
    assert _tidy_outline(neck) is None
    (space,) = _spaces([neck], [], 1.0, [])
    assert sum(space.edges_mm) == round(neck.exterior.length)
    assert any("Wall lengths are as drawn" in n for n in space.notes)


def test_piers_beside_a_window_do_not_take_it_from_the_wall(tmp_path):
    # A 900 window in a 230 wall, with a 115 x 115 pier drawn on the wall layer against the
    # inner face beside each jamb. The piers' faces break over the same stretch as the wall's
    # faces, and nearer (115 apart, not 230), but they are blocks, not a wall: the window is in
    # the 230 wall, which runs on through it, and the piers are reported, not measured.
    inside = box(0, 0, 4000, 3000)
    ring = inside.buffer(230, join_style="mitre").difference(inside)
    path = build_walls(
        tmp_path / "piers.pdf",
        ring.difference(box(1500, -230, 2400, 0)),
        labels=[("ROOM", "4000X3000", (2000, 1500))],
        rectangles=[(1385, 0, 1500, 115), (2400, 0, 2515, 115)],
        windows=[(1500, -230, 2400, 0)],
    )
    ex = extract_drawing(path, known_ratio=100)
    g = ex.geometry
    (window,) = g.openings
    assert (window.width_mm, window.thickness_mm) == (900, 230)
    assert sorted(w.thickness_mm for w in g.walls) == [230, 230, 230, 230]
    host = next(w for w in g.walls if w.id == window.wall)
    # The top wall runs through the window from corner to corner: 4000 + 2 x 230 = 4460.
    assert (host.horizontal, host.length_mm, host.openings) == (True, 4460, [window.id])
    assert any("2 block(s) no longer than they are thick" in i for i in ex.issues)


def test_a_corridor_around_a_cut_out_open_to_the_sky(tmp_path):
    # An 8000 x 6000 hall in a 230 ring wall, with a 4000 x 2000 cut-out open to the sky in the
    # middle, its outline drawn on an edge layer (OTS CUTOUT) with a step 150 inside it. The
    # corridor around the cut-out is the space; the cut-out and its step are open areas.
    inside = box(0, 0, 8000, 6000)
    path = build_walls(
        tmp_path / "cutout.pdf",
        inside.buffer(230, join_style="mitre").difference(inside),
        edges=[(2000, 2000, 6000, 4000), (2150, 2150, 5850, 3850)],
    )
    ex = extract_drawing(path, known_ratio=100)
    assert ex.layer_profile["OTS CUTOUT"] == "edge"
    g = ex.geometry
    (corridor,) = g.spaces
    # 8.0 x 6.0 - 4.0 x 2.0 = 40.000 m2; the cut-out is a hole, deducted as a cut-out.
    assert corridor.area_m2 == 40.0
    assert corridor.cutouts_mm == [(4000, 2000)]
    # Walls all round the outside; the cut-out's edge is not a wall, so it is no wall length.
    assert sorted(corridor.edges_mm) == [6000, 6000, 8000, 8000]
    assert corridor.open_mm == []
    assert len(g.open_areas) == 2  # the cut-out, and the step around it
    assert any("2 area(s) closed only by edge or boundary lines" in i for i in ex.issues)


def test_a_boundary_drawn_by_hand_closes_an_open_corridor(tmp_path):
    from tests.drawing_builder import page_pt

    # A corridor 8000 x 2000 between two 230 walls, closed at its left end and open at its
    # right end: nothing on the drawing closes it, so no space is found.
    walls = unary_union(
        [box(-230, -230, 8000, 0), box(-230, 2000, 8000, 2230), box(-230, 0, 0, 2000)]
    )
    path = build_walls(tmp_path / "open.pdf", walls)
    assert extract_drawing(path, known_ratio=100).geometry.spaces == []
    # A person draws the open end, clicking 150 short of each wall: the line is lengthened to
    # the walls it was drawn to, and closes the corridor.
    line = (*page_pt(8000, 150), *page_pt(8000, 1850))
    ex = extract_drawing(path, known_ratio=100, boundaries=[line])
    (corridor,) = ex.geometry.spaces
    assert (corridor.length_mm, corridor.breadth_mm, corridor.rectangular) == (8000, 2000, True)
    assert corridor.open_mm == [2000]
    # Wall lengths: the two long walls and the closed end, not the open end (8000 + 8000 + 2000).
    assert sorted(corridor.edges_mm) == [2000, 8000, 8000]
    assert any("Open on 1 stretch(es) (2000 mm)" in n for n in corridor.notes)


def test_boundary_lines_drawn_round_a_corner_meet(tmp_path):
    from tests.drawing_builder import page_pt

    # Walls on two sides only (top and left, 230 thick); the space is open on the right and at
    # the bottom. Two lines are drawn across the open sides, each clicked short of the wall it
    # starts from and short of the other line at the corner: both are taken to the walls and to
    # the corner (5000, 4000), and close a 5000 x 4000 space.
    walls = unary_union([box(-230, -230, 5500, 0), box(-230, 0, 0, 4500)])
    path = build_walls(tmp_path / "corner.pdf", walls)
    right = (*page_pt(5000, 150), *page_pt(5000, 3900))
    bottom = (*page_pt(100, 4000), *page_pt(4950, 4000))
    ex = extract_drawing(path, known_ratio=100, boundaries=[right, bottom])
    (space,) = ex.geometry.spaces
    assert (space.length_mm, space.breadth_mm, space.area_m2) == (5000, 4000, 20.0)
    # One open stretch round the corner: 4000 + 5000 = 9000. Walled: the top 5000, the left 4000.
    assert space.open_mm == [9000]
    assert sorted(space.edges_mm) == [4000, 5000]


def test_a_room_closed_but_for_a_hairline_gap(tmp_path):
    # A 4000 x 3000 room in a 230 ring, but its right wall stops 45 mm short of the bottom wall:
    # no opening is that narrow, so the room is read as closed, with a finding.
    walls = unary_union(
        [
            box(-230, -230, 4230, 0),
            box(-230, 0, 0, 3230),
            box(0, 3000, 4230, 3230),
            box(4000, 0, 4230, 2955),
        ]
    )
    ex = extract_drawing(build_walls(tmp_path / "gap.pdf", walls), known_ratio=100)
    (room,) = ex.geometry.spaces
    # 4.0 x 3.0 = 12.000 m2, square corners kept.
    assert (room.length_mm, room.breadth_mm, room.area_m2, room.rectangular) == (
        4000,
        3000,
        12.0,
        True,
    )
    assert any("closed except for gaps under 50 mm" in i for i in ex.issues)


def test_opening_in_internal_nib_wall_does_not_repeat_the_same_space():
    from shapely import Polygon

    from buildmetric.geometry.floor import _connect, _Opening

    room = Polygon([(0, 0), (5000, 0), (5000, 4000), (0, 4000)])
    # An opening in an internal nib wall inside one room has that same space on both sides.
    op = _Opening(horizontal=False, a=2000, b=2115, lo=1000, hi=1900)
    _connect([op], [room])
    assert op.spaces == [0]
