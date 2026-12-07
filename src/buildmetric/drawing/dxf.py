"""DXF input: model space is redrawn as a layered vector PDF at a known scale.

The PDF then goes through the same reader, viewer and measuring tools as a CAD-exported PDF.
Each DXF layer becomes a PDF layer (optional content group) of the same name. Blocks and
dimensions are exploded; entities on layer 0 inside a block take the block reference's layer, as
CAD does. Arcs and curves are drawn as short straight pieces. Text keeps its insertion point,
height and angle; the PDF font differs from the CAD font, so text widths are approximate.

When the DXF states its units ($INSUNITS) the scale is exact. Without units the drawing is
drawn as if in millimetres and the scale must come from the dimension text, as for a PDF.
"""

from __future__ import annotations

import functools
import io
import math
import os
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

import pymupdf
from pydantic import BaseModel, Field

from buildmetric.drawing.patterns import plain_text

PT_TO_PAPER_MM = 25.4 / 72
#: Scales tried in turn until the drawing fits on an A0 sheet: 1:100 as plotted plans usually
#: are, then smaller scales for large sites.
_RATIOS = (100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 50000)
_SMALL_RATIOS = (50, 25, 20, 10, 5, 2, 1)
_MAX_PAGE_PT = 3370.0  # A0 long side
_MARGIN_PT = 36.0
_CAP_HEIGHT = 0.718  # Helvetica cap height / font size
_LINE_SPACING = 5 / 3  # MTEXT default line pitch / text height
_MAX_DEPTH = 12
_UNITS_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 14: 100.0}
_UNIT_NAMES = {1: "inches", 2: "feet", 4: "mm", 5: "cm", 6: "m", 14: "dm"}
_TEXT_TYPES = {"TEXT", "MTEXT", "ATTRIB"}
_CURVE_TYPES = {
    "LINE",
    "LWPOLYLINE",
    "POLYLINE",
    "ARC",
    "CIRCLE",
    "ELLIPSE",
    "SPLINE",
    "SOLID",
    "TRACE",
    "3DFACE",
}
_EXPLODE_TYPES = {"DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION", "LEADER", "MLEADER"}


class DxfConversion(BaseModel):
    """How a DXF was turned into a PDF."""

    #: Real millimetres per paper millimetre of the generated PDF (100.0 means 1:100).
    ratio: float
    #: True when the DXF states its units, so ``ratio`` is exact.
    exact: bool
    units: str
    layers: list[str]
    lines: int
    texts: int
    #: Entity types not drawn, with counts.
    skipped: dict[str, int] = Field(default_factory=dict)
    #: Layers that are off or frozen in the DXF; their entities are not drawn.
    hidden_layers: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


@dataclass
class _Line:
    layer: str
    points: list[tuple[float, float]]


@dataclass
class _Text:
    layer: str
    text: str
    x: float
    y: float
    height: float
    angle: float  # degrees, counter-clockwise
    #: Anchor of (x, y) on the text: horizontal 0/0.5/1, vertical 0 = baseline .. 1 = cap top.
    fx: float
    fy: float


class DxfError(ValueError):
    pass


def convert_dxf(data: bytes) -> tuple[bytes, DxfConversion]:
    """Returns the PDF bytes and a description of the conversion."""
    from ezdxf import recover
    from ezdxf.lldxf.const import DXFStructureError

    try:
        doc, auditor = recover.read(io.BytesIO(data))
    except (DXFStructureError, OSError, UnicodeDecodeError) as exc:
        raise DxfError(f"Not a readable DXF file ({exc}). Save it from CAD as DXF.") from exc
    notes: list[str] = []
    if auditor.has_errors:
        notes.append(f"The DXF had {len(auditor.errors)} structural error(s); some were repaired.")

    code = int(doc.header.get("$INSUNITS", 0) or 0)
    unit_mm = _UNITS_MM.get(code)
    if unit_mm is None:
        notes.append(
            "The DXF does not state its units; it was drawn as if in millimetres. The scale "
            "comes from the dimension text; check it."
        )

    hidden = sorted(layer.dxf.name for layer in doc.layers if layer.is_off() or layer.is_frozen())
    skipped: Counter[str] = Counter()
    lines: list[_Line] = []
    texts: list[_Text] = []
    for item in _walk(doc.modelspace(), None, 0, skipped):
        if item.layer.upper() == "DEFPOINTS":  # never plotted by CAD
            continue
        if item.layer in hidden:
            skipped["(on hidden layers)"] += 1
        elif isinstance(item, _Line):
            lines.append(item)
        else:
            texts.append(item)
    if not lines and not texts:
        raise DxfError("The DXF model space has nothing that can be drawn.")
    if any(len(layout) for layout in doc.layouts if not layout.is_modelspace):
        notes.append(
            "Only model space was read; title blocks drawn in paper space layouts are not included."
        )

    factor = unit_mm or 1.0
    lines, texts, outliers = _drop_far_away(lines, texts)
    if outliers:
        notes.append(f"{outliers} item(s) far outside the drawing were left out.")
    xs = [x for ln in lines for x, _ in ln.points]
    ys = [y for ln in lines for _, y in ln.points]
    for t in texts:  # both ends of the text, so it is not cut off at the page edge
        reach = len(t.text) * 0.75 * t.height
        rad = math.radians(t.angle)
        xs += [t.x, t.x + math.cos(rad) * reach * (1 - t.fx), t.x - math.cos(rad) * reach * t.fx]
        ys += [t.y + t.height, t.y + math.sin(rad) * reach * (1 - t.fx)]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    span_mm = max(x1 - x0, y1 - y0, 1e-6) * factor
    ratio = _choose_ratio(span_mm, factor, texts)
    pt_per_unit = factor / ratio / PT_TO_PAPER_MM
    width = (x1 - x0) * pt_per_unit + 2 * _MARGIN_PT
    height = (y1 - y0) * pt_per_unit + 2 * _MARGIN_PT

    def to_page(x: float, y: float) -> pymupdf.Point:  # DXF y points up; PDF y points down
        return pymupdf.Point(
            _MARGIN_PT + (x - x0) * pt_per_unit, _MARGIN_PT + (y1 - y) * pt_per_unit
        )

    pdf = pymupdf.open()
    page = pdf.new_page(width=max(width, 72.0), height=max(height, 72.0))
    layer_names = sorted({ln.layer for ln in lines} | {t.layer for t in texts})
    ocg = {name: pdf.add_ocg(name or "0") for name in layer_names}

    shape = page.new_shape()
    for name in layer_names:
        drew = False
        for ln in (ln for ln in lines if ln.layer == name):
            for a, b in zip(ln.points, ln.points[1:], strict=False):
                pa, pb = to_page(*a), to_page(*b)
                if abs(pa - pb) > 1e-3:
                    shape.draw_line(pa, pb)
                    drew = True
        if drew:
            shape.finish(color=(0, 0, 0), width=0.25, closePath=False, oc=ocg[name])
    shape.commit()

    uni_registered = [False]
    for t in texts:
        size_pt = t.height * pt_per_unit / _CAP_HEIGHT
        if size_pt < 0.3:
            skipped["(text too small to print)"] += 1
            continue
        _insert_text(page, t, to_page(t.x, t.y), size_pt, ocg[t.layer], uni_registered)

    info = DxfConversion(
        ratio=float(ratio),
        exact=unit_mm is not None,
        units=_UNIT_NAMES.get(code, "not stated"),
        layers=layer_names,
        lines=sum(len(ln.points) - 1 for ln in lines),
        texts=len(texts),
        skipped=dict(sorted(skipped.items())),
        hidden_layers=hidden,
        notes=notes,
    )
    if skipped:
        info.notes.append(
            "Not drawn: " + ", ".join(f"{n} {kind}" for kind, n in sorted(skipped.items())) + "."
        )
    return pdf.tobytes(garbage=1, deflate=True), info


def _walk(entities: Iterable, inherited: str | None, depth: int, skipped: Counter) -> Iterator:
    for e in entities:
        kind = e.dxftype()
        layer = e.dxf.get("layer", "0")
        if layer == "0" and inherited:
            layer = inherited
        try:
            if kind == "INSERT":
                if depth >= _MAX_DEPTH:
                    skipped["INSERT (nested too deep)"] += 1
                    continue
                for ref in e.multi_insert() if e.mcount > 1 else [e]:
                    yield from _walk(ref.virtual_entities(), layer, depth + 1, skipped)
                    for attrib in ref.attribs:
                        if not attrib.is_invisible:
                            yield from _walk([attrib], layer, depth + 1, skipped)
            elif kind in _EXPLODE_TYPES:
                yield from _walk(e.virtual_entities(), layer, depth + 1, skipped)
            elif kind in _TEXT_TYPES:
                text = _text(e, layer)
                if text is not None:
                    yield from text
            elif kind in _CURVE_TYPES:
                yield from _curves(e, layer)
            elif kind == "HATCH":
                yield from _hatch_outline(e, layer)
            elif kind == "POINT" or layer.upper() == "DEFPOINTS":
                continue  # dimension definition points: not part of the drawing
            else:
                skipped[kind] += 1
        except Exception:  # one malformed entity must not stop the conversion
            skipped[f"{kind} (unreadable)"] += 1


def _curves(e, layer: str) -> Iterator[_Line]:
    from ezdxf import path

    p = path.make_path(e)
    yield from _from_path(p, layer)


def _hatch_outline(e, layer: str) -> Iterator[_Line]:
    from ezdxf import path

    for p in path.from_hatch(e):
        yield from _from_path(p, layer)


def _from_path(p, layer: str) -> Iterator[_Line]:
    for sub in p.sub_paths() if p.has_sub_paths else [p]:
        points = [(v.x, v.y) for v in sub.flattening(distance=0.01 * max(_size(sub), 1.0))]
        if len(points) >= 2:
            yield _Line(layer, points)


def _size(p) -> float:
    xs = [v.x for v in p.control_vertices()] or [0.0]
    ys = [v.y for v in p.control_vertices()] or [0.0]
    return max(max(xs) - min(xs), max(ys) - min(ys)) / 50


_DXF_UNICODE_RE = re.compile(r"\\U\+([0-9a-fA-F]{4})")
_DXF_CTRL_RE = re.compile(r"%%([uokdpc%])", re.I)
_DXF_CTRL_MAP = {"d": "°", "p": "±", "c": "Ø", "%": "%"}


def _decode_dxf_text(text: str) -> str:
    """Decode AutoCAD %% formatting codes and \\U+XXXX escapes left in TEXT/MTEXT strings."""
    text = _DXF_UNICODE_RE.sub(lambda m: chr(int(m.group(1), 16)), text)
    return _DXF_CTRL_RE.sub(lambda m: _DXF_CTRL_MAP.get(m.group(1).lower(), ""), text).strip()


def _choose_ratio(span_mm: float, factor: float, texts: list[_Text]) -> float:
    max_span_pt = _MAX_PAGE_PT - 2 * _MARGIN_PT
    ratio = float(
        next((r for r in _RATIOS if span_mm / r / PT_TO_PAPER_MM <= max_span_pt), _RATIOS[-1])
    )
    heights = [t.height for t in texts if t.height > 0]
    med_h = statistics.median(heights) if heights else 0.0
    med_pt = med_h * (factor / ratio / PT_TO_PAPER_MM) / _CAP_HEIGHT
    if span_mm / ratio < 60.0 or (med_h > 0 and med_pt < 0.8):
        for r in _SMALL_RATIOS:
            if span_mm / r / PT_TO_PAPER_MM > max_span_pt:
                continue
            ratio = float(r)
            med_pt = med_h * (factor / ratio / PT_TO_PAPER_MM) / _CAP_HEIGHT
            if span_mm / ratio >= 120.0 and (med_h == 0 or med_pt >= 1.5):
                break
    return ratio


@functools.lru_cache(maxsize=1)
def _unicode_font() -> tuple[str, pymupdf.Font] | None:
    """First available system TrueType font with wide Unicode coverage, or None."""
    for path in (
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/tahoma.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "/usr/share/fonts/opentype/noto/NotoSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ):
        if os.path.isfile(path):
            return path, pymupdf.Font(fontfile=path)
    return None


def _text(e, layer: str) -> list[_Text] | None:
    kind = e.dxftype()
    if kind == "MTEXT":
        height = e.dxf.get("char_height", 2.5)
        lines = [decoded for ln in e.plain_text(split=True) if (decoded := _decode_dxf_text(ln))]
        if not lines:
            return None
        attach = e.dxf.get("attachment_point", 1)
        col, row = (attach - 1) % 3, (attach - 1) // 3  # 0 left/top .. 2 right/bottom
        angle = e.get_rotation()
        ix, iy = e.dxf.insert.x, e.dxf.insert.y
        pitch = height * _LINE_SPACING
        block = height + pitch * (len(lines) - 1)
        top = {0: 0.0, 1: block / 2, 2: block}[row]  # how far the top is above the insert
        out = []
        rad = math.radians(angle)
        for i, line in enumerate(lines):
            down = height + i * pitch - top  # baseline below the insert point, along "up"
            out.append(
                _Text(
                    layer,
                    line,
                    ix + math.sin(rad) * down,
                    iy - math.cos(rad) * down,
                    height,
                    angle,
                    col / 2,
                    0.0,
                )
            )
        return out
    text = _decode_dxf_text(e.plain_text())
    if not text:
        return None
    height = e.dxf.get("height", 2.5)
    halign, valign = e.dxf.get("halign", 0), e.dxf.get("valign", 0)
    insert = e.dxf.insert
    point = insert
    fx, fy = 0.0, 0.0
    if halign in (1, 2, 4) or valign:
        point = e.dxf.get("align_point", insert)
        fx = {1: 0.5, 2: 1.0, 4: 0.5}.get(halign, 0.0)
        fy = {1: -0.25, 2: 0.5, 3: 1.0}.get(valign, 0.0)
        if halign == 4:  # "middle": centred both ways
            fy = 0.5
    return [_Text(layer, text, point.x, point.y, height, e.dxf.get("rotation", 0.0), fx, fy)]


def _drop_far_away(lines: list[_Line], texts: list[_Text]) -> tuple[list[_Line], list[_Text], int]:
    """Stray objects far from the drawing would shrink it to a dot; they are left out."""
    xs = sorted(x for ln in lines for x, _ in ln.points)
    ys = sorted(y for ln in lines for _, y in ln.points)
    if len(xs) < 20:
        return lines, texts, 0

    def bounds(values: list[float]) -> tuple[float, float]:
        lo, hi = values[len(values) // 100], values[-1 - len(values) // 100]
        pad = max(hi - lo, 1.0)
        return lo - pad, hi + pad

    (bx0, bx1), (by0, by1) = bounds(xs), bounds(ys)

    def inside(x: float, y: float) -> bool:
        return bx0 <= x <= bx1 and by0 <= y <= by1

    kept_lines = [ln for ln in lines if all(inside(x, y) for x, y in ln.points)]
    kept_texts = [t for t in texts if inside(t.x, t.y)]
    dropped = len(lines) - len(kept_lines) + len(texts) - len(kept_texts)
    return kept_lines, kept_texts, dropped


def _insert_text(
    page: pymupdf.Page,
    t: _Text,
    anchor: pymupdf.Point,
    size: float,
    oc: int,
    uni_registered: list[bool],
):
    plain = plain_text(t.text)
    fontname = "helv"
    try:
        plain.encode("cp1252")
        text = plain
        width = pymupdf.get_text_length(text, fontname="helv", fontsize=size)
    except UnicodeEncodeError:
        uni = _unicode_font()
        if uni is not None:
            fontfile, font = uni
            if not uni_registered[0]:
                page.insert_font(fontname="uni", fontfile=fontfile)
                uni_registered[0] = True
            fontname = "uni"
            text = plain
            width = font.text_length(text, fontsize=size)
        else:
            text = plain.encode("cp1252", "replace").decode("cp1252")
            width = pymupdf.get_text_length(text, fontname="helv", fontsize=size)
    rad = math.radians(t.angle)
    along = pymupdf.Point(math.cos(rad), -math.sin(rad))  # page y points down
    up = pymupdf.Point(-math.sin(rad), -math.cos(rad))
    cap = size * _CAP_HEIGHT
    origin = anchor - along * (t.fx * width) - up * (t.fy * cap)
    if abs(t.angle) % 360 < 0.01:
        page.insert_text(origin, text, fontsize=size, fontname=fontname, oc=oc)
    else:
        page.insert_text(
            origin,
            text,
            fontsize=size,
            fontname=fontname,
            oc=oc,
            morph=(origin, pymupdf.Matrix(-t.angle)),
        )
