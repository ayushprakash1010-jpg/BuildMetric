"""PDFs without CAD layers: lines sorted by pen, dash pattern and shape (synthetic, at 1:100).

One PDF point is 35.2778 mm at 1:100 (tests/drawing_builder.py, MM_PER_PT).
"""

import pymupdf
import pytest

from buildmetric.drawing import extract_drawing
from buildmetric.drawing.pdf import read_page
from buildmetric.drawing.unlayered import (
    COLUMNS,
    DASHED,
    DOOR_SWINGS,
    FRAME,
    THIN,
    WALLS,
    WINDOWS,
    sort_lines,
)
from tests.drawing_builder import MM_PER_PT, build_floor_plan, page_pt


@pytest.fixture(scope="module")
def layered(tmp_path_factory):
    return extract_drawing(build_floor_plan(tmp_path_factory.mktemp("lay") / "layered.pdf"))


@pytest.fixture(scope="module")
def flat(tmp_path_factory):
    path = build_floor_plan(tmp_path_factory.mktemp("flat") / "flat.pdf", layered=False)
    return extract_drawing(path)


def test_unlayered_plan_reads_like_the_layered_one(flat, layered):
    """Walls drawn with a 1.0 pt pen, everything else 0.25 pt, grid lines dash-dot, doors as a
    leaf and a swing: the same walls, rooms and openings as the layered plan."""
    assert flat.unlayered and not layered.unlayered
    assert flat.layers == []
    assert flat.layer_profile["(no layer) walls"] == "wall"
    assert flat.layer_profile["(no layer) door swings"] == "door"
    assert flat.layer_profile["(no layer) windows"] == "window"

    def rooms(ex):
        return sorted((s.name, s.length_mm, s.breadth_mm, s.area_m2) for s in ex.geometry.spaces)

    assert rooms(flat) == rooms(layered)
    # CORRIDOR 11 330 x 1 800 = 20.394 m2; TOILET 3 000 x 1 800 = 5.400 m2.
    assert ("CORRIDOR", 11330, 1800, 20.394) in rooms(flat)
    assert ("TOILET", 3000, 1800, 5.4) in rooms(flat)
    assert sorted((w.thickness_mm, w.length_mm) for w in flat.geometry.walls) == sorted(
        (w.thickness_mm, w.length_mm) for w in layered.geometry.walls
    )
    assert sorted((o.tag, o.width_mm) for o in flat.geometry.openings) == sorted(
        (o.tag, o.width_mm) for o in layered.geometry.openings
    )


def test_unlayered_mode_is_reported_with_its_counts(flat):
    finding = flat.issues[0]
    assert finding.startswith("This page has no CAD layers")
    assert "unlayered mode" in finding
    # 7 doors, one swing each; 7 windows (W1 x5, V1, W2), 3 frame lines each = 21; 8 grid lines
    # drawn dash-dot.
    assert "7 door swing(s)" in finding
    assert "21 window line(s)" in finding
    assert "8 dashed" in finding
    assert "pen 1.00 pt and heavier" in finding


def test_unlayered_groups_take_new_roles(tmp_path):
    path = build_floor_plan(tmp_path / "flat.pdf", layered=False)
    ex = extract_drawing(path, profile={"(no layer) walls": "other"})
    assert ex.layer_profile["(no layer) walls"] == "other"
    assert ex.geometry is None
    assert any("no line group has the wall role (unlayered mode" in i for i in ex.issues)


def test_unlayered_page_without_a_scale_says_what_is_needed(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=400)
    for y in (100, 106.5):  # two heavy lines, no dimensions: the scale is unknown
        page.draw_line((100, y), (300, y), width=1.0)
    path = tmp_path / "noscale.pdf"
    path.write_bytes(doc.tobytes())
    ex = extract_drawing(path)
    assert ex.unlayered and ex.geometry is None
    assert any("Once the scale is known" in i for i in ex.issues)
    assert any("the scale is not calibrated" in i for i in ex.issues)


def _sorted(tmp_path, draw):
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)
    draw(page)
    path = tmp_path / "lines.pdf"
    path.write_bytes(doc.tobytes())
    content = read_page(path)
    return sort_lines(
        content.segments, content.marks, MM_PER_PT, page_size=(content.width, content.height)
    )


def _line(page, a, b, **pen):
    page.draw_line(page_pt(*a), page_pt(*b), **pen)


def _layers(result) -> dict[str, int]:
    counts: dict[str, int] = {}
    for g in result.segments:
        counts[g.layer] = counts.get(g.layer, 0) + 1
    return counts


def test_heavy_pairs_are_walls_and_the_rest_is_set_aside(tmp_path):
    def draw(page):
        # A 230 mm wall 5 000 mm long with its two ends: 4 wall lines.
        for y in (0, 230):
            _line(page, (0, y), (5000, y), width=1.0)
        for x in (0, 5000):
            _line(page, (x, 0), (x, 230), width=1.0)
        # Two heavy lines 230 mm apart, each exploded into 6 dashes of 300 mm with 150 mm gaps
        # (a beam above): dashes, not a wall, though they pair. 12 dashed lines.
        for y in (2000, 2230):
            for n in range(6):
                _line(page, (450 * n, y), (450 * n + 300, y), width=1.0)
        # A line with a dash pattern: dashed.
        _line(page, (0, 3000), (5000, 3000), width=1.0, dashes="[4 2] 0")
        # A thin line (furniture): thin.
        _line(page, (0, 4000), (2000, 4000), width=0.25)
        # A filled 300 x 300 mm column: 4 column lines.
        rect = pymupdf.Rect(*page_pt(6000, 0), *page_pt(6300, 300))
        page.draw_rect(rect, width=0.5, fill=(0, 0, 0))
        # The sheet frame, 10 pt inside the paper edge and as long as the sheet: frame.
        page.draw_line((10, 10), (1180, 10), width=1.0)

    result = _sorted(tmp_path, draw)
    assert _layers(result) == {WALLS: 4, DASHED: 13, THIN: 1, COLUMNS: 4, FRAME: 1}
    assert result.heavy_pen == 1.0
    assert result.roles[COLUMNS] == "column"


def test_thin_lines_in_a_wall_gap_are_a_window(tmp_path):
    def draw(page):
        # A 230 mm wall with a 1 200 mm gap from x = 2 000 to 3 200, ends closed.
        for y in (0, 230):
            _line(page, (0, y), (2000, y), width=1.0)
            _line(page, (3200, y), (6000, y), width=1.0)
        for x in (0, 2000, 3200, 6000):
            _line(page, (x, 0), (x, 230), width=1.0)
        # The window: a thin glazing line along the middle of the gap, jamb to jamb.
        _line(page, (2000, 115), (3200, 115), width=0.25)
        # A thin line elsewhere: not a window.
        _line(page, (0, 2000), (1200, 2000), width=0.25)

    result = _sorted(tmp_path, draw)
    assert _layers(result) == {WALLS: 8, WINDOWS: 1, THIN: 1}
    glazing = [m for m in result.marks if m.layer == WINDOWS]
    assert len(glazing) == 1


def test_open_arcs_are_door_swings_and_circles_are_not(tmp_path):
    def draw(page):
        for y in (0, 230):
            _line(page, (0, y), (3000, y), width=1.0)
        hinge, open_end, closed_end = (1000, 230), (1000, 1130), (1900, 230)
        kappa = 0.5523
        c1 = (open_end[0] + kappa * 900, open_end[1])
        c2 = (closed_end[0], closed_end[1] + kappa * 900)
        page.draw_bezier(
            page_pt(*open_end), page_pt(*c1), page_pt(*c2), page_pt(*closed_end), width=0.25
        )
        _line(page, hinge, open_end, width=0.25)
        page.draw_circle(page_pt(4000, 2000), 6, width=0.25)  # a grid bubble

    result = _sorted(tmp_path, draw)
    curves = [m for m in result.marks if m.curved]
    assert {m.layer for m in curves if not m.closed} == {DOOR_SWINGS}
    assert {m.layer for m in curves if m.closed} == {THIN}
    assert result.counts[DOOR_SWINGS] == 1


def test_one_pen_for_everything_is_said(tmp_path):
    def draw(page):
        for y in (0, 230):
            _line(page, (0, y), (3000, y), width=0.5)
        _line(page, (0, 2000), (3000, 2000), width=0.5)
        page.draw_line(page_pt(0, 4000), page_pt(1000, 5000), width=0.5)  # sloping

    result = _sorted(tmp_path, draw)
    assert result.heavy_pen == 0.0
    assert "all pens alike" in result.finding()
    assert result.sloping_heavy == 0  # no heavy pen: no line counts as a wall-pen line


def test_sloping_lines_drawn_with_the_wall_pen_are_reported(tmp_path):
    def draw(page):
        for y in (0, 230):
            _line(page, (0, y), (3000, y), width=1.0)
        _line(page, (0, 2000), (3000, 2000), width=0.25)
        page.draw_line(page_pt(0, 4000), page_pt(1000, 5000), width=1.0)  # a sloping wall face

    result = _sorted(tmp_path, draw)
    assert result.sloping_heavy == 1
    assert "1 sloping line(s) drawn with the wall pen were not analysed" in result.finding()
