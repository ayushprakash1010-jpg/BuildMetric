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


class Unit(StrEnum):
    SQM = "Sqm"
    CUM = "Cum"
    RMT = "Rmt"
    NOS = "Nos"
    KG = "Kg"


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
