"""External plaster on the outside faces of walls, and beam sides with the ceiling (synthetic
models, all values invented)."""

from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from buildmetric.model.enums import Status
from tests.helpers import (
    item,
    item_result,
    level,
    make_model,
    opening,
    opening_type,
    room,
    rows,
    rules,
    takeoff,
)

W1 = opening_type("W1", "window", 1500, 1500, sill=900)  # 2.25 m2: one face
V1 = opening_type("V1", "ventilator", 600, 600, sill=2100)  # 0.36 m2: not deducted
D1 = opening_type("D1", "door", 2000, 2100)  # 4.2 m2: all faces, with reveals
W9 = opening_type("W9", "window", 2000, 1900, sill=900)  # 3.8 m2: all faces, with a sill


def face(id="F1", openings=(), **kw):
    return {
        "id": id,
        "level": "GF",
        "description": "Outside faces",
        "length_mm": 41420,
        "finish": "ext",
        "openings": list(openings),
        **kw,
    }


def _model(*, faces=None, height=3300, types=(W1, V1, D1, W9), openings=None, **kw):
    return make_model(
        levels=[level(external_height_mm=height)] if height else [level()],
        opening_types=list(types),
        openings=openings
        if openings is not None
        else [
            opening("O-W1", "W1", count=5, wall_thickness_mm=230),
            opening("O-V1", "V1", wall_thickness_mm=230),
            opening("O-D1", "D1", wall_thickness_mm=230),
        ],
        external_faces=faces if faces is not None else [face(openings=["O-W1", "O-V1", "O-D1"])],
        items=[item("92", "external_plaster", finish="ext")],
        **kw,
    )


def test_outside_faces_less_openings_by_band():
    result = item_result(takeoff(_model()), "92")
    assert rows(result.lines) == [
        ("Outside faces", D(1), D("136.686")),  # 41.420 x 3.300
        # 2.25 m2, one face: -(0.5 x 5) x 1.500 x 1.500 (sill 900 to 2400, all below 3300)
        ("Deduction for Window (W1)", D("-2.5"), D("-5.625")),
        # 4.2 m2, every face: -1 x 2.000 x 2.100
        ("Deduction for Door (D1)", D(-1), D("-4.200")),
        # Jambs 2 x 2100 + soffit 2000 = 6200 (no sill: a door) x half the 230 wall, 115 deep
        ("Add reveals (jambs, soffit & sill) for Door (D1)", D(1), D("0.713")),  # 6.2 x 0.115
    ]
    assert result.total == D("127.574")  # 136.686 - 5.625 - 4.200 + 0.713
    # The ventilator (0.36 m2) is not deducted, and the face line says so.
    assert any("Ventilator (V1) 0.36 m2" in n for n in result.lines[0].notes)
    assert result.lines[1].rule_refs == [
        "external_plaster.bands",
        "external_plaster.one_face_factor",
    ]


def test_a_large_window_adds_its_sill_and_the_reveal_depth_rounds_half_up():
    model = _model(
        openings=[opening("O-W9", "W9", count=2, wall_thickness_mm=115)],
        faces=[face(openings=["O-W9"])],
    )
    result = item_result(takeoff(model), "92")
    assert rows(result.lines)[1:] == [
        ("Deduction for Window (W9)", D(-2), D("-7.600")),  # -2 x 2.000 x 1.900
        # 2 x 1900 + 2000 (soffit, top 2800 below 3300) + 2000 (sill) = 7800;
        # 115 x 0.5 = 57.5 -> 58 mm: 2 x 7.800 x 0.058 = 0.9048 -> 0.905
        ("Add reveals (jambs, soffit & sill) for Window (W9)", D(2), D("0.905")),
    ]


def test_one_band_over_half_a_square_metre_deducts_half_of_every_opening():
    # A contract that deducts half of each external opening over 0.5 m2, with no reveals.
    one_band = rules(
        {
            "external_plaster.bands": [
                {"max_area_m2": "0.5", "mode": "none"},
                {"max_area_m2": None, "mode": "one_face"},
            ]
        }
    )
    result = item_result(takeoff(_model(), one_band), "92")
    assert rows(result.lines)[1:] == [
        ("Deduction for Window (W1)", D("-2.5"), D("-5.625")),  # as before
        ("Deduction for Door (D1)", D("-0.5"), D("-2.100")),  # -0.5 x 2.000 x 2.100
    ]
    assert result.total == D("128.961")  # 136.686 - 5.625 - 2.100


def test_face_height_wins_over_the_level_and_cuts_tall_openings():
    # A parapet-less face 2000 high: the door (to 2100) is cut at 2000, its soffit is above it.
    model = _model(faces=[face(openings=["O-D1"], height_mm=2000, count=2)])
    result = item_result(takeoff(model), "92")
    assert rows(result.lines) == [
        ("Outside faces", D(2), D("165.680")),  # 2 x 41.420 x 2.000
        ("Deduction for Door (D1)", D(-1), D("-4.000")),  # -1 x 2.000 x 2.000 (cut at 2000)
        # Jambs 2 x 2000 only: 4.000 x 0.115 = 0.460
        ("Add reveals (jambs, soffit & sill) for Door (D1)", D(1), D("0.460")),
    ]


def test_unknown_external_height_is_missing_info():
    result = item_result(takeoff(_model(height=None)), "92")
    (line,) = result.lines
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)
    assert "External height unknown" in line.notes[0]


def test_a_rule_set_without_external_rules_cannot_measure():
    data = rules().model_dump(mode="json")
    data.pop("external_plaster")
    data["citations"] = {k: v for k, v in data["citations"].items() if "external" not in k}
    from buildmetric.rules import RuleSet

    old = RuleSet.model_validate(data)
    (line,) = item_result(takeoff(_model(), old), "92").lines
    assert (line.status, line.quantity) == (Status.MISSING_INFO, None)
    assert "has no external_plaster rules" in line.notes[0]


def test_faces_must_name_openings_on_their_level():
    with pytest.raises(ValidationError, match="O-NONE"):
        _model(faces=[face(openings=["O-NONE"])])


def test_a_face_no_item_measures_is_reported():
    model = make_model(
        levels=[level(external_height_mm=3300)],
        external_faces=[face(finish="other")],
        items=[item("92", "external_plaster", finish="ext")],
    )
    codes = [i.code for i in takeoff(model).issues]
    assert "FACE_NOT_MEASURED" in codes


# -- beams with the ceiling --------------------------------------------------------------------


def _beam_model(**kw):
    return make_model(
        rooms=[room("R", count=2, finishes={"ceiling_plaster": "cp"})],
        beams=[
            {"id": "B1", "room": "R", "length_mm": 3600, "depth_mm": 450},
            {"id": "B2", "room": "R", "length_mm": 3200, "depth_mm": 300, "sides": 1, **kw},
        ],
        items=[item("8", "ceiling_plaster", finish="cp")],
    )


def test_beam_sides_measured_with_the_ceiling():
    result = item_result(takeoff(_beam_model()), "8")
    assert rows(result.lines) == [
        ("Room (3600 X 3200)", D(2), D("23.040")),  # 2 x 3.600 x 3.200
        ("Beam sides (450 below the slab)", D(4), D("6.480")),  # 2 sides x 2 rooms x 3.6 x 0.45
        ("Beam sides (300 below the slab)", D(2), D("1.920")),  # 1 side x 2 rooms x 3.2 x 0.3
    ]
    assert result.total == D("31.440")  # 23.040 + 6.480 + 1.920
    assert result.lines[1].rule_refs == ["ceiling.measure_beam_sides"]
    assert result.lines[1].sources == ["B1", "R"]


def test_beam_sides_left_out_when_the_rule_set_says_so():
    result = item_result(takeoff(_beam_model(), rules({"ceiling.measure_beam_sides": False})), "8")
    assert [ln.description for ln in result.lines] == ["Room (3600 X 3200)"]
    codes = [i.code for i in takeoff(_beam_model()).issues]
    assert "BEAM_SIDES_NOT_MEASURED" not in codes


def test_a_beam_in_a_room_without_ceiling_plaster_is_reported():
    model = make_model(
        rooms=[room("R")],
        beams=[{"id": "B1", "room": "R", "length_mm": 3600, "depth_mm": 450}],
        items=[item("5", "flooring", finish="vitrified")],
    )
    codes = [i.code for i in takeoff(model).issues]
    assert "BEAM_NOT_MEASURED" in codes


def test_a_beam_in_a_room_that_does_not_exist_fails():
    with pytest.raises(ValidationError, match="NOPE"):
        make_model(
            rooms=[room("R")],
            beams=[{"id": "B1", "room": "NOPE", "length_mm": 3600, "depth_mm": 450}],
            items=[item("5", "flooring", finish="vitrified")],
        )
