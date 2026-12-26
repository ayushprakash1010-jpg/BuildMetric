"""Phase 2 of the AI engine on scans, through the app with a fake model. A scan has no text of its
own, so nothing of it is sent until a person has looked at it and confirmed it shows no rates or
amounts (for that revision), and not even then when Tesseract on this computer reads prices on
it. Rooms and openings come only from what a person traced at a scale a person set; a size
printed in a room only checks the traced one. All values invented; nothing reaches a network."""

import pymupdf
import pytest

from buildmetric.ai.readers.common import LOCAL_PRICED, LOOK
from buildmetric.ai.readers.tables import AGAIN
from tests.ai_fakes import page_of, synthetic_plan
from tests.drawing_builder import MM_PER_PT, build_foundation_plan, draw_strokes, scanned
from tests.test_ai_prepare import App
from tests.test_ai_structure import F1, F2, rows

SCALE = {"source": "ratio", "ratio": 100}


class Scans(App):
    def read(self, did, **body):
        r = self.client.post(self.url(f"/drawings/{did}/read"), json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def edit(self, did, edit):
        r = self.client.post(self.url(f"/drawings/{did}/edits"), json=edit)
        assert r.status_code == 200, r.text
        return r.json()

    def look(self, did, looked=True):
        r = self.client.put(self.url(f"/ai/scans/{did}"), json={"looked": looked})
        assert r.status_code == 200, r.text
        return r.json()["entry"]

    def plan(self):
        return self.client.get(self.url("/ai/plan")).json()

    def entry(self, did):
        return next(d for d in self.client.get(self.url()).json()["meta"]["drawings"]
                    if d["id"] == did)  # fmt: skip


@pytest.fixture
def make(tmp_path):
    return lambda **answers: Scans(tmp_path, **answers)


def _step(steps, kind):
    return next(s for s in steps if s["kind"] == kind)


def _of(view, kind):
    return {p["text"].split(":")[0]: p for p in view["run"]["proposals"] if p["kind"] == kind}


def pt(x_mm, y_mm):
    """A point of the traced room, in page points, (100, 100) being its corner."""
    return [100 + x_mm / MM_PER_PT, 100 + y_mm / MM_PER_PT]


def trace_room(app, did):
    """A room 3000 x 2400 mm clear inside 230 mm walls (centre lines 3230 x 2630), and a 900 mm
    opening in its top wall."""
    corners = [pt(0, 0), pt(3230, 0), pt(3230, 2630), pt(0, 2630)]
    for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
        app.edit(did, {"action": "add_wall", "a": a, "b": b, "thickness_mm": 230})
    return app.edit(did, {"action": "add_opening", "a": pt(800, 0), "b": pt(1700, 0)})


def plan_answer(size):
    return {
        "spaces": [
            {
                "id": "Z1",
                "is_room": True,
                "name": "BEDROOM",
                "name_en": "BEDROOM",
                "size": size,
                "unsure": False,
            }
        ],
        "openings": [{"id": "Q1", "kind": "door", "tag": "D1", "unsure": False}],
    }


def test_a_scanned_plan_is_named_only_where_a_person_traced_it(make, tmp_path):
    blank = page_of(tmp_path / "blank.pdf", [(80, 60, "GROUND FLOOR PLAN", 12)])
    app = make(tables={"tables": []}, plan=[plan_answer("3000X2400"), plan_answer(None)])
    did = app.upload(scanned(blank, tmp_path / "scan.pdf"))
    # No scale: nothing is asked, and the person is told what to do. (A scan may also show a
    # door and window schedule: that step waits for a person's look, like everything on it.)
    steps = app.plan()["steps"]
    assert [s["kind"] for s in steps] == ["schedule", "plan"]
    step = _step(steps, "plan")
    assert step["questions"] == 0 and step["message"].startswith("A scan without a scale")
    # A scale, nothing traced yet.
    app.read(did, scale=SCALE)
    step = _step(app.plan()["steps"], "plan")
    assert step["questions"] == 0 and step["message"].startswith(
        "A scan: if it is a plan, trace its rooms"
    )
    # Traced: the room and the opening are known, but a person has not looked at it yet.
    reading = trace_room(app, did)["extraction"]
    (space,) = reading["geometry"]["spaces"]
    assert (space["length_mm"], space["breadth_mm"]) == (3000, 2400)  # 3230 - 230, 2630 - 230
    (opening,) = reading["geometry"]["openings"]
    assert opening["width_mm"] == 900
    steps = app.plan()["steps"]
    assert {(s["look"], s["message"], s["questions"]) for s in steps} == {("needed", LOOK, 0)}
    app.prepare()
    assert app.fake.questions == []
    # Looked at: asked. The size printed in the room agrees with the traced one.
    assert app.look(did)["ai_scan"]["revision"] == 1
    step = _step(app.plan()["steps"], "plan")
    assert (step["look"], step["questions"]) == ("done", 1)
    view = app.prepare()
    assert [q.task for q in app.fake.questions] == ["tables", "plan"]
    found = {p["text"]: p for p in view["run"]["proposals"]}
    bedroom = found["S1 is BEDROOM"]
    assert bedroom["verdict"] == "checked"
    assert (
        "The printed size 3000X2400 agrees with the space as drawn (3000 x 2400)."
        in (bedroom["reasons"])
    )
    assert "The drawing has no text of its own to check this against." in bedroom["reasons"]
    assert found["O1 is D1"]["verdict"] == "read_once"
    # Without a printed size the traced size is not checked, and is listed as not read.
    app.edit(
        did, {"action": "add_wall", "a": pt(1615, 0), "b": pt(1615, 2630), "thickness_mm": 115}
    )
    again = app.prepare()
    unread = _step(again["run"]["steps"], "plan")["unread"]
    assert any("no size is printed in it" in u for u in unread), unread


def _scan_of_foundation(app, tmp_path):
    vector = build_foundation_plan(tmp_path / "fdn.pdf")
    did = app.upload(scanned(vector, tmp_path / "fdn-scan.pdf", dpi=100))
    app.read(did, kind="structural", scale=SCALE)
    for x0, y0 in ((100, 400), (300, 400)):  # two footings traced, without marks
        app.edit(did, {"action": "add_footing", "box": [x0, y0, x0 + 40, y0 + 40]})
    return did


TABLES = {"tables": [{"kind": "footing_schedule", "heading": "", "first": "F1", "last": "G2"}]}
MEMBERS = {"members": [{"id": "Z1", "mark": "F1", "unsure": False}]}


def test_a_scanned_structural_sheet_is_sent_only_after_a_person_looked(make, tmp_path):
    app = make(tables=TABLES, structure=[rows(F1, F2), rows(F1, F2)], members=MEMBERS)
    did = _scan_of_foundation(app, tmp_path)
    steps = app.plan()["steps"]
    assert [s["kind"] for s in steps] == ["structure", "members"]
    assert all((s["look"], s["questions"]) == ("needed", 0) for s in steps)
    app.prepare()
    assert app.fake.questions == []
    # Only the owner or an estimator says so; and it is said for this revision only.
    assert app.look(did)["ai_scan"]["by"] is None  # sign-in is off
    steps = app.plan()["steps"]
    assert _step(steps, "structure")["questions"] == 9  # 1 to find the tables, 2 x 4 at most
    assert _step(steps, "members")["questions"] == 1
    view = app.prepare()
    assert [q.task for q in app.fake.questions] == ["tables", "structure", "structure", "members"]
    assert AGAIN.strip() in app.fake.questions[2].parts[0]
    assert "a grid drawn on it by our software" in app.fake.questions[0].parts[0]
    found = _of(view, "structure_row")
    assert "Read twice, from two pictures, alike." in found["F1"]["reasons"]
    (mark,) = [p for p in view["run"]["proposals"] if p["kind"] == "structure_tag"]
    assert mark["text"].endswith("is footing F1")
    # Taken back: nothing more is sent (the answers kept are still shown).
    assert app.look(did, looked=False)["ai_scan"] is None
    assert all(s["look"] == "needed" for s in app.plan()["steps"])
    # A new revision must be looked at again.
    app.look(did)
    with (tmp_path / "fdn-scan.pdf").open("rb") as file:
        r = app.client.post(app.url(f"/drawings/{did}/revision"), files={"file": ("r2.pdf", file)})
    assert r.status_code == 200, r.text
    assert app.entry(did)["revision"] == 2
    assert all(s["look"] == "needed" for s in app.plan()["steps"])


class Priced:
    """Tesseract on this computer, reading a table of rates."""

    name = "tesseract (fake)"

    def read(self, crops):  # pragma: no cover - read_region is used
        raise AssertionError

    def read_region(self, png, *, psm=6):
        return [((0, 0, 400, 20), "ITEM QTY RATE AMOUNT", 92.0),
                ((0, 30, 400, 50), "1 PCC 12.50 4500.00 56250.00", 90.0)]  # fmt: skip


def test_tesseract_reading_prices_on_a_scan_stops_it_being_sent(make, tmp_path, monkeypatch):
    monkeypatch.setattr("buildmetric.app.prepare.find_reader", lambda: Priced())
    app = make()
    did = _scan_of_foundation(app, tmp_path)
    app.look(did)
    view = app.prepare()
    assert app.fake.questions == []
    assert {s["message"] for s in view["run"]["steps"]} == {LOCAL_PRICED}


def test_a_door_schedule_on_a_scan_is_found_and_read_twice(make, tmp_path):
    table = [
        (700, 100, "SCHEDULE OF DOORS", 9),
        (700, 120, "MARK", 7), (760, 120, "WIDTH", 7), (820, 120, "HEIGHT", 7),
        (700, 140, "D1", 7), (760, 140, "1000", 7), (820, 140, "2100", 7),
    ]  # fmt: skip
    found = {
        "tables": [{"kind": "door_window_schedule", "heading": "", "first": "F1", "last": "G1"}]
    }
    row = {"tag": "D1", "kind": "door", "width": "1000", "height": "2100", "sill": None,
           "lintel": None, "description": None, "unsure": False}  # fmt: skip
    second = {**row, "width": "1100"}
    app = make(tables=found, schedule=[{"unit": "mm", "rows": [row]},
                                       {"unit": "mm", "rows": [second]}])  # fmt: skip
    did = app.upload(scanned(page_of(tmp_path / "doors.pdf", table), tmp_path / "doors-scan.pdf"))
    step = _step(app.plan()["steps"], "schedule")
    assert step["look"] == "needed"
    app.look(did)
    step = _step(app.plan()["steps"], "schedule")
    assert step["questions"] == 9
    view = app.prepare()
    assert [q.task for q in app.fake.questions] == ["tables", "schedule", "schedule"]
    (d1,) = [p for p in view["run"]["proposals"] if p["kind"] == "opening_type"]
    assert d1["verdict"] == "conflict"
    assert any("1000" in r and "1100" in r for r in d1["reasons"])


# -- a page with text of its own, and something on it BuildMetric cannot read ----------------------


def _drawn_as_lines(path, rows, page=0):
    """These rows drawn as thin strokes (an SHX font): no text of the PDF."""
    doc = pymupdf.open(path)
    for i, row in enumerate(rows):
        draw_strokes(doc[page], row, 640, 420 + 14 * i, 6)
    path.write_bytes(doc.tobytes())
    doc.close()
    return path


def _pasted(path, rows):
    """A picture of these rows, as a table pasted from another program is."""
    source = pymupdf.open()
    sheet = source.new_page(width=300, height=100)
    for i, row in enumerate(rows):
        sheet.insert_text((10, 20 + 14 * i), row, fontsize=9)
    doc = pymupdf.open(path)
    doc[0].insert_image(pymupdf.Rect(640, 400, 940, 500), pixmap=sheet.get_pixmap(dpi=100))
    path.write_bytes(doc.tobytes())
    doc.close()
    return path


PRICES = ["ITEM QTY RATE AMOUNT", "PCC 12.50 4500.00 56250.00", "RCC 8.00 7200.00 57600.00"]


@pytest.mark.parametrize(
    ("draw", "rows_drawn", "why"),
    [
        # A few rows among many texts: the drawing reader takes them for symbols and drops them.
        (_drawn_as_lines, PRICES[:1], "look like text drawn as lines"),
        (_drawn_as_lines, PRICES, "look like text drawn as lines"),
        (_pasted, PRICES, "a picture"),
    ],
)
def test_a_page_with_text_and_something_unread_is_sent_only_after_a_look(
    make, tmp_path, draw, rows_drawn, why
):
    path = build_foundation_plan(
        tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS", unmarked=("F1",)
    )
    app = make(tables={"tables": []}, structure=rows(F1, F2), members={"members": []})
    did = app.upload(draw(path, rows_drawn))
    app.read(did, kind="structural")
    steps = app.plan()["steps"]
    assert [s["kind"] for s in steps] == ["structure", "members"]
    for step in steps:
        assert (step["look"], step["questions"]) == ("needed", 0)
        assert step["message"].startswith("Not sent yet: ") and why in step["message"]
        assert "cannot check it for rates and amounts" in step["message"]
    view = app.prepare()
    assert app.fake.questions == []
    assert all(why in s["message"] for s in view["run"]["steps"])
    # A person looked at the page (here they were wrong; the point is that nobody was asked).
    app.look(did)
    assert {s["look"] for s in app.plan()["steps"]} == {"done"}
    app.prepare()
    assert {"structure", "members"} <= {q.task for q in app.fake.questions}


def test_prices_tesseract_reads_in_a_pasted_picture_stop_the_page_even_after_a_look(
    make, tmp_path, monkeypatch
):
    monkeypatch.setattr("buildmetric.app.prepare.find_reader", lambda: Priced())
    path = build_foundation_plan(
        tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS", unmarked=("F1",)
    )
    app = make(tables={"tables": []}, structure=rows(F1, F2), members={"members": []})
    did = app.upload(_pasted(path, PRICES))
    app.read(did, kind="structural")
    app.look(did)
    view = app.prepare()
    assert app.fake.questions == []
    assert [(s["kind"], s["message"]) for s in view["run"]["steps"]] == [
        ("structure", LOCAL_PRICED),
        ("members", LOCAL_PRICED),
    ]


def test_an_architectural_plan_with_unread_text_waits_for_a_look_too(make, tmp_path, monkeypatch):
    path = synthetic_plan(tmp_path / "gf.pdf", monkeypatch)
    app = make()
    app.upload(_drawn_as_lines(path, PRICES))
    step = _step(app.plan()["steps"], "plan")
    assert (step["look"], step["questions"]) == ("needed", 0)
    app.prepare()
    assert app.fake.questions == []


def test_another_page_of_the_file_with_unread_text_is_never_sent(make, tmp_path, monkeypatch):
    path = synthetic_plan(tmp_path / "set.pdf", monkeypatch, pages=3)
    _drawn_as_lines(path, PRICES[:1], page=2)
    app = make(sheets={"sheets": []}, plan=plan_answer(None))
    app.upload(path)
    view = app.prepare()
    (asked,) = [q for q in app.fake.questions if q.task == "sheets"]
    assert [p for p in asked.parts if isinstance(p, str) and p.startswith("Sheet ")] == [
        "Sheet P2:"
    ]
    unread = _step(view["run"]["steps"], "sheets")["unread"]
    assert any(u.startswith("Page 3: not sent, ") and "drawn as lines" in u for u in unread)


def test_a_page_whose_own_text_is_all_there_is_needs_no_look(make, tmp_path):
    path = build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS")
    app = make(structure=rows(F1, F2))
    did = app.upload(path)
    app.read(did, kind="structural")
    (step,) = app.plan()["steps"]
    assert (step["look"], step["questions"]) == (None, 1)
    app.prepare()
    assert [q.task for q in app.fake.questions] == ["structure"]
