"""Text patterns used on Indian architectural drawings.

These describe how drawings are written (tags, size labels), not how anything is measured, so
they live here and not in a rule set. Anything they cannot decide is left for a human.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from decimal import Decimal

from buildmetric.model.enums import OpeningKind

#: Typographic marks CAD fonts produce, and their plain forms: "W2" + prime is the tag W2'.
_PLAIN = str.maketrans(
    {
        chr(0x2032): "'",  # prime
        chr(0x2019): "'",  # right single quotation mark
        chr(0x2018): "'",  # left single quotation mark
        chr(0x00B4): "'",  # acute accent
        "`": "'",
        chr(0x2033): '"',  # double prime
        chr(0x201C): '"',  # left double quotation mark
        chr(0x201D): '"',  # right double quotation mark
        chr(0x00A0): " ",  # no-break space
        chr(0x2013): "-",  # en dash
        chr(0x2212): "-",  # minus sign
    }
)


def plain_text(text: str) -> str:
    """Drawing text with typographic marks replaced by their plain forms (prime -> ')."""
    return text.translate(_PLAIN)


#: Door/window tags: D1, W5', SD3, V10, D4A.
TAG_RE = re.compile(r"[A-Z]{1,3}\d{1,3}[A-Z]?'?")
#: The same tags written with a hyphen: D-1, W-12, SD-3A.
HYPHEN_TAG_RE = re.compile(r"([A-Z]{1,3})\s?-\s?(\d{1,3}[A-Z]?'?)")
#: Sizes: "3600X3000", "1000 X 2100", "1200x 900", "900×2100".
SIZE_RE = re.compile(r"(\d{3,5})\s*[Xx×]\s*(\d{3,5})")
#: Plain numbers in schedule columns and dimension text.
NUMBER_RE = re.compile(r"\d{1,6}")
#: Cells that mean "none" in a schedule.
NONE_RE = re.compile(r"-+|–|—|NIL|NA|N\.A\.?", re.IGNORECASE)
#: "1:100", "1 : 50", "A1 - 1:50".
STATED_SCALE_RE = re.compile(r"(?<!\d)1\s*:\s*(\d{1,4})(?!\d)")
#: Imperial architectural scale note: 1/4" = 1'-0", 1/8" = 1'-0", 3/16" = 1'-0", 1" = 1'-0".
IMPERIAL_SCALE_RE = re.compile(
    r"""(?<![\d/])(\d+(?:\s*/\s*\d+)?)\s*(?:"|''|\u2033)\s*=\s*1\s*(?:'|\u2032)(?:\s*-?\s*0\s*(?:"|''|\u2033))?""",
    re.I,
)
#: Linear feet-and-inches dimension string: 3'-1", 19'-3", 55'-6", 15'-7 1/2", 10'.
IMPERIAL_DIM_RE = re.compile(
    r"^\s*(\d{1,3})'\s*-?\s*(?:(\d{1,2})(?:\.(\d+)|\s+(\d+)/(\d+))?\s*(?:\"|'')?)?\s*$"
)

#: Tag prefix -> opening kind. Prefixes ending in D (SD, MD, FD) are doors. Anything else
#: (G, L, ...) is left unset for a human to choose.
_KIND_BY_PREFIX = {
    "D": OpeningKind.DOOR,
    "W": OpeningKind.WINDOW,
    "V": OpeningKind.VENTILATOR,
}


def tag_prefix(tag: str) -> str:
    m = re.match(r"[A-Z]+", tag)
    return m.group(0) if m else ""


def kind_for_tag(tag: str) -> OpeningKind | None:
    prefix = tag_prefix(tag)
    if prefix in _KIND_BY_PREFIX:
        return _KIND_BY_PREFIX[prefix]
    if len(prefix) > 1 and prefix.endswith("D"):
        return OpeningKind.DOOR
    return None


def is_tag(text: str) -> bool:
    return TAG_RE.fullmatch(text) is not None


def written_tag(text: str) -> str | None:
    """The tag a text is, as printed: D1, D-1 ("D - 1" without its spaces); None for any other
    text. A hyphenated one may as well be a grid, sheet or concrete grade label (A-1, WD-01,
    M-20): outside a schedule, ask ``is_opening_prefix`` or the schedule too."""
    if is_tag(text):
        return text
    m = HYPHEN_TAG_RE.fullmatch(text)
    return f"{m.group(1)}-{m.group(2)}" if m else None


def tag_key(tag: str) -> str:
    """The same for a tag written with and without its hyphen (D-1, D1)."""
    return tag.replace("-", "")


def as_scheduled(tag: str, scheduled: Collection[str]) -> str:
    """The schedule's spelling of a tag written with or without its hyphen, when only one of
    the scheduled tags can be meant; the tag itself otherwise."""
    if tag in scheduled:
        return tag
    meant = [t for t in scheduled if tag_key(t) == tag_key(tag)]
    return meant[0] if len(meant) == 1 else tag


def tag_order(tag: str) -> tuple[str, int, str]:
    """Sorts tags by their numbers: D2 before D10 (D-2 before D-10), W5 before W5'."""
    m = re.match(r"([A-Za-z]*)-?(\d*)(.*)", tag)
    assert m is not None  # the pattern matches any string
    return (m.group(1), int(m.group(2) or 0), m.group(3))


def is_opening_prefix(tag: str) -> bool:
    """D, W or V: the letters that say door, window or ventilator by themselves."""
    return tag_prefix(tag) in _KIND_BY_PREFIX


#: A length in metres: "3.60", "3.605"; with its unit also "3.6 m" and "4 M".
METRE_RE = re.compile(r"(\d{1,3}\.\d{2,3})|(\d{1,3}(?:\.\d{1,3})?)\s*M", re.I)
#: Inches alone: 36", 7.5".
INCH_RE = re.compile(r"""(\d{1,3}(?:\.\d+)?)\s*(?:"|'')""")


def parse_metres_mm(text: str) -> int | None:
    """A length written in metres, in mm: "3.60" and "3.6 m" are 3600. A bare number needs its
    centimetres ("3.6" may be a grade or an area)."""
    m = METRE_RE.fullmatch(plain_text(text).strip())
    return int(Decimal(m.group(1) or m.group(2)) * 1000) if m else None


def parse_length(text: str) -> int | None:
    """One length of a schedule cell in whole mm: "900", "0.90" (metres), 3'-0", 36"."""
    text = plain_text(text).strip()
    if NUMBER_RE.fullmatch(text):
        return int(text)
    if (mm := parse_metres_mm(text)) is not None:
        return mm
    if m := INCH_RE.fullmatch(text):
        return round(float(m.group(1)) * 25.4)
    return parse_imperial_mm(text)


#: Sizes in metres: "4.20 x 3.00", "4.2M X 3.0M".
METRE_SIZE_RE = re.compile(r"(\d{1,2}\.\d{1,3})\s*M?\s*[Xx×]\s*(\d{1,2}\.\d{1,3})\s*M?", re.I)
#: One side in feet and inches: 12'-6", 12' 6", 12'6", 10'-0", 10'.
_FEET = r"(\d{1,3})'\s*-?\s*(?:(\d{1,2}(?:\.\d+)?)\s*(?:\"|''))?"
FEET_SIZE_RE = re.compile(_FEET + r"\s*[Xx×]\s*" + _FEET)


def parse_size(text: str) -> tuple[int, int] | None:
    """A written size in whole millimetres: "3600X3000", "4.20 x 3.00" (metres) or
    "12'-6" x 10'-0"" (feet and inches; primes are read as ' and ")."""
    text = plain_text(text)
    m = SIZE_RE.fullmatch(text)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = METRE_SIZE_RE.fullmatch(text)
    if m:
        return round(float(m.group(1)) * 1000), round(float(m.group(2)) * 1000)
    m = FEET_SIZE_RE.fullmatch(text)
    if m:
        a_ft, a_in, b_ft, b_in = m.groups()
        inch = 25.4
        a = (int(a_ft) * 12 + float(a_in or 0)) * inch
        b = (int(b_ft) * 12 + float(b_in or 0)) * inch
        return round(a), round(b)
    return None


def parse_imperial_mm(text: str) -> int | None:
    """Linear feet-and-inches dimension string in whole mm: 3'-1", 19'-3", 15'-7 1/2"."""
    m = IMPERIAL_DIM_RE.fullmatch(plain_text(text))
    if not m:
        return None
    ft = int(m.group(1))
    inches = float(m.group(2) or 0)
    if m.group(3):
        inches += float(f"0.{m.group(3)}")
    elif m.group(4) and int(m.group(5)) > 0:
        inches += int(m.group(4)) / int(m.group(5))
    mm = round((ft * 12 + inches) * 25.4)
    return mm if mm > 0 else None
