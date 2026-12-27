"""Recalculating our workbook formulas the way Excel does, from the cells' cached values."""

import math
import re
from decimal import ROUND_UP
from decimal import Decimal as D

from openpyxl.utils import column_index_from_string

from buildmetric.units import round_half_up

# 1-based columns of the Measurement sheet.
C_NOS, C_L, C_B, C_H, C_QTY, C_REF = 4, 5, 6, 7, 8, 10

_TEXT = r'"(?:[^"]|"")*"'
_SUMIFS = re.compile(rf"\bSUMIFS\(((?:{_TEXT}|'[^']*'|[^()\"'])*)\)")
#: SUMPRODUCT(EXACT(range,text)*EXACT(range,text),range), the one form we write.
_SUMPRODUCT = re.compile(
    rf"\bSUMPRODUCT\(EXACT\(([^,]+),({_TEXT}|[^,()]+)\)\*EXACT\(([^,]+),({_TEXT}|[^,()]+)\),([^()]+)\)"
)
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
_SHEET_RANGE = re.compile(rf"(?:{_SHEET}!)?\$?([A-Z]{{1,3}})\$?(\d+):\$?\3\$?(\d+)")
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
    expr = _SUMPRODUCT.sub(lambda m: repr(_sumproduct(m.groups(), ws, wb)), expr)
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
            "_min": lambda *args: min(args),
            "_if": lambda cond, a, b: a if cond else b,
        },
    )


def _number_in(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _text_or_cell(text: str, ws):
    """A function's argument: a text in quotes (doubled inside), a cell's value, or a number."""
    if text.startswith('"'):
        return text[1:-1].replace('""', '"')
    if re.fullmatch(r"\$?[A-Z]{1,3}\$?\d+", text):
        return ws[text.replace("$", "")].value
    return float(text)


def _as_number(text: str) -> float | tuple[str, int, int] | None:
    """The number (or the date or time, as a pair) Excel takes a text for when it compares it with
    a criterion: "1.10" is 1.1, "1,000" is 1000, "1-2" and "1/2" are one date. None: a text."""
    text = text.strip()
    plain = (
        text.replace(",", "") if re.fullmatch(r"[+-]?\d{1,3}(,\d{2,3})+(\.\d*)?", text) else text
    )
    if re.fullmatch(r"\((\d+\.?\d*)\)", plain):
        return -float(plain[1:-1])
    if re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?%?", plain):
        return float(plain.rstrip("%")) / (100 if plain.endswith("%") else 1)
    pair = re.fullmatch(r"(\d{1,2})([-/:])(\d{1,2})", plain)
    if pair:
        first, second = int(pair.group(1)), int(pair.group(3))
        if pair.group(2) == ":":
            return ("time", first, second)
        if min(first, second) in range(1, 13) and max(first, second) <= 31:
            return ("date", first, second)
    return None


def _matches(value, criterion) -> bool:
    """Whether SUMIFS counts a cell with this value under this criterion, as Excel does
    (``test_workbook_check.py`` holds it to Excel's own answers)."""
    if not isinstance(criterion, str):
        return _number_in(value) and float(value) == float(criterion)
    operator, wanted = re.fullmatch(r"(<>|<=|>=|=|<|>)?(.*)", criterion, re.DOTALL).groups()
    if operator == "<>":
        return not _matches(value, wanted)
    number = _as_number(wanted)
    if operator and operator != "=":
        if not (_number_in(value) and isinstance(number, float)):
            return False
        return {"<": value < number, ">": value > number, "<=": value <= number,
                ">=": value >= number}[operator]  # fmt: skip
    if wanted.casefold() in ("true", "false"):
        return value is (wanted.casefold() == "true")
    if number is not None:
        return (_as_number(value) if isinstance(value, str) else value) == number
    if not isinstance(value, str):
        return False
    pattern = "".join(
        re.escape(part[1]) if part[0] == "~" and len(part) > 1
        else {"*": ".*", "?": "."}.get(part, re.escape(part))
        for part in re.findall(r"~[*?~]|.", wanted, re.DOTALL)
    )  # fmt: skip
    return re.fullmatch(pattern, value, re.IGNORECASE | re.DOTALL) is not None


def _sumifs(args: str, ws, wb) -> float:
    """SUMIFS over whole columns (``Sheet!$H:$H``): the numbers of the first column in the
    rows where every criterion column matches its criterion (a cell, "text" or a number)."""
    parts = [a.strip() for a in re.findall(rf"{_TEXT}|[^,]+", args)]

    def column(text: str):
        found = _COLUMN.fullmatch(text)
        assert found, text
        name = sheet_of(found)
        sheet = wb[name] if name else ws
        return sheet, column_index_from_string(found.group(3))

    target, col = column(parts[0])
    tests = [
        (column(c), _text_or_cell(v, ws)) for c, v in zip(parts[1::2], parts[2::2], strict=True)
    ]
    total = []
    for r in range(1, target.max_row + 1):
        if all(_matches(sheet.cell(r, c).value, wanted) for (sheet, c), wanted in tests):
            value = target.cell(r, col).value
            if _number_in(value):
                total.append(float(value))
    return math.fsum(total)


def _sumproduct(args: tuple[str, ...], ws, wb) -> float:
    """SUMPRODUCT of two EXACT tests and the quantities: the numbers of the rows where both
    columns hold exactly these texts (a text among the quantities counts as nothing)."""

    def values(text: str) -> list:
        found = _SHEET_RANGE.fullmatch(text.strip())
        assert found, text
        name = sheet_of(found)
        sheet = wb[name] if name else ws
        col = column_index_from_string(found.group(3))
        return [sheet.cell(r, col).value for r in range(int(found[4]), int(found[5]) + 1)]

    first, second, quantities = values(args[0]), values(args[2]), values(args[4])
    wanted = [str(_text_or_cell(a, ws) or "") for a in (args[1], args[3])]
    rows = zip(first, second, quantities, strict=True)
    return math.fsum(
        float(q) for a, b, q in rows if [str(a or ""), str(b or "")] == wanted and _number_in(q)
    )


def _plain(expr: str, ws, number) -> str:
    """Functions as Python, cell references as their values, Excel's '=' as '=='."""
    expr = re.sub(r"\bMROUND\(", "_mround(", expr)
    expr = re.sub(r"\bROUNDUP\(", "_roundup(", expr)
    expr = re.sub(r"\bROUND\(", "_round(", expr)
    expr = re.sub(r"\bMAX\(", "_max(", expr)
    expr = re.sub(r"\bMIN\(", "_min(", expr)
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
