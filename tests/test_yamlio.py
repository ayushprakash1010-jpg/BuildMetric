"""Stored models are YAML: read and written in C where PyYAML has it, and parsed once for all the
steps of one request (a 300-room model took 2.5 s for each edit, nearly all of it parsing)."""

import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from buildmetric import yamlio
from buildmetric.app.api import create_app
from buildmetric.inputs import load_model
from tests.helpers import item, make_model, room

ROOT = Path(__file__).parents[1]
FILES = [*(ROOT / "examples").glob("*.yaml"), *(ROOT / "src").rglob("*.yaml")]


def raw_model():
    rooms = [room(f"R{n}", finishes={"flooring": "TILE"}) for n in range(3)]
    items = [item("1", "flooring", finish="TILE")]
    return make_model(rooms=rooms, items=items).model_dump(mode="json")


#: What a table's cell may hold that YAML could take for something else, or lose.
AWKWARD = [
    "1.10",
    "9.10",
    "3-4",
    "2024-01-01",
    "1:30",
    "0x1F",
    "No",
    "null",
    "~",
    "- x",
    "a: b",
    "#1",
    "'quoted'",
    '"',
    " lead",
    "trail ",
    "two\nlines\n",
    "tab\there",
    "₹ ½ Ø é",
    "😀",
    "\u2028",
    "\x85",
    "\ufeff",
    "\x07",
    "long text " * 40,
]


def test_yaml_is_read_and_written_in_c_where_pyyaml_has_it():
    assert yaml.__with_libyaml__, "the wheels of PyYAML come with libyaml"
    assert yamlio.READER is yaml.CSafeLoader and yamlio.WRITER is yaml.CSafeDumper


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_file_reads_and_writes_as_with_the_python_parser(path):
    data = path.read_bytes()
    loaded = yamlio.load(data)
    assert loaded == yaml.safe_load(data)
    written = yamlio.dump(loaded)
    assert written == yaml.safe_dump(loaded, sort_keys=False, allow_unicode=True, width=100)
    assert yamlio.load(written) == loaded


@pytest.mark.parametrize("text", AWKWARD)
def test_awkward_text_comes_back_as_it_was(text):
    data = {"v": text, "list": [text, {text: 1}]}
    written = yamlio.dump(data).encode("utf-8")
    assert yamlio.load(written) == data
    assert yaml.safe_load(written) == data  # and for a computer whose PyYAML has no libyaml


@pytest.fixture
def parsed(monkeypatch):
    """How often a building model was parsed."""
    calls = []

    def load(stream, Loader, real=yaml.load):
        loaded = real(stream, Loader=Loader)
        if isinstance(loaded, dict) and "rooms" in loaded:
            calls.append(1)
        return loaded

    monkeypatch.setattr(yaml, "load", load)
    return calls


def test_the_stored_model_is_parsed_once_for_an_edit(tmp_path, parsed):
    """The save compares with the model before, and the readiness that follows reads the model
    for the takeoff, for the rule set, for the checks and for their list: four times the same."""
    client = TestClient(create_app(data_dir=tmp_path))
    pid = client.post("/api/projects", json={"name": "Large"}).json()["id"]
    model = raw_model()
    assert client.put(f"/api/projects/{pid}/model", json=model).json()["problems"] == []
    assert client.get(f"/api/projects/{pid}/preflight").status_code == 200

    parsed.clear()
    model["rooms"][0]["length_mm"] += 100
    client.put(f"/api/projects/{pid}/model", json=model)
    shown = client.get(f"/api/projects/{pid}/preflight").json()
    assert len(parsed) == 1  # the new version; the one before was read already
    assert client.get(f"/api/projects/{pid}").json()["model"]["rooms"][0] == model["rooms"][0]
    assert client.get(f"/api/projects/{pid}/preflight").json() == shown
    assert len(parsed) == 1


def test_who_reads_the_stored_model_gets_a_copy_of_their_own(tmp_path):
    app = create_app(data_dir=tmp_path)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "Copy"}).json()["id"]
    client.put(f"/api/projects/{pid}/model", json=raw_model())
    store = app.state.store
    first = store.model(pid)
    first["rooms"][0]["name"] = "changed, never saved"
    first["rooms"].append({})
    assert store.model(pid)["rooms"] == raw_model()["rooms"]
    data = store.model_bytes(pid)
    yamlio.load_stored(data)["rooms"].clear()
    assert yamlio.load_stored(data)["rooms"] == raw_model()["rooms"]


HAND_WRITTEN = """
project: {name_of_work: Synthetic, building: Block A}
levels: [{id: GF, name: Ground Floor, plaster_height_mm: 3000}]
rooms:
  - {id: R1, level: GF, name: Room, length_mm: 4000, breadth_mm: 3000, finishes: {flooring: TILE}}
boq_items:
  - {code: 9.1, description: Tile flooring, unit: Sqm, calculator: flooring, finish: TILE}
  - code: 9.10
    description: Cleaning the floor
    unit: Sqm
    calculator: derived
    derived: [{level: GF, from_item: 9.1, description: As item 9.1}]
  - {code: 9.100, description: Polishing, unit: Sqm, calculator: same_as, same_as: 9.10}
  - {code: 63, description: Later, unit: Nos, calculator: not_measured}
"""


def test_item_numbers_in_a_file_are_read_as_they_are_written(tmp_path):
    """``code: 9.10`` without quotes is the number 9.1 in YAML: two items had one number, or an
    item was billed under another's."""
    path = tmp_path / "model.yaml"
    path.write_text(HAND_WRITTEN, encoding="utf-8")
    model, _ = load_model(path)
    assert [i.code for i in model.boq_items] == ["9.1", "9.10", "9.100", "63"]
    assert model.boq_items[1].derived[0].from_item == "9.1"
    assert model.boq_items[2].same_as == "9.10"
    # Written again they are text, in quotes, for any other reader too.
    again = yaml.safe_load(yamlio.dump(yamlio.load(HAND_WRITTEN)))
    assert [i["code"] for i in again["boq_items"]] == ["9.1", "9.10", "9.100", "63"]


@pytest.mark.parametrize(
    ("written", "code"),
    [
        ("9.10", "9.10"),
        ("'9.10'", "9.10"),
        ("010", "010"),  # an octal 8 to YAML
        ("1:30", "1:30"),  # 90 to YAML: thirty past one in base 60
        ("1e3", "1e3"),
        ("0x1F", "0x1F"),
        ("1_000", "1_000"),
        ("2024-01-02", "2024-01-02"),
        ("5.1(a)", "5.1(a)"),
        ("null", None),
        ("", None),
        ("~", None),
    ],
)
def test_an_item_number_is_the_text_of_the_file(written, code):
    assert yamlio.load(f"code: {written}")["code"] == code
    assert yamlio.load(f"boq_items: [{{code: {written or 'null'}, qty: 9.10}}]") == {
        "boq_items": [{"code": code, "qty": 9.1}]  # other numbers are numbers
    }


def test_the_item_numbers_of_a_bills_quantities_too():
    bill = yamlio.load("progress: [{bill: RA 1, quantities: {9.1: 10, 9.10: 12.5, '9.2': 3}}]")
    assert bill["progress"][0]["quantities"] == {"9.1": 10, "9.10": 12.5, "9.2": 3}


def test_yaml_that_is_no_model_is_refused_as_yaml():
    for source in ("? [a, b]\n: 1", "a: [1", "{a: 1}: 2", "a: !!python/object:os.system {}"):
        with pytest.raises(yaml.YAMLError):
            yamlio.load(source)


def test_yaml_is_read_and_written_in_one_place():
    """Read otherwise, an item number loses its last zero, and a large model takes seconds."""
    elsewhere = [
        path.name
        for path in (ROOT / "src").rglob("*.py")
        if path.name != "yamlio.py"
        and re.search(r"\byaml\.(safe_|full_|unsafe_)?(load|dump)", path.read_text("utf-8"))
    ]
    assert elsewhere == []


#: 9 lines that stand for ten million values ("billion laughs"), and what else a file of a few
#: hundred bytes can do through aliases.
LAUGHS = "a0: &a0 [x, x, x, x, x, x, x, x, x, x]\n" + "".join(
    f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 10)}]\n" for n in range(1, 7)
)
ALIASES = {
    "expanding": LAUGHS,
    "a part used twice": "rooms: [&r {id: R1}]\nwalls: [*r]\n",
    "a text used twice": "rooms: [{id: &r R1}, {id: *r}]\n",
    "merged": "base: &b {level: GF}\nrooms: [{<<: *b, id: R1}]\n",
    "itself": "rooms: &r [*r]\n",
}


@pytest.mark.parametrize("source", ALIASES.values(), ids=ALIASES)
def test_a_file_that_repeats_itself_by_aliases_is_refused(source):
    for given in (source, source.encode("utf-8"), source.encode("utf-16")):
        with pytest.raises(yaml.YAMLError, match=r"alias.*in full") as caught:
            yamlio.load(given)
        assert isinstance(caught.value, ValueError)
        assert re.search(r"line \d+", str(caught.value))


def test_an_ampersand_or_a_star_in_a_text_is_no_alias():
    source = "a: Providing & fixing\nb: '*as directed*'\nc: [&unused 1, 2 * 3]\n"
    assert yamlio.load(source) == {
        "a": "Providing & fixing",
        "b": "*as directed*",
        "c": [1, "2 * 3"],
    }


def test_no_file_written_here_has_an_alias():
    """What the data shares is written out each time: every file written can be read again."""
    shared = {"flooring": "TILE", "marks": [1, 2]}
    data = {"rooms": [{"id": "R1", "finishes": shared}, {"id": "R2", "finishes": shared}]}
    text = yamlio.dump(data)
    assert "&" not in text and "*" not in text
    assert yamlio.load(text) == data


@pytest.mark.parametrize(
    ("source", "says"),
    [
        ("on: 2026-13-45", "2026-13-45"),  # was ValueError: a 500 for a slip of the pen
        ("at: 2026-01-02T99:00:00Z", "2026-01-02T99:00:00Z"),
        ("a: 1\nb: !!int x", "line 2"),
        ("a: !!float x", "line 1"),
        ("a: !!bool x", "line 1"),  # KeyError
        ("a: " + "1" * 5000, "1111"),  # more digits than Python reads
        ("a: " + "[" * 900 + "]" * 900, "deep"),  # read, and then too deep for whoever copies it
        ("a: " + "[" * 100_000, ""),
    ],
    ids=["date", "time", "int", "float", "bool", "digits", "nested", "nested-far"],
)
def test_what_cannot_be_read_is_an_error_of_the_file(source, says):
    with pytest.raises(yaml.YAMLError) as caught:
        yamlio.load(source)
    assert says in str(caught.value) and len(str(caught.value)) < 400


def test_an_upload_with_aliases_is_refused_and_nothing_is_stored(tmp_path):
    """280 bytes made a model of 4.7 MB, sent back whole (finding 20 of the December 2026
    audit); a date of month 13 was a server error."""
    app = create_app(data_dir=tmp_path)
    client = TestClient(app, raise_server_exceptions=False)
    pid = client.post("/api/projects", json={"name": "Aliases"}).json()["id"]
    before = app.state.store.model_bytes(pid)
    for source in (*ALIASES.values(), "info: {date: 2026-13-45}", "a: " + "[" * 900 + "]" * 900):
        for path in ("model.yaml", "ruleset.yaml"):
            file = {"file": (path, source.encode("utf-8"))}
            answer = client.post(f"/api/projects/{pid}/{path}", files=file)
            assert answer.status_code == 400, (path, source[:40], answer.text[:200])
            assert answer.json()["detail"].startswith("not valid YAML: ")
            assert len(answer.content) < 1000
    assert app.state.store.model_bytes(pid) == before
    assert not client.get(f"/api/projects/{pid}/ruleset").json()["own"]


def test_a_model_stored_with_aliases_before_still_opens(tmp_path):
    """A file uploaded with aliases was stored with them. It stays readable, and has none after
    the next save; one that would expand without end is refused here too."""
    app = create_app(data_dir=tmp_path)
    client = TestClient(app, raise_server_exceptions=False)
    pid = client.post("/api/projects", json={"name": "Before"}).json()["id"]
    model = raw_model()
    shared = model["rooms"][0]["finishes"]
    for r in model["rooms"]:
        r["finishes"] = shared
    text = yaml.safe_dump(model, sort_keys=False)
    assert "*id001" in text
    store = app.state.store
    store.docs.put(f"projects/{pid}/model.yaml", text.encode("utf-8"))
    assert client.get(f"/api/projects/{pid}").json()["model"] == model
    assert client.post(f"/api/projects/{pid}/takeoff").status_code == 200
    model["rooms"][0]["length_mm"] += 100
    assert client.put(f"/api/projects/{pid}/model", json=model).status_code == 200
    assert b"*id" not in store.model_bytes(pid)
    (version,) = client.get(f"/api/projects/{pid}/history").json()  # as it was before the save
    answer = client.post(f"/api/projects/{pid}/history/{version['id']}/restore")
    assert answer.status_code == 200, answer.text

    for source in (ALIASES["expanding"], ALIASES["itself"]):
        with pytest.raises(yaml.YAMLError, match="alias"):
            yamlio.load(source, stored=True)
