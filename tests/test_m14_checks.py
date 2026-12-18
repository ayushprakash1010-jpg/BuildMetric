"""The check before issue (M14): walls running through columns, and DXF xrefs not bound.

Both are findings by code: they propose, and change nothing in the model or the takeoff."""

import copy
from types import SimpleNamespace

import ezdxf
import pytest

from buildmetric.app.checker import OVERLAP_MIN_MM, _set_over
from buildmetric.geometry.models import GridLine
from tests import drawing_builder
from tests.test_app import _complete_floor
from tests.test_checker import Project, codes, of

#: mm per page point at 1:100 (the synthetic plan's scale): 100 x 25.4 / 72.
K = 100 * 25.4 / 72


@pytest.fixture
def good(tmp_path):
    """The synthetic floor plan applied to GF and completed (as in ``test_checker``)."""
    p = Project(tmp_path)
    p.did = p.upload(drawing_builder.build_floor_plan(tmp_path / "gf.pdf"))
    assert p.put(_complete_floor(p.apply(p.did)))["problems"] == []
    return p


def _with_column(p, box, *, level="GF", levels=None):
    """The good project with one 300 x 300 column of type C1 placed at ``box`` (page points of
    the plan) on ``level``, and a brickwork item."""
    model = p.model()
    model["column_types"] = [{"tag": "C1", "width_mm": 300, "depth_mm": 300}]
    model["columns"] = [{"id": "GF-C1", "level": level, "type": "C1", "count": 1}]
    model["levels"] += levels or []
    model["boq_items"].append(
        {
            "code": "2",
            "description": "Brick work in superstructure",
            "unit": "Cum",
            "calculator": "brickwork",
        }
    )
    assert p.put(model)["problems"] == []
    evidence = p.store.evidence(p.pid)
    evidence["GF-C1"] = {"drawing": p.did, "page": 0, "boxes": [list(box)]}
    p.store.save_evidence(p.pid, evidence)


def _wall(p, wid="GF-W1"):
    wall = next(w for w in p.model()["walls"] if w["id"] == wid)
    return wall, p.store.evidence(p.pid)[wid]["boxes"][0]


def _square(cx, cy, mm=300):
    half = mm / 2 / K
    return (cx - half, cy - half, cx + half, cy + half)


def test_a_column_in_a_wall_is_found_and_nothing_changes(good):
    wall, (x0, y0, x1, y1) = _wall(good)
    _with_column(good, _square((x0 + x1) / 2, (y0 + y1) / 2))
    model_before = copy.deepcopy(good.model())
    takeoff_before = good.client.post(good.url("/takeoff")).json()
    view = good.check()
    (found,) = of(view, "WALL_COLUMN_OVERLAP")
    assert found["severity"] == "check" and found["source"] == "code"
    # The 300 mm column sits wholly inside the wall: 300 mm of it along the wall.
    assert found["text"] == (
        "Wall GF-W1 on GF runs through 1 column(s) of GF-C1 (C1) on gf.pdf, page 1: "
        "300 mm along the wall."
    )
    # The deduction proposed: Nos -1, L 300 (along the wall) x B the wall's thickness x H the
    # level's brick height (2800 mm), for item 2; dimensions only, no quantity worked out.
    assert found["reasons"][1] == (
        "Proposed deduction line(s) for the brickwork item(s) 2, level GF: "
        f"Nos -1 x L 300 x B {wall['thickness_mm']} x H 2800 (dimensions in mm, read from the "
        "drawings), with a review note so its lines stay NEEDS_REVIEW until checked."
    )
    assert found["targets"] == ["GF-W1", "GF-C1"] and found["items"] == ["2"]
    assert found["drawing"] == good.did and len(found["boxes"]) == 1
    assert any("Walls against columns on the same level" in c for c in view["checked"])
    # Nothing changed: not the model, not a line of the takeoff.
    assert good.model() == model_before
    assert good.client.post(good.url("/takeoff")).json()["items"] == takeoff_before["items"]
    # It can be set aside with a note (a finding to check, not one that blocks).
    assert good.seen([found], note="Deducted by hand").status_code == 200
    assert "WALL_COLUMN_OVERLAP" not in codes(good.check())


def test_a_column_beside_a_wall_or_in_a_room_is_not_found(good):
    _, (x0, y0, x1, y1) = _wall(good)
    across_x = (x1 - x0) < (y1 - y0)  # a vertical wall: its thickness runs along x
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    # Against the wall's face, 10 mm into it: under OVERLAP_MIN_MM (20 mm) across the wall,
    # the drawing's slop where a wall stops at a column.
    assert OVERLAP_MIN_MM == 20
    into = 10 / K
    half = 150 / K
    if across_x:
        box = (x1 - into, cy - half, x1 - into + 2 * half, cy + half)
    else:
        box = (cx - half, y1 - into, cx + half, y1 - into + 2 * half)
    _with_column(good, box)
    assert of(good.check(), "WALL_COLUMN_OVERLAP") == []
    # In the middle of a room: no wall near it.
    room = good.store.evidence(good.pid)["GF-STORE-5700x3000"]["boxes"][0]
    evidence = good.store.evidence(good.pid)
    evidence["GF-C1"]["boxes"] = [list(_square((room[0] + room[2]) / 2, (room[1] + room[3]) / 2))]
    good.store.save_evidence(good.pid, evidence)
    assert of(good.check(), "WALL_COLUMN_OVERLAP") == []


def test_a_column_on_another_level_is_not_compared(good):
    _, (x0, y0, x1, y1) = _wall(good)
    first = {"id": "FF", "name": "First", "plaster_height_mm": 3000, "brick_height_mm": 2800}
    _with_column(good, _square((x0 + x1) / 2, (y0 + y1) / 2), level="FF", levels=[first])
    assert of(good.check(), "WALL_COLUMN_OVERLAP") == []


def test_a_column_with_no_place_on_a_drawing_is_listed_as_not_checked(good):
    _, (x0, y0, x1, y1) = _wall(good)
    _with_column(good, _square((x0 + x1) / 2, (y0 + y1) / 2))
    evidence = good.store.evidence(good.pid)
    del evidence["GF-C1"]
    good.store.save_evidence(good.pid, evidence)
    view = good.check()
    assert of(view, "WALL_COLUMN_OVERLAP") == []
    assert any(
        x.startswith("Walls against columns: 1 column entr(ies)") for x in view["not_checked"]
    )


# -- setting two drawings over one another --------------------------------------------------


def _reading(k, verticals, horizontals, turn=None):
    grid = [GridLine(label=lb, horizontal=False, at_pt=at) for lb, at in verticals.items()]
    grid += [GridLine(label=lb, horizontal=True, at_pt=at) for lb, at in horizontals.items()]
    return SimpleNamespace(
        scale=SimpleNamespace(mm_per_pt=k),
        geometry=SimpleNamespace(grid=grid, turn_deg=turn),
        structure=None,
    )


def test_two_drawings_are_set_over_one_another_by_their_grid_lines():
    entries = {"A": {"id": "A", "page": 0}, "B": {"id": "B", "page": 0}}
    plan = _reading(K, {"1": 100.0, "2": 200.0}, {"A": 50.0, "B": 150.0})
    # The framing plan at 1:50 (K / 2 mm a point), its grid elsewhere on its sheet.
    framing = _reading(K / 2, {"1": 300.0, "2": 500.0}, {"A": 80.0, "B": 280.0})
    readings = {"A": plan, "B": framing}
    ka, kb, dx, dy = _set_over("A", "B", entries, readings.get)
    assert (ka, kb) == (K, K / 2)
    # x of grid 1: 100 x 35.2778 = 3527.78 mm on the plan, 300 x 17.6389 = 5291.67 mm on the
    # framing plan: add -1763.89 mm (grid 2: 7055.56 - 8819.44, the same). y of grid A:
    # 50 x 35.2778 - 80 x 17.6389 = 1763.89 - 1411.11 = 352.78 mm (grid B: 5291.67 - 4938.89).
    assert dx == pytest.approx(-1763.889, abs=0.01)
    assert dy == pytest.approx(352.778, abs=0.01)
    # Grid 2 drawn 20 points (352.78 mm at 1:50) away from where grid 1 puts it: they disagree
    # by more than 50 mm, so the drawings are not compared.
    readings["B"] = _reading(K / 2, {"1": 300.0, "2": 520.0}, {"A": 80.0, "B": 280.0})
    assert _set_over("A", "B", entries, readings.get) is None
    # One grid line of a direction named on both is not enough.
    readings["B"] = _reading(K / 2, {"1": 300.0, "3": 700.0}, {"A": 80.0, "B": 280.0})
    assert _set_over("A", "B", entries, readings.get) is None
    # A plan read turned is never compared (its boxes are boxes round turned walls).
    readings["A"] = _reading(K, {"1": 100.0, "2": 200.0}, {"A": 50.0, "B": 150.0}, turn=-30.0)
    readings["B"] = framing
    assert _set_over("A", "B", entries, readings.get) is None


def test_the_same_page_of_one_file_is_the_same_place():
    entries = {"A": {"id": "A", "page": 2}, "B": {"id": "B", "page": 2, "file": "A"}}
    readings = {"A": _reading(K, {}, {}), "B": _reading(K, {}, {})}
    assert _set_over("A", "B", entries, readings.get) == (K, K, 0.0, 0.0)


# -- DXF external references --------------------------------------------------------------


def test_unbound_xrefs_of_an_uploaded_dxf_are_a_finding(tmp_path):
    p = Project(tmp_path)
    path = drawing_builder.build_floor_dxf(tmp_path / "gf.dxf")
    doc = ezdxf.readfile(path)
    for name in ("SITE", "STRUCT"):
        doc.add_xref_def(f"{name.lower()}.dxf", name)
        doc.modelspace().add_blockref(name, (0, 0))
    doc.saveas(path)
    did = p.upload(path)
    entry = p.store.drawing_entry(p.pid, did)
    assert entry["dxf"]["xrefs"] == ["SITE", "STRUCT"]
    (found,) = of(p.check(), "DXF_XREFS_NOT_BOUND")
    assert found["text"] == (
        "2 external references not bound: bind them in CAD and export again "
        "(gf.dxf, page 1: SITE, STRUCT)."
    )
    assert found["drawing"] == did and found["severity"] == "check"
