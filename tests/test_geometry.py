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


def test_unlayered_pdf_skips_geometry(tmp_path):
    ex = extract_drawing(build_floor_plan(tmp_path / "flat.pdf", layered=False))
    assert ex.geometry is None
    assert len(ex.rooms) == 7  # labels are still read
    assert any("no layer is mapped to walls" in i for i in ex.issues)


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
