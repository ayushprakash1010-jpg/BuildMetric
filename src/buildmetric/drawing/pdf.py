"""Reading vector PDFs exported from CAD: text spans and straight segments, each with its layer.

Coordinates are PDF points in the displayed page (rotation removed), origin top-left, y down.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from buildmetric.drawing.patterns import plain_text

#: Segments shorter than this (points) are hatching or arrow ticks, not useful geometry.
_MIN_SEGMENT_PT = 1.0
#: Tolerance (points) for calling a segment horizontal or vertical.
_AXIS_TOL_PT = 0.05


@dataclass(frozen=True)
class Span:
    """One run of text as the CAD program wrote it (usually one string)."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    layer: str
    size: float
    horizontal: bool

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)


@dataclass(frozen=True)
class Segment:
    """A horizontal or vertical straight line."""

    x0: float
    y0: float
    x1: float
    y1: float
    layer: str
    #: Pen width in points (0 when the PDF does not say). Cut wall faces are drawn heavier
    #: than lines seen beyond the cut.
    pen: float = 0.0
    #: Drawn with a dash pattern (a hidden or centre line: something above or beyond the cut).
    dashed: bool = False
    #: A side of a filled path (a column drawn solid).
    filled: bool = False

    @property
    def horizontal(self) -> bool:
        return abs(self.y0 - self.y1) < _AXIS_TOL_PT

    @property
    def length(self) -> float:
        return abs(self.x1 - self.x0) + abs(self.y1 - self.y0)


@dataclass(frozen=True)
class SlopingLine:
    """An oblique straight line with directed endpoints in page points."""

    ax: float
    ay: float
    bx: float
    by: float
    layer: str
    pen: float = 0.0
    dashed: bool = False


@dataclass(frozen=True)
class Mark:
    """The bounding box of one piece of a drawn path (a line, a curve, a rectangle) and its
    layer. Door swings and window symbols are found from these: arcs are not kept as segments.
    One mark per piece, not per path: a CAD program may draw every window of a layer as one
    path, whose box would cover half the plan."""

    x0: float
    y0: float
    x1: float
    y1: float
    layer: str
    #: The path has curves (a door swing is an arc).
    curved: bool = False
    #: The path ends where it starts (a circle or a rectangle; a door swing is open).
    closed: bool = False
    #: The path is filled (a column drawn solid).
    filled: bool = False
    #: Pen width of the path in points (0 when the PDF does not say).
    pen: float = 0.0
    #: A straight line that is neither horizontal nor vertical.
    sloping: bool = False

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class PageContent:
    width: float
    height: float
    page_count: int
    layers: list[str]
    spans: list[Span]
    segments: list[Segment]
    #: Sloping straight lines per layer (not analysed; counted so they are reported).
    oblique: dict[str, int]
    #: Raster images placed on the page (a scan is one large image and nothing else).
    images: int = 0
    #: Every drawn path's bounding box, with its layer.
    marks: list[Mark] = field(default_factory=list)
    #: Sloping straight lines with exact endpoints (used by elevation gable reading).
    slopes: list[SlopingLine] = field(default_factory=list)


def open_page(path: str | Path, page_index: int = 0) -> tuple[pymupdf.Document, pymupdf.Page]:
    # Opened from bytes: a file that fails to parse must not stay locked (Windows).
    doc = pymupdf.open(stream=Path(path).read_bytes(), filetype="pdf")
    if not doc.is_pdf:
        doc.close()
        raise ValueError(f"{Path(path).name} is not a PDF")
    if not 0 <= page_index < doc.page_count:
        count = doc.page_count
        doc.close()
        raise ValueError(f"page {page_index + 1} does not exist (the PDF has {count} page(s))")
    page = doc[page_index]
    if page.rotation:
        # In memory only (the file is never saved): makes text, geometry and the rendered image
        # share one coordinate system.
        page.remove_rotation()
    return doc, page


def read_page(path: str | Path, page_index: int = 0) -> PageContent:
    doc, page = open_page(path, page_index)
    try:
        spans = _merge_runs(_spans(page))
        segments, oblique, marks, slopes = _segments(page)
        layers = sorted(
            {ocg["name"] for ocg in doc.get_ocgs().values()}
            | {s.layer for s in spans if s.layer}
            | {g.layer for g in segments if g.layer}
        )
        return PageContent(
            width=page.rect.width,
            height=page.rect.height,
            page_count=doc.page_count,
            layers=layers,
            spans=spans,
            segments=segments,
            oblique=oblique,
            images=len(page.get_images(full=False)),
            marks=marks,
            slopes=slopes,
        )
    finally:
        doc.close()


def render_png(path: str | Path, page_index: int = 0, *, max_px: int = 4000) -> bytes:
    """Renders the page so that its longer side is at most ``max_px`` pixels."""
    doc, page = open_page(path, page_index)
    try:
        zoom = min(max_px / max(page.rect.width, page.rect.height), 4.0)
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pixmap.tobytes("png")
    finally:
        doc.close()


def _spans(page: pymupdf.Page) -> list[Span]:
    spans: list[Span] = []
    for raw in page.get_texttrace():
        text = "".join(chr(c[0]) for c in raw["chars"] if c[0] > 0).strip()
        if not text:
            continue
        x0, y0, x1, y1 = raw["bbox"]
        dx, dy = raw["dir"]
        spans.append(
            Span(
                text=" ".join(plain_text(text).split()),
                x0=x0,
                y0=y0,
                x1=x1,
                y1=y1,
                layer=raw.get("layer") or "",
                size=raw["size"],
                horizontal=abs(dx) >= abs(dy),
            )
        )
    return spans


def _merge_runs(spans: list[Span]) -> list[Span]:
    """Joins pieces of one string that the PDF split (e.g. at a font change).

    Two spans are joined when they are on the same layer and baseline, have the same size and
    the gap between them is smaller than about a third of the text size.
    """
    ordered = sorted(spans, key=lambda s: (not s.horizontal, round(s.y0, 1), s.x0))
    merged: list[Span] = []
    for span in ordered:
        prev = merged[-1] if merged else None
        if (
            prev is not None
            and prev.horizontal
            and span.horizontal
            and prev.layer == span.layer
            and abs(prev.size - span.size) < 0.01
            and abs(prev.y0 - span.y0) < 0.2 * span.size
            and -0.05 * span.size <= span.x0 - prev.x1 < 0.35 * span.size
        ):
            gap = span.x0 - prev.x1
            joiner = " " if gap > 0.15 * span.size else ""
            merged[-1] = Span(
                text=prev.text + joiner + span.text,
                x0=prev.x0,
                y0=min(prev.y0, span.y0),
                x1=span.x1,
                y1=max(prev.y1, span.y1),
                layer=prev.layer,
                size=prev.size,
                horizontal=True,
            )
        else:
            merged.append(span)
    return merged


def _segments(
    page: pymupdf.Page,
) -> tuple[list[Segment], dict[str, int], list[Mark], list[SlopingLine]]:
    out: list[Segment] = []
    oblique: dict[str, int] = {}
    marks: list[Mark] = []
    slopes: list[SlopingLine] = []

    def add(ax: float, ay: float, bx: float, by: float, layer: str, *style) -> bool:
        """Keeps a horizontal or vertical line; True when the line is sloping. ``style`` is the
        pen, dashed and filled."""
        if abs(bx - ax) + abs(by - ay) < _MIN_SEGMENT_PT:
            return False
        if abs(ay - by) < _AXIS_TOL_PT or abs(ax - bx) < _AXIS_TOL_PT:
            out.append(Segment(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by), layer, *style))
            return False
        oblique[layer] = oblique.get(layer, 0) + 1
        slopes.append(SlopingLine(ax, ay, bx, by, layer, style[0], style[1]))
        return True

    for drawing in page.get_drawings():
        layer = drawing.get("layer") or ""
        pen = float(drawing.get("width") or 0.0)
        dashed = _is_dashed(drawing.get("dashes"))
        filled = drawing.get("fill") is not None
        closed = bool(drawing.get("closePath")) or _ends_where_it_starts(drawing["items"])
        style = (pen, dashed, filled)
        for item in drawing["items"]:
            kind = item[0]
            mark = _mark(item, layer, closed=closed, filled=filled, pen=pen)
            if kind == "l":
                a, b = item[1], item[2]
                if add(a.x, a.y, b.x, b.y, layer, *style):
                    mark = Mark(**{**mark.__dict__, "sloping": True})
                marks.append(mark)
            elif kind == "re":
                marks.append(Mark(**{**mark.__dict__, "closed": True}))
                r = item[1]
                for ax, ay, bx, by in (
                    (r.x0, r.y0, r.x1, r.y0),
                    (r.x1, r.y0, r.x1, r.y1),
                    (r.x0, r.y1, r.x1, r.y1),
                    (r.x0, r.y0, r.x0, r.y1),
                ):
                    add(ax, ay, bx, by, layer, *style)
            elif kind == "qu":
                marks.append(Mark(**{**mark.__dict__, "closed": True}))
                q = item[1]
                corners = [q.ul, q.ur, q.lr, q.ll]
                for i in range(4):
                    a, b = corners[i], corners[(i + 1) % 4]
                    add(a.x, a.y, b.x, b.y, layer, *style)
            else:
                marks.append(mark)
    return out, oblique, marks, slopes


def _is_dashed(dashes: str | None) -> bool:
    """pymupdf gives the dash pattern as "[on off ...] phase"; "[] 0" is a solid line."""
    if not dashes:
        return False
    inside = dashes.strip().partition("]")[0].strip(" [")
    return any(float(v) > 0 for v in inside.split() if _number(v))


def _number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def _ends_where_it_starts(items: list) -> bool:
    points = [p for item in items if item[0] in ("l", "c") for p in (item[1], item[-1])]
    if len(points) < 4:
        return False
    first, last = points[0], points[-1]
    return abs(first.x - last.x) < 0.01 and abs(first.y - last.y) < 0.01


def _mark(item: tuple, layer: str, **flags) -> Mark:
    """The box of one path item: a line ("l"), a cubic curve ("c": the box of its control
    points, which for an arc is the arc's own box), a rectangle ("re") or a quad ("qu")."""
    kind = item[0]
    if kind == "re":
        r = item[1]
        points = [(r.x0, r.y0), (r.x1, r.y1)]
    elif kind == "qu":
        q = item[1]
        points = [(p.x, p.y) for p in (q.ul, q.ur, q.lr, q.ll)]
    else:
        points = [(p.x, p.y) for p in item[1:] if hasattr(p, "x")]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return Mark(min(xs), min(ys), max(xs), max(ys), layer, kind == "c", **flags)
