"""Tests for M7g-2: Vector elevation drawing reader (uniform wall height, horizontal steps,
pitched gable triangles, datum annotations), non-destructive proposals, CLI --elevation, and
the /elevation/apply review endpoint."""

from __future__ import annotations

import json
from pathlib import Path

import ezdxf
import pymupdf
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.cli import EXIT_OK
from buildmetric.cli import main as cli_main
from buildmetric.drawing import extract_drawing
from buildmetric.drawing.scale import PT_TO_PAPER_MM
from tests.helpers import item, make_model

MM_PER_PT = PT_TO_PAPER_MM * 100


def _build_stepped_gable_elevation_pdf(
    path: Path,
    *,
    title: str = "NORTH ELEVATION",
    roof_datum: str = "RIDGE +4.500",
    mono_pitch: bool = False,
) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=500)
    wall = doc.add_ocg("A-WALL", on=True)
    dim = doc.add_ocg("A-DIM", on=True)
    txt = doc.add_ocg("A-TEXT", on=True)

    ox, base_y = 80.0, 360.0

    def p(dx_mm: float, dy_mm: float) -> tuple[float, float]:
        # dy_mm is height upward from base_y.
        return (ox + dx_mm / MM_PER_PT, base_y - dy_mm / MM_PER_PT)

    # Continuous base line 0..10000 mm
    page.draw_line(p(0, 0), p(10000, 0), oc=wall, width=1.5)
    # Bay 1 (0..6000, height 3000) + Bay 2 (6000..10000, height 1800)
    page.draw_line(p(0, 0), p(0, 3000), oc=wall, width=1.5)
    page.draw_line(p(0, 3000), p(6000, 3000), oc=wall, width=1.5)
    page.draw_line(p(6000, 0), p(6000, 3000), oc=wall, width=1.5)
    page.draw_line(p(6000, 1800), p(10000, 1800), oc=wall, width=1.5)
    page.draw_line(p(10000, 0), p(10000, 1800), oc=wall, width=1.5)

    # Interior window outline in Bay 1 (must NOT shadow Bay 1's 3000 mm top edge)
    page.draw_rect(pymupdf.Rect(p(1500, 2100), p(3000, 900)), oc=wall, width=0.5)

    if mono_pitch:
        # Single asymmetric slope above Bay 1: 0@3000 -> 6000@4200
        page.draw_line(p(0, 3000), p(6000, 4200), oc=wall, width=1.5)
    else:
        # Symmetric gable peak above Bay 1: (0,3000)->(3000,4500)->(6000,3000)
        page.draw_line(p(0, 3000), p(3000, 4500), oc=wall, width=1.5)
        page.draw_line(p(3000, 4500), p(6000, 3000), oc=wall, width=1.5)

    # Agreeing dimension lines for automatic 1:100 calibration (scale.MIN_AGREEING = 5)
    for idx, dim_mm in enumerate((10000, 6000, 4000, 3000, 1800)):
        y_dim = base_y + 18 + idx * 10
        x_end = ox + dim_mm / MM_PER_PT
        page.draw_line((ox, y_dim), (x_end, y_dim), oc=dim, width=0.5)
        for x_val in (ox, x_end):
            page.draw_line((x_val, y_dim - 3), (x_val, y_dim + 3), oc=dim, width=0.5)
        page.insert_text(
            (ox + dim_mm / (2 * MM_PER_PT) - 8, y_dim - 2), str(dim_mm), fontsize=6, oc=dim
        )

    # Datum labels & title block
    page.insert_text((ox + 10250 / MM_PER_PT, base_y + 2), "GL +0.000", fontsize=7, oc=txt)
    page.insert_text(
        (ox + 10250 / MM_PER_PT, base_y - 3000 / MM_PER_PT + 2), "EAVE +3.000", fontsize=7, oc=txt
    )
    page.insert_text(
        (ox + 10250 / MM_PER_PT, base_y - 4500 / MM_PER_PT + 2), roof_datum, fontsize=7, oc=txt
    )
    page.insert_text((80, 460), title, fontsize=11, oc=txt)

    path.write_bytes(doc.tobytes())
    doc.close()
    return path


def _build_elevation_dxf(path: Path) -> Path:
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4  # mm
    msp = doc.modelspace()
    doc.layers.add("WALL")
    doc.layers.add("TEXT")
    # Uniform 8000 x 3200 wall + symmetric 8000 x 1600 gable peak above eave
    msp.add_line((0, 0), (8000, 0), dxfattribs={"layer": "WALL"})
    msp.add_line((0, 0), (0, 3200), dxfattribs={"layer": "WALL"})
    msp.add_line((0, 3200), (8000, 3200), dxfattribs={"layer": "WALL"})
    msp.add_line((8000, 0), (8000, 3200), dxfattribs={"layer": "WALL"})
    msp.add_line((0, 3200), (4000, 4800), dxfattribs={"layer": "WALL"})
    msp.add_line((4000, 4800), (8000, 3200), dxfattribs={"layer": "WALL"})
    msp.add_text("FRONT ELEVATION", dxfattribs={"layer": "TEXT", "height": 250}).set_placement(
        (500, -800)
    )
    doc.saveas(path)
    return path


def test_elevation_pdf_stepped_bays_gable_and_datums(tmp_path):
    pdf = _build_stepped_gable_elevation_pdf(tmp_path / "north_elev.pdf")
    # Reading without --elevation suggests elevation from title block.
    arch = extract_drawing(pdf, 0, kind="architectural")
    assert arch.suggested_kind == "elevation"
    assert arch.elevation is None

    ex = extract_drawing(pdf, 0, kind="elevation")
    assert ex.kind == "elevation"
    assert round(ex.scale.ratio) == 100
    el = ex.elevation
    assert el is not None
    assert el.total_length_mm == 10000
    assert el.uniform_height_mm is None
    assert [(s.length_mm, s.height_mm) for s in el.steps] == [
        (6000, 3000),
        (4000, 1800),
    ]
    assert len(el.gables) == 1
    g = el.gables[0]
    assert (g.base_mm, g.height_mm, g.eave_height_mm, g.needs_review) == (6000, 1500, 3000, False)
    assert [(d.label, d.height_mm, d.needs_review) for d in el.datums] == [
        ("GL +0.000", 0, False),
        ("EAVE +3.000", 3000, False),
        ("RIDGE +4.500", 4500, False),
    ]


def test_elevation_dxf_uniform_facade_and_cli_extract(tmp_path, capsys):
    dxf = _build_elevation_dxf(tmp_path / "front_elev.dxf")
    js = tmp_path / "elev.json"
    assert cli_main(["extract", str(dxf), "--elevation", "--json", str(js)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "Proposed uniform height: 3200 mm (length 8000 mm)" in out
    assert "Proposed gables (1):" in out
    assert "base 8000 mm, rise 1600 mm" in out
    assert "Proposals only: review and apply to External faces" in out
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["elevation"]["uniform_height_mm"] == 3200
    assert data["elevation"]["gables"][0]["base_mm"] == 8000
    assert data["elevation"]["gables"][0]["height_mm"] == 1600


def test_elevation_disagreeing_datum_and_mono_pitch_slope_need_review(tmp_path):
    pdf = _build_stepped_gable_elevation_pdf(
        tmp_path / "review_elev.pdf",
        roof_datum="ROOF LVL +5.800",
        mono_pitch=True,
    )
    ex = extract_drawing(pdf, 0, kind="elevation")
    el = ex.elevation
    assert el is not None
    assert el.datums[-1].needs_review is True
    assert "disagrees" in el.datums[-1].notes[0]
    assert len(el.gables) == 1
    assert el.gables[0].needs_review is True
    assert el.gables[0].base_mm == 6000 and el.gables[0].height_mm == 1200


def test_elevation_proposals_only_and_explicit_apply_endpoint(tmp_path):
    client = TestClient(create_app(tmp_path / "data"))
    pid = client.post("/api/projects", json={"name": "Elevation API Test"}).json()["id"]
    model = make_model(
        external_faces=[
            {
                "id": "GF-X1",
                "level": "GF",
                "description": "North facade",
                "length_mm": 10000,
                "finish": "ext",
                "paint_finish": "apex",
                "openings": [],
            }
        ],
        items=[
            item("92", "external_plaster", finish="ext"),
            item("93", "external_paint", finish="apex"),
        ],
    ).model_dump(mode="json")
    assert client.put(f"/api/projects/{pid}/model", json=model).status_code == 200

    pdf = _build_stepped_gable_elevation_pdf(tmp_path / "elev.pdf")
    uploaded = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("north_elev.pdf", pdf.read_bytes(), "application/pdf")},
    ).json()
    did = uploaded["entry"]["id"]
    assert uploaded["extraction"]["suggested_kind"] == "elevation"

    reread = client.post(
        f"/api/projects/{pid}/drawings/{did}/read", json={"kind": "elevation"}
    ).json()
    el = reread["extraction"]["elevation"]
    assert len(el["steps"]) == 2
    assert len(el["gables"]) == 1

    # Model is STILL untouched: reading never overwrites external_faces.
    current_face = client.get(f"/api/projects/{pid}").json()["model"]["external_faces"][0]
    assert not current_face.get("steps") and not current_face.get("gables")
    assert current_face.get("height_mm") is None

    # Generic /apply refuses elevation drawings cleanly.
    assert (
        client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"}).status_code
        == 400
    )

    # Apply reviewed proposals onto GF-X1, keeping finish & paint_finish intact.
    applied = client.post(
        f"/api/projects/{pid}/drawings/{did}/elevation/apply",
        json={
            "level": "GF",
            "target_face_id": "GF-X1",
            "steps": [
                {
                    "description": s["description"],
                    "length_mm": s["length_mm"],
                    "height_mm": s["height_mm"],
                }
                for s in el["steps"]
            ],
            "gables": [
                {
                    "description": g["description"],
                    "base_mm": g["base_mm"],
                    "height_mm": g["height_mm"],
                }
                for g in el["gables"]
            ],
            "set_level_external_height_mm": 3000,
            "evidence_boxes": [s["bbox"] for s in el["steps"]] + [g["bbox"] for g in el["gables"]],
        },
    )
    assert applied.status_code == 200
    body = applied.json()
    assert body["problems"] == []
    updated_face = body["model"]["external_faces"][0]
    assert updated_face["finish"] == "ext" and updated_face["paint_finish"] == "apex"
    assert len(updated_face["steps"]) == 2
    assert len(updated_face["gables"]) == 1
    assert body["model"]["levels"][0]["external_height_mm"] == 3000
    assert "GF-X1" in client.get(f"/api/projects/{pid}/evidence").json()

    # Hand check: 6*3 + 4*1.8 + 0.5*6*1.5 = 18.0 + 7.2 + 4.5 = 29.700 Sqm.
    takeoff_res = client.post(f"/api/projects/{pid}/takeoff").json()
    assert {i["code"]: i["total"] for i in takeoff_res["items"]} == {
        "92": "29.700",
        "93": "29.700",
    }

    # A brand new external face (target_face_id=None) is the person's: USER_INPUT provenance.
    new_face = client.post(
        f"/api/projects/{pid}/drawings/{did}/elevation/apply",
        json={
            "level": "GF",
            "description": "East porch gable",
            "length_mm": 6000,
            "gables": [{"description": "Gable", "base_mm": 6000, "height_mm": 1500}],
            "gable_only": True,
        },
    )
    assert new_face.status_code == 200
    faces = new_face.json()["model"]["external_faces"]
    assert len(faces) == 2
    assert (faces[1]["id"], faces[1]["provenance"], faces[1]["gable_only"]) == (
        "GF-EL1",
        "USER_INPUT",
        True,
    )
    # Strict body: a misspelt key is refused, not dropped; gables of different bases need a
    # length given, never the first one's base guessed.
    url = f"/api/projects/{pid}/drawings/{did}/elevation/apply"
    typo = {"level": "GF", "length_mm": 6000, "set_level_external_heigth_mm": 3000}
    assert client.post(url, json=typo).status_code == 422
    two = [
        {"description": "A", "base_mm": 6000, "height_mm": 1500},
        {"description": "B", "base_mm": 4000, "height_mm": 1000},
    ]
    refused = client.post(url, json={"level": "GF", "gables": two, "gable_only": True})
    assert refused.status_code == 400 and "different bases" in refused.json()["detail"]
    # Onto a face still unfinished: refused in words (it was an error of the server).
    kept = client.get(f"/api/projects/{pid}").json()["model"]
    blank = {**kept["external_faces"][0], "id": "GF-X9", "description": None}
    unfinished = {**kept, "external_faces": [*kept["external_faces"], blank]}
    client.put(f"/api/projects/{pid}/model", json=unfinished)
    onto = client.post(url, json={"level": "GF", "target_face_id": "GF-X9", "height_mm": 3000})
    assert (onto.status_code, onto.json()["detail"]) == (422, "description: not filled in")
    client.put(f"/api/projects/{pid}/model", json=kept)
    # Reading a plan of GF again replaces what was read from drawings, never this face.
    from buildmetric.drawing import apply_extraction
    from tests.test_revisions import _arch_extraction, _space

    plan = _arch_extraction(spaces=[_space("S1", "HALL", (100, 100, 200, 190), 3600, 3200)])
    model = client.get(f"/api/projects/{pid}").json()["model"]
    again = apply_extraction(model, plan, "GF", replace=True)
    assert "GF-EL1" in [f["id"] for f in again.model.get("external_faces", [])]

    # A face with evidence from the plan keeps it when an elevation is applied onto it (so a
    # revision of the plan still finds the face); a face created here gets the elevation's.
    store = client.app.state.store
    plan_boxes = {"drawing": "plan", "page": 0, "boxes": [[10.0, 10.0, 200.0, 16.0]]}
    store.save_evidence(pid, {**store.evidence(pid), "GF-X1": plan_boxes})
    onto = client.post(
        url,
        json={
            "level": "GF",
            "target_face_id": "GF-X1",
            "height_mm": 3000,
            "evidence_boxes": [[1.0, 2.0, 30.0, 40.0]],
        },
    )
    assert onto.status_code == 200
    assert any("Kept the evidence of GF-X1" in n for n in onto.json()["notes"])
    made = client.post(
        url,
        json={
            "level": "GF",
            "length_mm": 4000,
            "height_mm": 2800,
            "evidence_boxes": [[5.0, 6.0, 50.0, 60.0]],
        },
    ).json()
    new_id = made["model"]["external_faces"][-1]["id"]
    shown = client.get(f"/api/projects/{pid}/evidence").json()
    assert shown["GF-X1"] == plan_boxes
    assert shown[new_id] == {"drawing": did, "page": 0, "boxes": [[5.0, 6.0, 50.0, 60.0]]}
