"""DXF input: model space is redrawn as a layered vector PDF at a known scale.

The PDF then goes through the same reader, viewer and measuring tools as a CAD-exported PDF.
Each DXF layer becomes a PDF layer (optional content group) of the same name. Blocks and
dimensions are exploded; entities on layer 0 inside a block take the block reference's layer, as
CAD does. Arcs and curves are drawn as short straight pieces. Text keeps its insertion point,
height and angle; the PDF font differs from the CAD font, so text widths are approximate.

When the DXF states its units ($INSUNITS) the scale is exact. Without units the drawing is
drawn as if in millimetres and the scale must come from the dimension text, as for a PDF.

Only model space is drawn, so only it is measured. The paper space layouts give their text alone
(TEXT, MTEXT, block attributes), read for the title block; their lines and viewports are never
drawn. External references that are not bound hold nothing in the file: they are named in the
notes, to be bound in CAD and the DXF exported again.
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

from buildmetric.drawing.patterns import parse_size, plain_text, written_tag
from buildmetric.drawing.pdf import Span
from buildmetric.drawing.titleblock import TitleBlock, read_title_block

PT_TO_PAPER_MM = 25.4 / 72
#: Scales tried in turn until the drawing fits on an A0 sheet: 1:100 as plotted plans usually
#: are, then smaller scales for large sites.
_RATIOS = (100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 50000)
_SMALL_RATIOS = (50, 25, 20, 10, 5, 2, 1)
_MAX_PAGE_PT = 3370.0  # A0 long side
MARGIN_PT = 36.0
_CAP_HEIGHT = 0.718  # Helvetica cap height / font size
_LINE_SPACING = 5 / 3  # MTEXT default line pitch / text height
_MAX_DEPTH = 12
_AT_ONCE = 1000  # lines or texts written before what they wrote is set aside (speed only)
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
#: Drawn from the lines and texts ezdxf makes of them: a table's from the block its cells are
#: drawn in, which the file may lack.
_COMPOUND_TYPES = {"MULTILEADER", "MLINE", "ACAD_TABLE"}
#: Never part of a plan's content (construction lines, masks, views).
_NO_CONTENT = {"WIPEOUT", "XLINE", "RAY", "VIEWPORT", "LIGHT", "SUN"}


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
    #: Names of external references (xrefs) inserted but not bound: what they show is not in
    #: the DXF, so it is not drawn.
    xrefs: list[str] = Field(default_factory=list)
    #: The title block read from the text of the paper space layouts (never their lines), for
    #: the fields the model space does not give.
    title_block: TitleBlock | None = None
    #: The layout the title block was read from.
    title_layout: str | None = None
    notes: list[str] = Field(default_factory=list)


Vec = tuple[float, float]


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
    #: The lines of one text of a block inserted upside down, drawn upright: the same object on
    #: each (see ``_restack``).
    turned: object | None = None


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
    xrefs: set[str] = set()
    lines: list[_Line] = []
    texts: list[_Text] = []
    for item in _walk(doc.modelspace(), None, 0, skipped, xrefs):
        if item.layer.upper() == "DEFPOINTS":  # never plotted by CAD
            continue
        if item.layer in hidden:
            skipped["(on hidden layers)"] += 1
        elif isinstance(item, _Line):
            lines.append(item)
        else:
            texts.append(item)
    _restack(texts)
    title, title_layout, paper = _paper_title(doc, hidden, xrefs)
    if xrefs:
        n = len(xrefs)
        notes.append(
            f"{n} external reference{'s' if n != 1 else ''} not bound: bind them in CAD and "
            f"export again ({', '.join(sorted(xrefs))}). What they show is not in this DXF, so "
            "it was not drawn or read."
        )
    if not lines and not texts:
        raise DxfError(
            "The DXF model space has nothing that can be drawn."
            + (f" {notes[-1]}" if xrefs else "")
        )
    if paper:
        notes.append(
            "Model space was drawn and read. Of the paper space layouts only their text was "
            "read, to fill the title block"
            + (f" (from layout {title_layout})" if title_layout else "; it gave no field")
            + "; their lines, viewports and anything else drawn there are not measured."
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
    width = (x1 - x0) * pt_per_unit + 2 * MARGIN_PT
    height = (y1 - y0) * pt_per_unit + 2 * MARGIN_PT

    def to_page(x: float, y: float) -> pymupdf.Point:  # DXF y points up; PDF y points down
        return pymupdf.Point(MARGIN_PT + (x - x0) * pt_per_unit, MARGIN_PT + (y1 - y) * pt_per_unit)

    pdf = pymupdf.open()
    page = pdf.new_page(width=max(width, 72.0), height=max(height, 72.0))
    layer_names = sorted({ln.layer for ln in lines} | {t.layer for t in texts})
    ocg = {name: pdf.add_ocg(name or "0") for name in layer_names}

    by_layer: dict[str, list[_Line]] = {name: [] for name in layer_names}
    for ln in lines:
        by_layer[ln.layer].append(ln)
    shape = page.new_shape()
    for name in layer_names:
        # Each line is added to the shape's text of drawing commands: that is emptied every so
        # often and joined once, or the time goes up with the square of the lines. The page is
        # the same to the byte. The texts below likewise, and written to the page together: it is
        # read through at each writing.
        drawn: list[str] = []
        n = 0
        for ln in by_layer[name]:
            for a, b in zip(ln.points, ln.points[1:], strict=False):
                pa, pb = to_page(*a), to_page(*b)
                if abs(pa - pb) > 1e-3:
                    shape.draw_line(pa, pb)
                    n += 1
                    if n % _AT_ONCE == 0:
                        drawn.append(shape.draw_cont)
                        shape.draw_cont = ""
        if n:
            shape.draw_cont = "".join([*drawn, shape.draw_cont])
            shape.finish(color=(0, 0, 0), width=0.25, closePath=False, oc=ocg[name])
    shape.commit()

    uni_registered = [False]
    words = page.new_shape()
    written: list[str] = []
    for n, t in enumerate(texts, start=1):
        size_pt = t.height * pt_per_unit / _CAP_HEIGHT
        if size_pt < 0.3:
            skipped["(text too small to print)"] += 1
            continue
        _insert_text(words, t, to_page(t.x, t.y), size_pt, ocg[t.layer], uni_registered)
        if n % _AT_ONCE == 0:
            written.append(words.text_cont)
            words.text_cont = ""
    words.text_cont = "".join([*written, words.text_cont])
    words.commit()

    info = DxfConversion(
        ratio=float(ratio),
        exact=unit_mm is not None,
        units=_UNIT_NAMES.get(code, "not stated"),
        layers=layer_names,
        lines=sum(len(ln.points) - 1 for ln in lines),
        texts=len(texts),
        skipped=dict(sorted(skipped.items())),
        hidden_layers=hidden,
        xrefs=sorted(xrefs),
        title_block=title,
        title_layout=title_layout,
        notes=notes,
    )
    if skipped:
        info.notes.append(
            "Not drawn: " + ", ".join(f"{n} {kind}" for kind, n in sorted(skipped.items())) + "."
        )
    return pdf.tobytes(garbage=1, deflate=True), info


def _walk(
    entities: Iterable, inherited: str | None, depth: int, skipped: Counter, xrefs: set[str]
) -> Iterator:
    """The lines and texts of the entities, blocks exploded. An insert of an external reference
    that is not bound holds nothing in this file: its name goes to ``xrefs``, never dropped
    without a word."""
    from ezdxf.protocols import virtual_entities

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
                if _is_xref(e):
                    xrefs.add(e.dxf.name)
                    continue
                for ref in e.multi_insert() if e.mcount > 1 else [e]:
                    yield from _walk(ref.virtual_entities(), layer, depth + 1, skipped, xrefs)
                    for attrib in ref.attribs:
                        if not attrib.is_invisible:
                            yield from _walk([attrib], layer, depth + 1, skipped, xrefs)
            elif kind in _EXPLODE_TYPES:
                yield from _walk(e.virtual_entities(), layer, depth + 1, skipped, xrefs)
            elif kind in _COMPOUND_TYPES:
                parts = [] if _turned_table(e) else list(virtual_entities(e))
                if not parts:
                    skipped[kind] += 1
                yield from _walk(parts, layer, depth + 1, skipped, xrefs)
            elif kind in _TEXT_TYPES:
                text = _text(e, layer, in_block=depth > 0)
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


def _turned_table(e) -> bool:
    """A table set at an angle: its block is drawn square, so its cells would land wrong."""
    along = e.dxf.get("horizontal_direction") if e.dxftype() == "ACAD_TABLE" else None
    return along is not None and not (along[0] > 0 and abs(along[1]) < 1e-6 * along[0])


def not_drawn(skipped: dict[str, int]) -> dict[str, int]:
    """Of the entities not drawn (``DxfConversion.skipped``), those that may hold something of
    the plan: not construction lines or masks, nor what is on hidden layers."""
    return {k: n for k, n in skipped.items() if k not in _NO_CONTENT and not k.startswith("(")}


def _is_xref(insert) -> bool:
    """An insert of an external reference (attached or overlaid) not bound into the file."""
    try:
        block = insert.block()
    except Exception:
        return False
    if block is None:
        return False
    head = block.block
    return bool(head is not None and (head.is_xref or head.is_xref_overlay))


def _paper_title(
    doc, hidden: list[str], xrefs: set[str]
) -> tuple[TitleBlock | None, str | None, bool]:
    """The title block read from the paper space layouts' text alone (TEXT, MTEXT and the
    attributes of inserted blocks): their lines are never drawn or measured. The first layout,
    in tab order, whose text gives a field is read. Returns the title block, that layout's name,
    and whether any layout holds anything."""
    layouts = sorted(
        (layout for layout in doc.layouts if not layout.is_modelspace),
        key=lambda layout: layout.dxf_layout.dxf.get("taborder", 0),
    )
    found = False
    for layout in layouts:
        if not len(layout):
            continue
        found = True
        spans = [
            _span(item)
            for item in _walk(layout, None, 0, Counter(), xrefs)
            if isinstance(item, _Text)
            and item.layer.upper() != "DEFPOINTS"
            and item.layer not in hidden
        ]
        if not spans:
            continue
        block = read_title_block(spans)
        if block.drawing_no or block.title or block.revision:
            return block, layout.name, True
    return None, None, found


def _span(t: _Text) -> Span:
    """A paper-space text as a span in page-like coordinates (y points down), so the title-block
    reader finds a field's value beside or below its label. The width is approximate."""
    width = len(t.text) * 0.6 * t.height
    x0 = t.x - t.fx * width
    top = -t.y - t.height * (1 - t.fy)
    return Span(
        text=t.text,
        x0=x0,
        y0=top,
        x1=x0 + width,
        y1=top + t.height,
        layer=t.layer,
        size=t.height,
        horizontal=abs(t.angle) % 360 < 0.01,
    )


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
    max_span_pt = _MAX_PAGE_PT - 2 * MARGIN_PT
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
    """First available system TrueType font with wide Unicode coverage, or None. Liberation Sans
    comes last: it has no Vietnamese letters and no rupee sign, which FreeSans has."""
    for path in (
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/tahoma.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "/usr/share/fonts/opentype/noto/NotoSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ):
        if os.path.isfile(path):
            return path, pymupdf.Font(fontfile=path)
    return None


def _directions(e) -> tuple[Vec, Vec]:
    """Which way a text runs, and which way its letters stand up, in the drawing (unit vectors):
    left-handed for a mirrored one (a block inserted with a negative scale, or a text drawn
    backwards or upside down)."""
    from ezdxf.math import Vec3

    if e.dxftype() == "MTEXT":
        along = Vec3(e.dxf.get("text_direction") or Vec3.from_deg_angle(e.dxf.get("rotation", 0.0)))
        up = Vec3(e.dxf.get("extrusion", (0, 0, 1))).cross(along)
    else:
        along = Vec3.from_deg_angle(e.dxf.get("rotation", 0.0))
        up = along.orthogonal()
        flags = e.dxf.get("text_generation_flag", 0)
        along, up = (-along if flags & 2 else along), (-up if flags & 4 else up)
        ocs = e.ocs()
        along, up = ocs.to_wcs(along), ocs.to_wcs(up)
    along, up = along.normalize(), up.normalize()
    return (along.x, along.y), (up.x, up.y)


def _readable(along: Vec, up: Vec, in_block: bool) -> tuple[bool, bool]:
    """Whether a text is drawn turned about, end for end and top to bottom, so that it can be
    read on the page: a mirrored one always; one upside down in an inserted block (a flat turned
    half round) too. Its place stays the same."""
    eps = 1e-6
    if along[0] * up[1] - along[1] * up[0] < 0:  # mirrored: turning one way about undoes it
        rightwards = along[0] > eps or (abs(along[0]) <= eps and along[1] > 0)
        return not rightwards, rightwards
    upside_down = in_block and up[1] < -math.cos(math.radians(45)) - eps
    return upside_down, upside_down


def _text(e, layer: str, in_block: bool = False) -> list[_Text] | None:
    kind = e.dxftype()
    along, up = _directions(e)
    end_for_end, top_to_bottom = _readable(along, up, in_block)
    if end_for_end:
        along = (-along[0], -along[1])
    angle = math.degrees(math.atan2(along[1], along[0])) if end_for_end or top_to_bottom else None
    turned = object() if top_to_bottom and up[1] < 0 else None
    if kind == "MTEXT":
        height = e.dxf.get("char_height", 2.5)
        lines = [decoded for ln in e.plain_text(split=True) if (decoded := _decode_dxf_text(ln))]
        if not lines:
            return None
        attach = e.dxf.get("attachment_point", 1)
        col, row = (attach - 1) % 3, (attach - 1) // 3  # 0 left/top .. 2 right/bottom
        col, row = (2 - col if end_for_end else col), (2 - row if top_to_bottom else row)
        angle = e.get_rotation() if angle is None else angle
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
                    turned,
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
    fx, fy = (1 - fx if end_for_end else fx), (1 - fy if top_to_bottom else fy)
    point = e.ocs().to_wcs(point)
    angle = e.dxf.get("rotation", 0.0) if angle is None else angle
    return [_Text(layer, text, point.x, point.y, height, angle, fx, fy, turned)]


def _restack(texts: list[_Text]) -> None:
    """The texts of a block inserted upside down stand in the wrong order when each is drawn
    upright: a room's name under its size. A size label with the texts just above and below it is
    put in the order of the block again, in the same place on the drawing."""
    lines: dict[int, list[_Text]] = {}
    for t in texts:
        if t.turned is not None and written_tag(plain_text(t.text)) is None:
            lines.setdefault(id(t.turned), []).append(t)
    units = sorted((_box_of(unit), i, unit) for i, unit in enumerate(lines.values()))
    stack_of = list(range(len(units)))

    def root(i: int) -> int:
        while stack_of[i] != i:
            i = stack_of[i]
        return i

    # From the lowest up: a text joins the stack of one its own width overlaps, within the
    # distance at which a name is read as a label's (``labels._name_above``).
    for i, ((bottom, left, _, right, height), _, _) in enumerate(units):
        for j in range(i - 1, -1, -1):
            low, x0, top, x1, h = units[j][0]
            if bottom - low > 40 * max(h, height):
                break
            if bottom - top <= 2.5 * max(h, height) and min(x1, right) > max(x0, left):
                stack_of[root(i)] = root(j)
    stacks: dict[int, list[tuple[tuple[float, ...], list[_Text]]]] = {}
    for i, (box, _, unit) in enumerate(units):
        stacks.setdefault(root(i), []).append((box, unit))
    for stack in stacks.values():
        if len(stack) < 2 or not any(parse_size(t.text) for _, unit in stack for t in unit):
            continue
        ends = min(box[0] for box, _ in stack) + max(box[2] for box, _ in stack)
        for box, unit in stack:
            for t in unit:
                t.y += ends - box[0] - box[2]


def _box_of(unit: list[_Text]) -> tuple[float, float, float, float, float]:
    """Bottom, left, top, right (the width is approximate) and letter height of a text's lines."""
    height = max(t.height for t in unit)
    widths = [0.6 * t.height * len(t.text) for t in unit]
    return (
        min(t.y - t.fy * t.height for t in unit),
        min(t.x - t.fx * w for t, w in zip(unit, widths, strict=True)),
        max(t.y + (1 - t.fy) * t.height for t in unit),
        max(t.x + (1 - t.fx) * w for t, w in zip(unit, widths, strict=True)),
        height,
    )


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
    shape: pymupdf.Shape,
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
                shape.page.insert_font(fontname="uni", fontfile=fontfile)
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
        shape.insert_text(origin, text, fontsize=size, fontname=fontname, oc=oc)
    else:
        shape.insert_text(
            origin,
            text,
            fontsize=size,
            fontname=fontname,
            oc=oc,
            # morph turns in the PDF's own sense (y up): +angle is counter-clockwise on the page,
            # as the DXF's angle is.
            morph=(origin, pymupdf.Matrix(t.angle)),
        )
