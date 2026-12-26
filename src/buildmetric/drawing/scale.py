"""Drawing scale from dimension text.

Each dimension number (e.g. "3000") is paired with the dimension line it is written on. For a
line drawn exactly between the extension lines, number / paper length is the scale. Many CAD
styles run the line past the extension lines by a fixed amount, so the paper length is
number / scale + overrun. The overrun is searched for: the scale is the one on which the most
*different* dimension values agree (a row of identical "115" dimensions agrees with itself at
any scale, so it counts once). The title block's "1:100" is reported but not trusted: PDFs are
often printed at another size.
"""

from __future__ import annotations

import itertools
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence

from buildmetric.drawing.layers import guess_role
from buildmetric.drawing.models import ScaleEstimate
from buildmetric.drawing.patterns import (
    IMPERIAL_SCALE_RE,
    NUMBER_RE,
    STATED_SCALE_RE,
    parse_imperial_mm,
    parse_metres_mm,
    plain_text,
)
from buildmetric.drawing.pdf import Mark, Segment, Span

PT_TO_PAPER_MM = 25.4 / 72
#: Ratios within this relative band count as agreeing.
AGREEMENT = 0.005
#: Fewer agreeing dimensions than this and no scale is claimed.
MIN_AGREEING = 5
_BUCKET_PT = 8.0
#: Overruns tried (paper mm, both ends together), from lines stopping short to running on.
_OVERRUNS = [i / 100 for i in range(-200, 501)]


#: Plausible drawing scales (real mm per paper mm): from 1:1 details to 1:100000 site maps.
RATIO_RANGE = (1.0, 100000.0)


def check_ratio(ratio: float) -> float:
    """``ratio`` if it is a plausible drawing scale, else ValueError."""
    if not RATIO_RANGE[0] <= ratio <= RATIO_RANGE[1]:
        raise ValueError(
            f"a scale of 1:{ratio:.4g} is outside 1:{RATIO_RANGE[0]:g} to 1:{RATIO_RANGE[1]:g}"
        )
    return ratio


def parse_ratio(text: str) -> float:
    """A scale written as 1:100, 1 : 50 or 100, as real mm per paper mm."""
    m = re.fullmatch(r"\s*(?:1\s*:\s*)?(\d+(?:\.\d+)?)\s*", text)
    if not m:
        raise ValueError(f"'{text}' is not a scale; write it as 1:100 or 100")
    return check_ratio(float(m.group(1)))


def ratio_from_points(paper_pt: float, real_mm: float) -> float:
    """The scale from two points ``paper_pt`` apart on the page that a human says are
    ``real_mm`` apart in the building (for example the two ends of a dimension line)."""
    if paper_pt <= 0 or real_mm <= 0:
        raise ValueError("the two points and the known length must be more than 0 apart")
    try:
        return check_ratio(real_mm / (paper_pt * PT_TO_PAPER_MM))
    except ValueError as exc:
        raise ValueError(f"{exc}; check the points and the length") from exc


def _stated_scales(spans: list[Span]) -> list[str]:
    found: set[str] = set()
    for s in spans:
        text = plain_text(s.text)
        for m in STATED_SCALE_RE.finditer(text):
            found.add(f"1:{m.group(1)}")
        for m in IMPERIAL_SCALE_RE.finditer(text):
            parts = [float(x) for x in m.group(1).split("/")]
            if len(parts) == 2 and parts[1] == 0:
                continue  # "1/0" is not a scale
            inches = parts[0] / parts[1] if len(parts) == 2 else parts[0]
            if inches > 0:
                found.add(f"1:{12.0 / inches:g}")
    return sorted(found)


def calibrate(
    spans: list[Span],
    segments: list[Segment],
    *,
    sheet: list[Span] | None = None,
    marks: Sequence[Mark] = (),
) -> ScaleEstimate:
    """``sheet`` is the text of the whole sheet when ``spans`` are those of one plan cropped
    out of it: a scale stated on the sheet ("SCALE 1:100") may sit outside the plan."""
    stated = _stated_scales(sheet or spans)
    has_dim_layers = any(guess_role(s.layer) == "dimension" for s in spans)

    def on_dim_layer(layer: str) -> bool:
        return not has_dim_layers or guess_role(layer) == "dimension"

    metric = [
        (s, int(s.text))
        for s in spans
        if on_dim_layer(s.layer) and NUMBER_RE.fullmatch(s.text) and int(s.text)
    ]
    # Metres beside them are the same lengths (3.60 with 230): read together, and whatever
    # is no dimension (a level, an area) agrees with nothing.
    metres = [(s, mm) for s in spans if on_dim_layer(s.layer) and (mm := parse_metres_mm(s.text))]
    metric += metres
    imperial = [
        (s, mm)
        for s in spans
        if on_dim_layer(s.layer) and (mm := parse_imperial_mm(s.text)) is not None
    ]
    # When a sheet genuinely dimensions in feet-and-inches, bare integers (e.g. 3648 US window
    # codes or room callouts) must not hijack calibration into an arbitrary scale.
    if (
        len({mm for _, mm in imperial}) >= MIN_AGREEING
        and (not has_dim_layers or len(imperial) >= len(metric))
    ) or (imperial and not metric):
        numbers = imperial
    else:
        numbers = metric
    lines = [g for g in segments if on_dim_layer(g.layer)]
    in_metres = {id(s) for s, _ in metres} if numbers is metric else set()
    paired = _pairs(numbers, lines, marks)
    pairs = [(value, length) for value, length, _ in paired]
    estimate = ScaleEstimate(stated=stated, samples=len(pairs))
    if not pairs:
        estimate.note = "No dimension text could be paired with a dimension line."
        return estimate

    overrun, items = _best_overrun(pairs)
    best = _densest(items)
    estimate.agreeing = len(best)
    if len(best) < MIN_AGREEING or len({v for _, v in best}) < 2:
        estimate.note = (
            f"Only {len(best)} of {len(pairs)} dimensions agree on a scale; "
            "not enough to calibrate."
        )
        return estimate

    ratio = statistics.median(r for r, _ in best)
    estimate.ratio = round(ratio, 2)
    estimate.mm_per_pt = ratio * PT_TO_PAPER_MM
    estimate.note = f"1:{ratio:.2f} from {len(best)} of {len(pairs)} dimensions."
    if in_metres:
        agreeing = Counter(best)
        written = sum(
            1
            for value, length, text in paired
            if id(text) in in_metres
            and length - overrun > 0.5
            and (value / (length - overrun), value) in agreeing
        )
        if written:
            how = f"{written} written" if written < len(best) else "written"
            estimate.note = f"{estimate.note[:-1]} ({how} in metres)."
    if overrun:
        estimate.note += (
            f" The dimension lines run {abs(overrun):.2f} mm (on paper) "
            f"{'past' if overrun > 0 else 'short of'} the extension lines."
        )
    low, high = best[0][0] / (1 + AGREEMENT), best[-1][0] * (1 + AGREEMENT)
    rival = _densest([it for it in items if not low <= it[0] <= high])
    if len(rival) >= max(MIN_AGREEING, len(best) // 2) and len({v for _, v in rival}) > 1:
        estimate.note += (
            f" Another {len(rival)} dimensions give 1:{statistics.median(r for r, _ in rival):.2f} "
            "(a second viewport or overridden dimension text?); check against a known length."
        )
    for text in stated:
        stated_ratio = float(text.split(":")[1])
        if abs(stated_ratio - ratio) / ratio > 0.02:
            estimate.note += (
                f" The sheet states {text}; the PDF was probably printed at another paper size, "
                "so the calibrated scale is used."
            )
    return estimate


def _best_overrun(pairs: list[tuple[int, float]]) -> tuple[float, list[tuple[float, int]]]:
    """The overrun (paper mm) at which the most different dimension values agree on a ratio,
    and the (ratio, value) items at that overrun. Among equally supported overruns, the one at
    which the ratios agree most tightly wins, then the smallest."""
    best: tuple[tuple[int, int, float, float], float, list[tuple[float, int]]] | None = None
    for overrun in sorted(_OVERRUNS, key=abs):
        items = sorted((v / (length - overrun), v) for v, length in pairs if length - overrun > 0.5)
        run = _densest(items)
        spread = (run[-1][0] - run[0][0]) / run[0][0] if run else 1.0
        score = (len({v for _, v in run}), len(run), -round(spread, 5), -abs(overrun))
        if best is None or score > best[0]:
            best = (score, overrun, items)
    assert best is not None
    return best[1], best[2]


def _densest(items: list[tuple[float, int]]) -> list[tuple[float, int]]:
    """The run of sorted (ratio, value) items that agree within AGREEMENT and holds the most
    different values (then the most items)."""
    best: list[tuple[float, int]] = []
    best_score = (0, 0)
    j = 0
    for i, (low, _) in enumerate(items):
        j = max(j, i)
        while j + 1 < len(items) and items[j + 1][0] <= low * (1 + AGREEMENT):
            j += 1
        run = items[i : j + 1]
        score = (len({v for _, v in run}), len(run))
        if score > best_score:
            best, best_score = run, score
    return best


def _split_chains(lines: list[Segment], marks: Sequence[Mark]) -> list[Segment]:
    """Split continuous dimension chain lines at interior perpendicular extension lines and
    diagonal tick marks so each chained sub-dimension keeps its true segment length."""
    if not any(g.length >= 30 for g in lines):
        return lines
    horiz = [g for g in lines if g.horizontal and g.length >= 2]
    vert = [g for g in lines if not g.horizontal and g.length >= 2]
    ticks = [
        (m.x0, m.y0, m.x1, m.y1) for m in marks if max(abs(m.x1 - m.x0), abs(m.y1 - m.y0)) < 15
    ]
    out = list(lines)
    for g in lines:
        if g.length < 30:
            continue
        cuts: list[float] = []
        if g.horizontal:
            for p in vert:
                if g.x0 + 2 < p.x0 < g.x1 - 2 and p.y0 - 6 <= g.y0 <= p.y1 + 6:
                    cuts.append(p.x0)
            for x0, y0, x1, y1 in ticks:
                if min(y0, y1) - 2 <= g.y0 <= max(y0, y1) + 2:
                    cx = (x0 + x1) / 2
                    if g.x0 + 2 < cx < g.x1 - 2:
                        cuts.append(cx)
        else:
            for p in horiz:
                if g.y0 + 2 < p.y0 < g.y1 - 2 and p.x0 - 6 <= g.x0 <= p.x1 + 6:
                    cuts.append(p.y0)
            for x0, y0, x1, y1 in ticks:
                if min(x0, x1) - 2 <= g.x0 <= max(x0, x1) + 2:
                    cy = (y0 + y1) / 2
                    if g.y0 + 2 < cy < g.y1 - 2:
                        cuts.append(cy)
        if not cuts:
            continue
        lo, hi = (g.x0, g.x1) if g.horizontal else (g.y0, g.y1)
        pts = sorted({round(lo, 2), *[round(c, 2) for c in cuts], round(hi, 2)})
        clean = [pts[0]]
        for c in pts[1:]:
            if c - clean[-1] > 2.0:
                clean.append(c)
        for a, b in itertools.pairwise(clean):
            if b - a >= 2:
                if g.horizontal:
                    out.append(Segment(a, g.y0, b, g.y0, g.layer, g.pen))
                else:
                    out.append(Segment(g.x0, a, g.x0, b, g.layer, g.pen))
    return out


def _pairs(
    numbers: list[tuple[Span, int]], lines: list[Segment], marks: Sequence[Mark] = ()
) -> list[tuple[int, float, Span]]:
    """(dimension value, paper length in mm, its text) for each number paired with its line."""
    eff_lines = _split_chains(lines, marks)
    by_row: dict[tuple[bool, int], list[Segment]] = defaultdict(list)
    for g in eff_lines:
        if g.length < 2:
            continue
        across = g.y0 if g.horizontal else g.x0
        by_row[(g.horizontal, int(across // _BUCKET_PT))].append(g)

    pairs = []
    for text, value in numbers:
        horizontal = text.horizontal
        across = text.cy if horizontal else text.cx
        along = text.cx if horizontal else text.cy
        t_lo, t_hi = (text.x0, text.x1) if horizontal else (text.y0, text.y1)
        reach = max(2 * min(text.height, text.width), 4.0)
        cand: list[Segment] = []
        # Every bucket within reach: large text sits further from its line.
        for key in range(
            int((across - reach) // _BUCKET_PT), int((across + reach) // _BUCKET_PT) + 1
        ):
            cand.extend(by_row.get((horizontal, key), ()))

        best: tuple[float, float, float] | None = None
        for g in cand:
            g_across = g.y0 if horizontal else g.x0
            lo, hi = (g.x0, g.x1) if horizontal else (g.y0, g.y1)
            perp = abs(across - g_across)
            if perp > reach or not lo <= along <= hi:
                continue
            score = (round(perp, 1), abs((lo + hi) / 2 - along))
            if best is None or score < best[:2]:
                best = (*score, g.length)

        # Inline-gapped CAD dimensions split a line on either side of the text; merge the
        # collinear left/right pieces if no single segment on that same axis spans the text.
        inline_reach = max(min(text.height, text.width) * 0.8, 3.0)
        same_row = [g for g in cand if abs((g.y0 if horizontal else g.x0) - across) <= inline_reach]
        if not any(
            (g.x0 if horizontal else g.y0) <= t_lo and (g.x1 if horizontal else g.y1) >= t_hi
            for g in same_row
        ):
            left = max(
                (g for g in same_row if t_lo - 20 <= (g.x1 if horizontal else g.y1) <= t_lo + 4),
                key=lambda g: g.x1 if horizontal else g.y1,
                default=None,
            )
            right = min(
                (g for g in same_row if t_hi - 4 <= (g.x0 if horizontal else g.y0) <= t_hi + 20),
                key=lambda g: g.x0 if horizontal else g.y0,
                default=None,
            )
            if left is not None and right is not None:
                l_across = left.y0 if horizontal else left.x0
                r_across = right.y0 if horizontal else right.x0
                if abs(l_across - r_across) <= 1.0:
                    l_lo = left.x0 if horizontal else left.y0
                    r_hi = right.x1 if horizontal else right.y1
                    pairs.append((value, (r_hi - l_lo) * PT_TO_PAPER_MM, text))
                    continue

        if best is not None:
            pairs.append((value, best[2] * PT_TO_PAPER_MM, text))
    return pairs
