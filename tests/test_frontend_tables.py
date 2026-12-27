"""The page's names of the calculators and what each takes, against the model's: a calculator added
to the model must have a name to choose it by, and the fields it takes must be offered."""

import re
from typing import get_args

from buildmetric.model import building, floors
from tests.frontend import constant


def _names(body: str) -> list[str]:
    return re.findall(r'"([a-z_]+)"', body)


def test_every_calculator_has_one_name_in_one_group():
    groups = constant("CALCULATOR_GROUPS", r"\{(.*?)\n\}")
    named = re.findall(r'([a-z_]+): "([^"]+)"', groups)
    assert sorted(c for c, _ in named) == sorted(get_args(building.CalculatorName))
    labels = [label for _, label in named]
    assert len(set(labels)) == len(labels)  # two told apart by their names alone
    assert dict(named)["wall_plaster"] == "Wall plaster"
    assert dict(named)["wall_paint"] == "Wall paint"


def test_the_page_counts_what_is_on_a_level_as_the_server_does():
    listed = re.findall(r'(\w+): \["([^"]+)", "([^"]+)"\]', constant("ON_LEVEL", r"\{(.*?)\n\}"))
    assert {key: (one, many) for key, one, many in listed} == floors.ON_LEVEL


def test_the_page_asks_a_calculator_for_what_the_model_does():
    rooms = _names(constant("ROOM_CALCULATORS", r"\[(.*?)\]"))
    assert tuple(rooms) == building.ROOM_CALCULATORS
    finish = _names(constant("FINISH_CALCULATORS", r"\[(.*?)\]"))
    assert (*rooms, *finish) == building.FINISH_CALCULATORS
    tagged = _names(constant("TAGGED_CALCULATORS", r"\[(.*?)\]"))
    assert sorted(tagged) == sorted(building.TAGGED_CALCULATORS)
