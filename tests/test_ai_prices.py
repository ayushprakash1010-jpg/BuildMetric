"""Prices never go to the AI service (audit finding 1): which pages are held back, which sums of
money are blanked, and that the gateway blanks every text whoever asks. All figures invented;
nothing here reaches a network."""

import importlib
import pkgutil
import time

import pytest

import buildmetric.ai
from buildmetric.ai.client import Picture, Question
from buildmetric.ai.gateway import Gateway, looks_priced, without_prices
from buildmetric.ai.readers.common import PRICED
from buildmetric.ai.tasks import suggest_boq_mapping, suggest_layer_roles, suggest_room_finishes
from tests.ai_fakes import FakeClient, page_of, plan_answer, synthetic_plan, write_on
from tests.drawing_builder import build_foundation_plan
from tests.test_copilot import Asking, said

# -- pages held back --------------------------------------------------------------------------

#: A priced sheet's text, one line a text of the page, as the PDF reader joins them.
PRICED_PAGES = [
    "RATE\nTOTAL",
    "RATE (RS)\nCOST (RS)",
    "RATE | TOTAL",
    "RATE (RS) | COST (RS)",
    "UNIT PRICE\nTOTAL PRICE",
    "UNIT RATE",
    "AMOUNT",
    "Amount (Rs.)",
    "AMOUNT IN LAKHS",
    "PRICE",
    "PRICES",
    "COST",
    "Rate per Sqm",
    "RATE/SQM",
    "Rs./Sqm",
    "TOTAL (RS)",
    "TOTAL IN RS.",
    "(₹)",
    "ESTIMATED COST RS. IN LAKHS",
    "ABSTRACT OF COST",
    "SCHEDULE OF RATES",
    "S.No Description Unit Qty Rate Total",
    "SL NO  ITEM OF WORK  QUANTITY  RATE",
    "ITEM  QTY  UNIT  COST",
    "S.No Description Qty Rate Amount",
    "क्र.सं.\nविवरण\nमात्रा\nदर\nराशि",
    "मूल्य (रु.)",
    # Sums of money, whatever the headings.
    "VITRIFIED TILES (BASIC RATE RS. 950/SQM)",
    "TILES @ 60/- PER SFT",
    "PROJECT VALUE ₹ 4.5 CRORE",
    "RUPEES FOUR LAKH ONLY",
    "TILE PRICE 950 PER SQM",
]

#: What ordinary architectural and structural sheets say, one page a text.
PLAIN_PAGES = [
    # General notes: prose that names a rate or a cost shows no price.
    "GENERAL NOTES\n1. ALL DIMENSIONS ARE IN MM.\n2. RATES SHALL INCLUDE COST OF SCAFFOLDING.\n"
    "3. WATER PROOFING COMPOUND AT THE RATE OF 1 KG PER BAG OF CEMENT.",
    "ANY DAMAGE TO BE MADE GOOD AT NO EXTRA\nCOST.",
    "PRIMER APPLIED AT A RATE OF 0.08 LITRE PER SQM",
    "SEPARATE DRAWING, THE AMOUNT OF COVER",
    "LOW COST HOUSING SCHEME, BLOCK A",
    "2 HOUR FIRE RATED DOOR",
    "DATE\nSCALE\nCHECKED\nDRG. NO.",
    # Schedules with totals of doors, areas and weights.
    "SCHEDULE OF DOORS AND WINDOWS\nTYPE\nSIZE\nSILL\nLINTEL\nGF\nFF\nTOTAL\nD1\n1000X2100",
    "TAG  SIZE  QTY  TOTAL",
    "AREA STATEMENT\nGROUND FLOOR\n250.00 SQM\nGRAND TOTAL\n750.00 SQM\nTOTAL BUILT UP AREA",
    "BAR BENDING SCHEDULE\nTOTAL LENGTH\nTOTAL WEIGHT (KG)\nUNIT WEIGHT",
    "LIVE LOAD 200 KG/SQM\nSBC 20 T/SQM",
    "OVERHEAD TANK, CAPACITY 2 LAKH LITRES",
    # RS is a rolling shutter's tag, not a sum of money.
    "RS1\n3000X2400\nRS2",
    "RS 1\n3000 X 2400",
    "RS\nROLLING SHUTTER",
    "RS 3000 X 2400",
    "RS - 2 NOS",
    # Levels, not "450/-".
    "LVL. +/-0.00\nFFL +450/-150",
    "दरवाजा\nखिड़की",  # door, window: "दर" (rate) is only part of a word
]


@pytest.mark.parametrize("text", PRICED_PAGES)
def test_a_page_with_prices_is_held_back(text):
    assert looks_priced(text)
    assert looks_priced(f"GROUND FLOOR PLAN\n{text}\n1000X2100")


@pytest.mark.parametrize("text", PLAIN_PAGES)
def test_an_ordinary_drawing_is_not_held_back(text):
    assert not looks_priced(text)


# -- sums blanked in texts --------------------------------------------------------------------

#: Texts with one price of 950 (or 1,250, or in words), and what is sent.
SUMS = [
    ("tiles 950 per sqm laid", "tiles (price) per sqm laid"),
    ("tiles @ 950/sqm", "tiles @ (price)/sqm"),
    ("filling @ 950/cum", "filling @ (price)/cum"),
    ("steel 950 per 100 kg", "steel (price) per 100 kg"),
    ("Rs 1,250", "(price)"),
    ("Rs. 1,250/- per sqm", "(price) per sqm"),
    ("Rs.950/sqm", "(price)/sqm"),
    ("Rs950", "(price)"),
    ("INR 950", "(price)"),
    ("₹950.00", "(price)"),
    ("950/- each", "(price) each"),
    ("950 rupees", "(price)"),
    ("costs 950 Rs. extra", "costs (price) extra"),
    ("9.50 lakhs", "(price)"),
    ("Rs. 9.50 lakhs", "(price)"),
    ("Rs. 950 to Rs. 1,250 per sqm", "(price) to (price) per sqm"),
    ("950 to 1,250 per sqm", "(price) per sqm"),
    ("950-1250/sqm", "(price)/sqm"),
    ("basic price 950", "basic price (price)"),
    ("basic price of tiles 950, laid", "basic price of tiles (price), laid"),
    ("MRP 950", "MRP (price)"),
    ("basic rate not less than 950.00", "basic rate not less than (price)"),
    ("tiles @ 950", "tiles @ (price)"),
    ("Rupees nine hundred and fifty only", "(price)"),
    ("रु. 950", "(price)"),
]

#: What a description, a note or our own data says that is no price: sent as it is.
KEPT = [
    "Vitrified tiles 600x600 mm, 10 mm thick, in cement mortar 1:4",
    "12 mm cement plaster 1:6 up to 3.5 m height",
    "Reinforcement 8 mm @ 150 mm c/c, 0.395 kg/m",
    "8Ø @ 150",
    "10 mm dia bars @ 200",
    "Lead up to 50 m and lift up to 1.5 m",
    "Cement slurry 3.3 kg per sqm",
    "M20/M25 grade, 20 mm aggregate, 1:1.5:3",
    "Rates to include 12 mm plaster",
    "Rate as per DSR 2023 item 11.1",
    "Holdfasts 4 nos per door, 300 mm long",
    "RS1 3000X2400",
    "FFL +450/-150",
    "Tank of 2 lakh litres capacity",
    '{"description":"tiles at the basic rate","quantity":"275.919","unit":"Sqm"}',
    '{"item": "1.1", "unit": "Sqm", "quantity": "90.698", "by_level": {"GF": "90.698"}}',
]


@pytest.mark.parametrize(("text", "sent"), SUMS)
def test_sums_of_money_are_blanked(text, sent):
    assert without_prices(text) == sent
    assert without_prices(sent) == sent  # blanked again by the gateway: nothing changes


@pytest.mark.parametrize("text", KEPT)
def test_sizes_mixes_dates_and_quantities_are_kept(text):
    assert without_prices(text) == text


@pytest.mark.parametrize("piece", ["1,2", "1,", "12 ", "rate of the tiles ", "@ 12 ", "Rs "])
def test_a_drawings_endless_text_does_not_hang_the_check(piece):
    """A drawing's text is not ours: 60,000 characters of anything are read at once (well under a
    second; a pattern tried from every character on would take minutes)."""
    text = piece * (60_000 // len(piece))
    start = time.perf_counter()
    without_prices(text)
    looks_priced(text)
    assert time.perf_counter() - start < 5


def test_our_own_words_to_the_ai_are_not_changed_by_the_blanking():
    """The gateway blanks whole prompts: BuildMetric's instructions must come through as written."""
    seen = 0
    for info in pkgutil.walk_packages(buildmetric.ai.__path__, "buildmetric.ai."):
        module = importlib.import_module(info.name)
        for name, value in vars(module).items():
            if isinstance(value, str) and ("PROMPT" in name or name in ("SYSTEM", "AGAIN")):
                assert without_prices(value) == value, (info.name, name)
                seen += 1
    assert seen >= 10


# -- the gateway: every text, whoever asks ----------------------------------------------------


class Book:
    def __init__(self):
        self.kept = {}

    def allowed(self):
        return True

    def client_data(self):
        return False

    def answer(self, key):
        return self.kept.get(key)

    def keep(self, key, record):
        self.kept[key] = record

    def log(self, entry):
        pass


PRICES = "Tiles, basic price Rs. 950/- per sqm, or 950 per sqm, @ 950/sqm"


def test_the_gateway_blanks_every_text_of_a_question_itself():
    """A caller that forgets to blank sends no price: the gateway does it for each text, and
    leaves pictures as they are."""
    client = FakeClient(anything={"ok": True})
    gateway = Gateway(client, Book())
    picture = Picture(b"png")
    asked = Question("anything", ("What is it?", picture, PRICES), {"type": "object"})
    assert gateway.ask(asked).answer == {"ok": True}
    (question,) = client.questions
    assert question.parts[0] == "What is it?" and question.parts[1] is picture
    assert "950" not in question.parts[2] and "(price)" in question.parts[2]
    # Asked with another price, it is the same question: nothing of the price is in its key.
    gateway.ask(Question("anything", ("What is it?", picture, PRICES.replace("950", "850")), {
        "type": "object"}))  # fmt: skip
    assert len(client.questions) == 1


def test_the_suggestion_tasks_send_no_price():
    client = FakeClient(
        boq_mapping={"items": []}, room_finishes={"rooms": []}, layer_roles={"layers": []}
    )
    gateway = Gateway(client, Book())
    items = [
        {"code": "1", "unit": "Sqm", "description": PRICES, "calculator": "flooring",
         "finish": "tile"},
        # The price would stand across the cut at 120 characters: blanked before the cut.
        {"code": "2", "unit": "Sqm", "description": f"{'Glazed tiles ' * 8}laid at 950 per sqm",
         "calculator": "dado", "finish": "glazed"},
    ]  # fmt: skip
    suggest_boq_mapping(gateway, items)
    suggest_room_finishes(gateway, ["TOILET"], items)
    suggest_layer_roles(gateway, ["A-WALL"])
    assert [q.task for q in client.questions] == ["boq_mapping", "room_finishes", "layer_roles"]
    assert "950" not in client.sent() and "(price)" in client.sent("room_finishes")


@pytest.fixture
def make(tmp_path):
    return lambda **answers: Asking(tmp_path, **answers)


def test_no_route_that_sends_descriptions_sends_a_price(make, tmp_path):
    """Prepare, the suggestion buttons, the AI's check and the copilot, one after the other."""
    app = make(
        boq_mapping={"items": []},
        room_finishes={"rooms": []},
        check_items={"doubts": []},
        copilot=said("Tiles."),
    )
    model = app.good(tmp_path)
    model["boq_items"][0]["description"] = PRICES
    app.model(**model)
    assert app.client.post(app.url("/ai/boq")).status_code == 200
    assert app.client.post(app.url("/ai/finishes")).status_code == 200
    app.check_ai()
    code = model["boq_items"][0]["code"]
    app.ask(f"What does item {code} cost, at 950 per sqm?")
    # Prepare asks about the items without a calculator.
    model = app.model()
    unmapped = {"code": "77", "unit": "Sqm", "description": PRICES}
    r = app.client.put(app.url("/model"), json={**model, "boq_items": [unmapped]})
    assert r.status_code == 200
    app.prepare()
    tasks = {q.task for q in app.fake.questions}
    assert tasks == {"boq_mapping", "room_finishes", "check_items", "copilot"}
    assert app.fake.asked("boq_mapping") == 2
    for task in tasks:
        assert "950" not in app.fake.sent(task), task
        assert "(price)" in app.fake.sent(task), task


def test_a_doubt_that_quotes_a_blanked_price_is_not_set_aside(make, tmp_path):
    """The AI quotes the words it was sent, "(price)" among them."""
    doubt = {"item": "1", "about": "unit", "words": "basic price (price) per sqm",
             "doubt": "It is priced per sqm.", "calculator": None}  # fmt: skip
    app = make(check_items={"doubts": [doubt]})
    model = app.good(tmp_path)
    model["boq_items"][0]["description"] = PRICES
    app.model(**model)
    view = app.check_ai()
    assert [f["text"] for f in view["findings"] if f["source"] == "ai"] == [
        "Item 1: It is priced per sqm."
    ]


# -- pages: no reader sends a picture of a priced one -----------------------------------------


@pytest.mark.parametrize("headings", [("RATE", "TOTAL"), ("RATE (RS)", "COST (RS)"), ("AMOUNT",)])
def test_a_plan_with_a_priced_table_is_never_sent(make, tmp_path, monkeypatch, headings):
    app = make()
    texts = [(60 + 80 * i, 60, text, 8) for i, text in enumerate(headings)]
    app.upload(synthetic_plan(tmp_path / "gf.pdf", monkeypatch, texts=texts))
    view = app.prepare()
    assert app.fake.questions == []
    steps = {s["kind"]: s["message"] for s in view["run"]["steps"]}
    assert steps["plan"] == PRICED


def test_a_structural_sheet_with_a_priced_table_is_never_sent(make, tmp_path):
    path = build_foundation_plan(tmp_path / "fdn.pdf", footing_heading="FOOTING DETAILS")
    write_on(path, [(60, 800, "UNIT PRICE", 8), (160, 800, "TOTAL PRICE", 8)])
    app = make()
    app.upload(path, kind="structural")
    did = app.client.get(app.url()).json()["meta"]["drawings"][0]["id"]
    app.client.post(app.url(f"/drawings/{did}/read"), json={"kind": "structural"})
    view = app.prepare()
    assert app.fake.questions == []
    assert PRICED in {s["message"] for s in view["run"]["steps"]}


def test_another_page_of_the_file_with_a_price_is_never_sent(make, tmp_path, monkeypatch):
    sheets = {"sheets": []}
    app = make(sheets=sheets, plan=plan_answer())
    path = synthetic_plan(tmp_path / "set.pdf", monkeypatch, pages=3)
    write_on(path, [(60, 60, "RATE (RS)", 8), (160, 60, "COST (RS)", 8)], page=2)
    app.upload(path)
    view = app.prepare()
    (asked,) = [q for q in app.fake.questions if q.task == "sheets"]
    ids = [p for p in asked.parts if isinstance(p, str) and p.startswith("Sheet ")]
    assert ids == ["Sheet P2:"]
    step = next(s for s in view["run"]["steps"] if s["kind"] == "sheets")
    assert any(u.startswith("Page 3: not sent, it shows") for u in step["unread"])


def test_notes_on_a_page_with_a_basic_rate_are_never_sent(make, tmp_path):
    texts = [(100, 100, "GENERAL NOTES", 8), (100, 114, "1. SKIRTING 150 MM HIGH.", 7),
             (100, 126, "2. TILES OF BASIC RATE RS. 950/SQM.", 7)]  # fmt: skip
    app = make()
    app.upload(page_of(tmp_path / "notes.pdf", texts))
    view = app.prepare()
    assert app.fake.questions == []
    assert PRICED in {s["message"] for s in view["run"]["steps"]}


def test_prices_drawn_as_lines_and_read_on_this_computer_hold_the_page_back():
    """Text drawn as lines (SHX) that local OCR read is no text of the PDF: it is looked at too."""
    from buildmetric.ai.readers import common
    from buildmetric.drawing.models import DrawingExtraction, StrokeTextHit
    from buildmetric.drawing.pdf import PageContent

    class Project:
        def content(self, did):
            return PageContent(1000, 700, 1, ["T"], spans=[], segments=[], oblique={})

        def local_text(self, did, box):
            return None

    hits = [StrokeTextHit(bbox=(0, 0, 1, 1), text=t) for t in ("RATE", "TOTAL")]
    ex = DrawingExtraction.model_construct(stroke_text=hits)
    assert common.blocked(Project(), {"id": "d1"}, ex) == PRICED
