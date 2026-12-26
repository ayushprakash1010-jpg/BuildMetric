"""What the app says to a person who fills a model in for the first time: what is missing or
mistyped in plain words (never the validator's own), where it is put right, and what stays on
the computer."""

import copy
import re

import pytest
from fastapi.testclient import TestClient

from buildmetric.app import create_app
from buildmetric.inputs import validate_model_data
from tests.frontend import scripts
from tests.helpers import item, make_model, room, wall

#: The validator's own words: a person who fills in a table reads none of them.
RAW = re.compile(
    r"Input should|Field required|List should|Extra inputs|validation|instance of|String should"
    r"|unable to|valid (?:string|integer|list|dictionary|decimal|boolean|number)|Decimal"
)


def _raw(**changes):
    model = make_model(
        rooms=[room("R1", 3600, 3200, finishes={"flooring": "vit"}), room("R2", 3000, 3000)],
        walls=[wall("W1", 4000, 230)],
        items=[item("1", "flooring", finish="vit")],
    ).model_dump(mode="json")
    return {**model, **changes}


def _problems(raw):
    model, problems = validate_model_data(raw)
    assert model is None
    return problems


def test_a_new_project_is_told_what_to_add_first(tmp_path):
    client = TestClient(create_app(tmp_path / "data", ai_enabled=False))
    pid = client.post("/api/projects", json={"name": "Hostel"}).json()["id"]
    problems = client.get(f"/api/projects/{pid}").json()["problems"]
    assert "levels: add at least one level (floor), with its id and name" in problems
    assert "boq_items: add at least one BOQ item" in problems
    assert not [p for p in problems if RAW.search(p)]


@pytest.mark.parametrize(
    ("path", "value", "said"),
    [
        (("rooms", 1, "name"), None, "rooms[1] R2 > name: not filled in"),
        (("rooms", 1, "length_mm"), "3.2m", "must be a whole number, not '3.2m'"),
        (("rooms", 1, "length_mm"), 3200.5, "must be a whole number, not 3200.5"),
        (("rooms", 1, "length_mm"), -5, "must be more than 0, not -5"),
        (("boq_items", 0, "unit"), "sqft", "must be one of 'Sqm', 'Cum', 'Rmt'"),
        (("boq_items", 0, "unit"), None, "boq_items[0] 1 > unit: not filled in"),
        (("rooms", 1, "colour"), "red", "rooms[1] R2 > colour: not a field BuildMetric knows"),
        (("rooms",), None, "rooms: must be a list"),
        (("rooms", 1), "R2", "rooms[1]: must be an entry with its fields"),
    ],
)
def test_problems_are_said_in_plain_words(path, value, said):
    raw = _raw()
    node = raw
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    problems = _problems(raw)
    assert any(said in p for p in problems), problems
    assert not [p for p in problems if RAW.search(p)], problems


def _places(node, path=()):
    pairs = node.items() if isinstance(node, dict) else enumerate(node)
    for key, value in pairs:
        yield (*path, key)
        if isinstance(value, dict | list):
            yield from _places(value, (*path, key))


@pytest.mark.parametrize("bad", [None, "abc", -5, 1.5, [], {"x": 1}], ids=str)
def test_no_field_answers_in_the_words_of_the_validator(bad):
    """Every field of a model, wrong in every simple way: what is said is never raw."""
    base = _raw()
    for path in list(_places(base)):
        raw = copy.deepcopy(base)
        node = raw
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = bad
        _, problems = validate_model_data(raw)
        assert not [p for p in problems if RAW.search(p)], (path, problems)


def test_a_file_without_a_part_says_which():
    raw = _raw()
    del raw["boq_items"]
    assert _problems(raw) == ["boq_items: add at least one BOQ item"]
    raw = _raw()
    del raw["project"]["name_of_work"]
    assert _problems(raw) == ["project > name_of_work: not filled in"]


def test_an_estimate_without_a_block_is_told_so(tmp_path):
    client = TestClient(create_app(tmp_path / "data", ai_enabled=False))
    body = {"info": {"name_of_work": "Campus"}, "blocks": []}
    refused = client.post("/api/estimates", json=body)
    assert refused.status_code == 422
    assert refused.json()["detail"]["problems"] == ["blocks: add at least one block"]


@pytest.mark.parametrize(("hosted", "kept"), [(False, "here"), (True, "hosted")])
def test_the_page_knows_where_the_projects_are_kept(tmp_path, hosted, kept):
    """The home page says what stays on this computer: with the projects on hosted stores, or
    with the AI allowed, "everything" does not."""
    client = TestClient(create_app(tmp_path / "data", ai_enabled=False, hosted=hosted))
    assert client.get("/api/info").json()["kept"] == kept


def test_the_page_never_says_that_everything_stays_here():
    for path, text in scripts().items():
        assert "Everything stays on this computer." not in text, path
