"""Reinforcement notation in structural schedules: which bars a cell gives.

"4-16Ø + 2-12Ø" gives bars by number and diameter; "8Ø @ 150 C/C" gives bars of a diameter at a
spacing; the words around them (TOP, BOTTOM, ALONG L, BOTH WAYS, MAIN, DIST, 2L, TIES) and the
cell's column header say where the bars are and what they are. These describe how drawings are
written, not how anything is measured, so they live here and not in a rule set.

Nothing is computed and nothing is assumed: what the text does not say stays None, and text that
is not read, or that can be read two ways ("#8": 8 mm in Indian use, a US bar number elsewhere),
is noted, so the bars drafted from it need review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from buildmetric.drawing.models import BarCallout, Box
from buildmetric.drawing.patterns import plain_text

#: IS 1786:2008 Table 1: the nominal sizes of bars (mm).
IS1786_SIZES = frozenset({4, 5, 6, 8, 10, 12, 16, 20, 25, 28, 32, 36, 40})

#: Diameter signs as CAD fonts write them; "%%c" is AutoCAD's code for it.
_GLYPHS = str.maketrans(
    {
        "ø": "Ø",
        chr(0x2300): "Ø",  # diameter sign
        chr(0x2205): "Ø",  # empty set, AutoCAD's \U+2205
        "Φ": "Ø",
        "φ": "Ø",
        chr(0x03D5): "Ø",  # phi symbol
    }
)


def normal(text: str) -> str:
    """Upper case, one diameter sign (Ø), one way of writing centre to centre (C/C)."""
    t = plain_text(text).translate(_GLYPHS).upper().replace("%%C", "Ø")
    t = re.sub(
        r"\bC\s*[/\\-]\s*C\b\.?|\bCTRS?\b\.?|\bCENT(?:RE|ER)S?\b|\bO\.\s*C\.|\bCC\b",
        " C/C ",
        t,
    )
    return re.sub(r"\s+", " ", t).strip()


# ------------------------------------------------------------------------------------------
# Bar specifications

#: A diameter: Ø16, #8, DIA 16, T16 / Y16 / R8, 16Ø, 16 DIA, 16MM, 16 TOR, or 16 alone.
_DIA = (
    r"(?:(?:Ø|#|DIA\.?)\s*\d{1,2}(?![\d.])"
    r"|(?<![A-Z])[TYR]\d{1,2}(?![\d.])"
    r"|(?<![\d.])\d{1,2}(?![\d.])(?:\s*MM\b)?(?:\s*(?:Ø|#|DIA\b\.?|TOR\b|TMT\b|HYSD\b))?)"
)
#: Legs of a stirrup: 2L-, 2 LEGGED, 4-LEGGED.
_LEGS = r"(?:(?<![\d.])(?P<legs>\d)\s*-?\s*(?:LEGGED|LEGS?|LGD|L)(?![A-Z])\.?\s*-?\s*)"
#: Bars at a spacing: 8Ø @ 150, T12@150, 2L-8Ø @ 150, #4 @ 12", 10 DIA AT 0.15 M, 8Ø RINGS @ 150.
_SPACING = (
    rf"{_LEGS}?(?P<sdia>{_DIA})\s*(?:(?P<sword>RINGS?|TIES?|STIRRUPS?|LINKS?|HOOPS?|BARS?|SPIRALS?|HELI\w*)\b\s*)?"
    r"(?:@|\bAT\b)\s*(?P<s>(?<![\d.])\d{1,4}(?:\.\d+)?)"
    r"\s*(?P<su>MM\b|M\b|\"|''|INCH(?:ES)?\b|IN\b\.?)?"
)
#: Bars by number: 4-16Ø, 4 NOS 16Ø, 4-Ø16, 4T16, 4#16, 4-16 (under a reinforcement header).
_COUNT = (
    r"(?<![\d.])(?P<n>\d{1,2})\s*(?P<sep>-|X|×|NOS?\b\.?|NO\.|NUMBERS?\b|BARS?\s+OF\b|BARS?\b)?"
    rf"\s*-?\s*(?P<cdia>{_DIA})"
)
_SPEC = re.compile(rf"(?P<spacing>{_SPACING})|(?P<count>{_COUNT})")
_DIA_PARTS = re.compile(
    r"(?P<pre>Ø|#|DIA\.?)?\s*(?P<let>[TYR])?(?P<d>\d{1,2})(?:\s*MM)?\s*"
    r"(?P<post>Ø|#|DIA\.?|TOR|TMT|HYSD)?"
)
_SEPARATOR = re.compile(r"\+|&|,|;|\bAND\b|\bPLUS\b")
_INCH_UNITS = {'"', "''", "IN", "IN.", "INCH", "INCHES"}
_IMPERIAL = re.compile(r"\d\s*(?:\"|'')|\d'\s*-|\((?:IN|INCH(?:ES)?|FT)\)")


def is_imperial(text: str) -> bool:
    """Text written in feet and inches (12", 1'-6", a header in (IN) or (FT))."""
    return _IMPERIAL.search(plain_text(text).upper()) is not None


# ------------------------------------------------------------------------------------------
# Words around the bars

_WORDS: list[tuple[str, re.Pattern[str]]] = [
    (
        "both",
        re.compile(
            r"BOTH\s*WAYS?|BOTH\s*DIR\w*|EACH\s*WAYS?|\bB\s*/\s*W\b|\bE\s*/\s*W\b|\bE\.\s*W\b\.?"
            r"|\bBW\b|\bEW\b"
        ),
    ),
    (
        "length",
        re.compile(r"ALONG\s+(?:THE\s+)?(?:L\b|LENGTH\b|LONGER\s+SIDE)|LENGTH\s*-?\s*WISE"),
    ),
    (
        "breadth",
        re.compile(
            r"ALONG\s+(?:THE\s+)?(?:B\b|W\b|BREADTH\b|WIDTH\b|SHORTER\s+SIDE)"
            r"|(?:BREADTH|WIDTH)\s*-?\s*WISE"
        ),
    ),
    ("short", re.compile(r"SHORT(?:ER)?\s*(?:SPAN|SIDE|DIR\w*|WAY)\b")),
    ("long", re.compile(r"\bLONG(?:ER)?\s*(?:SPAN|SIDE|DIR\w*|WAY)\b")),
    ("top", re.compile(r"\bTOP\b")),
    ("bottom", re.compile(r"\bBOTTOM\b|\bBOT\b\.?|\bBTM\b")),
    ("spiral", re.compile(r"SPIRAL\w*|HELI\w*")),
    ("ring", re.compile(r"\bRINGS?\b|\bHOOPS?\b|CIRCULAR")),
    ("tie", re.compile(r"\bTIES?\b|STIRRUPS?|\bLINKS?\b|LATERAL\w*|\bSTIRR?\b\.?")),
    ("main", re.compile(r"\bMAIN\b|LONGITUDINAL|VERTICAL")),
    ("dist", re.compile(r"\bDIST(?:RIBUTION|RIBUTORS?|N)?\b\.?")),
    (
        "extra",
        re.compile(r"\bEXTRA\b|ADDITIONAL|\bADDL\b\.?|CURTAIL\w*|\b(?:AT|OVER)\s+SUPPORTS?\b"),
    ),
    ("cranked", re.compile(r"CRANK\w*|BENT\s*-?\s*UP|\bALT(?:ERNATE)?\b\.?")),
    (
        "zoned",
        re.compile(
            r"\bUP\s*TO\b|\bUPTO\b|\bREST\b|\bEND\s+ZONES?\b|\bMID\s*-?\s*(?:SPAN|ZONE)\b"
            r"|CONFIN\w*|\bZONES?\b|FROM\s+(?:THE\s+)?(?:FACE|SUPPORT|END)S?\b|\bL\s*/\s*\d\b|@"
            r"|\bENDS?\b|\bMID(?:DLE)?\b|(?<![A-Z])/\s*\d{2,4}(?!\d)"
        ),
    ),
    (
        "refer",
        re.compile(
            r"\bTYP\w*\b\.?|\bSEE\b|DETAILS?\b|\bAS\s+PER\b|REFER\w*|\bSIMILAR\b|\bSIM\b\.?"
            r"|\bDITTO\b|\bAS\s+SHOWN\b|\bSECTIONS?\b|\bSEC\b\.?"
        ),
    ),
    ("unsupported", re.compile(r"BUNDLED?|COUPLERS?|MECHANICAL|SPLICE\w*|\bLAPS?\b|\bLAPPED\b")),
    ("xy", re.compile(r"(?:\bALONG\s+|\bIN\s+)?\b[XY]\b\s*-?\s*(?:DIR\w*|WAY)?")),
]
#: Words that say nothing more about the bars.
_HARMLESS = re.compile(
    r"C/C|\bNOS?\b\.?|\bNO\.|\bNUMBERS?\b|\bBARS?\b|\bRODS?\b|\bOF\b|\bTHE\b|\bAND\b|\bWITH\b"
    r"|\bEACH\b|\bALL\b|\bMESH\b|\bMATS?\b|\bLAYERS?\b|\bREINF\w*\b\.?|\bSTEEL\b|\bTOR\b|\bTMT\b"
    r"|\bHYSD\b|\bMS\b|\bFE\s?\d{3}D?\b|\bGRADE\b|\bMM\b|\bDIA\w*\b\.?|\bIN\b|\bAT\b|\bALONG\b"
    r"|\bSPAN\b|\bSIDES?\b|\bDIR\w*\b\.?|\bWAYS?\b|\bFACES?\b|\bPLUS\b|\bALSO\b|\bBOTH\b"
    r"|\bLEG\w*\b|\bPROVIDED?\b|[+&,;:()\[\]/.\-]"
)
#: A column header (or a row label of a schedule with the marks across) of reinforcement.
_HEAD_STRONG = re.compile(
    r"REINF|\bBARS?\b|STIRRUP|\bTIES?\b|\bRINGS?\b|\bLINKS?\b|\bHOOPS?\b|\bMESH\b|\bSTEEL\b"
    r"|\bMAIN\b|\bDIST(?:RIBUTION|N)?\b|\bALONG\b|\bEXTRA\b|LATERAL|LONGITUDINAL|VERTICAL"
    r"|(?:SHORT|LONG)\s*SPAN|\b[XY]\s*-?\s*DIR"
)
_HEAD_WEAK = re.compile(r"\bTOP\b|\bBOTTOM\b|\bBOT\b|\bBTM\b")
_SIZE_WORDS = re.compile(r"SIZE|THICK|\bTHK\b|DEPTH|WIDTH|LENGTH|BREADTH|\bDIA|LEVEL|\bMARK\b")


#: A cell that says there are no bars: "-", "NIL", "N.A.".
_NONE = re.compile(r"[-–—_.\s]*|NIL|NONE|N\.?\s*A\.?|NOT\s+APPLICABLE")


def is_reinforcement_header(text: str) -> bool:
    """A schedule column of bars: REINFORCEMENT, MAIN BARS, TIES, STIRRUPS, TOP, BOTTOM, ALONG L,
    SHORT SPAN, DISTRIBUTION... (TOP or BOTTOM beside a size word is not)."""
    t = normal(text)
    return bool(_HEAD_STRONG.search(t) or (_HEAD_WEAK.search(t) and not _SIZE_WORDS.search(t)))


@dataclass
class _Words:
    found: set[str] = field(default_factory=set)
    #: Text of each kind of word found (for the notes).
    said: dict[str, list[str]] = field(default_factory=dict)
    leftover: str = ""


def _words(fragment: str) -> _Words:
    words = _Words()
    rest = fragment
    for kind, pattern in _WORDS:
        hits = [m.group(0).strip() for m in pattern.finditer(rest) if m.group(0).strip()]
        if hits:
            words.found.add(kind)
            words.said[kind] = hits
            rest = pattern.sub(" ", rest)
    rest = _HARMLESS.sub(" ", rest)
    words.leftover = re.sub(r"\s+", " ", rest).strip()
    return words


# ------------------------------------------------------------------------------------------
# Reading a cell


def parse_reinforcement(
    text: str, *, context: str = "", imperial: bool = False, bbox: Box
) -> tuple[list[BarCallout], list[str]]:
    """The bars a reinforcement cell gives, and findings for the person who reviews the reading
    (text not read). ``context`` is the cell's column header (or row label), which says what the
    bars are when the cell does not; ``imperial``: the schedule is in feet and inches."""
    written = re.sub(r"\s+", " ", text).strip()
    t = normal(text)
    if _NONE.fullmatch(t):
        return [], []  # the schedule says there are none
    imperial = imperial or is_imperial(text)
    found: list[re.Match[str]] = []
    pos = 0
    while (m := _SPEC.search(t, pos)) is not None:
        if m["count"] is not None and m["sep"] is None and _bare(m["cdia"]):
            pos = m.start() + 1  # "4 16": two numbers, not bars
            continue
        found.append(m)
        pos = m.end()
    if not found:
        words = _words(t)
        if "refer" in words.found:
            return [], [f"Reinforcement '{written}' refers to a detail: not read."]
        return [], [f"Reinforcement '{written}' not read."]

    leads, trails = _fragments(t, found)
    header = _words(normal(context))
    callouts: list[BarCallout] = []
    findings: list[str] = []
    for m, lead, trail in zip(found, leads, trails, strict=True):
        named = m["sword"] if m["spacing"] is not None else None
        words = _words(f"{lead} {named or ''} {trail}")
        callout = BarCallout(
            text=written,
            spec=" ".join(p for p in (lead.strip(" ,;&+"), m.group(0).strip(), trail) if p),
            bbox=bbox,
        )
        _read_bars(callout, m, imperial)
        _read_words(callout, words, header)
        if callout.zoned:
            # The numbers of the zones are the spacing not read, already noted.
            findings.append(f"Reinforcement '{written}': the spacing changes along the member.")
        elif words.leftover:
            callout.notes.append(f"'{words.leftover}' in '{written}' not read: check the bars.")
            findings.append(f"Reinforcement '{written}': '{words.leftover}' not read.")
        callouts.append(callout)
    return callouts, findings


def _bare(token: str) -> bool:
    return re.fullmatch(r"\d{1,2}", token.strip()) is not None


def _fragments(t: str, found: list[re.Match[str]]) -> tuple[list[str], list[str]]:
    """The words before and after each specification. Between two of them, the words after the
    last separator (+ & , ;) lead the next one ("TOP 2-16Ø, BOT 3-16Ø"); without a separator,
    they lead the next one when the first was led by words too, else they trail the first."""
    leads = [""] * len(found)
    trails = [""] * len(found)
    leads[0] = t[: found[0].start()]
    trails[-1] = t[found[-1].end() :]
    for i in range(len(found) - 1):
        gap = t[found[i].end() : found[i + 1].start()]
        seps = list(_SEPARATOR.finditer(gap))
        if seps:
            trails[i], leads[i + 1] = gap[: seps[-1].start()], gap[seps[-1].end() :]
        elif _words(leads[i]).found:
            leads[i + 1] = gap
        else:
            trails[i] = gap
    return [s.strip() for s in leads], [s.strip() for s in trails]


def _read_bars(callout: BarCallout, m: re.Match[str], imperial: bool) -> None:
    token = m["sdia"] if m["spacing"] is not None else m["cdia"]
    callout.dia_mm = _diameter(callout, token, imperial)
    if m["spacing"] is not None:
        if m["legs"] is not None:
            callout.legs = int(m["legs"])
        callout.spacing_mm = _spacing(callout, m["s"], m["su"], imperial)
    else:
        count = int(m["n"])
        if count == 0:
            callout.notes.append(f"'{m.group(0).strip()}': no bars (0): check.")
        else:
            callout.count = count


def _diameter(callout: BarCallout, token: str, imperial: bool) -> int | None:
    parts = _DIA_PARTS.fullmatch(token.strip())
    assert parts is not None  # the token matched _DIA
    d = int(parts["d"])
    if parts["pre"] == "#" or parts["post"] == "#":
        if imperial:
            callout.notes.append(
                f"'#{d}' on a drawing in feet and inches is a US bar number, not {d} mm: "
                "enter the bar diameter."
            )
            return None
        if d in IS1786_SIZES:
            callout.notes.append(
                f"'#{d}' read as {d} mm (the Indian use of '#'); a US bar #{d} is another size: "
                "check the diameter."
            )
            return d
        callout.notes.append(f"'#{d}' is not a bar size in mm (IS 1786): enter the diameter.")
        return None
    if d not in IS1786_SIZES:
        callout.notes.append(f"{d} mm is not an IS 1786 nominal bar size: check the diameter.")
    return d


def _spacing(callout: BarCallout, raw: str, unit: str | None, imperial: bool) -> int | None:
    """The spacing in mm as written: millimetres, metres ("0.15 M"), or inches (12", or a plain
    number on a drawing in feet and inches)."""
    unit = (unit or "").strip().rstrip(".") or None
    value = float(raw)
    if unit == "M" or ("." in raw and value < 1):
        return round(value * 1000)
    if unit in _INCH_UNITS or (unit is None and imperial and value <= 36):
        return round(value * 25.4)
    if value < 25:
        callout.notes.append(f"Spacing '{raw}' not read as millimetres: enter the spacing.")
        return None
    return round(value)


def _read_words(callout: BarCallout, words: _Words, header: _Words) -> None:
    """What the words beside the bars (or else the column header) say about them."""
    said = f"'{callout.text}'"
    directions = {"both", "length", "breadth", "short", "long", "xy"}
    own = words.found & directions
    chosen = own or (header.found & directions)
    if len(chosen) > 1:
        callout.notes.append(f"Directions in {said} disagree: set the direction.")
    elif chosen == {"xy"}:
        callout.notes.append(
            f"{said} gives an X/Y direction: which side of the member that is is not known; "
            "set the direction."
        )
    elif chosen:
        callout.direction = next(iter(chosen))  # type: ignore[assignment]

    layers = (words.found or set()) & {"top", "bottom"} or header.found & {"top", "bottom"}
    callout.layers = [x for x in ("top", "bottom") if x in layers]  # type: ignore[misc]

    for source in (words.found, header.found):
        for word, role in (
            ("tie", "tie"),
            ("ring", "tie"),
            ("spiral", "tie"),
            ("extra", "extra"),
            ("dist", "distribution"),
            ("main", "main"),
        ):
            if word in source:
                callout.role = role  # type: ignore[assignment]
                break
        if callout.role is not None:
            break

    both = words.found | header.found
    callout.ring = bool(both & {"ring", "spiral"})
    callout.cranked = "cranked" in both
    callout.zoned = "zoned" in words.found or "zoned" in header.found
    if callout.zoned:
        callout.spacing_mm = None
        callout.notes.append(
            f"The spacing in {said} changes along the member (zones): not read; enter the bars "
            "of each zone."
        )
    if "spiral" in both:
        callout.notes.append(
            f"{said}: helical (spiral) bars are not a bar shape here; enter them as rings or "
            "by hand."
        )
    if "refer" in words.found:
        callout.notes.append(f"{said} refers to a detail: check the bars there.")
    if "unsupported" in words.found:
        what = ", ".join(words.said["unsupported"])
        callout.notes.append(f"{said} mentions {what}: not read; check the bars.")
