"""Title-block fields: drawing number, title, revision, and the floor the title names."""

from __future__ import annotations

import re

from pydantic import BaseModel

from buildmetric.drawing.pdf import Span

_FIELDS: list[tuple[str, re.Pattern[str]]] = [
    ("drawing_no", re.compile(r"\b(?:DRG|DWG|DRAWING)\.?\s*NO\.?\s*:?", re.I)),
    ("revision", re.compile(r"\bREV(?:ISION)?\.?(?:\s*NO\.?)?\s*:?", re.I)),
    ("title", re.compile(r"\b(?:DRAWING|SHEET)?\s*TITLE\s*:?", re.I)),
]
_TITLE = re.compile(
    r"(?:(GROUND|FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|BASEMENT|STILT|TERRACE|TYPICAL)\s+)?"
    r"FLOOR\s+PLAN|SITE\s+PLAN|ROOF\s+PLAN|ELEVATION|SECTION",
    re.I,
)
_LEVELS = {
    "GROUND": "GF",
    "FIRST": "FF",
    "SECOND": "SF",
    "THIRD": "TF",
    "FOURTH": "4F",
    "FIFTH": "5F",
    "SIXTH": "6F",
    "BASEMENT": "BF",
    "STILT": "STL",
    "TERRACE": "TER",
}
#: The levels a title can name, from the lowest.
FLOORS = ("BF", "STL", "GF", "FF", "SF", "TF", "4F", "5F", "6F", "TER")


class TitleBlock(BaseModel):
    drawing_no: str | None = None
    title: str | None = None
    revision: str | None = None
    #: Level id suggested by the title ("GROUND FLOOR PLAN" -> GF); a human confirms it.
    level: str | None = None


def read_title_block(
    spans: list[Span], region: tuple[float, float, float, float] | None = None
) -> TitleBlock:
    """The title-block fields of the sheet. With a ``region`` (one plan cropped out of a sheet
    of several), a plan title written in it or just below it ("FIRST FLOOR PLAN") is the
    title, and names the level."""
    block = _read(spans)
    if region is not None:
        x0, y0, x1, y1 = region
        below = 0.15 * (y1 - y0)  # a plan's title is written under it
        titles = [
            s
            for s in spans
            if _TITLE.search(s.text) and x0 <= s.cx <= x1 and y0 <= s.cy <= y1 + below
        ]
        if titles:
            block.title = max(titles, key=lambda s: s.size).text[:80]
            block.level = _level(block.title)
    return block


def _level(title: str) -> str | None:
    m = _TITLE.search(title)
    return _LEVELS.get(m.group(1).upper()) if m and m.group(1) else None


def _read(spans: list[Span]) -> TitleBlock:
    block = TitleBlock()
    for key, pattern in _FIELDS:
        for span in spans:
            m = pattern.match(span.text.strip())
            if not m:
                continue
            value = span.text.strip()[m.end() :].strip(" :-")
            if not value:
                value = _value_beside(span, spans) or ""
            if value and getattr(block, key) is None:
                setattr(block, key, value[:80])
                break
    if block.title is None or not _TITLE.search(block.title):
        titles = [s for s in spans if _TITLE.search(s.text)]
        if titles:
            block.title = max(titles, key=lambda s: s.size).text[:80]
    if block.title:
        block.level = _level(block.title)
    return block


def _value_beside(label: Span, spans: list[Span]) -> str | None:
    """The text right of the label on its line, else the text just below it."""
    h = max(label.height, 1.0)
    right = [
        s
        for s in spans
        if s is not label and abs(s.cy - label.cy) <= 0.6 * h and 0 <= s.x0 - label.x1 <= 15 * h
    ]
    if right:
        return min(right, key=lambda s: s.x0).text
    below = [
        s
        for s in spans
        if s is not label
        and 0 <= s.y0 - label.y1 <= 3 * h
        and s.x0 < label.x1 + 5 * h
        and s.x1 > label.x0 - 5 * h
    ]
    return min(below, key=lambda s: s.y0).text if below else None
