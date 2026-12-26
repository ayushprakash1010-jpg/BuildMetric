"""Door/window tags and room labels on a plan."""

from __future__ import annotations

from buildmetric.drawing.models import Box, RoomLabel, TagHit
from buildmetric.drawing.patterns import (
    NUMBER_RE,
    as_scheduled,
    is_opening_prefix,
    is_tag,
    kind_for_tag,
    parse_size,
    tag_prefix,
    written_tag,
)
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

    A tag with a hyphen (D-1) is counted alike, but not for its layer alone, unless that is
    named like "TAG": A-1, S-1, WD-01 and M-20 are grid, sheet and grade labels. A tag the plan
    writes with a hyphen the schedule does not have, or without the one it has, is the
    schedule's when only one of its tags can be meant.
    """
    candidates = [
        (s, tag) for s in spans if (tag := written_tag(s.text)) and not _inside(s, exclude)
    ]
    named = {s.layer for s, _ in candidates if "TAG" in s.layer.upper()}
    holding = {s.layer for s, tag in candidates if tag in schedule_tags and s.layer}
    prefixes = {tag_prefix(t) for t in schedule_tags}
    hits = []
    for span, printed in candidates:
        tag = as_scheduled(printed, schedule_tags)
        known = tag in schedule_tags
        by_name = (
            is_opening_prefix(tag)
            if "-" in tag
            else span.layer in holding or kind_for_tag(tag) is not None
        )
        if known or span.layer in named or tag_prefix(tag) in prefixes or by_name:
            hits.append(
                TagHit(
                    tag=tag,
                    layer=span.layer,
                    bbox=span.bbox,
                    in_schedule=known,
                    written=printed if printed != tag else None,
                )
            )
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
    hyphenated = written_tag(text)  # D-2 is a door; LAB-2 is a room
    return (
        any(ch.isalpha() for ch in text)
        and not is_tag(text)
        and not (hyphenated and is_opening_prefix(hyphenated))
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
