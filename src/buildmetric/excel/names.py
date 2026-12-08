"""Sheet names: how formulas refer to a sheet, and the names of each block's sheets.

A single project's sheets keep their plain names ("Measurement", "BBS"), which formulas use
bare (``Measurement!$H$12``). An estimate's block sheets begin with the block's id ("A
Measurement"); a formula quotes such a name (``'A Measurement'!$H$12``), doubling any quote in
it. Excel allows 31 characters in a sheet name, so a block's prefix is cut to 16 (the longest
suffix, " Steel Abstract", takes 15), and prefixes that would clash are told apart by "~2",
"~3"... in the order of the blocks (Excel ignores case when it compares sheet names).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, fields

from xlsxwriter.utility import quote_sheetname

MAX_SHEET_NAME = 31


@dataclass(frozen=True)
class SheetNames:
    """The sheets of one building: a project's, or one block's of an estimate."""

    measurement: str = "Measurement"
    abstract: str = "Abstract"
    bbs: str = "BBS"
    steel: str = "Steel Abstract"
    schedules: str = "Schedules"

    @classmethod
    def for_prefix(cls, prefix: str) -> SheetNames:
        return cls(**{f.name: f"{prefix} {f.default}" for f in fields(cls)})

    @property
    def measurement_ref(self) -> str:
        return sheet_ref(self.measurement)

    @property
    def bbs_ref(self) -> str:
        return sheet_ref(self.bbs)


#: What follows a block's prefix in the names of its sheets.
BLOCK_SUFFIXES = tuple(f" {f.default}" for f in fields(SheetNames))
MAX_PREFIX = MAX_SHEET_NAME - max(len(s) for s in BLOCK_SUFFIXES)


def sheet_ref(name: str) -> str:
    """The sheet as a formula names it: bare where Excel allows (``Measurement``), otherwise in
    single quotes with any quote in it doubled (``'A Measurement'``, ``'O''Hara BBS'``)."""
    if name.startswith("'"):  # quote_sheetname takes such a name as quoted already
        return "'" + name.replace("'", "''") + "'"
    return quote_sheetname(name)


def block_prefixes(ids: Iterable[str], reserved: Iterable[str] = ()) -> dict[str, str]:
    """Block id -> the prefix of its sheets' names: the id, cut to ``MAX_PREFIX`` characters,
    and "~n" where its sheets would take a name already taken (``reserved``, or an earlier
    block's sheet, ignoring case). Every block keeps the names of all its possible sheets, so
    the prefixes do not change when a block gains a bar bending schedule."""
    taken = {name.casefold() for name in reserved}
    prefixes: dict[str, str] = {}
    for block_id in ids:
        base = block_id[:MAX_PREFIX].rstrip()
        prefix, n = base, 1
        while any(f"{prefix}{suffix}".casefold() in taken for suffix in BLOCK_SUFFIXES):
            n += 1
            tag = f"~{n}"
            prefix = base[: MAX_PREFIX - len(tag)].rstrip() + tag
        taken |= {f"{prefix}{suffix}".casefold() for suffix in BLOCK_SUFFIXES}
        prefixes[block_id] = prefix
    return prefixes
