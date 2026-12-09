"""Unit conversion and rounding.

All lengths in the building model are integer millimetres. Quantities use Decimal arithmetic and
are rounded the way Excel's ROUND() rounds (halves away from zero, also for negative values), so
the workbook formulas and the engine always agree.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, localcontext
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


def line_quantity(
    nos: Decimal,
    dims_m: Iterable[Decimal | None],
    places: int | None,
    form: str = "product",
    frustum: tuple[Decimal, Decimal, Decimal] | None = None,
    slant: tuple[Decimal, Decimal] | None = None,
) -> Decimal:
    """A line's quantity from Nos and its dimensions (L, B, H) in the line's form (see
    ``LineForm``), rounded to ``places`` (None: not rounded, the rule set rounds the item total).

    ``product`` mirrors =ROUND(PRODUCT(D:G), places) in Excel, where PRODUCT ignores blank cells;
    every other form has its own formula in the workbook. A frustum is computed from its exact
    end areas and height, ``frustum = (A1, A2, h)``, dividing by 3 last, so a quantity that ends
    exactly on a rounding tie (0.0875 to 3 places) is not taken below it by a recurring h/3.
    ``slant = (run, rise)`` replaces L by the inclined length sqrt(run^2 + rise^2), taken at the
    working precision (a stair flight's waist)."""
    length, breadth, height = _three(dims_m)
    with localcontext() as ctx:
        ctx.prec = _PRECISION
        if slant is not None:
            length = (slant[0] * slant[0] + slant[1] * slant[1]).sqrt()
        if form == "product":
            quantity = nos
            for dim in (length, breadth, height):
                if dim is not None:
                    quantity *= dim
        elif form == "perimeter":
            quantity = nos * 2 * (_need(length, form, "L") + _need(breadth, form, "B"))
            quantity *= _need(height, form, "H")
        elif form == "u_section":
            quantity = nos * _need(length, form, "L")
            quantity *= _need(breadth, form, "B") + 2 * _need(height, form, "H")
        elif form == "two_sides":
            quantity = nos * 2 * _need(length, form, "L") * _need(height, form, "H")
        elif form == "frustum":
            if frustum is None:
                raise ValueError("a frustum line needs its end areas and height")
            a1, a2, h = frustum
            quantity = nos * (a1 + a2 + (a1 * a2).sqrt()) * h / 3
        elif form == "circle_area":
            diameter = _need(length, form, "L")
            quantity = nos * PI * diameter * diameter * _need(height, form, "H") / 4
        elif form == "circumference":
            quantity = nos * PI * _need(length, form, "L") * _need(height, form, "H")
        else:
            raise ValueError(f"unknown line form '{form}'")
    if places is None:
        return +quantity  # to the default 28 significant digits; exact for products
    return round_half_up(quantity, places)


def round_step(value: Decimal, step: Decimal, mode: str) -> Decimal:
    """``value`` to a whole number of ``step``: "up" to the next greater (IS 2502 cuts bars to
    the next greater 25 mm), "nearest" half up (IS 1200 measures to the nearest 5 mm)."""
    rounding = ROUND_CEILING if mode == "up" else ROUND_HALF_UP
    return (value / step).quantize(Decimal(1), rounding=rounding) * step


def round_count(value: Decimal, mode: str) -> int:
    """A number of bars: "round" half up (Excel's ROUND(x, 0)) or "ceil" up."""
    rounding = ROUND_CEILING if mode == "ceil" else ROUND_HALF_UP
    return int(value.quantize(Decimal(1), rounding=rounding))


def frustum_dims(a1: Decimal, a2: Decimal, height: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """L, B and H of a frustum line as measurement sheets write them: A1 + A2, sqrt(A1 x A2) and
    h / 3 (the quantity is computed from the end areas, see ``line_quantity``)."""
    return a1 + a2, (a1 * a2).sqrt(), height / 3


def slant_length(run: Decimal, rise: Decimal) -> Decimal:
    """The inclined length sqrt(run^2 + rise^2), as a line shows it (its quantity is computed
    from run and rise, see ``line_quantity``)."""
    return (run * run + rise * rise).sqrt()


#: Working precision for line quantities: far beyond any rounding the rule sets ask for.
_PRECISION = 50
#: pi to 50 places (Excel's PI() is the same to its 15 significant digits).
PI = Decimal("3.14159265358979323846264338327950288419716939937510")


def _three(dims_m: Iterable[Decimal | None]) -> tuple[Decimal | None, ...]:
    dims = tuple(dims_m)
    if len(dims) > 3:
        raise ValueError("a line has at most three dimensions (L, B, H)")
    return dims + (None,) * (3 - len(dims))


def _need(value: Decimal | None, form: str, name: str) -> Decimal:
    if value is None:
        raise ValueError(f"a {form} line needs {name}")
    return value
