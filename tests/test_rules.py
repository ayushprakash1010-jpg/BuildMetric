"""Rule sets: presets, validation and opening bands."""

from decimal import Decimal as D

import pytest
import yaml
from pydantic import ValidationError

from buildmetric.rules import RuleSet, WallFinishRules, list_presets, load_ruleset
from tests.helpers import PRESET


def test_default_preset_is_an_unconfirmed_draft():
    rules = load_ruleset(PRESET)
    assert PRESET in list_presets()
    assert rules.ref == "india_pwd_default@0.1.0"
    assert rules.status == "DRAFT_UNCONFIRMED"
    assert rules.rounding.quantity_decimals == 3


@pytest.mark.parametrize(
    ("area_m2", "mode"),
    [
        ("0.36", "none"),
        ("0.5", "none"),  # band limits are inclusive
        ("0.51", "one_face"),
        ("3.0", "one_face"),
        ("3.01", "all_faces"),
        ("4.2", "all_faces"),
    ],
)
def test_opening_band_boundaries(area_m2, mode):
    assert load_ruleset(PRESET).wall_plaster.band_for(D(area_m2)).mode == mode


def test_rules_are_described_for_the_review_sheet():
    rules = load_ruleset(PRESET)
    assert rules.describe("wall_plaster.bands") == (
        "A <= 0.5 m2: no deduction; 0.5 < A <= 3.0 m2: deduct one face; "
        "A > 3.0 m2: deduct all faces, add jambs/soffit/sill"
    )
    assert rules.describe("wall_plaster.shared_split") == "0.5"
    assert rules.describe("flooring.sill_opening_kinds") == "door"


def _wall_finish_rules(bands):
    return WallFinishRules(
        bands=bands,
        shared_split=0.5,
        single_side_factor=1,
        exclude_dado_zone=True,
        exclude_skirting_zone=False,
    )


def test_last_band_must_be_unbounded():
    with pytest.raises(ValidationError, match="last opening band"):
        _wall_finish_rules([{"max_area_m2": 0.5, "mode": "none"}])


def test_band_limits_must_increase():
    with pytest.raises(ValidationError, match="strictly increasing"):
        _wall_finish_rules(
            [
                {"max_area_m2": 3.0, "mode": "one_face"},
                {"max_area_m2": 0.5, "mode": "none"},
                {"max_area_m2": None, "mode": "all_faces"},
            ]
        )


def test_confirmed_rule_set_records_who_and_when():
    data = load_ruleset(PRESET).model_dump(mode="json")
    data["status"] = "CONFIRMED"
    with pytest.raises(ValidationError, match="confirmed_by"):
        RuleSet.model_validate(data)
    data.update(confirmed_by="Engineer-in-charge", confirmed_on="2026-12-01")
    assert RuleSet.model_validate(data).status == "CONFIRMED"


def test_rule_set_keys_are_strict():
    data = load_ruleset(PRESET).model_dump(mode="json")
    data["wall_plaster"]["shared_splt"] = 0.5
    with pytest.raises(ValidationError, match="shared_splt"):
        RuleSet.model_validate(data)


def test_rule_set_can_be_loaded_from_a_project_file(tmp_path):
    data = load_ruleset(PRESET).model_dump(mode="json")
    data["id"] = "project_specific"
    data["wall_plaster"]["shared_split"] = "1.0"
    path = tmp_path / "project_rules.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")

    rules = load_ruleset(path)
    assert rules.id == "project_specific"
    assert rules.wall_plaster.shared_split == D("1.0")


def test_unknown_preset_names_the_available_ones():
    with pytest.raises(ValueError, match="india_pwd_default"):
        load_ruleset("no_such_preset")
