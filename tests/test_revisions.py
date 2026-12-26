"""Drawing revisions (M7c-2): moved/resized entities matching by reading overlap tolerance,
non-destructive revision archiving, carried settings and edits, lost-edit reporting, sibling
file handoff, atomic rollback on bad uploads, and revision -> re-apply -> baseline diff.
Synthetic drawings and models only."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.app.store import starter_model
from buildmetric.drawing import apply_extraction
from buildmetric.drawing.draft import match_by_place
from buildmetric.drawing.draft_structure import apply_structure
from buildmetric.drawing.models import (
    DrawingExtraction,
    ScaleEstimate,
    StructuralSchedule,
)
from buildmetric.geometry.models import (
    BeamGeom,
    FloorGeometry,
    FootingGeom,
    NameSpace,
    RemoveOpening,
    StructureGeometry,
)
from tests.drawing_builder import FLOOR_SCHEDULE, MM_PER_PT, build_floor_dxf, build_floor_plan


def build_two_room_floor(
    path: Path,
    *,
    hall_x1_mm: int = 3830,
    hall_shift_mm: int = 0,
    with_annexe: bool = True,
    annexe_x1_mm: int = 6200,
    title: str = "GROUND FLOOR REV",
) -> Path:
    """Synthetic clean 1:100 layered floor plan PDF for revision diff tests:
    - HALL on the left: starts (0..hall_x1_mm, 0..3200 mm) shifted by ``hall_shift_mm``;
    - optional ANNEXE on the right: (hall_x1_mm..annexe_x1_mm, 0..3200 mm), unnamed on sheet;
    - door D1 in the top wall, door schedule on the right."""
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)
    oc = {
        name: doc.add_ocg(name) for name in ("A-WALL", "A-DOOR", "A-DOOR-TAGS", "A-TEXT", "A-DIMS")
    }
    ox, oy = 180.0, 220.0

    def pt(x_mm: float, y_mm: float) -> tuple[float, float]:
        return (round(ox + x_mm / MM_PER_PT, 2), round(oy + y_mm / MM_PER_PT, 2))

    # Draw walls with a 230 mm gap for D1 at x = 1200..2200 on the bottom external wall.
    h0 = hall_shift_mm
    hx = hall_x1_mm + hall_shift_mm
    right = (annexe_x1_mm + hall_shift_mm) if with_annexe else hx
    t = 230
    walls = [
        (h0, 0, right, t),
        (h0, 3200, h0 + 1200, 3200 + t),
        (h0 + 2200, 3200, right, 3200 + t),
        (h0, 0, h0 + t, 3200 + t),
        (right - t, 0, right, 3200 + t),
    ]
    if with_annexe:
        walls.append((hx - 115, 0, hx + 115, 3200 + t))
    for x0, y0, x1, y1 in walls:
        page.draw_rect(pymupdf.Rect(*pt(x0, y0), *pt(x1, y1)), oc=oc["A-WALL"], width=0.8)

    # Door D1 leaf + tag.
    page.draw_line(pt(h0 + 1200, 3200), pt(h0 + 2200, 3200 + t), oc=oc["A-DOOR"], width=0.5)
    page.insert_text(pt(h0 + 1550, 3200 + t + 320), "D1", fontsize=5, oc=oc["A-DOOR-TAGS"])

    # Room label in HALL only; ANNEXE is intentionally unlabeled so NameSpace can name it.
    cx, cy = pt(h0 + (hall_x1_mm - 230) / 2 + 115, 1600)
    hall_w_mm = hall_x1_mm - (345 if with_annexe else 460)
    size_txt = f"{hall_w_mm}X2970"
    page.insert_text((cx - 12, cy + 2), size_txt, fontsize=5, oc=oc["A-TEXT"])
    page.insert_text((cx - 8, cy - 6), "HALL", fontsize=5, oc=oc["A-TEXT"])

    # Five agreeing dimensions at 1:100 (different values, so calibrate claims 1:100 automatically).
    overall = right - h0
    dims_h = [
        (overall, h0, right, -900),
        (hall_w_mm, h0 + t, hx - (115 if with_annexe else t), -550),
        (1200, h0, h0 + 1200, 3200 + t + 650),
    ]
    for value, a, b, y in dims_h:
        page.draw_line(pt(a, y), pt(b, y), oc=oc["A-DIMS"], width=0.3)
        for xx in (a, b):
            page.draw_line(pt(xx, y - 120), pt(xx, y + 120), oc=oc["A-DIMS"], width=0.3)
        mx, my = pt((a + b) / 2, y)
        page.insert_text((mx - 8, my - 2), str(value), fontsize=4, oc=oc["A-DIMS"])
    dims_v = [
        (3200 + t, 0, 3200 + t, -800),
        (2970, t, 3200, -450),
    ]
    for value, a, b, x in dims_v:
        page.draw_line(pt(x, a), pt(x, b), oc=oc["A-DIMS"], width=0.3)
        for yy in (a, b):
            page.draw_line(pt(x - 120, yy), pt(x + 120, yy), oc=oc["A-DIMS"], width=0.3)
        mx, my = pt(x, (a + b) / 2)
        page.insert_text((mx - 2, my + 8), str(value), fontsize=4, rotate=90, oc=oc["A-DIMS"])

    # Title and opening schedule.
    page.insert_text((880, 120), "DOOR AND WINDOW SCHEDULE", fontsize=8, oc=oc["A-TEXT"])
    for x, head in ((880, "TAG"), (920, "SIZE"), (980, "SILL"), (1025, "LINTEL")):
        page.insert_text((x, 140), head, fontsize=6, oc=oc["A-TEXT"])
    for i, (tag, size, sill, lintel) in enumerate(FLOOR_SCHEDULE[:2]):
        y = 156 + 14 * i
        for x, cell in ((880, tag), (920, size), (980, sill), (1025, lintel)):
            page.insert_text((x, y), cell, fontsize=6, oc=oc["A-TEXT"])
    page.insert_text((880, 790), title, fontsize=8, oc=oc["A-TEXT"])
    path.write_bytes(doc.tobytes())
    doc.close()
    return path


def _arch_extraction(
    *,
    spaces: list[dict],
    walls: list[dict] | None = None,
    openings: list[dict] | None = None,
) -> DrawingExtraction:
    geom = FloorGeometry(
        mm_per_pt=35.2778,
        spaces=spaces,
        walls=walls or [],
        openings=openings or [],
        grid=[],
    )
    return DrawingExtraction(
        source="rev.pdf",
        kind="architectural",
        sha256="a" * 64,
        page=0,
        page_count=1,
        width_pt=1190,
        height_pt=842,
        layers=["A-WALL"],
        text_spans=1,
        schedules=[],
        tags=[],
        rooms=[],
        scale=ScaleEstimate(ratio=100.0, mm_per_pt=35.2778, source="manual"),
        geometry=geom,
    )


def _space(
    sid: str, name: str | None, bbox: tuple[float, float, float, float], w_mm: int, b_mm: int
):
    x0, y0, x1, y1 = bbox
    return {
        "id": sid,
        "label": None,
        "name": name,
        "polygon": [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)],
        "bbox": bbox,
        "point": ((x0 + x1) / 2, (y0 + y1) / 2),
        "area_m2": round(w_mm * b_mm / 1e6, 3),
        "length_mm": w_mm,
        "breadth_mm": b_mm,
        "rectangular": True,
        "edges_mm": [w_mm, b_mm, w_mm, b_mm],
    }


def _wall(
    wid: str, bbox: tuple[float, float, float, float], length_mm: int, horizontal: bool = True
):
    return {
        "id": wid,
        "description": f"Wall {wid}",
        "horizontal": horizontal,
        "bbox": bbox,
        "length_mm": length_mm,
        "thickness_mm": 230,
    }


def _opening(
    oid: str, tag: str, bbox: tuple[float, float, float, float], spaces: list[str], wall: str
):
    return {
        "id": oid,
        "tag": tag,
        "bbox": bbox,
        "width_mm": 1000,
        "thickness_mm": 230,
        "spaces": spaces,
        "wall": wall,
    }


# -- overlap matching (reading tolerance in drawing/) ---------------------------------------------


def test_moved_and_resized_entities_keep_user_values_by_overlap():
    ex1 = _arch_extraction(
        spaces=[_space("S1", "HALL", (100, 100, 200, 190), 3600, 3200)],
        walls=[_wall("W1", (100, 188, 200, 194), 3600)],
        openings=[_opening("O1", "D1", (130, 188, 158, 194), ["S1"], "W1")],
    )
    first = apply_extraction(starter_model("Synthetic"), ex1, "GF")
    model = first.model
    model["rooms"][0]["finishes"] = {"flooring": "vitrified", "wall_paint": "emulsion"}
    model["rooms"][0]["plaster_height_mm"] = 3000
    model["walls"][0]["height_mm"] = 2750
    model["walls"][0]["material"] = "brick"
    model["openings"][0]["sill_finish"] = "granite"
    old_room_id = model["rooms"][0]["id"]
    model["beams"] = [{"id": "B1", "room": old_room_id, "length_mm": 3200, "depth_mm": 300}]

    # Revision 2: hall widened to 4000 (new id GF-HALL-4000x3200!) and shifted 6 pt right;
    # wall and door nudged 4 pt down (thin wall box relies on minimum extent padding).
    ex2 = _arch_extraction(
        spaces=[_space("S1", "HALL", (106, 100, 218, 190), 4000, 3200)],
        walls=[_wall("W1", (106, 192, 218, 198), 4000)],
        openings=[_opening("O1", "D1", (134, 192, 162, 198), ["S1"], "W1")],
    )
    again = apply_extraction(model, ex2, "GF", replace=True, previous_evidence=first.evidence)
    room = again.model["rooms"][0]
    assert room["id"] == "GF-HALL-4000x3200"
    assert room["finishes"] == {"flooring": "vitrified", "wall_paint": "emulsion"}
    assert room["plaster_height_mm"] == 3000
    assert (again.model["walls"][0]["height_mm"], again.model["walls"][0]["material"]) == (
        2750,
        "brick",
    )
    assert again.model["openings"][0]["sill_finish"] == "granite"
    assert again.model["beams"][0]["room"] == "GF-HALL-4000x3200"


def test_far_or_ambiguous_moves_do_not_false_match():
    ex1 = _arch_extraction(spaces=[_space("S1", "OLD_BAY", (100, 100, 190, 180), 3000, 2800)])
    first = apply_extraction(starter_model("Synthetic"), ex1, "GF")
    model = first.model
    model["rooms"][0]["finishes"] = {"flooring": "kota"}

    # Far replacement on the other side of the page: no overlap -> finishes NOT copied.
    ex2 = _arch_extraction(spaces=[_space("S1", "FAR_BAY", (500, 400, 590, 480), 3100, 2800)])
    again = apply_extraction(model, ex2, "GF", replace=True, previous_evidence=first.evidence)
    assert again.model["rooms"][0].get("finishes", {}) == {}

    # Ambiguous merge: two adjacent rooms merged into one combined polygon spanning both equally.
    matches = match_by_place(
        [{"id": "GF-A"}, {"id": "GF-B"}],
        [{"id": "GF-MERGED"}],
        {"GF-A": [(100, 100, 150, 180)], "GF-B": [(150, 100, 200, 180)]},
        {"GF-MERGED": [(100, 100, 200, 180)]},
    )
    assert matches == []


def test_walls_numbered_again_keep_their_own_values_and_references():
    """Wall ids are numbered in reading order: a revision with a new wall first renumbers the
    others, so the wall read as GF-W1 before is GF-W2 now. Values set by hand follow the
    place, references entered by hand are renamed, and what the revision reads is untouched."""
    hall = _space("S1", "HALL", (100, 100, 200, 190), 3600, 3200)
    a, b, c = (100, 188, 200, 194), (100, 96, 200, 102), (300, 400, 400, 406)
    ex1 = _arch_extraction(spaces=[hall], walls=[_wall("W1", a, 3600), _wall("W2", b, 3600)])
    first = apply_extraction(starter_model("Synthetic"), ex1, "GF")
    model = first.model
    assert [w["id"] for w in model["walls"]] == ["GF-W1", "GF-W2"]
    model["walls"][0]["height_mm"] = 2750  # the wall at a
    model["walls"][1]["height_mm"] = 3100  # the wall at b
    # A ventilator entered by hand on the wall at b.
    model["openings"].append(
        {
            "id": "GF-V-HAND",
            "type": "V1",
            "level": "GF",
            "count": 1,
            "spaces": [model["rooms"][0]["id"]],
            "wall": "GF-W2",
            "provenance": "USER_INPUT",
        }
    )

    # Revision: a new wall at c is read first; the door is read on the wall at a (now GF-W2).
    ex2 = _arch_extraction(
        spaces=[hall],
        walls=[_wall("W1", c, 3600), _wall("W2", a, 3600), _wall("W3", b, 3600)],
        openings=[_opening("O1", "D1", (130, 188, 158, 194), ["S1"], "W2")],
    )
    again = apply_extraction(model, ex2, "GF", replace=True, previous_evidence=first.evidence)
    heights = {w["id"]: w.get("height_mm") for w in again.model["walls"]}
    # The new wall at c gets nothing by hand; a keeps 2750 and b keeps 3100 under their new ids.
    assert heights == {"GF-W1": None, "GF-W2": 2750, "GF-W3": 3100}
    walls_of = {o["id"]: o["wall"] for o in again.model["openings"]}
    # The door read now stays on the wall it was read on (a = GF-W2); the ventilator entered
    # by hand follows the wall at b to its new id GF-W3.
    assert walls_of == {"GF-D1": "GF-W2", "GF-V-HAND": "GF-W3"}


def test_moved_structural_beam_keeps_settings_and_bar_group_link():
    def struct_ex(length_mm: int, bbox: tuple[float, float, float, float]) -> DrawingExtraction:
        geom = StructureGeometry(
            mm_per_pt=35.2778,
            footings=[
                FootingGeom(
                    id="FG1", bbox=(90, 90, 120, 120), length_mm=1500, breadth_mm=1500, tag="F1"
                )
            ],
            beams=[
                BeamGeom(id="BG1", horizontal=True, bbox=bbox, length_mm=length_mm, centreline=True)
            ],
        )
        return DrawingExtraction(
            source="struct.pdf",
            kind="structural",
            sha256="b" * 64,
            page=0,
            page_count=1,
            width_pt=1190,
            height_pt=842,
            layers=["S-BEAM"],
            text_spans=1,
            schedules=[],
            structural_schedules=[
                StructuralSchedule(kind="footing", heading="FOOTINGS", bbox=(0, 0, 10, 10))
            ],
            tags=[],
            rooms=[],
            scale=ScaleEstimate(ratio=100.0, mm_per_pt=35.2778, source="manual"),
            structure=geom,
        )

    # Centreline beam: y0 == y1 (zero height box!).
    first = apply_structure(starter_model("Synthetic"), struct_ex(3000, (100, 200, 185, 200)), "GF")
    model = first.model
    beam_id = model["frame_beams"][0]["id"]
    model["frame_beams"][0]["width_mm"] = 230
    model["frame_beams"][0]["depth_mm"] = 450
    model["frame_beams"][0]["description"] = "Plinth tie beam PB-X"
    model["bar_groups"] = [
        {
            "id": "BG-U1",
            "level": "GF",
            "member": beam_id,
            "dia_mm": 12,
            "shape": "straight",
            "per_member": 2,
            "provenance": "USER_INPUT",
        }
    ]

    # Revision shifts beam 3 pt down and lengthens it to 3300 mm -> new id!
    again = apply_structure(
        model,
        struct_ex(3300, (100, 203, 194, 203)),
        "GF",
        replace=True,
        previous_evidence=first.evidence,
        bars=False,
    )
    beam = again.model["frame_beams"][0]
    assert beam["id"] != beam_id
    assert (beam["width_mm"], beam["depth_mm"], beam["description"]) == (
        230,
        450,
        "Plinth tie beam PB-X",
    )
    assert again.model["bar_groups"][0]["member"] == beam["id"]


# -- revision upload API, archiving, siblings, rollback -------------------------------------------


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "data"))


def _pid(client, name="Rev project") -> str:
    return client.post("/api/projects", json={"name": name}).json()["id"]


def test_revision_archives_old_file_carries_settings_reports_lost_edits_and_diffs(client, tmp_path):
    pid = _pid(client)
    rev1_path = build_two_room_floor(tmp_path / "rev1.pdf", title="GF PLAN R1")
    rev1_bytes = rev1_path.read_bytes()
    uploaded = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("rev1.pdf", rev1_bytes)},
    ).json()
    did = uploaded["entry"]["id"]
    assert uploaded["entry"]["revision"] == 1 if "revision" in uploaded["entry"] else True

    # Set manual scale, layer override, boundaries, and two edits:
    # E1 names the right-hand space ("ANNEXE"); E2 tries to remove D1 at bottom wall.
    assert (
        client.post(
            f"/api/projects/{pid}/drawings/{did}/read",
            json={
                "scale": {"source": "ratio", "ratio": 100.0},
                "profile": {"A-WALL": "wall"},
            },
        ).status_code
        == 200
    )
    ex1 = client.get(f"/api/projects/{pid}/drawings/{did}").json()["extraction"]
    annexe = next(s for s in ex1["geometry"]["spaces"] if s["name"] is None)
    d1 = ex1["geometry"]["openings"][0]
    e1 = NameSpace(at=[annexe["point"]], name="ANNEXE").model_dump(mode="json")
    # Put an opening removal at exact D1 center, and a second NameSpace inside annexe right edge
    # that disappears when ANNEXE is removed in Rev 2.
    assert client.post(f"/api/projects/{pid}/drawings/{did}/edits", json=e1).status_code == 200
    op_edit = RemoveOpening(
        at=[((d1["bbox"][0] + d1["bbox"][2]) / 2, (d1["bbox"][1] + d1["bbox"][3]) / 2)]
    ).model_dump(mode="json")
    assert client.post(f"/api/projects/{pid}/drawings/{did}/edits", json=op_edit).status_code == 200

    # Apply Rev 1 to GF, add vitrified finish & BOQ, verify HALL line, freeze baseline "Rev 1".
    applied = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"}).json()
    model = applied["model"]
    model["levels"] = [
        {"id": "GF", "name": "Ground", "plaster_height_mm": 3000, "brick_height_mm": 2800}
    ]
    for r in model["rooms"]:
        r["finishes"] = {"flooring": "vitrified"}
        r["plaster_height_mm"] = 3100
    model["boq_items"] = [
        {
            "code": "1",
            "description": "Vitrified flooring",
            "unit": "Sqm",
            "calculator": "flooring",
            "finish": "vitrified",
        }
    ]
    assert client.put(f"/api/projects/{pid}/model", json=model).json()["problems"] == []
    res1 = client.post(f"/api/projects/{pid}/takeoff").json()
    fps = [ln["fingerprint"] for item in res1["items"] for ln in item["lines"]]
    assert client.post(f"/api/projects/{pid}/review", json={"fingerprints": fps}).status_code == 200
    bid = client.post(f"/api/projects/{pid}/baselines", json={"label": "Rev 1"}).json()["id"]

    # Upload Rev 2: HALL grows to 4200 and shifts 150 mm right; ANNEXE is omitted so E1 loses its
    # space while E2 still finds shifted/same-area D1 -> reports E1 as lost!
    rev2_path = build_two_room_floor(
        tmp_path / "rev2.pdf",
        hall_x1_mm=4300,
        hall_shift_mm=150,
        with_annexe=False,
        title="GF PLAN R2",
    )
    rev = client.post(
        f"/api/projects/{pid}/drawings/{did}/revision",
        files={"file": ("rev2.pdf", rev2_path.read_bytes())},
        data={"note": "Widened hall, dropped annexe"},
    )
    assert rev.status_code == 200, rev.json()
    body = rev.json()
    assert body["entry"]["revision"] == 2
    assert body["entry"]["filename"] == "rev2.pdf"
    assert body["entry"]["rev_note"] == "Widened hall, dropped annexe"
    assert len(body["entry"]["revisions"]) == 1
    assert body["entry"]["revisions"][0]["filename"] == "rev1.pdf"
    assert body["carried"]["level"] == "GF"
    assert "1:100 typed by hand" in body["carried"]["scale"]
    assert body["carried"]["profile_layers"] == 1
    assert body["carried"]["edits_total"] == 2
    assert body["carried"]["edits_applied"] == 1
    assert [e["id"] for e in body["carried"]["lost_edits"]] == ["E1"]

    # Archived Rev 1 PDF and extraction stay intact and readable.
    arch = client.get(f"/api/projects/{pid}/drawings/{did}/revisions/1")
    assert arch.status_code == 200
    assert arch.json()["revision"]["filename"] == "rev1.pdf"
    arch_file = client.get(f"/api/projects/{pid}/drawings/{did}/revisions/1/file")
    assert arch_file.status_code == 200 and arch_file.content == rev1_bytes

    # Re-apply Rev 2: shifted/widened HALL keeps its vitrified finish & 3100 plaster height!
    reapplied = client.post(
        f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF", "replace": True}
    )
    assert reapplied.status_code == 200, reapplied.json()
    new_model = reapplied.json()["model"]
    assert len(new_model["rooms"]) == 1
    hall_after = new_model["rooms"][0]
    assert hall_after["finishes"] == {"flooring": "vitrified"}
    assert hall_after["plaster_height_mm"] == 3100
    assert "Replaced" in reapplied.json()["notes"][0]

    # Compare against baseline Rev 1: HALL grew (new size/text -> removed + added) and ANNEXE
    # was removed, so both baseline verifications lapsed and item 1 has the exact net change.
    from decimal import Decimal as D

    changes = client.get(f"/api/projects/{pid}/baselines/{bid}/changes").json()
    assert changes["counts"]["verifications_lapsed"] == 2
    assert {c["change"] for c in changes["lines"]} == {"added", "removed"}
    [item_change] = changes["items"]
    assert (item_change["code"], item_change["change"]) == ("1", "changed")
    assert D(item_change["difference"]) == D(item_change["total"]) - D(
        item_change["baseline_total"]
    )
    assert D(item_change["line_difference"]) == D(item_change["difference"])


def test_dxf_to_pdf_revision_clears_stale_dxf_state_and_handles_region(client, tmp_path):
    pid = _pid(client, "DXF rev")
    dxf_bytes = build_floor_dxf(tmp_path / "floor.dxf").read_bytes()
    uploaded = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("floor.dxf", dxf_bytes)},
    ).json()
    did = uploaded["entry"]["id"]
    assert uploaded["entry"]["format"] == "dxf"
    w = uploaded["extraction"]["width_pt"]
    h = uploaded["extraction"]["height_pt"]
    # Crop a region in the far corner; then upload a smaller PDF whose page is too small for it.
    assert (
        client.post(
            f"/api/projects/{pid}/drawings/{did}/read",
            json={
                "region": [
                    round(w * 0.65, 1),
                    round(h * 0.65, 1),
                    round(w * 0.95, 1),
                    round(h * 0.95, 1),
                ]
            },
        ).status_code
        == 200
    )
    small = pymupdf.open()
    pg = small.new_page(width=max(100, int(w * 0.5)), height=max(100, int(h * 0.5)))
    pg.insert_text((40, 40), "1000", fontsize=6)
    small_bytes = small.tobytes()
    small.close()

    rev = client.post(
        f"/api/projects/{pid}/drawings/{did}/revision",
        files={"file": ("small.pdf", small_bytes)},
    )
    assert rev.status_code == 200, rev.json()
    body = rev.json()
    assert "format" not in body["entry"] and "dxf" not in body["entry"]
    assert body["carried"]["region_dropped"] is True
    assert body["entry"]["revisions"][0]["format"] == "dxf"


def test_revision_invalid_upload_rolls_back_and_preserves_siblings(client, tmp_path):
    pid = _pid(client)
    sheet = build_floor_plan(tmp_path / "sheet.pdf", plans=2).read_bytes()
    first = client.post(
        f"/api/projects/{pid}/drawings", files={"file": ("sheet.pdf", sheet)}
    ).json()
    did = first["entry"]["id"]
    copy_res = client.post(f"/api/projects/{pid}/drawings/{did}/copy").json()
    sibling = copy_res["entry"]["id"]

    # Bad upload (.txt or corrupt bytes) fails cleanly with 400 and leaves everything untouched.
    bad = client.post(
        f"/api/projects/{pid}/drawings/{did}/revision",
        files={"file": ("bad.txt", b"not a pdf")},
    )
    assert bad.status_code == 400
    bad_pdf = client.post(
        f"/api/projects/{pid}/drawings/{did}/revision",
        files={"file": ("broken.pdf", b"%PDF-1.4\nbroken")},
    )
    assert bad_pdf.status_code == 400
    still = client.get(f"/api/projects/{pid}/drawings/{did}").json()["entry"]
    assert still["filename"] == "sheet.pdf" and "revisions" not in still

    # Valid revision of owner `did` hands off the old shared PDF cleanly to `sibling`.
    rev2 = build_two_room_floor(tmp_path / "p1_rev2.pdf").read_bytes()
    ok = client.post(
        f"/api/projects/{pid}/drawings/{did}/revision",
        files={"file": ("p1_rev2.pdf", rev2)},
    )
    assert ok.status_code == 200
    assert ok.json()["entry"]["revision"] == 2
    # Sibling still reads the original sheet!
    sib_read = client.post(f"/api/projects/{pid}/drawings/{sibling}/read")
    assert sib_read.status_code == 200
    assert sib_read.json()["entry"]["spaces"] == 14

    # Deleting `did` cleans up its revision archive without breaking `sibling`.
    url = f"/api/projects/{pid}/drawings/{did}"
    assert client.delete(url, params={"confirm": True}).status_code == 204
    blobs = client.app.state.store.blobs
    assert blobs.files(f"projects/{pid}/drawings/revisions/{did}") == []
    assert client.post(f"/api/projects/{pid}/drawings/{sibling}/read").status_code == 200
