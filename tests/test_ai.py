"""AI suggestion tasks, with a fake model (no network)."""

import re

from buildmetric.ai.tasks import suggest_boq_mapping, suggest_layer_roles


class EchoModel:
    """Answers every BOQ code or layer it is asked about, and records the prompts."""

    def __init__(self):
        self.prompts = []

    def generate_json(self, prompt, schema, *, task):
        self.prompts.append(prompt)
        if task == "boq_mapping":
            codes = re.findall(r"^(\S+) \| ", prompt, flags=re.M)
            return {
                "items": [
                    {
                        "code": c,
                        "calculator": "flooring",
                        "finish": f"tile{int(c) % 2}",
                        "confidence": 0.9,
                        "reason": "flooring",
                    }
                    for c in codes
                ]
            }, None
        layers = prompt.split("Layers:\n", 1)[1].split()
        return {"layers": [{"name": n, "role": "other"} for n in layers]}, None


def test_long_boq_is_asked_in_batches_and_nothing_is_dropped():
    items = [
        {"code": str(i), "unit": "Sqm", "description": f"Tile flooring {i}"} for i in range(1, 131)
    ]
    model = EchoModel()
    found = suggest_boq_mapping(model, items)
    assert len(model.prompts) == 3  # 130 items: 60 + 60 + 10
    assert [s.code for s in found] == [str(i) for i in range(1, 131)]
    # Keys chosen in the first batch are offered to the later ones, so a material keeps its key.
    assert "Finish keys already chosen" not in model.prompts[0]
    assert "reuse them for the same material): tile1, tile0." in model.prompts[1]


def test_answers_for_items_not_asked_or_given_twice_are_ignored():
    class Chatty(EchoModel):
        def generate_json(self, prompt, schema, *, task):
            answer, _ = super().generate_json(prompt, schema, task=task)
            answer["items"] += [dict(answer["items"][0]), {**answer["items"][0], "code": "999"}]
            return answer, None

    items = [{"code": "1", "unit": "Sqm", "description": "Tile flooring"}]
    assert [s.code for s in suggest_boq_mapping(Chatty(), items)] == ["1"]


def test_many_layers_are_all_asked():
    layers = [f"LAYER-{i}" for i in range(75)]
    model = EchoModel()
    found = suggest_layer_roles(model, layers)
    assert len(model.prompts) == 2
    assert sorted(s.layer for s in found) == sorted(layers)


def test_door_and_window_suggestions_keep_only_valid_kinds():
    class Doors(EchoModel):
        def generate_json(self, prompt, schema, *, task):
            self.prompts.append(prompt)
            answer = [
                {"code": "46", "calculator": "openings", "kinds": ["door", "gate"]},
                {"code": "47", "calculator": "openings", "kinds": None},
                {"code": "61", "calculator": "dado", "finish": "Ceramic", "kinds": ["door"]},
            ]
            return {"items": [{**a, "confidence": 0.8, "reason": "r"} for a in answer]}, None

    items = [
        {"code": "46", "unit": "Sqm", "description": "Flush door shutters"},
        {"code": "47", "unit": "Nos", "description": "Fittings"},
        {"code": "61", "unit": "Sqm", "description": "Glazed tiles in dado"},
    ]
    model = Doors()
    shutters, fittings, tiles = suggest_boq_mapping(model, items)
    assert (shutters.calculator, shutters.kinds) == ("openings", ["door"])  # "gate" is no kind
    # No kinds: still a door/window item, flagged for a person to say which openings.
    assert (fittings.calculator, fittings.kinds) == ("openings", None)
    assert fittings.notes == ["Which openings it measures is unclear: set its tags or kinds."]
    # Kinds belong to door/window items only; a dado item gets a finish key.
    assert (tiles.calculator, tiles.finish, tiles.kinds) == ("dado", "ceramic", None)
    assert "- dado: wall tiles" in model.prompts[0]
    assert "- openings: door and window" in model.prompts[0]
