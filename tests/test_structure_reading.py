"""M5b-1: reading structural drawings - layer roles, footing and column schedules (rows, marks
across, feet and inches), footings and columns on the plan, the drawing kind, the structural
draft (types merged, human fields kept, schedule-vs-drawing doubts), the CLI and the API.

Synthetic drawings only, built at test time by tests/drawing_builder.py; every expected value is
worked out from the drawing's own numbers in the comment beside it.
"""

import io
from decimal import Decimal as D

import pytest
import yaml
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.cli import main
from buildmetric.drawing.draft import DraftConflict
from buildmetric.drawing.draft_structure import apply_structure
from buildmetric.drawing.dxf import convert_dxf
from buildmetric.drawing.extract import extract_drawing
from buildmetric.drawing.layers import guess_role
from buildmetric.model.building import ProjectModel
from buildmetric.model.enums import Status
from tests.drawing_builder import (
    build_foundation_dxf_imperial,
    build_foundation_plan,
    build_plan,
)
from tests.helpers import item, item_result, takeoff


def read(tmp_path, name="fdn.pdf", **kw):
    return extract_drawing(build_foundation_plan(tmp_path / name, **kw), kind="structural")


def starter():
    return {
        "project": {"name_of_work": "Synthetic frame", "building": "Block S"},
        "levels": [{"id": "FDN", "name": "Foundation"}, {"id": "GF", "name": "Ground Floor"}],
        "boq_items": [],
    }


# ------------------------------------------------------------------------------------------
# Layer roles


@pytest.mark.parametrize(
    ("layer", "role"),
    [
        ("S-FOOT", "footing"),
        ("FOOTINGS", "footing"),
        ("S-FTG", "footing"),
        ("FDN", "footing"),
        ("FOUNDATION OUTLINE", "footing"),
        ("FOOTPATH", "other"),  # not a footing
        ("S-BEAM", "beam"),
        ("BEAMS", "beam"),
        ("S-BM", "beam"),
        ("SUBMIT", "other"),  # BM inside a word
        ("S-SLAB", "slab"),
        ("SLAB-OPEN", "edge"),  # an opening in a slab closes spaces, as before
        ("A-FLOR-OPEN", "edge"),
        ("S-SLAB-PATT", "other"),  # a hatch on a slab layer stays a hatch
        ("S-COLS", "column"),
        ("COLUMNS", "column"),
        ("A-WALL", "wall"),
    ],
)
def test_structural_layer_roles(layer, role):
    assert guess_role(layer) == role


# ------------------------------------------------------------------------------------------
# Schedules


def test_footing_schedule_with_overall_and_edge_depths(tmp_path):
    (footings,) = [s for s in read(tmp_path).structural_schedules if s.kind == "footing"]
    # F1: 1500 X 1500, D 550 overall, d 300 at the edge; F2: 2000 X 1800, D 450, d "-" (a block)
    assert [
        (r.tag, r.length_mm, r.breadth_mm, r.depth_mm, r.total_depth_mm) for r in footings.footings
    ] == [
        ("F1", 1500, 1500, 300, 550),
        ("F2", 2000, 1800, 450, None),
    ]


def test_column_schedule_one_row_per_mark(tmp_path):
    (columns,) = [s for s in read(tmp_path).structural_schedules if s.kind == "column"]
    assert not columns.transposed
    # The reinforcement column ("4-16 + 2-12") is not taken for a size.
    assert [(r.tag, r.width_mm, r.depth_mm, r.diameter_mm) for r in columns.columns] == [
        ("C1", 300, 450, None),
        ("C2", None, None, 450),
    ]


def test_column_schedule_with_marks_across(tmp_path):
    (columns,) = [
        s
        for s in read(tmp_path, column_schedule="across").structural_schedules
        if s.kind == "column"
    ]
    assert columns.transposed
    # Two floor ranges; the REINF row has no size and is not a row.
    assert [(r.tag, r.width_mm, r.depth_mm, r.diameter_mm, r.levels) for r in columns.columns] == [
        ("C1", 300, 600, None, "FDN TO GF"),
        ("C2", None, None, 450, "FDN TO GF"),
        ("C1", 300, 450, None, "GF TO FF"),
        ("C2", None, None, 450, "GF TO FF"),
    ]


def test_feet_and_inches(tmp_path):
    dxf = build_foundation_dxf_imperial(tmp_path / "imperial.dxf")
    pdf, info = convert_dxf(dxf.read_bytes())
    (tmp_path / "imperial.pdf").write_bytes(pdf)
    ex = extract_drawing(tmp_path / "imperial.pdf", kind="structural", known_ratio=info.ratio)
    rows = {r.tag: r for s in ex.structural_schedules for r in [*s.footings, *s.columns]}
    # 5'-0" = 60 in = 1524 mm; 1'-6" = 18 in = 457.2 -> 457; 12" = 304.8 -> 305; 18" -> 457
    assert (rows["F1"].length_mm, rows["F1"].breadth_mm, rows["F1"].depth_mm) == (1524, 1524, 457)
    assert (rows["C1"].width_mm, rows["C1"].depth_mm) == (305, 457)
    # The drawing in inches agrees: 60 x 60 and 12 x 18 inches.
    assert {(f.tag, f.length_mm, f.breadth_mm) for f in ex.structure.footings} == {
        ("F1", 1524, 1524)
    }
    assert {(c.tag, c.width_mm, c.depth_mm) for c in ex.structure.columns} == {("C1", 305, 457)}
    assert ex.issues == []


# ------------------------------------------------------------------------------------------
# The plan


def test_footings_and_columns_on_the_plan(tmp_path):
    ex = read(tmp_path)
    st = ex.structure
    # F1 is drawn with a dashed PCC outline around it and its slope's top inside it: neither is
    # another footing. Sizes at 1:100, as drawn.
    footings = sorted((f.tag, f.length_mm, f.breadth_mm) for f in st.footings)
    assert footings == [("F1", 1500, 1500)] * 4 + [("F2", 2000, 1800)] * 2
    columns = sorted((c.tag, c.width_mm, c.depth_mm, c.diameter_mm) for c in st.columns)
    assert columns == [("C1", 300, 450, None)] * 4 + [("C2", None, None, 450)] * 2
    assert ex.issues == []
    assert ex.suggested_kind == "structural"


def test_columns_on_a_wall_layer(tmp_path):
    ex = read(tmp_path, column_layer=False)
    rectangular = [c for c in ex.structure.columns if c.width_mm]
    assert len(rectangular) == 4 and all(c.on_wall_layer for c in rectangular)
    assert any("free-standing square" in i for i in ex.issues)


def test_an_architectural_plan_is_suggested_architectural(tmp_path):
    ex = extract_drawing(build_plan(tmp_path / "plan.pdf"))
    assert (ex.kind, ex.suggested_kind, ex.structure) == ("architectural", "architectural", None)


# ------------------------------------------------------------------------------------------
# The draft


def test_apply_structure(tmp_path):
    draft = apply_structure(starter(), read(tmp_path), "FDN")
    model = draft.model
    types = {t["tag"]: t for t in model["footing_types"]}
    # F1 sloped: depth d 300, slope height D - d = 550 - 300 = 250, its top left to enter.
    assert (types["F1"]["depth_mm"], types["F1"]["slope_height_mm"]) == (300, 250)
    assert "top_length_mm" not in types["F1"]
    assert types["F2"] == {
        "tag": "F2",
        "length_mm": 2000,
        "breadth_mm": 1800,
        "depth_mm": 450,
        "provenance": "SCHEDULE_TABLE",
    }
    assert {t["tag"]: (t.get("width_mm"), t.get("diameter_mm")) for t in model["column_types"]} == {
        "C1": (300, None),
        "C2": (None, 450),
    }
    assert sorted(
        (f["id"], f["type"], f["count"], f["excavation_depth_mm"]) for f in model["footings"]
    ) == [
        ("FDN-F1", "F1", 4, None),
        ("FDN-F2", "F2", 2, None),
    ]
    assert sorted((c["id"], c["count"]) for c in model["columns"]) == [("FDN-C1", 4), ("FDN-C2", 2)]
    assert len(draft.evidence["FDN-F1"]) == 4 and draft.evidence["F1"]
    assert any("enter the size of its top" in n for n in draft.notes)


def test_a_drawing_read_as_architectural_is_not_applied_as_structure(tmp_path):
    ex = extract_drawing(build_foundation_plan(tmp_path / "fdn.pdf"))
    with pytest.raises(ValueError, match="read it as structural first"):
        apply_structure(starter(), ex, "FDN")


def complete(model):
    """What a person enters after applying: depths, the slope's top, the PCC bed, and items."""
    for t in model["footing_types"]:
        t.update(pcc_thickness_mm=100, pcc_projection_mm=100)
        if t["tag"] == "F1":
            t.update(top_length_mm=500, top_breadth_mm=500)
    for f in model["footings"]:
        f["excavation_depth_mm"] = 1500
    model["boq_items"] = [item("R", "footing_concrete", "Cum"), item("K", "column_concrete", "Cum")]
    model["levels"][0]["storey_height_mm"] = 1200
    return model


def test_the_applied_plan_measures(tmp_path):
    model = ProjectModel.model_validate(
        complete(apply_structure(starter(), read(tmp_path), "FDN").model)
    )
    result = takeoff(model)
    concrete = item_result(result, "R")
    # F1 pad 4 x 1.5 x 1.5 x 0.3 = 2.700; slope 4 x (2.25 + 0.25 + 0.75) x 0.25 / 3 = 1.0833 ->
    # 1.083; F2 2 x 2.0 x 1.8 x 0.45 = 3.240; total 7.023
    assert [ln.quantity for ln in concrete.lines] == [D("2.700"), D("1.083"), D("3.240")]
    assert concrete.total == D("7.023")
    # Columns 1200 high: C1 4 x 0.3 x 0.45 x 1.2 = 0.648; C2 2 x pi x 0.45^2 / 4 x 1.2 = 0.382
    assert [ln.quantity for ln in item_result(result, "K").lines] == [D("0.648"), D("0.382")]
    assert all(ln.status == Status.CALCULATED for ln in result.all_lines())


def test_a_drawn_size_unlike_its_schedule_is_a_doubt_until_it_agrees(tmp_path):
    draft = apply_structure(starter(), read(tmp_path, conflict=True), "FDN")
    f2 = next(t for t in draft.model["footing_types"] if t["tag"] == "F2")
    # The schedule is used (2000 x 1800); the doubt is recorded on the type.
    assert (f2["length_mm"], f2["breadth_mm"]) == (2000, 1800)
    assert f2["review_note"].startswith("Drawn 1900 x 2000")
    result = takeoff(ProjectModel.model_validate(complete(draft.model)))
    f2_lines = [ln for ln in item_result(result, "R").lines if ln.description == "Footing (F2)"]
    assert [ln.status for ln in f2_lines] == [Status.NEEDS_REVIEW]
    assert f2_lines[0].quantity == D("3.240")  # measured from the schedule, 2 x 2 x 1.8 x 0.45
    assert f2["review_note"] in f2_lines[0].notes
    # Applied again with the drawing corrected: the doubt goes.
    again = apply_structure(draft.model, read(tmp_path, "fixed.pdf"), "FDN", replace=True)
    assert "review_note" not in next(t for t in again.model["footing_types"] if t["tag"] == "F2")


def test_a_column_size_by_floor_range(tmp_path):
    ex = read(tmp_path, column_schedule="across")
    at_fdn = apply_structure(starter(), ex, "FDN")
    c1 = next(t for t in at_fdn.model["column_types"] if t["tag"] == "C1")
    # FDN TO GF: 300 X 600, drawn 300 x 450: the schedule is used, with a doubt.
    assert (c1["width_mm"], c1["depth_mm"]) == (300, 600) and "review_note" in c1
    at_gf = apply_structure(starter(), ex, "GF")
    c1 = next(t for t in at_gf.model["column_types"] if t["tag"] == "C1")
    assert (c1["width_mm"], c1["depth_mm"], c1.get("review_note")) == (300, 450, None)
    elsewhere = apply_structure(starter() | {"levels": [{"id": "TF", "name": "Terrace"}]}, ex, "TF")
    c1 = next(t for t in elsewhere.model["column_types"] if t["tag"] == "C1")
    assert c1.get("width_mm") is None
    assert any("changes size by floor" in n for n in elsewhere.notes)


def test_transposed_column_schedule_across_two_storeys_in_one_model(tmp_path):
    ex = read(tmp_path, column_schedule="across")
    model = apply_structure(starter(), ex, "FDN").model
    # Applying GF to the same project keeps FDN's C1 (300x600) intact via level-scoped C1-GF.
    gf = apply_structure(model, ex, "GF")
    types = {t["tag"]: (t.get("width_mm"), t.get("depth_mm")) for t in gf.model["column_types"]}
    assert types["C1"] == (300, 600)
    assert types["C1-GF"] == (300, 450)
    cols = {c["id"]: c["type"] for c in gf.model["columns"]}
    assert cols["FDN-C1"] == "C1" and cols["GF-C1"] == "C1-GF"
    # Re-applying GF reuses C1-GF cleanly rather than duplicating types.
    again = apply_structure(gf.model, ex, "GF", replace=True).model
    assert sorted(t["tag"] for t in again["column_types"]) == ["C1", "C1-GF", "C2"]


def test_applying_again_keeps_what_a_person_entered(tmp_path):
    ex = read(tmp_path)
    first = complete(apply_structure(starter(), ex, "FDN").model)
    first["columns"][0]["height_mm"] = 1350
    with pytest.raises(DraftConflict):
        apply_structure(first, ex, "FDN")
    again = apply_structure(first, ex, "FDN", replace=True).model
    f1 = next(t for t in again["footing_types"] if t["tag"] == "F1")
    # The schedule's values again; the PCC bed and the slope's top, which it does not give, kept.
    assert (
        f1["depth_mm"],
        f1["pcc_thickness_mm"],
        f1["pcc_projection_mm"],
        f1["top_length_mm"],
    ) == (
        300,
        100,
        100,
        500,
    )
    assert {f["excavation_depth_mm"] for f in again["footings"]} == {1500}
    assert (
        next(c for c in again["columns"] if c["id"] == first["columns"][0]["id"])["height_mm"]
        == 1350
    )
    assert len(again["footings"]) == 2  # replaced, not added


# ------------------------------------------------------------------------------------------
# The CLI and the app


def test_cli_extract_structural(tmp_path, capsys):
    pdf = build_foundation_plan(tmp_path / "fdn.pdf")
    draft = tmp_path / "draft.yaml"
    assert main(["extract", str(pdf), "--structural", "--draft", str(draft), "--level", "FDN"]) == 0
    out = capsys.readouterr().out
    assert "Footing schedule: FOOTING SCHEDULE" in out and "Structure: 6 footings, 6 columns" in out
    data = yaml.safe_load(draft.read_text(encoding="utf-8"))
    assert {f["type"]: f["count"] for f in data["footings"]} == {"F1": 4, "F2": 2}
    # Read without --structural, the CLI says what it looks like.
    assert main(["extract", str(pdf)]) == 0
    assert (
        "This looks like a structural drawing: read it with --structural."
        in capsys.readouterr().out
    )


def test_app_reads_and_applies_a_structural_drawing(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "Synthetic frame"}).json()["id"]
    data = build_foundation_plan(tmp_path / "fdn.pdf").read_bytes()
    up = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("fdn.pdf", io.BytesIO(data), "application/pdf")},
        data={"page": "1"},
    ).json()
    did = up["entry"]["id"]
    assert up["entry"]["suggested_kind"] == "structural" and up["entry"]["kind"] == "architectural"
    read_back = client.post(f"/api/projects/{pid}/drawings/{did}/read", json={"kind": "structural"})
    assert read_back.status_code == 200
    entry = read_back.json()["entry"]
    assert (entry["kind"], entry["footings"], entry["columns"]) == ("structural", 6, 6)
    applied = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "FDN"}).json()
    assert {f["type"] for f in applied["model"]["footings"]} == {"F1", "F2"}
    evidence = client.get(f"/api/projects/{pid}/evidence").json()
    assert evidence["FDN-F1"]["drawing"] == did and evidence["F1"]["drawing"] == did
    audit = client.get(f"/api/projects/{pid}/audit").json()
    assert any(a.get("action") == "drawing kind set" for a in audit)
