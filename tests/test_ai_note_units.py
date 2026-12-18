"""Values from the general notes (M12c): the AI gives each as printed, with the unit printed
beside it; code checks both against the words quoted and converts them to mm. No request is
made here: these are the checks by code."""

import pytest

from buildmetric.ai import checks
from buildmetric.ai.readers import notes


def _check(value, unit, quote, text=None):
    quoted = checks.check_quote(value, unit, quote, quote if text is None else text)
    verdict, reasons = checks.settle(quoted.found)
    return quoted.mm, verdict, reasons


@pytest.mark.parametrize(
    ("value", "unit", "quote", "mm"),
    [
        ("3300", "mm", "FLOOR TO FLOOR HEIGHT 3300 MM.", 3300),
        ("2100", "mm", "DADO IN TOILETS 2100MM HIGH.", 2100),
        ("3.3", "m", "FLOOR TO FLOOR HEIGHT 3.3 M", 3300),  # 3.3 x 1000
        ("3.30", "m", "FLOOR TO FLOOR HEIGHT 3.30 MTRS", 3300),  # 3.30 x 1000
        ("2.1", "m", "DADO 2.1 metres high in toilets", 2100),  # 2.1 x 1000
        ("15", "cm", "SKIRTING 15 CM HIGH", 150),  # 15 x 10
        ("10'-0\"", "ft-in", "FLOOR TO FLOOR HEIGHT 10'-0\"", 3048),  # 120 in x 25.4
        ("10′-0″", "ft-in", "FLOOR TO FLOOR HEIGHT 10′-0″", 3048),  # primes, as drawn
        ("10' 6\"", "ft-in", "STOREY HEIGHT 10' 6\"", 3200),  # 126 x 25.4 = 3200.4
        ("7'-6 1/2\"", "ft-in", "DADO 7'-6 1/2\" HIGH", 2299),  # 90.5 x 25.4 = 2298.7
        ('6"', "ft-in", 'SKIRTING 6" HIGH', 152),  # 6 x 25.4 = 152.4
        ("3", "ft", "PARAPET 3 FT HIGH", 914),  # 36 x 25.4 = 914.4
        ("10 ft 6 in", "ft-in", "FLOOR HEIGHT 10 FT 6 IN", 3200),  # 126 x 25.4 = 3200.4
    ],
)
def test_a_value_is_read_in_the_unit_printed_and_converted_by_code(value, unit, quote, mm):
    got, verdict, _ = _check(value, unit, quote)
    assert (got, verdict) == (mm, "checked")


@pytest.mark.parametrize(
    ("value", "unit", "quote", "mm", "printed"),
    [
        # The AI converted a value it was asked to copy: the same length, not a conflict.
        ("3300", "mm", "2. FLOOR TO FLOOR HEIGHT 3.3 M", 3300, "3.3 M"),
        (3300, None, "FLOOR HEIGHT 3.30 MTRS", 3300, "3.30 MTRS"),
        ("3048", "mm", "FLOOR TO FLOOR HEIGHT 10'-0\"", 3048, "10'-0\""),
        ("2100", None, "DADO 2.1 M HIGH IN TOILETS", 2100, "2.1 M"),
    ],
)
def test_a_value_converted_by_the_ai_is_no_false_conflict(value, unit, quote, mm, printed):
    got, verdict, reasons = _check(value, unit, quote)
    assert (got, verdict) == (mm, "checked")
    assert f"Printed as {printed}: {mm} mm." in reasons


def test_a_number_printed_without_a_unit_is_read_in_mm_and_said_so():
    # "All dimensions in mm": the notes print 100 alone.
    got, verdict, reasons = _check("100", None, "SKIRTING SHALL BE 100 HIGH")
    assert (got, verdict) == (100, "checked")
    assert "No unit is printed beside it: read as mm." in reasons
    # A value given as a number, as earlier answers did: read in the unit the quote prints.
    assert _check(3300, None, "FLOOR TO FLOOR HEIGHT 3300 MM.")[:2] == (3300, "checked")


@pytest.mark.parametrize(
    ("value", "unit", "quote", "why"),
    [
        ("1500", "mm", "DADO IN TOILETS 2100 MM HIGH.", "do not say 1500 mm"),
        ("3.3", "mm", "FLOOR HEIGHT 3.3 M", "prints 3.3 M: in m, not mm"),
        ("3300", "m", "FLOOR HEIGHT 3300 MM", "prints 3300 MM: in mm, not m"),
        ("12'-0\"", "ft-in", "FLOOR HEIGHT 10'-0\"", "do not say 12'-0\" ft-in"),
        ("tall", "mm", "FLOOR HEIGHT 3300 MM", "not a length"),
        ("3300", "mm", None, "do not say 3300 mm"),
    ],
)
def test_what_the_quote_does_not_say_is_a_conflict(value, unit, quote, why):
    _, verdict, reasons = _check(value, unit, quote, "FLOOR HEIGHT 3300 MM")
    assert verdict == "conflict"
    assert why in reasons[0]


def test_a_quote_not_in_the_drawings_text_is_a_conflict():
    _, verdict, reasons = _check("3.3", "m", "FLOOR HEIGHT 3.3 M", "SKIRTING 100 MM")
    assert verdict == "conflict" and reasons[0] == "The quote is not in the drawing's text."
    # No text of the drawing's own: nothing to check the quote against, said so.
    quoted = checks.check_quote("3.3", "m", "FLOOR HEIGHT 3.3 M", None)
    assert quoted.mm == 3300
    assert checks.settle(quoted.found)[0] == "read_once"


def test_the_notes_reader_proposes_the_length_code_converted():
    text = "GENERAL NOTES\n2. FLOOR TO FLOOR HEIGHT 3.3 M\n3. DADO IN TOILETS 7'-0\" HIGH"
    at = {"drawing": "d1", "page": 0}
    storey = notes._proposal(
        {"field": "storey_height_mm", "value": "3.3", "unit": "m",
         "quote": "FLOOR TO FLOOR HEIGHT 3.3 M", "unsure": False},
        text, (0, 0, 1, 1), at,
    )  # fmt: skip
    assert storey.verdict == "checked"
    assert storey.value == {"where": "levels", "field": "storey_height_mm", "mm": 3300}
    dado = notes._proposal(
        {"field": "toilet_dado_height_mm", "value": "7'-0\"", "unit": "ft-in",
         "quote": "DADO IN TOILETS 7'-0\" HIGH", "unsure": False},
        text, (0, 0, 1, 1), at,
    )  # fmt: skip
    assert dado.value["mm"] == 2134  # 84 in x 25.4 = 2133.6
    assert "2134 mm" in dado.text
    # Not stated: no proposal.
    none = {"field": "parapet_height_mm", "value": None, "unit": None, "quote": None}
    assert notes._proposal({**none, "unsure": False}, text, (0, 0, 1, 1), at) is None
