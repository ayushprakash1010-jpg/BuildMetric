"""Building model validation: strict keys and cross-references fail loudly."""

import pytest
from pydantic import ValidationError

from buildmetric.inputs import load_model, validate_model_data
from tests.helpers import SAMPLE, item, level, make_model, opening, room, wall

FLOOR_ITEM = item("5", "flooring", finish="vitrified")


def test_sample_model_loads():
    model, sha256 = load_model(SAMPLE)
    assert [lv.id for lv in model.levels] == ["GF", "FF"]
    assert len(model.boq_items) == 15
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
        # "also" parts are items of the same code and unit, and as strict
        (item("5", "flooring", finish="kota", also=[{"calculator": "manual"}]), "cannot be manual"),
        (item("5", "flooring", finish="kota", also=[{"calculator": "skirting"}]), "needs 'finish'"),
        (
            item("6", "brickwork", unit="Cum", also=[{"calculator": "flooring", "finish": "kota"}]),
            "not valid for calculator",
        ),
        (
            item("5", "flooring", finish="kota", also=[{"calculator": "skirting", "finsh": "k"}]),
            "finsh",
        ),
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


def _raw(**parts):
    return {
        "project": {"name_of_work": "T", "building": "B"},
        "levels": [level()],
        "boq_items": [FLOOR_ITEM],
        **parts,
    }


def test_problems_name_the_entry_and_list_every_broken_reference():
    model, problems = validate_model_data(_raw(rooms=[room("R1"), {**room("R2"), "name": None}]))
    assert model is None
    assert problems == ["rooms[1] R2 > name: Input should be a valid string"]

    raw = _raw(rooms=[room("R1", level="XX")], openings=[opening("O1", "D2", spaces=["R9"])])
    assert validate_model_data(raw)[1] == [
        "room R1: unknown level 'XX'",
        "opening O1: unknown space 'R9'",
    ]
    assert validate_model_data(["not", "a", "mapping"])[1] == [
        "expected a mapping (YAML/JSON object) at the top level"
    ]


def test_same_room_group_on_both_sides_needs_two_rooms():
    door = opening("O1", "D1", spaces=["R", "R"], wall_thickness_mm=230)
    twins = make_model(rooms=[room("R", count=2)], openings=[door], items=[FLOOR_ITEM])
    assert twins.openings[0].spaces == ["R", "R"]  # a door between two rooms of the group
    with pytest.raises(ValidationError, match="the same space is listed twice"):
        make_model(rooms=[room("R")], openings=[door], items=[FLOOR_ITEM])
