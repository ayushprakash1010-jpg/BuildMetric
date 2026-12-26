"""Stored models are YAML: read and written in C where PyYAML has it, and parsed once for all the
steps of one request (a 300-room model took 2.5 s for each edit, nearly all of it parsing)."""

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from buildmetric import yamlio
from buildmetric.app.api import create_app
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
