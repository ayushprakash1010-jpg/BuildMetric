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

import re
import statistics
from collections import defaultdict

from buildmetric.drawing.models import ScaleEstimate
from buildmetric.drawing.patterns import NUMBER_RE, STATED_SCALE_RE
from buildmetric.drawing.pdf import Segment, Span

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


def calibrate(
    spans: list[Span], segments: list[Segment], *, sheet: list[Span] | None = None
) -> ScaleEstimate:
    """``sheet`` is the text of the whole sheet when ``spans`` are those of one plan cropped
    out of it: a scale stated on the sheet ("SCALE 1:100") may sit outside the plan."""
    stated = sorted(
        {f"1:{m.group(1)}" for s in sheet or spans for m in STATED_SCALE_RE.finditer(s.text)}
    )
    has_dim_layers = any("DIM" in s.layer.upper() for s in spans)

    def on_dim_layer(layer: str) -> bool:
        return not has_dim_layers or "DIM" in layer.upper()

    numbers = [
        s for s in spans if on_dim_layer(s.layer) and NUMBER_RE.fullmatch(s.text) and int(s.text)
    ]
    lines = [g for g in segments if on_dim_layer(g.layer)]
    pairs = _pairs(numbers, lines)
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
        stated_ratio = int(text.split(":")[1])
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


def _pairs(numbers: list[Span], lines: list[Segment]) -> list[tuple[int, float]]:
    """(dimension value, paper length in mm) for each number paired with its line."""
    by_row: dict[tuple[bool, int], list[Segment]] = defaultdict(list)
    for g in lines:
        if g.length < 2:
            continue
        across = g.y0 if g.horizontal else g.x0
        by_row[(g.horizontal, int(across // _BUCKET_PT))].append(g)

    pairs = []
    for text in numbers:
        horizontal = text.horizontal
        across = text.cy if horizontal else text.cx
        along = text.cx if horizontal else text.cy
        reach = max(2 * min(text.height, text.width), 4.0)
        best: tuple[float, float, float] | None = None
        # Every bucket within reach: large text sits further from its line.
        for key in range(
            int((across - reach) // _BUCKET_PT), int((across + reach) // _BUCKET_PT) + 1
        ):
            for g in by_row.get((horizontal, key), ()):
                g_across = g.y0 if horizontal else g.x0
                lo, hi = (g.x0, g.x1) if horizontal else (g.y0, g.y1)
                perp = abs(across - g_across)
                if perp > reach or not lo <= along <= hi:
                    continue
                score = (round(perp, 1), abs((lo + hi) / 2 - along))
                if best is None or score < best[:2]:
                    best = (*score, g.length)
        if best is not None:
            pairs.append((int(text.text), best[2] * PT_TO_PAPER_MM))
    return pairs
