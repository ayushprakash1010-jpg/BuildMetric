"""The web app in a real browser, on synthetic data: upload a drawing, calibrate its scale from
a measured line, close a space with a boundary line drawn on the plan, apply it, confirm the rule
set, import a BOQ, add extra lines, set up a door
item by kind and frame width, run the takeoff, verify lines, export the workbook and the
marked-up drawing, set wall heights in bulk, restore an earlier version and read a BOQ workbook
sheet by sheet. Any script error in the page fails the test.

Playwright is a dev dependency, so `uv run pytest` runs this test. It is skipped only when no
browser can be launched: Microsoft Edge or Chrome is used if Playwright's own Chromium is not
installed (`uv run playwright install chromium`).
"""

from __future__ import annotations

import io
import json
import re
import socket
import threading
import time
import urllib.request
from pathlib import Path

import openpyxl
import pytest

from buildmetric.app import create_app
from tests.drawing_builder import (
    MM_PER_PT,
    build_floor_plan,
    build_foundation_plan,
    build_framing_plan,
)

sync_api = pytest.importorskip("playwright.sync_api")


class _NoNetworkModel:
    """The AI helper is not used in this journey; nothing may be sent anywhere."""

    def generate_json(self, prompt, schema, *, task):
        raise AssertionError(f"unexpected AI request: {task}")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    import uvicorn

    app = create_app(tmp_path_factory.mktemp("data"))
    app.state.ai_model = _NoNetworkModel()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not srv.started:
        if time.monotonic() > deadline:
            pytest.fail("the app did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        for options in ({}, {"channel": "msedge"}, {"channel": "chrome"}):
            try:
                found = p.chromium.launch(**options)
                break
            except sync_api.Error:
                continue
        else:
            pytest.skip("no browser for Playwright: run `playwright install chromium`")
        yield found
        found.close()


def _api(base: str, path: str, method: str = "GET"):
    request = urllib.request.Request(base + path, method=method)
    with urllib.request.urlopen(request) as response:
        return json.load(response)


def test_journey(server, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))

    def dialog(d):
        if d.type == "alert":
            errors.append(f"alert: {d.message}")
        d.accept()

    page.on("dialog", dialog)

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def saved():
        page.wait_for_function("document.getElementById('save-state').textContent === 'Saved'")

    # -- project and drawing ---------------------------------------------------------------
    page.goto(server + "/")
    page.locator("input[placeholder^='e.g.']").fill("E2E synthetic block")
    page.get_by_role("button", name="Create").click()
    page.get_by_text("Upload a vector PDF").wait_for()
    plan = build_floor_plan(tmp_path / "floor.pdf")
    page.locator("input[type=file]").first.set_input_files(str(plan))
    page.get_by_role("button", name="Upload and read").click()
    page.get_by_text("Use in the model").wait_for(timeout=60000)
    panel("Scale").get_by_text("read from the dimension text").wait_for()

    # -- scale from a measured line, then back to the dimension text ------------------------
    page.locator(".toolbar label", has_text="measure").locator("input").check()
    box = page.locator(".viewer svg").bounding_box()
    page.mouse.click(box["x"] + box["width"] * 0.3, box["y"] + box["height"] * 0.5)
    page.mouse.click(box["x"] + box["width"] * 0.7, box["y"] + box["height"] * 0.5)
    measured = re.search(r"Distance ≈ (\d+) mm", page.locator(".readout").inner_text()).group(1)
    panel("Scale").locator("input").nth(1).fill(measured)
    panel("Scale").get_by_role("button", name="Set from the measured line").click()
    note = panel("Scale").get_by_text(f"set by hand (two points {measured} mm apart)")
    note.wait_for(timeout=60000)
    # The line was measured at 1:100, so the scale set from it is 1:100 (to the mm rounding).
    assert "1:100" in panel("Scale").locator("p").first.inner_text()
    panel("Scale").get_by_role("button", name="Back to the dimension text").click()
    panel("Scale").get_by_text("read from the dimension text").wait_for(timeout=60000)

    # -- a boundary line across the corridor: two spaces, open there; then removed ----------
    tool = page.locator(".toolbar label").filter(has_text=re.compile(r"^\s*boundary$"))
    tool.locator("input").check()
    view = page.locator(".viewer svg").bounding_box()
    fit = min(view["width"] / 1190, view["height"] / 842)  # the 1190 x 842 pt page, "meet"

    def click(x_mm, y_mm):  # build_floor_plan's origin is at (150, 260) pt; it is at 1:100
        page.mouse.click(
            view["x"] + (view["width"] - 1190 * fit) / 2 + (150 + x_mm / MM_PER_PT) * fit,
            view["y"] + (view["height"] - 842 * fit) / 2 + (260 + y_mm / MM_PER_PT) * fit,
        )

    click(10500, 3800)  # 140 mm short of each corridor wall: taken to the walls
    click(10500, 5300)
    panel("Boundary lines").get_by_text("Changed: read again").wait_for()
    panel("Boundary lines").get_by_role("button", name="Read again with these boundaries").click()
    page.get_by_role("heading", name="Rooms found (8)").wait_for(timeout=60000)
    # The corridor (1800 wide) in two pieces, each open on one 1800 stretch.
    assert panel("Rooms found (8)").inner_text().count("Open on 1 stretch(es) (1800 mm)") == 2
    panel("Boundary lines").get_by_role("button", name="Remove").click()
    panel("Boundary lines").get_by_role("button", name="Read again with these boundaries").click()
    page.get_by_role("heading", name="Rooms found (7)").wait_for(timeout=60000)

    # -- select on the drawing and fix the reading: name a room, tag one door of three -------
    click(1130, 7190)  # inside the TOILET
    chosen = panel("Selected")
    chosen.get_by_text("TOILET").first.wait_for()
    chosen.locator("input[placeholder='e.g. ELECTRICAL']").fill("WASH")
    chosen.get_by_role("button", name="Name", exact=True).click()
    page.get_by_role("heading", name="Edits on the drawing (1)").wait_for(timeout=60000)
    assert "WASH" in panel("Rooms found (7)").inner_text()
    click(1450, 3545)  # the first of the three D2 doors
    chosen = panel("Selected")
    chosen.get_by_text(re.compile(r"Opening O\d+ · D2 · 900 wide")).wait_for()
    chosen.locator("input[placeholder='e.g. D4P']").fill("D2P")
    chosen.get_by_role("button", name="Set the tag").click()  # takes the size of D2
    edits = panel("Edits on the drawing (2)")
    edits.wait_for(timeout=60000)
    assert edits.inner_text().count("1 of 1") == 2
    assert "1 opening(s) tagged D2P (size as D2)" in edits.inner_text()

    # -- crop the plan out of the sheet; the schedule beside it is still read ---------------
    page.locator(".toolbar label").filter(has_text=re.compile(r"^\s*crop$")).locator(
        "input"
    ).check()
    click(-3500, -3500)  # outside the grid bubbles, dimensions and the plan...
    click(12800, 10000)  # ...to the opposite corner
    region = panel("Plan region")
    region.get_by_text("New region drawn").wait_for()
    region.get_by_role("button", name="Read this region").click()
    region.get_by_text("Reading a region of the page").wait_for(timeout=60000)
    page.get_by_role("heading", name="Rooms found (7)").wait_for()
    page.get_by_role("heading", name="Schedule (6)").wait_for()
    assert page.locator("table tr", has_text="floor.pdf").first.inner_text().count("region") == 1

    # -- a copy for another plan on the sheet, then deleted ----------------------------------
    region.get_by_role("button", name="Copy this drawing for another plan").click()
    page.get_by_text("Reading the whole page.").wait_for(timeout=60000)
    rows = page.locator("table tr", has_text="floor.pdf")
    assert rows.count() == 2
    page.locator("tr.sub").get_by_role("button", name="Delete").click()  # confirm accepted
    page.wait_for_function("document.querySelectorAll('tr.sub').length === 0")
    page.locator("table tr", has_text="floor.pdf").first.locator("a").click()
    region.get_by_text("Reading a region of the page").wait_for(timeout=60000)

    page.get_by_role("button", name="Apply to model").click()
    page.get_by_text("room group(s) from").wait_for(timeout=30000)

    # -- levels and the rule set ------------------------------------------------------------
    page.locator("#tabs a[data-tab=project]").click()
    gf = panel("Levels").locator("tbody tr").first
    for column, value in ((1, "Ground floor"), (2, "3000"), (3, "2800")):
        gf.locator("td").nth(column).locator("input").fill(value)
        gf.locator("td").nth(column).locator("input").press("Tab")
    rules = panel("Measurement rules")
    rules.get_by_text("DRAFT_UNCONFIRMED").first.wait_for()
    rules.locator("input[placeholder='Name, designation']").fill("A. Engineer, EE")
    rules.locator("input[type=checkbox]").check()
    rules.get_by_role("button", name="Confirm rule set").click()
    rules.get_by_text("CONFIRMED by A. Engineer, EE").wait_for()

    # -- BOQ: import, calculators, an extra line for a manual item --------------------------
    boq = tmp_path / "boq.csv"
    boq.write_text(
        "Item No.,Description,Unit\n1,Vitrified flooring,sqm\n2,Pipe sleeves,nos\n"
        "3,Flush door shutters,sqm\n"
    )
    page.locator("#tabs a[data-tab=boq]").click()
    panel("Import items from the BOQ file").locator("input[type=file]").set_input_files(str(boq))
    page.get_by_text("3 item(s) found").wait_for()
    page.get_by_role("button", name="Add ticked items").click()
    rows = panel("BOQ items").locator("table.edit tbody tr")
    rows.nth(1).locator("td").nth(3).locator("select").wait_for()
    rows.nth(0).locator("td").nth(3).locator("select").select_option("flooring")
    rows.nth(0).locator("td").nth(4).locator("input").fill("vitrified")
    rows.nth(0).locator("td").nth(4).locator("input").press("Tab")
    rows.nth(1).locator("td").nth(3).locator("select").select_option("manual")
    # Door shutters: every door, measured inside a 50 mm frame (columns Kinds and Frame).
    rows.nth(2).locator("td").nth(3).locator("select").select_option("openings")
    for column, value in ((8, "Door"), (9, "50")):
        rows.nth(2).locator("td").nth(column).locator("input").fill(value)
        rows.nth(2).locator("td").nth(column).locator("input").press("Tab")
    lines = panel("Extra measurement lines")
    lines.locator("select").first.select_option(index=1)
    lines.get_by_role("button", name="Add line").click()
    line = lines.locator("table.edit tbody tr").first
    line.locator("td").nth(1).locator("input").fill("Sleeves through the slab")
    line.locator("td").nth(1).locator("input").press("Tab")
    line.locator("td").nth(2).locator("input").fill("4")
    line.locator("td").nth(2).locator("input").press("Tab")
    saved()

    # -- rooms: a finish for every room, and an extra flooring line --------------------------
    page.locator("#tabs a[data-tab=rooms]").click()
    bulk = panel("Set a finish for every room of one name")
    options = bulk.locator("select").first.locator("option")
    options.first.wait_for(state="attached")
    names = [o.get_attribute("value") for o in options.all()]
    assert names
    for name in names:
        bulk.locator("select").first.select_option(name)
        bulk.locator("select").nth(1).select_option("flooring")
        bulk.locator("input").fill("vitrified")
        bulk.get_by_role("button", name="Apply").click()
    extra = panel("Extra lines for a room")
    extra.locator("select").nth(1).select_option("flooring")
    extra.get_by_role("button", name="Add line").click()
    row = extra.locator("table.edit tbody tr").first
    for column, value in ((0, "Ledge"), (2, "1000"), (3, "300")):
        row.locator("td").nth(column).locator("input").fill(value)
        row.locator("td").nth(column).locator("input").press("Tab")
    saved()

    pid = page.evaluate("state.pid")
    model = _api(server, f"/api/projects/{pid}")["model"]
    sleeves = next(i for i in model["boq_items"] if i["code"] == "2")
    assert sleeves["extra_lines"] == [
        {"level": "GF", "description": "Sleeves through the slab", "nos": 4}
    ]
    shutters = next(i for i in model["boq_items"] if i["code"] == "3")
    assert (shutters["calculator"], shutters["kinds"], shutters["frame_mm"]) == (
        "openings",
        ["door"],
        50,
    )
    # The edits made on the drawing reached the model; the outside faces were read with it.
    assert "D2P" in {t["tag"] for t in model["opening_types"]}
    assert "WASH" in {r["name"] for r in model["rooms"]}
    assert [f["length_mm"] for f in model["external_faces"]] == [41420]  # 2 x (11790 + 8920)
    ledge = [r for r in model["rooms"] if r.get("extra_lines")]
    assert [r["extra_lines"] for r in ledge] == [
        {"flooring": [{"description": "Ledge", "nos": 1, "length_mm": 1000, "breadth_mm": 300}]}
    ]

    # -- takeoff --------------------------------------------------------------------------------
    page.locator("#tabs a[data-tab=takeoff]").click()
    page.get_by_text("Abstract").first.wait_for(timeout=60000)
    result = _api(server, f"/api/projects/{pid}/takeoff", "POST")
    assert result["ruleset"]["status"] == "CONFIRMED"
    totals = {i["code"]: i for i in result["items"]}
    assert totals["2"]["total"] == "4.000"  # 4 nos
    # The plan's doors inside 50 mm frames, (W - 2 x 50) x (H - 50):
    # D1 3 x 0.900 x 2.050 = 5.535; D2 2 x 0.800 x 2.050 = 3.280; D2P (one D2 tagged on the
    # drawing, its size) 1 x 0.800 x 2.050 = 1.640; D3 1 x 0.650 x 2.050 = 1.3325 -> 1.333;
    # 5.535 + 3.280 + 1.640 + 1.333 = 11.788
    doors = [(ln["description"], ln["quantity"]) for ln in totals["3"]["lines"]]
    assert doors == [
        ("D1 (1000 X 2100)", "5.535"),
        ("D2 (900 X 2100)", "3.280"),
        ("D2P (900 X 2100)", "1.640"),
        ("D3 (750 X 2100)", "1.333"),
    ]
    assert totals["3"]["total"] == "11.788"
    ledge_lines = [ln for ln in totals["1"]["lines"] if ln["description"] == "Ledge"]
    assert [ln["quantity"] for ln in ledge_lines] == ["0.300"]  # 1 x 1.000 x 0.300

    # -- verify every calculated line of the flooring item ---------------------------------------
    flooring = page.locator("tr.clickable", has_text="Vitrified flooring")
    flooring.click()
    page.get_by_role("button", name="Verify all CALCULATED lines").first.click()
    flooring.get_by_text(re.compile(r"[1-9]\d*/\d+ verified")).wait_for(timeout=30000)
    lines = {i["code"]: i for i in _api(server, f"/api/projects/{pid}/takeoff", "POST")["items"]}[
        "1"
    ]["lines"]
    assert {ln["status"] for ln in lines if ln["quantity"] is not None} == {"VERIFIED"}

    # -- export: the preflight, then the workbook; the marked-up drawing ---------------------------
    page.get_by_role("button", name="Export Excel…").click()
    with page.expect_download() as download:
        page.get_by_role("button", name=re.compile(r"^Download")).click()
    workbook = openpyxl.load_workbook(io.BytesIO(Path(download.value.path()).read_bytes()))
    assert "Trace" in workbook.sheetnames
    summary = [c for row in workbook["Summary"].iter_rows(values_only=True) for c in row if c]
    assert any("CONFIRMED by A. Engineer, EE" in str(c) for c in summary)
    with page.expect_download() as download:
        page.get_by_role("button", name="Marked-up drawing (PDF)").click()
    assert Path(download.value.path()).read_bytes().startswith(b"%PDF")

    # -- from a takeoff line to the drawing, and from the drawing to the model row ---------------
    page.locator("a", has_text=re.compile(r"^WASH")).first.click()
    chosen = panel("Selected")
    chosen.get_by_text(re.compile(r"Space S\d+ · WASH")).wait_for(timeout=30000)
    chosen.get_by_text(re.compile(r"Measured in \d+ line\(s\)")).wait_for()
    chosen.locator("a", has_text="GF-WASH-3000x1800").click()
    page.locator("tr.focus").first.wait_for()
    assert page.evaluate("state.tab") == "rooms"
    panel("Beams below the slab").wait_for()

    # -- walls: the 115 mm partitions get their own brick height -----------------------------------
    page.locator("#tabs a[data-tab=walls]").click()
    faces = panel("External faces")
    face = faces.locator("table.edit tbody tr").first
    assert face.locator("td").nth(1).locator("input").input_value() == "GF-X1"
    faces.locator("input[placeholder='finish key']").fill("ext-plaster")
    faces.get_by_role("button", name="Apply").click()
    saved()
    model = _api(server, f"/api/projects/{pid}")["model"]
    assert [f.get("finish") for f in model["external_faces"]] == ["ext-plaster"]
    bulk = panel("Set the height or material of many walls")
    bulk.locator("select").nth(1).select_option("115")
    bulk.locator("input[type=number]").fill("2100")
    bulk.get_by_role("button", name="Apply").click()
    saved()
    walls = _api(server, f"/api/projects/{pid}")["model"]["walls"]
    assert {w.get("height_mm") for w in walls if w["thickness_mm"] == 115} == {2100}
    assert {w.get("height_mm") for w in walls if w["thickness_mm"] != 115} == {None}

    # -- history: restore the latest kept version --------------------------------------------------
    page.locator("#tabs a[data-tab=history]").click()
    versions = _api(server, f"/api/projects/{pid}/history")
    page.get_by_role("button", name="Restore").first.click()  # the confirm dialog is accepted
    page.get_by_text(f"Earlier versions ({len(versions) + 1})").wait_for(timeout=30000)
    kept = _api(server, f"/api/projects/{pid}/history/{versions[0]['id']}")
    assert _api(server, f"/api/projects/{pid}")["model"] == kept

    # -- a BOQ workbook read sheet by sheet --------------------------------------------------------
    book = openpyxl.Workbook()
    book.active.title = "BOQ"
    book.active.append(["Item No.", "Description", "Unit"])
    book.active.append(["9", "Skirting with vitrified tiles", "Rmt"])
    measure = book.create_sheet("Measurement")
    measure.append(["Item No.", "Description", "Unit"])
    measure.append(["9.1", "Skirting in the corridor", "Rmt"])
    book.save(tmp_path / "estimate.xlsx")
    page.locator("#tabs a[data-tab=boq]").click()
    importer = panel("Import items from the BOQ file")
    importer.locator("input[type=file]").set_input_files(str(tmp_path / "estimate.xlsx"))
    importer.get_by_text("2 item(s) found").wait_for()
    importer.locator("label", has_text="Measurement").locator("input").uncheck()
    importer.get_by_text("Sheets left out by choice: Measurement.").wait_for()
    importer.get_by_text("1 item(s) found").wait_for()

    assert errors == []


def test_structural_journey(server, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    page.on("dialog", lambda d: d.accept())

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def saved():
        page.wait_for_function("document.getElementById('save-state').textContent === 'Saved'")

    page.goto(server + "/")
    page.locator("input[placeholder^='e.g.']").fill("E2E structural frame")
    page.get_by_role("button", name="Create").click()
    page.get_by_text("Upload a vector PDF").wait_for()

    plan = build_foundation_plan(tmp_path / "fdn.pdf")
    page.locator("input[type=file]").first.set_input_files(str(plan))
    page.get_by_role("button", name="Upload and read").click()
    page.get_by_text("This looks like a structural drawing").wait_for(timeout=60000)

    kind = panel("Kind of drawing")
    kind.locator("select").select_option("structural")
    kind.get_by_role("button", name="Read as this kind").click()
    page.get_by_role("heading", name="Footings found (6)").wait_for(timeout=60000)
    page.get_by_role("heading", name="Columns found (6)").wait_for()
    assert page.locator(".viewer svg .ov-footing").count() == 6
    assert page.locator(".viewer svg .ov-column").count() == 6

    # Click column CG1 directly on the SVG, change its mark via structural edit, then remove edit.
    view = page.locator(".viewer svg").bounding_box()
    fit = min(view["width"] / 1190, view["height"] / 842)

    def click_mm(x_mm: float, y_mm: float):
        page.mouse.click(
            view["x"] + (view["width"] - 1190 * fit) / 2 + (60 + x_mm / MM_PER_PT) * fit,
            view["y"] + (view["height"] - 842 * fit) / 2 + (120 + y_mm / MM_PER_PT) * fit,
        )

    click_mm(1500, 1500)
    chosen = panel("Selected")
    chosen.get_by_text(re.compile(r"Column CG\d+ · C1 · 300 × 450")).wait_for()
    chosen.locator("input[placeholder*='F1']").fill("C1X")
    chosen.get_by_role("button", name="Set the mark").click()
    page.get_by_role("heading", name="Edits on the drawing (1)").wait_for(timeout=60000)
    panel("Edits on the drawing (1)").get_by_role("button", name="Remove").click()
    page.get_by_role("heading", name="Edits on the drawing (0)").wait_for(timeout=60000)

    # Draw a tie beam between two columns using the structural draw beam tool.
    page.locator(".toolbar label", has_text=re.compile(r"^\s*draw beam$")).locator("input").check()
    click_mm(1500, 1500)
    click_mm(7500, 1500)
    beam_panel = panel("Add the beam drawn")
    beam_panel.locator("input[placeholder='e.g. FB1']").fill("TB1")
    beam_panel.locator("input[placeholder='optional']").fill("230")
    beam_panel.get_by_role("button", name="Add this beam").click()
    page.get_by_role("heading", name="Beams found (1)").wait_for(timeout=60000)

    # Apply structural drawing to FDN.
    panel("Use in the model").locator("input").first.fill("FDN")
    panel("Use in the model").get_by_role("button", name="Apply to model").click()
    panel("Use in the model").get_by_text("Footing F1 is sloped").wait_for(timeout=30000)

    # Set storey height on FDN and add GF level in Project tab.
    page.locator("#tabs a[data-tab=project]").click()
    levels = panel("Levels")
    fdn_row = levels.locator("table.edit tbody tr").first
    fdn_row.locator("td").nth(5).locator("input").fill("1200")
    fdn_row.locator("td").nth(5).locator("input").press("Tab")
    levels.get_by_role("button", name="Add level").click()
    gf_row = levels.locator("table.edit tbody tr").nth(1)
    gf_row.locator("td").nth(0).locator("input").fill("GF")
    gf_row.locator("td").nth(1).locator("input").fill("Ground")
    gf_row.locator("td").nth(5).locator("input").fill("3000")
    gf_row.locator("td").nth(5).locator("input").press("Tab")
    saved()

    # Structure tab: complete footing depths/PCC/sloped tops, tie beam depth, and repeat columns.
    page.locator("#tabs a[data-tab=structure]").click()
    ftypes = panel("Footing types (schedule)")
    f1_row = ftypes.locator("table.edit tbody tr").nth(0)
    f1_row.locator("td").nth(5).locator("input").fill("500")
    f1_row.locator("td").nth(6).locator("input").fill("500")
    f1_row.locator("td").nth(8).locator("input").fill("100")
    f1_row.locator("td").nth(9).locator("input").fill("75")
    f2_row = ftypes.locator("table.edit tbody tr").nth(1)
    f2_row.locator("td").nth(8).locator("input").fill("100")
    f2_row.locator("td").nth(9).locator("input").fill("75")

    footings = panel("Footings")
    for idx in range(2):
        inp = footings.locator("table.edit tbody tr").nth(idx).locator("td").nth(5).locator("input")
        inp.fill("1500")
        inp.press("Tab")

    beams = panel("Frame beams")
    tb_row = beams.locator("table.edit tbody tr").first
    tb_row.locator("td").nth(6).locator("input").fill("450")
    tb_row.locator("td").nth(8).locator("input").check()

    repeat = panel("Repeat columns to levels…")
    repeat.locator("label", has_text=re.compile(r"^\s*GF$")).locator("input").check()
    repeat.get_by_role("button", name="Repeat columns").click()
    repeat.get_by_text("Copied 2 column row(s).").wait_for()
    assert panel("Columns").locator("table.edit tbody tr").count() == 4
    saved()

    # Add typical structural BOQ items (concrete, formwork, steel) and number them 1..11.
    page.locator("#tabs a[data-tab=boq]").click()
    boq = panel("BOQ items")
    boq.get_by_role("button", name="Add typical structural items").click()
    rows = boq.locator("table.edit tbody tr")
    assert rows.count() == 11
    for idx in range(11):
        inp = rows.nth(idx).locator("td").first.locator("input")
        inp.fill(str(idx + 1))
        inp.press("Tab")
    saved()

    # Run takeoff, check structural totals, and jump back to the drawing & Structure row via ◎.
    page.locator("#tabs a[data-tab=takeoff]").click()
    page.get_by_role("button", name="Run takeoff").click()
    exc = page.locator("tr.clickable", has_text="Earthwork excavation for footings")
    exc.wait_for(timeout=60000)
    page.get_by_text("RCC in columns").wait_for()
    page.get_by_text("RCC in beams").wait_for()
    exc.click()
    page.locator("button[title='Show on the drawing']").first.click()
    page.locator(".viewer svg .ov-highlight").first.wait_for(timeout=30000)
    assert page.locator(".viewer svg .ov-selected").count() >= 1
    panel("Selected (4)").locator("a", has_text="FDN-F1").click()
    page.locator("tr.focus").first.wait_for()
    assert page.evaluate("state.tab") == "structure"
    assert errors == []


def test_framing_journey(server, browser, tmp_path):
    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    page.on("dialog", lambda d: d.accept())

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def saved():
        page.wait_for_function("document.getElementById('save-state').textContent === 'Saved'")

    page.goto(server + "/")
    page.locator("input[placeholder^='e.g.']").fill("E2E framing")
    page.get_by_role("button", name="Create").click()
    page.get_by_text("Upload a vector PDF").wait_for()

    # Add GF and FF levels with storey heights before applying the FF framing plan.
    page.locator("#tabs a[data-tab=project]").click()
    levels = panel("Levels")
    levels.get_by_role("button", name="Add level").click()
    gf_row = levels.locator("table.edit tbody tr").nth(0)
    gf_row.locator("td").nth(0).locator("input").fill("GF")
    gf_row.locator("td").nth(1).locator("input").fill("Ground floor")
    gf_row.locator("td").nth(5).locator("input").fill("3000")
    gf_row.locator("td").nth(5).locator("input").press("Tab")
    levels.get_by_role("button", name="Add level").click()
    ff_row = levels.locator("table.edit tbody tr").nth(1)
    ff_row.locator("td").nth(0).locator("input").fill("FF")
    ff_row.locator("td").nth(1).locator("input").fill("First floor")
    ff_row.locator("td").nth(5).locator("input").fill("3000")
    ff_row.locator("td").nth(5).locator("input").press("Tab")
    saved()

    # Upload framing plan with beam width conflict (drawn 300 vs schedule 230).
    page.locator("#tabs a[data-tab=drawings]").click()
    plan = build_framing_plan(tmp_path / "framing.pdf", beam_conflict=True)
    page.locator("input[type=file]").first.set_input_files(str(plan))
    page.get_by_role("button", name="Upload and read").click()
    page.get_by_text("This looks like a structural drawing").wait_for(timeout=60000)

    kind = panel("Kind of drawing")
    kind.locator("select").select_option("structural")
    kind.get_by_role("button", name="Read as this kind").click()
    page.get_by_role("heading", name="Beams found (7)").wait_for(timeout=60000)
    page.get_by_role("heading", name="Slabs found (2)").wait_for()
    assert page.locator(".viewer svg .ov-beam").count() == 7
    assert page.locator(".viewer svg .ov-slab").count() == 2
    assert page.locator(".viewer svg .ov-slab-opening").count() >= 1

    # Apply framing plan to FF while directing its supporting columns onto GF.
    apply_panel = panel("Use in the model")
    apply_panel.locator("input").first.fill("FF")
    apply_panel.locator("select").select_option("GF")
    apply_panel.get_by_role("button", name="Apply to model").click()
    apply_panel.locator("ul.issues").get_by_text(
        re.compile(r"schedule is used|need review", re.I)
    ).first.wait_for(timeout=30000)

    # In Structure tab, confirm columns landed on GF and clear the beam conflict note.
    page.locator("#tabs a[data-tab=structure]").click()
    assert (
        panel("Columns")
        .locator("table.edit tbody tr")
        .first.locator("td")
        .nth(2)
        .locator("select")
        .input_value()
        == "GF"
    )
    beams = panel("Frame beams")
    assert beams.locator("table.edit tbody tr").count() == 2
    for idx in range(2):
        note_in = (
            beams.locator("table.edit tbody tr").nth(idx).locator("td").nth(11).locator("input")
        )
        assert "Drawn" in note_in.input_value()
        note_in.fill("")
        note_in.press("Tab")
    slabs = panel("Slabs")
    assert slabs.locator("table.edit tbody tr").count() == 2
    saved()

    # Add structural BOQ items and verify beams & slabs compute CALCULATED once reviewed.
    page.locator("#tabs a[data-tab=boq]").click()
    boq = panel("BOQ items")
    boq.get_by_role("button", name="Add typical structural items").click()
    rows = boq.locator("table.edit tbody tr")
    assert rows.count() == 11
    for idx in range(11):
        inp = rows.nth(idx).locator("td").first.locator("input")
        inp.fill(str(idx + 1))
        inp.press("Tab")
    saved()

    page.locator("#tabs a[data-tab=takeoff]").click()
    page.get_by_role("button", name="Run takeoff").click()
    page.locator("tr.clickable", has_text="RCC in beams").wait_for(timeout=60000)
    page.locator("tr.clickable", has_text="RCC in beams").locator(
        "td.total", has_text="3.154"
    ).wait_for()
    page.locator("tr.clickable", has_text="RCC in slabs").locator(
        "td.total", has_text="4.248"
    ).wait_for()
    pid = page.evaluate("state.pid")
    mk_res = _api(server, f"/api/projects/{pid}/takeoff", "POST")
    beams_item = next(i for i in mk_res["items"] if i["calculator"] == "beam_concrete")
    assert {ln["status"] for ln in beams_item["lines"]} == {"CALCULATED"}
    assert errors == []
