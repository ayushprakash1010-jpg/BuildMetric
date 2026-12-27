"""Local web app API: drawing upload -> draft model -> takeoff -> Excel."""

import io
from decimal import Decimal as D

import openpyxl
import pytest
from fastapi.testclient import TestClient

from buildmetric.ai.client import Reply
from buildmetric.app import create_app
from tests.drawing_builder import build_plan


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "data"))


@pytest.fixture
def pdf_bytes(tmp_path):
    return build_plan(tmp_path / "plan.pdf").read_bytes()


def _create(client, name="Synthetic hostel"):
    response = client.post("/api/projects", json={"name": name})
    assert response.status_code == 201
    return response.json()["id"]


def _upload(client, pid, data, name="plan.pdf"):
    return client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": (name, io.BytesIO(data), "application/pdf")},
        data={"page": "1"},
    )


def _complete(model):
    """What a reviewer fills in after applying the drawing."""
    model["levels"][0].update(name="Ground Floor", plaster_height_mm=3000, brick_height_mm=2800)
    for room in model["rooms"]:
        if room["name"] is None:
            room["name"] = "STORE"
        room["finishes"] = {"flooring": "vitrified"}
    d2 = next(o for o in model["openings"] if o["type"] == "D2")
    d2.update(spaces=["GF-ROOM-3900x3100"], wall_thickness_mm=230)
    model["boq_items"] = [
        {
            "code": "1",
            "description": "Vitrified tile flooring",
            "unit": "Sqm",
            "calculator": "flooring",
            "finish": "vitrified",
        }
    ]
    return model


def test_full_flow(client, pdf_bytes):
    pid = _create(client)
    assert client.get("/").status_code == 200  # the UI is served
    assert [p["id"] for p in client.get("/api/projects").json()] == [pid]

    uploaded = _upload(client, pid, pdf_bytes)
    assert uploaded.status_code == 201
    entry = uploaded.json()["entry"]
    assert (entry["schedule_rows"], entry["tags"], entry["rooms"]) == (5, 14, 8)
    did = entry["id"]

    image = client.get(f"/api/projects/{pid}/drawings/{did}/page.png")
    assert image.status_code == 200
    assert image.content.startswith(b"\x89PNG")

    applied = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"})
    assert applied.status_code == 200
    model = applied.json()["model"]
    assert applied.json()["problems"]  # an unnamed room, no BOQ items, ...

    blocked = client.post(f"/api/projects/{pid}/takeoff")
    assert blocked.status_code == 422
    assert blocked.json()["detail"]["problems"]

    saved = client.put(f"/api/projects/{pid}/model", json=_complete(model)).json()
    now = client.get(f"/api/projects/{pid}").json()["version"]
    assert saved == {"saved": True, "version": now, "problems": []}

    result = client.post(f"/api/projects/{pid}/takeoff").json()
    flooring = result["items"][0]
    # Rooms: ROOM 3 x 3.900 x 3.100 = 36.270, STAFF ROOM 1 x 3.300 x 2.900 = 9.570,
    # STORE 1 x 2.600 x 2.100 = 5.460, TOILET 1 x 1.700 x 1.400 = 2.380,
    # W.C. 2 x 1.400 x 1.100 = 3.080; D2 sills 3 x 0.900 x 0.230 = 0.621.
    # 36.270 + 9.570 + 5.460 + 2.380 + 3.080 + 0.621 = 57.381
    assert D(flooring["total"]) == D("57.381")
    codes = {i["code"] for i in result["issues"]}
    assert {"TAG_NOT_IN_SCHEDULE", "OPENING_ORPHAN", "RULESET_UNCONFIRMED"} <= codes

    export = client.get(f"/api/projects/{pid}/export.xlsx")
    assert export.status_code == 200
    workbook = openpyxl.load_workbook(io.BytesIO(export.content))
    assert {"Summary", "Abstract"} <= set(workbook.sheetnames)

    again = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"})
    assert again.status_code == 409  # would replace the reviewed entries

    yaml_text = client.get(f"/api/projects/{pid}/model.yaml").text
    assert "GF-ROOM-3900x3100" in yaml_text


def test_bad_uploads_are_refused(client, pdf_bytes):
    pid = _create(client)
    not_pdf = _upload(client, pid, b"hello", name="notes.txt")
    assert not_pdf.status_code == 400
    broken = _upload(client, pid, b"%PDF-1.7 garbage", name="broken.pdf")
    assert broken.status_code == 400
    assert client.get(f"/api/projects/{pid}").json()["meta"]["drawings"] == []


def test_unknown_or_unsafe_ids_are_not_found(client):
    assert client.get("/api/projects/nope").status_code == 404
    assert client.get("/api/projects/..%2F..%2Fsecrets").status_code == 404
    pid = _create(client)
    assert client.get(f"/api/projects/{pid}/drawings/..%2Fmeta").status_code == 404


def test_rule_set_must_be_a_packaged_preset(client, tmp_path):
    pid = _create(client)
    model = client.get(f"/api/projects/{pid}").json()["model"]
    model.update(
        ruleset=str(tmp_path / "elsewhere.yaml"),
        levels=[{"id": "GF", "name": "Ground"}],
        boq_items=[
            {
                "code": "1",
                "description": "x",
                "unit": "Nos",
                "calculator": "manual",
                "extra_lines": [{"description": "x", "nos": 1, "level": "GF"}],
            }
        ],
    )
    client.put(f"/api/projects/{pid}/model", json=model)
    response = client.post(f"/api/projects/{pid}/takeoff")
    assert response.status_code == 422
    assert "not a packaged preset" in response.json()["detail"]["message"]


def _manual_model(client, pid):
    model = client.get(f"/api/projects/{pid}").json()["model"]
    model.update(
        levels=[{"id": "GF", "name": "Ground"}],
        boq_items=[
            {
                "code": "1",
                "description": "Synthetic item",
                "unit": "Nos",
                "calculator": "manual",
                "extra_lines": [{"description": "x", "nos": 2, "level": "GF"}],
            }
        ],
    )
    client.put(f"/api/projects/{pid}/model", json=model)


def test_rule_set_is_confirmed_by_name_and_date(client):
    pid = _create(client)
    _manual_model(client, pid)
    url = f"/api/projects/{pid}/ruleset"
    shown = client.get(url).json()
    assert (shown["ref"], shown["status"], shown["own"]) == (
        "india_pwd_default@0.10.0",
        "DRAFT_UNCONFIRMED",
        False,
    )
    sill = next(r for r in shown["rules"] if r["ref"] == "skirting.rmt_max_sill_mm")
    assert sill["value"] == "0" and sill["citation"]
    assert shown["problems"] == []

    who = {"confirmed_by": "A. Engineer, EE", "confirmed_on": "2026-12-06"}
    assert client.post(f"{url}/confirm", json={**who, "checked": False}).status_code == 400
    done = client.post(f"{url}/confirm", json={**who, "checked": True}).json()
    assert (done["status"], done["own"], done["confirmed_by"], done["confirmed_on"]) == (
        "CONFIRMED",
        True,
        "A. Engineer, EE",
        "2026-12-06",
    )
    result = client.post(f"/api/projects/{pid}/takeoff").json()
    assert result["ruleset"]["status"] == "CONFIRMED"
    warnings = client.get(f"/api/projects/{pid}/preflight").json()["warnings"]
    assert not any("DRAFT_UNCONFIRMED" in w for w in warnings)

    withdrawn = client.post(f"{url}/withdraw").json()
    assert (withdrawn["status"], withdrawn["own"]) == ("DRAFT_UNCONFIRMED", True)
    assert client.delete(url).json()["own"] is False
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    for action in (
        "rule set confirmed",
        "rule set confirmation withdrawn",
        "rule set reset to the packaged preset",
    ):
        assert action in actions


def test_an_uploaded_rule_set_starts_unconfirmed(client):
    import yaml

    pid = _create(client)
    url = f"/api/projects/{pid}/ruleset"
    data = yaml.safe_load(client.get(f"{url}.yaml").content)
    data["skirting"]["rmt_max_sill_mm"] = 900
    data["citations"]["skirting.rmt_max_sill_mm"] = "Agreement clause 7 (synthetic)"
    data.update(status="CONFIRMED", confirmed_by="Someone", confirmed_on="2026-01-01")
    # Edited but still named as the packaged preset: refused, a workbook would misname it.
    same_id = client.post(f"{url}.yaml", files={"file": ("r.yaml", yaml.safe_dump(data))})
    assert same_id.status_code == 400
    assert "give the edited rule set its own id" in same_id.json()["detail"]

    data["id"] = "block_c_rules"
    uploaded = client.post(f"{url}.yaml", files={"file": ("r.yaml", yaml.safe_dump(data))}).json()
    assert (uploaded["status"], uploaded["own"]) == ("DRAFT_UNCONFIRMED", True)
    assert (uploaded["ref"], uploaded["based_on"]) == (
        "block_c_rules@0.10.0",
        "india_pwd_default@0.10.0",
    )
    sill = next(r for r in uploaded["rules"] if r["ref"] == "skirting.rmt_max_sill_mm")
    assert sill == {
        "ref": "skirting.rmt_max_sill_mm",
        "value": "900",
        "citation": "Agreement clause 7 (synthetic)",
    }

    del data["citations"]["skirting.rmt_max_sill_mm"]
    bad = client.post(f"{url}.yaml", files={"file": ("r.yaml", yaml.safe_dump(data))})
    assert bad.status_code == 400
    assert "skirting.rmt_max_sill_mm: no citation" in bad.json()["detail"]
    odd = {**data, "id": "../x"}
    wrong = client.post(f"{url}.yaml", files={"file": ("r.yaml", yaml.safe_dump(odd))})
    assert "a rule set id is" in wrong.json()["detail"]
    # The takeoff uses the edited rule set under its own name.
    _manual_model(client, pid)
    used = client.post(f"/api/projects/{pid}/takeoff").json()["ruleset"]
    assert (used["ref"], used["based_on"]) == ("block_c_rules@0.10.0", "india_pwd_default@0.10.0")
    broken = client.post(f"{url}.yaml", files={"file": ("r.yaml", "rounding: [")})
    assert broken.status_code == 400


def test_model_yaml_round_trip(client):
    pid = _create(client)
    upload = client.post(
        f"/api/projects/{pid}/model.yaml",
        files={"file": ("m.yaml", b"project: {name_of_work: A, building: B}\nlevels: []\n")},
    )
    assert upload.status_code == 200
    assert "boq_items: add at least one BOQ item" in upload.json()["problems"]
    bad = client.post(
        f"/api/projects/{pid}/model.yaml", files={"file": ("m.yaml", b"- just a list")}
    )
    assert bad.status_code == 400


# -- drawings with geometry, DXF and several pages ----------------------------------------------


def _floor(tmp_path, **kw):
    from tests.drawing_builder import build_floor_plan

    return build_floor_plan(tmp_path / "floor.pdf", **kw).read_bytes()


def test_dxf_upload(client, tmp_path):
    from tests.drawing_builder import build_floor_dxf

    pid = _create(client)
    data = build_floor_dxf(tmp_path / "floor.dxf").read_bytes()
    response = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("floor.dxf", io.BytesIO(data), "application/octet-stream")},
    )
    assert response.status_code == 201
    entry = response.json()["entry"]
    assert (entry["format"], entry["known_ratio"], entry["spaces"], entry["walls"]) == (
        "dxf",
        100.0,
        7,
        10,
    )
    assert entry["suggested_level"] == "GF"
    assert client.get(f"/api/projects/{pid}/drawings/{entry['id']}/page.png").status_code == 200
    bad = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("broken.dxf", io.BytesIO(b"0\nSECTION\n2\nENTITIES\n"), "text/plain")},
    )
    assert bad.status_code == 400


def test_dxf_with_wrong_units_can_use_the_dimension_scale(client, tmp_path):
    from tests.drawing_builder import build_floor_dxf

    pid = _create(client)
    data = build_floor_dxf(tmp_path / "floor.dxf", units=5).read_bytes()  # says cm; is mm
    entry = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("floor.dxf", io.BytesIO(data), "application/octet-stream")},
    ).json()["entry"]
    # Read as cm the plan is 10 times too large and fits A0 at 1:250. A 3600 dimension is then
    # 3600 x 10 / 250 = 144 paper mm long, so the dimension text says 3600 / 144 = 1:25.
    assert entry["known_ratio"] == 250.0
    found = client.get(f"/api/projects/{pid}/drawings/{entry['id']}").json()["extraction"]
    assert found["scale"]["source"] == "units"
    assert "The dimension text suggests 1:25" in found["scale"]["note"]

    url = f"/api/projects/{pid}/drawings/{entry['id']}/read"
    read = client.post(url, json={"scale": {"source": "dimensions"}}).json()
    assert read["entry"]["scale"] == {"source": "dimensions"}
    scale = read["extraction"]["scale"]
    assert (scale["ratio"], scale["source"]) == (25.0, "dimensions")
    assert (read["entry"]["spaces"], read["entry"]["walls"]) == (7, 10)  # as the mm DXF

    back = client.post(url, json={"scale": {"source": "auto"}}).json()
    assert back["entry"]["scale"] is None
    assert back["extraction"]["scale"]["ratio"] == 250.0
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert actions.count("drawing scale set") == 2


def test_scale_set_by_hand(client, tmp_path):
    from buildmetric.drawing.scale import PT_TO_PAPER_MM

    pid = _create(client)
    did = _upload(client, pid, _floor(tmp_path), "floor.pdf").json()["entry"]["id"]
    url = f"/api/projects/{pid}/drawings/{did}/read"

    # Two points 36 paper mm apart (102.05 pt) that are 3600 mm apart: 3600 / 36 = 1:100.
    points = {"source": "points", "paper_pt": 36 / PT_TO_PAPER_MM, "real_mm": 3600}
    read = client.post(url, json={"scale": points}).json()
    scale = read["extraction"]["scale"]
    assert (round(scale["ratio"], 6), scale["source"]) == (100.0, "manual")
    assert scale["note"] == "1:100 set by hand (two points 3600 mm apart)."
    assert read["entry"]["scale"]["paper_mm"] == 36.0

    # 1:50 typed: the dimension text disagrees, and the reading says so.
    typed = client.post(url, json={"scale": {"source": "ratio", "ratio": 50}}).json()
    assert typed["extraction"]["scale"]["note"].startswith("1:50 set by hand (typed).")
    assert any("suggests 1:100" in i for i in typed["extraction"]["issues"])

    for bad in (
        {"source": "points", "paper_pt": 100},  # no known length
        {"source": "ratio", "ratio": 0.5},  # 1:0.5 is not a drawing scale
        {"source": "points", "paper_pt": 0.001, "real_mm": 100000},  # 1:282 million
    ):
        assert client.post(url, json={"scale": bad}).status_code == 400, bad
    assert client.post(url, json={"scale": {"source": "guess"}}).status_code == 422


def test_all_pages_share_one_file(client, tmp_path):
    pid = _create(client)
    response = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("set.pdf", io.BytesIO(_floor(tmp_path, pages=2)), "application/pdf")},
        data={"pages": "all"},
    )
    assert response.status_code == 201
    first, second = response.json()["added"]
    assert (first["page"], second["page"], second["file"]) == (0, 1, first["id"])
    assert (first["suggested_level"], second["suggested_level"]) == ("GF", "FF")
    files = client.app.state.store.blobs.files(f"projects/{pid}/drawings")
    assert [f.name for f in files if f.name.endswith(".pdf")] == [f"{first['id']}.pdf"]
    # Deleting the page that owns the file hands it to the other page.
    client.delete(f"/api/projects/{pid}/drawings/{first['id']}")
    assert client.get(f"/api/projects/{pid}/drawings/{second['id']}/page.png").status_code == 200
    assert client.post(f"/api/projects/{pid}/drawings/{second['id']}/read").status_code == 200
    bad = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("set.pdf", io.BytesIO(_floor(tmp_path)), "application/pdf")},
        data={"pages": "2-x"},
    )
    assert bad.status_code == 400


def test_layer_roles_can_be_changed(client, tmp_path):
    pid = _create(client)
    did = _upload(client, pid, _floor(tmp_path)).json()["entry"]["id"]
    url = f"/api/projects/{pid}/drawings/{did}/read"
    off = client.post(url, json={"profile": {"A-WALL": "other"}}).json()
    assert off["extraction"]["geometry"] is None
    assert off["entry"]["profile"] == {"A-WALL": "other"}
    assert client.post(url).json()["extraction"]["geometry"] is None  # the roles are kept
    on = client.post(url, json={"profile": {"A-WALL": "wall"}}).json()
    assert len(on["extraction"]["geometry"]["walls"]) == 10
    assert client.post(url, json={"profile": {"A-WALL": "roof"}}).status_code == 400


def test_boundary_lines_close_an_open_side(client, tmp_path):
    from tests.drawing_builder import MM_PER_PT

    def pt(x, y):  # build_floor_plan puts the plan origin at (150, 260) pt, drawn at 1:100
        return [150 + x / MM_PER_PT, 260 + y / MM_PER_PT]

    pid = _create(client)
    did = _upload(client, pid, _floor(tmp_path)).json()["entry"]["id"]
    url = f"/api/projects/{pid}/drawings/{did}/read"
    # A line across the corridor (x = 10500), clicked 140 mm short of both of its walls: it is
    # taken to the walls, and the corridor is read as two spaces, each open on that side.
    line = pt(10500, 3800) + pt(10500, 5300)
    read = client.post(url, json={"boundaries": [line]}).json()
    assert read["entry"]["boundaries"] == [line]
    spaces = read["extraction"]["geometry"]["spaces"]
    assert len(spaces) == 8  # 7 rooms, the corridor now in two
    opened = sorted(
        (sp["length_mm"], sp["breadth_mm"], sp["open_mm"]) for sp in spaces if sp["open_mm"]
    )
    # The corridor is 5460 - 3660 = 1800 wide; its pieces are 10500 - 230 = 10270 and
    # 11560 - 10500 = 1060 long.
    assert opened == [(1800, 1060, [1800]), (10270, 1800, [1800])]
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert "boundary lines set" in actions
    assert len(client.post(url).json()["extraction"]["geometry"]["spaces"]) == 8  # kept

    # A line too short to tell its direction is left out, and the reading says so.
    dot = client.post(url, json={"boundaries": [pt(10500, 4000) * 2]}).json()
    assert len(dot["extraction"]["geometry"]["spaces"]) == 7
    assert any("1 boundary line(s) shorter than 20 mm" in i for i in dot["extraction"]["issues"])
    cleared = client.post(url, json={"boundaries": []}).json()
    assert (cleared["entry"]["boundaries"], cleared["entry"]["spaces"]) == ([], 7)

    for bad in ([[1, 2, 3]], [line] * 501):
        assert client.post(url, json={"boundaries": bad}).status_code == 422
    nan = '{"boundaries": [[NaN, 1, 2, 3]]}'  # Python's JSON reader takes NaN; we do not
    response = client.post(url, content=nan, headers={"content-type": "application/json"})
    assert response.status_code == 422


def test_boundary_lines_stay_with_their_page(client, tmp_path):
    pid = _create(client)
    response = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("set.pdf", io.BytesIO(_floor(tmp_path, pages=2)), "application/pdf")},
        data={"pages": "all"},
    )
    url = f"/api/projects/{pid}/drawings/{response.json()['added'][0]['id']}/read"
    assert client.post(url, json={"boundaries": [[400, 360, 400, 420]]}).status_code == 200
    moved = client.post(url, json={"page": 2}).json()
    assert (moved["entry"]["page"], moved["entry"]["boundaries"]) == (1, [])
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert "boundary lines removed" in actions


def test_edits_made_on_the_drawing(client, tmp_path):
    from tests.drawing_builder import floor_pt

    pid = _create(client)
    did = _upload(client, pid, _floor(tmp_path)).json()["entry"]["id"]
    base = f"/api/projects/{pid}/drawings/{did}"
    applied = client.post(f"{base}/apply", json={"level": "GF"}).json()["model"]
    toilet = next(r for r in applied["rooms"] if r["name"] == "TOILET")
    toilet["finishes"] = {"flooring": "anti-skid"}
    client.put(f"/api/projects/{pid}/model", json=applied)

    named = client.post(
        f"{base}/edits",
        json={"action": "name_space", "at": [list(floor_pt(1130, 7190))], "name": "WASH"},
    ).json()
    assert [e["id"] for e in named["entry"]["edits"]] == ["E1"]
    names = {s["name"] for s in named["extraction"]["geometry"]["spaces"]}
    assert "WASH" in names and "TOILET" not in names
    tagged = client.post(
        f"{base}/edits",
        json={
            "action": "tag_opening",
            "at": [list(floor_pt(1450, 3545))],
            "tag": "D2P",
            "like": "D2",
        },
    ).json()
    results = tagged["extraction"]["edit_results"]
    assert [(r["id"], r["found"], r["of"]) for r in results] == [("E1", 1, 1), ("E2", 1, 1)]
    # Reading again keeps the edits.
    again = client.post(f"{base}/read").json()
    assert [e["id"] for e in again["entry"]["edits"]] == ["E1", "E2"]

    # Applied again: the renamed room keeps its finish; the D2P type is added like D2.
    redo = client.post(f"{base}/apply", json={"level": "GF", "replace": True}).json()["model"]
    wash = next(r for r in redo["rooms"] if r["name"] == "WASH")
    assert wash["finishes"] == {"flooring": "anti-skid"}
    assert "D2P" in {t["tag"] for t in redo["opening_types"]}
    assert redo["external_faces"][0]["length_mm"] == 41420  # 2 x (11 790 + 8 920)

    removed = client.delete(f"{base}/edits/E1").json()
    assert [e["id"] for e in removed["entry"]["edits"]] == ["E2"]
    assert "TOILET" in {s["name"] for s in removed["extraction"]["geometry"]["spaces"]}
    assert client.delete(f"{base}/edits/E1").status_code == 404
    third = client.post(f"{base}/edits", json={"action": "remove_opening", "at": [[1, 1]]})
    assert [e["id"] for e in third.json()["entry"]["edits"]] == ["E2", "E3"]  # never reused

    for bad in (
        {"action": "name_space", "at": [[1, 2]], "name": " "},
        {"action": "tag_opening", "at": [[1, 2]], "tag": "<b>"},
        {"action": "add_wall", "a": [1, 2], "b": [3, 4], "thickness_mm": 5},
        {"action": "explode", "at": [[1, 2]]},
        {"action": "name_space", "at": [], "name": "X"},
        {"action": "name_space", "at": [[1, 2]], "name": "X", "colour": "red"},
    ):
        assert client.post(f"{base}/edits", json=bad).status_code == 422, bad
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert {"drawing edited", "drawing edit removed"} <= set(actions)


def test_edits_stay_with_their_page(client, tmp_path):
    pid = _create(client)
    response = client.post(
        f"/api/projects/{pid}/drawings",
        files={"file": ("set.pdf", io.BytesIO(_floor(tmp_path, pages=2)), "application/pdf")},
        data={"pages": "all"},
    )
    base = f"/api/projects/{pid}/drawings/{response.json()['added'][0]['id']}"
    edit = {"action": "remove_opening", "at": [[400, 360]]}
    assert client.post(f"{base}/edits", json=edit).status_code == 200
    moved = client.post(f"{base}/read", json={"page": 2}).json()
    assert (moved["entry"]["page"], moved["entry"]["edits"]) == (1, [])
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert "drawing edits removed" in actions


def test_one_plan_cropped_out_of_a_sheet_of_two(client, tmp_path):
    from tests.drawing_builder import PLAN_STEP, build_floor_plan

    pid = _create(client)
    sheet = build_floor_plan(tmp_path / "sheet.pdf", plans=2).read_bytes()
    first = _upload(client, pid, sheet, name="sheet.pdf").json()
    did = first["entry"]["id"]
    assert first["entry"]["spaces"] == 14  # both plans, read as one
    url = f"/api/projects/{pid}/drawings/{did}/read"
    # Boundary lines drawn on the whole sheet are dropped when a region is set.
    assert client.post(url, json={"boundaries": [[400, 360, 400, 420]]}).status_code == 200

    upper = [40, 160, 520, 560]  # around the first plan, its dimensions and its title
    read = client.post(url, json={"region": upper}).json()
    assert read["entry"]["region"] == upper
    assert read["entry"]["boundaries"] == []
    assert (read["entry"]["spaces"], read["entry"]["schedule_rows"]) == (7, 6)
    assert read["entry"]["suggested_level"] == "GF"
    assert read["extraction"]["region"] == upper
    assert client.post(url).json()["entry"]["region"] == upper  # kept

    # The second plan of the sheet: a copy of the drawing, cropped to it.
    copy = client.post(f"/api/projects/{pid}/drawings/{did}/copy").json()
    other = copy["entry"]["id"]
    assert other != did and copy["entry"].get("region") is None
    assert copy["entry"]["spaces"] == 14
    lower = [40, 160 + PLAN_STEP, 520, 560 + PLAN_STEP]
    second = client.post(
        f"/api/projects/{pid}/drawings/{other}/read", json={"region": lower}
    ).json()
    assert (second["entry"]["spaces"], second["entry"]["schedule_rows"]) == (7, 6)
    assert (second["entry"]["title"], second["entry"]["suggested_level"]) == (
        "FIRST FLOOR PLAN",
        "FF",
    )
    # Deleting the first drawing leaves the copy its file.
    assert client.delete(f"/api/projects/{pid}/drawings/{did}").status_code == 204
    assert client.post(f"/api/projects/{pid}/drawings/{other}/read").status_code == 200

    whole = client.post(f"/api/projects/{pid}/drawings/{other}/read", json={"region": []})
    assert whole.json()["entry"]["region"] is None
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    for done in ("plan region set", "boundary lines removed", "drawing copied"):
        assert done in actions
    assert "plan region removed (whole page read)" in actions

    for bad in ([1, 2, 3], [10, 10, 15, 15], [5000, 5000, 6000, 6000]):
        assert client.post(url.replace(did, other), json={"region": bad}).status_code == 400
    assert client.post(url.replace(did, other), json={"region": [1, 2, 3, 4, 5]}).status_code == 422


def _complete_floor(model):
    model["levels"] = [
        {"id": "GF", "name": "Ground", "plaster_height_mm": 3000, "brick_height_mm": 2800}
    ]
    for room in model["rooms"]:
        room["finishes"] = {"flooring": "vitrified"}
    model["boq_items"] = [
        {
            "code": "1",
            "description": "Vitrified tile flooring",
            "unit": "Sqm",
            "calculator": "flooring",
            "finish": "vitrified",
        }
    ]
    return model


def test_evidence_review_history_and_audit(client, tmp_path):
    pid = _create(client)
    did = _upload(client, pid, _floor(tmp_path)).json()["entry"]["id"]
    model = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"}).json()[
        "model"
    ]
    evidence = client.get(f"/api/projects/{pid}/evidence").json()
    assert evidence["GF-STORE-5700x3000"]["drawing"] == did
    assert len(evidence["GF-W1"]["boxes"]) == 1

    assert (
        client.put(f"/api/projects/{pid}/model", json=_complete_floor(model)).json()["problems"]
        == []
    )
    result = client.post(f"/api/projects/{pid}/takeoff").json()
    assert D(result["items"][0]["total"]) == D("90.698")  # see test_draft
    store_line = next(
        ln for ln in result["items"][0]["lines"] if ln["sources"] == ["GF-STORE-5700x3000"]
    )
    assert store_line["status"] == "CALCULATED"

    verified = client.post(
        f"/api/projects/{pid}/review", json={"fingerprints": [store_line["fingerprint"]]}
    ).json()
    assert verified == {"changed": 1, "verified": 1}
    again = client.post(f"/api/projects/{pid}/takeoff").json()
    statuses = {ln["fingerprint"]: ln["status"] for ln in again["items"][0]["lines"]}
    assert statuses[store_line["fingerprint"]] == "VERIFIED"
    assert again["verifications_lapsed"] == 0

    # Changing the store's size changes its line: the verification no longer applies.
    store_room = next(r for r in model["rooms"] if r["id"] == "GF-STORE-5700x3000")
    store_room["length_mm"] = 5800
    client.put(f"/api/projects/{pid}/model", json=model)
    lapsed = client.post(f"/api/projects/{pid}/takeoff").json()
    assert lapsed["verifications_lapsed"] == 1
    assert "VERIFIED" not in {ln["status"] for ln in lapsed["items"][0]["lines"]}

    history = client.get(f"/api/projects/{pid}/history").json()
    reasons = [h["reason"] for h in history]
    assert any(r.startswith("drawing applied to gf") for r in reasons)
    before_apply = history[-1]["id"]  # the oldest: the empty starter model
    restored = client.post(f"/api/projects/{pid}/history/{before_apply}/restore").json()
    assert restored["model"]["rooms"] == []
    assert client.get(f"/api/projects/{pid}/history/../meta").status_code == 404

    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert actions[-1] == "project created"
    assert {"drawing uploaded", "lines verified", "edit"} <= set(actions)
    assert any(a.startswith("restored version") for a in actions)


def test_preflight(client, tmp_path):
    pid = _create(client)
    blocked = client.get(f"/api/projects/{pid}/preflight").json()
    assert not blocked["ready"]
    assert any("boq_items" in b for b in blocked["blocking"])
    did = _upload(client, pid, _floor(tmp_path)).json()["entry"]["id"]
    model = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"}).json()[
        "model"
    ]
    client.put(f"/api/projects/{pid}/model", json=_complete_floor(model))
    ready = client.get(f"/api/projects/{pid}/preflight").json()
    assert ready["ready"]
    assert any("not verified" in w for w in ready["warnings"])
    assert any("DRAFT_UNCONFIRMED" in w for w in ready["warnings"])


def test_marked_up_drawing_and_trace_sheet(client, tmp_path):
    import io

    import openpyxl
    import pymupdf

    pid = _create(client)
    assert client.get(f"/api/projects/{pid}/markup.pdf").status_code == 422  # no model yet
    plan = _floor(tmp_path)
    did = _upload(client, pid, plan).json()["entry"]["id"]
    model = client.post(f"/api/projects/{pid}/drawings/{did}/apply", json={"level": "GF"}).json()[
        "model"
    ]
    client.put(f"/api/projects/{pid}/model", json=_complete_floor(model))
    lines = client.post(f"/api/projects/{pid}/takeoff").json()["items"][0]["lines"]
    store_refs = [ln["id"] for ln in lines if "GF-STORE-5700x3000" in ln["sources"]]
    assert store_refs

    response = client.get(f"/api/projects/{pid}/markup.pdf")
    assert response.status_code == 200
    doc = pymupdf.open(stream=response.content, filetype="pdf")
    assert doc.page_count == 1  # the one page the model was read from
    assert "BuildMetric markup" in {layer["name"] for layer in doc.get_ocgs().values()}
    text = doc[0].get_text()
    assert f"GF-STORE-5700x3000: {store_refs[0]}" in text
    assert "GF-W1: no line" in text  # no brickwork item measures the walls
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert "marked-up drawing exported" in actions

    workbook = openpyxl.load_workbook(
        io.BytesIO(client.get(f"/api/projects/{pid}/export.xlsx").content)
    )
    rows = [[c for c in r] for r in workbook["Trace"].iter_rows(values_only=True)]
    header = next(r for r in rows if r and r[0] == "Ref")
    store_row = next(r for r in rows if r and r[0] == store_refs[0])
    traced = dict(zip(header, store_row, strict=False))
    assert traced["Measured from"] == "GF-STORE-5700x3000"
    assert traced["How obtained"] == "CAD_GEOMETRY"  # a closed space with its label
    assert traced["Where read"] == "plan.pdf p.1"  # the uploaded file name


def test_boq_import_preview(client):
    pid = _create(client)
    csv_text = "Item No.,Description of item,Unit,Qty\n5.1,Vitrified tile flooring,sq.m,120\n"
    response = client.post(
        f"/api/projects/{pid}/boq/import", files={"file": ("boq.csv", csv_text.encode())}
    )
    assert response.status_code == 200
    assert response.json()["rows"][0] == {
        "code": "5.1",
        "description": "Vitrified tile flooring",
        "unit": "Sqm",
        "unit_text": "sq.m",
        "row": 2,
        "sheet": None,
        "clash": False,
        # The figures are read as written (an estimate's agreement uses them); a project's
        # BOQ items take only the number, description and unit.
        "qty": "120",
        "rate": None,
        "amount": None,
        "qty_text": None,
        "rate_text": None,
        "amount_text": None,
        "heading": None,
        "own": None,  # not a part of an item above it
        "part_of": None,
    }
    assert response.json()["sheets"] == []  # a CSV has no sheets
    model = client.get(f"/api/projects/{pid}").json()["model"]
    assert model["boq_items"] == []  # nothing is added until the user chooses
    bad = client.post(f"/api/projects/{pid}/boq/import", files={"file": ("boq.txt", b"x")})
    assert bad.status_code == 400


def test_boq_import_reads_the_sheets_chosen(client):
    import io

    import openpyxl

    workbook = openpyxl.Workbook()
    workbook.active.title = "BOQ"
    workbook.active.append(["Item No.", "Description", "Unit"])
    workbook.active.append(["1", "Tile flooring", "Sqm"])
    measure = workbook.create_sheet("Measurement")
    measure.append(["Item No.", "Description", "Unit"])
    measure.append([None, "Ground floor rooms", "Sqm"])
    data = io.BytesIO()
    workbook.save(data)
    pid = _create(client)
    url = f"/api/projects/{pid}/boq/import"
    upload = ("boq.xlsx", data.getvalue())
    every = client.post(url, files={"file": upload}).json()
    assert (every["available"], every["left_out"], len(every["rows"])) == (
        ["BOQ", "Measurement"],
        [],
        2,
    )
    chosen = client.post(url, files={"file": upload}, data={"sheets": ["BOQ"]}).json()
    assert (chosen["left_out"], [r["code"] for r in chosen["rows"]]) == (["Measurement"], ["1"])


# -- settings and the AI helper (a fake model: no network) --------------------------------------


class FakeModel:
    name = "fake-model"

    def __init__(self):
        self.prompts = []

    def ask(self, question, *, stop=None, log=None):
        (prompt,) = question.parts  # text alone, no picture
        self.prompts.append((question.task, prompt))
        return Reply(self._answer(question.task))

    def _answer(self, task):
        if task == "boq_mapping":
            return {
                "items": [
                    {
                        "code": "1",
                        "calculator": "flooring",
                        "finish": "Vitrified",
                        "confidence": 0.9,
                        "reason": "says vitrified tile flooring",
                    },
                    {
                        "code": "2",
                        "calculator": "brickwork",
                        "material": "brick",
                        "thickness_mm": [230, 5],
                        "confidence": 0.8,
                        "reason": "brick work",
                    },
                    {"code": "99", "calculator": "flooring", "confidence": 1, "reason": "?"},
                ]
            }
        if task == "room_finishes":
            return {
                "rooms": [
                    {"name": "STORE", "flooring": "vitrified", "confidence": 0.7, "reason": "store"}
                ]
            }
        if task == "layer_roles":
            return {
                "layers": [
                    {"name": "A-WALL", "role": "wall"},
                    {"name": "NOT-THERE", "role": "wall"},
                ]
            }
        return {"ok": True}


def test_ai_suggestions_are_checked_and_logged(client, tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    pid = _create(client)
    assert client.post(f"/api/projects/{pid}/ai/boq").status_code == 403  # not allowed yet
    client.put(f"/api/projects/{pid}/ai/consent", json={"allowed": True})
    assert client.post(f"/api/projects/{pid}/ai/boq").status_code == 400  # no key yet
    fake = FakeModel()
    client.app.state.ai_model = fake

    items = [
        {"code": "1", "unit": "Sqm", "description": "Vitrified tile flooring"},
        {"code": "2", "unit": "Cum", "description": "Brick work 230 mm"},
    ]
    found = client.post(f"/api/projects/{pid}/ai/boq", json={"items": items}).json()
    by_code = {s["code"]: s for s in found["suggestions"]}
    assert set(by_code) == {"1", "2"}  # an invented item code is dropped
    assert by_code["1"]["finish"] == "vitrified"
    assert by_code["1"]["provenance"] == "AI_INFERRED"
    assert by_code["2"]["thickness_mm"] == [230]  # 5 mm is not a wall
    assert client.get(f"/api/projects/{pid}").json()["model"]["boq_items"] == []  # not applied

    did = _upload(client, pid, _floor(tmp_path)).json()["entry"]["id"]
    layers = client.post(f"/api/projects/{pid}/drawings/{did}/ai/layers").json()
    assert [s["layer"] for s in layers["suggestions"]] == ["A-WALL"]
    sent = fake.prompts[-1][1]
    assert "A-WALL" in sent and "SYN/A/101" not in sent  # layer names only, no drawing text

    audit = client.get(f"/api/projects/{pid}/audit").json()
    assert any(a["action"] == "AI suggestions asked" for a in audit)


def test_settings_keep_the_key_private(client, tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert client.get("/api/settings").json()["ai"]["has_key"] is False
    key = "AQ.synthetic-test-key-0123456789"
    saved = client.put("/api/settings", json={"api_key": key, "model": "gemini-flash-latest"})
    assert saved.status_code == 200
    shown = client.get("/api/settings").json()["ai"]
    assert shown["has_key"] and key not in str(shown)
    assert key in (tmp_path / "data" / "settings.json").read_text()
    assert client.put("/api/settings", json={"api_key": "short"}).status_code == 400
    assert client.put("/api/settings", json={"model": "../x"}).status_code == 400
    client.put("/api/settings", json={"clear_key": True})
    assert client.get("/api/settings").json()["ai"]["has_key"] is False
