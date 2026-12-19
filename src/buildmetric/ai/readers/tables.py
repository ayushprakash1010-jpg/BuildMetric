"""Tables on a page without text to find them by (a scan, or a schedule drawn as lines): where
they are, and reading one twice.

A page with text finds its schedules by their headings. A page without is asked about once, with
our grid drawn on the sheet: which tables it shows, and the cells of their corners. The answer
names our cells, never a position, and the table is cut out along them. With no text to check a
number against, a table is then read twice, at two sizes: where the readings differ, a person
decides (``checks.readings_differ``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from buildmetric.ai.client import Question
from buildmetric.ai.gateway import Gateway
from buildmetric.ai.pictures import GRID_COLUMNS, GRID_ROWS, crop_picture, grid_cell, grid_picture
from buildmetric.ai.readers.common import SN, SYSTEM, Box, Project, S, arr, enum, obj, rows, text_of

#: What a table can be; the readers take the kinds they read.
KINDS = (
    "door_window_schedule",
    "footing_schedule",
    "column_schedule",
    "beam_schedule",
    "slab_schedule",
    "bar_bending_schedule",
    "other_table",
)
#: Tables read from one page in a run (each is two questions).
MAX_TABLES = 4
#: Share of a cell added around the cells named (a table's edge may lie just past a grid line).
_MARGIN = 0.35
_PROMPT = f"""The picture is one sheet of a drawing set, with a grid drawn on it by our software:
columns {GRID_COLUMNS[0]} to {GRID_COLUMNS[-1]}, rows 1 to {GRID_ROWS}, each cell named in its
top-left corner. List every table on the sheet (schedules, lists, legends): its kind, its heading
as printed (null if it has none), and the cells of its top-left and bottom-right corners with its
heading included (e.g. first 'E1', last 'G3'). If there is no table, give none."""
_SCHEMA = obj(tables=arr(obj(kind=enum(*KINDS), heading=SN, first=S, last=S)))
#: Said with the second reading, so that it is a question of its own.
AGAIN = "\nThis is a second reading of the same table: read every cell afresh."


@dataclass(frozen=True)
class Table:
    kind: str
    heading: str | None
    box: Box


def find(
    project: Project, entry: dict[str, Any], gateway: Gateway, kinds: set[str]
) -> tuple[list[Table], list[str]]:
    """The tables of these kinds on the page, and what could not be taken from the answer."""
    content = project.content(entry["id"])
    size = (content.width, content.height)
    with project.file(entry["id"]) as path:
        picture = grid_picture(path, entry.get("page", 0))
    answer = gateway.ask(Question("tables", (_PROMPT, picture), _SCHEMA, system=SYSTEM)).answer
    found: list[Table] = []
    unread: list[str] = []
    for raw in rows(answer, "tables"):
        kind = str(raw.get("kind"))
        if kind not in kinds:
            continue
        first, last = grid_cell(str(raw.get("first")), size), grid_cell(str(raw.get("last")), size)
        heading = text_of(raw.get("heading"))
        if first is None or last is None:
            what = kind.replace("_", " ")
            unread.append(f"A {what} ({heading or 'no heading'}): its place was not understood.")
            continue
        found.append(Table(kind, heading, _cut(first, last, size)))
    if len(found) > MAX_TABLES:
        rest = ", ".join(t.heading or t.kind.replace("_", " ") for t in found[MAX_TABLES:])
        unread.append(f"Not read (at most {MAX_TABLES} tables a page in a run): {rest}.")
        found = found[:MAX_TABLES]
    return found, unread


def _cut(first: Box, last: Box, size: tuple[float, float]) -> Box:
    x0, y0 = min(first[0], last[0]), min(first[1], last[1])
    x1, y1 = max(first[2], last[2]), max(first[3], last[3])
    dx = _MARGIN * size[0] / len(GRID_COLUMNS)
    dy = _MARGIN * size[1] / GRID_ROWS
    return (max(0.0, x0 - dx), max(0.0, y0 - dy), min(size[0], x1 + dx), min(size[1], y1 + dy))


def read(
    project: Project,
    entry: dict[str, Any],
    gateway: Gateway,
    question: tuple[str, str, dict[str, Any]],
    box: Box,
    *,
    twice: bool,
) -> tuple[Any, Any]:
    """The answer about the table in ``box`` (``question``: task, prompt, schema), and with
    ``twice`` a second, from a picture of another size (else None)."""
    task, prompt, schema = question
    page = entry.get("page", 0)
    with project.file(entry["id"]) as path:
        first = crop_picture(path, page, box)
        second = crop_picture(path, page, _grown(box, project, entry)) if twice else None
    answer = gateway.ask(Question(task, (prompt, first), schema, system=SYSTEM)).answer
    if second is None:
        return answer, None
    again = gateway.ask(Question(task, (prompt + AGAIN, second), schema, system=SYSTEM)).answer
    return answer, again


def _grown(box: Box, project: Project, entry: dict[str, Any]) -> Box:
    content = project.content(entry["id"])
    dx, dy = 0.06 * (box[2] - box[0]), 0.06 * (box[3] - box[1])
    return (
        max(0.0, box[0] - dx),
        max(0.0, box[1] - dy),
        min(content.width, box[2] + dx),
        min(content.height, box[3] + dy),
    )
