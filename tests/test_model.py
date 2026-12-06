"""Building model validation: strict keys and cross-references fail loudly."""

import pytest
from pydantic import ValidationError

from buildmetric.inputs import load_model
from tests.helpers import SAMPLE, item, level, make_model, opening, room, wall

FLOOR_ITEM = item("5", "flooring", finish="vitrified")


def test_sample_model_loads():
    model, sha256 = load_model(SAMPLE)
    assert [lv.id for lv in model.levels] == ["GF", "FF"]
    assert len(model.boq_items) == 11
    assert len(sha256) == 64


def test_misspelt_key_fails_loudly():
    with pytest.raises(ValidationError, match="plaster_hieght_mm"):
        make_model(levels=[level(plaster_hieght_mm=3000)], items=[FLOOR_ITEM])


def test_numeric_boq_code_is_read_as_text():
    # YAML reads `code: 12` as a number; BOQ numbers are identifiers.
    model = make_model(items=[item(12, "flooring", finish="vitrified")])
    assert model.boq_items[0].code == "12"


@pytest.mark.parametrize(
    ("bad_item", "message"),
    [
        (item("1", "flooring", unit="Cum", finish="vitrified"), "not valid for calculator"),
        (item("2", "wall_plaster"), "needs 'finish'"),
        (item("3", "flooring", finish="kota", thickness_mm=[230]), "only apply to brickwork"),
        (item("4", "manual", unit="Nos"), "needs 'extra_lines'"),
    ],
)
def test_boq_item_validation(bad_item, message):
    with pytest.raises(ValidationError, match=message):
        make_model(items=[bad_item])


def test_all_broken_references_are_reported_together():
    with pytest.raises(ValidationError) as excinfo:
        make_model(
            rooms=[room("R1", level="XX", finishes={"floring": "kota"})],
            openings=[opening("O1", "D1", spaces=["R9", "R9"], wall="W9")],
            walls=[wall("W1", 1000, 230), wall("W1", 2000, 230)],
            items=[FLOOR_ITEM],
        )
    message = str(excinfo.value)
    for expected in (
        "duplicate wall id: W1",
        "room R1: unknown level 'XX'",
        "room R1: 'floring' is not a room calculator",
        "opening O1: the same space is listed twice",
        "opening O1: unknown space 'R9'",
        "opening O1: unknown wall 'W9'",
    ):
        assert expected in message


def test_opening_and_its_spaces_share_a_level():
    with pytest.raises(ValidationError, match="space 'R1' is on level GF, the opening is on FF"):
        make_model(
            levels=[level("GF"), level("FF", "First Floor")],
            rooms=[room("R1")],
            openings=[opening("O1", "D1", level="FF", spaces=["R1"])],
            items=[FLOOR_ITEM],
        )


def test_tag_missing_from_the_schedule_still_loads():
    # Drawings often tag openings that the schedule forgets. The model must load so the omission
    # is reported (TAG_NOT_IN_SCHEDULE) rather than blocking every other quantity.
    model = make_model(
        rooms=[room("R1", finishes={"flooring": "vitrified"})],
        openings=[opening("O1", "G7", spaces=["R1"])],
        items=[FLOOR_ITEM],
    )
    assert model.openings[0].type == "G7"


def test_model_file_must_be_a_mapping(tmp_path):
    path = tmp_path / "model.yaml"
    path.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(ValueError, match="expected a YAML mapping"):
        load_model(path)
