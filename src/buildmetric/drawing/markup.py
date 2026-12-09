"""A marked-up copy of the drawings, for checking a takeoff against what it was read from.

Every model entity read from a drawing (a room, a wall, an opening, an external face outline,
or a footing, column, frame beam, or slab) is outlined where it was read and labelled with its
id and the Refs of the measurement lines that use it (the Ref column of the measurement sheet).
An entity no line uses is labelled "no line".
The marks are drawn on their own layer, "BuildMetric markup", so a PDF viewer can hide them.
This module only draws: it computes no quantity.
"""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf

Box = tuple[float, float, float, float]

LAYER = "BuildMetric markup"
COLOURS = {
    "room": (0.10, 0.35, 0.90),
    "wall": (0.95, 0.45, 0.00),
    "opening": (0.00, 0.60, 0.20),
    "face": (0.55, 0.15, 0.65),
    "footing": (0.45, 0.25, 0.10),
    "column": (0.80, 0.10, 0.15),
    "beam": (0.00, 0.45, 0.55),
    "slab": (0.20, 0.45, 0.75),
}
UNUSED = (0.55, 0.55, 0.55)
#: Refs written in a label before "+N more".
MAX_REFS = 4


@dataclass(frozen=True)
class Highlight:
    """One entity on one page: its boxes (page points, as read), id, kind and line Refs."""

    page: int
    boxes: list[Box]
    entity: str
    kind: str
    refs: list[str]

    @property
    def label(self) -> str:
        if not self.refs:
            return f"{self.entity}: no line"
        shown = ", ".join(self.refs[:MAX_REFS])
        more = len(self.refs) - MAX_REFS
        return f"{self.entity}: {shown}" + (f" +{more} more" if more > 0 else "")


def markup_pdf(drawings: list[tuple[bytes, list[Highlight]]]) -> bytes:
    """``drawings``: each drawing's PDF and its highlights. The pages that have highlights are
    copied, in drawing and page order, and marked."""
    out = pymupdf.open()
    layer = out.add_ocg(LAYER, on=True)
    for data, highlights in drawings:
        source = pymupdf.open(stream=data, filetype="pdf")
        try:
            for number in sorted({h.page for h in highlights}):
                if not 0 <= number < source.page_count:
                    continue
                out.insert_pdf(source, from_page=number, to_page=number)
                page = out[out.page_count - 1]
                if page.rotation:
                    # The boxes were read with the rotation removed (see drawing.pdf.open_page).
                    page.remove_rotation()
                _mark(page, [h for h in highlights if h.page == number], layer)
        finally:
            source.close()
    if out.page_count == 0:
        out.close()
        raise ValueError("no entity of the model was read from a drawing")
    data = out.tobytes(garbage=3, deflate=True)
    out.close()
    return data


def _mark(page: pymupdf.Page, highlights: list[Highlight], layer: int) -> None:
    size = max(3.0, min(page.rect.width, page.rect.height) / 250)
    taken: list[pymupdf.Rect] = []  # labels already placed on this page
    for h in highlights:
        colour = COLOURS.get(h.kind, COLOURS["room"]) if h.refs else UNUSED
        for rect in _visible(h.boxes, size):
            page.draw_rect(rect, color=colour, width=size / 6, oc=layer)
            # Every box is labelled: in a group (14 identical rooms, 33 doors of one type)
            # each member says which entry and lines it belongs to.
            point = _label_point(page.rect, rect, h.label, size, taken)
            page.insert_text(point, h.label, fontsize=size, color=colour, oc=layer)


def _visible(boxes: list[Box], size: float) -> list[pymupdf.Rect]:
    """The boxes worth drawing, once each: a sliver smaller than the label text in both
    directions (a wall stub a few mm long) is left out, unless the entity has nothing else."""
    rects: list[pymupdf.Rect] = []
    for x0, y0, x1, y1 in boxes:
        rect = pymupdf.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        if rect.width <= 0 and rect.height <= 0:
            continue
        if not any(_same(rect, r) for r in rects):
            rects.append(rect)
    shown = [r for r in rects if max(r.width, r.height) >= size / 2]
    if not shown and rects:
        shown = [max(rects, key=lambda r: r.width * r.height + r.width + r.height)]
    return shown


def _same(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    return all(abs(p - q) < 0.01 for p, q in zip(a, b, strict=True))


def _label_point(
    page: pymupdf.Rect, rect: pymupdf.Rect, text: str, size: float, taken: list[pymupdf.Rect]
) -> tuple[float, float]:
    """Where to write a box's label: the first of a few places around the box that is on the
    page and clear of the labels already written, else the place that overlaps them least.
    Returns the text's baseline start; the label's own box is added to ``taken``."""
    width = pymupdf.get_text_length(text, fontname="helv", fontsize=size)
    gap = size / 3
    middle = (rect.y0 + rect.y1 + size) / 2
    candidates = [
        (rect.x0, rect.y0 - gap),  # above, from the left edge
        (rect.x0, rect.y1 + size + gap),  # below
        (rect.x1 - width, rect.y0 - gap),  # above, ending at the right edge
        (rect.x1 - width, rect.y1 + size + gap),  # below, right
        (rect.x1 + gap, middle),  # right of the box
        (rect.x0 - width - gap, middle),  # left of the box
        (rect.x0 + gap, rect.y0 + size + gap),  # inside, top left
    ]
    best: tuple[float, pymupdf.Rect] | None = None
    for x, y in candidates:
        x = min(max(x, page.x0), page.x1 - width)
        y = min(max(y, page.y0 + size), page.y1)
        box = pymupdf.Rect(x, y - size, x + width, y + size / 4)
        overlap = sum(_area(box & other) for other in taken)
        if best is None or overlap < best[0]:
            best = (overlap, box)
        if overlap == 0:
            break
    assert best is not None
    box = best[1]
    taken.append(box)
    return (box.x0, box.y1 - size / 4)


def _area(rect: pymupdf.Rect) -> float:
    return 0.0 if rect.is_empty else rect.width * rect.height
