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
from buildmetric.app.store import starter_model
from buildmetric.cli import main
from buildmetric.drawing.draft import DraftConflict
from buildmetric.drawing.draft_structure import apply_structure
from buildmetric.drawing.dxf import convert_dxf
from buildmetric.drawing.extract import extract_drawing
from buildmetric.drawing.layers import guess_role
from buildmetric.inputs import validate_model_data
from buildmetric.model.building import ProjectModel
from buildmetric.model.enums import Status
from buildmetric.rules import load_ruleset
from buildmetric.takeoff import run_takeoff
from tests.drawing_builder import (
    build_foundation_dxf_imperial,
    build_foundation_plan,
    build_plan,
    reinforcement_pdf,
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


def bars(row):
    return [(c.spec, c.count, c.spacing_mm, c.dia_mm) for c in row.reinforcement]


def test_schedule_rows_carry_their_reinforcement(tmp_path):
    ex = read(tmp_path)
    rows = {r.tag: r for s in ex.structural_schedules for r in [*s.footings, *s.columns]}
    assert bars(rows["F1"]) == [("12 @ 150 C/C", None, 150, 12)]
    assert bars(rows["F2"]) == [("16 @ 150 C/C", None, 150, 16)]
    # One cell, two specifications: 4 bars of 16 and 2 of 12.
    assert bars(rows["C1"]) == [("4-16", 4, None, 16), ("2-12", 2, None, 12)]
    assert bars(rows["C2"]) == [("6-16", 6, None, 16)]
    # The cell's bounding box is in the row's (for the evidence of the bars).
    c1 = rows["C1"].reinforcement[0]
    assert c1.bbox[0] >= rows["C1"].bbox[0] and c1.bbox[2] <= rows["C1"].bbox[2]
    assert ex.issues == []


def test_bars_by_floor_range_with_the_marks_across(tmp_path):
    (columns,) = [
        s
        for s in read(tmp_path, column_schedule="across").structural_schedules
        if s.kind == "column"
    ]
    # The REINF row under GF TO FF gives the bars of that range; FDN TO GF gives none.
    assert [(r.tag, r.levels, bars(r)) for r in columns.columns] == [
        ("C1", "FDN TO GF", []),
        ("C2", "FDN TO GF", []),
        ("C1", "GF TO FF", [("4-16", 4, None, 16)]),
        ("C2", "GF TO FF", [("6-16", 6, None, 16)]),
    ]


def test_reinforcement_schedules_on_a_dxf(tmp_path):
    ex = extract_drawing(reinforcement_pdf(tmp_path), kind="structural")
    assert ex.structure is None  # no units, no scale: the schedules only
    rows: dict[tuple[str, str | None], object] = {}
    for s in ex.structural_schedules:
        for r in [*s.footings, *s.columns, *s.beams, *s.slabs]:
            rows[(r.tag, getattr(r, "levels", None))] = r

    def read_as(key):
        return [
            (c.spec, c.count, c.spacing_mm, c.dia_mm, c.direction, c.layers, c.role)
            for c in rows[key].reinforcement
        ]

    # Two-tier header: REINFORCEMENT AT BOTTOM over ALONG L and ALONG B (%%c read as Ø).
    assert read_as(("F3", None)) == [
        ("Ø12 @ 150 C/C", None, 150, 12, "length", ["bottom"], None),
        ("Ø10 @ 200 C/C", None, 200, 10, "breadth", ["bottom"], None),
    ]
    # Split columns MAIN BARS / TIES; TOR; rings on the circular column.
    assert read_as(("C3", None)) == [
        ("8-Ø16", 8, None, 16, None, [], "main"),
        ("Ø8 @ 150 C/C", None, 150, 8, None, [], "tie"),
    ]
    assert read_as(("C4", None)) == [
        ("6 NOS 16 TOR", 6, None, 16, None, [], "main"),
        ("Ø8 RINGS @ 150 C/C", None, 150, 8, None, [], "tie"),
    ]
    assert rows[("C4", None)].reinforcement[1].ring
    # TOP / BOTTOM / STIRRUPS; '#' read as mm with a doubt; an extra bar; zoned stirrups.
    assert read_as(("FB3", None)) == [
        ("2-Ø12", 2, None, 12, None, ["top"], None),
        ("3-Ø16", 3, None, 16, None, ["bottom"], None),
        ("2L-Ø8 @ 150 C/C", None, 150, 8, None, [], "tie"),
    ]
    fb4 = rows[("FB4", None)]
    assert [(c.spec, c.count, c.dia_mm, c.layers, c.role) for c in fb4.reinforcement] == [
        ("2-#12", 2, 12, ["top"], None),
        ("1-#16 EXTRA", 1, 16, ["top"], "extra"),
        ("4-Ø16", 4, 16, ["bottom"], None),
        ("Ø8 @ 100 /150 C/C", None, 8, [], "tie"),
    ]
    assert "Indian use of '#'" in fb4.reinforcement[0].notes[0]
    stirrups = fb4.reinforcement[3]
    assert (stirrups.zoned, stirrups.spacing_mm) == (True, None)
    # MAIN / DIST; "-" in the DIST column of S3 says there are none.
    assert read_as(("S2", None)) == [
        ("Ø10 @ 150 C/C", None, 150, 10, None, [], "main"),
        ("Ø8 @ 200 C/C", None, 200, 8, None, [], "distribution"),
    ]
    assert read_as(("S3", None)) == [
        ("T10 @ 200 C/C BOTH WAYS", None, 200, 10, "both", [], "main"),
    ]
    # Marks across: each range's MAIN BARS and TIES rows, not the footing table beside it.
    assert read_as(("C5", "FDN TO GF")) == [
        ("6-Ø16", 6, None, 16, None, [], "main"),
        ("Ø8 @ 150 C/C", None, 150, 8, None, [], "tie"),
    ]
    assert read_as(("C6", "GF TO FF")) == [
        ("4-Ø12", 4, None, 12, None, [], "main"),
        ("Ø8 @ 200 C/C", None, 200, 8, None, [], "tie"),
    ]
    # Only the zoned stirrups are reported (and the missing scale).
    schedule_issues = [i for i in ex.issues if i.startswith("Schedule")]
    assert schedule_issues == [
        "Schedule FB4: Reinforcement 'Ø8 @ 100/150 C/C': the spacing changes along the member."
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
        "as_read": {
            "length_mm": 2000,
            "breadth_mm": 1800,
            "depth_mm": 450,
            "slope_height_mm": None,
        },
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


def test_beam_and_slab_schedules_and_framing_geometry(tmp_path):
    from buildmetric.model.enums import Provenance, Status
    from tests.drawing_builder import build_framing_plan

    pdf = build_framing_plan(tmp_path / "framing.pdf")
    ex = extract_drawing(pdf, kind="structural")
    assert ex.suggested_kind == "structural"
    by_kind = {s.kind: s for s in ex.structural_schedules}
    assert {
        r.tag: (r.width_mm, r.depth_mm, r.slab_thickness_mm) for r in by_kind["beam"].beams
    } == {
        "FB1": (230, 450, 125),
        "FB2": (230, 500, 125),
    }
    assert {r.tag: r.thickness_mm for r in by_kind["slab"].slabs} == {"S1": 125}
    assert {r.tag: bars(r) for r in by_kind["beam"].beams} == {
        "FB1": [("3-16", 3, None, 16), ("2-12", 2, None, 12)],
        "FB2": [("4-16", 4, None, 16), ("2-12", 2, None, 12)],
    }
    assert {r.tag: bars(r) for r in by_kind["slab"].slabs} == {
        "S1": [("10 @ 150 C/C", None, 150, 10)]
    }

    st = ex.structure
    assert st is not None
    # 4 horizontal FB1 beams (3700 clear) and 3 vertical FB2 beams with rotated labels (4700 clear).
    assert len(st.beams) == 7
    assert sorted((b.tag, b.length_mm, b.width_mm) for b in st.beams) == [
        ("FB1", 3700, 230),
        ("FB1", 3700, 230),
        ("FB1", 3700, 230),
        ("FB1", 3700, 230),
        ("FB2", 4700, 230),
        ("FB2", 4700, 230),
        ("FB2", 4700, 230),
    ]
    # Two clear 4770 x 3770 slab panels; bay 1 has a 1000 x 800 duct opening.
    assert len(st.slabs) == 2
    assert sorted((s.tag, s.length_mm, s.breadth_mm, len(s.openings)) for s in st.slabs) == [
        ("S1", 4770, 3770, 0),
        ("S1", 4770, 3770, 1),
    ]

    # Hand-calculated concrete and formwork takeoff on FF (columns skipped on FF by default).
    base = starter_model("Framing")
    base["levels"] = [{"id": "GF", "name": "GF"}, {"id": "FF", "name": "FF"}]
    base["columns"] = [
        {"id": "GF-C1", "level": "GF", "type": "C1", "count": 6, "provenance": "USER_INPUT"}
    ]
    base["column_types"] = [{"tag": "C1", "width_mm": 300, "depth_mm": 300}]
    draft = apply_structure(base, ex, "FF")
    assert any("Skipped 6 column(s)" in n for n in draft.notes)
    assert all(c["level"] == "GF" for c in draft.model["columns"])
    assert {
        (b["id"], b["count"], b["length_mm"], b["width_mm"], b["depth_mm"])
        for b in draft.model["frame_beams"]
    } == {
        ("FF-FB1", 4, 3700, 230, 450),
        ("FF-FB2", 3, 4700, 230, 500),
    }
    assert all(
        b["slab_thickness_mm"] == 125 and b["provenance"] == Provenance.CAD_TEXT.value
        for b in draft.model["frame_beams"]
    )
    # Bay with opening and bay without opening stay separate entries (4.496 - 0.100 = 4.396 Cum).
    assert len(draft.model["slabs"]) == 2
    draft.model["levels"][0]["storey_height_mm"] = 3000
    draft.model["levels"][1]["storey_height_mm"] = 3000
    draft.model["boq_items"] = [
        {"code": "B1", "description": "RCC beams", "unit": "Cum", "calculator": "beam_concrete"},
        {"code": "B2", "description": "Form beams", "unit": "Sqm", "calculator": "beam_formwork"},
        {"code": "S1", "description": "RCC slabs", "unit": "Cum", "calculator": "slab_concrete"},
        {"code": "S2", "description": "Form slabs", "unit": "Sqm", "calculator": "slab_formwork"},
    ]
    model, _ = validate_model_data(draft.model)
    result = run_takeoff(model, load_ruleset(model.ruleset))
    # FB1 concrete: 4 x 3.7 x 0.23 x 0.45 = 1.532; FB2: 3 x 4.7 x 0.23 x 0.5 = 1.622 -> 3.154 Cum.
    assert result.items[0].total == D("3.154")
    # Default rule set forms beam sides below the 125 mm slab (from schedule's SLAB column):
    # FB1: 4 x 3.7 x (0.23 + 2 x 0.325) = 13.024; FB2: 3 x 4.7 x (0.23 + 2 x 0.375) = 13.818.
    assert result.items[1].total == D("26.842")
    # Slabs: 2 x (4.77 x 3.77 x 0.125 = 2.248) - (1.0 x 0.8 x 0.125 = 0.100) = 4.396 Cum.
    assert result.items[2].total == D("4.396")
    # Slab form: 2 x (4.77 x 3.77 = 17.983) - (1.0 x 0.8 = 0.800) = 35.166 Sqm.
    assert result.items[3].total == D("35.166")
    assert all(ln.status == Status.CALCULATED for it in result.items for ln in it.lines)


def test_framing_disagreement_flags_needs_review_and_schedule_wins(tmp_path):
    from buildmetric.model.enums import Status
    from tests.drawing_builder import build_framing_plan

    # Beam bands drawn 300 wide (schedule 230) and bay 2 says 150 THK (schedule 125).
    pdf = build_framing_plan(
        tmp_path / "framing_conflict.pdf", beam_conflict=True, slab_conflict=True
    )
    ex = extract_drawing(pdf, kind="structural")
    base = starter_model("Framing doubt")
    base["levels"] = [{"id": "GF", "name": "GF"}, {"id": "FF", "name": "FF"}]
    # Explicit columns_level="GF" puts the 6 columns on GF while beams/slabs go to FF.
    draft = apply_structure(base, ex, "FF", columns_level="GF")
    assert len(draft.model["columns"]) == 1
    assert draft.model["columns"][0]["level"] == "GF" and draft.model["columns"][0]["count"] == 6
    assert any("Drawn" in b.get("review_note", "") for b in draft.model["frame_beams"])
    assert any("Drawn" in s.get("review_note", "") for s in draft.model["slabs"])
    for lv in draft.model["levels"]:
        lv["storey_height_mm"] = 3000
    draft.model["boq_items"] = [
        {"code": "B1", "description": "RCC beams", "unit": "Cum", "calculator": "beam_concrete"},
        {"code": "S1", "description": "RCC slabs", "unit": "Cum", "calculator": "slab_concrete"},
    ]
    model, _ = validate_model_data(draft.model)
    result = run_takeoff(model, load_ruleset(model.ruleset))
    # Schedule size wins (230 mm wide beams, 125 mm thick slabs), and lines are NEEDS_REVIEW.
    fb1 = next(ln for ln in result.items[0].lines if "FB1" in ln.description)
    assert fb1.breadth_m == D("0.23") and fb1.status == Status.NEEDS_REVIEW
    conflict_slab = next(ln for ln in result.items[1].lines if ln.status == Status.NEEDS_REVIEW)
    assert conflict_slab.height_m == D("0.125")


def test_framing_carry_over_and_plinth_beam_dxf_and_markup(tmp_path):
    import pymupdf

    from buildmetric.drawing.dxf import convert_dxf
    from buildmetric.model.enums import Status
    from tests.drawing_builder import build_framing_plan, build_plinth_beam_dxf_imperial

    # 1. Single-line beams (no band width) + custom carry-over on replace=True.
    pdf = build_framing_plan(tmp_path / "framing_single.pdf", double_line=False, with_opening=False)
    ex = extract_drawing(pdf, kind="structural")
    base = starter_model("Single-line framing")
    base["levels"] = [{"id": "GF", "name": "GF"}, {"id": "FF", "name": "FF"}]
    first = apply_structure(base, ex, "FF")
    fb1 = next(b for b in first.model["frame_beams"] if b["id"] == "FF-FB1")
    fb1["description"] = "Grid A/1 to 3 (FB1)"
    fb1["landing"] = True
    slab = first.model["slabs"][0]
    slab["edge_mm"] = 8000
    second = apply_structure(first.model, ex, "FF", replace=True)
    fb1_re = next(b for b in second.model["frame_beams"] if b["id"] == "FF-FB1")
    assert fb1_re["description"] == "Grid A/1 to 3 (FB1)" and fb1_re["landing"] is True
    assert second.model["slabs"][0]["edge_mm"] == 8000

    # 2. Plinth beam schedule in inches from DXF sets on_ground=True and width=229, depth=381.
    dxf_bytes = build_plinth_beam_dxf_imperial(tmp_path / "plinth.dxf").read_bytes()
    dxf_pdf, info = convert_dxf(dxf_bytes)
    pfile = tmp_path / "plinth.pdf"
    pfile.write_bytes(dxf_pdf)
    ex_dxf = extract_drawing(
        pfile,
        source="plinth.dxf",
        known_ratio=info.ratio if info.exact else None,
        kind="structural",
    )
    assert ex_dxf.structure is not None and len(ex_dxf.structure.beams) == 1
    assert ex_dxf.structure.beams[0].length_mm == 3658  # 156" - 12" = 144" = 3657.6 -> 3658 mm
    plinth = apply_structure(starter_model("Plinth"), ex_dxf, "GF")
    pb1 = plinth.model["frame_beams"][0]
    assert (pb1["width_mm"], pb1["depth_mm"], pb1["on_ground"]) == (229, 381, True)

    # 3. Structural /markup.pdf and Trace work cleanly on framing beams and slabs via app API.
    client = TestClient(create_app(tmp_path / "app_data"))
    pid = client.post("/api/projects", json={"name": "Framing API"}).json()["id"]
    did = client.post(
        f"/api/projects/{pid}/drawings",
        files={
            "file": (
                "framing.pdf",
                io.BytesIO(build_framing_plan(tmp_path / "f2.pdf").read_bytes()),
                "application/pdf",
            )
        },
        data={"page": "1"},
    ).json()["entry"]["id"]
    read_res = client.post(f"/api/projects/{pid}/drawings/{did}/read", json={"kind": "structural"})
    assert (read_res.json()["entry"]["beams"], read_res.json()["entry"]["slabs"]) == (7, 2)
    applied = client.post(
        f"/api/projects/{pid}/drawings/{did}/apply",
        json={"level": "FF", "columns_level": "GF"},
    ).json()
    m = applied["model"]
    for lv in m["levels"]:
        lv["storey_height_mm"] = 3000
    m["boq_items"] = [
        {"code": "B1", "description": "RCC beams", "unit": "Cum", "calculator": "beam_concrete"},
        {"code": "S1", "description": "RCC slabs", "unit": "Cum", "calculator": "slab_concrete"},
    ]
    client.put(f"/api/projects/{pid}/model", json=m)
    tk = client.post(f"/api/projects/{pid}/takeoff").json()
    assert tk["items"][0]["status"] == Status.CALCULATED.value
    mk = client.get(f"/api/projects/{pid}/markup.pdf")
    assert mk.status_code == 200
    doc = pymupdf.open(stream=mk.content, filetype="pdf")
    assert "FF-FB1:" in doc[0].get_text()


def test_structural_drawing_edits_persist_and_apply(tmp_path):
    client = TestClient(create_app(tmp_path / "struct_edits"))
    pid = client.post("/api/projects", json={"name": "Structural edits"}).json()["id"]
    did = client.post(
        f"/api/projects/{pid}/drawings",
        files={
            "file": (
                "fdn.pdf",
                io.BytesIO(build_foundation_plan(tmp_path / "fdn.pdf").read_bytes()),
                "application/pdf",
            )
        },
        data={"page": "1"},
    ).json()["entry"]["id"]
    st = client.post(
        f"/api/projects/{pid}/drawings/{did}/read", json={"kind": "structural"}
    ).json()["extraction"]["structure"]
    f0 = st["footings"][0]
    c0 = st["columns"][0]
    fx, fy = (f0["bbox"][0] + f0["bbox"][2]) / 2, (f0["bbox"][1] + f0["bbox"][3]) / 2
    cx, cy = (c0["bbox"][0] + c0["bbox"][2]) / 2, (c0["bbox"][1] + c0["bbox"][3]) / 2

    # 1. Tag an existing footing and remove a column, checking edit_results and persistence.
    res1 = client.post(
        f"/api/projects/{pid}/drawings/{did}/edits",
        json={"action": "tag_structure", "element": "footing", "at": [[fx, fy]], "tag": "F2"},
    ).json()
    e1 = res1["extraction"]["edit_results"][0]
    assert e1["found"] == 1 and res1["extraction"]["structure"]["footings"][0]["tag"] == "F2"

    res2 = client.post(
        f"/api/projects/{pid}/drawings/{did}/edits",
        json={"action": "remove_structure", "element": "column", "at": [[cx, cy]]},
    ).json()
    assert len(res2["extraction"]["structure"]["columns"]) == 5

    # Deleting the removal edit restores the 6th column on re-read.
    del_res = client.delete(f"/api/projects/{pid}/drawings/{did}/edits/E2").json()
    assert len(del_res["extraction"]["structure"]["columns"]) == 6

    # 2. Add footing, circular column, and single-line + band beams.
    k = st["mm_per_pt"]
    client.post(
        f"/api/projects/{pid}/drawings/{did}/edits",
        json={
            "action": "add_footing",
            "box": [400, 400, 400 + 1200 / k, 400 + 1200 / k],
            "tag": "F3",
        },
    )
    client.post(
        f"/api/projects/{pid}/drawings/{did}/edits",
        json={
            "action": "add_column",
            "box": [450, 450, 450 + 400 / k, 450 + 400 / k],
            "tag": "C3",
            "circular": True,
        },
    )
    res_b1 = client.post(
        f"/api/projects/{pid}/drawings/{did}/edits",
        json={
            "action": "add_beam",
            "a": [100, 200],
            "b": [100 + 3000 / k, 200],
            "width_mm": 230,
            "tag": "PB1",
        },
    ).json()
    res_b2 = client.post(
        f"/api/projects/{pid}/drawings/{did}/edits",
        json={"action": "add_beam", "a": [100, 260], "b": [100 + 2000 / k, 260]},
    ).json()
    st_after = res_b2["extraction"]["structure"]
    assert len(st_after["footings"]) == 7 and st_after["footings"][-1]["length_mm"] == 1200
    assert len(st_after["columns"]) == 7 and st_after["columns"][-1]["diameter_mm"] == 400
    assert len(st_after["beams"]) == 2
    assert (
        st_after["beams"][0]["length_mm"],
        st_after["beams"][0]["width_mm"],
        st_after["beams"][0]["centreline"],
    ) == (3000, 230, False)
    assert (
        st_after["beams"][1]["length_mm"],
        st_after["beams"][1]["width_mm"],
        st_after["beams"][1]["centreline"],
    ) == (2000, None, True)
    assert res_b1["extraction"]["edit_results"][-1]["targets"][0] == "BG1"

    # Switching to architectural skips structural edits cleanly; switching back replays them.
    arch = client.post(
        f"/api/projects/{pid}/drawings/{did}/read", json={"kind": "architectural"}
    ).json()["extraction"]
    assert arch["structure"] is None and any(
        "not applied: no geometry was read" in issue for issue in arch["issues"]
    )
    back = client.post(
        f"/api/projects/{pid}/drawings/{did}/read", json={"kind": "structural"}
    ).json()["extraction"]
    assert (len(back["structure"]["footings"]), len(back["structure"]["beams"])) == (7, 2)

    applied = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "FDN"}).json()
    assert any(b["length_mm"] == 3000 for b in applied["model"]["frame_beams"])
    assert any(
        t["tag"] == "C3" and t["diameter_mm"] == 400 for t in applied["model"]["column_types"]
    )


def test_schedule_unit_headers_and_mm_inline_sizes():
    from buildmetric.drawing.pdf import Span
    from buildmetric.drawing.structural_schedule import find_structural_schedules

    def sp(text, x, y):
        return Span(
            text=text,
            x0=x,
            y0=y,
            x1=x + len(text) * 4,
            y1=y + 8,
            layer="T",
            size=8,
            horizontal=True,
        )

    spans = [
        sp("FOOTING SCHEDULE", 10, 10),
        sp("MARK", 10, 26),
        sp("L (mm)", 60, 26),
        sp("B (mm)", 110, 26),
        sp("D (mm)", 160, 26),
        sp("d (mm)", 210, 26),
        sp("F1", 10, 42),
        sp("1800", 60, 42),
        sp("1500", 110, 42),
        sp("600", 160, 42),
        sp("250", 210, 42),
        # Beam & slab schedules side by side ("230mm X 450mm" and adjacent SLAB SCHEDULE heading).
        sp("BEAM SCHEDULE", 10, 90),
        sp("SLAB SCHEDULE", 250, 90),
        sp("MARK", 10, 106),
        sp("SIZE", 70, 106),
        sp("MARK", 250, 106),
        sp("T (mm)", 300, 106),
        sp("FB1", 10, 122),
        sp("230mm X 450mm", 70, 122),
        sp("S1", 250, 122),
        sp("135", 300, 122),
    ]
    by_kind = {s.kind: s for s in find_structural_schedules(spans)}
    f1 = by_kind["footing"].footings[0]
    assert (f1.length_mm, f1.breadth_mm, f1.depth_mm, f1.total_depth_mm) == (1800, 1500, 250, 600)
    fb1 = by_kind["beam"].beams[0]
    assert (fb1.width_mm, fb1.depth_mm, fb1.slab_thickness_mm) == (230, 450, None)
    assert by_kind["slab"].slabs[0].thickness_mm == 135
