"""Plans drawn at an angle (M14): read turned square, found shapes turned back onto the page.

The synthetic floor plan (``build_floor_dxf``) is turned in the DXF about a point of the plan;
its schedule and title stay square, as on a sheet where only the plan is set at an angle. Read
from the turned PDF, the walls, rooms and openings must be the square plan's."""

import math
from collections import Counter

import ezdxf
import pytest
from ezdxf import bbox
from ezdxf.math import Matrix44
from shapely import Point, Polygon

from buildmetric.drawing import extract_drawing
from buildmetric.drawing.dxf import convert_dxf
from buildmetric.drawing.pdf import Segment, SlopingLine
from buildmetric.drawing.rotation import dominant_angle
from buildmetric.geometry.models import NameSpace, RemoveOpening, RemoveWall
from tests.drawing_builder import build_floor_dxf

#: The plan lies left of x = 13000 mm (DXF); the schedule and title block to its right.
PLAN_RIGHT_MM = 13000


def _read(folder, degrees: float, edits=None):
    path = build_floor_dxf(folder / f"plan{degrees}.dxf")
    if degrees:
        doc = ezdxf.readfile(path)
        turn = (
            Matrix44.translate(-5900, 4000, 0)
            @ Matrix44.z_rotate(math.radians(degrees))
            @ Matrix44.translate(5900, -4000, 0)
        )
        for e in list(doc.modelspace()):
            ext = bbox.extents([e])
            if ext.has_data and ext.extmin.x < PLAN_RIGHT_MM:
                e.transform(turn)
        doc.saveas(path)
    pdf, info = convert_dxf(path.read_bytes())
    out = folder / f"plan{degrees}.pdf"
    out.write_bytes(pdf)
    return extract_drawing(out, known_ratio=info.ratio, edits=edits or [])


@pytest.fixture(scope="module")
def square(tmp_path_factory):
    return _read(tmp_path_factory.mktemp("square"), 0)


def _shapes(ex):
    g = ex.geometry
    names = {s.id: s.name for s in g.spaces}
    return (
        sorted((w.description, w.length_mm, w.thickness_mm) for w in g.walls),
        sorted((s.name or "", s.area_m2) for s in g.spaces),
        Counter(
            (o.tag, o.width_mm, tuple(sorted(str(names.get(i)) for i in o.spaces)))
            for o in g.openings
        ),
        [(x.kind, x.length_mm, len(x.openings)) for x in g.external],
    )


@pytest.mark.parametrize("degrees", [30, 45, -20])
def test_a_turned_plan_reads_as_the_square_one(square, tmp_path, degrees):
    ex = _read(tmp_path, degrees)
    g = ex.geometry
    # DXF angles turn counter-clockwise, y up; the page runs y down: the walls run at -degrees.
    assert g.turn_deg == pytest.approx(-degrees, abs=0.001)
    assert g.issues[0].startswith(f"The walls run at {-degrees} degrees to the page")
    walls, spaces, openings, external = _shapes(ex)
    s_walls, s_spaces, s_openings, s_external = _shapes(square)
    # Wall lengths and thicknesses (grid-relative descriptions too) within a millimetre.
    assert len(walls) == len(s_walls) == 10
    for (d, length, thick), (s_d, s_length, s_thick) in zip(walls, s_walls, strict=True):
        assert d == s_d
        assert abs(length - s_length) <= 1
        assert thick == s_thick
    # Room areas within rounding (0.001 m2): the corridor is 11.33 x 1.8 = 20.394 m2, the
    # office 3.9 x 3.2 = 12.48 m2, the store 5.7 x 3.0 = 17.1 m2.
    assert [n for n, _ in spaces] == [n for n, _ in s_spaces]
    for (_, area), (_, s_area) in zip(spaces, s_spaces, strict=True):
        assert area == pytest.approx(s_area, abs=0.001)
    by_name = dict(spaces)
    assert by_name["CORRIDOR"] == pytest.approx(20.394, abs=0.001)
    assert by_name["OFFICE"] == pytest.approx(12.48, abs=0.001)
    assert by_name["STORE"] == pytest.approx(17.1, abs=0.001)
    # Openings: the same tags, widths and the rooms either side.
    assert openings == s_openings
    # The outside faces: the same length along the walls and the same openings.
    assert external == s_external


def test_found_shapes_are_turned_back_onto_the_page(tmp_path):
    ex = _read(tmp_path, 30)
    g = ex.geometry
    # Each room label stands in its space on the page.
    for space in g.spaces:
        label = ex.rooms[space.label]
        x0, y0, x1, y1 = label.bbox
        assert Polygon(space.polygon).contains(Point((x0 + x1) / 2, (y0 + y1) / 2)), space.name
    # A wall's outline is its rectangle turned: its sides run at -30 or 60 degrees on the page,
    # and its box is the box round the outline.
    for wall in g.walls:
        ring = wall.outline
        assert len(ring) == 5 and ring[0] == ring[-1]
        (ax, ay), (bx, by) = ring[0], ring[1]
        angle = math.degrees(math.atan2(by - ay, bx - ax)) % 90
        assert angle == pytest.approx(60, abs=0.01)  # -30 modulo 90
        xs, ys = [x for x, _ in ring], [y for _, y in ring]
        assert wall.bbox == pytest.approx((min(xs), min(ys), max(xs), max(ys)))
    assert all(o.outline for o in g.openings)
    assert g.grid == []  # a grid line square to the plan is not square to the page


def test_a_square_plan_is_not_turned(square):
    g = square.geometry
    assert g.turn_deg is None
    assert all(w.outline is None for w in g.walls)
    raw = square.model_dump_json()
    # The fields added for turned plans stay out of a square plan's reading, so a reading made
    # before them keeps its fingerprint.
    assert '"turn_deg"' not in raw and '"outline"' not in raw
    assert not any("degrees to the page" in i for i in g.issues)


def _edited(folder, degrees: float):
    """The plan read with edits made at the page points of what it found: the corridor named,
    door D3 removed, and the 3000 mm wall between grids C and D at 2 (no opening) removed."""
    g = _read(folder, degrees).geometry
    corridor = next(s for s in g.spaces if s.name == "CORRIDOR")
    opening = next(o for o in g.openings if o.tag == "D3")
    wall = next(w for w in g.walls if w.description.endswith("at 2 - 1.80 m"))
    ox = (opening.bbox[0] + opening.bbox[2]) / 2
    oy = (opening.bbox[1] + opening.bbox[3]) / 2
    edits = [
        NameSpace(id="E1", at=[corridor.point], name="PASSAGE"),
        RemoveOpening(id="E2", at=[(ox, oy)]),
        RemoveWall(id="E3", box=wall.bbox),
    ]
    return g, _read(folder, degrees, edits)


def test_edits_made_on_the_page_apply_to_a_turned_plan(tmp_path):
    (tmp_path / "square").mkdir()
    s_first, s_again = _edited(tmp_path / "square", 0)
    first, again = _edited(tmp_path, 30)
    results = {r.id: r.found for r in again.edit_results}
    # Each edit found its one shape: the space by a point in its outline, the door by a point
    # in its box, the wall by its box as read on the page (found as its box in the frame).
    assert results == {"E1": 1, "E2": 1, "E3": 1}
    assert {r.id: r.found for r in s_again.edit_results} == results
    assert "PASSAGE" in {s.name for s in again.geometry.spaces}
    assert "D3" not in {o.tag for o in again.geometry.openings}
    # As on the square plan: the door's wall is read in two pieces either side of where the
    # door was (10 + 1 walls), less the wall removed (10); the corridor and the room behind
    # the door join, and the two rooms either side of the removed wall join (7 - 2 = 5).
    g, a = again.geometry, s_again.geometry
    assert (len(first.walls), len(g.walls)) == (len(s_first.walls), len(a.walls)) == (10, 10)
    assert len(g.spaces) == len(a.spaces) == 5
    # Within rounding: the joined space is 37.112 m2 square and 37.111 turned (a fraction of a
    # millimetre where the turned frame's faces meet, each area rounded to 0.001 m2).
    assert sorted(s.area_m2 for s in g.spaces) == pytest.approx(
        sorted(s.area_m2 for s in a.spaces), abs=0.002
    )


def _line(angle_deg: float, length: float, layer: str = "A-WALL", at: float = 0.0):
    rad = math.radians(angle_deg)
    return SlopingLine(at, at, at + length * math.cos(rad), at + length * math.sin(rad), layer)


def test_dominant_angle():
    walls = {"A-WALL"}
    square = [Segment(0, 0, 100, 0, "A-WALL"), Segment(0, 0, 0, 100, "A-WALL")]
    # Square walls only: not turned.
    assert dominant_angle(square, [], walls).turn is None
    # Mostly square (200 of 250 points), a little sloping: a square plan with a bay; not turned.
    assert dominant_angle(square, [_line(30, 50)], walls).turn is None
    # Walls at 30 degrees and at 120 (square to them): turned by 30.
    turned = dominant_angle([], [_line(30, 100), _line(120, 80), _line(30, 60)], walls)
    assert turned.turn == pytest.approx(30)
    # The smaller turn: walls at 70 and 160 degrees are turned by -20.
    assert dominant_angle([], [_line(70, 100), _line(160, 100)], walls).turn == pytest.approx(-20)
    # Lines on other layers do not count.
    assert dominant_angle([], [_line(30, 100, "A-FURN")], walls).turn is None
    # Two wings at 30 and 60 degrees, as long as each other: not turned, and said why.
    wings = dominant_angle([], [_line(30, 100), _line(60, 100)], walls)
    assert wings.turn is None
    assert "one angle per crop" in wings.finding
    # Slop under half a degree is not a turned plan.
    assert dominant_angle([], [_line(0.3, 100), _line(90.3, 100)], walls).turn is None
