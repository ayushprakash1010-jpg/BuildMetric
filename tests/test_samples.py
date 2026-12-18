"""The built-in samples (M12b): synthetic demonstration data packaged in ``buildmetric.samples``
(so they work from a wheel or a container, without the repository's ``examples/``), made into a
fresh project or estimate by one click. Measured as any project; nothing verified, no rule set
confirmed, nothing sent anywhere."""

import io
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from buildmetric.app.api import create_app
from buildmetric.drawing import extract_drawing
from buildmetric.inputs import validate_model_data
from buildmetric.samples import FILES, sample_bytes, sample_data
from buildmetric.samples.plan import DRAWING_NO, TITLE, sample_plan_pdf

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "data"))


@pytest.mark.parametrize("name", [f for f in FILES if f != "sample_project.yaml"])
def test_the_packaged_examples_are_the_repositorys(name):
    """Copies of examples/ (the package cannot reach the repository's folder): kept the same."""
    packaged = sample_bytes(name).replace(b"\r\n", b"\n")
    assert packaged == (EXAMPLES / name).read_bytes().replace(b"\r\n", b"\n")
    assert sample_bytes(name).startswith(b"# SYNTHETIC")


def test_only_the_packaged_samples_are_read():
    with pytest.raises(ValueError, match="not a sample"):
        sample_bytes("../pyproject.toml")
    assert sample_data("sample_project.yaml")["level"]["id"] == "GF"


def test_the_sample_plan_is_the_same_every_time_and_reads_as_drawn(tmp_path):
    pdf = sample_plan_pdf()
    assert pdf == sample_plan_pdf()  # no date or id in it: the same bytes on every build
    path = tmp_path / "plan.pdf"
    path.write_bytes(pdf)
    extraction = extract_drawing(path)
    assert extraction.kind == "architectural"
    assert extraction.scale.ratio == 100.0
    assert extraction.title_block.title == TITLE
    assert extraction.title_block.drawing_no == DRAWING_NO
    names = sorted(r.name for r in extraction.rooms)
    assert names == ["BEDROOM", "BEDROOM", "BEDROOM", "CORRIDOR", "OFFICE", "STORE", "TOILET"]
    assert extraction.geometry is not None and len(extraction.geometry.walls) == 10


def test_the_sample_project_is_made_as_a_person_would_make_it(client):
    response = client.post("/api/samples/project")
    assert response.status_code == 201, response.text
    meta = response.json()
    assert meta["name"] == "Sample project (synthetic)"
    [drawing] = meta["drawings"]
    assert drawing["filename"] == "sample-ground-floor-plan.pdf"
    assert (drawing["kind"], drawing["rooms"], drawing["walls"]) == ("architectural", 7, 10)
    assert drawing["applied"]["level"] == "GF"
    pid = meta["id"]
    project = client.get(f"/api/projects/{pid}").json()
    assert project["problems"] == []
    assert project["model"]["ruleset"] == "india_pwd_default"
    actions = [a["action"] for a in client.get(f"/api/projects/{pid}/audit").json()]
    assert actions == [
        "sample completed: heights, finishes and BOQ items",
        "drawing applied to GF: sample-ground-floor-plan.pdf",
        "drawing uploaded",
        "project created",
    ]
    # Each click makes a fresh project.
    assert client.post("/api/samples/project").json()["id"] != pid


def test_the_sample_project_measures_at_once(client):
    pid = client.post("/api/samples/project").json()["id"]
    takeoff = client.post(f"/api/projects/{pid}/takeoff")
    assert takeoff.status_code == 200, takeoff.text
    result = takeoff.json()
    totals = {i["code"]: D(i["total"]) for i in result["items"]}
    # Ceramic flooring, the toilet: 3.000 x 1.800 = 5.400 Sqm.
    assert totals["4"] == D("5.400")
    # Ceiling plaster of every room: 2 x 3.6 x 3.2 + 3.6 x 3.0 + 11.33 x 1.8 + 3.9 x 3.2
    # + 5.7 x 3.0 + 3.0 x 1.8 = 23.040 + 10.800 + 20.394 + 12.480 + 17.100 + 5.400 = 89.214.
    assert totals["8"] == D("89.214")
    # Door frames: D1 1000 x 2100, 3 x (2 x 2.1 + 1.0) = 15.600; D2 900 x 2100,
    # 3 x (2 x 2.1 + 0.9) = 15.300; D3 750 x 2100, 1 x (2 x 2.1 + 0.75) = 4.950; 35.850 Rmt.
    assert totals["12"] == D("35.850")
    # External plaster: the outside faces 41.42 x 3.45 = 142.899, less the openings the rule set
    # deducts (5.625 + 0.900 + 1.050): 135.324 Sqm.
    assert totals["13"] == D("135.324")
    lines = [ln for i in result["items"] for ln in i["lines"]]
    statuses = {ln["status"] for ln in lines}
    assert "VERIFIED" not in statuses and "MISSING_INFO" not in statuses
    # The doors between two floor finishes: a real question for the reviewer, left open.
    review = [ln for ln in lines if ln["status"] == "NEEDS_REVIEW"]
    assert {ln["item_code"] for ln in review} == {"5", "6"}
    assert result["ruleset"]["status"] == "DRAFT_UNCONFIRMED"

    ready = client.get(f"/api/projects/{pid}/preflight").json()
    # Nothing must be fixed; to issue, a person verifies and the engineer confirms.
    assert (ready["ready"], ready["issue_ready"], ready["counts"]["block"]) == (True, False, 0)
    workbook = client.get(f"/api/projects/{pid}/export.xlsx")
    assert workbook.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(workbook.content))
    assert book["Summary"].oddHeader.center.text.startswith("DRAFT: 114 of 114 line(s)")


def test_the_sample_project_model_is_complete_without_the_app():
    """What the plan gives, completed by sample_project.yaml: every room named in the file."""
    data = sample_data("sample_project.yaml")
    assert set(data["rooms"]) == {"BEDROOM", "OFFICE", "CORRIDOR", "STORE", "TOILET"}
    model, problems = validate_model_data(sample_data("sample_hostel.yaml"))
    assert model is not None and problems == []


def test_the_sample_estimate_is_a_new_estimate_of_new_projects(client):
    response = client.post("/api/samples/estimate")
    assert response.status_code == 201, response.text
    body = response.json()
    projects = body["projects"]
    assert len(projects) == 3
    blocks = body["estimate"]["blocks"]
    assert [b["id"] for b in blocks] == ["HOSTEL", "ANNEXE", "FRAME"]
    assert [b["project"] for b in blocks] == projects
    assert all("model" not in b for b in blocks)  # never a path on this machine
    assert all(state["problems"] == [] for state in body["blocks"])
    eid = body["meta"]["id"]
    takeoff = client.post(f"/api/estimates/{eid}/takeoff")
    assert takeoff.status_code == 200, takeoff.text
    assert takeoff.json()["amounts"]["agreement"] is not None
    names = {p["id"]: p["name"] for p in client.get("/api/projects").json()}
    assert names[projects[0]] == "Sample estimate - Hostel block (synthetic)"
    workbook = client.get(f"/api/estimates/{eid}/export.xlsx")
    assert workbook.status_code == 200
    # A second click: another estimate, other projects.
    again = client.post("/api/samples/estimate").json()
    assert again["meta"]["id"] != eid and not set(again["projects"]) & set(projects)
