"""Recalculating our workbook formulas the way Excel does, from the cells' cached values."""

import math
import re
from decimal import Decimal as D

from buildmetric.units import round_half_up

# 1-based columns of the Measurement sheet.
C_NOS, C_L, C_B, C_H, C_QTY, C_REF = 4, 5, 6, 7, 8, 10


def excel_eval(formula: str, ws, row: int) -> float:
    """Evaluate one of our formulas the way Excel does (doubles), from the cached cells."""

    def value(ref: str) -> float:
        cell = ws[ref].value
        return 0.0 if cell is None else float(cell)

    expr = formula.lstrip("=")
    expr = re.sub(
        r"PRODUCT\(D(\d+):G\1\)",
        lambda m: "*".join(
            str(ws.cell(int(m.group(1)), c).value)
            for c in (C_NOS, C_L, C_B, C_H)
            if ws.cell(int(m.group(1)), c).value is not None
        ),
        expr,
    )
    expr = re.sub(r"\b([D-G])(\d+)\b", lambda m: repr(value(m.group(0))), expr)
    expr = expr.replace("PI()", repr(math.pi)).replace("SQRT", "math.sqrt").replace("^", "**")
    expr = re.sub(r"ROUND\((.*),(\d+)\)$", r"_round(\1,\2)", expr)
    return eval(expr, {"math": math, "_round": _excel_round})  # our own formulas, from our workbook


def _excel_round(value: float, places: int) -> float:
    # Excel rounds the value as it shows it, to 15 significant digits.
    return float(round_half_up(D(f"{value:.15g}"), places))


def rows_by_ref(ws):
    return {
        ws.cell(r, C_REF).value: r
        for r in range(1, ws.max_row + 1)
        if str(ws.cell(r, C_REF).value or "").startswith("ML-")
    }
