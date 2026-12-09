"""Text patterns used on Indian architectural drawings.

These describe how drawings are written (tags, size labels), not how anything is measured, so
they live here and not in a rule set. Anything they cannot decide is left for a human.
"""

from __future__ import annotations

import re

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
