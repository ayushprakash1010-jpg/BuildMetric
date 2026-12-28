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
import os
import re
import socket
import threading
import time
import urllib.request
from decimal import Decimal as D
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

    name = "no-network"

    def ask(self, question, *, stop=None, log=None):
        raise AssertionError(f"unexpected AI request: {question.task}")


#: The stage each project tab is in (M13: four stages and More; index.html's #subtabs).
STAGE_OF = {
    "assistant": "assistant",
    "drawings": "drawings",
    "boq": "boq",
    "prepare": "boq",
    "levels": "model",
    "rooms": "model",
    "openings": "model",
    "walls": "model",
    "structure": "model",
    "reinforcement": "model",
    "takeoff": "takeoff",
    "check": "takeoff",
    "project": "more",
    "changes": "more",
    "history": "more",
}


def open_tab(page, tab: str) -> None:
    """Opens a project tab as a person does: its stage, then the tab."""
    link = page.locator(f"#subtabs a[data-tab={tab}]")
    if not link.is_visible():
        page.locator(f"#tabs a[data-stage={STAGE_OF[tab]}]").click()
    if tab != "assistant":  # the one page of its stage: no second row of tabs
        link.click()
    # The address changes first: until the app has followed it, the tab before is on the page.
    page.wait_for_function(
        "(tab) => location.hash.endsWith(`/${tab}`) && window.state?.tab === tab", arg=tab
    )


def answer(page, yes: bool = True) -> None:
    """Answers the question the page asks in place (M13: never a browser dialog)."""
    page.locator(".ask .ask-yes" if yes else ".ask .ask-no").click()


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    app = create_app(tmp_path_factory.mktemp("data"))
    yield from _serving(app)


E2E_PASSWORD = "synthetic e2e password"


@pytest.fixture(scope="module")
def signin_server(tmp_path_factory):
    """The app with sign-in required (M10e): an owner, an estimator and a reviewer."""
    app = create_app(tmp_path_factory.mktemp("signin"), auth=True)
    for login, role in (("olive", "owner"), ("esha", "estimator"), ("ravi", "reviewer")):
        app.state.accounts.add_user(
            login, name=f"{login.title()} Synthetic", role=role, password=E2E_PASSWORD, by="test"
        )
    yield from _serving(app)


def _serving(app):
    import uvicorn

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
            says = "no browser for Playwright: run `playwright install chromium`"
            if os.environ.get("BUILDMETRIC_TEST_BROWSER") == "required":
                pytest.fail(says)  # in CI: skipped, every browser test would look done
            pytest.skip(says)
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
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    # -- project and drawing ---------------------------------------------------------------
    page.goto(server + "/")
    page.locator("input[placeholder^='e.g.']").fill("E2E synthetic block")
    page.get_by_role("button", name="Create").click()
    open_tab(page, "drawings")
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
    assert not re.search(r"(?m)^\s*null\s*$", panel("Boundary lines").inner_text())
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
    assert not re.search(r"(?m)^\s*null\s*$", region.inner_text())
    page.get_by_role("heading", name="Rooms found (7)").wait_for()
    page.get_by_role("heading", name="Schedule (6)").wait_for()
    assert page.locator("table tr", has_text="floor.pdf").first.inner_text().count("region") == 1

    # -- a copy for another plan on the sheet, then deleted ----------------------------------
    with page.expect_response(re.compile(r"/page\.png$"), timeout=60000):
        # Its picture too: a drawing deleted while it is drawn has none (404).
        region.get_by_role("button", name="Copy this drawing for another plan").click()
    page.get_by_text("Reading the whole page.").wait_for(timeout=60000)
    rows = page.locator("table tr", has_text="floor.pdf")
    assert rows.count() == 2
    page.locator("tr.sub").get_by_role("button", name="Delete").click()
    answer(page)
    page.wait_for_function("() => document.querySelectorAll('tr.sub').length === 0")
    page.locator("table tr", has_text="floor.pdf").first.locator("a").click()
    region.get_by_text("Reading a region of the page").wait_for(timeout=60000)

    page.get_by_role("button", name="Apply to model").click()
    page.get_by_text("room group(s) from").wait_for(timeout=30000)

    # -- levels and the rule set ------------------------------------------------------------
    open_tab(page, "levels")
    gf = panel("Levels").locator("tbody tr").first
    for column, value in ((1, "Ground floor"), (2, "3000"), (3, "2800")):
        gf.locator("td").nth(column).locator("input").fill(value)
        gf.locator("td").nth(column).locator("input").press("Tab")
    open_tab(page, "project")
    rules = panel("Measurement rules")
    rules.get_by_text("DRAFT_UNCONFIRMED").first.wait_for()
    assert not re.search(r"(?m)^\s*null\s*$", rules.inner_text())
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
    open_tab(page, "boq")
    panel("Import items from the BOQ file").locator("input[type=file]").set_input_files(str(boq))
    page.get_by_text("3 item(s) found").wait_for()
    page.get_by_role("button", name="Add ticked items").click()
    # The items' own rows: a calculator that needs more opens a row of its own below the item's.
    rows = panel("BOQ items").locator("table.edit tbody tr:not(.detail)")
    rows.nth(1).locator("td").nth(3).locator("select").wait_for()
    rows.nth(0).locator("td").nth(3).locator("select").select_option("flooring")
    rows.nth(0).locator("td").nth(4).locator("input").fill("vitrified")
    rows.nth(0).locator("td").nth(4).locator("input").press("Tab")
    rows.nth(1).locator("td").nth(3).locator("select").select_option("manual")
    # Door shutters: every door, measured inside a 50 mm frame (Kinds and Frame, opened by the
    # calculator, which needs one of Kinds and Tags).
    rows.nth(2).locator("td").nth(3).locator("select").select_option("openings")
    shutters = panel("BOQ items").locator("tr.detail .details").last
    for field, value in (("Kinds", "Door"), ("Frame (mm)", "50")):
        shutters.get_by_label(field).fill(value)
        shutters.get_by_label(field).press("Tab")
    lines = panel("Extra measurement lines")
    lines.locator("select").first.select_option(index=1)
    lines.get_by_role("button", name="Add line").click()
    line = lines.locator("table.edit tbody tr").first
    line.locator("[data-col=description]").fill("Sleeves through the slab")
    line.locator("[data-col=description]").press("Tab")
    line.locator("td").nth(2).locator("input").fill("4")
    line.locator("td").nth(2).locator("input").press("Tab")
    saved()

    # -- rooms: a finish for every room, and an extra flooring line --------------------------
    open_tab(page, "rooms")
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
        row.locator("td").nth(column).locator("[data-col]").fill(value)
        row.locator("td").nth(column).locator("[data-col]").press("Tab")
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
    open_tab(page, "takeoff")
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
    open_tab(page, "walls")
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
    open_tab(page, "history")
    versions = _api(server, f"/api/projects/{pid}/history")
    page.get_by_role("button", name="Restore").first.click()
    answer(page)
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
    open_tab(page, "boq")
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
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    page.goto(server + "/")
    page.locator("input[placeholder^='e.g.']").fill("E2E structural frame")
    page.get_by_role("button", name="Create").click()
    open_tab(page, "drawings")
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

    # Set storey height on FDN and add GF level on the Levels & heights tab.
    open_tab(page, "levels")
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
    open_tab(page, "structure")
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
    open_tab(page, "boq")
    boq = panel("BOQ items")
    boq.get_by_role("button", name="Add typical structural items").click()
    answer(page)
    rows = boq.locator("table.edit tbody tr")
    assert rows.count() == 11
    for idx in range(11):
        inp = rows.nth(idx).locator("td").first.locator("input")
        inp.fill(str(idx + 1))
        inp.press("Tab")
    saved()

    # Run takeoff, check structural totals, and jump back to the drawing & Structure row via ◎.
    open_tab(page, "takeoff")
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
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    page.goto(server + "/")
    page.locator("input[placeholder^='e.g.']").fill("E2E framing")
    page.get_by_role("button", name="Create").click()
    open_tab(page, "drawings")
    page.get_by_text("Upload a vector PDF").wait_for()

    # Add GF and FF levels with storey heights before applying the FF framing plan.
    open_tab(page, "levels")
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
    open_tab(page, "drawings")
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
    open_tab(page, "structure")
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
            beams.locator("table.edit tbody tr").nth(idx).locator("td").nth(11).locator("textarea")
        )
        assert "Drawn" in note_in.input_value()
        note_in.fill("")
        note_in.press("Tab")
    slabs = panel("Slabs")
    assert slabs.locator("table.edit tbody tr").count() == 2
    saved()

    # Add structural BOQ items and verify beams & slabs compute CALCULATED once reviewed.
    open_tab(page, "boq")
    boq = panel("BOQ items")
    boq.get_by_role("button", name="Add typical structural items").click()
    answer(page)
    rows = boq.locator("table.edit tbody tr")
    assert rows.count() == 11
    for idx in range(11):
        inp = rows.nth(idx).locator("td").first.locator("input")
        inp.fill(str(idx + 1))
        inp.press("Tab")
    saved()

    open_tab(page, "takeoff")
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


def test_reinforcement_journey(server, browser, tmp_path):
    """Bars read from a foundation plan's schedules, completed and checked in the Reinforcement
    tab: a direction set, the other direction added, review notes cleared, ties added to a
    column and typed segments; every length, count and weight is the engine's. Links lead to
    and from the Structure, Drawings and Takeoff tabs."""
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
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    def labelled(scope, text):
        return scope.locator("label.field", has_text=text)

    def cells(row):
        return [t.strip() for t in row.locator("td").all_inner_texts()]

    page.goto(server + "/")
    page.locator("input[placeholder^='e.g.']").fill("E2E reinforcement")
    page.get_by_role("button", name="Create").click()
    open_tab(page, "drawings")
    page.get_by_text("Upload a vector PDF").wait_for()

    # A foundation plan whose schedules give the bars of footings F1, F2 and columns C1, C2.
    plan = build_foundation_plan(tmp_path / "fdn.pdf")
    page.locator("input[type=file]").first.set_input_files(str(plan))
    page.get_by_role("button", name="Upload and read").click()
    page.get_by_text("This looks like a structural drawing").wait_for(timeout=60000)
    kind = panel("Kind of drawing")
    kind.locator("select").select_option("structural")
    kind.get_by_role("button", name="Read as this kind").click()
    page.get_by_role("heading", name="Footings found (6)").wait_for(timeout=60000)
    use = panel("Use in the model")
    use.locator("input").first.fill("FDN")
    use.get_by_role("button", name="Apply to model").click()
    use.get_by_text("Footing F1 is sloped").wait_for(timeout=30000)

    # FDN's storey height (the columns' height) and F1's sloped top complete the members.
    open_tab(page, "levels")
    fdn = panel("Levels").locator("table.edit tbody tr").first
    fdn.locator("td").nth(5).locator("input").fill("1200")
    fdn.locator("td").nth(5).locator("input").press("Tab")
    saved()
    open_tab(page, "structure")
    f1_type = panel("Footing types (schedule)").locator("table.edit tbody tr").nth(0)
    f1_type.locator("td").nth(5).locator("input").fill("500")
    f1_type.locator("td").nth(6).locator("input").fill("500")
    f1_type.locator("td").nth(6).locator("input").press("Tab")
    saved()

    # Structure -> Reinforcement: F1's bars. With no BOQ item the model is not complete: the
    # schedule is not computed, and the tab says why.
    panel("Footings").locator("table.edit tbody tr").first.get_by_text("Bars (1)").click()
    panel("Reinforcement").get_by_text("The schedule cannot be computed yet").wait_for()
    assert page.evaluate("state.tab") == "reinforcement"
    bars = panel("Bar groups")
    assert bars.locator("tr[data-group]").count() == 1

    open_tab(page, "boq")
    boq = panel("BOQ items")
    boq.get_by_role("button", name="Add typical structural items").click()
    answer(page)
    rows = boq.locator("table.edit tbody tr")
    for idx in range(11):  # item 11 is the steel: MT, every diameter
        rows.nth(idx).locator("td").first.locator("input").fill(str(idx + 1))
        rows.nth(idx).locator("td").first.locator("input").press("Tab")
    saved()

    # The schedule gives F1's bars no direction: missing information until one is set.
    open_tab(page, "reinforcement")
    r1 = bars.locator("tr[data-group='FDN-F1-R1']")
    r1.locator("td").nth(9).get_by_text("MISSING INFO").wait_for()
    r1.locator("td").nth(1).locator("a").click()
    editor = panel("Bar group FDN-F1-R1")
    editor.locator(".review-note", has_text="The schedule gives no direction").wait_for()
    # Ten shapes, each with its thumbnail; the large sketch letters the straight bar's segment.
    assert editor.locator(".shape-picker button").count() == 10
    assert editor.locator(".shape-picker svg.bar-thumb").count() == 10
    assert editor.locator("svg.bar-sketch text").all_text_contents() == ["a"]
    labelled(editor, "Runs").locator("select").select_option("length")
    saved()
    r1.locator("td").nth(9).get_by_text("NEEDS REVIEW").wait_for()  # the note is still there
    # F1 1500 x 1500, cover 50, nothing beyond the ends: 1500 - 2 x 50 = 1.4 m;
    # round((1500 - 2 x 50) / 150 + 1) = round(10.33) = 10 a footing x 4 footings = 40 bars;
    # 40 x 1.4 = 56 m
    got = cells(r1)
    assert (D(got[10]), got[11], D(got[12])) == (D("1.4"), "40", D("56"))

    # The same bars the other way: a copy along B, entered by a person, still to review.
    editor.get_by_role("button", name="Other direction").click()
    other = panel("Bar group FDN-F1-R2")
    assert labelled(other, "Mark").locator("input").input_value() == "F1 along B 12Ø"
    assert labelled(other, "Runs").locator("select").input_value() == "breadth"
    saved()
    r2 = bars.locator("tr[data-group='FDN-F1-R2']")
    r2.locator("td").nth(9).get_by_text("NEEDS REVIEW").wait_for()
    assert cells(r2)[15] == "USER_INPUT"
    # Checked against the drawing: the review notes are cleared.
    for row in (r1, r2):
        row.get_by_role("button", name="Clear", exact=True).click()
        saved()
        row.locator("td").nth(9).get_by_text("CALCULATED").wait_for()
    # Square footing: along B the same 1.4 m x 40 bars = 56 m
    got = cells(r2)
    assert (D(got[10]), got[11], D(got[12])) == (D("1.4"), "40", D("56"))

    # Ties added to column C1: a stirrup at 150 mm, its sizes from the column's.
    page.locator(".bar-filters").get_by_role("button", name="Show all bars").click()
    panel("Members").locator("tr", has_text="FDN-C1").get_by_role("button", name="Add bars").click()
    ties = panel("Bar group FDN-C1-R3")
    ties.locator("button[data-shape=stirrup]").click()
    assert ties.locator("svg.bar-sketch text").all_text_contents() == ["a", "b", "c", "d"]
    labelled(ties, "Mark").locator("input").fill("C1 ties 8Ø")
    labelled(ties, "Dia (mm)").locator("input").fill("8")
    labelled(ties, "Dia (mm)").locator("input").press("Tab")
    ties.locator("select", has=page.locator("option[value=spacing]")).select_option("spacing")
    labelled(ties, "Spacing (mm)").locator("input").fill("150")
    labelled(ties, "Spacing (mm)").locator("input").press("Tab")
    saved()
    bars.locator("tr[data-group='FDN-C1-R3']").locator("td").nth(9).get_by_text(
        "CALCULATED"
    ).wait_for()
    # C1 300 x 450, cover 40: 220 + 370 + 220 + 370 = 1.18 m + two hooks of
    # max(10 x 8, 75) = 80 mm: 1.34 m; round((1200 - 2 x 40) / 150 + 1) = round(8.47) = 8 a
    # column x 4 columns = 32 bars; 32 x 1.34 = 42.88 m
    assert D(ties.locator("[data-value=cutting]").inner_text()) == D("1.34")
    assert ties.locator("[data-value=bars]").inner_text().startswith("32")
    assert D(ties.locator("[data-value=total]").inner_text()) == D("42.88")

    # C2's main bars typed as a segment, their laps entered in the table.
    c2 = bars.locator("tr[data-group='FDN-C2-R1']")
    c2.locator("td").nth(1).locator("a").click()
    main = panel("Bar group FDN-C2-R1")
    main.locator("select", has=page.locator("option[value=member]")).select_option("segments")
    labelled(main, re.compile(r"^a \(mm\)$")).locator("input").fill("1500")
    labelled(main, re.compile(r"^a \(mm\)$")).locator("input").press("Tab")
    c2.locator("td").nth(8).locator("input").fill("0")
    c2.locator("td").nth(8).locator("input").press("Tab")
    saved()
    c2.locator("td").nth(9).get_by_text("NEEDS REVIEW").wait_for()
    c2.get_by_role("button", name="Clear", exact=True).click()
    saved()
    c2.locator("td").nth(9).get_by_text("CALCULATED").wait_for()
    # 1500 mm: 1.5 m; 6 bars in each of 2 columns = 12 bars; 12 x 1.5 = 18 m
    got = cells(c2)
    assert (D(got[10]), got[11], D(got[12])) == (D("1.5"), "12", D("18"))

    # Totals by diameter (bars still missing information are not counted: C1's main bars and
    # F2's, which have no direction yet).
    totals = {
        cells(r)[0]: cells(r)
        for r in panel("Totals by diameter").locator("table.bbs-totals tbody tr").all()
    }
    # 8 mm: 42.88 m x 0.395 = 16.9376 -> 16.938 kg
    assert (D(totals["8"][1]), D(totals["8"][3])) == (D("42.88"), D("16.938"))
    # 12 mm: F1 56 + 56 = 112 m x 0.888 = 99.456 kg
    assert (D(totals["12"][1]), D(totals["12"][3])) == (D("112"), D("99.456"))
    assert "MISSING INFO" in totals["12"][5]  # C1's 12 mm main bars
    # 16 mm: C2 18 m x 1.58 = 28.44 kg
    assert (D(totals["16"][1]), D(totals["16"][3])) == (D("18"), D("28.44"))
    # Steel abstract: item 11 bills every diameter as the schedule weighs it.
    steel = {
        cells(r)[0]: cells(r)
        for r in panel("Steel abstract").locator("table.steel-diameters tbody tr").all()
    }
    assert (D(steel["12"][3]), D(steel["12"][5]), D(steel["12"][6]), steel["12"][7]) == (
        D("99.456"),
        D("99.456"),
        D(0),
        "11",
    )
    # 16.938 + 99.456 + 28.440 = 144.834 kg
    assert D(steel["All"][3]) == D("144.834")

    # The API gives the same schedule.
    pid = page.evaluate("state.pid")
    schedule = _api(server, f"/api/projects/{pid}/bbs", "POST")
    lines = {ln["group"]: ln for ln in schedule["bbs"]["lines"]}
    assert lines["FDN-F1-R2"]["mark"] == "F1 along B 12Ø" and D(lines["FDN-F1-R2"]["total_m"]) == 56
    assert lines["FDN-F2-R1"]["status"] == "MISSING_INFO"

    # Reinforcement -> Drawings: the schedule cell F1's bars were read from ...
    r1.locator("button[title='Show on the drawing']").click()
    page.locator(".viewer svg .ov-highlight").first.wait_for(timeout=30000)
    assert page.evaluate("state.tab") == "drawings"
    # ... and back from the schedule's Bars column to the bar group.
    page.locator("section.panel a", has_text=re.compile(r"^FDN-F1-R1$")).first.click()
    page.locator("tr.focus[data-group='FDN-F1-R1']").wait_for()
    assert page.evaluate("state.tab") == "reinforcement"
    panel("Bar group FDN-F1-R1").wait_for()

    # Reinforcement -> Takeoff: the line that weighs these bars (12 mm at FDN) ...
    r1.get_by_role("button", name="Lines").click()
    page.wait_for_function("() => state.tab === 'takeoff'", timeout=60000)
    panel("Bar bending schedule").wait_for(timeout=60000)
    focused = page.locator("#main tr.focus")
    assert focused.count() == 1
    # The 12 mm line at FDN: the schedule's 112.000 m x 0.888 = 99.456 kg = 0.099456 MT
    assert "FDN" in cells(focused)[1] and "0.099456" in cells(focused)[7]
    # ... and back: the bars of that line, every 12 mm group at FDN.
    focused.get_by_role("button", name="Bars", exact=True).click()
    page.wait_for_function("() => state.tab === 'reinforcement'")
    page.locator("tr[data-group='FDN-F1-R1']").wait_for()
    shown = page.locator("tr[data-group]").evaluate_all("rows => rows.map((r) => r.dataset.group)")
    assert sorted(shown) == ["FDN-C1-R2", "FDN-F1-R1", "FDN-F1-R2"]

    # Reinforcement -> Structure: the member's row.
    bars.locator("tr[data-group='FDN-C1-R2']").locator("td").nth(3).locator("a").click()
    page.wait_for_function("() => state.tab === 'structure'")
    panel("Columns").locator("tr.focus").wait_for()
    assert errors == []


def _send(base: str, path: str, method: str, body) -> dict:
    request = urllib.request.Request(
        base + path,
        data=json.dumps(body).encode("utf-8"),
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request) as response:
        return json.load(response)


def test_estimate_journey(server, browser, tmp_path):
    """An estimate of two blocks, each a project: started on the home page, a block added (an
    id that clashes in case refused, then corrected), a block whose model is still a draft
    named by the Abstract and removed, the blocks added up by the server, a block's total
    opening its takeoff where a line is verified, the verification carried into the estimate,
    and the workbook of all blocks exported."""
    from tests.test_estimate import BLOCK_A, BLOCK_B

    def project(name, model=None):
        pid = _send(server, "/api/projects", "POST", {"name": name})["id"]
        if model is not None:
            body = model.model_dump(mode="json", exclude_none=True)
            assert _send(server, f"/api/projects/{pid}/model", "PUT", body)["problems"] == []
        return pid

    a = project("E2E estimate block A", BLOCK_A)
    b = project("E2E estimate block B", BLOCK_B)
    project("E2E estimate draft")  # the starter model: not complete

    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    refused: list[str] = []  # the 422s this journey asks for: an estimate refused, a block

    def console(m):
        if m.type != "error":
            return
        url = m.location.get("url", "") if m.location else ""
        if "422" in m.text and "/api/estimates/" in url:
            refused.append(url)
        else:
            errors.append(f"console: {m.text}")

    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", console)
    page.on("dialog", lambda d: d.accept())

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def labelled(scope, text):
        return scope.locator("label.field", has_text=text)

    def saved():
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    def cells(row):
        return [t.strip() for t in row.locator("td").all_inner_texts()]

    # -- started on the home page with its first block ------------------------------------
    page.goto(server + "/")
    new = panel("New estimate")
    labelled(new, "Name of work").locator("input").fill("E2E synthetic campus")
    labelled(new, "First block: project").locator("select").select_option(
        label="E2E estimate block A"
    )
    # The block is named after its project until a person names it otherwise.
    assert labelled(new, "Block name").locator("input").input_value() == "E2E estimate block A"
    labelled(new, "Block name").locator("input").fill("Hostel")
    labelled(new, "Block id").locator("input").fill("A")
    new.get_by_role("button", name="Start the estimate").click()
    page.wait_for_function("() => state.tab === 'blocks'")
    eid = page.evaluate("state.eid")
    assert page.locator("#tabs").is_hidden() and page.locator("#estimate-tabs").is_visible()
    blocks = panel("Blocks")
    row_a = blocks.locator("tr[data-block='A']")
    row_a.get_by_text("complete").wait_for()
    assert "DRAFT_UNCONFIRMED" in cells(row_a)[4]
    assert row_a.get_by_role("link", name="E2E estimate block A").count() == 1

    # -- a block whose id clashes with A's in case: refused, then corrected -----------------
    labelled(blocks, "Project").locator("select").select_option(label="E2E estimate block B")
    labelled(blocks, "Block id").locator("input").fill("a")
    blocks.get_by_role("button", name="Add block").click()
    page.wait_for_function(
        "() => document.getElementById('save-state').textContent.startsWith('Not saved')"
    )
    blocks.get_by_text("block ids 'A' and 'a' are the same").wait_for()
    new_row = blocks.locator("tbody tr").nth(1)
    new_row.locator("td").first.locator("input").fill("B")
    new_row.locator("td").first.locator("input").press("Tab")
    saved()
    assert blocks.get_by_text("block ids 'A' and 'a' are the same").count() == 0
    blocks.locator("tr[data-block='B']").get_by_text("complete").wait_for()
    assert "B Measurement" in cells(blocks.locator("tbody tr").nth(1))[5]

    # -- a block still a draft: the Abstract names it and its problems; it is removed --------
    labelled(blocks, "Project").locator("select").select_option(label="E2E estimate draft")
    labelled(blocks, "Block id").locator("input").fill("C")
    blocks.get_by_role("button", name="Add block").click()
    saved()
    blocks.locator("tbody tr").nth(2).get_by_text("not finished").wait_for()
    page.locator("#estimate-tabs a[data-tab=abstract]").click()
    stopped = panel("The estimate cannot run yet")
    stopped.get_by_text("block(s) C cannot be measured yet").wait_for(timeout=60000)
    stopped.locator("[data-block=C]").get_by_text("Block C: the model is not complete").wait_for()
    assert stopped.locator("[data-block=C] li").count() >= 2  # no levels, no BOQ items
    page.locator("#estimate-tabs a[data-tab=blocks]").click()
    blocks.locator("tbody tr").nth(2).get_by_role("button", name="Remove").click()
    answer(page)
    saved()
    assert blocks.locator("tbody tr").count() == 2

    # -- the blocks added up by the server --------------------------------------------------
    page.locator("#estimate-tabs a[data-tab=abstract]").click()
    abstract = panel("Abstract of all blocks")
    one = abstract.locator("tr[data-item='1']")
    one.wait_for(timeout=60000)
    got = cells(one)
    # Item 1: A 1 x 3.6 x 3.2 = 11.520; B 2 x 4.0 x 3.0 = 24.000; 11.520 + 24.000 = 35.520
    assert (D(got[4]), D(got[5]), D(got[6]), got[7]) == (
        D("11.520"),
        D("24.000"),
        D("35.520"),
        "CALCULATED",
    )
    # Item 2, only in B: 1 x 2.5 x 2.0 = 5.000
    got = cells(abstract.locator("tr[data-item='2']"))
    assert (got[4], D(got[5]), D(got[6])) == ("", D("5.000"), D("5.000"))
    abstract.get_by_text("Not confirmed: the rule set of block(s) A, B").wait_for()
    block_rows = panel("Blocks").locator("table.estimate-blocks tbody tr")
    assert [cells(r)[0] for r in block_rows.all()] == ["A", "B"]

    # -- block A's total opens its takeoff; a reviewer verifies the line there --------------
    one.locator("td[data-block='A'] a").click()
    page.wait_for_function(f"() => state.pid === '{a}' && state.tab === 'takeoff'", timeout=60000)
    takeoff_rows = page.locator("tr.sub tbody tr")
    takeoff_rows.first.wait_for(timeout=60000)
    takeoff_rows.first.locator("input[type=checkbox]").check()
    page.get_by_role("button", name="Verify ticked").click()
    page.get_by_text("1/1 verified").wait_for(timeout=60000)

    # -- back to the estimate: A's line is verified there too -------------------------------
    page.locator("a.brand").click()
    panel("Estimates").locator(".card", has_text="E2E synthetic campus").click()
    page.wait_for_function(f"() => state.eid === '{eid}'")
    page.locator("#estimate-tabs a[data-tab=abstract]").click()
    one = panel("Abstract of all blocks").locator("tr[data-item='1']")
    one.locator("td[data-block='A']").get_by_text("VERIFIED").wait_for(timeout=60000)
    assert cells(one)[7] == "CALCULATED"  # B's line of item 1 is not verified
    verified = {cells(r)[0]: cells(r) for r in block_rows.all()}
    assert (verified["A"][5], verified["B"][5], verified["A"][8]) == ("1", "0", "0")

    # -- the workbook of all blocks ----------------------------------------------------------
    with page.expect_download() as download:
        panel("Estimate").get_by_role("button", name="Export Excel").click()
    assert download.value.suggested_filename == "E2E-synthetic-campus-estimate.xlsx"
    saved_as = tmp_path / download.value.suggested_filename
    download.value.save_as(saved_as)
    book = openpyxl.load_workbook(saved_as, data_only=True)
    assert book.sheetnames[:2] == ["Summary", "Abstract"]
    assert {"A Measurement", "B Measurement", "Review", "Trace"} <= set(book.sheetnames)
    total = next(r for r in book["Abstract"].iter_rows(values_only=True) if r[1] == "1")
    assert D(str(total[6])) == D("35.52")
    statuses = [r[10] for r in book["A Measurement"].iter_rows(values_only=True) if r[9]]
    assert "VERIFIED" in statuses
    actions = [x["action"] for x in _api(server, f"/api/estimates/{eid}/audit")]
    assert actions[-1] == "estimate created" and actions[0] == "workbook exported"
    assert _api(server, f"/api/projects/{b}")["meta"]["name"] == "E2E estimate block B"
    assert len(refused) == 2, refused  # the clashing id and the draft block, nothing else
    assert errors == []


def test_priced_estimate_journey(server, browser, tmp_path):
    """An estimate's contract in the app: an extra item added (its missing rate source marked),
    the agreement started from the blocks' BOQ items, a quantity and rate typed, an item removed
    and taken back from a BOQ file whose amount does not agree (the note kept, then cleared), a
    heading moved, charges on each list, and the Abstract of cost showing the server's amounts.
    Figures stay the text typed or read: nothing is computed in the browser."""
    from tests.helpers import make_model
    from tests.test_estimate import BLOCK_A, BLOCK_B, pit

    def project(name, model):
        pid = _send(server, "/api/projects", "POST", {"name": name})["id"]
        body = model.model_dump(mode="json", exclude_none=True)
        assert _send(server, f"/api/projects/{pid}/model", "PUT", body)["problems"] == []
        return pid

    # Block C measures the extra item: 1 x 2.0 x 1.0 x 0.5 = 1.000 Cum.
    c_model = make_model(items=[pit("X1", "Cum", 2000, 1000, 500)])
    blocks = [("A", project("E2E priced A", BLOCK_A)), ("B", project("E2E priced B", BLOCK_B))]
    blocks.append(("C", project("E2E priced C", c_model)))
    body = {
        "info": {"name_of_work": "E2E priced campus"},
        "blocks": [{"id": i, "name": f"Block {i}", "project": pid} for i, pid in blocks],
    }
    eid = _send(server, "/api/estimates", "POST", body)["meta"]["id"]
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "BOQ"
    for row in [
        ["Item No.", "Description", "Unit", "Agreement Qty", "Rate", "Amount"],
        [None, "Flooring"],
        ["1", "Synthetic item 1", "Sqm", 40, "512.50", 20500],
        ["2", "Synthetic item 2", "Sqm", "5.5", 400, 2250],
        ["X1", "Synthetic extra pit", "Cum", 1, 1250, 1250],
    ]:
        sheet.append(row)
    boq = tmp_path / "agreement.xlsx"
    book.save(boq)

    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    page.on("dialog", lambda d: d.accept())

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def labelled(scope, text):
        return scope.locator("label.field", has_text=text)

    def saved():
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    def bad(locator) -> bool:
        return locator.evaluate("el => el.classList.contains('bad')")

    def stored():
        return _api(server, f"/api/estimates/{eid}")["estimate"]

    # -- an extra item, its rate source marked until given -----------------------------------
    page.goto(server + f"/#/e/{eid}/extra")
    extra = panel("Extra items")
    labelled(extra, "Item no.").locator("input").fill("X1")
    labelled(extra, "Description").locator("input").fill("Synthetic extra pit")
    labelled(extra, "Unit").locator("select").select_option("Cum")
    labelled(extra, "Rate (Rs.)").locator("input").fill("1250")
    extra.get_by_role("button", name="Add extra item").click()
    saved()
    x1 = extra.locator("table.extra-items tr[data-code='X1']")
    source = x1.locator("[data-col=rate_source]")
    assert bad(source) and not bad(x1.locator("td").nth(3).locator("input"))
    source.fill("Synthetic rate analysis 4")
    source.press("Tab")
    saved()
    assert not bad(source)
    assert stored()["extra_items"][0]["rate"] == "1250"

    # -- the agreement started from the blocks: numbers, descriptions, units, no figures -------
    page.locator("#estimate-tabs a[data-tab=agreement]").click()
    agreement = panel("Agreement")
    agreement.get_by_role("button", name="Copy the blocks' BOQ items").click()
    page.get_by_text("Added 2 item(s) of the blocks, without quantity or rate: 1, 2.").wait_for()
    agreement = panel("Agreement")
    one = agreement.locator("table.agreement tr[data-code='1']")
    qty, rate = (one.locator("td").nth(i).locator("input") for i in (3, 4))
    assert bad(qty) and bad(rate)  # missing, never 0
    agreement.get_by_text("2 without a rate").wait_for()
    qty.fill("40")
    rate.fill("512.50")
    rate.press("Tab")
    saved()
    assert not bad(qty) and not bad(rate)
    assert stored()["agreement"][0] == {
        "code": "1",
        "description": "Synthetic item 1",
        "unit": "Sqm",
        "qty": "40",
        "rate": "512.50",
    }
    agreement.locator("table.agreement tr[data-code='2']").get_by_role(
        "button", name="Remove"
    ).click()
    answer(page)
    saved()

    # -- item 2 taken back from the BOQ file: its amount does not agree ------------------------
    importer = panel("Import the agreement from a BOQ file")
    labelled(importer, "BOQ file").locator("input").set_input_files(str(boq))
    preview = importer.locator("table.agreement-preview")
    two = preview.locator("tr[data-key='BOQ!4']")
    two.wait_for(timeout=30000)
    # 5.5 x 400 = 2200.00, ROUND to 2 decimals; the file says 2250.
    assert two.locator("td[data-computed]").get_attribute("data-computed") == "2200.00"
    assert "err" in (two.locator("td[data-computed]").get_attribute("class") or "")
    assert two.locator("input[type=checkbox]").is_checked()
    for key in ("BOQ!3", "BOQ!5"):  # item 1 is in the agreement, X1 an extra item
        assert preview.locator(f"tr[data-key='{key}'] input[type=checkbox]").is_disabled()
    importer.get_by_role("button", name="Add ticked items").click()
    page.get_by_text("Added 1 item(s) and 1 heading(s) from agreement.xlsx").wait_for()
    agreement = panel("Agreement")
    rows = agreement.locator("table.agreement tbody tr")
    assert [
        r.get_attribute("data-code") or r.get_attribute("data-heading") for r in rows.all()
    ] == [
        "1",
        "Flooring",
        "2",
    ]
    note = stored()["agreement"][2]["review_note"]
    assert "the file's amount 2250 is not ROUND(5.5 x 400, 2) = 2200.00" in note
    agreement.locator("tr[data-heading='Flooring']").get_by_role("button", name="↑").click()
    saved()
    agreement.locator("tr[data-code='2']").get_by_role("button", name="Clear").click()
    saved()
    agreement_rows = stored()["agreement"]
    assert [r.get("heading") or r["code"] for r in agreement_rows] == ["Flooring", "1", "2"]
    assert agreement_rows[2] == {
        "code": "2",
        "description": "Synthetic item 2",
        "unit": "Sqm",
        "qty": "5.5",
        "rate": "400",
    }

    # -- charges: one on each list, cited -------------------------------------------------------
    page.locator("#estimate-tabs a[data-tab=charges]").click()
    for title, name, percent, citation in (
        ("Charges on the agreement items", "Premium", "5", "Synthetic clause 1"),
        ("Charges on the extra items", "Cess", "1", "Synthetic order 2"),
    ):
        charges = panel(title)
        labelled(charges, "Name").locator("input").fill(name)
        labelled(charges, "Per cent").locator("input").fill(percent)
        labelled(charges, "Citation").locator("input").fill(citation)
        charges.get_by_role("button", name="Add charge").click()
        saved()
    assert stored()["charges"]["agreement"] == [
        {"name": "Premium", "percent": "5", "base": "total", "citation": "Synthetic clause 1"}
    ]

    # -- the Abstract of cost: every figure the server's ---------------------------------------
    page.locator("#estimate-tabs a[data-tab=abstract]").click()
    cost = panel("Abstract of cost")
    cost.locator("[data-total='measured-grand']").wait_for(timeout=60000)

    def value(row, col):
        return row.locator(f"td[data-col='{col}']").get_attribute("data-value")

    agreed = cost.locator("table.agreement-amounts")
    one = agreed.locator("tr[data-item='1']")
    # Item 1: 40 x 512.50 = 20500.00; measured A 11.520 + B 24.000 = 35.520, x 512.50 = 18204.00
    assert (value(one, "agreement"), value(one, "measured")) == ("20500.00", "18204.00")
    assert one.locator("td[data-col='agreement']").inner_text() == "20,500.00"
    two = agreed.locator("tr[data-item='2']")
    # Item 2: 5.5 x 400 = 2200.00; measured 5.000 x 400 = 2000.00; the note cleared.
    assert (value(two, "agreement"), value(two, "measured")) == ("2200.00", "2000.00")
    assert two.get_by_text("CALCULATED").count() == 1
    total = agreed.locator("tr[data-total='agreement']")
    # 20500.00 + 2200.00 = 22700.00; 18204.00 + 2000.00 = 20204.00.
    assert (value(total, "agreement"), value(total, "measured")) == ("22700.00", "20204.00")
    premium = agreed.locator("tr[data-charge='0']")
    # Premium 5 % of 22700.00 = 1135.00 and of 20204.00 = 1010.20.
    assert (value(premium, "agreement"), value(premium, "measured")) == ("1135.00", "1010.20")
    assert "Premium: 5 % of the items' total" in premium.inner_text()
    extras = cost.locator("table.extra-amounts")
    # X1: 1.000 x 1250 = 1250.00; cess 1 % = 12.50; with it 1262.50.
    assert value(extras.locator("tr[data-item='X1']"), "measured") == "1250.00"
    assert value(extras.locator("tr[data-charge='0']"), "measured") == "12.50"
    assert value(extras.locator("tr[data-total='extra-with-charges']"), "measured") == "1262.50"
    grand = cost.locator("table.grand-totals")
    # As agreed: ROUND(22700.00 + 1135.00, 0) = 23835; as measured:
    # ROUND(20204.00 + 1010.20 + 1262.50, 0) = ROUND(22476.70, 0) = 22477.
    agreed_total = grand.locator("tr[data-total='agreement-grand'] td[data-value]")
    assert agreed_total.get_attribute("data-value") == "23835"
    measured = grand.locator("tr[data-total='measured-grand'] td[data-value]")
    assert (measured.get_attribute("data-value"), measured.inner_text()) == ("22477", "22,477")
    assert cost.locator("table.unpriced").count() == 0

    # -- the file again, with item 1 at another rate: updated only when asked ------------------
    sheet["E3"] = "520"
    book.save(boq)
    page.locator("#estimate-tabs a[data-tab=agreement]").click()
    importer = panel("Import the agreement from a BOQ file")
    labelled(importer, "BOQ file").locator("input").set_input_files(str(boq))
    row = importer.locator("table.agreement-preview tr[data-key='BOQ!3']")
    row.wait_for(timeout=30000)
    assert row.locator("input[type=checkbox]").is_disabled()  # in the agreement: left alone
    importer.get_by_text("Update qty and rate of matching items already in the agreement").click()
    row.get_by_text("updates the agreement's item").wait_for(timeout=30000)
    assert "was 512.50" in row.inner_text()
    assert row.locator("input[type=checkbox]").is_checked()
    # Item 2's figures are as the agreement has them: left alone.
    importer.locator("tr[data-key='BOQ!4'] input[type=checkbox]").uncheck()
    importer.get_by_role("button", name="Add ticked items").click()
    page.get_by_text("updated 1 item(s) already in the agreement").wait_for()
    one_now = next(r for r in stored()["agreement"] if r.get("code") == "1")
    assert (one_now["qty"], one_now["rate"], one_now["description"]) == (
        "40",
        "520",
        "Synthetic item 1",
    )

    # -- item 2 in another unit than the blocks measure: its measured quantity is missing -----
    agreement = panel("Agreement")
    unit = agreement.locator("table.agreement tr[data-code='2'] td").nth(2).locator("select")
    unit.select_option("Rmt")
    saved()
    page.locator("#estimate-tabs a[data-tab=abstract]").click()
    two = panel("Abstract of cost").locator("table.agreement-amounts tr[data-item='2']")
    two.locator("td[data-col='measured-qty']").get_by_text("missing").wait_for(timeout=60000)
    assert errors == []


def test_baselines_journey(server, browser, tmp_path):
    """A project's takeoff verified, frozen as a baseline, its model changed, then compared: the
    verified lines that changed are flagged, one opens in the takeoff to be checked again, and
    the workbook is exported with the Changes sheet. Then an estimate's baseline, block by
    block. Every figure shown is the server's."""
    from tests.test_changes import AFTER, BEFORE
    from tests.test_estimate import BLOCK_A, BLOCK_B

    def project(name, model):
        pid = _send(server, "/api/projects", "POST", {"name": name})["id"]
        put(pid, model)
        return pid

    def put(pid, model):
        body = model.model_dump(mode="json", exclude_none=True)
        assert _send(server, f"/api/projects/{pid}/model", "PUT", body)["problems"] == []

    pid = project("E2E baseline hall", BEFORE)
    result = _send(server, f"/api/projects/{pid}/takeoff", "POST", {})
    marks = [ln["fingerprint"] for item in result["items"] for ln in item["lines"]]
    _send(server, f"/api/projects/{pid}/review", "POST", {"fingerprints": marks})

    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    page.on("dialog", lambda d: d.accept())

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def cell(row, col):
        return row.locator(f"td[data-col='{col}']").inner_text().strip()

    # -- frozen with both lines verified ----------------------------------------------------
    page.goto(f"{server}/#/p/{pid}/changes")
    baselines = panel("Baselines")
    baselines.get_by_text("No baseline yet.").wait_for()
    baselines.locator("label.field", has_text="Label").locator("input").fill("Tender drawings")
    baselines.get_by_role("button", name="Freeze a baseline").click()
    changes = panel("Changes since 'Tender drawings'")
    changes.get_by_text("Lines: 0 added, 0 removed, 0 changed").wait_for()
    changes.get_by_text("No verification lapsed.").wait_for()
    row = baselines.locator("tbody tr")
    assert row.count() == 1
    # 1 item, 2 lines, 2 verified.
    assert [t.strip() for t in row.locator("td.num").all_inner_texts()] == ["1", "2", "2"]

    # -- the model changes (R1 3600 -> 3800, R2 removed, R3 added), then compared ---------
    put(pid, AFTER)
    page.reload()
    baselines = panel("Baselines")
    baselines.get_by_role("button", name="Compare").click()
    changes = panel("Changes since 'Tender drawings'")
    changes.get_by_text("Lines: 1 added, 1 removed, 1 changed").wait_for()
    changes.get_by_text("Verifications lapsed: 2.").wait_for()
    item = changes.locator("table.change-items tr[data-item='1']")
    # 35.520 -> 17.160 = -18.360.
    assert (cell(item, "baseline"), cell(item, "now"), cell(item, "difference")) == (
        "35.520",
        "17.160",
        "-18.360",
    )
    lapsed = changes.locator("table.change-lines tr.lapsed")
    assert lapsed.count() == 2
    # R1: 3.6 x 3.2 = 11.520 -> 3.8 x 3.2 = 12.160: +0.640; R2 (2 x 4.0 x 3.0 = 24.000) removed.
    assert cell(lapsed.nth(0), "difference") == "0.640"
    assert "verified, changed since" in lapsed.nth(0).inner_text()
    assert "verified, no longer measured" in lapsed.nth(1).inner_text()
    assert lapsed.nth(1).get_by_text("was ML-").count() == 1
    assert lapsed.nth(1).get_by_role("button", name="Check again").count() == 0

    # -- the workbook with the Changes sheet ------------------------------------------------
    with page.expect_download() as download:
        changes.get_by_role("button", name="Export Excel with the Changes sheet").click()
    path = tmp_path / "changes.xlsx"
    download.value.save_as(path)
    book = openpyxl.load_workbook(path)
    assert book.sheetnames[-3:] == ["Changes", "Review", "Trace"]

    # -- a lapsed line opens in the takeoff, focused ----------------------------------------
    lapsed.nth(0).get_by_role("button", name="Check again").click()
    page.wait_for_function("() => state.tab === 'takeoff'")
    focused = page.locator("#main tr.focus")
    focused.wait_for()
    assert focused.count() == 1 and "Hall" in focused.inner_text()

    # -- an estimate's baseline, block by block ---------------------------------------------
    a = project("E2E baseline block A", BLOCK_A)
    b = project("E2E baseline block B", BLOCK_B)
    body = {
        "info": {"name_of_work": "E2E baseline campus"},
        "blocks": [{"id": i, "name": f"Block {i}", "project": p} for i, p in (("A", a), ("B", b))],
    }
    eid = _send(server, "/api/estimates", "POST", body)["meta"]["id"]
    page.goto(f"{server}/#/e/{eid}/changes")
    baselines = panel("Baselines")
    baselines.locator("label.field", has_text="Label").locator("input").fill("Estimate tender")
    baselines.get_by_role("button", name="Freeze a baseline").click()
    panel("Changes since 'Estimate tender'").get_by_text("No item changed.").wait_for()
    # Block B's B-R2 grows from 2500 to 3000 long.
    model = BLOCK_B.model_dump(mode="json", exclude_none=True)
    model["rooms"][1]["length_mm"] = 3000
    assert _send(server, f"/api/projects/{b}/model", "PUT", model)["problems"] == []
    page.reload()
    panel("Baselines").get_by_role("button", name="Compare").click()
    changes = panel("Changes since 'Estimate tender'")
    item = changes.locator("table.change-items tr[data-item='2'][data-block='B']")
    item.wait_for()
    # 2.5 x 2.0 = 5.000 -> 3.0 x 2.0 = 6.000: +1.000.
    assert cell(item, "difference") == "1.000"
    line = changes.locator("table.change-lines tbody tr")
    assert line.count() == 1
    line.get_by_role("link", name=re.compile(r"^ML-")).click()
    page.wait_for_function(f"() => state.pid === {json.dumps(b)} && state.tab === 'takeoff'")
    page.locator("#main tr.focus").wait_for()
    assert errors == []


def test_drawing_revisions_journey(server, browser, tmp_path):
    """Upload Rev 1, apply to GF with finishes, freeze baseline, then upload Rev 2 with a moved
    and widened room and a lost edit: settings and edits carry over, lost edits are surfaced and
    removed, re-apply keeps finishes via overlap matching and jumps straight to baseline diff."""
    from tests.test_revisions import build_two_room_floor

    pid = _send(server, "/api/projects", "POST", {"name": "E2E drawing revisions"})["id"]
    rev1 = build_two_room_floor(tmp_path / "rev1.pdf", title="GF REV 1")

    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    page.on("dialog", lambda d: d.accept())

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    page.goto(f"{server}/#/p/{pid}/drawings")
    page.locator("input[type=file]").first.set_input_files(str(rev1))
    page.get_by_role("button", name="Upload and read").click()
    page.get_by_role("heading", name="Rooms found (2)").wait_for(timeout=60000)

    did = page.evaluate("state.drawingId")
    ex1 = _api(server, f"/api/projects/{pid}/drawings/{did}")["extraction"]
    annexe = next(s for s in ex1["geometry"]["spaces"] if s["name"] is None)
    _send(
        server,
        f"/api/projects/{pid}/drawings/{did}/edits",
        "POST",
        {"action": "name_space", "at": [list(annexe["point"])], "name": "ANNEXE"},
    )
    _send(server, f"/api/projects/{pid}/drawings/{did}/apply", "POST", {"level": "GF"})
    model = _api(server, f"/api/projects/{pid}")["model"]
    model["levels"] = [
        {"id": "GF", "name": "Ground", "plaster_height_mm": 3000, "brick_height_mm": 2800}
    ]
    for r in model["rooms"]:
        r["finishes"] = {"flooring": "vitrified"}
    model["boq_items"] = [
        {
            "code": "1",
            "description": "Vitrified flooring",
            "unit": "Sqm",
            "calculator": "flooring",
            "finish": "vitrified",
        }
    ]
    _send(server, f"/api/projects/{pid}/model", "PUT", model)
    res1 = _send(server, f"/api/projects/{pid}/takeoff", "POST", {})
    marks = [ln["fingerprint"] for it in res1["items"] for ln in it["lines"]]
    _send(server, f"/api/projects/{pid}/review", "POST", {"fingerprints": marks})
    _send(server, f"/api/projects/{pid}/baselines", "POST", {"label": "Rev 1"})

    # Reload drawing, upload Rev 2 (wider shifted HALL, ANNEXE dropped -> E1 no longer applies).
    page.reload()
    rev2 = build_two_room_floor(
        tmp_path / "rev2.pdf",
        hall_x1_mm=4300,
        hall_shift_mm=150,
        with_annexe=False,
        title="GF REV 2",
    )
    rev_panel = panel("Revision (1)")
    rev_panel.wait_for(timeout=30000)
    rev_panel.locator("input[type=file]").set_input_files(str(rev2))
    rev_panel.locator("input[placeholder^='e.g. Rev 2']").fill("Widened hall")
    rev_panel.get_by_role("button", name="Upload revision").click()

    rev2_panel = panel("Revision (2)")
    rev2_panel.wait_for(timeout=60000)
    rev2_panel.get_by_text("1 edit(s) no longer apply on this revision:").wait_for()
    rev2_panel.get_by_text("E1: 1 space(s) named ANNEXE (0 of 1)").wait_for()
    rev2_panel.get_by_text("Earlier revisions (1)").click()
    rev2_panel.get_by_text("rev1.pdf").wait_for()

    # Remove the stale edit, re-apply to GF (accepting replace), and jump to Changes.
    edits = panel("Edits on the drawing (1)")
    edits.get_by_role("button", name="Remove").click()
    panel("Edits on the drawing (0)").wait_for(timeout=30000)

    use = panel("Use in the model")
    use.get_by_role("button", name="Apply to model").click()
    answer(page)  # replace the level's entries read from the drawing
    use.get_by_role("button", name="Compare on Changes tab").wait_for(timeout=30000)
    use.get_by_role("button", name="Compare on Changes tab").click()
    page.wait_for_function("() => state.tab === 'changes'")
    panel("Changes since 'Rev 1'").get_by_text("Verifications lapsed: 2.").wait_for(timeout=30000)

    # Confirm the widened/shifted HALL kept its vitrified finish via overlap matching.
    after_model = _api(server, f"/api/projects/{pid}")["model"]
    assert len(after_model["rooms"]) == 1
    assert after_model["rooms"][0]["finishes"] == {"flooring": "vitrified"}
    # The single 409 log is the deliberate replace-confirmation check on re-applying GF.
    assert len(errors) == 1 and "409 (Conflict)" in errors[0], errors


def test_progress_and_deviation_journey(server, browser, tmp_path):
    """End-to-end M7d journey: 2 blocks + Agreement + Extra item + Charges -> Progress bills
    (RA-1, RA-2 copying from RA-1, over-executed qty) -> Original T.S. import + Adjustment ->
    Run deviation -> check server figures -> Export Excel with Comparative & Revised sheets."""
    import openpyxl

    from tests.test_app_estimate import BLOCK_A, BLOCK_B

    def project(name, model):
        created = _send(server, "/api/projects", "POST", {"name": name})
        pid = created["id"]
        _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))
        return pid

    a = project("E2E Dev Block A", BLOCK_A)
    b = project("E2E Dev Block B", BLOCK_B)
    est = _send(
        server,
        "/api/estimates",
        "POST",
        {
            "info": {"name_of_work": "E2E Deviation Campus"},
            "blocks": [
                {"id": "A", "name": "Hostel", "project": a},
                {"id": "B", "name": "Canteen", "project": b},
            ],
            "agreement": [
                {"code": "1", "description": "Flooring", "unit": "Sqm", "qty": "40", "rate": "20"}
            ],
            "charges": {
                "agreement": [{"name": "GST", "percent": "18", "base": "total", "citation": "Tax"}],
                "extra": [],
            },
        },
    )
    eid = est["meta"]["id"]

    # Build an Original T.S. xlsx sheet alongside Agreement columns to prove selective import.
    ts_xlsx = tmp_path / "orig_ts.xlsx"
    wb_ts = openpyxl.Workbook()
    ws_ts = wb_ts.active
    ws_ts.title = "Orig"
    ws_ts.append(
        ["Item No.", "Description", "Unit", "Orig T.S. Qty", "Orig T.S. Rate", "Agreement Qty"]
    )
    ws_ts.append(["1", "Flooring", "Sqm", 30, 18, 40])
    wb_ts.save(ts_xlsx)

    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    page.on("dialog", lambda d: d.accept())

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def saved():
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    # 1. Open Progress tab, add RA-1, then RA-2 copying from RA-1 and over-executing item 1.
    page.goto(f"{server}/#/e/{eid}/progress")
    bills = panel("Progress bills (RA bills)")
    bills.wait_for(timeout=30000)
    bills.locator("label.field", has_text="Bill label").locator("input").fill("RA-1")
    bills.get_by_role("button", name="Add bill").click()
    qty_p = panel("Cumulative quantities up to RA-1 (latest)")
    qty_p.locator("input[data-code='1']").fill("10")
    qty_p.locator("input[data-code='1']").press("Tab")
    saved()

    bills.locator("label.field", has_text="Bill label").locator("input").fill("RA-2")
    bills.get_by_role("button", name="Add bill").click()
    qty2 = panel("Cumulative quantities up to RA-2 (latest)")
    qty2.get_by_role("button", name="Copy quantities from RA-1").click()
    assert qty2.locator("input[data-code='1']").input_value() == "10"
    qty2.locator("input[data-code='1']").fill("50")  # exceeds revised 35.520!
    qty2.locator("input[data-code='1']").press("Tab")
    saved()

    # 2. Switch to Deviation tab, import Original T.S., add Section C rebate, run deviation.
    page.locator("#estimate-tabs a[data-tab=deviation]").click()
    imp = panel("Import Original T.S. from file")
    imp.locator("input[type=file]").set_input_files(str(ts_xlsx))
    imp.get_by_role("button", name="Import ticked Original T.S. items").wait_for(timeout=30000)
    imp.get_by_role("button", name="Import ticked Original T.S. items").click()
    panel("Comparative & Deviation Statement").get_by_text("Original T.S. imported").wait_for()

    adj = panel("Section C adjustments (rebate / lump-sum)")
    adj.locator("label.field", has_text="Description").locator("input").fill("Rebate")
    adj.locator("label.field", has_text="Amount (Rs.)").locator("input").fill("-100")
    adj.get_by_role("button", name="Add adjustment").click()
    saved()

    page.get_by_role("button", name="Run deviation").click()
    summary = panel("Deviation Summary")
    summary.wait_for(timeout=30000)
    table = panel("Comparative & Deviation Table")
    row1 = table.locator("tr[data-item='1']")
    # Revised 35.520, Done 50, To be done -14.480 (flagged warn), Saving 4.480
    assert row1.locator("td[data-col='done-qty']").inner_text().strip() == "50"
    tbd = row1.locator("td[data-col='tbd-qty']")
    assert tbd.inner_text().strip() == "-14.480"
    assert "warn" in (tbd.get_attribute("class") or "")
    assert row1.locator("td[data-col='saving-qty']").inner_text().strip() == "4.480"

    # 3. Export Excel and confirm both M7d sheets exist.
    with page.expect_download() as dl:
        page.get_by_role("button", name="Export Excel (Revised Abstract & Comparative)").click()
    out_xlsx = tmp_path / "e2e_dev.xlsx"
    dl.value.save_as(out_xlsx)
    wb = openpyxl.load_workbook(out_xlsx, read_only=True)
    assert "Comparative Statement" in wb.sheetnames
    assert "Revised Abstract" in wb.sheetnames
    assert errors == []


def test_a_running_account_bill_is_made_and_exported(server, browser, tmp_path):
    """The RA bill tab: a bill whose payment is not known says so; the first bill of the work, a
    recovery with its clause and a sum of the bill make the memorandum of payments, worked out by
    the server; a deviation limit names what is beyond it; the workbook has the bill's sheet.
    Item 1: 10 x 20 = 200.00, +18% 36.00 = 236 of an agreement of 40 x 20 = 800 (944 with GST).
    Deposit 2.5% of 236 = 5.90 -> 6; withheld 30: K = 206; to be paid 206 - 6 = 200."""
    import openpyxl

    from tests.test_app_estimate import BLOCK_A, BLOCK_B

    blocks = []
    for block, model in (("A", BLOCK_A), ("B", BLOCK_B)):
        pid = _send(server, "/api/projects", "POST", {"name": f"E2E bill {block}"})["id"]
        _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))
        blocks.append({"id": block, "name": f"Block {block}", "project": pid})
    gst = {"name": "GST", "percent": "18", "base": "total", "citation": "SYNTHETIC"}
    estimate = {
        "info": {"name_of_work": "E2E running bill"},
        "blocks": blocks,
        "agreement": [
            {"code": "1", "description": "Flooring", "unit": "Sqm", "qty": "40", "rate": "20"}
        ],
        "charges": {"agreement": [gst], "extra": []},
        "progress": [{"bill": "RA-1", "date": "2026-12-01", "quantities": {"1": "10"}}],
    }
    eid = _send(server, "/api/estimates", "POST", estimate)["meta"]["id"]
    page, errors = _watched_page(browser)
    page.set_viewport_size({"width": 1280, "height": 900})

    def fill(scope, label, value):
        field = scope.locator("label.field", has_text=label).locator("input")
        field.fill(value)
        field.press("Tab")

    try:
        page.goto(f"{server}/#/e/{eid}/bill")
        make = page.get_by_role("button", name="Make the RA bill")
        make.click()
        memo = page.locator("table.memorandum")
        memo.wait_for()
        net = memo.locator("tr[data-no='8 (c)'] td").nth(2)
        assert net.inner_text() == "not known"
        page.get_by_text("Nothing says what was paid before bill 'RA-1'").wait_for()
        assert memo.locator("tr[data-no='1'] td").nth(2).inner_text() == "236"

        page.get_by_label("RA-1 is the first bill of the work").check()
        kept = page.locator("section.panel", has=page.locator("table.recoveries"))
        fill(kept, "Name", "Security deposit")
        fill(kept, "Per cent", "2.5")
        fill(kept, "Until % of agreement", "2.5")
        fill(kept, "Clause or order", "Synthetic: the clause of a contract, " * 3)
        kept.get_by_role("button", name="Add recovery").click()
        own = page.locator("[data-payments='RA-1']")
        fill(own, "What for", "Test reports awaited")
        fill(own, "Amount (Rs.)", "30")
        own.get_by_role("button", name="Add sum").click()
        own.locator("tr[data-sum] select[data-col=head]").select_option("withheld")
        _saved(page)
        page.get_by_text("changed after this statement was made").wait_for()
        page.evaluate(  # the longest of each list
            """() => document.querySelectorAll('.recoveries select, .bill-sums select').forEach(
              (s) => {
                s.dataset.was = s.value;
                s.value = [...s.options].some((o) => o.value === 'gross') ? 'gross' : 'other';
              })"""
        )
        bad = _unreadable(page)
        page.evaluate(
            "() => document.querySelectorAll('select[data-was]').forEach((s) => "
            "{ s.value = s.dataset.was; })"
        )
        assert not bad, bad

        make.click()
        memo.wait_for()
        assert net.inner_text() == "200"
        assert memo.locator("tr[data-no='6'] td").nth(2).inner_text() == "206"
        assert memo.get_by_text("Rupees Two Hundred only").count() == 1
        deposit = page.locator("tr[data-recovered='Security deposit'] td[data-col=amount]")
        assert deposit.inner_text() == "6"

        # What was passed goes with the recovery's name when that is changed.
        fill(page.locator("[data-passed='RA-1']"), "Up-to-date payment", "200")
        fill(page.locator("[data-passed='RA-1']"), "Withheld and not released", "30")
        fill(page.locator("[data-passed='RA-1']"), "Security deposit, recovered", "6")
        name = page.locator("tr[data-recovery] input[data-col=name]")
        name.fill("Deposit")
        name.press("Tab")
        _saved(page)
        stored = _api(server, f"/api/estimates/{eid}")["estimate"]["progress"][0]["as_passed"]
        assert stored["recovered_to_date"] == {"Deposit": "6"}
        assert (stored["paid_to_date"], stored["withheld_to_date"]) == ("200", "30")

        # A bill put before it: it cannot be the first any more, and that can be said here.
        page.evaluate(
            "() => { state.estimateDraft.progress.unshift({ bill: 'RA-0', quantities: {} }); }"
        )
        page.locator("#estimate-tabs a[data-tab=charges]").click()
        page.locator("#estimate-tabs a[data-tab=bill]").click()
        page.get_by_label("RA-1 is the first bill of the work").uncheck()
        page.get_by_label("RA-0 is the first bill of the work").wait_for(state="attached")
        _saved(page)
        stored = _api(server, f"/api/estimates/{eid}")["estimate"]["progress"]
        assert [b.get("first", False) for b in stored] == [False, False]

        page.locator("#estimate-tabs a[data-tab=deviation]").click()
        limits = page.locator("section.panel", has=page.locator("table.deviation-limits"))
        fill(limits, "For", "Building work")
        fill(limits, "Per cent", "0")
        fill(limits, "Clause", "Synthetic clause 12.2")
        limits.get_by_role("button", name="Add limit").click()
        _saved(page)
        with page.expect_download() as download:
            page.get_by_role("button", name="Export Excel").click()
        download.value.save_as(tmp_path / "bill.xlsx")
        book = openpyxl.load_workbook(tmp_path / "bill.xlsx", data_only=True)
        words = [c.value for c in book["RA Bill"]["C"] if isinstance(c.value, str)]
        assert "Memorandum of payments" in words
        assert errors == []
    finally:
        page.close()


def test_materials_consumption_journey(server, browser, tmp_path):
    """End-to-end M7e journey: open Materials tab -> add Bricks (Nos -> Thousand / 1000) and
    Sand -> seed BOQ items -> enter cited coefficients -> Run materials consumption -> verify
    server totals and block breakdowns -> Export Excel with Materials Consumption sheet."""
    import openpyxl

    from tests.test_app_estimate import BLOCK_A, BLOCK_B

    def project(name, model):
        created = _send(server, "/api/projects", "POST", {"name": name})
        pid = created["id"]
        _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))
        return pid

    a = project("E2E Mat Block A", BLOCK_A)
    b = project("E2E Mat Block B", BLOCK_B)
    est = _send(
        server,
        "/api/estimates",
        "POST",
        {
            "info": {"name_of_work": "E2E Materials Campus"},
            "blocks": [
                {"id": "A", "name": "Hostel", "project": a},
                {"id": "B", "name": "Canteen", "project": b},
            ],
        },
    )
    eid = est["meta"]["id"]

    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    page.on("dialog", lambda d: d.accept())

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def saved():
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    page.goto(f"{server}/#/e/{eid}/materials")
    mats_panel = panel("Materials tracked")
    mats_panel.wait_for(timeout=30000)
    mats_panel.get_by_role("textbox", name="ID", exact=True).fill("bricks")
    mats_panel.get_by_role("textbox", name="Name", exact=True).fill("Bricks")
    mats_panel.get_by_role("textbox", name="Unit", exact=True).fill("Nos")
    mats_panel.get_by_role("textbox", name="Report unit", exact=True).fill("Thousand")
    mats_panel.get_by_role("textbox", name="Divisor", exact=True).fill("1000")
    mats_panel.get_by_role("textbox", name="Citation", exact=True).fill("CPWD DAR")
    mats_panel.get_by_role("button", name="Add material").click()
    saved()

    row_bricks = mats_panel.locator("tr[data-mat='bricks']")
    row_bricks.locator("input").nth(5).fill("0")  # decimals = 0
    row_bricks.locator("input").nth(6).fill("3")  # display_decimals = 3
    row_bricks.locator("input").nth(6).press("Tab")
    saved()

    rules_panel = panel("Item consumption coefficients")
    rules_panel.get_by_role("button", name="Seed measured & agreement BOQ items").click()
    item1 = rules_panel.locator("tr[data-code='1']")
    item1.wait_for(timeout=30000)
    item1.locator("input[data-mat='bricks']").fill("52")
    item1.locator("input[title*='Required source']").fill("CPWD DAR")
    item1.locator("input[title*='Required source']").press("Tab")
    saved()

    page.get_by_role("button", name="Run materials consumption").click()
    totals = panel("Material Totals — All Blocks")
    totals.wait_for(timeout=30000)
    # 35.520 * 52 = 1847 Nos -> 1.847 Thousand
    row_tot = totals.locator("tr[data-mat-total='bricks']")
    assert "1847" in row_tot.inner_text()
    assert "1.847" in row_tot.inner_text()

    with page.expect_download() as dl:
        page.get_by_role("button", name="Export Excel (Materials Consumption)").click()
    out_xlsx = tmp_path / "e2e_cons.xlsx"
    dl.value.save_as(out_xlsx)
    assert "Materials Consumption" in openpyxl.load_workbook(out_xlsx, read_only=True).sheetnames
    assert errors == []


def test_template_profile_picker_export_journey(server, browser, tmp_path):
    """Selecting PWD Sign-Off & Lakh Draft from the template picker exports workbooks with
    Sr. No. headings, Indian grouping, sign-off blocks, and the profile banner."""
    from tests.test_app_estimate import BLOCK_A

    created = _send(server, "/api/projects", "POST", {"name": "E2E Profile Block"})
    pid = created["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", BLOCK_A.model_dump(mode="json"))
    est = _send(
        server,
        "/api/estimates",
        "POST",
        {
            "info": {"name_of_work": "E2E Profile Estimate"},
            "blocks": [{"id": "A", "name": "Main", "project": pid}],
        },
    )
    eid = est["meta"]["id"]

    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)

    page.goto(f"{server}/#/p/{pid}/takeoff")
    sel = page.locator("select.profile-select")
    sel.wait_for(timeout=30000)
    sel.select_option("pwd_signoff_lakh")
    page.get_by_role("button", name="Export Excel…").click()
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download Excel").click()
    proj_xlsx = tmp_path / "e2e_prof_proj.xlsx"
    dl.value.save_as(proj_xlsx)
    proj_wb = openpyxl.load_workbook(proj_xlsx, data_only=True)
    meas_vals = [v for row in proj_wb["Measurement"].iter_rows(values_only=True) for v in row if v]
    assert "Sr. No." in meas_vals
    assert "Sign-off" in meas_vals

    # Selected profile stays picked when exporting from an estimate tab too.
    page.goto(f"{server}/#/e/{eid}/abstract")
    # The estimate's own view: the takeoff's picker is the same select until it has loaded.
    page.get_by_role("button", name="Run estimate").wait_for(timeout=30000)
    est_sel = page.locator("select.profile-select")
    assert est_sel.input_value() == "pwd_signoff_lakh"
    with page.expect_download() as dl2:
        page.get_by_role("button", name="Export Excel", exact=True).click()
    est_xlsx = tmp_path / "e2e_prof_est.xlsx"
    dl2.value.save_as(est_xlsx)
    est_wb = openpyxl.load_workbook(est_xlsx, data_only=True)
    sum_vals = [v for row in est_wb["Summary"].iter_rows(values_only=True) for v in row if v]
    assert any("pwd_signoff_lakh: DRAFT_UNCONFIRMED" in str(v) for v in sum_vals)
    assert errors == []


def test_external_gables_steps_and_paint_journey(server, browser, tmp_path):
    """Add external_plaster and external_paint BOQ items, enter an external face with steps
    and a gable peak on the Walls tab, run takeoff and export Excel with exact engine totals."""
    from tests.helpers import item, make_model

    model = make_model(
        items=[
            item("92", "external_plaster", finish="ext"),
            item("93", "external_paint", finish="apex"),
        ]
    )
    created = _send(server, "/api/projects", "POST", {"name": "E2E External Gable"})
    pid = created["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))

    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    def saved():
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    page.goto(f"{server}/#/p/{pid}/walls")
    faces = panel("External faces")
    faces.wait_for(timeout=30000)
    faces.get_by_role("button", name="Add external face").click()
    face_row = faces.locator("tbody tr").first
    face_inputs = face_row.locator("[data-col]")
    face_inputs.nth(2).fill("West gable facade")  # Description
    face_inputs.nth(3).fill("10000")  # Length (mm)
    face_inputs.nth(6).fill("ext")  # Finish (plaster)
    face_inputs.nth(7).fill("apex")  # Paint finish
    face_inputs.nth(7).press("Tab")
    saved()

    # Reload hash/tab so External face steps & gables refreshes its selector with X1.
    open_tab(page, "boq")
    open_tab(page, "walls")
    shapes = panel("External face steps & gables")
    shapes.wait_for(timeout=30000)

    # Add two steps summing to 10,000 mm: 6.000 x 3.000 (=18.000) + 4.000 x 1.500 (=6.000).
    shapes.get_by_role("button", name="Add step").click()
    steps_tbl = shapes.locator("table.edit").nth(0)
    s1 = steps_tbl.locator("tbody tr").nth(0).locator("input")
    s1.nth(1).fill("6000")
    s1.nth(2).fill("3000")
    shapes.get_by_role("button", name="Add step").click()
    s2 = steps_tbl.locator("tbody tr").nth(1).locator("input")
    s2.nth(1).fill("4000")
    s2.nth(2).fill("1500")
    s2.nth(2).press("Tab")
    saved()

    # Add a gable peak: 0.5 x 6.000 x 1.000 = 3.000 -> total 18 + 6 + 3 = 27.000 Sqm each.
    shapes.get_by_role("button", name="Add gable").click()
    gables_tbl = shapes.locator("table.edit").nth(1)
    g1 = gables_tbl.locator("tbody tr").nth(0).locator("input")
    g1.nth(1).fill("6000")
    g1.nth(2).fill("1000")
    g1.nth(2).press("Tab")
    saved()

    open_tab(page, "takeoff")
    page.get_by_role("button", name="Run takeoff").click()
    page.get_by_text("27.000").first.wait_for(timeout=30000)
    # Both external_plaster (92) and external_paint (93) measure 27.000 Sqm cleanly.
    res = _api(server, f"/api/projects/{pid}/takeoff", "POST")
    totals = {i["code"]: i["total"] for i in res["items"]}
    assert totals == {"92": "27.000", "93": "27.000"}
    assert [i["code"] for i in res["issues"]] == ["RULESET_UNCONFIRMED"]

    page.get_by_role("button", name="Export Excel…").click()
    with page.expect_download() as dl:
        page.get_by_role("button", name="Download Excel").click()
    out_xlsx = tmp_path / "e2e_ext.xlsx"
    dl.value.save_as(out_xlsx)
    assert "Measurement" in openpyxl.load_workbook(out_xlsx, read_only=True).sheetnames
    assert errors == []


def test_elevation_proposals_review_journey(server, browser, tmp_path):
    """Upload a CAD elevation PDF, switch to elevation reading, inspect proposed bays/gables,
    explicitly apply them to an existing external face, and verify exact external quantities."""
    from tests.helpers import item, make_model
    from tests.test_elevation import _build_stepped_gable_elevation_pdf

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
    )
    created = _send(server, "/api/projects", "POST", {"name": "E2E Elevation Review"})
    pid = created["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))

    elev_pdf = _build_stepped_gable_elevation_pdf(tmp_path / "north_elev.pdf")
    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)

    def panel(heading: str):
        return page.locator("section.panel").filter(
            has=page.get_by_role("heading", name=heading, exact=True)
        )

    page.goto(f"{server}/#/p/{pid}/drawings")
    drawings = panel("Drawings")
    drawings.wait_for(timeout=30000)
    drawings.locator("input[type=file]").set_input_files(str(elev_pdf))
    drawings.get_by_role("button", name="Upload and read").click()
    drawings.locator("a", has_text="north_elev.pdf").wait_for(timeout=30000)
    drawings.locator("a", has_text="north_elev.pdf").click()

    kind_panel = panel("Kind of drawing")
    kind_panel.get_by_text("looks like a elevation drawing").wait_for(timeout=30000)
    kind_panel.locator("select").select_option("elevation")
    kind_panel.get_by_role("button", name="Read as this kind").click()

    proposals = panel("Elevation proposals (review before applying)")
    proposals.wait_for(timeout=30000)
    assert proposals.locator("select.elev-target-face").input_value() == "GF-X1"
    proposals.get_by_role("button", name="Apply selected proposals").click()
    proposals.get_by_text("Applied 2 step(s)").wait_for(timeout=30000)
    proposals.get_by_text("Applied 1 gable peak(s)").wait_for(timeout=30000)

    open_tab(page, "takeoff")
    page.get_by_role("button", name="Run takeoff").click()
    page.get_by_text("29.700").first.wait_for(timeout=30000)
    res = _api(server, f"/api/projects/{pid}/takeoff", "POST")
    assert {i["code"]: i["total"] for i in res["items"]} == {"92": "29.700", "93": "29.700"}
    assert errors == []


def test_about_page_lists_the_licences(server, browser):
    """The top bar's About link opens BuildMetric's notice and the licences of the packages it
    runs on; each package's licence texts open as plain text (M10a)."""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    page.goto(f"{server}/#/")
    page.locator("#about-link").click()
    about = page.locator("section.panel").filter(
        has=page.get_by_role("heading", name="About BuildMetric", exact=True)
    )
    about.wait_for(timeout=30000)
    assert "All rights reserved." in about.inner_text()
    row = about.locator("tr", has=page.get_by_role("link", name="pymupdf", exact=True))
    assert "AGPL-3.0-only OR LicenseRef-Artifex-Commercial" in row.inner_text()
    href = row.get_by_role("link", name="Licence texts").get_attribute("href")
    assert href == "/api/about/licences/pymupdf"
    assert page.locator("#about-link").get_attribute("class") == "settings-link active"
    page.close()
    assert errors == []


def test_sign_in_roles_and_users(signin_server, browser):
    """Sign-in required (M10e): the sign-in screen (About open before it), an owner who gives
    two people one project of two, an estimator who sees only it and cannot verify, and a
    reviewer who verifies a line, recorded under their login."""
    base = signin_server
    context = browser.new_context(viewport={"width": 1500, "height": 950})
    page = context.new_page()
    errors: list[str] = []
    # The answers this journey asks for: 401 (a wrong password), 404 (a project not given, as one
    # that does not exist) and 403 (a page the role may not open).
    refused: list[str] = []

    def console(m):
        if m.type != "error":
            return
        if "Failed to load resource" in m.text and any(n in m.text for n in ("401", "403", "404")):
            refused.append(m.text)
        else:
            errors.append(f"console: {m.text}")

    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", console)
    page.on("dialog", lambda d: errors.append(f"dialog: {d.message}") or d.accept())

    def heading(name):
        return page.get_by_role("heading", name=name, exact=True)

    def sign_in(login, password=E2E_PASSWORD):
        page.locator("input[name=login]").fill(login)
        page.locator("input[name=password]").fill(password)
        page.locator("form.signin button[type=submit]").click()

    def sign_out():
        page.locator("#signout-link").click()
        heading("Sign in").wait_for()

    page.goto(f"{base}/")
    heading("Sign in").wait_for(timeout=30000)
    for hidden in ("#user-badge", "#users-link", "#settings-link", "#account-link", "#tabs"):
        assert not page.locator(hidden).is_visible(), hidden
    page.locator("#about-link").click()  # the notices open before signing in
    heading("About BuildMetric").wait_for()
    page.get_by_role("link", name="About BuildMetric and its licences").count()
    page.goto(f"{base}/#/")
    heading("Sign in").wait_for()
    sign_in("olive", "not the password at all")
    page.get_by_text("The login or the password is wrong.").wait_for()

    # -- the owner: two projects, a new user, one project given to two people -------------------
    sign_in("olive")
    page.locator("#user-badge", has_text="Olive Synthetic · owner").wait_for()
    assert page.locator("#users-link").is_visible() and page.locator("#settings-link").is_visible()
    page.locator("input[placeholder^='e.g.']").fill("Synthetic open block")
    page.get_by_role("button", name="Create").click()
    open_tab(page, "drawings")
    page.get_by_text("Upload a vector PDF").wait_for()
    pid = re.search(r"#/p/([^/]+)/", page.url).group(1)
    api = context.request  # the browser's cookies: signed in as the owner
    model = api.get(f"{base}/api/projects/{pid}").json()["model"]
    model.update(
        levels=[{"id": "GF", "name": "Ground"}],
        boq_items=[
            {
                "code": "1",
                "description": "Synthetic item",
                "unit": "Nos",
                "calculator": "manual",
                "extra_lines": [{"description": "Synthetic line", "nos": 2, "level": "GF"}],
            }
        ],
    )
    assert api.put(f"{base}/api/projects/{pid}/model", data=model).ok
    hidden = api.post(f"{base}/api/projects", data={"name": "Synthetic hidden block"}).json()

    page.locator("#users-link").click()
    users = page.locator("section.panel").filter(has=heading("Users"))
    users.wait_for()
    add = page.locator("section.panel").filter(has=heading("Add a user"))
    add.locator("input[name=new-login]").fill("kiran")
    add.locator("input[name=new-name]").fill("Kiran Synthetic")
    add.locator("select[name=new-role]").select_option("reviewer")
    add.locator("input[name=new-password]").fill(E2E_PASSWORD)
    add.get_by_role("button", name="Add user").click()
    page.locator("tr[data-login=kiran]").wait_for()
    for login in ("esha", "ravi"):
        row = page.locator(f"tr[data-login={login}]")
        row.locator("summary").click()
        row.locator(f"input[data-id='{pid}']").check()
        row.get_by_role("button", name="Save access").click()
        page.locator(f"tr[data-login={login}] summary", has_text="1 project(s)").wait_for()
    activity = page.locator("section.panel").filter(has=heading("Sign-ins and changes"))
    assert "access given" in activity.inner_text() and "sign-in failed" in activity.inner_text()
    sign_out()

    # -- the estimator: only the project given, no Verify buttons ------------------------------
    sign_in("esha")
    page.locator("#user-badge", has_text="Esha Synthetic · estimator").wait_for()
    assert not page.locator("#users-link").is_visible()
    assert not page.locator("#settings-link").is_visible()
    projects = page.locator("section.panel").filter(has=heading("Projects"))
    projects.get_by_text("Synthetic open block").wait_for()
    assert "Synthetic hidden block" not in projects.inner_text()
    assert heading("New project").is_visible()
    page.goto(f"{base}/#/p/{pid}/takeoff")
    page.locator("tr.clickable", has_text="Synthetic item").click()
    page.get_by_text("Synthetic line").wait_for()
    assert page.get_by_role("button", name="Verify ticked").count() == 0
    page.goto(f"{base}/#/p/{hidden['id']}/project")
    page.get_by_text(f"not found: project {hidden['id']}").wait_for()
    page.goto(f"{base}/#/")
    sign_out()

    # -- the reviewer: no New project; verifies the line --------------------------------------
    sign_in("ravi")
    page.locator("#user-badge", has_text="Ravi Synthetic · reviewer").wait_for()
    page.locator("section.panel").filter(has=heading("Projects")).wait_for()
    assert heading("New project").count() == 0 and heading("New estimate").count() == 0
    page.goto(f"{base}/#/p/{pid}/takeoff")
    page.locator("tr.clickable", has_text="Synthetic item").click()
    line = page.locator("tr:not(.sub)", has_text="Synthetic line")
    line.locator("input[type=checkbox]").check()
    page.get_by_role("button", name="Verify ticked").click()
    line.get_by_text("ravi").wait_for()
    assert "VERIFIED" in line.inner_text()
    page.goto(f"{base}/#/users")
    page.get_by_text("Your role (reviewer) cannot manage users.").wait_for()
    page.goto(f"{base}/#/p/{pid}/history")
    page.get_by_role("cell", name="lines verified").wait_for()
    history = page.locator("section.panel").filter(has=heading("Activity"))
    assert "ravi" in history.inner_text() and "olive" in history.inner_text()
    context.close()
    assert errors == []
    statuses = [re.search(r"status of (\d+)", r).group(1) for r in refused]
    assert statuses == ["401", "404", "403", "403"]  # Users asks for its users and activity


def test_demo_banner_csp_and_disabled_ai(tmp_path_factory, tmp_path, browser):
    """Demo banner (M10f-1): rendered as plain text (script tags never run) on sign-in and on the
    drawings upload panel, strict CSP reports zero violations, and AI controls stay disabled."""
    data = tmp_path_factory.mktemp("demo-e2e")
    banner = "Demo server — <script>window.__xss=1</script> upload synthetic drawings only"
    app = create_app(data, auth=True, max_upload_mb=5, demo_banner=banner, ai_enabled=False)
    app.state.accounts.add_user(
        "olive", name="Olive Demo", role="owner", password=E2E_PASSWORD, by="(bootstrap)"
    )
    gen = _serving(app)
    base = next(gen)
    context = browser.new_context(viewport={"width": 1400, "height": 900})
    page = context.new_page()
    try:
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
        page.on(
            "console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None
        )

        page.goto(f"{base}/#/")
        bar = page.locator("#demo-banner")
        bar.wait_for(timeout=30000)
        assert banner in bar.inner_text()
        assert page.evaluate("() => window.__xss || null") is None

        page.locator("form.signin input[name=login]").fill("olive")
        page.locator("form.signin input[name=password]").fill(E2E_PASSWORD)
        page.locator("form.signin button[type=submit]").click()
        page.locator("#user-badge", has_text="Olive Demo · owner").wait_for(timeout=30000)

        new_proj = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="New project", exact=True)
        )
        new_proj.locator("input").first.fill("Demo Banner Block")
        new_proj.get_by_role("button", name="Create", exact=True).click()
        page.locator("#tabs a[data-stage=drawings]").wait_for(timeout=30000)
        open_tab(page, "drawings")

        drawings = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Drawings", exact=True)
        )
        drawings.wait_for(timeout=30000)
        assert banner in drawings.locator(".demo-note").inner_text()
        assert "Max upload size: 5 MB" in drawings.inner_text()

        page.goto(f"{base}/#/settings")
        settings_panel = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Settings", exact=True)
        )
        settings_panel.get_by_text("The AI helper is turned off on this server.").wait_for()
        assert settings_panel.get_by_role("button", name="Save").is_disabled()

        # Demo banner must stay visible on the Sign-in screen right after Sign out.
        page.locator("#signout-link").click()
        page.locator("form.signin").wait_for(timeout=30000)
        assert banner in bar.inner_text()
        assert errors == []
    finally:
        context.close()
        gen.close()


def test_assisted_raster_upload_calibrate_and_trace_journey(server, browser, tmp_path):
    """M10i: upload a raster PNG scan, calibrate scale, trace a room visually, apply and run
    takeoff through the browser with zero automatic scan guessing."""
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 500, 380), False)
    pix.clear_with(245)
    scan_png = tmp_path / "raster_plan.png"
    scan_png.write_bytes(pix.tobytes("png"))

    context = browser.new_context(viewport={"width": 1400, "height": 900})
    page = context.new_page()
    try:
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
        page.goto(f"{server}/#/")
        new_proj = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="New project", exact=True)
        )
        new_proj.locator("input").first.fill("E2E Raster Scan")
        new_proj.get_by_role("button", name="Create", exact=True).click()
        page.locator("#tabs a[data-stage=drawings]").wait_for(timeout=30000)
        open_tab(page, "drawings")

        drawings_panel = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Drawings", exact=True)
        )
        drawings_panel.locator("input[type=file]").set_input_files(str(scan_png))
        drawings_panel.get_by_role("button", name="Upload and read", exact=True).click()
        page.locator(".viewer svg").wait_for(timeout=30000)

        # Uncalibrated scan hides draw tools and shows no automatic spaces.
        assert page.locator(".toolbar label", has_text="draw room").count() == 0
        page.get_by_text("Raster drawing", exact=False)

        # Calibrate 1:100 via Scale panel -> draw tools enable on the scan immediately.
        scale_panel = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Scale", exact=True)
        )
        scale_panel.locator("label", has_text="Scale 1 :").locator("input").fill("100")
        scale_panel.get_by_role("button", name="Use this scale", exact=True).click()
        draw_room_toggle = page.locator(".toolbar label", has_text="draw room")
        draw_room_toggle.wait_for(timeout=30000)
        draw_room_toggle.locator("input").check()

        # Click two opposite corners on the scan SVG to trace a room rectangle (scrolled to the
        # top of the window first: both corners must be inside it).
        svg = page.locator(".viewer svg")
        svg.evaluate("el => el.scrollIntoView({ block: 'start' })")
        box = svg.bounding_box()
        assert box is not None
        page.mouse.click(box["x"] + box["width"] * 0.2, box["y"] + box["height"] * 0.25)
        page.mouse.click(box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.65)
        pending = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Add the room drawn", exact=True)
        )
        pending.wait_for(timeout=30000)
        pending.locator("label", has_text="Room name").locator("input").fill("VERANDAH")
        pending.get_by_role("button", name="Add this room", exact=True).click()

        page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Rooms found (1)", exact=True)
        ).wait_for(timeout=30000)

        # Apply the traced room to GF and confirm it lands in the project's Rooms list.
        use_panel = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Use in the model", exact=True)
        )
        use_panel.locator("label", has_text="Level").locator("input").fill("GF")
        use_panel.get_by_role("button", name="Apply to model", exact=True).click()
        use_panel.get_by_text("room group(s) from", exact=False).wait_for(timeout=30000)

        open_tab(page, "rooms")
        page.locator("table input[value='VERANDAH']").wait_for(timeout=30000)
        assert errors == []
    finally:
        context.close()


def test_dependent_panels_live_refresh_and_static_no_cache(browser, server):
    context = browser.new_context()
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    try:
        for script in ("app.js", "js/router.js"):
            res = page.request.get(f"{server}/{script}")
            assert res.ok and res.headers.get("cache-control") == "no-cache"

        page.goto(server)
        new_proj = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="New project", exact=True)
        )
        new_proj.locator("input").first.fill("Live Reactivity Check")
        new_proj.get_by_role("button", name="Create", exact=True).click()
        page.locator("#tabs a[data-stage=more]").wait_for(timeout=30000)
        open_tab(page, "levels")
        page.get_by_role("button", name="Add level", exact=True).click()

        # Rooms: adding a room immediately populates Extra lines for a room on the same tab.
        open_tab(page, "rooms")
        room_lines = page.locator("section.panel", has_text="Extra lines for a room")
        room_lines.get_by_text("Add a room first.").wait_for()
        page.get_by_role("button", name="Add room", exact=True).click()
        room_lines.get_by_role("button", name="Add line", exact=True).wait_for()

        # Walls: adding a wall refreshes bulk count; step updates Shape cell live.
        open_tab(page, "walls")
        bulk_walls = page.locator(
            "section.panel", has_text="Set the height or material of many walls"
        )
        assert "0 of 0 wall(s) match" in bulk_walls.inner_text()
        page.get_by_role("button", name="Add wall", exact=True).click()
        assert "1 of 1 wall(s) match" in bulk_walls.inner_text()
        face_shapes = page.locator("section.panel", has_text="External face steps & gables")
        face_shapes.get_by_text("Add an external face above").wait_for()
        page.get_by_role("button", name="Add external face", exact=True).click()
        face_shapes.get_by_role("button", name="Add step", exact=True).wait_for()
        faces_panel = page.locator("section.panel", has_text="External faces")
        assert "rect" in faces_panel.inner_text()
        face_shapes.get_by_role("button", name="Add step", exact=True).click()
        assert "1 step(s)" in faces_panel.inner_text()

        # Structure: 2nd level for Repeat columns; verify checkbox & Staircase Parts.
        open_tab(page, "levels")
        page.get_by_role("button", name="Add level", exact=True).click()
        open_tab(page, "structure")
        assert not re.search(r"(?m)^\s*null\s*$", page.locator("#main").inner_text())
        repeat_panel = page.locator("section.panel", has_text="Repeat columns to levels")
        assert "No columns yet" in repeat_panel.inner_text()
        page.get_by_role("button", name="Add column", exact=True).click()
        assert repeat_panel.locator("select").input_value() == "L1"
        assert "L1 (1)" in repeat_panel.locator("select option").first.inner_text()
        target_box = repeat_panel.locator("label", has_text="L2").locator("input[type=checkbox]")
        target_box.check()
        cols_panel = page.locator(
            "section.panel", has_text="Height defaults to the level's Storey height"
        )
        cols_panel.locator("table.edit tbody tr td").nth(4).locator("input").fill("3")
        cols_panel.locator("table.edit tbody tr td").nth(4).locator("input").blur()
        assert target_box.is_checked()
        stair_parts = page.locator("section.panel", has_text="Staircase flights and landings")
        assert stair_parts.is_hidden()
        page.get_by_role("button", name="Add staircase", exact=True).click()
        stair_parts.wait_for(state="visible")
        stairs_panel = page.locator(
            "section.panel", has_text="Flights, steps and landings in each staircase"
        )
        assert "0 flight(s), 0 landing(s)" in stairs_panel.inner_text()
        stair_parts.get_by_role("button", name="Add flight", exact=True).click()
        assert "1 flight(s), 0 landing(s)" in stairs_panel.inner_text()

        # Reinforcement: unique Layer option, clean L bar label, Cover retained.
        open_tab(page, "reinforcement")
        members_panel = page.locator("section.panel", has_text="Members")
        members_panel.get_by_role("button", name="Add bars").first.click()
        detail = page.locator("section.panel", has_text="Computed by the engine")
        layer_sel = detail.locator("label.field", has_text="Layer").locator("select option")
        assert layer_sel.all_inner_texts() == ["—", "bottom", "top"]
        detail.locator("button[data-shape=l_bar]").click()
        aria = detail.locator("svg.bar-sketch").get_attribute("aria-label")
        assert aria == "L bar, segments a, b"
        # Test Cover -> immediate Segments toggle WITHOUT blurring Cover first (regression check).
        cover_in = detail.locator("label.field", has_text="Cover (mm)").locator("input")
        cover_in.fill("35")
        seg_sel = detail.locator("label.field", has_text="Segments").locator("select")
        seg_sel.select_option("segments")
        seg_sel.select_option("member")
        assert cover_in.input_value() == "35"

        # BOQ items: adding an item immediately updates Extra measurement lines.
        open_tab(page, "boq")
        item_lines = page.locator("section.panel", has_text="Extra measurement lines")
        item_lines.get_by_text("Add a BOQ item first.").wait_for()
        page.get_by_role("button", name="Add item", exact=True).click()
        item_lines.get_by_role("button", name="Add line", exact=True).wait_for()

        # Mobile header wraps cleanly without overlapping <main>; leaving clears Save.
        page.set_viewport_size({"width": 420, "height": 800})
        page.evaluate("window.scrollTo(0, 0)")
        header_box = page.locator("header.topbar").bounding_box()
        main_box = page.locator("#main").bounding_box()
        assert header_box and main_box
        assert header_box["y"] + header_box["height"] <= main_box["y"] + 1
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.locator("header.topbar a.brand").click()
        page.get_by_role("heading", name="New project", exact=True).wait_for()
        assert page.locator("#save-state").inner_text().strip() == ""

        assert errors == []
    finally:
        context.close()


def test_prepare_with_ai_journey(tmp_path_factory, tmp_path, browser, monkeypatch):
    """Phase 1 of the AI engine with a fake model: allow it for the project, see what would be
    sent, run it, review the proposals (conflicts first), accept, and bring a name into the model
    with its review note."""
    from tests.ai_fakes import FakeClient, plan_answer, synthetic_plan

    app = create_app(tmp_path_factory.mktemp("ai-e2e"))
    gen = _serving(app)
    base = next(gen)
    app.state.ai_model = fake = FakeClient(
        plan=plan_answer(
            [("Z1", "TOILET <b>x</b>"), ("Z2", "PANTRY")],
            [("Q1", "door", "D1"), ("Q2", "window", "W1")],
        )
    )
    context = browser.new_context(viewport={"width": 1400, "height": 950})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))

    def dialog(d):
        if d.type == "alert":
            errors.append(f"alert: {d.message}")
        d.accept()

    page.on("dialog", dialog)
    try:
        page.goto(base + "/")
        page.locator("input[placeholder^='e.g.']").fill("AI synthetic block")
        page.get_by_role("button", name="Create").click()
        open_tab(page, "drawings")
        page.get_by_text("Upload a vector PDF").wait_for()
        plan = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
        page.locator("input[type=file]").first.set_input_files(str(plan))
        page.get_by_role("button", name="Upload and read").click()
        page.get_by_text("Use in the model").wait_for(timeout=60000)

        # Off until allowed: the old helpers say so too.
        open_tab(page, "boq")
        page.get_by_text("AI is not allowed for this project.").wait_for()
        assert page.get_by_role("button", name="Suggest for all items").is_disabled()
        open_tab(page, "prepare")
        page.get_by_text("AI is off for this project: nothing of it is sent.").wait_for()
        page.get_by_text("people may read it").wait_for()
        assert page.get_by_role("button", name="Prepare project").count() == 0
        page.get_by_role("button", name="Allow AI for this project").click()
        page.get_by_text("1 question(s) to the AI at most").wait_for(timeout=30000)
        assert fake.questions == []

        page.get_by_role("button", name="Prepare project").click()
        page.get_by_role("heading", name="Review: 4 to decide").wait_for(timeout=60000)
        rows = page.locator("table.ai-proposals tbody tr")
        assert "O7 is D1" in rows.first.inner_text()  # the conflict first: 750 mm is no D1
        # The drawing's words are shown as text, never as markup.
        assert page.get_by_text("S5 is TOILET <b>x</b>", exact=True).count() == 1
        box = page.locator("svg.ai-crop").first.bounding_box()
        assert box["width"] > 100 and box["height"] > 60

        shot = os.environ.get("BUILDMETRIC_E2E_SHOTS")
        if shot:
            page.screenshot(path=f"{shot}/review.png", full_page=True)

        rows.filter(has_text="O7 is D1").get_by_role("button", name="Reject").click()
        page.get_by_role("heading", name="Review: 3 to decide").wait_for()
        page.get_by_role("button", name="Accept all 2").click()
        answer(page)
        page.get_by_text("2 accepted.").wait_for(timeout=30000)
        rows.filter(has_text="S7 is PANTRY").get_by_role("button", name="Accept").click()
        page.get_by_text("Every proposal is decided.").wait_for(timeout=30000)
        # What is left to ask is worked out again: one opening, the tag that was rejected.
        page.get_by_text("0 space(s) without a name, 1 opening(s) without a tag").wait_for()

        # Applied to a level, the room has its name and what is still to be checked about it.
        page.locator("p.notice a").click()
        page.get_by_text("Use in the model").wait_for(timeout=60000)
        pid = page.url.split("/p/")[1].split("/")[0]
        (entry,) = _api(base, f"/api/projects/{pid}")["meta"]["drawings"]
        assert [e["action"] for e in entry["edits"]] == ["name_space", "tag_opening", "name_space"]
        assert len(fake.questions) == 1
        assert errors == []
    finally:
        context.close()
        gen.close()


def test_prepare_a_scanned_structural_sheet_journey(tmp_path_factory, tmp_path, browser):
    """Phase 2 of the AI engine with a fake model: a scanned structural sheet is not sent until a
    person looked at it for prices; then its footing schedule is found with our grid, read twice,
    and a row accepted goes onto the drawing with what to do next."""
    from tests.ai_fakes import FakeClient
    from tests.drawing_builder import build_foundation_plan, scanned
    from tests.test_ai_scans import SCALE, TABLES
    from tests.test_ai_structure import F1, F2, rows

    app = create_app(tmp_path_factory.mktemp("ai-scan-e2e"))
    gen = _serving(app)
    base = next(gen)
    app.state.ai_model = fake = FakeClient(tables=TABLES, structure=[rows(F1, F2), rows(F1, F2)])
    context = browser.new_context(viewport={"width": 1400, "height": 950})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))

    def dialog(d):  # the page asks in place: a browser dialog is a mistake
        errors.append(f"{d.type}: {d.message}")
        d.accept()

    page.on("dialog", dialog)
    try:
        page.goto(base + "/")
        page.locator("input[placeholder^='e.g.']").fill("AI scanned foundation")
        page.get_by_role("button", name="Create").click()
        open_tab(page, "drawings")
        page.get_by_text("Upload a vector PDF").wait_for()
        scan = scanned(build_foundation_plan(tmp_path / "fdn.pdf"), tmp_path / "scan.pdf", dpi=100)
        page.locator("input[type=file]").first.set_input_files(str(scan))
        page.get_by_role("button", name="Upload and read").click()
        page.locator(".viewer svg").wait_for(timeout=60000)
        pid = page.url.split("/p/")[1].split("/")[0]
        (entry,) = _api(base, f"/api/projects/{pid}")["meta"]["drawings"]
        body = json.dumps({"kind": "structural", "scale": SCALE}).encode()
        request = urllib.request.Request(
            f"{base}/api/projects/{pid}/drawings/{entry['id']}/read",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(request).close()

        page.reload()
        open_tab(page, "prepare")
        page.get_by_role("button", name="Allow AI for this project").click()
        page.get_by_text("Not sent yet: it has no text of its own").wait_for(timeout=30000)
        assert page.get_by_role("button", name="Look at it").count() == 1
        page.get_by_role("button", name="It shows no prices: allow it").click()
        page.locator(".ask").get_by_text("shows no rates or amounts").wait_for()
        answer(page)
        page.get_by_text("The page was looked at for prices.").wait_for(timeout=30000)
        page.get_by_text("9 question(s) to the AI at most").wait_for()
        assert fake.questions == []

        page.get_by_role("button", name="Prepare project").click()
        page.get_by_role("heading", name="Review: 2 to decide").wait_for(timeout=60000)
        assert [q.task for q in fake.questions] == ["tables", "structure", "structure"]
        rows_shown = page.locator("table.ai-proposals tbody tr")
        rows_shown.filter(has_text="F1: footing").get_by_role("button", name="Accept").click()
        page.get_by_text("Names, tags, marks and schedule rows are on the drawing now").wait_for(
            timeout=30000
        )
        page.get_by_text("No footing marked F1 is in the model yet").wait_for()
        (entry,) = _api(base, f"/api/projects/{pid}")["meta"]["drawings"]
        assert [r["tag"] for r in entry["ai_rows"]] == ["F1"]
        assert entry["ai_scan"]["revision"] == 1
        assert errors == []
    finally:
        context.close()
        gen.close()


def test_a_plan_with_text_drawn_as_lines_says_why_it_waits(tmp_path_factory, tmp_path, browser):
    """A page with text of its own and rows drawn as lines, which may be prices: the Prepare tab
    says why nothing of it was sent, and asks a person to look at it."""
    from tests.ai_fakes import FakeClient, synthetic_plan
    from tests.test_ai_scans import PRICES, _drawn_as_lines

    app = create_app(tmp_path_factory.mktemp("ai-lines-e2e"))
    gen = _serving(app)
    base = next(gen)
    app.state.ai_model = fake = FakeClient()
    page, errors = _watched_page(browser)
    try:
        page.goto(base + "/")
        page.locator("input[placeholder^='e.g.']").fill("AI text drawn as lines")
        page.get_by_role("button", name="Create").click()
        open_tab(page, "drawings")
        page.get_by_text("Upload a vector PDF").wait_for()
        with pytest.MonkeyPatch.context() as patch:
            plan = _drawn_as_lines(synthetic_plan(tmp_path / "gf.pdf", patch), PRICES)
        page.locator("input[type=file]").first.set_input_files(str(plan))
        page.get_by_role("button", name="Upload and read").click()
        page.locator(".viewer svg").wait_for(timeout=60000)
        open_tab(page, "prepare")
        page.get_by_role("button", name="Allow AI for this project").click()
        row = page.locator("tr", has_text="Room names and door/window tags")
        row.get_by_text("look like text drawn as lines, which could not be read here").wait_for(
            timeout=30000
        )
        row.get_by_text("cannot check it for rates and amounts").wait_for()
        row.get_by_role("button", name="Look at it").wait_for()
        row.get_by_role("button", name="It shows no prices: allow it").wait_for()
        assert fake.questions == []
        assert errors == []
    finally:
        page.close()
        gen.close()


def test_check_before_issue_journey(tmp_path_factory, browser):
    """Phase 3 of the AI engine with a fake model: the Check tab lists what BuildMetric's own
    checks find (free, nothing sent), a finding is set aside with a note, the AI's check is
    asked for by a click after what it would send is shown, its doubt comes with code's
    verdict, and a jump opens the item's lines in the Takeoff tab."""
    from tests.ai_fakes import FakeClient
    from tests.test_ai_check import doubt
    from tests.test_estimate import BLOCK_A

    app = create_app(tmp_path_factory.mktemp("check-e2e"))
    gen = _serving(app)
    base = next(gen)
    words = "Skirting of vitrified tiles, 100 mm high"
    app.state.ai_model = fake = FakeClient(
        check_items={
            "doubts": [doubt("1", "calculator", "Skirting", "It reads as skirting.", "skirting")]
        }
    )
    model = BLOCK_A.model_dump(mode="json", exclude_none=True)
    model["boq_items"][0]["description"] = words
    model["rooms"][0]["skirting_height_mm"] = 1000  # a slip of the keyboard: 100 was meant
    pid = _send(base, "/api/projects", "POST", {"name": "E2E check"})["id"]
    assert _send(base, f"/api/projects/{pid}/model", "PUT", model)["problems"] == []

    context = browser.new_context(viewport={"width": 1400, "height": 950})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))

    def dialog(d):  # the page asks in place: a browser dialog is a mistake
        errors.append(f"{d.type}: {d.message}")
        d.accept()

    page.on("dialog", dialog)
    try:
        page.goto(f"{base}/#/p/{pid}/check")
        page.get_by_text("Nothing must be fixed").wait_for(timeout=30000)
        slip = page.locator("tr[data-code=VALUE_UNLIKELY]")
        assert "skirting height 1000 mm is unlikely" in slip.inner_text()
        assert page.locator("tr[data-code=ITEM_WORDS_POINT_ELSEWHERE]").count() == 1
        assert page.locator("tr[data-code=RULESET_UNCONFIRMED]").count() == 1
        page.locator("a", has_text="Allow it on the Prepare tab").wait_for()

        slip.get_by_role("button", name="Set aside…").click()
        question = page.locator(".ask")
        question.get_by_text("Set aside 1 finding(s)?").wait_for()
        question.locator("input").fill("Kept as drawn: a tiled band")
        answer(page)
        page.get_by_text("Set aside (1)").wait_for(timeout=30000)
        found = _api(base, f"/api/projects/{pid}/check")
        (aside,) = [f for f in found["findings"] if f["seen"]]
        assert aside["code"] == "VALUE_UNLIKELY"
        assert aside["seen"]["note"] == "Kept as drawn: a tiled band"

        # The AI is asked only once allowed, and only by a click after the plan is shown.
        page.locator("a", has_text="Allow it on the Prepare tab").click()
        page.get_by_role("button", name="Allow AI for this project").click()
        page.get_by_role("button", name="Withdraw").wait_for(timeout=30000)
        open_tab(page, "check")
        page.get_by_text("1 question(s) to the AI at most").wait_for(timeout=30000)
        page.get_by_text("quantities and line statuses BuildMetric computed").first.wait_for()
        assert fake.questions == []

        page.get_by_role("button", name="Check with AI").click()
        doubt_row = page.locator("tr[data-code=AI_ITEM]")
        doubt_row.wait_for(timeout=60000)
        assert "Item 1: It reads as skirting." in doubt_row.inner_text()
        assert doubt_row.get_by_text("AI · checked").count() == 1  # the words say skirting too
        assert [q.task for q in fake.questions] == ["check_items"]
        sent = fake.sent("check_items")
        assert '"quantity": "11.520"' in sent  # 1 x 3.600 x 3.200, as BuildMetric computed it

        shot = os.environ.get("BUILDMETRIC_E2E_SHOTS")
        if shot:
            page.screenshot(path=f"{shot}/check.png", full_page=True)

        doubt_row.get_by_role("button", name="Item 1").click()
        page.get_by_text("▾ 1", exact=True).wait_for(timeout=30000)
        assert page.url.endswith(f"/p/{pid}/takeoff")
        assert errors == []
    finally:
        context.close()
        gen.close()


def test_copilot_journey(tmp_path_factory, browser):
    """Phase 4 of the AI engine with a fake model: the Copilot drawer answers from BuildMetric's
    data with cites that open the line, stays open across the tabs, and a change it proposes
    changes nothing until Apply is clicked, then keeps its lines NEEDS_REVIEW."""
    from tests.ai_fakes import FakeClient
    from tests.test_estimate import BLOCK_A

    app = create_app(tmp_path_factory.mktemp("copilot-e2e"))
    gen = _serving(app)
    base = next(gen)
    change = {"op": "set", "collection": "rooms", "target": "A-R1", "field": "length_mm"}
    app.state.ai_model = fake = FakeClient(
        copilot=[
            {
                "answer": "ML-00001 is room A-R1: 1 x 3.6 x 3.2 = 11.520 sqm.",
                "cites": ["ML-00001", "A-R1"],
            },
            {"answer": "Proposed below.", "changes": [{**change, "value": "3700"}]},
            {"answer": "I have proposed it.", "changes": [{**change, "field": "colour"}]},
        ]
    )
    model = BLOCK_A.model_dump(mode="json", exclude_none=True)
    pid = _send(base, "/api/projects", "POST", {"name": "E2E copilot"})["id"]
    assert _send(base, f"/api/projects/{pid}/model", "PUT", model)["problems"] == []
    _send(base, f"/api/projects/{pid}/ai/consent", "PUT", {"allowed": True})

    context = browser.new_context(viewport={"width": 1500, "height": 950})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    page.on("dialog", lambda d: (errors.append(f"dialog: {d.message}"), d.accept()))
    try:
        page.goto(f"{base}/#/p/{pid}/project")
        page.locator("#copilot-toggle").click()
        drawer = page.locator("#copilot")
        drawer.get_by_text("Ask about this project in plain words").wait_for(timeout=30000)
        assert fake.questions == []  # opening it sends nothing
        drawer.locator("textarea").fill(
            "How was ML-00001 worked out on GF with room dimensions, height, and summary please?"
        )
        drawer.get_by_role("button", name="Ask").click()
        drawer.get_by_text("ML-00001 is room A-R1").wait_for(timeout=30000)
        assert "Sent:" in drawer.inner_text() and "1 request(s)" in drawer.inner_text()
        assert '"quantity":"11.520"' in fake.sent("copilot")
        # Long conversation titles must not push the header Close button off-screen.
        close_box = drawer.get_by_title("Close").bounding_box()
        assert close_box is not None and close_box["x"] + close_box["width"] <= 1500

        drawer.get_by_role("button", name="ML-00001", exact=True).click()
        page.wait_for_url(f"**/p/{pid}/takeoff", timeout=30000)
        assert drawer.is_visible()  # the drawer stays open across the tabs

        drawer.locator("textarea").fill("Make A-R1 3700 long")
        drawer.get_by_role("button", name="Ask").click()
        proposed = drawer.locator("[data-change]")
        proposed.wait_for(timeout=30000)
        assert "Room A-R1: length 3600 mm -> 3700 mm" in proposed.inner_text()
        room = _api(base, f"/api/projects/{pid}")["model"]["rooms"][0]
        assert room["length_mm"] == 3600  # proposed, not applied

        shot = os.environ.get("BUILDMETRIC_E2E_SHOTS")
        if shot:
            page.screenshot(path=f"{shot}/copilot.png", full_page=True)

        proposed.get_by_role("button", name="Apply").click()
        drawer.get_by_text("1 applied.").wait_for(timeout=30000)
        room = _api(base, f"/api/projects/{pid}")["model"]["rooms"][0]
        assert room["length_mm"] == 3700
        assert room["review_note"].startswith("Changed through the copilot: length 3700 mm")
        result = _api(base, f"/api/projects/{pid}/takeoff", "POST")
        line = result["items"][0]["lines"][0]
        # 1 x 3.7 x 3.2 = 11.840 sqm, by the engine; NEEDS_REVIEW until the note is cleared.
        assert line["quantity"] == "11.840" and line["status"] == "NEEDS_REVIEW"
        assert fake.asked("copilot") == 2 and fake.asked("copilot_more") == 0

        # The answer says it is proposed; BuildMetric did not take it, and says so beside it.
        drawer.locator("textarea").fill("Paint A-R1 red")
        drawer.get_by_role("button", name="Ask").click()
        refused = drawer.locator("[data-not-proposed]")
        refused.wait_for(timeout=30000)
        assert "no change is proposed" in refused.inner_text()
        assert "rooms have no field 'colour'" in refused.inner_text()
        drawer.get_by_title("Close").click()
        assert not drawer.is_visible()
        assert errors == []
    finally:
        context.close()
        gen.close()


def test_consultant_memory_and_estimate_readiness_journey(tmp_path_factory, browser):
    """Phase 5 of the AI engine: what one checked project teaches is remembered for a consultant
    on its Prepare tab, proposed on the next project once a person chooses that consultant, and
    applied only when accepted, with review notes; the estimate's Readiness tab shows every block
    and starts nothing a block does not allow. Nothing reaches a network."""
    from tests.ai_fakes import FakeClient
    from tests.test_estimate import BLOCK_B

    app = create_app(tmp_path_factory.mktemp("memory-e2e"))
    gen = _serving(app)
    base = next(gen)
    app.state.ai_model = fake = FakeClient()
    model = BLOCK_B.model_dump(mode="json", exclude_none=True)
    first = _send(base, "/api/projects", "POST", {"name": "E2E hostel one"})["id"]
    assert _send(base, f"/api/projects/{first}/model", "PUT", model)["problems"] == []
    second = _send(base, "/api/projects", "POST", {"name": "E2E hostel two"})["id"]
    for r in model["rooms"]:
        r["finishes"] = {}
    for item in model["boq_items"]:
        item.pop("calculator"), item.pop("finish", None)
    _send(base, f"/api/projects/{second}/model", "PUT", model)
    _send(base, f"/api/projects/{second}/ai/consent", "PUT", {"allowed": True})
    eid = _send(
        base,
        "/api/estimates",
        "POST",
        {
            "info": {"name_of_work": "E2E campus"},
            "blocks": [
                {"id": "ONE", "name": "One", "project": first},
                {"id": "TWO", "name": "Two", "project": second},
            ],
        },
    )["meta"]["id"]

    context = browser.new_context(viewport={"width": 1500, "height": 950})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    # The page asks in place (M13): a browser dialog would be an error.
    page.on("dialog", lambda d: (errors.append(f"dialog: {d.message}"), d.accept()))
    try:
        page.goto(f"{base}/#/p/{first}/prepare")
        teach = page.locator("details.memory-teach")
        teach.locator("summary").click()
        teach.get_by_text("Rooms named STORE: flooring: kota").wait_for(timeout=30000)
        teach.get_by_label("New consultant's name").fill("E2E Architects")
        teach.get_by_role("button", name="Remember ticked").click()
        page.get_by_text("for E2E Architects.").wait_for(timeout=30000)

        page.goto(f"{base}/#/")
        page.locator("[data-consultant]").get_by_text("E2E Architects").click()
        page.wait_for_url("**/#/memory/c-*", timeout=30000)
        page.get_by_text("Room finishes and heights, by room name (2)").wait_for(timeout=30000)
        assert "E2E hostel one" in page.inner_text("#main")

        (consultant,) = _api(base, "/api/memory")
        page.goto(f"{base}/#/p/{second}/prepare")
        page.get_by_label("Consultant of this project").select_option(value=consultant["id"])
        page.get_by_role("button", name="Use", exact=True).click()
        recalls = page.locator(".memory-recalls")
        recalls.wait_for(timeout=30000)
        found = _api(base, f"/api/projects/{second}/memory")["recalls"]
        n = len([r for r in found if r["status"] == "proposed"])
        assert n == 4  # the floorings of Room and Store, the calculators of items 1 and 2
        recalls.get_by_text(f"Proposed from memory: {n}").wait_for(timeout=30000)
        assert _api(base, f"/api/projects/{second}")["model"]["rooms"][1]["finishes"] == {}

        # M13: the Rooms tab's finish grid shows memory's floorings in grey, not set; the
        # column's are accepted together (by the server, with the memory's review note).
        open_tab(page, "rooms")
        grid = page.locator("table.finish-grid")
        cell = grid.locator("tr[data-room=Store] td[data-calc=flooring]")
        cell.locator(".proposed").get_by_text("memory: kota").wait_for(timeout=30000)
        assert cell.locator("select").input_value() == ""
        grid.locator("button[data-accept=flooring]").click()
        page.locator(".toast").get_by_text("flooring: 2 proposal(s) accepted").wait_for()
        open_tab(page, "prepare")
        n = 2  # the calculators of items 1 and 2 are left
        recalls.get_by_text(f"Proposed from memory: {n}").wait_for(timeout=30000)
        shot = os.environ.get("BUILDMETRIC_E2E_SHOTS")
        if shot:
            page.screenshot(path=f"{shot}/memory.png", full_page=True)
        recalls.get_by_role("button", name=f"Accept all {n}").click()
        answer(page)
        page.get_by_text(f"{n} accepted.").wait_for(timeout=30000)
        stored = _api(base, f"/api/projects/{second}")["model"]
        store_room = next(r for r in stored["rooms"] if r["name"] == "Store")
        assert store_room["finishes"] == {"flooring": "kota"}
        assert store_room["review_note"].startswith("From the consultant memory (E2E Architects)")
        assert {i["calculator"] for i in stored["boq_items"]} == {"flooring"}
        result = _api(base, f"/api/projects/{second}/takeoff", "POST")
        assert {ln["status"] for i in result["items"] for ln in i["lines"]} == {"NEEDS_REVIEW"}

        page.goto(f"{base}/#/e/{eid}/readiness")
        table = page.locator("table.readiness")
        table.locator("tr[data-block='TWO']").wait_for(timeout=30000)
        assert "E2E Architects" in table.locator("tr[data-block='ONE']").inner_text()
        page.get_by_role("button", name="Prepare every block").click()
        page.get_by_text("Nothing started.").wait_for(timeout=30000)
        if shot:
            page.screenshot(path=f"{shot}/readiness.png", full_page=True)
        warned = page.locator(".notice + ul").inner_text()
        assert "Block ONE: AI is not allowed for its project" in warned
        assert "Block TWO: There is nothing for the AI to read" in warned  # memory answered it
        assert fake.questions == []
        assert errors == []
    finally:
        context.close()
        gen.close()


def test_stale_drawing_fetch_after_tab_switch_does_not_404(server, browser, tmp_path):
    """Switching off the Drawings tab while a drawing response is still in flight must drop the
    stale view instead of building an <image href=".../drawings/null/page.png"> request."""
    context = browser.new_context(viewport={"width": 1400, "height": 950})
    page = context.new_page()
    errors: list[str] = []
    requests: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    page.on("request", lambda r: requests.append(r.url))
    try:
        page.goto(server + "/")
        page.locator("input[placeholder^='e.g.']").fill("Stale render race")
        page.get_by_role("button", name="Create").click()
        open_tab(page, "drawings")
        page.get_by_text("Upload a vector PDF").wait_for()
        plan = build_floor_plan(tmp_path / "floor.pdf")
        page.locator("input[type=file]").first.set_input_files(str(plan))
        page.get_by_role("button", name="Upload and read").click()
        page.locator(".viewer svg").wait_for(timeout=60000)

        drawing_id = page.url.split("/drawings/")[1].split("/")[0]
        held = []

        def hold_drawing(route):
            held.append(route)

        page.route(f"**/drawings/{drawing_id}", hold_drawing)
        page.reload()
        deadline = time.monotonic() + 10.0
        while not held and time.monotonic() < deadline:
            page.wait_for_timeout(20)
        assert held, "expected GET /drawings/<id> after reload"

        open_tab(page, "rooms")
        page.get_by_role("heading", name="Rooms").wait_for(timeout=30000)

        held.pop(0).continue_()
        page.wait_for_timeout(200)
        page.unroute(f"**/drawings/{drawing_id}")

        assert not any("/drawings/null" in u for u in requests)
        assert errors == []
    finally:
        context.close()


def test_prepare_inline_apply_finishes_guide_and_check_ask_copilot_journey(
    tmp_path_factory, tmp_path, browser, monkeypatch
):
    """Workflow improvements end-to-end: inline Apply to level right in Prepare, in-Prepare
    room finishes panel, #project-guide next-step strip, and Ask Copilot on Check findings."""
    from tests.ai_fakes import FakeClient, plan_answer, synthetic_plan

    app = create_app(tmp_path_factory.mktemp("workflow-e2e"))
    gen = _serving(app)
    base = next(gen)
    app.state.ai_model = FakeClient(
        plan=plan_answer(
            [("Z1", "TOILET"), ("Z2", "PANTRY")],
            [("Q1", "door", "D3"), ("Q2", "window", "W1")],
        ),
        boq_mapping={
            "items": [
                {
                    "code": "1",
                    "calculator": "flooring",
                    "finish": "tile",
                    "confidence": 0.95,
                    "reason": "Floor tile",
                }
            ]
        },
        room_finishes={
            "rooms": [
                {
                    "name": n,
                    "flooring": "tile",
                    "confidence": 0.9,
                    "reason": "Standard room finish",
                }
                for n in ("CORRIDOR", "OFFICE", "PANTRY", "ROOM", "TOILET")
            ]
        },
        copilot={
            "answer": "Confirm measurement rules on Project and clear AI review notes.",
            "cites": ["RULESET_UNCONFIRMED"],
        },
    )
    context = browser.new_context(viewport={"width": 1440, "height": 950})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    page.on(
        "dialog",
        lambda d: (d.type == "alert" and errors.append(f"alert: {d.message}"), d.accept()),
    )
    try:
        page.goto(base + "/")
        page.locator("input[placeholder^='e.g.']").fill("Workflow UX demo")
        page.get_by_role("button", name="Create").click()
        open_tab(page, "drawings")
        guide = page.locator("#project-guide")
        guide.get_by_text("Next: Upload CAD or PDF drawings").wait_for()

        plan = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
        page.locator("input[type=file]").first.set_input_files(str(plan))
        page.get_by_role("button", name="Upload and read").click()
        page.get_by_text("Use in the model").wait_for(timeout=60000)

        pid = page.url.split("/p/")[1].split("/")[0]
        model = _api(base, f"/api/projects/{pid}")["model"]
        model["levels"] = [{"id": "GF", "name": "Ground Floor", "plaster_height_mm": 3000}]
        model["boq_items"] = [
            {"code": "1", "unit": "Sqm", "description": "Vitrified tile flooring"}
        ]
        _send(base, f"/api/projects/{pid}/model", "PUT", model)
        page.reload()

        open_tab(page, "prepare")
        page.get_by_role("button", name="Allow AI for this project").click()
        page.get_by_role("button", name="Prepare project").click()
        page.get_by_role("heading", name="Review: 5 to decide").wait_for(timeout=60000)
        page.get_by_role("button", name='Accept all 3 "read once"').click()
        answer(page)
        page.get_by_role("heading", name="Review: 2 to decide").wait_for(timeout=30000)
        page.get_by_role("button", name='Accept all 2 "checked"').click()
        answer(page)
        page.get_by_text("Every proposal is decided.").wait_for(timeout=30000)
        page.locator(".apply-inline").wait_for(timeout=30000)

        # Apply updated drawing directly from Prepare's acceptance banner.
        page.locator(".apply-inline").get_by_role("button", name="Apply to level").click()
        page.get_by_text("Applied to GF").wait_for(timeout=30000)

        # Room finishes (AI) panel now appears right inside Prepare; accept suggestions there.
        finishes_panel = page.locator(".panel", has_text="Room finishes (AI)")
        finishes_panel.wait_for(timeout=30000)
        finishes_panel.get_by_role("button", name="Suggest finishes").click()
        finishes_panel.get_by_role("button", name="Accept ticked suggestions").click()
        page.get_by_text("Assigned finishes to").wait_for(timeout=30000)
        # Past the model's own steps, the guide says what the check before issue finds: lines
        # to verify, a rule set to confirm (never "Ready", never "Run Takeoff").
        guide.get_by_text(re.compile(r"^Next before issue: verify \d+ of \d+ line\(s\)")).wait_for(
            timeout=30000
        )
        assert "Ready" not in guide.inner_text()

        # Check tab shows Ask Copilot button and opens Copilot drawer with answer.
        open_tab(page, "check")
        rule_row = page.locator("tr[data-code=RULESET_UNCONFIRMED]")
        rule_row.wait_for(timeout=30000)
        rule_row.get_by_role("button", name="Ask Copilot").click()
        drawer = page.locator("#copilot")
        drawer.get_by_text("Confirm measurement rules on Project").wait_for(timeout=30000)
        assert errors == []
    finally:
        context.close()
        gen.close()


def test_assistant_journey(tmp_path_factory, tmp_path, browser, monkeypatch):
    """The Assistant with a fake model: a new project opens on it; the drawing is uploaded on its
    page, the AI is allowed there, one click reads all there is, and each thing left is asked for
    one at a time (a decision, a room to name on the drawing, finishes, heights) up to the Excel.
    Nothing is sent before the consent, and nothing it does verifies a line."""
    from tests.ai_fakes import FakeClient, plan_answer, synthetic_plan
    from tests.test_assistant import ITEMS, MAPPED

    app = create_app(tmp_path_factory.mktemp("assistant-e2e"))
    gen = _serving(app)
    base = next(gen)
    names = ("CORRIDOR", "OFFICE", "ROOM", "STORE", "TOILET")
    finish = {"flooring": "tile", "wall_plaster": "plaster12", "confidence": 0.9, "reason": "-"}
    app.state.ai_model = fake = FakeClient(
        plan=plan_answer([("Z1", "TOILET")], [("Q1", "door", "D3"), ("Q2", "window", "W1")]),
        boq_mapping=MAPPED,
        room_finishes={"rooms": [{"name": n, **finish} for n in names]},
    )
    context = browser.new_context(viewport={"width": 1366, "height": 900})
    page = context.new_page()
    page.set_default_timeout(20000)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    work = page.locator("#assistant-work")

    def card(title: str):
        """The card asked now, by its title, once the page is done with the one before it."""
        page.wait_for_function(
            "(title) => { const w = document.querySelector('#assistant-work');"
            " return w && !w.inert && w.querySelector('h2')?.textContent.startsWith(title); }",
            arg=title,
        )
        return work.locator("section").first

    try:
        page.goto(base + "/")
        page.locator("input[placeholder^='e.g.']").fill("Assistant demo")
        page.get_by_role("button", name="Create").click()
        page.wait_for_url(re.compile(r"/p/[^/]+/assistant$"))
        pid = page.url.split("/p/")[1].split("/")[0]

        add = card("Add the drawings")
        plan = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
        add.locator("input[type=file]").set_input_files(str(plan))
        add.get_by_role("button", name="Upload and read").click()
        card("Add the BOQ").get_by_role("button", name="Open BOQ items").click()
        page.wait_for_url(re.compile(r"/boq$"))
        model = _api(base, f"/api/projects/{pid}")["model"]
        model["boq_items"] = [{"calculator": "not_measured", **i} for i in ITEMS]
        _send(base, f"/api/projects/{pid}/model", "PUT", model)
        page.reload()
        page.locator("#project-guide").get_by_role(
            "button", name="Go on with the Assistant"
        ).click()

        consent = card("May the AI help with this project?")
        assert "people may read it" in consent.inner_text()
        assert fake.questions == []
        consent.get_by_role("button", name="Allow AI for this project").click()
        read = card("Read the project")
        assert "goes into the model as level GF (the level is added)" in read.inner_text()
        assert fake.questions == []
        read.get_by_role("button", name="Read the project").click()

        # What BuildMetric confirms is accepted together, the rest one by one.
        while True:
            page.wait_for_function(
                "() => { const w = document.querySelector('#assistant-work');"
                " return w && !w.inert && w.querySelector('section[data-kind]'); }"
            )
            now = work.locator("section").first
            kind, key = now.get_attribute("data-kind"), now.get_attribute("data-key")
            if kind not in ("accept_all", "proposal"):
                break
            name = re.compile("^Accept all") if kind == "accept_all" else "Accept"
            now.locator(".assist-actions").get_by_role("button", name=name).click()
            page.wait_for_function(
                "(key) => !document.querySelector(`#assistant-work [data-key='${key}']`)", arg=key
            )

        # The room the AI could not name is asked for, with its place on the drawing.
        ask = card("What is this room?")
        assert ask.locator("svg.ai-crop rect").count() == 1
        ask.get_by_label("Room name").fill("STORE")
        ask.get_by_role("button", name="Name it").click()
        again = card("Put your answers into the model")
        again.get_by_role("button", name="Go on without the AI").click()  # its check: not now
        card("Put your answers into the model").get_by_role(
            "button", name="Put it into the model"
        ).click()

        rooms = card("Finishes of")
        rooms.get_by_role("button", name="Suggest finishes").click()
        rooms.get_by_role("button", name="Accept ticked suggestions").click()

        heights = card("Heights of GF")
        plaster = heights.get_by_label(re.compile("^Plaster height"))
        plaster.fill("30000")  # a zero too many: asked about, not saved unseen
        heights.get_by_label(re.compile("^Brick height")).fill("2700")
        heights.get_by_role("button", name="Save", exact=True).click()
        page.locator(".ask", has_text="30000 mm (usual: 1800 to 12000 mm)").wait_for()
        answer(page, yes=False)
        plaster.fill("3000")
        heights.get_by_role("button", name="Save", exact=True).click()
        page.wait_for_function(
            "() => !document.querySelector('#assistant-work h2')?.textContent.startsWith('Heights')"
        )
        level = _api(base, f"/api/projects/{pid}")["model"]["levels"][0]
        assert (level["plaster_height_mm"], level["brick_height_mm"]) == (3000, 2700)

        # What is left can be opened from the list, or skipped; the Excel is a click away.
        page.locator("summary", has_text="Everything left").click()
        page.locator("li", has_text="value(s) to check and clear").get_by_role(
            "button", name="Do this now"
        ).click()
        notes = page.locator("#assistant-work [data-kind=notes]")
        notes.wait_for()
        first = notes.locator("[data-note]").first
        cleared = first.get_attribute("data-note")
        first.locator("input[type=checkbox]").check()
        notes.get_by_role("button", name=re.compile("clear their notes")).click()
        page.wait_for_function(
            "(id) => !document.querySelector(`#assistant-work [data-note='${id}']`)", arg=cleared
        )
        model = _api(base, f"/api/projects/{pid}")["model"]
        entries = [*model["rooms"], *model["openings"], *model["boq_items"]]
        noted = [e for e in entries if e.get("review_note")]
        assert noted and cleared not in {str(e.get("id") or e.get("code")) for e in noted}

        page.get_by_role("button", name="Get the Excel as it is now…").click()
        page.wait_for_url(re.compile(r"/takeoff$"))
        page.get_by_role("button", name=re.compile("^Download")).first.wait_for()
        ready = _api(base, f"/api/projects/{pid}/assistant")["ready"]["counts"]
        assert ready["lines"] and ready.get("VERIFIED", 0) == 0
        assert errors == []
    finally:
        context.close()
        gen.close()


def test_prepare_apply_row_is_kept_until_it_is_drawn_again(
    tmp_path_factory, tmp_path, browser, monkeypatch
):
    """After proposals are accepted the project is read again, and only then is the row to apply
    the drawing drawn again. On a slow server the old row could be pressed meanwhile: the drawing
    was applied, and "Applied to GF" was written into the row about to be replaced."""
    from tests.ai_fakes import FakeClient, plan_answer, synthetic_plan

    app = create_app(tmp_path_factory.mktemp("prepare-slow"))
    gen = _serving(app)
    base = next(gen)
    app.state.ai_model = FakeClient(
        plan=plan_answer(
            [("Z1", "TOILET"), ("Z2", "PANTRY")],
            [("Q1", "door", "D3"), ("Q2", "window", "W1")],
        ),
        boq_mapping={
            "items": [
                {
                    "code": "1",
                    "calculator": "flooring",
                    "finish": "tile",
                    "confidence": 0.95,
                    "reason": "Floor tile",
                }
            ]
        },
    )
    page, errors = _watched_page(browser)
    page.add_init_script(
        """window.slow = false;
        window.refuse = false;
        window.applied = 0;
        const send = window.fetch;
        window.fetch = async (url, options) => {
          const path = new URL(url, location.href).pathname;
          if (path.endsWith("/apply")) window.applied += 1;
          if (window.refuse && path.endsWith("/ai/decide")) {
            window.refuse = false;
            return new Response('{"detail": "Not now."}', { status: 503 });
          }
          if (window.slow && /^\\/api\\/projects\\/[^/]+$/.test(path)) {
            await new Promise((done) => setTimeout(done, 1500));  // a server far away
          }
          return send(url, options);
        };"""
    )
    row = page.locator(".apply-inline")
    apply = row.get_by_role("button", name="Apply to level")
    accept = page.get_by_role("button", name='Accept all 2 "checked"')
    try:
        page.goto(base + "/")
        page.locator("input[placeholder^='e.g.']").fill("Slow prepare")
        page.get_by_role("button", name="Create").click()
        open_tab(page, "drawings")
        plan = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
        page.locator("input[type=file]").first.set_input_files(str(plan))
        page.get_by_role("button", name="Upload and read").click()
        page.get_by_text("Use in the model").wait_for(timeout=60000)
        pid = page.url.split("/p/")[1].split("/")[0]
        model = _api(base, f"/api/projects/{pid}")["model"]
        model["levels"] = [{"id": "GF", "name": "Ground Floor", "plaster_height_mm": 3000}]
        model["boq_items"] = [
            {"code": "1", "unit": "Sqm", "description": "Vitrified tile flooring"}
        ]
        _send(base, f"/api/projects/{pid}/model", "PUT", model)
        page.reload()

        open_tab(page, "prepare")
        page.get_by_role("button", name="Allow AI for this project").click()
        page.get_by_role("button", name="Prepare project").click()
        page.get_by_role("button", name='Accept all 3 "read once"').click(timeout=60000)
        answer(page)
        apply.wait_for(timeout=30000)

        # Accepting refused: the row is as it was, and can be pressed.
        page.evaluate("window.refuse = true")
        accept.click(timeout=10000)
        answer(page)
        page.locator("#toasts").get_by_text("Not now.").wait_for(timeout=30000)
        apply.click(trial=True, timeout=5000)
        assert len(errors) == 1 and "Not now." in errors.pop()

        # Accepted, the project read again slowly: a press counts on the new row only, and says so.
        page.evaluate("window.slow = true")
        accept.click()
        answer(page)
        page.get_by_text("Every proposal is decided.").wait_for(timeout=30000)
        apply.click()
        row.get_by_text("Applied to GF").wait_for(timeout=15000)
        page.wait_for_timeout(2000)  # longer than the reading that used to replace the row
        assert row.get_by_text("Applied to GF").is_visible()
        assert page.evaluate("window.applied") == 1
        rooms = _api(base, f"/api/projects/{pid}")["model"]["rooms"]
        assert {"TOILET", "PANTRY"} <= {r["name"] for r in rooms}
        assert errors == []
    finally:
        page.close()
        gen.close()


def _office_model(**extra):
    """One office, 3600 x 3200 at a 3000 plaster height: floored (item 1) and plastered (item
    2). Synthetic."""
    from tests.helpers import item, level, make_model, room

    model = {
        "levels": [level()],
        "items": [item("1", "flooring", finish="vit"), item("2", "wall_plaster", finish="cp12")],
        "rooms": [
            room(
                "R1",
                3600,
                3200,
                name="Office",
                finishes={"flooring": "vit", "wall_plaster": "cp12"},
            )
        ],
    }
    for key, values in extra.items():
        model[key] = model.get(key, []) + values
    return make_model(**model)


def _watched_page(browser):
    page = browser.new_page(viewport={"width": 1500, "height": 950})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    page.on(
        "dialog",
        lambda d: (d.type == "alert" and errors.append(f"alert: {d.message}"), d.accept()),
    )
    return page, errors


def test_takeoff_follows_every_save_and_the_guide_follows_the_check(server, browser):
    """M12a: the Takeoff tab never shows quantities of the model before the last save (no Run
    takeoff click needed after an edit), and the next-step guide says "Ready to issue" only
    when the server's check before issue says so: every line verified, the rule set confirmed,
    nothing left to check."""
    pid = _send(server, "/api/projects", "POST", {"name": "E2E stale takeoff"})["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", _office_model().model_dump(mode="json"))
    page, errors = _watched_page(browser)

    def saved():
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    def totals(flooring: str, plaster: str):
        page.locator("tr[data-item='1'] td.total", has_text=flooring).wait_for(timeout=30000)
        page.locator("tr[data-item='2'] td.total", has_text=plaster).wait_for(timeout=30000)

    guide = page.locator("#project-guide")
    try:
        page.goto(f"{server}/#/p/{pid}/takeoff")
        # Flooring 1 x 3.600 x 3.200 = 11.520; plaster 2 x 3.600 x 3.000 = 21.600 plus
        # 2 x 3.200 x 3.000 = 19.200, 40.800.
        totals("11.520", "40.800")
        # 3 lines, none verified, a draft rule set: what is left, never "Ready".
        guide.get_by_text(
            "Next before issue: verify 3 of 3 line(s), confirm the rule set, "
            "look at 2 finding(s) to check"
        ).wait_for(timeout=30000)
        assert "Ready" not in guide.inner_text()

        # The room edited on its tab and saved; the Takeoff tab opened, Run takeoff not clicked.
        open_tab(page, "rooms")
        rooms = page.locator("section.panel", has_text="One row per group of identical rooms")
        cells = rooms.locator("table.edit tbody tr").first.locator("td")
        cells.nth(4).locator("input").fill("4000")  # L (mm)
        cells.nth(4).locator("input").press("Tab")
        rooms.locator("table.edit .more-button").first.click()
        rooms.locator(".details").get_by_label("Plaster ht").fill("2700")
        rooms.locator(".details").get_by_label("Plaster ht").press("Tab")
        saved()
        open_tab(page, "takeoff")
        # Flooring 1 x 4.000 x 3.200 = 12.800; plaster 2 x 4.000 x 2.700 = 21.600 plus
        # 2 x 3.200 x 2.700 = 17.280, 38.880.
        totals("12.800", "38.880")

        # An edit not saved yet when the Takeoff tab opens: saved first, then measured.
        open_tab(page, "rooms")
        cells.nth(4).locator("input").fill("3600")
        cells.nth(4).locator("input").press("Tab")
        open_tab(page, "takeoff")
        # Flooring 1 x 3.600 x 3.200 = 11.520; plaster 2 x 3.600 x 2.700 = 19.440 plus
        # 2 x 3.200 x 2.700 = 17.280, 36.720.
        totals("11.520", "36.720")
        assert _api(server, f"/api/projects/{pid}")["model"]["rooms"][0]["length_mm"] == 3600

        # Every line verified by a person (through the API, as another reviewer would): the guide
        # counts it when the page next asks (any tab opened).
        result = _api(server, f"/api/projects/{pid}/takeoff", "POST")
        fingerprints = [ln["fingerprint"] for it in result["items"] for ln in it["lines"]]
        _send(server, f"/api/projects/{pid}/review", "POST", {"fingerprints": fingerprints})
        open_tab(page, "check")
        guide.get_by_text(
            "Next before issue: confirm the rule set, look at 1 finding(s) to check"
        ).wait_for(timeout=30000)
        assert "Ready" not in guide.inner_text()

        # The rule set confirmed by a named person: now, and only now, ready to issue.
        who = {"confirmed_by": "A. Engineer, EE", "confirmed_on": "2026-12-18", "checked": True}
        _send(server, f"/api/projects/{pid}/ruleset/confirm", "POST", who)
        open_tab(page, "takeoff")
        guide.get_by_text("Ready to issue").wait_for(timeout=30000)
        page.get_by_role("button", name="Export Excel…").click()
        page.get_by_role("heading", name="Ready to issue", exact=True).wait_for()
        page.get_by_text("3 of 3 line(s) verified by a reviewer").wait_for()
        assert page.get_by_role("button", name="Download Excel").is_enabled()

        # An edit after all that: the verifications of the lines measured from the room lapse
        # (all 3), and the guide stops saying "Ready" as soon as the edit is saved.
        open_tab(page, "rooms")
        cells.nth(4).locator("input").fill("3900")
        cells.nth(4).locator("input").press("Tab")
        saved()
        guide.get_by_text(
            "Next before issue: verify 3 of 3 line(s), look at 2 finding(s) to check"
        ).wait_for(timeout=30000)
        assert "Ready" not in guide.inner_text()
        assert errors == []
    finally:
        page.close()


def test_a_size_changed_by_hand_shows_in_its_source_and_stays(server, browser):
    """A size typed over the drawing's shows in the row's Source at once, and applying the
    drawing again from its page keeps it and names it in the notes."""
    pid = _send(server, "/api/samples/project", "POST", {})["id"]
    did = _api(server, f"/api/projects/{pid}")["meta"]["drawings"][0]["id"]
    page, errors = _watched_page(browser)

    def store():
        rooms = page.locator("section.panel", has_text="One row per group of identical rooms")
        return rooms.locator("table.edit tbody tr").nth(4)

    try:
        page.goto(f"{server}/#/p/{pid}/rooms")
        length = store().locator("td").nth(4).locator("input")
        length.wait_for()
        assert length.input_value() == "5700"
        assert store().locator(".by-hand").count() == 0
        length.fill("5500")
        length.press("Tab")
        assert store().locator(".by-hand").inner_text() == "length by hand: 5500 (read 5700)"
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )
        page.goto(f"{server}/#/p/{pid}/drawings/{did}")
        page.get_by_role("button", name="Apply to model").click()
        page.get_by_text("replaces them").first.wait_for(timeout=30000)
        answer(page)
        page.get_by_text(
            "Changed by hand, and kept: GF-STORE-5700x3000: length_mm 5500 (the drawing says 5700)."
        ).wait_for(timeout=60000)
        open_tab(page, "rooms")
        store().locator(".by-hand", has_text="length by hand: 5500 (read 5700)").wait_for()
        # The drawing's value typed in is the drawing's again.
        length = store().locator("td").nth(4).locator("input")
        length.fill("5700")
        length.press("Tab")
        store().locator(".by-hand").wait_for(state="detached")
        # Typed, then clicked elsewhere in the row at once: the Source that grows in between does
        # not move the row from under the click.
        store().locator("td").nth(5).locator("input").fill("2900")
        box = store().locator("td").nth(7).locator("input").bounding_box()
        page.mouse.move(box["x"] + 10, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(200)
        assert store().locator(".by-hand").count() == 0
        page.mouse.up()
        store().locator(".by-hand", has_text="breadth by hand: 2900 (read 3000)").wait_for()
        # The one 409 is the question before applying again.
        assert len(errors) == 1 and "409 (Conflict)" in errors[0], errors
    finally:
        page.close()


def test_deleting_an_applied_drawing_says_what_it_gave_and_the_check_lists_it(server, browser):
    """Audit finding 16: the question counts the entries read from the drawing, and once it is
    deleted the Check tab lists them (they used to lose their places without a word)."""
    pid = _send(server, "/api/samples/project", "POST", {})["id"]
    page, errors = _watched_page(browser)
    try:
        page.goto(f"{server}/#/p/{pid}/drawings")
        row = page.locator("table tr", has=page.get_by_role("button", name="Delete"))
        row.get_by_role("button", name="Delete").click()
        question = page.locator(".ask")
        # 29 entries of the floor and the schedule's six types.
        question.get_by_text("35 entries of the model were read from it (applied to GF)").wait_for()
        question.get_by_text("upload a revision instead").wait_for()
        answer(page, yes=False)
        assert row.count() == 1
        row.get_by_role("button", name="Delete").click()
        answer(page)
        page.wait_for_function("() => window.state.meta.drawings.length === 0")
        open_tab(page, "check")
        page.get_by_text("Entries read from").wait_for(timeout=30000)
        page.get_by_text("29 on GF and 6 type(s)").wait_for()
        assert errors == []
    finally:
        page.close()


def test_takeoff_filters_and_jumps_from_issues_and_findings(server, browser):
    """M12a: the Takeoff tab lists lines by status and items by words, and an issue (or a Check
    finding) about a BOQ item opens that item's lines, marked."""
    from tests.helpers import item, level, room

    model = _office_model(
        levels=[{"id": "FF", "name": "First Floor"}],  # no plaster height: MISSING INFO
        items=[item("3", "skirting", unit="Rmt", finish="nothing-has-it")],
        rooms=[
            room(
                "R2",
                3000,
                3000,
                level="FF",
                name="Store",
                finishes={"flooring": "vit", "wall_plaster": "cp12"},
            )
        ],
    )
    assert [lv.id for lv in model.levels] == [level()["id"], "FF"]
    pid = _send(server, "/api/projects", "POST", {"name": "E2E takeoff filters"})["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))
    page, errors = _watched_page(browser)
    guide = page.locator("#project-guide")
    try:
        page.goto(f"{server}/#/p/{pid}/takeoff")
        # Flooring 11.520 (GF) + 1 x 3.000 x 3.000 = 9.000 (FF) = 20.520; plaster 40.800 on GF,
        # the store's walls MISSING INFO (no plaster height on FF), left out of the total.
        page.locator("tr[data-item='1'] td.total", has_text="20.520").wait_for(timeout=30000)
        # The guide names the height rather than counting a finding.
        guide.get_by_text("Next: Give the plaster height of FF").wait_for(timeout=30000)
        assert "Ready" not in guide.inner_text()

        # MISSING INFO lines only: item 2 opens by itself, with its one such line.
        page.get_by_label("Lines to show").select_option("MISSING_INFO")
        assert page.locator("tr[data-item]").evaluate_all(
            "rows => rows.map(r => r.dataset.item)"
        ) == ["2"]
        page.get_by_text("Showing 1 of 3 item(s), 1 of 5 line(s).").wait_for()
        page.get_by_text("1 of 3 line(s) shown: MISSING INFO.").wait_for()
        sub = page.locator("tr.sub")
        assert sub.locator("tbody tr").count() == 1
        assert "MISSING INFO" in sub.locator("tbody tr").first.inner_text()

        # Items by words; the issues about other items are left out.
        page.get_by_role("button", name="Show everything").click()
        page.get_by_label("Items to show").fill("item 3")
        assert page.locator("tr[data-item]").evaluate_all(
            "rows => rows.map(r => r.dataset.item)"
        ) == ["3"]
        issues = page.locator("section.panel", has_text="Issues (2)")
        assert issues.locator("tr[data-code=ITEM_SELECTS_NOTHING]").count() == 1
        assert issues.locator("tr[data-code=RULESET_UNCONFIRMED]").count() == 1  # no item
        page.get_by_label("Items to show").fill("item 1")
        issues.get_by_text("1 issue(s) about other items are not shown").wait_for()
        assert issues.locator("tr[data-code=ITEM_SELECTS_NOTHING]").count() == 0

        # The issue's jump opens the item it is about, marked; the filters are cleared.
        page.get_by_label("Items to show").fill("")
        issue = issues.locator("tr[data-code=ITEM_SELECTS_NOTHING]")
        issue.get_by_role("button", name="Item 3").click()
        page.locator("tr.focus[data-item='3']").wait_for()
        assert page.get_by_label("Lines to show").input_value() == "all"
        rule = page.locator("tr[data-code=RULESET_UNCONFIRMED]")
        rule.get_by_role("button", name="Open the Project settings tab").click()
        page.wait_for_function("() => state.tab === 'project'")

        # The Check tab's finding about the missing lines opens item 2, and the store's row.
        open_tab(page, "check")
        finding = page.locator("tr[data-code=LINES_MISSING_INFO]")
        finding.get_by_role("button", name="Item 2").click()
        page.locator("tr.focus[data-item='2']").wait_for(timeout=30000)
        assert page.locator("tr[data-item='2'] + tr.sub").count() == 1  # its lines, open
        open_tab(page, "check")
        finding.get_by_role("button", name="Open R2").click()
        page.locator("tr.focus input[value=R2]").wait_for(timeout=30000)
        assert errors == []
    finally:
        page.close()


def test_samples_from_the_home_page_journey(tmp_path_factory, browser):
    """M12b: a new install's home page shows how it works and the sample buttons; the sample
    project opens on its Takeoff measured, the Check lists what is left before issue, and its
    workbook prints as a DRAFT; the sample estimate opens on its Blocks."""
    app = create_app(tmp_path_factory.mktemp("samples-e2e"))
    gen = _serving(app)
    base = next(gen)
    page, errors = _watched_page(browser)
    try:
        page.goto(base + "/")
        howto = page.locator("[data-howto=open]")
        howto.get_by_text("Verify and export").wait_for()
        assert howto.locator("li").count() == 4
        page.locator("[data-empty=projects]").wait_for()
        # The selectors the other journeys use on the home page still find one thing each.
        assert page.locator("input[placeholder^='e.g.']").count() == 1
        assert page.get_by_role("button", name="Create").count() == 1
        assert page.get_by_text("Abstract").count() == 0

        page.get_by_role("button", name="Load sample project").click()
        page.wait_for_url(re.compile(r"/#/p/[^/]+/takeoff$"))
        # As tests/test_samples.py works them out: the ceiling plaster of every room, 89.214;
        # the external plaster, 41.42 x 3.45 = 142.899 less 7.575 of openings, 135.324.
        page.locator("tr[data-item='8'] td.total", has_text="89.214").wait_for(timeout=60000)
        page.locator("tr[data-item='13'] td.total", has_text="135.324").wait_for()
        guide = page.locator("#project-guide")
        guide.get_by_text(re.compile(r"^Next before issue: verify 114 of 114 line\(s\)")).wait_for(
            timeout=30000
        )
        page.get_by_role("button", name="Export Excel…").click()
        page.get_by_role(
            "heading", name="Can be exported, but not ready to issue yet", exact=True
        ).wait_for()
        with page.expect_download() as download:
            page.get_by_role("button", name="Download Excel").click()
        book = openpyxl.load_workbook(io.BytesIO(Path(download.value.path()).read_bytes()))
        header = book["Measurement"].oddHeader.center.text
        assert header.startswith("DRAFT: 114 of 114 line(s) not verified")
        open_tab(page, "check")
        page.get_by_text("114 of 114 line(s) are not verified by a reviewer.").wait_for(
            timeout=30000
        )

        # Home again: the steps folded away, the sample listed; then the sample estimate.
        page.goto(base + "/")
        page.locator("details[data-howto=folded]").wait_for()
        page.locator(".card", has_text="Sample project (synthetic)").wait_for()
        page.get_by_role("button", name="Load sample estimate").click()
        page.wait_for_url(re.compile(r"/#/e/[^/]+/blocks$"))
        for block, name in (("HOSTEL", "Hostel"), ("ANNEXE", "Annexe"), ("FRAME", "Frame")):
            row = page.locator(f"tr[data-block={block}]")
            link = f"Sample estimate - {name} block (synthetic)"
            row.get_by_role("link", name=link).wait_for(timeout=30000)
            row.get_by_text("complete").wait_for()
        assert errors == []
    finally:
        page.close()
        gen.close()


def test_stages_questions_finish_grid_and_undo(server, browser):
    """M13: the tabs in stages keep their addresses; a question is asked in the page (Escape or
    Cancel does nothing); the finish grid sets a finish for every room of a name; Undo last
    change goes back to History's newest version."""
    from tests.helpers import room

    model = _office_model(
        rooms=[room("R2", 3000, 2000, name="Store"), room("R3", 3000, 2000, name="Store")]
    )
    pid = _send(server, "/api/projects", "POST", {"name": "E2E stages"})["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))
    page, errors = _watched_page(browser)
    try:
        # A deep link opens its tab, in its stage; the stage's other tabs are offered beside it.
        page.goto(f"{server}/#/p/{pid}/walls")
        page.get_by_role("heading", name="Walls (brickwork)", exact=True).wait_for()
        assert page.locator("#tabs a[data-stage=model]").get_attribute("aria-current") == "step"
        assert page.locator("#subtabs a[data-tab=walls]").get_attribute("aria-current") == "page"
        assert page.locator("#subtabs a[data-tab=rooms]").is_visible()
        assert page.locator("#subtabs a[data-tab=takeoff]").is_hidden()
        open_tab(page, "check")
        open_tab(page, "takeoff")
        # The Model stage opens the tab of it last open.
        page.locator("#tabs a[data-stage=model]").click()
        page.wait_for_function("() => location.hash.endsWith('/walls')")

        # The finish grid: a row for each room name; a cell sets every room of that name.
        open_tab(page, "rooms")
        grid = page.locator("table.finish-grid")
        store = grid.locator("tr[data-room=Store]")
        store.get_by_text("× 2").wait_for()
        store.get_by_label("flooring of Store").select_option("vit")
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )
        rooms = _api(server, f"/api/projects/{pid}")["model"]["rooms"]
        assert {r["id"]: r.get("finishes", {}).get("flooring") for r in rooms} == {
            "R1": "vit",
            "R2": "vit",
            "R3": "vit",
        }
        assert all(not r.get("review_note") for r in rooms)  # a person's choice: no note

        # A question is asked beside its button; Cancel and Escape leave everything as it is.
        open_tab(page, "history")
        versions = _api(server, f"/api/projects/{pid}/history")
        page.get_by_role("button", name="Restore").first.click()
        question = page.locator(".ask")
        question.get_by_text("Restore the model as it was").wait_for()
        answer(page, yes=False)
        question.wait_for(state="detached")
        page.get_by_role("button", name="Restore").first.click()
        page.keyboard.press("Escape")
        question.wait_for(state="detached")
        assert _api(server, f"/api/projects/{pid}/history") == versions

        # Undo last change: History's newest version, asked first, kept as a version itself.
        newest = versions[0]
        page.locator("#undo-button").click()
        question.get_by_text(f'Undo "{newest["reason"]}"?').wait_for()
        answer(page)
        page.locator(".toast").get_by_text("Undone:").wait_for()
        kept = _api(server, f"/api/projects/{pid}/history/{newest['id']}")
        assert _api(server, f"/api/projects/{pid}")["model"] == kept
        audit = _api(server, f"/api/projects/{pid}/audit")
        assert audit[0]["action"].startswith("undo: back to version")
        assert errors == []
    finally:
        page.close()


def _hold_first(page, url: str, method: str | None = None) -> list:
    """The first request to ``url`` (with ``method``, if one is given) waits until the test lets it
    go; the others go through."""
    held: list = []

    def handle(route):
        if held or method not in (None, route.request.method):
            route.continue_()
        else:
            held.append(route)

    page.route(url, handle)
    return held


def _until_held(page, held: list) -> None:
    deadline = time.monotonic() + 20
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(10)
    assert held, "the request to hold was never made"


def _let_go(page, held: list, **answer) -> None:
    """Answers the held request, then waits until the page has done all it does with the answer."""
    url = held[0].request.url
    with page.expect_response(url):
        if answer:
            held[0].fulfill(**answer)
        else:
            held[0].continue_()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(150)


@pytest.fixture
def two_projects(server):
    """Two projects, each with a room of its own name, and an estimate."""
    ids = []
    for name in ("Alpha", "Beta"):
        pid = _send(server, "/api/projects", "POST", {"name": f"Race {name}"})["id"]
        model = _api(server, f"/api/projects/{pid}")["model"]
        model["levels"] = [{"id": "GF", "name": "Ground floor"}]
        model["rooms"] = [
            {
                "id": "R1",
                "name": f"Room {name}",
                "level": "GF",
                "length_mm": 4000,
                "breadth_mm": 3000,
            }
        ]
        _send(server, f"/api/projects/{pid}/model", "PUT", model)
        ids.append(pid)
    estimate = {
        "info": {"name_of_work": "Race estimate"},
        "blocks": [{"id": "A", "name": "Alpha", "project": ids[0]}],
    }
    eid = _send(server, "/api/estimates", "POST", estimate)["meta"]["id"]
    return (*ids, eid)


@pytest.fixture
def race_page(browser):
    context = browser.new_context()
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    yield page
    context.close()
    assert errors == []


def _goto_hash(page, where: str) -> None:
    page.evaluate("(where) => { location.hash = where; }", where)


def _project_is_open(page, pid: str, name: str, tab: str) -> None:
    """The project, its own model, its tab and its address, on the screen and in the state."""
    assert page.evaluate("[state.pid, state.tab, state.eid]") == [pid, tab, None]
    assert page.evaluate("state.model.rooms.map((r) => r.name)") == [f"Room {name}"]
    assert page.evaluate("location.hash") == f"#/p/{pid}/{tab}"
    assert page.locator("#project-name").text_content() == f"Race {name}"
    assert page.locator(f"#subtabs a[data-tab={tab}].active").is_visible()
    assert page.get_by_text("Something went wrong").count() == 0


@pytest.mark.parametrize("waits_for", ["/api/auth/session", "/api/info", "/api/profiles"])
@pytest.mark.parametrize("start", ["#/", "#/about", "#/e/none/blocks"])
def test_a_link_opened_while_the_page_starts_is_kept(
    server, race_page, two_projects, start, waits_for
):
    """The page starts on one address and waits for the server; another is asked for meanwhile. The
    first call of route(), answered last, must not close the project opened by the second."""
    page, (pid, _, _) = race_page, two_projects
    held = _hold_first(page, f"**{waits_for}")
    page.goto(f"{server}/{start}")
    _until_held(page, held)
    _goto_hash(page, f"#/p/{pid}/rooms")
    page.get_by_role("heading", name="Rooms", exact=True).wait_for()
    _project_is_open(page, pid, "Alpha", "rooms")
    _let_go(page, held)
    _project_is_open(page, pid, "Alpha", "rooms")


def test_the_page_asked_for_last_is_shown_when_answers_come_out_of_order(
    server, race_page, two_projects
):
    page, (alpha, beta, eid) = race_page, two_projects
    rooms = page.get_by_role("heading", name="Rooms", exact=True)

    def start(url: str, first: str) -> list:
        """The page at home, then ``first`` asked for and its request held."""
        page.unroute_all()
        page.goto(f"{server}/#/about")
        page.reload()
        page.get_by_role("heading", name="About BuildMetric").first.wait_for()
        held = _hold_first(page, f"**{url}")
        _goto_hash(page, first)
        _until_held(page, held)
        return held

    # One project, then another: the first one's answer comes last.
    held = start(f"/api/projects/{alpha}", f"#/p/{alpha}/rooms")
    _goto_hash(page, f"#/p/{beta}/rooms")
    rooms.wait_for()
    _let_go(page, held)
    _project_is_open(page, beta, "Beta", "rooms")

    # It comes last and is an error: not the newer page's, so not shown there.
    held = start(f"/api/projects/{alpha}", f"#/p/{alpha}/rooms")
    _goto_hash(page, f"#/p/{beta}/rooms")
    rooms.wait_for()
    _let_go(page, held, body="null")  # not a project: taking it fails
    _project_is_open(page, beta, "Beta", "rooms")

    # Another tab of the project still being read: it is read for that tab.
    held = start(f"/api/projects/{alpha}", f"#/p/{alpha}/rooms")
    _goto_hash(page, f"#/p/{alpha}/walls")
    page.get_by_role("heading", name="Walls (brickwork)").wait_for()
    _let_go(page, held)
    _project_is_open(page, alpha, "Alpha", "walls")

    # An estimate, then a project; a project, then an estimate.
    held = start(f"/api/estimates/{eid}", f"#/e/{eid}/blocks")
    _goto_hash(page, f"#/p/{alpha}/rooms")
    rooms.wait_for()
    _let_go(page, held)
    _project_is_open(page, alpha, "Alpha", "rooms")
    held = start(f"/api/projects/{alpha}", f"#/p/{alpha}/rooms")
    _goto_hash(page, f"#/e/{eid}/charges")
    page.wait_for_function("() => state.tab === 'charges'")
    _let_go(page, held)
    assert page.evaluate("[state.pid, state.model, state.eid]") == [None, None, eid]
    assert page.locator("#project-name").text_content() == "Estimate: Race estimate"

    # A project, then home.
    held = start(f"/api/projects/{alpha}", f"#/p/{alpha}/rooms")
    _goto_hash(page, "#/")
    page.get_by_role("heading", name="New project", exact=True).wait_for()
    _let_go(page, held)
    assert page.evaluate("[state.pid, state.tab, state.model]") == [None, "home", None]
    assert page.locator("#project-name").text_content() == ""


def test_the_open_project_stays_whole_until_the_next_one_is_read(server, race_page, two_projects):
    """While another project is read, the one open keeps its own id beside its own model: nothing
    saved meanwhile goes into the other, and going back needs no reading again."""
    page, (alpha, beta, _) = race_page, two_projects
    page.goto(f"{server}/#/p/{alpha}/rooms")
    page.get_by_role("heading", name="Rooms", exact=True).wait_for()
    held = _hold_first(page, f"**/api/projects/{beta}")
    _goto_hash(page, f"#/p/{beta}/rooms")
    _until_held(page, held)
    # An edit made just before its view was taken away is saved while the other is read.
    page.evaluate("state.model.rooms[0].count = 3; state.dirty = true;")
    page.evaluate("import('/js/saving.js').then((m) => m.flush())")
    _goto_hash(page, f"#/p/{alpha}/walls")
    page.get_by_role("heading", name="Walls (brickwork)").wait_for()
    _let_go(page, held)
    _project_is_open(page, alpha, "Alpha", "walls")
    saved = [_api(server, f"/api/projects/{pid}")["model"]["rooms"][0] for pid in (alpha, beta)]
    assert [(r["name"], r.get("count", 1)) for r in saved] == [("Room Alpha", 3), ("Room Beta", 1)]

    # Read again after a change (loadProject, reloadProject) and answered once another is open:
    # dropped, or its model would be saved into the other project.
    for reading in ("loadProject(state.pid)", "reloadProject()"):
        page.unroute_all()
        _goto_hash(page, f"#/p/{alpha}/rooms")
        page.wait_for_function(f"() => state.pid === '{alpha}' && state.tab === 'rooms'")
        held = _hold_first(page, f"**/api/projects/{alpha}")
        page.evaluate(
            f"import('/js/router.js').then((m) => {{ window.read = m.{reading}; }}).then(() => 0)"
        )
        _until_held(page, held)
        _goto_hash(page, f"#/p/{beta}/rooms")
        page.wait_for_function(f"() => state.pid === '{beta}'")
        _let_go(page, held)
        assert page.evaluate("window.read") is False
        _project_is_open(page, beta, "Beta", "rooms")


def test_an_estimate_opened_again_while_it_is_saved_stays_open(server, race_page, two_projects):
    page, (_, _, eid) = race_page, two_projects
    page.goto(f"{server}/#/e/{eid}/blocks")
    page.wait_for_function("() => state.eid && state.tab === 'blocks'")
    held = _hold_first(page, f"**/api/estimates/{eid}**", "PUT")  # the save on leaving
    # A window come back to asks for a newer version (at most every 1.5 s) at that moment too.
    page.wait_for_timeout(1600)
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.evaluate("state.estimateDraft.info.name_of_work = 'Race estimate, edited'")
    page.evaluate("state.estimateDirty = true")
    _goto_hash(page, "#/")
    _until_held(page, held)
    assert held[0].request.method == "PUT"
    _goto_hash(page, f"#/e/{eid}/charges")
    page.wait_for_function("() => state.tab === 'charges'")
    _let_go(page, held)
    assert page.evaluate("[state.eid, state.tab, state.estimateDirty]") == [eid, "charges", False]
    assert page.evaluate("state.estimateDraft.info.name_of_work") == "Race estimate, edited"
    stored = _api(server, f"/api/estimates/{eid}")["estimate"]
    assert stored["info"]["name_of_work"] == "Race estimate, edited"


def test_account_and_users_routes_explain_when_sign_in_is_off(server, race_page):
    """Hand-typed #/account and #/users show a clear notice (no JS error or 404) when sign-in
    is turned off."""
    for path, heading in (("#/account", "Your account"), ("#/users", "Users")):
        race_page.goto(f"{server}/{path}")
        race_page.get_by_role("heading", name=heading, exact=True).wait_for()
        assert "Sign-in is turned off" in race_page.locator("main").inner_text()
        assert "Back to Home" in race_page.locator("main").inner_text()
        race_page.get_by_role("link", name="Back to Home").click()
        race_page.get_by_role("heading", name="New project", exact=True).wait_for()


def test_a_tender_is_imported_and_measured_a_few_items_at_a_time(server, browser, tmp_path):
    """Finding 8: the 60 items of a tender, imported, need no calculator before the takeoff
    runs. Those nobody got to yet are listed as not measured, never as 0, and the workbook is a
    draft; the first item gets its calculator and is measured."""
    pid = _send(server, "/api/projects", "POST", {"name": "E2E tender"})["id"]
    model = _office_model().model_dump(mode="json")
    model["boq_items"] = []
    _send(server, f"/api/projects/{pid}/model", "PUT", model)
    rows = "".join(f"{n},Synthetic item {n},sqm\n" for n in range(1, 61))
    boq = tmp_path / "tender.csv"
    boq.write_text("Item No.,Description,Unit\n" + rows)
    page, errors = _watched_page(browser)
    guide = page.locator("#project-guide")
    total = "tr[data-item='{}'] td.total"
    try:
        page.goto(f"{server}/#/p/{pid}/boq")
        importer = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Import items from the BOQ file", exact=True)
        )
        importer.locator("input[type=file]").set_input_files(str(boq))
        page.get_by_text("60 item(s) found").wait_for()
        page.get_by_role("button", name="Add ticked items").click()
        guide.get_by_text("Choose a calculator for the first BOQ items").wait_for(timeout=30000)
        open_tab(page, "takeoff")
        for code in ("1", "60"):
            page.locator(total.format(code), has_text="not measured").wait_for(timeout=30000)
        assert "0.000" not in page.locator("tr[data-item='1']").inner_text()

        stored = _api(server, f"/api/projects/{pid}")["model"]
        assert {i["calculator"] for i in stored["boq_items"]} == {"not_measured"}
        stored["boq_items"][0].update(calculator="flooring", finish="vit")
        _send(server, f"/api/projects/{pid}/model", "PUT", stored)
        page.reload()
        # Flooring 1 x 3.600 x 3.200 = 11.520; the other 59 wait.
        page.locator(total.format(1), has_text="11.520").wait_for(timeout=30000)
        page.locator(total.format(2), has_text="not measured").wait_for()
        guide.get_by_text("Choose a calculator for 59 of 60 BOQ item(s)").wait_for(timeout=30000)
        page.get_by_role("button", name="Export Excel…").click()
        page.get_by_text("59 BOQ item(s) are not measured").first.wait_for(timeout=30000)
        assert page.get_by_role("heading", name="Ready to issue", exact=True).count() == 0
        assert errors == []
    finally:
        page.close()


def test_a_blank_wall_row_does_not_stop_the_takeoff(server, browser):
    """Finding 8: Add wall, then the Takeoff tab: the rooms and the walls entered are measured,
    and the blank row is named where it is missing, with a jump to it."""
    from tests.helpers import item, wall

    walls = {"walls": [wall("W1", 4000, 230)]}
    brickwork = item("3", "brickwork", unit="Cum", material="brick")
    model = _office_model(**walls, items=[brickwork]).model_dump(mode="json")
    pid = _send(server, "/api/projects", "POST", {"name": "E2E unfinished"})["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", model)
    page, errors = _watched_page(browser)
    try:
        page.goto(f"{server}/#/p/{pid}/walls")
        page.get_by_role("button", name="Add wall", exact=True).click()
        page.locator("#problems summary").get_by_text("not finished in the model").wait_for()
        open_tab(page, "takeoff")
        # Flooring 1 x 3.600 x 3.200 = 11.520; W1 4.000 x 0.230 x 2.800 = 2.576, W2 left out.
        page.locator("tr[data-item='1'] td.total", has_text="11.520").wait_for(timeout=30000)
        walls_row = page.locator("tr[data-item='3']")
        walls_row.locator("td.total", has_text="2.576").wait_for()
        assert "MISSING INFO" in walls_row.inner_text()
        issue = page.locator("ul.issues li, table tr", has_text="ROW_NOT_FINISHED").first
        assert "W2" in issue.inner_text() and "left out of the takeoff" in issue.inner_text()
        issue.get_by_role("button").first.click()
        page.wait_for_function("() => location.hash.endsWith('/walls')")
        page.locator("tr.focus input").first.wait_for()
        assert errors == []
    finally:
        page.close()


def test_a_first_project_is_led_to_its_levels_and_heights(server, browser):
    """A new project says in plain words what to add and where; levels and their heights have a
    tab of their own in the Model stage; the guide asks for a height only when something waits
    for it; the home page says what stays on this computer as it is, with the AI and without."""
    from tests.helpers import item, room

    pid = _send(server, "/api/projects", "POST", {"name": "E2E first steps"})["id"]
    page, errors = _watched_page(browser)
    guide = page.locator("#project-guide")
    problems = page.locator("#problems")
    try:
        # The AI can be allowed on this server: not everything stays here, and the page says so.
        page.goto(server)
        kept = page.locator("p[data-kept=here]")
        kept.get_by_text("Projects are kept on this computer.").wait_for(timeout=30000)
        assert "are sent to Google's Gemini when someone presses an AI button" in kept.inner_text()

        page.goto(f"{server}/#/p/{pid}/rooms")
        page.locator(".levels-first").get_by_text("No level (floor) yet").wait_for(timeout=30000)
        problems.locator("summary").click()
        said = problems.inner_text()
        assert "Levels: add at least one level (floor), with its id and name" in said
        assert "BOQ items: add at least one BOQ item" in said
        assert "validation" not in said and "[0]" not in said
        problems.locator("li", has_text="Levels").get_by_role("button", name="Open").click()
        page.wait_for_function("() => location.hash.endsWith('/levels')")
        assert page.locator("#subtabs a[data-tab=levels]").inner_text() == "Levels & heights"
        page.get_by_role("button", name="Add level", exact=True).click()
        row = page.locator("table.edit tbody tr").first
        row.locator("td").nth(0).locator("input").fill("GF")
        row.locator("td").nth(0).locator("input").press("Tab")
        problems.locator("li", has_text="Level 1 (GF), name: not filled in").wait_for()
        row.locator("td").nth(1).locator("input").fill("Ground floor")
        row.locator("td").nth(1).locator("input").press("Tab")
        problems.locator("li", has_text="Level 1").wait_for(state="detached")

        # Flooring needs no height: the guide does not ask for one. Wall plaster does.
        model = _api(server, f"/api/projects/{pid}")["model"]
        model["rooms"] = [room("R1", 3600, 3200, finishes={"flooring": "vit"})]
        model["boq_items"] = [item("1", "flooring", finish="vit")]
        _send(server, f"/api/projects/{pid}/model", "PUT", model)
        page.reload()
        guide.locator("span").first.wait_for(timeout=30000)
        assert "height of GF" not in guide.inner_text()
        model["rooms"][0]["finishes"]["wall_plaster"] = "p"
        model["boq_items"].append(item("2", "wall_plaster", finish="p"))
        _send(server, f"/api/projects/{pid}/model", "PUT", model)
        page.goto(f"{server}/#/p/{pid}/takeoff")
        page.reload()
        guide.get_by_text("Next: Give the plaster height of GF").wait_for(timeout=30000)
        guide.get_by_role("button", name="Open Levels & heights").click()
        height = page.locator("table.edit tbody tr").first.locator("td").nth(2).locator("input")
        height.fill("3000")
        height.press("Tab")
        guide.get_by_text("Give the plaster height").wait_for(state="detached", timeout=30000)
        assert errors == []
    finally:
        page.close()


def test_a_finished_floor_is_repeated_on_others_from_the_levels_tab(server, browser):
    """One floor entered and finished, then copied: what is copied is shown first, a level that is
    not empty is asked about, and Undo takes the whole back."""
    pid = _send(server, "/api/samples/project", "POST", {})["id"]
    page, errors = _watched_page(browser)
    question, toast = page.locator(".ask"), page.locator(".toast")
    panel = page.locator(".repeat-floor")
    look = panel.locator(".repeat-look")
    rows = page.locator("table.edit").first.locator("tbody tr:not(.detail)")
    model = lambda: _api(server, f"/api/projects/{pid}")["model"]  # noqa: E731

    def on(level):
        keys = ("rooms", "openings", "walls", "external_faces")
        return sum(e["level"] == level for key in keys for e in model()[key])

    try:
        page.goto(f"{server}/#/p/{pid}/levels")
        rows.first.wait_for(timeout=30000)
        # The floors after GF are proposed, to be changed as they are called here.
        new = panel.locator(".new-floor")
        assert new.locator("[data-new=id]").input_value() == "FF"
        assert new.locator("[data-new=name]").input_value() == "First Floor"
        panel.get_by_role("button", name="Add a new level").click()
        assert new.nth(1).locator("[data-new=id]").input_value() == "SF"
        show = panel.get_by_role("button", name="Show what is copied")
        show.click()
        look.get_by_text("Copied to each: 6 rooms, 12 openings, 10 walls").wait_for()
        assert "recorded as applied to the new floors too" in look.inner_text()
        assert [lv["id"] for lv in model()["levels"]] == ["GF"]  # nothing is copied yet

        # Another choice: what was shown is not what would be done any more.
        new.nth(1).locator("[data-new=id]").fill("F 2")
        assert look.inner_text() == ""
        show.click()
        toast.get_by_text("'F 2' cannot be a level's id").wait_for()
        new.nth(1).locator("[data-new=id]").fill("2F")
        show.click()
        look.get_by_role("button", name="Repeat GF on FF, 2F").click()
        toast.get_by_text("GF is repeated on FF, 2F").wait_for()
        assert rows.count() == 3
        assert [r.locator("[data-col=id]").input_value() for r in rows.all()] == ["GF", "FF", "2F"]
        assert [on(lv) for lv in ("GF", "FF", "2F")] == [29, 29, 29]
        assert _api(server, f"/api/projects/{pid}")["problems"] == []

        # One change: Undo takes both floors back at once, and Undo again brings them back.
        for left in (1, 3):
            page.locator("#undo-button").click()
            answer(page)
            page.wait_for_function(f"() => window.state.model.levels.length === {left}")
            assert [on(lv) for lv in ("GF", "FF", "2F")] == [29, *[29 * (left == 3)] * 2]

        # The row of a copy says what it was copied from.
        open_tab(page, "rooms")
        copied = page.locator(".copied")
        copied.first.wait_for()
        assert copied.count() == 12
        assert copied.first.inner_text() == "copy of GF"
        assert "a copy of GF-BEDROOM-3600x3200" in copied.first.get_attribute("title")

        # Repeated again on a floor that has entries: asked first; "no" changes nothing.
        page.goto(f"{server}/#/p/{pid}/levels")
        there = panel.get_by_role("group", name="On these levels")
        there.get_by_text("2F (29 entries)").click()
        assert [box.is_checked() for box in there.locator("input").all()] == [False, True]
        there.get_by_text("2F (29 entries)").click()
        there.locator("[data-id=FF]").check()
        show.click()
        look.get_by_text("is not empty: 6 rooms").wait_for()
        before = model()
        look.get_by_role("button", name="Repeat GF on FF").click()
        question.get_by_text("FF is not empty: 6 rooms").wait_for()
        answer(page, yes=False)
        assert model() == before
        look.get_by_role("button", name="Repeat GF on FF").click()
        answer(page)
        toast.get_by_text("GF is repeated on FF.").wait_for()
        assert on("FF") == 29

        # The one id refused: the server's 400, and the message shown for it.
        assert [e for e in errors if "status of 400" not in e and "'F 2' cannot" not in e] == []
        assert len(errors) == 2
    finally:
        page.close()


def test_a_level_renamed_or_deleted_in_its_row_never_leaves_its_floor_behind(server, browser):
    """Typing another id in the levels table used to leave the floor's 29 entries on a level that
    was not there any more. Now what goes along is said first; nothing changes until it is
    answered, an id that cannot be goes back, and Undo takes the whole rename back."""
    pid = _send(server, "/api/samples/project", "POST", {})["id"]
    page, errors = _watched_page(browser)
    question, toast = page.locator(".ask"), page.locator(".toast")
    rows = page.locator("table.edit").first.locator("tbody tr:not(.detail)")
    ids = rows.locator("[data-col=id]")
    model = lambda: _api(server, f"/api/projects/{pid}")["model"]  # noqa: E731
    before = model()

    def levels_of(model):
        return {e["level"] for key in ("rooms", "openings", "walls") for e in model[key]}

    try:
        page.goto(f"{server}/#/p/{pid}/levels")
        ids.first.wait_for(timeout=30000)
        assert "29" in rows.first.inner_text()  # what is on it, in its row

        # Asked first, saying what goes along. Cancel: the cell is as it was, nothing is saved.
        ids.first.fill("1F")
        ids.first.press("Enter")
        question.get_by_text("Rename GF to 1F: 29 entries").wait_for()
        answer(page, yes=False)
        question.wait_for(state="detached")
        assert ids.first.input_value() == "GF"
        assert model() == before

        # An id that cannot be is said and goes back.
        for wrong, said in (("", "needs an id"), ("First floor", "letters, digits")):
            ids.first.fill(wrong)
            ids.first.press("Tab")
            toast.get_by_text(said).wait_for()
            assert ids.first.input_value() == "GF"
        assert question.count() == 0

        # A level nothing is on yet: typed as any other cell, no question.
        page.get_by_role("button", name="Add level", exact=True).click()
        ids.nth(1).fill("gf")
        ids.nth(1).press("Tab")
        toast.get_by_text("GF is already the id of another level").wait_for()
        ids.nth(1).fill("RF")
        ids.nth(1).press("Tab")
        rows.nth(1).locator("[data-col=name]").fill("Roof")
        rows.nth(1).locator("[data-col=name]").press("Tab")
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )
        assert question.count() == 0
        assert [lv["id"] for lv in model()["levels"]] == ["GF", "RF"]

        # Yes: everything on it is on the new id, here and in the project.
        ids.first.fill("1F")
        ids.first.press("Enter")
        question.get_by_text("Rename GF to 1F: 29 entries").wait_for()
        answer(page)
        toast.get_by_text("GF is 1F now").wait_for()
        assert ids.first.input_value() == "1F" and "29" in rows.first.inner_text()
        assert levels_of(model()) == {"1F"}
        assert _api(server, f"/api/projects/{pid}")["problems"] == []
        page.locator("#undo-button").click()
        question.get_by_text('Undo "level renamed gf to 1f"?').wait_for()
        answer(page)
        toast.get_by_text("Undone:").wait_for()
        assert ids.first.input_value() == "GF" and levels_of(model()) == {"GF"}

        # Deleting its row deletes the floor, or nothing; an empty level goes without a question.
        rows.first.locator("button.danger").click()
        question.get_by_text("Delete GF with the 29 entries on it").wait_for()
        answer(page, yes=False)
        assert levels_of(model()) == {"GF"} and rows.count() == 2
        rows.nth(1).locator("button.danger").click()
        page.wait_for_function("() => window.state.model.levels.length === 1")
        assert question.count() == 0
        rows.first.locator("button.danger").click()
        answer(page)
        toast.get_by_text("GF is deleted with the 29 entries on it").wait_for()
        after = model()
        assert not after["levels"] and levels_of(after) == set()
        page.locator("#undo-button").click()
        answer(page)
        toast.get_by_text("Undone:").wait_for()
        assert levels_of(model()) == {"GF"}
        assert errors == []
    finally:
        page.close()


def test_enter_in_the_last_row_is_one_change(server, browser):
    """Enter in the last row used to be two changes: its own, and the browser's when the cell was
    left. On a slow server the question about a level's id came back after it was answered."""
    pid = _send(server, "/api/samples/project", "POST", {})["id"]
    page, errors = _watched_page(browser)
    page.add_init_script(
        """window.asked = 0;
        const send = window.fetch;
        window.fetch = async (url, options) => {
          if (String(url).includes("/levels/rename")) {
            window.asked += 1;
            await new Promise((done) => setTimeout(done, 700));  // a server far away
          }
          return send(url, options);
        };"""
    )
    question = page.locator(".ask")
    row = page.locator("table.edit").first.locator("tbody tr:not(.detail)").first
    cell, name = row.locator("[data-col=id]"), row.locator("[data-col=name]")
    try:
        page.goto(f"{server}/#/p/{pid}/levels")
        cell.wait_for(timeout=30000)
        cell.fill("1F")
        cell.press("Enter")
        question.get_by_text("Rename GF to 1F").wait_for()
        answer(page, yes=False)
        page.wait_for_timeout(1500)  # twice the time a second question would take to come
        assert (page.evaluate("window.asked"), question.count()) == (1, 0)
        assert cell.input_value() == "GF"

        # Any other cell: kept by Enter, and not left.
        name.evaluate(
            "(el) => el.addEventListener('change', () => { window.kept = (window.kept || 0) + 1; })"
        )
        name.fill("Ground")
        name.press("Enter")
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )
        assert name.evaluate("(el) => el === document.activeElement")
        assert _api(server, f"/api/projects/{pid}")["model"]["levels"][0]["name"] == "Ground"
        name.press("Tab")
        assert page.evaluate("window.kept") == 1
        assert errors == []
    finally:
        page.close()


# What of the edit tables on the page does not fit: each table's name, whether it scrolls sideways,
# and the texts cut off in its cells (a closed list: its choice): those of the fields narrower than
# the browser itself makes a field for its text, whatever it puts beside it.
_TABLES = """() => {
  const natural = (el) => {
    const style = el.style.cssText;
    el.style.cssText = 'field-sizing: content; width: auto; min-width: 0';
    const width = el.getBoundingClientRect().width;
    el.style.cssText = style;
    return width;
  };
  return [...document.querySelectorAll('table.edit')].filter((t) => t.offsetParent).map((t) => {
    const cut = [...t.querySelectorAll('input:not([type=checkbox]), select')]
      .filter((el) => (el.value || el.matches('select')) && natural(el) > el.offsetWidth + 1)
      .map((el) => el.value);
    return {
      name: t.closest('section.panel').querySelector('h2, h3').textContent,
      scrolls: t.scrollWidth > t.closest('.table-wrap').clientWidth + 1,
      cut,
    };
  });
}"""


def _unreadable(page) -> list:
    """The edit tables on the page that do not fit, in the font of this computer and in a wide one:
    the app takes the system's font, and that of a Linux desktop (DejaVu Sans, of which Verdana is
    the like on Windows and macOS) is wider than Segoe UI. Units are tried at their longest."""
    page.evaluate(
        """() => document.querySelectorAll('table.edit select').forEach((s) => {
          const longest = [...s.options].findIndex((o) => o.textContent === '1000 Nos');
          if (longest >= 0) s.selectedIndex = longest;
        })"""
    )
    bad = []
    for font in ("", "Verdana, 'DejaVu Sans'"):
        page.evaluate("(font) => { document.body.style.fontFamily = font; }", font)
        found = page.evaluate(_TABLES)
        assert found
        bad += [(font, t) for t in found if t["scrolls"] or t["cut"]]
    page.evaluate("document.body.style.fontFamily = ''")
    return bad


@pytest.mark.parametrize("width", [1280, 1440])
def test_the_dense_tables_are_readable_on_a_laptop(server, browser, width):
    """At 1280 and 1440 px no table of the model scrolls sideways or cuts a text off, in the
    sample project (the rooms' and openings' ids are long, as read from a drawing) and in the
    sample frame."""
    import yaml

    sample = _send(server, "/api/samples/project", "POST", {})["id"]
    frame = _send(server, "/api/projects", "POST", {"name": f"E2E frame {width}"})["id"]
    model = yaml.safe_load(Path("examples/sample_frame.yaml").read_text(encoding="utf-8"))
    _send(server, f"/api/projects/{frame}/model", "PUT", model)
    page, errors = _watched_page(browser)
    page.set_viewport_size({"width": width, "height": 800})
    try:
        for pid, tabs in (
            (sample, ("levels", "rooms", "openings", "walls", "boq")),
            (frame, ("levels", "structure")),
        ):
            page.goto(f"{server}/#/p/{pid}/{tabs[0]}")
            # The project before stays open until this one is read: its tabs are not these.
            page.wait_for_function("(pid) => window.state?.pid === pid", arg=pid)
            for tab in tabs:
                open_tab(page, tab)
                page.locator("table.edit tbody [data-col]").first.wait_for(timeout=30000)
                bad = _unreadable(page)
                assert not bad, (tab, bad)
        assert errors == []
    finally:
        page.close()


def test_boq_rows_open_what_their_calculator_takes_and_keys_move(server, browser):
    """The BOQ table: calculators by their names in groups, the fields a calculator takes under
    More (opened when one is needed, said beside it when set), and Enter, Shift+Enter and the
    arrows going up and down a column without losing what was typed."""
    from tests.helpers import item, opening_type

    items = [
        item("3", "wall_plaster", finish="p"),
        item("4", "wall_paint", finish="q"),
        item("5", "brickwork", unit="Cum", material="brick", thickness_mm=[230]),
        item("6", "not_measured"),
    ]
    model = _office_model(items=items, opening_types=[opening_type("D1", "door", 1000, 2100)])
    pid = _send(server, "/api/projects", "POST", {"name": "E2E BOQ rows"})["id"]
    body = model.model_dump(mode="json", exclude_defaults=True)
    _send(server, f"/api/projects/{pid}/model", "PUT", body)
    page, errors = _watched_page(browser)
    items = lambda: _api(server, f"/api/projects/{pid}")["model"]["boq_items"]  # noqa: E731

    def saved():
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    try:
        page.goto(f"{server}/#/p/{pid}/boq")
        rows = page.locator("table.edit").first.locator("tbody tr:not(.detail)")
        kinds = rows.locator("select[data-col=calculator]")
        kinds.first.wait_for(timeout=30000)
        shown = [kinds.nth(i).evaluate("(s) => s.selectedOptions[0].textContent") for i in range(4)]
        office = [i["calculator"] for i in items()]
        at = office.index("wall_plaster")
        assert "Wall plaster" in shown and "Wall paint" in shown
        assert kinds.first.locator("optgroup").count() > 3

        # What is set is said without opening the row; nothing needed, nothing open.
        brick = rows.nth(office.index("brickwork"))
        assert "Material brick" in brick.locator(".more-said").inner_text()
        assert "Thickness 230" in brick.locator(".more-said").inner_text()
        assert page.locator("tr.detail").count() == 0

        # Doors and windows needs Kinds or Tags: its fields open, marked, and stay open.
        waiting = rows.nth(office.index("not_measured"))
        waiting.locator("select[data-col=calculator]").select_option("openings")
        fields = page.locator("tr.detail .details")
        fields.get_by_label("Kinds").wait_for()
        assert waiting.locator(".more-button").inner_text().startswith("Fill in")
        assert "bad" in fields.get_by_label("Tags").get_attribute("class")
        fields.get_by_label("Kinds").click()
        page.keyboard.type("Door")
        page.keyboard.press("Tab")
        page.keyboard.type("D1")  # typed at once, while the row is drawn again: kept
        page.keyboard.press("Tab")
        page.locator(".more-said", has_text="Kinds door").wait_for()
        page.locator(".more-said", has_text="Tags D1").wait_for()
        assert "bad" not in (fields.get_by_label("Tags").get_attribute("class") or "")
        assert waiting.locator(".more-button").inner_text().startswith("More")
        saved()
        done = items()[office.index("not_measured")]
        assert (done["calculator"], done["kinds"], done["tags"]) == ("openings", ["door"], ["D1"])

        # Enter keeps what was typed and goes down the column, Shift+Enter up; so do the arrows.
        codes = rows.locator("[data-col=code]")
        codes.nth(at).click()
        page.keyboard.press("Control+a")
        page.keyboard.type("1.10")
        page.keyboard.press("Enter")
        here = "() => document.activeElement.dataset.col + ' ' + document.activeElement.value"
        assert page.evaluate(here) == f"code {codes.nth(at + 1).input_value()}"
        page.keyboard.press("Shift+Enter")
        assert page.evaluate(here) == "code 1.10"
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowUp")
        assert page.evaluate(here) == "code 1.10"
        # A description is one paragraph: Enter leaves it, and adds no line to it.
        text = rows.nth(at).locator("[data-col=description]")
        text.fill("Plaster 12 mm thick")
        text.press("Enter")
        assert page.evaluate("() => document.activeElement.dataset.col") == "description"
        saved()
        stored = items()[at]
        assert (stored["code"], stored["description"]) == ("1.10", "Plaster 12 mm thick")
        assert errors == []
    finally:
        page.close()


# What Ctrl+V gives a cell of the page (the system's clipboard stays as it is).
_PASTE = """([selector, text]) => {
  const el = document.querySelector(selector);
  const clipboardData = new DataTransfer();
  clipboardData.setData('text/plain', text);
  const paste = new ClipboardEvent('paste', { clipboardData, bubbles: true, cancelable: true });
  el.focus();
  return el.dispatchEvent(paste);
}"""


def test_rows_are_pasted_from_excel(server, browser):
    """Rows of a sheet pasted into the BOQ items, an item's typed lines and the rooms: shown first
    with the column each was taken for, then added (never written over what is there), saved with
    the other changes, and taken out again by Undo."""
    from tests.helpers import item, level

    old = {"level": "GF", "description": "Old", "nos": 1}
    old |= {"length_mm": 1000, "breadth_mm": 1000, "height_mm": 1000}
    typed = item("3", "manual", unit="Cum", extra_lines=[old])
    model = _office_model(items=[typed], levels=[level("FF", name="First floor")])
    pid = _send(server, "/api/projects", "POST", {"name": "E2E pasted rows"})["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))
    page, errors = _watched_page(browser)
    stored = lambda: _api(server, f"/api/projects/{pid}")["model"]  # noqa: E731

    def panel(title: str):
        return page.locator("section.panel", has=page.get_by_role("heading", name=title))

    def saved():
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
        )

    try:
        # A tender's rows: the rates and quantities are not taken, a heading and a number the
        # project has stay unticked, and every item waits as not measured, in its own unit.
        page.goto(f"{server}/#/p/{pid}/boq")
        boq = panel("BOQ items")
        boq.get_by_role("button", name="Paste rows from Excel").click()
        boq.get_by_label("Rows copied from the sheet").fill(
            "Item No.\tDescription of Item\tQty\tUnit\tRate\n"
            "4\tFLOORING\t\t\t\n"
            '4.1\t"Kota stone, 25 mm\nthick"\t120.50\tsq.m\t900.00\n'
            "1\tAnother item 1\t5\tcum\t10\n"
            "4.2\tEdge polishing\t60\tSft\t30\n"
        )
        shown = boq.locator("table.pasted")
        ticks = shown.locator("tbody input[type=checkbox]")
        assert [ticks.nth(i).is_checked() for i in range(4)] == [False, True, False, True]
        assert "no unit" in shown.locator("tbody tr").nth(0).inner_text()
        assert "already in" in shown.locator("tbody tr").nth(2).inner_text()
        assert shown.locator("td.err").all_inner_texts() == ["Sft"]
        heads = shown.locator("thead select")
        said = [heads.nth(i).evaluate("(s) => s.selectedOptions[0].textContent") for i in range(5)]
        assert said == ["BOQ no.", "Description", "(left out)", "Unit", "(left out)"]
        boq.get_by_role("button", name="Add 2 rows").click()
        page.locator(".toast", has_text="2 rows added to the BOQ items").wait_for()
        saved()
        items = stored()["boq_items"]
        assert [(i["code"], i["description"], i["unit"], i["calculator"]) for i in items[3:]] == [
            ("4.1", "Kota stone, 25 mm thick", "Sqm", "not_measured"),
            ("4.2", "Edge polishing", "Sft", "not_measured"),  # kept, for a person to settle
        ]
        assert not boq.locator("table.pasted").count()

        # A measurement sheet in metres, pasted into a cell of the item's lines: the cells there
        # stay, the panel opens with the rows, and the lengths are shown in millimetres.
        page.locator("table.edit").first.locator("[data-col=code]").nth(2).wait_for()
        lines = panel("Extra measurement lines")
        lines.get_by_label("BOQ item").select_option("2")
        first = "section.panel:nth-of-type(2) table.edit [data-col=description]"
        beams = "Beam B1\t2\t5.70\t0.23\t0.45\nLess: void\t-1\t1\t0.23\t0.1"
        assert page.evaluate(_PASTE, [first, beams]) is False
        assert page.locator(first).first.input_value() == "Old"
        assert lines.get_by_label("Lengths are in").input_value() == "m"
        assert "5700" in lines.locator("table.pasted tbody tr").first.inner_text()
        lines.locator(".paste-same").get_by_label("Level").select_option("FF")
        lines.get_by_role("button", name="Add 2 rows").click()
        page.locator(".toast", has_text="2 rows added to the lines").wait_for()
        saved()
        rows = stored()["boq_items"][2]["extra_lines"]
        assert [r["description"] for r in rows] == ["Old", "Beam B1", "Less: void"]
        assert {k: v for k, v in rows[1].items() if v is not None} == {
            "level": "FF", "description": "Beam B1", "nos": 2,
            "length_mm": 5700, "breadth_mm": 230, "height_mm": 450,
        }  # fmt: skip
        assert (rows[2]["nos"], rows[2]["height_mm"]) == (-1, 100)

        # A text without columns goes into the cell as ever.
        assert page.evaluate(_PASTE, [first, "Two\nlines"]) is True

        # A room's extra lines are kept with the room.
        open_tab(page, "rooms")
        extra = panel("Extra lines for a room")
        extra.get_by_role("button", name="Paste rows from Excel").click()
        extra.get_by_label("Rows copied from the sheet").fill("Alcove\t1\t1.2\t0.6\tto check")
        extra.get_by_role("button", name="Add 1 row").click()
        page.locator(".toast", has_text="1 row added to the lines").wait_for()
        saved()
        [line] = stored()["rooms"][0]["extra_lines"]["flooring"]
        assert (line["description"], line["length_mm"], line["breadth_mm"]) == ("Alcove", 1200, 600)
        assert line["note"] == "to check"
        extra.get_by_title("Delete row").click()
        page.wait_for_function("() => !window.state.model.rooms[0].extra_lines")

        # Rooms get ids of their own, and a value not understood is added as written and marked.
        rooms = panel("Rooms")
        rooms.get_by_role("button", name="Paste rows from Excel").click()
        rooms.get_by_label("Rows copied from the sheet").fill(
            "Store\t2.40\t1.80\nLobby\t5.5\t12'6\""
        )
        assert rooms.locator("table.pasted td.err").all_inner_texts() == ["12'6\""]
        rooms.get_by_role("button", name="Add 2 rows").click()
        page.locator(".toast", has_text="2 rows added to the rooms").wait_for()
        saved()
        added = stored()["rooms"][1:]
        fields = ("id", "level", "name", "length_mm", "breadth_mm")
        assert [tuple(r[k] for k in fields) for r in added] == [
            ("R2", "GF", "Store", 2400, 1800),
            ("R3", "GF", "Lobby", 5500, "12'6\""),
        ]  # fmt: skip
        assert "as_read" not in added[0]
        page.locator("#problems summary").get_by_text("not finished in the model").wait_for()
        page.get_by_role("button", name="Undo last change").click()
        answer(page)
        page.wait_for_function("() => window.state.model.rooms.length === 1")
        assert len(stored()["rooms"]) == 1
        assert errors == []
    finally:
        page.close()


@pytest.mark.parametrize("width", [1280, 1440])
def test_the_abstract_of_cost_shows_its_totals(server, browser, width):
    """The grand totals come first, no item is cut off in a box of its own, and the total stays
    in view while the items go past; the agreement's own table and that of the extra items cut
    nothing off."""
    eid = _send(server, "/api/samples/estimate", "POST", {})["meta"]["id"]
    page, errors = _watched_page(browser)
    page.set_viewport_size({"width": width, "height": 800})
    try:
        page.goto(f"{server}/#/e/{eid}/abstract")
        items = page.locator("table.agreement-amounts")
        items.wait_for(timeout=60000)
        # In the agreement and in the extra items: every row, and nothing to the side.
        clipped = """() => [...document.querySelectorAll('.agreement-amounts, .extra-amounts')]
          .map((t) => t.closest('.table-wrap'))
          .filter((w) => w.scrollHeight > w.clientHeight + 1 || w.scrollWidth > w.clientWidth + 1)
          .length"""
        assert page.evaluate(clipped) == 0
        assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
        grand = page.locator("table.grand-totals")
        assert grand.bounding_box()["y"] < items.bounding_box()["y"]
        assert grand.bounding_box()["y"] < 800  # there when the page opens

        rows = items.locator("tbody tr[data-item]")
        assert rows.count() > 25
        rows.nth(10).evaluate("(tr) => tr.scrollIntoView({ block: 'center' })")
        total = items.locator("tfoot tr").last
        assert total.get_attribute("data-total") == "agreement-with-charges"
        box = total.locator("td[data-col=agreement]").bounding_box()
        assert 700 < box["y"] < 800, box  # at the foot of the window
        head = items.locator("thead th").first.bounding_box()
        bar = page.locator(".topbar").bounding_box()
        assert abs(head["y"] - bar["height"]) <= 1, (head, bar)  # the headings below the top bar

        page.goto(f"{server}/#/e/{eid}/agreement")
        page.locator("table.agreement tbody tr").first.wait_for(timeout=30000)
        bad = _unreadable(page)
        assert not bad, bad
        codes = page.locator("table.agreement tr[data-code] [data-col=code]")
        codes.first.click()
        page.keyboard.press("Enter")
        here = "() => document.activeElement.dataset.col + ' ' + document.activeElement.value"
        assert page.evaluate(here) == f"code {codes.nth(1).input_value()}"

        page.goto(f"{server}/#/e/{eid}/extra")
        page.locator("table.edit [data-col=approval]").first.wait_for(timeout=30000)
        bad = _unreadable(page)
        assert not bad, bad
        assert errors == []
    finally:
        page.close()


def test_an_e_tender_sheet_is_imported_with_the_text_of_its_items(server, browser, tmp_path):
    """Finding 11: the items of a portal's item-rate sheet came in as item2, item4, ... with
    "12 mm thick" for a description. They have their numbers and say what they are parts of."""
    from tests.test_boq_layouts import E_TENDER, TWO_DECIMALS, book

    pid = _send(server, "/api/projects", "POST", {"name": "E2E e-tender"})["id"]
    boq = tmp_path / "BOQ_1.xlsx"
    boq.write_bytes(book(E_TENDER, TWO_DECIMALS))
    page, errors = _watched_page(browser)
    try:
        page.goto(f"{server}/#/p/{pid}/boq")
        importer = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Import items from the BOQ file", exact=True)
        )
        # The same file in the old format: said in plain words, and nothing is changed.
        old = tmp_path / "BOQ_1.xls"
        old.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + bytes(512))
        chooser = importer.locator("input[type=file]")
        assert ".xls," in chooser.get_attribute("accept")
        chooser.set_input_files(str(old))
        importer.get_by_text("old Excel format (.xls)").wait_for()
        importer.get_by_text("pick Excel Workbook (.xlsx)").wait_for()
        assert len(errors) == 1 and "400" in errors.pop()  # the refusal, in the console

        chooser.set_input_files(str(boq))
        importer.get_by_text("4 item(s) found").wait_for()
        importer.get_by_text("'Item Code / Make' only counts the lines").wait_for()
        page.get_by_role("button", name="Add ticked items").click()
        page.wait_for_function(
            "() => document.getElementById('save-state').textContent === 'Saved'"
            " && state.model.boq_items.length === 4"
        )
        stored = _api(server, f"/api/projects/{pid}")["model"]["boq_items"]
        assert [(i["code"], i["description"], i["calculator"]) for i in stored] == [
            (
                "1.01",
                "Earth work in excavation by mechanical means over areas: All kinds of soil",
                "not_measured",
            ),
            (
                "2.01",
                "Cement plaster of mix 1:6 (1 cement : 6 fine sand): 12 mm thick",
                "not_measured",
            ),
            (
                "2.10",
                "Cement plaster of mix 1:6 (1 cement : 6 fine sand): 15 mm thick on the rough side",
                "not_measured",
            ),
            ("3", "Mirror polishing", "not_measured"),
        ]
        assert errors == []
    finally:
        page.close()


def test_the_import_preview_shows_headings_and_whose_part_a_line_is(server, browser, tmp_path):
    from tests.test_boq_layouts import HEAD, book

    pid = _send(server, "/api/projects", "POST", {"name": "E2E parts"})["id"]
    boq = tmp_path / "parts.xlsx"
    rows = [
        HEAD,
        [None, "FINISHING", None, None],
        ["7", "Cement plaster 1:6", None, None],
        [None, "12 mm thick", "sqm", 10],
        [None, "15 mm thick", "sqm", 20],
        ["8", "Marble flooring", None, 25],
    ]
    boq.write_bytes(book(rows))
    page, errors = _watched_page(browser)
    try:
        page.goto(f"{server}/#/p/{pid}/boq")
        importer = page.locator("section.panel").filter(
            has=page.get_by_role("heading", name="Import items from the BOQ file", exact=True)
        )
        importer.locator("input[type=file]").set_input_files(str(boq))
        importer.get_by_text("3 item(s) found").wait_for()
        assert importer.locator("tr.heading-row").all_inner_texts() == ["FINISHING"]
        lines = importer.locator("tbody tr:not(.heading-row)")
        assert "part of 7: no number" in lines.nth(0).inner_text()
        assert "Cement plaster 1:6: 15 mm thick" in lines.nth(1).inner_text()
        assert "no unit" in lines.nth(2).inner_text()
        assert [box.is_checked() for box in lines.locator("input").all()] == [False, False, True]
        assert errors == []
    finally:
        page.close()


def _saved(page) -> None:
    page.wait_for_function("() => document.getElementById('save-state').textContent === 'Saved'")


def _room_name(page, row: int):
    return page.locator("table.edit tbody [data-col=name]").nth(row)


def _type_room(page, row: int, name: str) -> None:
    _room_name(page, row).fill(name)
    _room_name(page, row).press("Tab")


def _room_names(server, pid) -> list[str]:
    return [r["name"] for r in _api(server, f"/api/projects/{pid}")["model"]["rooms"]]


def _come_back(page) -> None:
    """A person comes back to this window (the browser says so with a focus event)."""
    page.wait_for_timeout(1600)  # it asks the server once in this time at most
    page.evaluate("window.dispatchEvent(new Event('focus'))")


@pytest.fixture
def two_windows(server, browser):
    """One project open on its Rooms tab in two windows, each of its own browser. The refused save
    (409) that a test expects is logged by the browser; every other error fails the test."""
    from tests.helpers import room

    model = _office_model(rooms=[room("R2", 3000, 2000, name="Store")])
    pid = _send(server, "/api/projects", "POST", {"name": "E2E two windows"})["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", model.model_dump(mode="json"))
    one, errors_one = _watched_page(browser)
    two, errors_two = _watched_page(browser)
    for page in (one, two):
        page.goto(f"{server}/#/p/{pid}/rooms")
        _room_name(page, 1).wait_for()
    yield pid, one, two
    one.close()
    two.close()
    left = [e for e in errors_one + errors_two if "409 (Conflict)" not in e]
    assert left == []


def test_two_windows_never_take_each_others_work_away(server, two_windows):
    """The one that saves last is told, keeps what was typed in it, and a person decides."""
    pid, one, two = two_windows
    _type_room(one, 0, "HALL")
    _saved(one)
    _type_room(two, 1, "KITCHEN")
    bar = two.locator("#conflict")
    bar.get_by_text("Your last changes are not saved").wait_for()
    assert "changed in another window" in bar.inner_text()
    bar.locator("summary").click()
    assert "rooms: changed R1, R2" in bar.inner_text()
    assert _room_names(server, pid) == ["HALL", "Store"]  # nothing overwritten
    assert _room_name(two, 1).input_value() == "KITCHEN"  # nor lost here
    assert two.locator("#save-state").inner_text() == "Not saved"

    # Goes on typing: still not sent, still told.
    _type_room(two, 1, "PANTRY")
    two.wait_for_timeout(900)
    assert _room_names(server, pid) == ["HALL", "Store"] and bar.is_visible()

    # What works on the saved project waits: the takeoff would be of the other window's model.
    open_tab(two, "takeoff")
    two.locator("main").get_by_text("choose above which version to keep").wait_for()
    open_tab(two, "rooms")
    assert _room_name(two, 1).input_value() == "PANTRY"

    # Nor is the project left without a word. Cancel stays, with everything typed.
    two.locator("a.brand").click()
    two.locator(".ask").get_by_text("are not saved").wait_for()
    answer(two, yes=False)
    assert two.evaluate("location.hash") == f"#/p/{pid}/rooms"
    assert _room_name(two, 1).input_value() == "PANTRY"

    # Mine, by choice: the other window's version is kept in the history.
    bar.get_by_role("button", name="Keep mine").click()
    bar.wait_for(state="hidden")
    _saved(two)
    assert _room_names(server, pid) == ["Office", "PANTRY"]
    latest = _api(server, f"/api/projects/{pid}/history")[0]
    kept = _api(server, f"/api/projects/{pid}/history/{latest['id']}")
    assert [r["name"] for r in kept["rooms"]] == ["HALL", "Store"]

    # The first window, in its turn, takes the newer version, and goes on from it.
    _type_room(one, 0, "LOBBY")
    one.locator("#conflict").get_by_role("button", name="Use the newer version").click()
    one.locator("#conflict").wait_for(state="hidden")
    one.wait_for_function("() => state.model.rooms[1].name === 'PANTRY'")
    assert _room_name(one, 0).input_value() == "Office"
    _type_room(one, 0, "LOBBY")
    _saved(one)
    assert _room_names(server, pid) == ["LOBBY", "PANTRY"]
    assert one.locator("#conflict").is_hidden()


def test_a_window_come_back_to_shows_the_newest_version(server, two_windows):
    """One person with two windows open rarely meets a conflict: the one come back to, with nothing
    unsaved in it, reads the project again."""
    pid, one, two = two_windows
    _type_room(one, 0, "HALL")
    _saved(one)
    _come_back(two)
    two.locator(".toast").get_by_text("changed in another window").wait_for()
    assert _room_name(two, 0).input_value() == "HALL"
    _type_room(two, 1, "KITCHEN")
    _saved(two)
    assert _room_names(server, pid) == ["HALL", "KITCHEN"]
    assert two.locator("#conflict").is_hidden()
    # Nothing new since: nothing is drawn again, and no message.
    two.locator(".toast .toast-close").click()
    _come_back(two)
    two.wait_for_timeout(300)
    assert two.locator(".toast").count() == 0


def test_a_change_typed_while_the_server_changes_the_project_is_not_dropped(server, two_windows):
    """Undo (as an upload, a drawing applied, a fix) answers with the model as the server has it.
    What was typed while it answered used to be replaced by that without a word."""
    _, one, _ = two_windows
    _type_room(one, 0, "HALL")
    _saved(one)
    held = _hold_first(one, re.compile(r"/restore\?"))
    one.locator("#undo-button").click()
    answer(one)
    _until_held(one, held)
    _type_room(one, 1, "KITCHEN")
    with one.expect_response(held[0].request.url):
        held[0].continue_()
    bar = one.locator("#conflict")
    bar.wait_for()
    assert _room_name(one, 1).input_value() == "KITCHEN"
    bar.get_by_role("button", name="Use the newer version").click()
    bar.wait_for(state="hidden")
    one.wait_for_function("() => !state.model.rooms.some((r) => r.name === 'KITCHEN')")


def test_a_project_whose_last_save_failed_is_not_left_without_a_word(server, two_projects, browser):
    """The server does not answer for a moment: what was typed stays, and goes with the next."""
    pid, _, _ = two_projects
    page, errors = _watched_page(browser)
    model = re.compile(rf"/api/projects/{pid}/model")
    try:
        page.goto(f"{server}/#/p/{pid}/rooms")
        _room_name(page, 0).wait_for()
        page.route(model, lambda route: route.fulfill(status=503, body="Service unavailable"))
        _type_room(page, 0, "HALL")
        page.locator("#save-state").get_by_text("Save failed").wait_for()
        page.locator("a.brand").click()
        page.locator(".ask").get_by_text("are not saved").wait_for()
        answer(page, yes=False)
        assert _room_name(page, 0).input_value() == "HALL"
        page.unroute(model)
        page.locator("a.brand").click()  # saved on leaving, now that the server answers
        page.get_by_role("heading", name="New project", exact=True).wait_for()
        assert _room_names(server, pid) == ["HALL"]
        assert [e for e in errors if "503" not in e] == []
    finally:
        page.close()


def test_an_estimate_open_in_two_windows(server, browser, two_projects):
    """An estimate keeps no earlier versions, so the bar says that keeping mine replaces it."""
    _, _, eid = two_projects
    pages = [_watched_page(browser) for _ in range(2)]
    (one, errors_one), (two, errors_two) = pages
    try:
        for page in (one, two):
            page.goto(f"{server}/#/e/{eid}/blocks")
            page.get_by_label("Client").wait_for()
        one.get_by_label("Client").fill("Synthetic client")
        one.get_by_label("Client").press("Tab")
        _saved(one)
        two.get_by_label("Agency").fill("Synthetic agency")
        two.get_by_label("Agency").press("Tab")
        bar = two.locator("#conflict")
        bar.get_by_text("Your last changes are not saved").wait_for()
        assert "keeps no earlier versions" in bar.inner_text()
        info = _api(server, f"/api/estimates/{eid}")["estimate"]["info"]
        assert info["client"] == "Synthetic client" and "agency" not in info
        two.locator("a.brand").click()
        two.locator(".ask").get_by_text("are not saved").wait_for()
        answer(two, yes=False)
        assert two.get_by_label("Agency").input_value() == "Synthetic agency"
        bar.get_by_role("button", name="Use the newer version").click()
        bar.wait_for(state="hidden")
        two.wait_for_function("() => state.estimateDraft.info.client === 'Synthetic client'")
        two.get_by_label("Agency").fill("Synthetic agency")
        two.get_by_label("Agency").press("Tab")
        _saved(two)
        info = _api(server, f"/api/estimates/{eid}")["estimate"]["info"]
        assert (info["client"], info["agency"]) == ("Synthetic client", "Synthetic agency")
        # And the first window, come back to, shows both.
        _come_back(one)
        one.wait_for_function("() => state.estimateDraft.info.agency === 'Synthetic agency'")
        left = [e for e in errors_one + errors_two if "409 (Conflict)" not in e]
        assert left == []
    finally:
        one.close()
        two.close()


@pytest.fixture
def statements(server):
    """An estimate of one block with an agreement, an original quantity and a material."""
    pid = _send(server, "/api/projects", "POST", {"name": "E2E statements"})["id"]
    _send(server, f"/api/projects/{pid}/model", "PUT", _office_model().model_dump(mode="json"))
    estimate = {
        "info": {"name_of_work": "E2E statements"},
        "blocks": [{"id": "A", "name": "Office", "project": pid}],
        "agreement": [
            {"code": "1", "description": "Flooring", "unit": "Sqm", "qty": "10", "rate": "20"}
        ],
        "original": [{"code": "1", "qty": "8", "rate": "18"}],
        "materials": [{"id": "sand", "name": "Sand", "unit": "Cum", "citation": "SYNTHETIC"}],
        "consumption": [
            {"code": "1", "unit": "Sqm", "coefficients": {"sand": "0.5"}, "citation": "SYNTHETIC"}
        ],
    }
    return _send(server, "/api/estimates", "POST", estimate)["meta"]["id"]


@pytest.mark.parametrize(
    ("tab", "button", "heading", "cell"),
    [
        ("deviation", "Run deviation", "Deviation Summary", "[data-col=qty]"),
        ("materials", "Run materials consumption", "Material Totals — All Blocks", "[data-mat]"),
    ],
)
def test_a_statement_of_the_estimate_before_an_edit_is_taken_away(
    server, race_page, statements, tab, button, heading, cell
):
    """The Deviation and Materials tabs kept showing the statement made before an edit, beside the
    edited figures (finding 13 of the December 2026 audit)."""
    page, eid = race_page, statements
    page.goto(f"{server}/#/e/{eid}/{tab}")
    page.get_by_role("button", name=button).click()
    made = page.get_by_role("heading", name=heading, exact=True)
    made.wait_for()
    figure = page.locator(f"table.edit tr[data-code='1'] input{cell}")
    figure.fill("0.75")
    figure.press("Tab")
    _saved(page)
    made.wait_for(state="detached")
    page.get_by_text("changed after this statement was made").wait_for()

    # Run again, and edited while it runs: what comes back is of the estimate before.
    held = _hold_first(page, f"**/api/estimates/{eid}/takeoff")
    page.get_by_role("button", name=button).click()
    _until_held(page, held)
    figure.fill("0.8")
    figure.press("Tab")
    _saved(page)
    _let_go(page, held)
    page.get_by_text("changed after this statement was made").wait_for()
    assert made.count() == 0 and page.evaluate("state.estimateResult") is None
    page.get_by_role("button", name=button).click()
    made.wait_for()

    # An edit just typed is in the workbook as well: saved first, then exported.
    figure.fill("0.9")
    with page.expect_download() as download:
        page.get_by_role("button", name="Export Excel").click()
    assert download.value.suggested_filename.endswith(".xlsx")
    stored = _api(server, f"/api/estimates/{eid}")["estimate"]
    figures = (stored["original"][0]["qty"], stored["consumption"][0]["coefficients"]["sand"])
    assert figures == (("0.9", "0.5") if tab == "deviation" else ("8", "0.9"))


def test_the_page_does_not_move_while_a_change_is_saved(server, race_page, two_projects):
    """ "Unsaved changes" beside an estimate's tabs did not fit a laptop's top bar: it took a second
    line, the page moved down under the mouse, and the click that ended the edit pressed nothing."""
    page, (pid, _, eid) = race_page, two_projects
    for width in (1280, 1366, 1440):
        page.set_viewport_size({"width": width, "height": 800})
        for where in (f"#/e/{eid}/blocks", f"#/p/{pid}/rooms"):
            page.goto(f"{server}/{where}")
            page.locator("main .panel").first.wait_for()
            heights = page.evaluate(
                """() => ['', 'Saved', 'Unsaved changes', 'Not saved: the estimate has problems',
                    'Save failed: a long answer of the server, which says why'].map((t) => {
                    document.getElementById('save-state').textContent = t;
                    return document.querySelector('header').offsetHeight;
                })"""
            )
            assert len(set(heights)) == 1, (width, where, heights)
