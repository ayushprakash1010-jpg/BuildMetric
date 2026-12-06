"""Door/window tags and room labels on a plan."""

from __future__ import annotations

from buildmetric.drawing.models import Box, RoomLabel, TagHit
from buildmetric.drawing.patterns import NUMBER_RE, is_tag, kind_for_tag, parse_size, tag_prefix
from buildmetric.drawing.pdf import Span

#: Size labels below this (mm) are details (e.g. a 150x150 shaft), not rooms.
_MIN_ROOM_SIDE_MM = 600


def find_tags(spans: list[Span], schedule_tags: set[str], exclude: list[Box]) -> list[TagHit]:
    """Every tag written on the plan, one hit per opening.

    Tags in the schedule are always counted. A tag that is not in the schedule (e.g. G5) is
    counted when it is on a tag layer (one holding scheduled tags, or named like "TAG"), or
    looks like a door/window/ventilator tag, or has a scheduled tag's prefix; it then shows up
    as a missing schedule row rather than being dropped. Grid labels (X1, Y12) on other layers
    are ignored.
    """
    candidates = [s for s in spans if is_tag(s.text) and not _inside(s, exclude)]
    tag_layers = {s.layer for s in candidates if s.text in schedule_tags and s.layer}
    tag_layers |= {s.layer for s in candidates if "TAG" in s.layer.upper()}
    prefixes = {tag_prefix(t) for t in schedule_tags}
    hits = []
    for span in candidates:
        known = span.text in schedule_tags
        if (
            known
            or span.layer in tag_layers
            or tag_prefix(span.text) in prefixes
            or kind_for_tag(span.text) is not None
        ):
            hits.append(TagHit(tag=span.text, layer=span.layer, bbox=span.bbox, in_schedule=known))
    return hits


def find_room_labels(spans: list[Span], exclude: list[Box]) -> list[RoomLabel]:
    """Size labels such as "3600X3000", each with the room name written just above it."""
    labels = []
    for span in spans:
        size = parse_size(span.text)
        if size is None or not span.horizontal or _inside(span, exclude):
            continue
        if "DIM" in span.layer.upper() or min(size) < _MIN_ROOM_SIDE_MM:
            continue
        name_spans = _name_above(span, spans)
        labels.append(
            RoomLabel(
                text=span.text,
                name=" ".join(s.text for s in name_spans) if name_spans else None,
                length_mm=max(size),
                breadth_mm=min(size),
                bbox=span.bbox,
                name_bbox=_union([s.bbox for s in name_spans]) if name_spans else None,
            )
        )
    return labels


def _name_above(label: Span, spans: list[Span]) -> list[Span]:
    """The nearest text line above the label (plus up to two lines above that, for names
    written on several lines such as STAFF / ROOM)."""
    first = _line_above(label, spans, max_gap=2.5 * max(label.height, 1.0))
    if first is None:
        return []
    lines = [first]
    while len(lines) < 3:
        nxt = _line_above(lines[0], spans, max_gap=1.0 * max(lines[0].height, 1.0))
        if nxt is None:
            break
        lines.insert(0, nxt)
    return lines


def _line_above(below: Span, spans: list[Span], *, max_gap: float) -> Span | None:
    reach = max(below.width, 6 * max(below.height, 1.0)) / 2
    candidates = [
        s
        for s in spans
        if s is not below
        and s.horizontal
        and -0.3 * below.height <= below.y0 - s.y1 <= max_gap
        and abs(s.cx - below.cx) <= reach
        and _is_name(s.text)
    ]
    return min(candidates, key=lambda s: (below.y0 - s.y1) + abs(s.cx - below.cx) / 4, default=None)


def _is_name(text: str) -> bool:
    return (
        any(ch.isalpha() for ch in text)
        and not is_tag(text)
        and parse_size(text) is None
        and not NUMBER_RE.fullmatch(text)
    )


def _inside(span: Span, boxes: list[Box]) -> bool:
    return any(x0 <= span.cx <= x1 and y0 <= span.cy <= y1 for x0, y0, x1, y1 in boxes)


def _union(boxes: list[Box]) -> Box:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )
