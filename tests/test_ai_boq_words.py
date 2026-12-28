"""The BOQ items' own words (M12c): which calculators they name, checked by code. A combined
CPWD item names several members, any of which may measure it; a floor sub-base names none
(no calculator measures it yet); what an item excludes is not what it names."""

import pytest

from buildmetric.ai import checks

SHUTTERING = "Centering and shuttering including strutting, propping etc. and removal of form for "
RCC = "Reinforced cement concrete work in "
NOT_INCLUDED = ", excluding the cost of centering, shuttering, finishing and reinforcement"


@pytest.mark.parametrize(
    ("description", "unit", "named"),
    [
        # Combined formwork: the main member first, then the others named.
        (SHUTTERING + "lintels, beams, plinth beams, girders, bressumers and cantilevers",
         "Sqm", ["beam_formwork", "lintel_formwork"]),
        (SHUTTERING + "suspended floors, roofs, landings, balconies and access platform",
         "Sqm", ["slab_formwork", "landing_formwork"]),
        (SHUTTERING + "columns, pillars, piers, abutments, posts and struts",
         "Sqm", ["column_formwork"]),
        # "Bases of columns" are footings; "(excluding landings)" is not a landing.
        (SHUTTERING + "foundations, footings, bases of columns, etc. for mass concrete",
         "Sqm", ["footing_formwork"]),
        (SHUTTERING + "stairs, (excluding landings) except spiral-staircases",
         "Sqm", ["stair_formwork"]),
        ("Centering and shuttering for lintels over doors", "Sqm", ["lintel_formwork"]),
        ("Extra for shuttering in height exceeding 3.5 m", "Sqm", ["extra_height_formwork"]),
        ("Centering and shuttering for floors", "Sqm", []),  # no member a calculator measures
        # Concrete: what it excludes (centering, shuttering) is not formwork it names.
        (RCC + "beams, suspended floors, roofs having slope up to 15 deg, landings, balconies, "
         "shelves, chajjas, lintels, bands, plain window sills, staircases and spiral stair "
         "cases above plinth level up to floor five level" + NOT_INCLUDED + ", with 1:1.5:3",
         "Cum", ["beam_concrete", "lintel_concrete", "stair_concrete", "slab_concrete"]),
        (RCC + "columns, pillars, piers, abutments, posts and struts above plinth level"
         + NOT_INCLUDED, "Cum", ["column_concrete"]),
        ("RCC lintels over doors and windows 1:1.5:3", "Cum", ["lintel_concrete"]),
        ("RCC in footings and bases of columns", "Cum", ["footing_concrete"]),
        # Lean concrete: under footings it is the PCC bed; under floors, nothing measures it.
        ("Providing and laying in position cement concrete of specified grade excluding the "
         "cost of centering and shuttering - All work up to plinth level: 1:4:8 (1 cement : 4 "
         "coarse sand : 8 graded stone aggregate 40 mm nominal size)", "Cum", ["footing_pcc"]),
        ("PCC 1:4:8 in foundation and under floors", "Cum", ["footing_pcc"]),
        ("PCC 1:4:8 under floors", "Cum", []),
        ("Cement concrete 1:4:8, 75 mm thick sub-base under floors", "Sqm", []),
        ("Cement concrete flooring 1:2:4 finished with a floating coat", "Sqm", ["flooring"]),
        # The unit decides: formwork in Sqm, concrete in Cum.
        (RCC + "beams" + NOT_INCLUDED, "Sqm", []),
        ("Steel reinforcement for R.C.C. work including straightening, cutting, bending, "
         "placing in position and binding, Thermo-Mechanically Treated bars Fe-500D",
         "Kg", ["reinforcement"]),
        # Soil treated against termites, and floors against water: what they say of floors and
        # walls is where, not what measures them.
        ("Anti-termite treatment of soil under floors by chemical emulsion", "Sqm", []),
        ("Diluting and injecting chemical emulsion for post-constructional anti termite "
         "treatment along external walls", "Sqm", []),
        ("Integral cement based water proofing treatment of roofs, balconies and floors",
         "Sqm", []),
        ("Damp-proof course 50 mm thick under ground floors", "Sqm", []),
        # A floor over such a treatment is a floor, and plaster with a compound is plaster.
        ("Kota stone flooring over water proofing treatment", "Sqm", ["flooring"]),
        ("12 mm cement plaster 1:3 on walls with water proofing compound", "Sqm",
         ["wall_plaster"]),
        ("Earth work in excavation for foundation", "Cum", ["excavation"]),
    ],
)  # fmt: skip
def test_the_calculators_an_items_words_name(description, unit, named):
    assert checks.calculators_by_words(description, unit) == named
    assert checks.calculator_by_words(description, unit) == (named[0] if named else None)


def test_a_combined_item_measured_by_any_member_it_names_is_no_conflict():
    words = SHUTTERING + "lintels, beams, plinth beams, girders, bressumers and cantilevers"
    for calculator in ("beam_formwork", "lintel_formwork"):
        found = checks.check_item(calculator, words, "Sqm")
        assert found.against == [] and found.agree
    found = checks.check_item("slab_formwork", words, "Sqm")
    assert found.against == ["The item's words point to beam_formwork (or lintel_formwork)."]
    # Floor PCC: the words name no calculator, so a choice of footing_pcc is not contradicted
    # by them, nor confirmed.
    found = checks.check_item("footing_pcc", "PCC 1:4:8 under floors", "Cum")
    assert (found.agree, found.against) == ([], [])


def test_the_also_parts_count_with_the_calculator():
    words = SHUTTERING + "lintels, beams, plinth beams, girders, bressumers and cantilevers"
    # Measured by slab formwork with a beam formwork part: the words are met.
    found = checks.check_item("slab_formwork", words, "Sqm", ("beam_formwork",))
    assert found.against == [] and found.agree == ["The item's own words say beam_formwork too."]
    assert found.plain == ["Its words also name lintel_formwork, which no part measures."]
    both = checks.check_item("beam_formwork", words, "Sqm", ("lintel_formwork",))
    assert both.plain == []
    assert both.agree == ["The item's own words say beam_formwork, lintel_formwork too."]


# -- what else the words say (filled in by code, no request) ------------------------------------


def test_a_combined_item_gets_a_part_for_each_other_member_it_names():
    words = SHUTTERING + "lintels, beams, plinth beams, girders, bressumers and cantilevers"
    assert checks.item_words(words, "Sqm", "beam_formwork").also == ["lintel_formwork"]
    assert checks.item_words(words, "Sqm", "lintel_formwork").also == ["beam_formwork"]
    concrete = RCC + "beams, suspended floors, roofs, lintels" + NOT_INCLUDED
    assert checks.item_words(concrete, "Cum", "beam_concrete").also == [
        "lintel_concrete",
        "slab_concrete",
    ]
    # A calculator the words do not name gets no parts: the words speak against it instead.
    assert checks.item_words(words, "Sqm", "slab_formwork").also == []
    # One member: no part.
    assert checks.item_words(RCC + "columns" + NOT_INCLUDED, "Cum", "column_concrete").also == []


@pytest.mark.parametrize(
    ("words", "plinth"),
    [
        ("All work up to plinth level", "up_to"),
        ("All work upto the plinth level", "up_to"),
        ("All work above plinth level up to floor V level", "above"),
        ("Brick work in superstructure", None),
        # Both: the words do not say which.
        ("Work up to plinth level and above plinth level", None),
    ],
)
def test_up_to_and_above_plinth_level(words, plinth):
    assert checks.item_words(RCC + "columns. " + words, "Cum", "column_concrete").plinth == plinth


@pytest.mark.parametrize(
    ("words", "diameters", "note"),
    [
        ("TMT bars Fe 500D of 8 mm, 10 mm and 12 mm dia", [8, 10, 12], None),
        ("TMT bars of diameter 16 & 20 mm", [16, 20], None),
        ("TMT bars 25 mm \u00d8", [25], None),
        ("Thermo-Mechanically Treated bars Fe-500D", None, None),  # no size named: every size
        ("TMT bars up to 12 mm dia", None, "range"),
        ("TMT bars 16 mm to 32 mm dia", None, "range"),
        ("TMT bars of 14 mm dia", None, "14 mm, not an IS 1786 bar size"),
    ],
)
def test_bar_diameters_only_from_a_list_of_sizes(words, diameters, note):
    worded = checks.item_words(
        "Steel reinforcement for R.C.C. work, " + words, "MT", "reinforcement"
    )
    assert worded.diameters == diameters
    assert (note in worded.notes[0]) if note else worded.notes == []


def test_diameters_only_for_reinforcement():
    assert checks.item_words(RCC + "beams 12 mm dia", "Cum", "beam_concrete").diameters is None


def test_leaves_and_frame_width_of_openings():
    leaves = checks.item_words("Flush door shutters, counted per leaf", "Nos", "openings")
    assert leaves.per_leaf is True
    # per_leaf counts numbers only.
    assert checks.item_words("Flush door shutters per leaf", "Sqm", "openings").per_leaf is False
    framed = "Panelled shutters for doors fixed in 100 mm wide frames"
    assert checks.item_words(framed, "Sqm", "openings").frame_mm == 100
    assert checks.item_words("Shutters in frames of width 75 mm", "Sqm", "openings").frame_mm == 75
    # A section is not a width: a note, nothing filled in.
    section = checks.item_words("Shutters in frames of 100 x 60 mm section", "Sqm", "openings")
    assert section.frame_mm is None and "100 x 60 mm" in section.notes[0]
    two = checks.item_words("100 mm wide frames and 75 mm wide frames", "Sqm", "openings")
    assert two.frame_mm is None and "more than one frame width" in two.notes[0]


def test_half_brick_is_read_for_brickwork_only():
    half = "Half brick masonry with common burnt clay bricks in superstructure"
    assert checks.item_words(half, "Sqm", "brickwork").half_brick is True
    assert checks.item_words("Half-brick walls in cement mortar 1:4", "Sqm", "brickwork").half_brick
    assert checks.item_words("Brick work 230 mm thick", "Cum", "brickwork").half_brick is False
    assert checks.item_words(half, "Sqm", "wall_plaster").half_brick is False


def test_the_wall_thickness_an_item_prints():
    def walls(words):
        return checks.item_words(words, "Cum", "brickwork").walls_mm

    assert walls("Brick work in superstructure in CM 1:6, 230 mm thick") == [230]
    assert walls("AAC block masonry in 200mm thick and 100 mm thick walls") == [100, 200]
    assert walls("Brick work with 10 mm thick joints") is None  # not a wall
    assert walls("Brick work with bricks of class designation 7.5 in CM 1:6") is None
