"""Checks of what the AI read, by code, against what the drawing and the BOQ themselves say.

These cost no request. Each check either confirms a reading, speaks against it, or has nothing
to say; ``settle`` turns them into the proposal's verdict. The model's own confidence is never
used. Tolerances here are reading tolerances (is this the same thing?), not measurement rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from buildmetric.ai.proposals import Verdict
from buildmetric.boq import normal_unit
from buildmetric.drawing.draft_structure import SIZE_TOLERANCE_MM
from buildmetric.drawing.patterns import kind_for_tag, parse_size, plain_text
from buildmetric.drawing.pdf import Mark, Span
from buildmetric.drawing.structural_schedule import mark_family, normal_mark
from buildmetric.geometry.edits import space_at
from buildmetric.geometry.models import FloorGeometry, OpeningGeom, SpaceGeom
from buildmetric.model.building import ALLOWED_UNITS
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
    name: str, size: str | None, space: SpaceGeom, inside: dict[str, list[str]], has_text: bool
) -> Findings:
    """A space's name against the drawing's text, and its printed size against the drawn one."""
    found = Findings()
    wanted = set(words(name))
    here = {w for text in inside.get(space.id, []) for w in words(text)}
    if wanted and wanted <= here:
        found.agree.append(f"The drawing's own text says {name} here.")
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
) -> Findings:
    """An opening's tag against the schedule (``widths``: type -> width), the drawing's text
    (``taken``: boxes of tags already given to another opening) and the door swing."""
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
    beside = [s for s in spans if s.text == tag and _gap(s, op.bbox) <= NEAR_PT]
    free = [s for s in beside if (s.x0, s.y0, s.x1, s.y1) not in taken]
    if free:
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


def check_quote(value: object, quote: str | None, text: str | None) -> Findings:
    """A value from the notes: its number must stand in the words quoted, and those in the
    drawing's text (``text``; None: it has none)."""
    found = Findings()
    if not quote or not printed(value, [quote]):
        found.against.append(f"The words it quotes do not say {value}.")
        return found
    if text is None:
        found.plain.append("The drawing has no text of its own to check the quote against.")
    elif " ".join(words(quote)) in " ".join(words(text)):
        found.agree.append("The quote stands in the drawing's own text.")
    else:
        found.against.append("The quote is not in the drawing's text.")
    return found


# -- BOQ items -----------------------------------------------------------------------------------

_FORMWORK = r"cent(?:er|r)(?:e)?ing|shuttering|form\s?work"
_CONCRETE = r"concrete|\bR\.?\s?C\.?\s?C\b"
#: What an item's own words say measures it, most particular first: (words that must all be
#: there, calculator). A cross-check of the AI's choice, never a choice of its own.
_BY_WORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    ((r"\bextra\b", _FORMWORK, r"height"), "extra_height_formwork"),
    ((_FORMWORK, r"\bedges?\b"), "edge_formwork"),
    ((_FORMWORK, r"\bcolumns?\b|\bpillars?\b"), "column_formwork"),
    ((_FORMWORK, r"\blintels?\b"), "lintel_formwork"),
    ((_FORMWORK, r"\bbeams?\b|\bgirders?\b"), "beam_formwork"),
    ((_FORMWORK, r"\blandings?\b"), "landing_formwork"),
    ((_FORMWORK, r"\bstair"), "stair_formwork"),
    ((_FORMWORK, r"suspended floor|\bslabs?\b|\broofs?\b"), "slab_formwork"),
    ((_FORMWORK, r"\bfootings?\b|\bfoundations?\b"), "footing_formwork"),
    ((r"thermo.?mechanically|\bT\.?M\.?T\b|steel reinforcement|reinforcement bars|\bFe.?\s?\d{3}",),
     "reinforcement"),
    ((r"\bfilling\b",), "derived"),
    ((r"\bexcavat",), "excavation"),
    ((r"\bskirting\b",), "skirting"),
    ((r"\bdado\b",), "dado"),
    ((r"\bplaster", r"\bexternal\b|\bouter\b|\bexterior\b"), "external_plaster"),
    ((r"\bplaster", r"\bceilings?\b|\bsoffits?\b"), "ceiling_plaster"),
    ((r"\bpaint|\bweather", r"\bexterior\b|\bexternal\b|\bouter\b"), "external_paint"),
    ((r"\bdistemper|\bpaint|\bemulsion\b", r"\bwalls?\b"), "wall_paint"),
    ((r"\bbrick\s?work\b|\bbrick masonry\b|\bblock\s?(?:work|masonry)\b",), "brickwork"),
    ((r"\bdoors?\b|\bwindows?\b|\bventilators?\b",), "openings"),
    ((_CONCRETE, r"1:4:8|1:5:10|1:3:6|levelling course|\bP\.?C\.?C\b"), "footing_pcc"),
    ((_CONCRETE, r"\bcolumns?\b|\bpillars?\b"), "column_concrete"),
    ((_CONCRETE, r"\blintels?\b"), "lintel_concrete"),
    ((_CONCRETE, r"\bstair"), "stair_concrete"),
    ((_CONCRETE, r"\bfootings?\b|\bfoundations?\b"), "footing_concrete"),
    ((r"\bplaster", r"\bwalls?\b"), "wall_plaster"),
    ((r"\bfloor(?:ing|s)?\b",), "flooring"),
)  # fmt: skip


def calculator_by_words(description: str, unit: str | None) -> str | None:
    """The calculator the item's own words name, where its unit suits it; None: they do not."""
    known = normal_unit(unit) or unit
    for needed, calculator in _BY_WORDS:
        if all(re.search(p, description, re.IGNORECASE) for p in needed):
            units = {u.value for u in ALLOWED_UNITS[calculator]}
            return calculator if known in units else None
    return None


def check_item(calculator: str | None, description: str, unit: str | None) -> Findings:
    """An item's calculator against its own words."""
    found = Findings()
    said = calculator_by_words(description, unit)
    if said is None:
        return found
    if said == calculator:
        found.agree.append(f"The item's own words say {said} too.")
    else:
        found.against.append(f"The item's words point to {said}.")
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
