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


# -- stepped walls, gable peaks, and external painting (M7g-1) ---------------------------------


def test_stepped_external_face_with_openings_and_length_mismatch_warning():
    # Two horizontal steps across 10.000 m: 6.000 x 3.000 (=18.000) + 4.000 x 1.800 (=7.200)
    # One door D1 (2.0 x 2.1) sits on Step 2 (height 1.800), cut at 1.800 (-3.600) with
    # jambs only: 2 x 1.800 = 3.600 x 0.115 = 0.414.
    # Total = 18.000 + 7.200 - 3.600 + 0.414 = 22.014.
    model = make_model(
        levels=[level(external_height_mm=None)],
        opening_types=[D1],
        openings=[opening("O-D1", "D1", wall_thickness_mm=230)],
        external_faces=[
            face(
                length_mm=10000,
                steps=[
                    {"description": "High bay", "length_mm": 6000, "height_mm": 3000},
                    {
                        "description": "Stepped bay",
                        "length_mm": 4000,
                        "height_mm": 1800,
                        "openings": ["O-D1"],
                    },
                ],
            )
        ],
        items=[item("92", "external_plaster", finish="ext")],
    )
    res = item_result(takeoff(model), "92")
    assert rows(res.lines) == [
        ("Outside faces (High bay)", D(1), D("18.000")),  # 6.000 x 3.000
        ("Outside faces (Stepped bay)", D(1), D("7.200")),  # 4.000 x 1.800
        ("Deduction for Door (D1)", D(-1), D("-3.600")),  # cut at step height 1.800
        ("Add reveals (jambs, soffit & sill) for Door (D1)", D(1), D("0.414")),  # 3.600 x 0.115
    ]
    assert res.total == D("22.014")
    assert all(ln.status == Status.CALCULATED for ln in res.lines)

    # Step lengths summing to 9.500 m != face length 10.000 m -> WARNING + NEEDS_REVIEW on steps.
    bad_len = make_model(
        external_faces=[
            face(
                length_mm=10000,
                steps=[
                    {"description": "High bay", "length_mm": 6000, "height_mm": 3000},
                    {"description": "Short bay", "length_mm": 3500, "height_mm": 1800},
                ],
            )
        ],
        items=[item("92", "external_plaster", finish="ext")],
    )
    t = takeoff(bad_len)
    assert any(i.code == "FACE_STEPS_LENGTH_MISMATCH" for i in t.issues)
    assert all(ln.status == Status.NEEDS_REVIEW for ln in item_result(t, "92").lines)

    # Opening listed on face instead of a step when top > min step height is flagged NEEDS_REVIEW.
    face_op = make_model(
        opening_types=[D1],
        openings=[opening("O-D1", "D1", wall_thickness_mm=230)],
        external_faces=[
            face(
                length_mm=10000,
                openings=["O-D1"],
                steps=[
                    {"description": "High bay", "length_mm": 6000, "height_mm": 3000},
                    {"description": "Short bay", "length_mm": 4000, "height_mm": 1800},
                ],
            )
        ],
        items=[item("92", "external_plaster", finish="ext")],
    )
    ded = item_result(takeoff(face_op), "92").lines[2]
    assert ded.status == Status.NEEDS_REVIEW
    assert "Stepped wall varies between 1800 and 3000 mm" in ded.notes[0]


def test_gabled_and_gable_only_faces_and_excel_recalculation(tmp_path):
    import openpyxl

    from buildmetric.excel import write_workbook
    from tests.workbook_check import excel_eval

    # Face F1: rectangular 8.000 x 3.000 (=24.000) + 2 gables 0.5 x 8.000 x 1.500 (=12.000).
    # Face F2: gable_only 0.5 x 5.000 x 1.200 (=3.000). Combined total = 39.000 Sqm.
    model = make_model(
        levels=[level(external_height_mm=3000)],
        external_faces=[
            face(
                id="F1",
                description="East/west gable walls",
                length_mm=8000,
                gables=[
                    {"description": "Roof peak", "base_mm": 8000, "height_mm": 1500, "count": 2}
                ],
            ),
            face(
                id="F2",
                description="Porch gable",
                length_mm=5000,
                gable_only=True,
                gables=[{"description": "Porch peak", "base_mm": 5000, "height_mm": 1200}],
            ),
        ],
        items=[item("92", "external_plaster", finish="ext")],
    )
    res = takeoff(model)
    item92 = item_result(res, "92")
    assert rows(item92.lines) == [
        ("East/west gable walls", D(1), D("24.000")),  # 1 x 8.000 x 3.000
        ("East/west gable walls - Roof peak (gable: 0.5 x base x height)", D("1.0"), D("12.000")),
        ("Porch gable - Porch peak (gable: 0.5 x base x height)", D("0.5"), D("3.000")),
    ]
    assert item92.total == D("39.000")

    out = write_workbook(res, tmp_path / "gables.xlsx")
    wb = openpyxl.load_workbook(out, data_only=True)
    wf = openpyxl.load_workbook(out, data_only=False)
    for r in range(1, wf["Measurement"].max_row + 1):
        fml = wf["Measurement"].cell(r, 8).value
        if isinstance(fml, str) and fml.startswith("="):
            cached = wb["Measurement"].cell(r, 8).value
            assert abs(excel_eval(fml, wb["Measurement"], r, wb=wb) - float(cached)) < 1e-6


def test_external_face_shape_validators():
    # Cannot give both uniform height_mm and steps.
    with pytest.raises(ValidationError, match="height_mm or steps"):
        make_model(
            external_faces=[
                face(
                    height_mm=3000,
                    steps=[{"length_mm": 41420, "height_mm": 3000}],
                )
            ],
            items=[item("92", "external_plaster", finish="ext")],
        )
    # gable_only requires gables and no height_mm or steps.
    with pytest.raises(ValidationError, match="gable_only"):
        make_model(
            external_faces=[face(gable_only=True)],
            items=[item("92", "external_plaster", finish="ext")],
        )
    # Duplicate opening across face and step openings is refused.
    with pytest.raises(ValidationError, match="duplicate opening"):
        make_model(
            opening_types=[W1],
            openings=[opening("O-W1", "W1")],
            external_faces=[
                face(
                    openings=["O-W1"],
                    steps=[{"length_mm": 41420, "height_mm": 3000, "openings": ["O-W1"]}],
                )
            ],
            items=[item("92", "external_plaster", finish="ext")],
        )


def test_external_paint_independent_finish_and_surface_factor(tmp_path):
    import openpyxl

    from buildmetric.excel import write_workbook
    from buildmetric.rules import RuleSet
    from tests.workbook_check import excel_eval

    # Face F1 has both plaster (ext) and paint (apex), plus a 0.5x4x1 gable:
    # Base 10.000 x 3.000 = 30.000 + Gable 0.5 x 4.000 x 1.000 = 2.000 - Door 2.0 x 2.1 = -4.200
    # + reveals (6.200 x 0.115 = 0.713) -> Net flat = 28.513 Sqm.
    # With textured external_paint.surface_factor = 1.15:
    #   30.000 * 1.15 = 34.500; 2.000 * 1.15 = 2.300; -4.200 * 1.15 = -4.830;
    #   0.713 * 1.15 = 0.81995 -> 0.820. Total = 32.790 Sqm.
    model = make_model(
        levels=[level(external_height_mm=3000)],
        opening_types=[D1],
        openings=[opening("O-D1", "D1", wall_thickness_mm=230)],
        external_faces=[
            face(
                id="F1",
                length_mm=10000,
                finish="ext",
                paint_finish="apex",
                openings=["O-D1"],
                gables=[{"description": "Roof peak", "base_mm": 4000, "height_mm": 1000}],
            )
        ],
        items=[
            item("92", "external_plaster", finish="ext"),
            item("93", "external_paint", finish="apex"),
        ],
    )
    default_res = takeoff(model)
    assert item_result(default_res, "92").total == D("28.513")
    assert item_result(default_res, "93").total == D("28.513")
    assert "external_paint.surface_factor" in item_result(default_res, "93").lines[0].rule_refs

    textured = rules({"external_paint.surface_factor": "1.15"})
    tex_res = takeoff(model, textured)
    item93 = item_result(tex_res, "93")
    assert rows(item93.lines) == [
        ("Outside faces", D("1.15"), D("34.500")),
        ("Outside faces - Roof peak (gable: 0.5 x base x height)", D("0.575"), D("2.300")),
        ("Deduction for Door (D1)", D("-1.15"), D("-4.830")),
        ("Add reveals (jambs, soffit & sill) for Door (D1)", D("1.15"), D("0.820")),
    ]
    assert item93.total == D("32.790")

    out = write_workbook(tex_res, tmp_path / "ext_paint.xlsx")
    wb = openpyxl.load_workbook(out, data_only=True)
    wf = openpyxl.load_workbook(out, data_only=False)
    for r in range(1, wf["Measurement"].max_row + 1):
        fml = wf["Measurement"].cell(r, 8).value
        if isinstance(fml, str) and fml.startswith("="):
            cached = wb["Measurement"].cell(r, 8).value
            assert abs(excel_eval(fml, wb["Measurement"], r, wb=wb) - float(cached)) < 1e-6

    # Rule set without external_paint rules (0.7.0 and older) marks MISSING_INFO clearly.
    old_data = rules().model_dump(mode="json")
    old_data.pop("external_paint")
    old_data["citations"] = {
        k: v for k, v in old_data["citations"].items() if "external_paint" not in k
    }
    old_rules = RuleSet.model_validate(old_data)
    (missing_ln,) = item_result(takeoff(model, old_rules), "93").lines
    assert (missing_ln.status, missing_ln.quantity) == (Status.MISSING_INFO, None)
    assert "has no external_paint rules" in missing_ln.notes[0]

    # Unmeasured paint_finish emits FACE_NOT_MEASURED.
    unpainted = make_model(
        levels=[level(external_height_mm=3000)],
        external_faces=[face(finish="ext", paint_finish="missing_coat")],
        items=[item("92", "external_plaster", finish="ext")],
    )
    assert any(
        i.code == "FACE_NOT_MEASURED" and "external_paint" in i.message
        for i in takeoff(unpainted).issues
    )


def test_apply_extraction_carries_over_paint_steps_gables_and_remaps_openings():
    from buildmetric.drawing.draft import _carry_over
    from buildmetric.model import hand

    old_model = {
        "rooms": [],
        "openings": [],
        "walls": [],
        "external_faces": [
            {
                "id": "EF1",
                "level": "GF",
                "description": "North facade",
                "length_mm": 8000,
                "height_mm": None,
                "count": 1,
                "finish": "ext",
                "paint_finish": "apex",
                "steps": [
                    {
                        "description": "Bay 1",
                        "length_mm": 8000,
                        "height_mm": 3000,
                        "openings": ["O-X1"],
                    }
                ],
                "gables": [{"description": "Peak", "base_mm": 8000, "height_mm": 1200, "count": 1}],
                "gable_only": False,
                "openings": ["O-X1"],
            }
        ],
    }
    # Read now: the face names the opening as read now (O-NEW), as the reader writes it.
    new_face = {
        "id": "EF-NEW",
        "level": "GF",
        "description": "Outer outline",
        "length_mm": 8100,
        "height_mm": None,
        "count": 1,
        "openings": ["O-NEW"],
    }
    # Entered by hand before: it names the opening by its earlier id, renamed below.
    hand_face = {
        "id": "EF-HAND",
        "level": "GF",
        "description": "Parapet",
        "length_mm": 2000,
        "count": 1,
        "openings": ["O-X1"],
        "provenance": "USER_INPUT",
    }
    new_out = {
        "rooms": [],
        "openings": [{"id": "O-NEW", "type": "W1", "level": "GF", "spaces": []}],
        "walls": [],
        "beams": [],
        "external_faces": [hand_face, new_face],
    }
    hand.record("external_faces", new_face)
    hand.record("openings", new_out["openings"][0])
    notes = _carry_over(
        new_out,
        {
            "rooms": [],
            "openings": [{"id": "O-X1", "type": "W1", "level": "GF", "spaces": []}],
            "walls": [],
            "external_faces": old_model["external_faces"],
        },
        {"rooms": [], "openings": new_out["openings"], "walls": [], "external_faces": [new_face]},
        {"EF1": [[0.0, 0.0, 200.0, 100.0]], "O-X1": [[10.0, 10.0, 30.0, 20.0]]},
        {"EF-NEW": [[0.0, 0.0, 200.0, 100.0]], "O-NEW": [[10.0, 10.0, 30.0, 20.0]]},
    )
    assert new_face["paint_finish"] == "apex"
    assert new_face["gables"][0]["base_mm"] == 8000
    # The steps carried from the earlier face named the earlier opening: renamed.
    assert new_face["steps"][0]["openings"] == ["O-NEW"]
    assert new_face["openings"] == ["O-NEW"]
    assert hand_face["openings"] == ["O-NEW"]
    assert any("Kept what was set by hand" in n for n in notes)
