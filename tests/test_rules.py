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
    assert rules.ref == "india_pwd_default@0.10.0"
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
    assert rules.describe("wall_plaster.sill_surface_kinds") == "window, ventilator, glazing"
    assert rules.describe("skirting.rmt_max_sill_mm") == "0"


def test_every_convention_in_the_preset_has_a_citation():
    rules = load_ruleset(PRESET)
    refs = rules.rule_refs()
    assert "wall_paint.sill_surface_kinds" in refs and "skirting.rmt_max_sill_mm" in refs
    assert "external_paint.surface_factor" in refs
    assert "status" not in refs and "citations" not in refs
    assert rules.citation_problems() == []


def test_missing_and_stale_citations_are_named():
    data = load_ruleset(PRESET).model_dump(mode="json")
    del data["citations"]["skirting.rmt_max_sill_mm"]
    data["citations"]["skirting.no_such_rule"] = "a typo"
    assert RuleSet.model_validate(data).citation_problems() == [
        "skirting.rmt_max_sill_mm: no citation",
        "citations.skirting.no_such_rule: no such rule",
    ]


def test_same_rules_ignores_names_but_not_values_or_citations():
    from datetime import date

    preset = load_ruleset(PRESET)
    renamed = preset.model_copy(update={"id": "block_c", "based_on": preset.ref})
    assert renamed.same_rules(preset)
    assert preset.confirmed("A. Engineer", date(2026, 12, 6)).same_rules(preset)
    assert "based_on" not in preset.rule_refs()  # an identity, not a convention to cite
    data = preset.model_dump(mode="json")
    data["skirting"]["rmt_max_sill_mm"] = 900
    assert not RuleSet.model_validate(data).same_rules(preset)
    data = preset.model_dump(mode="json")
    data["citations"]["skirting.rmt_max_sill_mm"] = "another clause"
    assert not RuleSet.model_validate(data).same_rules(preset)


def test_same_rules_leaves_out_a_rule_block_only_one_has():
    """A rule set written before a rule block existed (0.7.0 had no external_paint, 0.6.0 no
    amounts either) is measured alike: by that block it measures nothing (MISSING_INFO). Where
    both have the block, its values and citations still count."""
    preset = load_ruleset(PRESET)
    data = preset.model_dump(mode="json")
    del data["external_paint"]
    data["citations"] = {
        ref: text
        for ref, text in data["citations"].items()
        if not ref.startswith("external_paint.")
    }
    older = RuleSet.model_validate(data)
    assert older.same_rules(preset) and preset.same_rules(older)
    # Another value in a block the older rule set lacks: still alike (it cannot measure by it).
    data = preset.model_dump(mode="json")
    data["external_paint"]["surface_factor"] = "1.25"
    data["citations"]["external_paint.surface_factor"] = "a contract's roughcast factor"
    rough = RuleSet.model_validate(data)
    assert older.same_rules(rough)
    # Both have it with other values: not alike.
    assert not rough.same_rules(preset)
    # A block both have, written otherwise: not alike, whatever the other blocks.
    data = older.model_dump(mode="json")
    data["external_plaster"]["one_face_factor"] = "1"
    assert not RuleSet.model_validate(data).same_rules(preset)


def test_confirming_names_the_engineer_and_the_date():
    from datetime import date

    rules = load_ruleset(PRESET).confirmed(" A. Engineer ", date(2026, 12, 6))
    assert (rules.status, rules.confirmed_by, rules.confirmed_on) == (
        "CONFIRMED",
        "A. Engineer",
        date(2026, 12, 6),
    )
    again = rules.unconfirmed()
    assert again.status == "DRAFT_UNCONFIRMED"
    assert (again.confirmed_by, again.confirmed_on) == (None, None)


def _wall_finish_rules(bands):
    return WallFinishRules(
        bands=bands,
        shared_split=0.5,
        single_side_factor=1,
        exclude_dado_zone=True,
        exclude_skirting_zone=False,
        sill_surface_kinds=["window"],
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


def test_a_dado_cannot_exclude_its_own_zone():
    data = load_ruleset(PRESET).model_dump(mode="json")
    data["dado"]["exclude_dado_zone"] = True
    with pytest.raises(ValidationError, match="the dado is its own zone"):
        RuleSet.model_validate(data)


def test_a_rule_set_written_before_dado_and_openings_rules_still_loads():
    data = load_ruleset(PRESET).model_dump(mode="json")
    del data["dado"], data["openings"]
    data["citations"] = {
        ref: text
        for ref, text in data["citations"].items()
        if not ref.startswith(("dado.", "openings."))
    }
    old = RuleSet.model_validate(data)
    assert (old.dado, old.openings) == (None, None)
    # Its rules are all cited; the missing blocks are not rules that lack a citation.
    assert old.citation_problems() == []
    assert not any(ref.startswith(("dado.", "openings.")) for ref in old.rule_refs())


def test_external_plaster_and_ceiling_rules_are_cited_and_checked():
    rules = load_ruleset(PRESET)
    refs = rules.rule_refs()
    assert {
        "ceiling.measure_beam_sides",
        "external_plaster.bands",
        "external_plaster.one_face_factor",
        "external_plaster.reveal_depth_share",
        "external_plaster.sill_surface_kinds",
        "external_paint.bands",
        "external_paint.one_face_factor",
        "external_paint.reveal_depth_share",
        "external_paint.sill_surface_kinds",
        "external_paint.surface_factor",
    } <= set(refs)
    assert all(
        "IS 1200 (Part 12)" in rules.citations[r] for r in refs if r.startswith("external_plaster.")
    )
    assert all(
        "IS 1200 (Part 15)" in rules.citations[r] for r in refs if r.startswith("external_paint.")
    )
    assert rules.describe("external_plaster.one_face_factor") == "0.5"
    assert rules.describe("external_paint.surface_factor") == "1.0"
    data = rules.model_dump(mode="json")
    for share in ("0", "1.5"):
        data["external_plaster"]["reveal_depth_share"] = share
        with pytest.raises(ValidationError, match="reveal_depth_share"):
            RuleSet.model_validate(data)
    data["external_plaster"]["reveal_depth_share"] = "0.5"
    data["external_paint"]["surface_factor"] = "0"
    with pytest.raises(ValidationError, match="surface_factor"):
        RuleSet.model_validate(data)
    del data["external_paint"]["surface_factor"]
    with pytest.raises(ValidationError, match="surface_factor"):  # no default: a convention
        RuleSet.model_validate(data)
    data["external_paint"]["surface_factor"] = "1.0"
    data["external_plaster"]["bands"] = [{"max_area_m2": "3", "mode": "none"}]
    with pytest.raises(ValidationError, match="last opening band"):
        RuleSet.model_validate(data)


def test_a_rule_set_written_before_ceiling_and_external_rules_still_loads():
    data = load_ruleset(PRESET).model_dump(mode="json")
    del data["ceiling"], data["external_plaster"], data["external_paint"]
    data["citations"] = {
        ref: text
        for ref, text in data["citations"].items()
        if not ref.startswith(("ceiling.", "external_plaster.", "external_paint."))
    }
    old = RuleSet.model_validate(data)
    assert (old.ceiling, old.external_plaster, old.external_paint) == (None, None, None)
    assert old.citation_problems() == []
