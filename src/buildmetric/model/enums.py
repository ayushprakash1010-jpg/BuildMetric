"""Enumerations shared by the building model, rule sets and the takeoff engine."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum


class Status(StrEnum):
    """Status of an extracted value or a measurement line.

    VERIFIED is only ever set by a human action, never by code.
    """

    EXTRACTED = "EXTRACTED"
    CALCULATED = "CALCULATED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    MISSING_INFO = "MISSING_INFO"
    UNSUPPORTED = "UNSUPPORTED"
    VERIFIED = "VERIFIED"

    @property
    def severity(self) -> int:
        return _SEVERITY[self]


_SEVERITY = {
    Status.VERIFIED: 0,
    Status.EXTRACTED: 1,
    Status.CALCULATED: 1,
    Status.NEEDS_REVIEW: 2,
    Status.UNSUPPORTED: 3,
    Status.MISSING_INFO: 4,
}

#: A line in one of these statuses has no quantity and is excluded from totals.
NO_QUANTITY = frozenset({Status.MISSING_INFO, Status.UNSUPPORTED})


def worst_status(statuses: Iterable[Status]) -> Status:
    return max(statuses, key=lambda s: s.severity, default=Status.CALCULATED)


class Provenance(StrEnum):
    """Where a value came from."""

    CAD_TEXT = "CAD_TEXT"
    CAD_GEOMETRY = "CAD_GEOMETRY"
    SCHEDULE_TABLE = "SCHEDULE_TABLE"
    DXF_DIMENSION = "DXF_DIMENSION"
    OCR = "OCR"
    USER_INPUT = "USER_INPUT"
    PARAMETER = "PARAMETER"
    RULE_DEFAULT = "RULE_DEFAULT"
    AI_INFERRED = "AI_INFERRED"
    #: Proposed from a consultant's memory (what people accepted on earlier projects) and
    #: accepted by a person; it keeps a review note until checked on this project.
    MEMORY = "MEMORY"


class Unit(StrEnum):
    SQM = "Sqm"
    CUM = "Cum"
    RMT = "Rmt"
    NOS = "Nos"
    KG = "Kg"
    #: Metric tonnes (reinforcement).
    MT = "MT"
    #: The metric quintal, 100 kg (cement and other materials in Indian estimates). Steel
    #: items are weighed in MT or Kg only.
    QUINTAL = "Quintal"
    #: What the services of a bill are counted in (electrical, plumbing, fire): typed quantities,
    #: never converted into one another or into Nos.
    SET = "Set"
    PAIR = "Pair"
    #: An electrical point (light, fan, socket) wired and fitted.
    POINT = "Point"
    LOT = "Lot"
    JOB = "Job"
    #: Lump sum: a quantity of 1 at the sum agreed.
    LS = "LS"
    LITRE = "Litre"
    HOUR = "Hour"
    DAY = "Day"
    #: Kilowatts peak of a solar plant.
    KWP = "kWp"
    #: Bricks and the like, bought by the thousand: 4500 bricks are 4.5.
    THOUSAND_NOS = "1000 Nos"


#: The units a steel (reinforcement) item is weighed in.
STEEL_UNITS = (Unit.KG, Unit.MT)


def by_steel_unit[T](unit: Unit, *, kg: T, mt: T) -> T:
    """``kg`` for a steel item in Kg, ``mt`` for one in MT. Any other unit is an error: a steel
    item in quintals (or anything else) is refused by the model and never taken for tonnes."""
    if unit == Unit.KG:
        return kg
    if unit == Unit.MT:
        return mt
    raise ValueError(f"a steel item is weighed in MT or Kg, not {unit.value}")


class LineForm(StrEnum):
    """How a measurement line's quantity follows from Nos, L, B and H: a short, closed list of
    the shapes measurement sheets use (no formula language). Each has one Excel formula."""

    #: Nos x L x B x H, the dimensions given (most lines).
    PRODUCT = "product"
    #: Nos x 2(L + B) x H: the four sides of a rectangle, L x B, H high (column and footing
    #: formwork).
    PERIMETER = "perimeter"
    #: Nos x L x (B + 2H): a soffit B wide and two sides H high, L long (beam and lintel
    #: formwork).
    U_SECTION = "u_section"
    #: Nos x 2 x L x H: two sides H high, L long (formwork to a beam cast on the ground).
    TWO_SIDES = "two_sides"
    #: Nos x (L + B) x H with L = A1 + A2, B = sqrt(A1 x A2), H = h / 3: the frustum of a
    #: pyramid (the sloped part of a footing), A1 and A2 the areas of its two ends, h its height.
    FRUSTUM = "frustum"
    #: Nos x pi x L^2 / 4 x H: a cylinder of diameter L, H high (circular columns).
    CIRCLE_AREA = "circle_area"
    #: Nos x pi x L x H: the curved side of a cylinder of diameter L, H high (its formwork).
    CIRCUMFERENCE = "circumference"

    @property
    def formula(self) -> str:
        """The form as a reader writes it, e.g. 2(L+B)xH."""
        return _FORM_TEXT[self]


_FORM_TEXT = {
    LineForm.PRODUCT: "Nos x L x B x H",
    LineForm.PERIMETER: "Nos x 2(L+B) x H",
    LineForm.U_SECTION: "Nos x L x (B+2H)",
    LineForm.TWO_SIDES: "Nos x 2 x L x H",
    LineForm.FRUSTUM: "Nos x (L+B) x H; L = A1+A2, B = sqrt(A1 x A2), H = h/3",
    LineForm.CIRCLE_AREA: "Nos x pi x L^2/4 x H",
    LineForm.CIRCUMFERENCE: "Nos x pi x L x H",
}


class OpeningKind(StrEnum):
    DOOR = "door"
    WINDOW = "window"
    VENTILATOR = "ventilator"
    GLAZING = "glazing"
    OPENING = "opening"

    @property
    def label(self) -> str:
        return self.value.capitalize()


class Severity(StrEnum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"
