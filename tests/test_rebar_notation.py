"""M6c-1: reading the reinforcement written in structural schedules (``drawing/rebar.py``).

Synthetic notation only. Each case gives the cell, its column header (or row label), and what
must be read: bars by number or at a spacing, the diameter, legs, direction, layers and role;
anything not read is a note on the bars or a finding for the reviewer, never a guess.
"""

import pytest

from buildmetric.drawing.rebar import (
    is_imperial,
    is_reinforcement_header,
    normal,
    parse_reinforcement,
)

BOX = (0.0, 0.0, 1.0, 1.0)


def read(text, context="", imperial=False):
    return parse_reinforcement(text, context=context, imperial=imperial, bbox=BOX)


def one(text, context="", imperial=False):
    (callout,), findings = read(text, context, imperial)
    return callout, findings


# ------------------------------------------------------------------------------------------
# Bars by number and at a spacing


@pytest.mark.parametrize(
    ("text", "count", "dia"),
    [
        ("4-16Ø", 4, 16),
        ("4-Ø16", 4, 16),
        ("4 NOS 16Ø", 4, 16),
        ("4 NOS. 16 DIA", 4, 16),
        ("4T16", 4, 16),
        ("4-Y16", 4, 16),
        ("4-16 TOR", 4, 16),
        ("6 NOS 16 TOR", 6, 16),
        ("4 BARS OF 20MM", 4, 20),
        ("8-%%c16", 8, 16),  # %%c: the DXF code of the diameter sign
        ("4-ø16", 4, 16),
        ("4-⌀16", 4, 16),  # the diameter sign U+2300
    ],
)
def test_bars_by_number(text, count, dia):
    c, findings = one(text, "REINFORCEMENT")
    assert (c.count, c.dia_mm, c.spacing_mm) == (count, dia, None)
    assert c.notes == [] and findings == []


@pytest.mark.parametrize(
    ("text", "dia", "spacing"),
    [
        ("8Ø @ 150 C/C", 8, 150),
        ("Ø8 @ 150 c/c", 8, 150),
        ("T12@150", 12, 150),
        ("Y10 @ 200 CTRS", 10, 200),
        ("10 DIA AT 0.15 M", 10, 150),  # 0.15 m = 150 mm
        ("%%c10@200", 10, 200),
        ("12 @ 150 C-C", 12, 150),
        ("8Ø RINGS @ 150 C/C", 8, 150),
    ],
)
def test_bars_at_a_spacing(text, dia, spacing):
    c, findings = one(text)
    assert (c.count, c.dia_mm, c.spacing_mm) == (None, dia, spacing)
    assert c.notes == [] and findings == []


@pytest.mark.parametrize(
    ("text", "legs"),
    [("2L-8Ø @ 150 C/C", 2), ("4L-8%%c@100", 4), ("2 LEGGED 8 DIA @ 150 CC", 2)],
)
def test_legs(text, legs):
    c, _ = one(text, "STIRRUPS")
    assert (c.legs, c.dia_mm, c.role) == (legs, 8, "tie")


def test_two_specifications_in_one_cell():
    (a, b), findings = read("4-16 + 2-12", "REINFORCEMENT")
    assert (a.count, a.dia_mm, b.count, b.dia_mm) == (4, 16, 2, 12)
    assert (a.spec, b.spec) == ("4-16", "2-12")
    assert a.text == b.text == "4-16 + 2-12" and findings == []


def test_words_lead_the_bars_after_a_separator():
    (top, bot), _ = read("TOP 2-16Ø, BOT 3-16Ø")
    assert (top.count, top.layers, bot.count, bot.layers) == (2, ["top"], 3, ["bottom"])
    (bot, top), _ = read("3-16Ø BOT + 2-12Ø TOP")
    assert (bot.layers, top.layers, top.dia_mm) == (["bottom"], ["top"], 12)


def test_two_numbers_are_not_bars():
    # "4 16" has no separator and no diameter sign: not read, said so.
    assert read("4 16") == ([], ["Reinforcement '4 16' not read."])


# ------------------------------------------------------------------------------------------
# Diameters


def test_hash_on_a_metric_drawing_is_millimetres_with_a_doubt():
    c, _ = one("#8 @ 150")
    assert (c.dia_mm, c.spacing_mm) == (8, 150)
    assert c.notes == [
        "'#8' read as 8 mm (the Indian use of '#'); a US bar #8 is another size: check the "
        "diameter."
    ]


def test_hash_on_an_imperial_drawing_is_a_bar_number():
    c, _ = one('#4 @ 12"')
    # 12" = 304.8 mm, rounded: 305
    assert (c.dia_mm, c.spacing_mm) == (None, 305)
    assert "US bar number" in c.notes[0]
    c, _ = one("#5 @ 8", imperial=True)  # a plain 8 on a drawing in feet and inches: 8 in
    # 8 x 25.4 = 203.2 mm: 203
    assert (c.dia_mm, c.spacing_mm) == (None, 203)


def test_a_hash_that_is_no_bar_size():
    c, _ = one("#7 @ 150")
    assert c.dia_mm is None and "not a bar size in mm" in c.notes[0]


def test_a_diameter_that_is_no_is_size_is_kept_with_a_note():
    c, _ = one("4-15", "REINFORCEMENT")
    assert c.dia_mm == 15
    assert c.notes == ["15 mm is not an IS 1786 nominal bar size: check the diameter."]


def test_a_spacing_too_small_for_millimetres():
    c, _ = one("Ø10 @ 15")
    assert c.spacing_mm is None
    assert c.notes == ["Spacing '15' not read as millimetres: enter the spacing."]


# ------------------------------------------------------------------------------------------
# Direction, layers and role


@pytest.mark.parametrize(
    ("text", "context", "direction"),
    [
        ("12Ø @ 150 C/C BOTH WAYS", "", "both"),
        ("12Ø @ 150 C/C B/W", "", "both"),
        ("12Ø @ 150 C/C", "ALONG L", "length"),
        ("12Ø @ 150 C/C", "REINFORCEMENT AT BOTTOM ALONG B", "breadth"),
        ("10Ø @ 150 C/C", "SHORT SPAN", "short"),
        ("10Ø @ 200 C/C", "LONG SPAN", "long"),
        ("12Ø @ 150 C/C", "", None),
    ],
)
def test_direction(text, context, direction):
    c, _ = one(text, context)
    assert c.direction == direction


def test_the_cell_overrides_its_header():
    c, _ = one("12Ø @ 150 C/C ALONG B", "ALONG L")
    assert c.direction == "breadth" and c.notes == []


def test_directions_that_disagree_or_are_x_and_y():
    c, _ = one("12Ø @ 150 ALONG L ALONG B")
    assert c.direction is None and c.notes == [
        "Directions in '12Ø @ 150 ALONG L ALONG B' disagree: set the direction."
    ]
    c, _ = one("12Ø @ 150 C/C", "X-DIR")
    assert c.direction is None and "X/Y direction" in c.notes[0]


def test_layers():
    c, _ = one("12Ø @ 150 C/C B/W TOP & BOTTOM")
    assert (c.direction, c.layers) == ("both", ["top", "bottom"])
    c, _ = one("2-Ø12", "TOP")
    assert c.layers == ["top"]


@pytest.mark.parametrize(
    ("text", "context", "role", "ring", "cranked"),
    [
        ("8Ø @ 150 C/C", "TIES", "tie", False, False),
        ("8Ø @ 150 C/C", "LATERAL TIES", "tie", False, False),
        ("8Ø RINGS @ 150 C/C", "", "tie", True, False),
        ("8-Ø16", "MAIN BARS", "main", False, False),
        ("10Ø @ 150", "DISTRIBUTION", "distribution", False, False),
        ("2-Ø12 EXTRA", "TOP", "extra", False, False),
        ("T10@125 ALT. CRANKED", "MAIN", "main", False, True),
    ],
)
def test_role(text, context, role, ring, cranked):
    c, _ = one(text, context)
    assert (c.role, c.ring, c.cranked) == (role, ring, cranked)


# ------------------------------------------------------------------------------------------
# What is not read


@pytest.mark.parametrize(
    "text",
    [
        "8Ø @ 100 C/C UPTO 600, REST @ 150 C/C",
        "Ø8 @ 100/150 C/C",
        "Ø8 @ 100 C/C AT ENDS, 150 C/C AT MID",
        "8Ø @ 100 C/C IN END ZONES",
    ],
)
def test_zoned_spacing_is_not_read(text):
    c, findings = one(text, "STIRRUPS")
    assert (c.zoned, c.spacing_mm, c.dia_mm) == (True, None, 8)
    assert c.notes == [
        f"The spacing in '{text}' changes along the member (zones): not read; enter the bars "
        "of each zone."
    ]
    assert findings == [f"Reinforcement '{text}': the spacing changes along the member."]


def test_words_not_read_are_noted():
    c, findings = one("4-16Ø XYZZY")
    assert c.count == 4
    assert c.notes == ["'XYZZY' in '4-16Ø XYZZY' not read: check the bars."]
    assert findings == ["Reinforcement '4-16Ø XYZZY': 'XYZZY' not read."]


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("4-16Ø LAPPED AT MID HEIGHT", "LAPPED"),
        ("4-25Ø BUNDLED", "BUNDLED"),
    ],
)
def test_unsupported_words(text, said):
    callouts, _ = read(text)
    assert any(said in n for c in callouts for n in c.notes)


def test_spirals_are_noted():
    c, _ = one("8Ø SPIRAL @ 50", "")
    assert c.role == "tie" and c.ring
    assert any("helical (spiral) bars are not a bar shape" in n for n in c.notes)


@pytest.mark.parametrize(
    ("text", "finding"),
    [
        ("TYP. SEE DETAIL", "Reinforcement 'TYP. SEE DETAIL' refers to a detail: not read."),
        ("AS REQD", "Reinforcement 'AS REQD' not read."),
    ],
)
def test_cells_with_no_bars_are_findings(text, finding):
    assert read(text) == ([], [finding])


@pytest.mark.parametrize("text", ["-", "--", "—", "NIL", "N.A.", "NA", ""])
def test_a_cell_saying_none(text):
    # The schedule says there are no such bars: nothing to read, nothing to report.
    assert read(text, "DIST") == ([], [])


# ------------------------------------------------------------------------------------------
# Headers and text


@pytest.mark.parametrize(
    ("text", "is_bars"),
    [
        ("REINFORCEMENT", True),
        ("REINF.", True),
        ("MAIN BARS", True),
        ("TIES", True),
        ("STIRRUPS", True),
        ("ALONG L", True),
        ("BOTTOM MESH", True),
        ("SHORT SPAN", True),
        ("TOP", True),
        ("BOTTOM", True),
        ("TOP LEVEL", False),  # TOP beside a size word: not bars
        ("SIZE", False),
        ("DEPTH (MM)", False),
        ("MARK", False),
        ("FDN TO GF", False),
    ],
)
def test_reinforcement_headers(text, is_bars):
    assert is_reinforcement_header(text) is is_bars


def test_normal_text():
    assert normal("8%%c @ 150 c/c") == "8Ø @ 150 C/C"
    assert normal("8φ @ 150 C-C") == "8Ø @ 150 C/C"
    assert normal("T10 @ 200 ctrs") == "T10 @ 200 C/C"


@pytest.mark.parametrize(
    ("text", "imperial"),
    [('12"', True), ("1'-6\"", True), ("SIZE (IN)", True), ("12 @ 150", False), ("#8", False)],
)
def test_imperial_text(text, imperial):
    assert is_imperial(text) is imperial
