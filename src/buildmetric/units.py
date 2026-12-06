"""Unit conversion and rounding.

All lengths in the building model are integer millimetres. Quantities use Decimal arithmetic and
are rounded the way Excel's ROUND() rounds (halves away from zero, also for negative values), so
the workbook formulas and the engine always agree.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import BeforeValidator

MM_PER_M = Decimal(1000)


def _to_decimal(value: object) -> object:
    # Floats go through str() so 0.1 becomes Decimal("0.1"), not its binary approximation.
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value)
    return value


#: Decimal field type that accepts YAML ints/floats without binary-float artefacts.
Dec = Annotated[Decimal, BeforeValidator(_to_decimal)]


def mm_to_m(mm: int) -> Decimal:
    return Decimal(mm) / MM_PER_M


def mm2_to_m2(a_mm: int, b_mm: int) -> Decimal:
    return Decimal(a_mm) * Decimal(b_mm) / (MM_PER_M * MM_PER_M)


def round_half_up(value: Decimal, places: int) -> Decimal:
    """Round like Excel ROUND(): ties go away from zero, including for negatives."""
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def line_quantity(nos: Decimal, dims_m: Iterable[Decimal | None], places: int) -> Decimal:
    """Nos x every present dimension, rounded. Mirrors =ROUND(PRODUCT(D:G), places) in Excel,
    where PRODUCT ignores blank cells."""
    quantity = nos
    for dim in dims_m:
        if dim is not None:
            quantity *= dim
    return round_half_up(quantity, places)
