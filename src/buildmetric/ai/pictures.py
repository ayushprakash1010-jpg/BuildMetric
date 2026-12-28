"""Pictures of a drawing for the AI: a page, a part of it, and a plan with our marks on it.

A plan goes out twice: as drawn, and with the spaces and openings the reader found numbered, so
that the answer names our shapes and no position is ever taken from the model.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pymupdf

from buildmetric.ai.client import Picture
from buildmetric.drawing.pdf import open_page

Box = tuple[float, float, float, float]
#: Longest side of a picture, pixels; and most pixels a page point (72 dpi) becomes.
MAX_PX = 2400
MAX_ZOOM = 3.0
SHEET_PX = 1500
#: A tile shows at most this many marks and this much of the page (points a side): more of
#: either and the model starts to mix them up.
MAX_MARKS = 24
MAX_TILE_PT = 1000.0
#: Page points shown around the marks (tags and names stand beside what they name).
MARGIN_PT = 60.0
#: Page points shown around a text that is taken into the picture whole.
TEXT_PT = 6.0

_SPACE = (0.0, 0.5, 0.0)
_OPENING = (0.8, 0.0, 0.45)


@dataclass(frozen=True)
class Shape:
    """A space or an opening to ask about."""

    id: str
    box: Box
    space: bool


@dataclass(frozen=True)
class Tile:
    shapes: tuple[Shape, ...]
    #: Texts away from the shapes that belong in the picture whole (names with a line to one).
    texts: tuple[Box, ...] = ()

    @property
    def clip(self) -> Box:
        around = _grown(_around([s.box for s in self.shapes]), MARGIN_PT)
        return _around([around, *(_grown(t, TEXT_PT) for t in self.texts)])


def tiles(
    shapes: list[Shape],
    beside: Mapping[str, Sequence[Box]] | None = None,
    texts: Sequence[Box] = (),
) -> list[Tile]:
    """Every shape in exactly one tile; a tile too large or too full is cut across its longer
    side, at the middle shape. ``beside``: shape id -> texts written away from it that name it,
    which its picture then shows, however far they stand; ``texts``: other texts that are shown
    whole or not at all (a name cut in half is read wrongly)."""
    out = []
    for tile in _cut(shapes):
        named = [t for s in tile.shapes for t in (beside or {}).get(s.id, ())]
        tile = replace(tile, texts=tuple(dict.fromkeys(named)))
        x0, y0, x1, y1 = tile.clip
        half = [
            t
            for t in texts
            if t[0] < x1 and t[2] > x0 and t[1] < y1 and t[3] > y0
            and not (x0 <= t[0] and t[2] <= x1 and y0 <= t[1] and t[3] <= y1)
        ]  # fmt: skip
        out.append(replace(tile, texts=tuple(dict.fromkeys([*named, *half]))))
    return out


def _cut(shapes: list[Shape]) -> list[Tile]:
    if not shapes:
        return []
    x0, y0, x1, y1 = _around([s.box for s in shapes])
    if len(shapes) == 1 or (len(shapes) <= MAX_MARKS and max(x1 - x0, y1 - y0) <= MAX_TILE_PT):
        return [Tile(tuple(shapes))]
    axis = 0 if x1 - x0 >= y1 - y0 else 1
    ordered = sorted(shapes, key=lambda s: (s.box[axis] + s.box[axis + 2], s.id))
    half = len(ordered) // 2
    return _cut(ordered[:half]) + _cut(ordered[half:])


def letters(texts: list[str]) -> tuple[str, str]:
    """Letters for our space and opening labels that no tag on the drawing starts with."""
    first, second, *_ = free_letters(texts, 2)
    return first, second


def free_letters(texts: list[str], n: int) -> list[str]:
    """``n`` letters for our labels that no tag or mark on the drawing starts with."""
    used = {t[0] for t in texts if re.fullmatch(r"[A-Z]{1,2}\d{1,3}", t)}
    free = [c for c in "ZQYXJKUAVHGN" if c not in used]
    return free[:n]


#: The grid drawn on a sheet to find its tables: columns A.. and rows 1..
GRID_COLUMNS = "ABCDEFGH"
GRID_ROWS = 6
_GRID = (0.0, 0.35, 0.85)


def grid_cell(name: str, size: tuple[float, float]) -> Box | None:
    """The page box (points) of a cell of the grid, "C4"; None for a name not on the grid."""
    m = re.fullmatch(r"\s*([A-Za-z])\s*(\d{1,2})\s*", name or "")
    if m is None or m.group(1).upper() not in GRID_COLUMNS:
        return None
    col, row = GRID_COLUMNS.index(m.group(1).upper()), int(m.group(2)) - 1
    if not 0 <= row < GRID_ROWS:
        return None
    w, h = size[0] / len(GRID_COLUMNS), size[1] / GRID_ROWS
    return (col * w, row * h, (col + 1) * w, (row + 1) * h)


def grid_picture(path: str | Path, page: int) -> Picture:
    """The whole sheet with our grid on it, each cell named in its corner: the answer names
    cells, so no position is ever taken from the model."""
    doc, pg = open_page(path, page)
    try:
        zoom = min(SHEET_PX / max(pg.rect.width, pg.rect.height), MAX_ZOOM)
        clean = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        width, height = pg.rect.width, pg.rect.height
    finally:
        doc.close()
    marked = pymupdf.open()
    try:
        sheet = marked.new_page(width=width, height=height)
        sheet.insert_image(sheet.rect, pixmap=clean)
        size = max(7.0, min(width, height) / 60)
        for letter in GRID_COLUMNS:
            for row in range(GRID_ROWS):
                box = grid_cell(f"{letter}{row + 1}", (width, height))
                assert box is not None
                sheet.draw_rect(pymupdf.Rect(box), color=_GRID, width=0.8)
                label = f"{letter}{row + 1}"
                w = pymupdf.get_text_length(label, fontsize=size) + 3
                corner = pymupdf.Rect(box[0] + 1, box[1] + 1, box[0] + 1 + w, box[1] + size + 3)
                sheet.draw_rect(corner, color=_GRID, fill=(1, 1, 1), width=0.5)
                sheet.insert_text(
                    (box[0] + 2.5, box[1] + size + 0.5), label, fontsize=size, color=_GRID
                )
        out = sheet.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return Picture(out.tobytes("png"), what="whole sheet, our grid on it")
    finally:
        marked.close()


def page_picture(path: str | Path, page: int, *, max_px: int = SHEET_PX) -> Picture:
    doc, pg = open_page(path, page)
    try:
        zoom = min(max_px / max(pg.rect.width, pg.rect.height), MAX_ZOOM)
        pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return Picture(pix.tobytes("png"), what="whole sheet")
    finally:
        doc.close()


def crop_picture(path: str | Path, page: int, box: Box) -> Picture:
    doc, pg = open_page(path, page)
    try:
        return Picture(_pixmap(pg, box).tobytes("png"), what="part of a sheet")
    finally:
        doc.close()


def plan_pictures(
    path: str | Path, page: int, tile: Tile, names: dict[str, str]
) -> tuple[Picture, Picture]:
    """The tile as drawn, and the same picture with its shapes marked (``names``: shape id ->
    the label written on it)."""
    doc, pg = open_page(path, page)
    try:
        clip = pymupdf.Rect(tile.clip) & pg.rect
        clean = _pixmap(pg, tile.clip)
    finally:
        doc.close()
    marked = pymupdf.open()
    try:
        sheet = marked.new_page(width=clip.width, height=clip.height)
        sheet.insert_image(sheet.rect, pixmap=clean)
        for shape in tile.shapes:
            x0, y0, x1, y1 = shape.box
            box = pymupdf.Rect(x0 - clip.x0, y0 - clip.y0, x1 - clip.x0, y1 - clip.y0)
            _mark(sheet, box, names[shape.id], shape.space)
        zoom = clean.width / clip.width
        out = sheet.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return (
            Picture(clean.tobytes("png"), what="part of a plan"),
            Picture(out.tobytes("png"), what="the same part, our marks on it"),
        )
    finally:
        marked.close()


def _mark(sheet: pymupdf.Page, box: pymupdf.Rect, name: str, space: bool) -> None:
    size = 9.0 if space else 7.5
    width = pymupdf.get_text_length(name, fontsize=size) + 3
    if space:
        sheet.draw_rect(box, color=_SPACE, width=0.9, dashes="[4 3] 0")
        x, y = box.x0 + 2, box.y0 + 2
    else:
        grown = pymupdf.Rect(_grown((box.x0, box.y0, box.x1, box.y1), 1))
        sheet.draw_rect(grown, color=_OPENING, width=1.1)
        if box.width >= box.height:  # along a horizontal wall: the label above it
            x, y = (box.x0 + box.x1 - width) / 2, box.y0 - size - 4
        else:
            x, y = box.x1 + 2, (box.y0 + box.y1 - size) / 2
    colour = _SPACE if space else _OPENING
    sheet.draw_rect(
        pymupdf.Rect(x, y, x + width, y + size + 2), color=colour, fill=(1, 1, 1), width=0.5
    )
    sheet.insert_text((x + 1.5, y + size), name, fontsize=size, color=colour)


def _pixmap(page: pymupdf.Page, box: Box) -> pymupdf.Pixmap:
    clip = pymupdf.Rect(box) & page.rect
    if clip.is_empty:
        raise ValueError("nothing of the page is in this box")
    zoom = min(MAX_ZOOM, MAX_PX / max(clip.width, clip.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)


def _around(boxes: list[Box]) -> Box:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _grown(box: Box, by: float) -> Box:
    return (box[0] - by, box[1] - by, box[2] + by, box[3] + by)
