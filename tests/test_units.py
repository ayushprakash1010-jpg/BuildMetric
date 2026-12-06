"""Units and rounding: the engine must round exactly like Excel's ROUND()."""

from decimal import Decimal as D

import pytest

from buildmetric.model.building import ExtraLine
from buildmetric.units import line_quantity, mm2_to_m2, mm_to_m, round_half_up


def test_mm_to_m_is_exact():
    assert mm_to_m(3600) == D("3.6")
    assert mm_to_m(115) == D("0.115")
    assert mm_to_m(12470) == D("12.47")


def test_mm2_to_m2():
    assert mm2_to_m2(1200, 1500) == D("1.8")  # 1.2 x 1.5
    assert mm2_to_m2(600, 600) == D("0.36")  # 0.6 x 0.6


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.0005", "0.001"),  # ties go away from zero, as in Excel ROUND
        ("-0.0005", "-0.001"),
        ("0.0025", "0.003"),  # banker's rounding would give 0.002
        ("-0.0025", "-0.003"),
        ("0.0004999", "0.000"),
        ("3.43252", "3.433"),  # 5.330 x 0.230 x 2.800
        ("1.1914", "1.191"),  # 1.850 x 0.230 x 2.800
    ],
)
def test_round_half_up_matches_excel_round(value, expected):
    assert round_half_up(D(value), 3) == D(expected)


def test_round_half_up_keeps_trailing_zeros():
    assert str(round_half_up(D("138.24"), 3)) == "138.240"


def test_line_quantity_ignores_blank_dimensions_like_excel_product():
    # 12 x 3.600 x 3.200 with no height = 138.240
    assert line_quantity(D(12), [D("3.6"), D("3.2"), None], 3) == D("138.240")


def test_line_quantity_rounds_the_full_product_once():
    # 3 x 0.333 x 0.335 = 0.334665 -> 0.335
    assert line_quantity(D(3), [D("0.333"), D("0.335")], 3) == D("0.335")
    # -0.5 x 0.900 x 2.100 = -0.945
    assert line_quantity(D("-0.5"), [D("0.9"), None, D("2.1")], 3) == D("-0.945")


def test_yaml_floats_become_exact_decimals():
    # The binary float 0.1 is 0.1000000000000000055...; the model must hold exactly 0.1.
    assert ExtraLine(description="x", nos=0.1).nos == D("0.1")
    assert ExtraLine(description="x", nos=0.5).nos == D("0.5")
