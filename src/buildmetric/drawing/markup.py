"""A marked-up copy of the drawings, for checking a takeoff against what it was read from.

Every model entity read from a drawing (a room, a wall, an opening) is outlined where it was
read and labelled with its id and the Refs of the measurement lines that use it (the Ref column
of the measurement sheet). An entity no line uses is labelled "no line". The marks are drawn on
their own layer, "BuildMetric markup", so a PDF viewer can hide them. This module only draws: it
computes no quantity.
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
    for h in highlights:
        colour = COLOURS.get(h.kind, COLOURS["room"]) if h.refs else UNUSED
        for x0, y0, x1, y1 in h.boxes:
            rect = pymupdf.Rect(x0, y0, x1, y1)
            if rect.is_empty:
                continue
            page.draw_rect(rect, color=colour, width=size / 6, oc=layer)
        if h.boxes:
            x0, y0, _, _ = h.boxes[0]
            page.insert_text(
                (x0, max(size, y0 - size / 3)), h.label, fontsize=size, color=colour, oc=layer
            )
