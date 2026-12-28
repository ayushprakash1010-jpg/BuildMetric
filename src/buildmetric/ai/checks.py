"""Checks of what the AI read, by code, against what the drawing and the BOQ themselves say.

These cost no request. Each check either confirms a reading, speaks against it, or has nothing
to say; ``settle`` turns them into the proposal's verdict. The model's own confidence is never
used. Tolerances here are reading tolerances (is this the same thing?), not measurement rules.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from buildmetric.ai.proposals import Verdict
from buildmetric.boq import normal_unit
from buildmetric.drawing import pointers
from buildmetric.drawing.draft_structure import SIZE_TOLERANCE_MM
from buildmetric.drawing.patterns import (
    kind_for_tag,
    parse_size,
    plain_text,
    tag_key,
    written_tag,
)
from buildmetric.drawing.pdf import Mark, Span
from buildmetric.drawing.rebar import IS1786_SIZES
from buildmetric.drawing.structural_schedule import mark_family, normal_mark
from buildmetric.geometry.edits import space_at
from buildmetric.geometry.models import FloorGeometry, OpeningGeom, SpaceGeom
from buildmetric.model.building import ALLOWED_UNITS, FINISH_CALCULATORS
from buildmetric.model.enums import OpeningKind

Box = tuple[float, float, float, float]
#: A printed and a drawn room size may differ by this share of each side (plaster, rounding).
SIZE_SHARE = 0.05
#: mm: a drawn opening may differ this much from its type's width in the schedule.
WIDTH_MM = 50
#: Page points: a tag this near an opening stands beside it.
NEAR_PT = 45.0
#: Two openings of which this share of the smaller lies in the other are one opening read twice.
SAME_SHARE = 0.3
#: Two or more spaces must show the same ratio before the scale is doubted.
SCALE_SAMPLES = 3


@dataclass
class Findings:
    agree: list[str] = field(default_factory=list)
    against: list[str] = field(default_factory=list)
    plain: list[str] = field(default_factory=list)


def settle(found: Findings) -> tuple[Verdict, list[str]]:
    """What speaks against a reading outweighs what confirms it."""
    verdict: Verdict = "conflict" if found.against else "checked" if found.agree else "read_once"
    return verdict, [*found.against, *found.agree, *found.plain]


def words(text: str) -> list[str]:
    """The words of a text, in any script, without case or punctuation."""
    return re.findall(r"\w+", plain_text(text).casefold())


# -- names ---------------------------------------------------------------------------------------


def texts_by_space(g: FloorGeometry, spans: list[Span]) -> dict[str, list[str]]:
    """Space id -> the drawing's own texts inside it, in reading order."""
    out: dict[str, list[str]] = {s.id: [] for s in g.spaces}
    for span in sorted(spans, key=lambda s: (s.y0, s.x0)):
        space = space_at(g, span.cx, span.cy)
        if space is not None:
            out[space.id].append(span.text)
    return out


def check_name(
    name: str,
    size: str | None,
    space: SpaceGeom,
    inside: dict[str, list[str]],
    has_text: bool,
    outside: Sequence[pointers.Label] = (),
) -> Findings:
    """A space's name against the drawing's text (``outside``: the names written beside the plan,
    and where the line from each ends), and its printed size against the drawn one."""
    found = Findings()
    wanted = set(words(name))
    here = {w for text in inside.get(space.id, []) for w in words(text)}
    pointed = {w for text in pointers.names_to(outside, space.id) for w in words(text)}
    beside = [label for label in outside if wanted & set(words(label.text))]
    said = {w for label in beside for w in words(label.text)}
    if wanted and wanted <= here:
        found.agree.append(f"The drawing's own text says {name} here.")
    elif wanted and wanted <= pointed:
        found.agree.append(f"The drawing says {name} beside the plan, with a line to this space.")
    else:
        elsewhere = [
            sid
            for sid, texts in inside.items()
            if sid != space.id and wanted and wanted <= {w for t in texts for w in words(t)}
        ]
        letters = [t for t in inside.get(space.id, []) if re.search(r"[^\W\d_]{2}", t)]
        if elsewhere:
            found.against.append(f"{name} is written in {', '.join(elsewhere[:3])}, not here.")
        elif letters:
            found.against.append(f"The drawing's text here says: {', '.join(letters[:4])}.")
        elif wanted and wanted <= said:
            to = sorted({sid for label in beside for sid in label.to if sid in inside})
            if to and all(label.to for label in beside):
                found.against.append(
                    f"{name} is written beside the plan, and its line runs to {', '.join(to)}, "
                    "not here."
                )
            else:
                found.plain.append(
                    f"{name} is written outside the rooms; no line from it to this space was found."
                )
        elif has_text:
            found.plain.append("The name is not in the drawing's text (it may be drawn as lines).")
        else:
            found.plain.append("The drawing has no text of its own to check this against.")
    if len(space.labels) > 1:
        found.against.append(
            f"{len(space.labels)} room labels stand in this space: a wall may be missing."
        )
    printed = parse_size(size) if size else None
    if printed is not None:
        big, small = max(printed), min(printed)
        drawn = f"{space.length_mm} x {space.breadth_mm}"
        if _near(big, space.length_mm) and _near(small, space.breadth_mm):
            found.agree.append(f"The printed size {size} agrees with the space as drawn ({drawn}).")
        else:
            found.against.append(f"The printed size {size} is not the space as drawn ({drawn}).")
    return found


def _near(a: int, b: int) -> bool:
    return abs(a - b) <= SIZE_SHARE * max(a, b)


def scale_doubt(sizes: list[tuple[tuple[int, int], SpaceGeom]], ratio: float | None) -> str | None:
    """When the printed sizes of several spaces are all larger or smaller than drawn by one
    ratio, the scale is wrong, not the spaces. Says so; the scale is a person's to set."""
    shares = sorted(
        (max(p) / s.length_mm + min(p) / s.breadth_mm) / 2
        for p, s in sizes
        if s.length_mm
        and s.breadth_mm
        and abs(max(p) / s.length_mm - min(p) / s.breadth_mm) <= 0.06
    )
    if len(shares) < SCALE_SAMPLES:
        return None
    middle = shares[len(shares) // 2]
    alike = [x for x in shares if abs(x - middle) <= 0.03 * middle]
    if abs(middle - 1) <= SIZE_SHARE or len(alike) < max(SCALE_SAMPLES, len(shares) // 2 + 1):
        return None
    which = f": 1:{ratio * middle:.0f} rather than 1:{ratio:.0f}" if ratio else ""
    return (
        f"The printed sizes of {len(alike)} spaces are all {middle:.2f} times the sizes as drawn. "
        f"The scale looks wrong{which}. Check it against a dimension before anything is measured."
    )


# -- openings ------------------------------------------------------------------------------------


def duplicates(openings: list[OpeningGeom]) -> dict[str, str]:
    """Opening id -> the opening it repeats: two found at one place. The one with a tag, else
    the first, is kept; the other is not asked about (its label would sit on the same spot)."""
    out: dict[str, str] = {}
    kept: list[OpeningGeom] = []
    for op in sorted(openings, key=lambda o: (o.tag is None, _order(o.id))):
        twin = next((k for k in kept if _overlap(op.bbox, k.bbox) >= SAME_SHARE), None)
        if twin is None:
            kept.append(op)
        else:
            out[op.id] = twin.id
    return out


def _order(oid: str) -> tuple[int, str]:
    digits = re.sub(r"\D", "", oid)
    return (int(digits) if digits else 0, oid)


def _overlap(a: Box, b: Box) -> float:
    """The share of the smaller box inside the other, each grown by a hairline."""
    a = (a[0] - 1, a[1] - 1, a[2] + 1, a[3] + 1)
    b = (b[0] - 1, b[1] - 1, b[2] + 1, b[3] + 1)
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    areas = [(x[2] - x[0]) * (x[3] - x[1]) for x in (a, b)]
    return w * h / min(areas)


def swing_at(op: OpeningGeom, marks: list[Mark], mm_per_pt: float) -> bool:
    """Whether a door swing is drawn at the opening: an open arc about as large as it is wide."""
    reach = op.width_mm / mm_per_pt
    x0, y0, x1, y1 = op.bbox
    for m in marks:
        if not m.curved or m.closed:
            continue
        size = max(m.x1 - m.x0, m.y1 - m.y0)
        if not 0.4 * reach <= size <= 1.3 * reach:  # a double door has two arcs of half width
            continue
        if m.x0 <= x1 + 2 and m.x1 >= x0 - 2 and m.y0 <= y1 + 2 and m.y1 >= y0 - 2:
            return True
    return False


def check_tag(
    tag: str,
    op: OpeningGeom,
    widths: dict[str, int | None],
    spans: list[Span],
    taken: set[Box],
    swing: bool,
    outside: Sequence[pointers.Label] = (),
) -> Findings:
    """An opening's tag against the schedule (``widths``: type -> width), the drawing's text
    (``taken``: boxes of tags already given to another opening; ``outside``: the tags written
    away from the openings, and where the line from each ends) and the door swing."""
    found = Findings()
    if not widths:
        found.plain.append("There is no door/window schedule to check it against.")
    elif tag not in widths:
        found.against.append(f"{tag} is not in the door/window schedule.")
    elif (width := widths[tag]) is not None:
        if abs(width - op.width_mm) <= WIDTH_MM:
            found.plain.append(f"Its drawn width, {op.width_mm} mm, suits {tag} ({width} mm).")
        else:
            found.against.append(
                f"It is drawn {op.width_mm} mm wide, and {tag} is {width} mm in the schedule."
            )
    beside = [
        s
        for s in spans
        if tag_key(written_tag(s.text) or s.text) == tag_key(tag) and _gap(s, op.bbox) <= NEAR_PT
    ]
    free = [s for s in beside if (s.x0, s.y0, s.x1, s.y1) not in taken]
    away = pointers.same_tag(outside, tag)
    if any(op.id in label.to for label in away):
        found.agree.append(f"The drawing says {tag} beside the plan, with a line to this opening.")
    elif free:
        found.agree.append(f"The drawing's own text says {tag} beside it.")
    elif beside:
        found.against.append(f"The {tag} written near it belongs to another opening.")
    kind = kind_for_tag(tag)
    if swing and kind is not None and kind != OpeningKind.DOOR:
        found.against.append(f"A door swing is drawn here, and {tag} is a {kind.value}.")
    return found


def _gap(span: Span, box: Box) -> float:
    dx = max(box[0] - span.x1, span.x0 - box[2], 0.0)
    dy = max(box[1] - span.y1, span.y0 - box[3], 0.0)
    return max(dx, dy)


# -- schedules and notes -------------------------------------------------------------------------

_TO_MM = {"mm": Decimal(1), "cm": Decimal(10), "m": Decimal(1000)}


def to_mm(value: object, unit: str) -> int | None:
    """A printed number in whole mm; None when it is no number, or the unit is not known."""
    if isinstance(value, bool) or not isinstance(value, int | float | str) or unit not in _TO_MM:
        return None
    try:
        mm = Decimal(str(value)) * _TO_MM[unit]
    except InvalidOperation:
        return None
    return int(mm) if mm.is_finite() and mm == mm.to_integral_value() and mm >= 0 else None


def printed(value: object, texts: list[str]) -> bool:
    """Whether a number stands in these texts as printed (2.10 and 2.1 are the same)."""
    try:
        wanted = Decimal(str(value))
    except InvalidOperation:
        return False
    for text in texts:
        for number in re.findall(r"\d+(?:\.\d+)?", text):
            if Decimal(number) == wanted:
                return True
    return False


def check_row(
    tag: str,
    numbers: list[object],
    spans: list[Span],
    *,
    sizes: tuple[int | None, int | None],
    sill: int | None,
    lintel: int | None,
) -> Findings:
    """A schedule row: its numbers against the text on the tag's own line, and each other."""
    found = Findings()
    width, height = sizes
    for what, value in (("width", width), ("height", height)):
        if value is None:
            found.against.append(f"Its {what} was not read.")
        elif not 200 <= value <= 12000:
            found.against.append(f"A {what} of {value} mm is unlikely for a door or window.")
    if None not in (sill, lintel, height) and sill + height != lintel:  # type: ignore[operator]
        found.against.append(f"Sill {sill} + height {height} is not the lintel level {lintel}.")
    rows = [s for s in spans if tag in s.text.upper().split()]
    if not rows:
        found.plain.append(f"{tag} is not in the drawing's text (it may be drawn as lines).")
        return found
    missing = {str(n) for n in numbers if n is not None}
    for row in rows:
        line = [s.text for s in spans if abs(s.cy - row.cy) <= 1.2 * max(row.height, 1.0)]
        missing = min(
            missing, {str(n) for n in numbers if n is not None and not printed(n, line)}, key=len
        )
    if missing:
        found.against.append(f"Not on {tag}'s line in the drawing's text: {', '.join(missing)}.")
    else:
        found.agree.append(f"The drawing's own text has these numbers on {tag}'s line.")
    return found


#: A length printed in feet and inches: 10'-0", 10' 6", 10'6", 7'-6 1/2", 10'. Primes are read
#: as ' and " (``plain_text``); two single quotes ('') are an inch mark.
_FEET_INCHES = re.compile(
    r"(?<![\d.])(\d{1,3})\s*'(?!')\s*-?\s*(?:(\d{1,2}(?:\.\d+)?)(?:\s+(\d{1,2})/(\d{1,2}))?\s*(?:\"|''))?"
)
#: Inches alone: 6", 4 1/2".
_INCHES = re.compile(r"(?<![\d.'])(\d{1,3}(?:\.\d+)?)(?:\s+(\d{1,2})/(\d{1,2}))?\s*(?:\"|'')")
#: Feet and inches in words: 10 ft 6 in, 10 feet.
_FEET_WORDS = re.compile(
    r"(?<![\d.])(\d{1,3})\s*(?:ft|feet|foot)\b\.?(?:\s*(\d{1,2}(?:\.\d+)?)\s*(?:in|inch|inches)\b\.?)?",
    re.IGNORECASE,
)
#: A metric number and the unit printed right after it, if any: 3300 MM, 3.3 M, 330 cm, 3300.
_METRIC = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*(millimet(?:er|re)s?|centimet(?:er|re)s?|met(?:er|re)s?|mtrs?|mm|cm|m)?(?![\w])",
    re.IGNORECASE,
)
_UNIT_NAMES = {"mm": "mm", "cm": "cm", "m": "m", "mtr": "m", "mtrs": "m"}
_INCH_MM = Decimal("25.4")


def _metric_unit(word: str | None) -> str | None:
    """mm, cm or m for a unit as printed ("MM", "Mtrs", "metres"); None for none."""
    if not word:
        return None
    w = word.casefold()
    if w.startswith("millimet"):
        return "mm"
    if w.startswith("centimet"):
        return "cm"
    if w.startswith("met"):
        return "m"
    return _UNIT_NAMES.get(w)


def note_unit(unit: object) -> str | None:
    """The unit the AI says a value is printed in: mm, cm, m or ft-in; None when it gave none
    or one that is not known."""
    if not isinstance(unit, str) or not unit.strip():
        return None
    u = unit.strip().casefold().replace(" ", "")
    if u in ("ft-in", "ftin", "ft", "feet", "foot", "in", "inch", "inches", "feet-inches"):
        return "ft-in"
    return _metric_unit(u)


def _whole_mm(mm: Decimal) -> int | None:
    whole = int(mm.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return whole if whole > 0 else None


def _inches(whole: str | None, num: str | None, den: str | None) -> Decimal:
    inches = Decimal(whole or 0)
    if num and den and int(den) > 0:
        inches += Decimal(num) / Decimal(den)
    return inches


@dataclass(frozen=True)
class Printed:
    """A length as printed in a text: what it says (``text``), its unit as printed (None: no
    unit beside it), and the number to convert (metric) or its mm (feet and inches)."""

    text: str
    unit: str | None
    number: Decimal | None = None
    mm: int | None = None

    def in_mm(self, unit: str | None) -> int | None:
        """Its whole mm, read in its own printed unit, else in ``unit``."""
        if self.mm is not None:
            return self.mm
        use = self.unit or unit
        if self.number is None or use not in _TO_MM:
            return None
        return _whole_mm(self.number * _TO_MM[use])


def lengths(text: str) -> list[Printed]:
    """Every length printed in a text, in order: feet and inches first, then metric numbers."""
    t = plain_text(text)
    out: list[Printed] = []
    taken: list[tuple[int, int]] = []

    def free(m: re.Match[str]) -> bool:
        return not any(a < m.end() and m.start() < b for a, b in taken)

    for pattern, inches_only in ((_FEET_INCHES, False), (_FEET_WORDS, False), (_INCHES, True)):
        for m in pattern.finditer(t):
            if not free(m):
                continue
            if inches_only:
                inches = _inches(m.group(1), m.group(2), m.group(3))
            elif pattern is _FEET_WORDS:
                inches = Decimal(m.group(1)) * 12 + Decimal(m.group(2) or 0)
            else:
                inches = Decimal(m.group(1)) * 12 + _inches(m.group(2), m.group(3), m.group(4))
            mm = _whole_mm(inches * _INCH_MM)
            if mm is not None:
                out.append(Printed(m.group(0).strip(), "ft-in", mm=mm))
                taken.append(m.span())
    for m in _METRIC.finditer(t):
        if free(m):
            out.append(Printed(m.group(0).strip(), _metric_unit(m.group(2)), Decimal(m.group(1))))
    return out


def note_length(value: object, unit: object) -> Printed | None:
    """The length the AI read (``value`` as printed, ``unit`` as printed); None when it is not
    one. A unit written in the value ("3.3 M", 10'-0") wins over ``unit``."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        value = str(value)
    if not isinstance(value, str) or not value.strip():
        return None
    found = lengths(value)
    if len(found) != 1:
        return None
    one = found[0]
    if one.unit is None and one.number is not None:
        said = note_unit(unit)
        if said == "ft-in":  # a bare number of feet: 10 with the unit ft
            return Printed(one.text, "ft-in", mm=_whole_mm(one.number * 12 * _INCH_MM))
        one = Printed(one.text, said, one.number)
    return one


@dataclass
class Quoted:
    """A value from the notes in whole mm (None: not read), and what speaks for and against it."""

    mm: int | None
    found: Findings


def check_quote(value: object, unit: object, quote: str | None, text: str | None) -> Quoted:
    """A value from the notes, as printed and in the unit printed, against the words quoted:
    the same number (and unit) must stand in them, or one that is the same length in another
    unit ("3.3 M" for 3300 mm). Then the quote must stand in the drawing's text (``text``; None:
    it has none). The value in mm is converted here, by code; a number printed without a unit is
    read in the unit the AI gives, else in mm (as the notes' "all dimensions in mm")."""
    found = Findings()
    said = note_length(value, unit)
    shown = f"{value}" + (f" {unit}" if isinstance(unit, str) and unit.strip() else "")
    if said is None:
        found.against.append(f"{shown} is not a length BuildMetric can read.")
        return Quoted(None, found)
    claimed = said.in_mm("mm")
    printed_here = lengths(quote or "")
    same = [
        p
        for p in printed_here
        if (p.mm is not None and p.mm == said.mm)
        or (p.number is not None and said.number is not None and p.number == said.number)
    ]
    match: Printed | None = None
    for p in same:
        if p.unit and said.unit and p.unit != said.unit:
            continue  # the same number in another unit: not this length
        match = p
        break
    mm: int | None = None
    if match is not None:
        mm = match.in_mm(said.unit or "mm")
        if match.unit is None:
            found.plain.append(f"No unit is printed beside it: read as {said.unit or 'mm'}.")
    elif claimed is not None and any(p.unit and p.in_mm(None) == claimed for p in printed_here):
        mm = claimed
        other = next(p for p in printed_here if p.unit and p.in_mm(None) == claimed)
        found.plain.append(f"Printed as {other.text}: {claimed} mm.")
    if mm is None:
        other_unit = next((p for p in same if p.unit and said.unit and p.unit != said.unit), None)
        if other_unit is not None:
            found.against.append(
                f"The quote prints {other_unit.text}: in {other_unit.unit}, not {said.unit}."
            )
        else:
            found.against.append(f"The words it quotes do not say {shown}.")
        return Quoted(claimed, found)
    if text is None:
        found.plain.append("The drawing has no text of its own to check the quote against.")
    elif " ".join(words(quote or "")) in " ".join(words(text)):
        found.agree.append("The quote stands in the drawing's own text.")
    else:
        found.against.append("The quote is not in the drawing's text.")
    return Quoted(mm, found)


# -- BOQ items -----------------------------------------------------------------------------------

_FORMWORK = r"cent(?:er|r)(?:e)?ing|shuttering|form\s?work"
_CONCRETE = r"concrete|\b[RP]\.?\s?C\.?\s?C\b"
#: What limits an item, read out before its members are looked for: "excluding the cost of
#: centering, shuttering, finishing and reinforcement" (a CPWD concrete item names formwork it
#: does not include), "(excluding landings)" (its stair formwork).
_EXCLUDED = re.compile(
    r"\bexclud\w*\b[^.;:()]*?(?=,\s*with\b|\s[-\u2013]\s|[.;:()]|$)", re.IGNORECASE
)
#: The members a formwork or concrete item names, the main one first: a combined CPWD item names
#: several ("lintels, beams, plinth beams, girders, bressumers and cantilevers"; "suspended
#: floors, roofs, landings, balconies"), and any of them may be what measures it.
_MEMBERS: tuple[tuple[str, str], ...] = (
    ("footing", r"\bfootings?\b|\bfoundations?\b|\bbases?\s+of\s+columns?\b"),
    ("column", r"(?<!of )\bcolumns?\b|\bpillars?\b|\bpiers?\b|\bposts?\b"),
    ("beam", r"\bbeams?\b|\bgirders?\b|\bbressumers?\b|\bcantilevers?\b"),
    ("lintel", r"\blintels?\b"),
    ("stair", r"\bstair"),
    ("slab", r"suspended floors?|\bslabs?\b|\broofs?\b"),
    ("landing", r"\blandings?\b"),
)
#: Lean concrete: a bed under footings, or a sub-base under floors.
_LEAN = r"1:4:8|1:5:10|1:3:6|levelling course|\bP\.?\s?C\.?\s?C\b"
#: A sub-base under floors: no calculator measures it yet, so words of it point nowhere.
_UNDER_FLOORS = r"\bfloors?\b|\bflooring\b|sub[-\s]?base|\bpaving\b"
_CEILING_PAINT = r"\bdistemper|\bpaint|\bemulsion\b|\bwhite\s?wash|\bcolou?r\s?wash"
#: What an item's own words say measures it, for the items that are not formwork or concrete,
#: most particular first: (words that must all be there, calculator). A cross-check of the AI's
#: choice, never a choice of its own.
_BY_WORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    ((r"\bfilling\b",), "derived"),
    ((r"\bexcavat",), "excavation"),
    ((r"\bskirting\b",), "skirting"),
    ((r"\bdado\b",), "dado"),
    ((r"\bplaster", r"\bexternal\b|\bouter\b|\bexterior\b"), "external_plaster"),
    ((r"\bplaster", r"\bceilings?\b|\bsoffits?\b"), "ceiling_plaster"),
    ((r"\bpaint|\bweather", r"\bexterior\b|\bexternal\b|\bouter\b"), "external_paint"),
    ((r"\bdistemper|\bpaint|\bemulsion\b", r"\bwalls?\b"), "wall_paint"),
    ((_CEILING_PAINT, r"\bceilings?\b|\bsoffits?\b"), "ceiling_paint"),
    ((r"\bbrick\s?work\b|\bbrick masonry\b|\bblock\s?(?:work|masonry)\b",), "brickwork"),
    ((r"\bdoors?\b|\bwindows?\b|\bventilators?\b",), "openings"),
    ((r"\bplaster", r"\bwalls?\b"), "wall_plaster"),
    ((r"\bfloor(?:ing|s)?\b",), "flooring"),
)  # fmt: skip
#: Treatments of the soil against termites: "under floors", "along external walls", "chemical
#: emulsion" say where and with what, never a floor or a paint.
_TERMITES = r"\banti[\s-]?termite\b|\btermites?\b"
#: Treatments of a floor or roof against water: measured by nothing here, though they name floors
#: (a floor laid over one still says flooring).
_WATER_PROOFING = (
    r"\bwater[\s-]?proofing\s+(?:treatment|coat\w*|membrane|system|course)\b"
    r"|\btreatment\s+for\s+water[\s-]?proofing\b|\bdamp[\s-]?proof(?:ing)?\b"
)
_REINFORCEMENT = (
    r"thermo.?mechanically|\bT\.?M\.?T\b|steel reinforcement|reinforcement bars|\bFe.?\s?\d{3}"
)


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.IGNORECASE) is not None


def _suits(calculator: str, unit: str | None) -> bool:
    return unit in {u.value for u in ALLOWED_UNITS[calculator]}


def _members(text: str, suffix: str) -> list[str]:
    """The ``<member>_<suffix>`` calculators the text names, the main member first."""
    return [
        f"{member}_{suffix}"
        for member, pattern in _MEMBERS
        if f"{member}_{suffix}" in ALLOWED_UNITS and _has(pattern, text)
    ]


def calculators_by_words(description: str, unit: str | None) -> list[str]:
    """Every calculator the item's own words name, the main one first, of those its unit suits;
    empty: the words name none (or only some its unit does not suit). A formwork or concrete
    item may name several members; any other item names one calculator at most."""
    known = normal_unit(unit) or unit
    text = _EXCLUDED.sub(" ", description)
    if _has(_TERMITES, text):
        return []
    if _has(_REINFORCEMENT, text):
        return ["reinforcement"] if _suits("reinforcement", known) else []
    named: list[str] = []
    if _has(_FORMWORK, text):
        if _has(r"\bextra\b", text) and _has(r"height", text):
            named = ["extra_height_formwork"]
        elif _has(r"\bedges?\b", text):
            named = ["edge_formwork"]
        else:
            named = _members(text, "formwork")
            if not named:
                return []  # formwork of something no calculator measures
    if _has(_CONCRETE, text):
        if _has(_LEAN, text):
            if _has(_UNDER_FLOORS, text) and not _has(_MEMBERS[0][1], text):
                return [c for c in named if _suits(c, known)]  # floor PCC: nothing measures it
            named.append("footing_pcc")
        else:
            named += _members(text, "concrete")
    if named:
        return [c for c in named if _suits(c, known)]
    for needed, calculator in _BY_WORDS:
        if all(_has(p, text) for p in needed):
            if calculator == "flooring" and _has(_WATER_PROOFING, text):
                return ["flooring"] if _has(r"\bflooring\b", text) else []
            return [calculator] if _suits(calculator, known) else []
    return []


def calculator_by_words(description: str, unit: str | None) -> str | None:
    """The main calculator the item's own words name, where its unit suits it; None: none."""
    named = calculators_by_words(description, unit)
    return named[0] if named else None


# -- what else an item's words say ---------------------------------------------------------------

_UP_TO_PLINTH = r"\bup\s*to\s+(?:the\s+)?plinth\b"
_ABOVE_PLINTH = r"\babove\s+(?:the\s+)?plinth\b"
#: A list of bar sizes before or after the words that say they are diameters: "8 mm, 10 mm and
#: 12 mm dia", "dia 16 mm", "of diameter 20 & 25 mm".
_SIZES = r"\d{1,2}(?:\s*mm)?(?:\s*(?:,|&|\band\b|\bor\b)\s*\d{1,2}(?:\s*mm)?)*"
_DIA_AFTER = re.compile(rf"({_SIZES})\s*mm\.?\s*(?:\u00d8|\u03c6|\bdia\b|\bdiameter\b)", re.I)
_DIA_BEFORE = re.compile(
    rf"(?:\u00d8|\u03c6|\bdia\b\.?|\bdiameter\b)\s*(?:of\s*)?({_SIZES})\s*mm", re.I
)
#: Words that give diameters as a range ("up to 12 mm", "above 16 mm", "8 mm to 12 mm"): never
#: turned into a list of sizes.
_DIA_RANGE = re.compile(
    r"\b(?:up\s*to|upto|above|over|below|under|exceeding|more\s+than|less\s+than)\s*\d{1,2}\s*mm"
    r"|\d{1,2}\s*mm\s*(?:to|-|\u2013)\s*\d{1,2}\s*mm",
    re.I,
)
_PER_LEAF = r"\bper\s+leaf\b|\beach\s+leaf\b|\bleaves\b|\bper\s+shutter\b"
_FRAME_WIDE = re.compile(
    r"(\d{2,3})\s*mm\s*wide\s+(?:door\s+|window\s+)?(?:frames?|chowkhats?)\b"
    r"|\b(?:frames?|chowkhats?)\s+(?:of\s+)?(?:width\s*(?:of\s*)?|wide\s*)(\d{2,3})\s*mm"
    r"|\b(?:frames?|chowkhats?)\s+(\d{2,3})\s*mm\s*wide\b",
    re.I,
)
_FRAME_SECTION = re.compile(
    r"\b(?:frames?|chowkhats?)\b[^.;:]{0,30}?(\d{2,3}\s*[x\u00d7]\s*\d{2,3})\s*mm", re.I
)


@dataclass
class Worded:
    """What an item's own words say besides its calculator, read by code only: the parts that
    measure the other members a combined item names, which levels ("up to plinth level"), the
    bar sizes, leaves, the frame's width. Only what the words say without a doubt is filled in;
    ``notes`` say what the words leave to a person."""

    also: list[str] = field(default_factory=list)
    plinth: str | None = None  # "up_to" | "above"
    diameters: list[int] | None = None
    per_leaf: bool = False
    frame_mm: int | None = None
    half_brick: bool = False
    walls_mm: list[int] | None = None
    notes: list[str] = field(default_factory=list)


def _diameters(text: str, out: Worded) -> None:
    if _DIA_RANGE.search(text):
        out.notes.append("Its words give the bar sizes as a range: choose its diameters.")
        return
    sizes: list[int] = []
    for pattern in (_DIA_AFTER, _DIA_BEFORE):
        for found in pattern.finditer(text):
            sizes += [int(n) for n in re.findall(r"\d+", found.group(1))]
    if not sizes:
        return
    odd = sorted({d for d in sizes if d not in IS1786_SIZES})
    if odd:
        listed = ", ".join(f"{d} mm" for d in odd)
        out.notes.append(f"Its words name {listed}, not an IS 1786 bar size: choose its diameters.")
        return
    out.diameters = sorted(set(sizes))


#: A wall's thickness as an item prints it: "230 mm thick", "115mm wide walls".
_WALL_MM = re.compile(r"(?<![\d.])(\d{2,3})\s*mm\s*(?:thick|wide)\b", re.I)
_HALF_BRICK = r"\bhalf[\s-]*brick\b"
#: mm: what a wall half a brick thick can plausibly be drawn as (90 with modular bricks, 110 to
#: 115 with the others): which of the project's walls the words mean, not a rule of measurement.
HALF_BRICK_MM = (90, 125)


def half_brick(description: str) -> bool:
    return _has(_HALF_BRICK, description)


def item_words(description: str, unit: str | None, calculator: str | None) -> Worded:
    """What else the item's words say, for an item measured by ``calculator`` (no request)."""
    out = Worded()
    if not calculator:
        return out
    known = normal_unit(unit) or unit
    text = _EXCLUDED.sub(" ", description)
    named = calculators_by_words(description, unit)
    if calculator in named:
        out.also = [
            c
            for c in named
            if c != calculator and c not in FINISH_CALCULATORS and c not in _SELECTED
        ]
    up, above = _has(_UP_TO_PLINTH, text), _has(_ABOVE_PLINTH, text)
    if up != above:
        out.plinth = "up_to" if up else "above"
    if calculator == "reinforcement":
        _diameters(text, out)
    if calculator == "brickwork":
        out.half_brick = half_brick(text)
        printed_mm = {int(m.group(1)) for m in _WALL_MM.finditer(text)}
        out.walls_mm = sorted(t for t in printed_mm if t >= 50) or None  # 10 mm: its joints
    if calculator == "openings":
        if known == "Nos" and _has(_PER_LEAF, text):
            out.per_leaf = True
        if known == "Sqm":
            widths = {int(next(g for g in m.groups() if g)) for m in _FRAME_WIDE.finditer(text)}
            if len(widths) == 1:
                out.frame_mm = widths.pop()
            elif widths:
                out.notes.append("Its words give more than one frame width: choose frame_mm.")
            elif section := _FRAME_SECTION.search(text):
                out.notes.append(
                    f"Its frame is {section.group(1)} mm: give frame_mm (the frame's width) by "
                    "hand if the shutter is measured inside it."
                )
    return out


#: Calculators that need a selector (which openings) a part read from words cannot give.
_SELECTED = frozenset({"openings", "brickwork", "manual", "derived", "same_as"})


def check_item(
    calculator: str | None, description: str, unit: str | None, also: tuple[str, ...] = ()
) -> Findings:
    """An item's calculator and its ``also`` parts against its own words: one of the members the
    words name must be measured by one of them."""
    found = Findings()
    named = calculators_by_words(description, unit)
    if not named:
        return found
    measured = {c for c in (calculator, *also) if c}
    if measured & set(named):
        found.agree.append(
            f"The item's own words say {', '.join(c for c in named if c in measured)} too."
        )
        rest = [c for c in named if c not in measured]
        if rest and also:
            found.plain.append(f"Its words also name {', '.join(rest)}, which no part measures.")
    else:
        other = f" (or {', '.join(named[1:])})" if len(named) > 1 else ""
        found.against.append(f"The item's words point to {named[0]}{other}.")
    return found


# -- structural schedules and members ------------------------------------------------------------

#: mm a side: what a reading of each size can plausibly be (is this number read right?), not a
#: rule of measurement.
STRUCT_RANGES: dict[str, dict[str, tuple[int, int]]] = {
    "footing": {
        "length_mm": (300, 10000),
        "breadth_mm": (300, 10000),
        "depth_mm": (100, 3000),
        "total_depth_mm": (100, 3000),
    },
    "column": {"width_mm": (100, 3000), "depth_mm": (100, 3000), "diameter_mm": (100, 3000)},
    "beam": {"width_mm": (75, 2000), "depth_mm": (100, 3000), "slab_thickness_mm": (50, 600)},
    "slab": {"thickness_mm": (50, 600)},
}
_WORDS = {
    "length_mm": "length",
    "breadth_mm": "breadth",
    "depth_mm": "depth",
    "total_depth_mm": "overall depth",
    "width_mm": "width",
    "diameter_mm": "diameter",
    "slab_thickness_mm": "slab thickness",
    "thickness_mm": "thickness",
}


def numbers_of(texts: list[str]) -> list[str]:
    return [n for t in texts for n in re.findall(r"\d+(?:\.\d+)?", t)]


def check_printed(mark: str, texts: list[str], spans: list[Span], *, by_line: bool) -> Findings:
    """A transcribed row's numbers against the PDF's own text: on the mark's line, or (a schedule
    with the marks across) anywhere in the table."""
    found = Findings()
    wanted = numbers_of(texts)
    marks = [s for s in spans if normal_mark(s.text) == mark]
    if not marks:
        found.plain.append(f"{mark} is not in the drawing's text (it may be drawn as lines).")
        return found
    if not wanted:
        return found
    if by_line:
        missing = set(wanted)
        for row in marks:
            line = [s.text for s in spans if abs(s.cy - row.cy) <= 1.2 * max(row.height, 1.0)]
            missing = min(missing, {n for n in wanted if not printed(n, line)}, key=len)
    else:
        every = [s.text for s in spans]
        missing = {n for n in wanted if not printed(n, every)}
    where = f"{mark}'s line" if by_line else "the table"
    if missing:
        found.against.append(f"Not on {where} in the drawing's text: {', '.join(sorted(missing))}.")
    else:
        found.agree.append(f"The drawing's own text has these numbers on {where}.")
    return found


def check_sizes(kind: str, sizes: dict[str, int | None], found: Findings) -> None:
    """Sizes no member of this kind has: most likely misread (or a unit misread)."""
    for name, (low, high) in STRUCT_RANGES[kind].items():
        value = sizes.get(name)
        if value is not None and not low <= value <= high:
            found.against.append(f"A {_WORDS[name]} of {value} mm is unlikely for a {kind}.")


def check_drawn(
    kind: str, mark: str, sizes: dict[str, int | None], drawn: list[tuple[list[int], str]]
) -> Findings:
    """A row's size against the members drawn with its mark (``drawn``: sizes in the order
    ``drawn_sizes`` gives them, and where), with the drafting's own tolerance."""
    found = Findings()
    wanted = drawn_sizes(kind, sizes)
    if not wanted:
        return found
    for size, where in drawn:
        if len(size) != len(wanted):
            continue
        shown = " x ".join(map(str, size))
        if all(abs(a - b) <= SIZE_TOLERANCE_MM for a, b in zip(size, wanted, strict=True)):
            found.agree.append(f"{mark} is drawn {shown} on {where}, as the row says.")
        else:
            said = " x ".join(map(str, wanted))
            found.against.append(f"{mark} is drawn {shown} on {where}; the row says {said}.")
    return found


def drawn_sizes(kind: str, sizes: dict[str, int | None]) -> list[int]:
    """What a plan shows of a member's size: a footing's or column's sides (smaller first) or a
    column's diameter, a beam's width, a slab's thickness. Empty when not read."""
    if kind == "footing":
        pair = (sizes.get("length_mm"), sizes.get("breadth_mm"))
    elif kind == "column":
        if sizes.get("diameter_mm"):
            return [int(sizes["diameter_mm"] or 0)]
        pair = (sizes.get("width_mm"), sizes.get("depth_mm"))
    elif kind == "beam":
        return [sizes["width_mm"]] if sizes.get("width_mm") else []
    else:
        return [sizes["thickness_mm"]] if sizes.get("thickness_mm") else []
    return sorted(pair) if None not in pair else []  # type: ignore[type-var,return-value]


def check_member(
    element: str,
    mark: str,
    size: list[int],
    scheduled: dict[str, list[int]] | None,
    beside: list[Span],
    taken: set[Box],
) -> Findings:
    """A mark read at a member: its family, the schedules (``scheduled``: mark -> the size its
    row gives, as ``drawn_sizes``; None: there is no such schedule), the text beside it."""
    found = Findings()
    family = mark_family(mark)
    if family is not None and family != element:
        found.against.append(f"{mark} reads as a {family} mark, and this is a {element}.")
    if scheduled is None:
        found.plain.append(f"There is no {element} schedule to check it against.")
    elif mark not in scheduled:
        found.against.append(f"{mark} is not in the {element} schedules.")
    elif scheduled[mark] and size and len(scheduled[mark]) == len(size):
        shown, said = " x ".join(map(str, size)), " x ".join(map(str, scheduled[mark]))
        if all(abs(a - b) <= SIZE_TOLERANCE_MM for a, b in zip(size, scheduled[mark], strict=True)):
            found.plain.append(f"Its drawn size, {shown}, suits {mark} ({said}).")
        else:
            found.against.append(f"It is drawn {shown}, and {mark} is {said} in the schedule.")
    free = [s for s in beside if (s.x0, s.y0, s.x1, s.y1) not in taken]
    if free:
        found.agree.append(f"The drawing's own text says {mark} beside it.")
    elif beside:
        found.against.append(f"The {mark} written near it belongs to another {element}.")
    return found


def readings_differ(first: dict[str, str], second: dict[str, str] | None) -> list[str]:
    """Where two readings of one row differ (field: first / second); a scan has no text to check
    a number against, so it is read twice."""
    if second is None:
        return ["The second reading has no such row."]
    out = []
    for name in sorted(set(first) | set(second)):
        a, b = first.get(name), second.get(name)
        if _plain(a) != _plain(b):
            out.append(f"{name.replace('_', ' ')} '{a or '-'}' / '{b or '-'}'")
    return out


def _plain(text: str | None) -> str:
    return re.sub(r"\s+", "", plain_text(text or "")).upper().replace("×", "X")
