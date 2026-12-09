"""Recalculating our workbook formulas the way Excel does, from the cells' cached values."""

import math
import re
from decimal import ROUND_UP
from decimal import Decimal as D

from openpyxl.utils import column_index_from_string

from buildmetric.units import round_half_up

# 1-based columns of the Measurement sheet.
C_NOS, C_L, C_B, C_H, C_QTY, C_REF = 4, 5, 6, 7, 8, 10

_SUMIFS = re.compile(r"\bSUMIFS\(([^()]*)\)")
#: A sheet as a formula names it: bare (Measurement) or in single quotes with any quote in it
#: doubled ('A Measurement', 'O''Hara BBS'). Groups: the quoted name, the bare name.
_SHEET = r"(?:'((?:[^']|'')+)'|(?<![\w.'])([A-Za-z_][\w.]*))"
_COLUMN = re.compile(rf"(?:{_SHEET}!)?\$?([A-Z]{{1,3}}):\$?\3")
_SHEET_REF = re.compile(rf"{_SHEET}!\$?([A-Z]{{1,3}})\$?(\d+)\b")


def sheet_of(match: re.Match) -> str | None:
    """The sheet a _COLUMN or _SHEET_REF match names (quotes undone), None for none."""
    quoted, bare = match.group(1), match.group(2)
    return quoted.replace("''", "'") if quoted is not None else bare


_RANGE = re.compile(r"\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)")
_CELL = re.compile(r"(?<![A-Za-z_.])\$?([A-Z]{1,3})\$?(\d+)\b")


def excel_eval(formula: str, ws, row: int | None = None, wb=None) -> float:
    """Evaluate one of our formulas the way Excel does (doubles), from the cached cells of
    ``ws`` (and of the other sheets of ``wb`` it refers to). Blank cells count as 0; text cells
    are left out of SUM and PRODUCT, as Excel leaves them."""

    def number(sheet, col: str, r: str) -> float:
        cell = sheet[f"{col}{r}"].value
        return 0.0 if cell is None else float(cell)

    def cells(sheet, c1: str, r1: str, c2: str, r2: str) -> list[float]:
        found = []
        for r in range(int(r1), int(r2) + 1):
            for c in range(column_index_from_string(c1), column_index_from_string(c2) + 1):
                value = sheet.cell(r, c).value
                if isinstance(value, int | float) and not isinstance(value, bool):
                    found.append(float(value))
        return found

    expr = formula.lstrip("=")
    expr = _SUMIFS.sub(lambda m: repr(_sumifs(m.group(1), ws, wb)), expr)
    expr = _SHEET_REF.sub(lambda m: repr(number(wb[sheet_of(m)], m.group(3), m.group(4))), expr)

    def aggregate(m: re.Match) -> str:
        name, args = m.group(1), m.group(2)
        values: list[float] = []
        for part in args.split(","):
            found = _RANGE.fullmatch(part.strip())
            if found:
                values += cells(ws, *found.groups())
            else:
                values.append(eval(_plain(part, ws, number)))  # a single cell
        result = math.prod(values) if name == "PRODUCT" else math.fsum(values)
        return repr(float(result))

    expr = re.sub(r"\b(SUM|PRODUCT)\(([^()]*)\)", aggregate, expr)
    expr = _plain(expr, ws, number)
    return eval(  # our own formulas, from our workbook
        expr,
        {
            "math": math,
            "_round": _excel_round,
            "_roundup": _excel_roundup,
            "_mround": _excel_mround,
            "_max": lambda *args: max(args),
            "_if": lambda cond, a, b: a if cond else b,
        },
    )


def _sumifs(args: str, ws, wb) -> float:
    """SUMIFS over whole columns (``Sheet!$H:$H``): the numbers of the first column in the
    rows where every criterion column equals its criterion (a cell, "text" or a number; text
    compared as Excel does, ignoring case)."""
    parts = [a.strip() for a in re.findall(r'"[^"]*"|[^,]+', args)]

    def column(text: str):
        found = _COLUMN.fullmatch(text)
        assert found, text
        name = sheet_of(found)
        sheet = wb[name] if name else ws
        return sheet, column_index_from_string(found.group(3))

    def criterion(text: str):
        if text.startswith('"'):
            return text.strip('"')
        if re.fullmatch(r"\$?[A-Z]{1,3}\$?\d+", text):
            return ws[text.replace("$", "")].value
        return float(text)

    def equal(value, wanted) -> bool:
        if isinstance(wanted, str):
            return isinstance(value, str) and value.casefold() == wanted.casefold()
        number = isinstance(value, int | float) and not isinstance(value, bool)
        return number and float(value) == float(wanted)

    target, col = column(parts[0])
    tests = [(column(c), criterion(v)) for c, v in zip(parts[1::2], parts[2::2], strict=True)]
    total = []
    for r in range(1, target.max_row + 1):
        if all(equal(sheet.cell(r, c).value, wanted) for (sheet, c), wanted in tests):
            value = target.cell(r, col).value
            if isinstance(value, int | float) and not isinstance(value, bool):
                total.append(float(value))
    return math.fsum(total)


def _plain(expr: str, ws, number) -> str:
    """Functions as Python, cell references as their values, Excel's '=' as '=='."""
    expr = re.sub(r"\bMROUND\(", "_mround(", expr)
    expr = re.sub(r"\bROUNDUP\(", "_roundup(", expr)
    expr = re.sub(r"\bROUND\(", "_round(", expr)
    expr = re.sub(r"\bMAX\(", "_max(", expr)
    expr = re.sub(r"\bIF\(", "_if(", expr)
    expr = expr.replace("PI()", repr(math.pi)).replace("SQRT(", "math.sqrt(").replace("^", "**")
    expr = _CELL.sub(lambda m: repr(number(ws, m.group(1), m.group(2))), expr)
    return re.sub(r"(?<![<>=!])=(?!=)", "==", expr)


def _excel_round(value: float, places: int) -> float:
    # Excel rounds the value as it shows it, to 15 significant digits.
    return float(round_half_up(D(f"{value:.15g}"), int(places)))


def _excel_roundup(value: float, places: int) -> float:
    """ROUNDUP: away from zero, of the value to 15 significant digits."""
    return float(D(f"{value:.15g}").quantize(D(1).scaleb(-int(places)), rounding=ROUND_UP))


def _excel_mround(value: float, multiple: float) -> float:
    """MROUND: the nearest multiple, halves away from zero."""
    times = round_half_up(D(f"{value / multiple:.15g}"), 0)
    return float(times) * multiple


def rows_by_ref(ws, prefix: str = "ML-", col: int = C_REF):
    return {
        ws.cell(r, col).value: r
        for r in range(1, ws.max_row + 1)
        if str(ws.cell(r, col).value or "").startswith(prefix)
    }
