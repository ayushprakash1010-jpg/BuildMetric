"""What can go missing with every line still CALCULATED: an opening counted once in fourteen rooms
alike, a window on no external face, one room without the plaster the others have. The takeoff
says so (its issues, the Review sheet, the Check tab); it changes no quantity and no status."""

from decimal import Decimal

import pytest

from buildmetric.model.enums import Severity, Status
from tests.helpers import (
    item,
    item_result,
    level,
    make_model,
    opening,
    opening_type,
    room,
    rules,
    takeoff,
    wall,
)

D1 = opening_type("D1", "door", 1000, 2100)
W1 = opening_type("W1", "window", 1500, 1200, 900)
V1 = opening_type("V1", "ventilator", 600, 450, 2100)
PLASTER = item("7", "wall_plaster", finish="cp12")
EXTERNAL = item("9", "external_plaster", finish="cp20")


def found(result, code):
    return [i for i in result.issues if i.code == code]


# -- counts -----------------------------------------------------------------------------------


def rooms_with_doors(rooms, doors, **kw):
    """``rooms`` rooms alike of 4000 x 3000, 3000 high, with ``doors`` doors in all."""
    return make_model(
        rooms=[room("R1", 4000, 3000, count=rooms, finishes={"wall_plaster": "cp12"})],
        openings=[opening("O1", "D1", spaces=["R1"], count=doors, **kw)],
        opening_types=[D1],
        items=[PLASTER],
    )


def test_one_door_in_fourteen_rooms_alike_is_flagged():
    result = takeoff(rooms_with_doors(14, 1))
    # The arithmetic stays as entered: 14 x 14.0 x 3.0 = 588.000, less half of one door
    # (0.5 x 1.0 x 2.1 = 1.050). With a door in each room: 588.000 - 14 x 1.050 = 573.300.
    assert item_result(result, "7").total == Decimal("586.950")
    assert {ln.status for ln in item_result(result, "7").lines} == {Status.CALCULATED}
    (issue,) = found(result, "OPENING_COUNT_MISMATCH")
    assert issue.severity == Severity.WARNING
    assert issue.entities == ["O1", "R1"]
    assert "R1" in issue.message and "14" in issue.message and "D1" in issue.message


@pytest.mark.parametrize("doors", [14, 28])
def test_a_count_that_shares_out_evenly_is_not_flagged(doors):
    assert found(takeoff(rooms_with_doors(14, doors)), "OPENING_COUNT_MISMATCH") == []


def test_openings_entered_one_by_one_are_added_up():
    """Two rooms alike, their two doors drawn as two entries: one each."""
    model = make_model(
        rooms=[room("R1", 4000, 3000, count=2, finishes={"wall_plaster": "cp12"})],
        openings=[opening("O1", "D1", spaces=["R1"]), opening("O2", "D1", spaces=["R1"])],
        opening_types=[D1],
        items=[PLASTER],
    )
    assert found(takeoff(model), "OPENING_COUNT_MISMATCH") == []
    # A door between two of the four rooms of an entry stands in both: 2 doors, 4 rooms.
    model = make_model(
        rooms=[room("R1", 4000, 3000, count=4, finishes={"wall_plaster": "cp12"})],
        openings=[opening("O1", "D1", spaces=["R1", "R1"], count=2)],
        opening_types=[D1],
        items=[PLASTER],
    )
    assert found(takeoff(model), "OPENING_COUNT_MISMATCH") == []


def test_walls_alike_and_faces_alike_are_checked_too():
    model = make_model(
        walls=[wall("W-1", 5000, 230, count=3)],
        openings=[opening("O1", "W1", wall="W-1", count=2)],
        opening_types=[W1],
        items=[item("1", "brickwork", "Cum", thickness_mm=[230])],
    )
    result = takeoff(model)
    (issue,) = found(result, "OPENING_COUNT_MISMATCH")
    assert issue.entities == ["O1", "W-1"] and "W1" in issue.message
    # 3 x 5.0 x 0.23 x 2.8 = 9.660, less 2 x 1.5 x 0.23 x 1.2 = 0.828.
    assert item_result(result, "1").total == Decimal("8.832")

    ducts = {"id": "E1", "level": "GF", "description": "Ducts", "length_mm": 8000, "count": 3,
             "height_mm": 3000, "finish": "cp20", "openings": ["O1"]}  # fmt: skip
    model = make_model(
        rooms=[room("R1", finishes={"wall_plaster": "cp12"})],
        openings=[opening("O1", "V1", spaces=["R1"], count=2)],
        opening_types=[V1],
        external_faces=[ducts],
        items=[PLASTER, EXTERNAL],
    )
    (issue,) = found(takeoff(model), "OPENING_COUNT_MISMATCH")
    assert issue.entities == ["O1", "E1"]


def test_a_count_nothing_deducts_by_is_not_flagged():
    """A room measured for its ceiling only: no opening matters to it."""
    model = make_model(
        rooms=[room("R1", count=14, finishes={"ceiling_plaster": "cp6"})],
        openings=[opening("O1", "D1", spaces=["R1"])],
        opening_types=[D1],
        items=[item("8", "ceiling_plaster", finish="cp6")],
    )
    assert found(takeoff(model), "OPENING_COUNT_MISMATCH") == []


# -- external faces ----------------------------------------------------------------------------


def outside(listed, *, items=(PLASTER, EXTERNAL), levels=None, **face):
    """Two rooms with a window each to the outside, a small ventilator, and a door between them;
    one external face with ``listed`` openings."""
    faces = [
        {"id": "E1", "level": "GF", "description": "Outside", "length_mm": 30000,
         "height_mm": 3300, "finish": "cp20", "openings": list(listed), **face}
    ]  # fmt: skip
    return make_model(
        levels=levels or [level()],
        rooms=[
            room("R1", finishes={"wall_plaster": "cp12"}),
            room("R2", finishes={"wall_plaster": "cp12"}),
        ],
        openings=[
            opening("O1", "W1", spaces=["R1"], count=2),
            opening("O2", "W1", spaces=["R2"]),
            opening("O3", "D1", spaces=["R1", "R2"]),
        ],
        opening_types=[W1, D1],
        external_faces=faces,
        items=list(items),
    )


def test_a_window_on_no_external_face_is_flagged():
    result = takeoff(outside([]))
    # 30.0 x 3.3 = 99.000, with nothing deducted: three windows of 1.5 x 1.2 are left in.
    assert item_result(result, "9").total == Decimal("99.000")
    (issue,) = found(result, "OPENING_NOT_ON_FACE")
    assert issue.severity == Severity.WARNING
    assert issue.entities == ["O1", "O2"]  # not O3: a door between two rooms
    assert "3 opening(s) of type W1" in issue.message and "GF" in issue.message


def test_openings_on_a_face_or_a_step_are_not_flagged():
    assert found(takeoff(outside(["O1", "O2"])), "OPENING_NOT_ON_FACE") == []
    steps = [
        {"description": "Low", "length_mm": 10000, "height_mm": 3000, "openings": ["O1"]},
        {"description": "High", "length_mm": 20000, "height_mm": 4000, "openings": ["O2"]},
    ]
    stepped = outside([], steps=steps, height_mm=None)
    assert found(takeoff(stepped), "OPENING_NOT_ON_FACE") == []
    (issue,) = found(takeoff(outside(["O1"])), "OPENING_NOT_ON_FACE")
    assert issue.entities == ["O2"]


def test_openings_matter_only_where_external_work_is_measured():
    assert found(takeoff(outside([], items=[PLASTER])), "OPENING_NOT_ON_FACE") == []
    # Too small to be deducted by any band: listing it would change nothing.
    never = {"external_plaster.bands": [{"max_area_m2": None, "mode": "none"}]}
    assert found(takeoff(outside([]), rules(never)), "OPENING_NOT_ON_FACE") == []


def test_a_floor_without_any_external_face_is_named():
    model = outside(["O1", "O2"], levels=[level(), level("FF", "First Floor")])
    data = model.model_dump(mode="json")
    data["rooms"].append(room("R3", level="FF", finishes={"wall_plaster": "cp12"}))
    data["openings"].append(opening("O4", "W1", spaces=["R3"], level="FF"))
    (issue,) = found(takeoff(type(model).model_validate(data)), "OPENING_NOT_ON_FACE")
    assert issue.entities == ["O4"] and "FF" in issue.message
    assert "no external face" in issue.message


# -- a finish the other rooms have ---------------------------------------------------------------


def floor(*finishes, names=None, items=None, level_ids=None):
    names = names or [f"Room {i + 1}" for i in range(len(finishes))]
    level_ids = level_ids or ["GF"] * len(finishes)
    return make_model(
        levels=[level(i, i) for i in dict.fromkeys(level_ids)],
        rooms=[
            room(
                f"R{i + 1}",
                name=names[i],
                level=level_ids[i],
                skirting_height_mm=100,
                finishes=dict(has),
            )
            for i, has in enumerate(finishes)
        ],
        items=items
        or [
            PLASTER,
            item("5", "flooring", finish="tiles"),
            item("6", "skirting", finish="tiles"),
            item("3", "dado", finish="tiles"),
        ],
    )


FLOOR, BOTH = {"flooring": "tiles"}, {"flooring": "tiles", "wall_plaster": "cp12"}


def test_a_room_without_the_plaster_the_others_have_is_flagged():
    result = takeoff(floor(*[BOTH] * 9, FLOOR))
    # Nine rooms of 3600 x 3200, 3000 high less the skirting's 100: 9 x 13.6 x 2.9 = 354.960;
    # the tenth is not there.
    assert item_result(result, "7").total == Decimal("354.960")
    (issue,) = found(result, "FINISH_LEFT_OUT")
    assert issue.severity == Severity.WARNING
    assert issue.entities == ["R10"]
    assert "wall_plaster" in issue.message and "R10" in issue.message


def test_a_finish_few_rooms_have_is_not_expected_of_the_others():
    assert found(takeoff(floor(BOTH, FLOOR, FLOOR, FLOOR)), "FINISH_LEFT_OUT") == []
    # Half and half says nothing about either.
    assert found(takeoff(floor(BOTH, BOTH, FLOOR, FLOOR)), "FINISH_LEFT_OUT") == []


def test_a_tiled_room_needs_no_skirting():
    skirted = {"flooring": "tiles", "skirting": "tiles"}
    tiled = {"flooring": "tiles", "dado": "tiles"}
    model = floor(skirted, skirted, skirted, tiled)
    data = model.model_dump(mode="json")
    data["rooms"][3]["dado_height_mm"] = 2100
    assert found(takeoff(type(model).model_validate(data)), "FINISH_LEFT_OUT") == []


def test_rooms_of_one_name_are_compared_across_floors():
    """A dado is expected of a toilet because the other toilets have one, not of every room."""
    tiled = {"flooring": "tiles", "dado": "tiles"}
    model = floor(
        tiled, FLOOR, tiled, FLOOR, FLOOR,
        names=["Toilet", "Bed Room", "Toilet", "TOILET ", "Bed Room"],
        level_ids=["GF", "GF", "FF", "SF", "SF"],
    )  # fmt: skip
    data = model.model_dump(mode="json")
    for i in (0, 2):
        data["rooms"][i]["dado_height_mm"] = 2100
    (issue,) = found(takeoff(type(model).model_validate(data)), "FINISH_LEFT_OUT")
    assert issue.entities == ["R4"] and "dado" in issue.message


def test_a_finish_no_item_measures_is_not_asked_for():
    items = [item("5", "flooring", finish="tiles")]
    assert found(takeoff(floor(*[BOTH] * 9, FLOOR, items=items)), "FINISH_LEFT_OUT") == []
