"""The Materials Consumption sheet (M7e): combined across all blocks and per block.

Each cell holds a live Excel formula paired with its cached value from ``EstimateConsumption``.
Nothing is calculated or rounded here.
"""

from __future__ import annotations

from decimal import Decimal

from xlsxwriter.utility import xl_col_to_name
from xlsxwriter.worksheet import Worksheet

from buildmetric.excel.names import sheet_ref
from buildmetric.excel.profile import DEFAULT_PROFILE, TemplateProfile
from buildmetric.excel.styles import (
    FILL_FOR_STATUS,
    Styles,
    apply_print_setup,
    write_signoff_footer,
)
from buildmetric.model.enums import Status
from buildmetric.model.results import (
    ConsumptionItemLine,
    EstimateResult,
    MaterialTotal,
)

CONSUMPTION = "Materials Consumption"
_NO_VALUE = "-"


def _num_str(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _write_table(
    ws: Worksheet,
    styles: Styles,
    row: int,
    heading: str,
    lines: list[ConsumptionItemLine],
    totals: list[MaterialTotal],
    default_decimals: int,
    qty_formula_for: object,
    sheet_name: str,
    profile: TemplateProfile,
) -> tuple[int, dict[str, tuple[str, MaterialTotal]]]:
    """Writes one material consumption table (either combined or a single block).

    Returns ``(next_free_row, {material_id: (abs_cell_of_reported_total, MaterialTotal)})``.
    """
    n_mats = len(totals)
    status_col = 4 + 2 * n_mats
    remark_col = status_col + 1
    ws.write_string(row, 1, heading, styles.get("section"))
    row += 1

    lbl = profile.labels
    headers = [lbl.boq_no, lbl.description, lbl.unit, lbl.quantity]
    for mt in totals:
        headers += [f"{mt.name}\nCoeff", f"{mt.name}\n({mt.unit})"]
    headers += [lbl.status, "Remark"]
    for col, text in enumerate(headers):
        ws.write_string(row, col, text, styles.get("header"))
    row += 1

    q_let = xl_col_to_name(3)
    first = row + 1
    for line in lines:
        r = row + 1
        ws.write_string(row, 0, line.code, styles.get("center"))
        ws.write_string(row, 1, line.description, styles.get("text"))
        ws.write_string(row, 2, line.unit.value if line.unit else "", styles.get("center"))
        q_fml = qty_formula_for(line)
        if line.quantity is None or q_fml is None:
            why = (
                "UNITS DIFFER"
                if (line.remark and "Units differ" in line.remark)
                else "not measured"
            )
            ws.write_string(row, 3, why, styles.get("text", FILL_FOR_STATUS[Status.MISSING_INFO]))
        else:
            ws.write_formula(row, 3, q_fml, styles.get("qty"), float(line.quantity))

        for j, mt in enumerate(totals):
            coeff_col = 4 + 2 * j
            mat_col = coeff_col + 1
            mv = line.values.get(mt.material_id)
            if mv is None:
                ws.write_blank(row, coeff_col, None, styles.get("coeff"))
                ws.write_blank(row, mat_col, None, styles.get("qty"))
                continue
            assert mv.coefficient is not None
            ws.write_number(row, coeff_col, float(mv.coefficient), styles.get("coeff"))
            c_let = xl_col_to_name(coeff_col)
            fill = FILL_FOR_STATUS.get(mv.status)
            if mv.qty is None:
                ws.write_string(row, mat_col, _NO_VALUE, styles.get("center", fill))
            else:
                ws.write_formula(
                    row,
                    mat_col,
                    f"=ROUND({q_let}{r}*{c_let}{r},{mt.decimals})",
                    styles.get("qty", fill),
                    float(mv.qty),
                )

        ws.write_string(
            row, status_col, line.status.value, styles.get("text", FILL_FOR_STATUS.get(line.status))
        )
        ws.write_string(row, remark_col, line.remark or "", styles.get("text"))
        row += 1

    last = row
    total_r = row + 1
    ws.write_string(row, 1, "Total material required", styles.get("total_label"))
    sheet_q = sheet_ref(sheet_name)
    reported: dict[str, tuple[str, MaterialTotal]] = {}
    has_converted = any(mt.display_unit is not None for mt in totals)

    if lines:
        for j, mt in enumerate(totals):
            mat_col = 4 + 2 * j + 1
            m_let = xl_col_to_name(mat_col)
            fill = FILL_FOR_STATUS.get(mt.status)
            if mt.total is None:
                ws.write_string(row, mat_col, _NO_VALUE, styles.get("center", fill))
            else:
                ws.write_formula(
                    row,
                    mat_col,
                    f"=SUM({m_let}{first}:{m_let}{last})",
                    styles.get("total", fill),
                    float(mt.total),
                )
            if mt.total is None or not has_converted or mt.display_unit is None:
                reported[mt.material_id] = (f"{sheet_q}!${m_let}${total_r}", mt)
    else:
        for j, mt in enumerate(totals):
            mat_col = 4 + 2 * j + 1
            ws.write_number(row, mat_col, 0.0, styles.get("total"))
            if not has_converted or mt.display_unit is None:
                reported[mt.material_id] = (f"{sheet_q}!${xl_col_to_name(mat_col)}${total_r}", mt)

    overall_status = totals[0].status if totals else Status.CALCULATED
    if totals:
        from buildmetric.model.enums import worst_status

        overall_status = worst_status(mt.status for mt in totals)
    ws.write_string(
        row,
        status_col,
        overall_status.value,
        styles.get("text", FILL_FOR_STATUS.get(overall_status)),
    )
    row += 1

    if has_converted:
        conv_r = row + 1
        ws.write_string(row, 1, "In reporting unit", styles.get("total_label"))
        for j, mt in enumerate(totals):
            if mt.display_unit is None or mt.divisor is None or mt.display_total is None:
                continue
            coeff_col = 4 + 2 * j
            mat_col = coeff_col + 1
            m_let = xl_col_to_name(mat_col)
            ws.write_string(row, coeff_col, mt.display_unit, styles.get("center"))
            fill = FILL_FOR_STATUS.get(mt.status)
            ws.write_formula(
                row,
                mat_col,
                f"=ROUND({m_let}{total_r}/{_num_str(mt.divisor)},{mt.display_decimals})",
                styles.get("total", fill),
                float(mt.display_total),
            )
            reported[mt.material_id] = (f"{sheet_q}!${m_let}${conv_r}", mt)
        row += 1

    return row + 1, reported


def consumption_sheet_width(result: EstimateResult) -> int:
    cons = result.consumption
    return 6 + 2 * (len(cons.materials) if cons else 0)


def write_consumption_sheet(
    ws: Worksheet,
    styles: Styles,
    start_row: int,
    result: EstimateResult,
    totals: dict[str | None, dict[str, str]],
    *,
    profile: TemplateProfile | None = None,
) -> list[tuple[str, str, Decimal | None, Status]]:
    """Writes the ``Materials Consumption`` sheet and returns Summary rows
    ``(label_with_unit, abs_cell, value, status)``."""
    prof = profile or DEFAULT_PROFILE
    sheet_name = prof.sheets.consumption
    cons = result.consumption
    assert cons is not None
    n_mats = len(cons.materials)
    status_col = 4 + 2 * n_mats
    remark_col = status_col + 1

    ws.set_column(0, 0, 10)
    ws.set_column(1, 1, 44)
    ws.set_column(2, 2, 7)
    ws.set_column(3, 3, 13)
    if n_mats:
        ws.set_column(4, status_col - 1, 13)
    ws.set_column(status_col, status_col, 14)
    ws.set_column(remark_col, remark_col, 40)
    ws.freeze_panes(start_row + 2, 0)

    block_ids = [b.id for b in result.blocks]
    #: The blocks with a quantity of each item: another's cell says "Not measured", not a number.
    measured = {
        item.code: {bid for bid, total in item.block_totals.items() if total is not None}
        for item in result.items
    }

    def combined_qty_formula(line: ConsumptionItemLine) -> str | None:
        having = measured.get(line.code, set())
        cells = [totals[bid][line.code] for bid in block_ids if bid in having]
        if not cells:
            return None
        return f"=ROUND({'+'.join(cells)},{cons.default_decimals})"

    row, reported = _write_table(
        ws,
        styles,
        start_row,
        "All blocks combined",
        cons.lines,
        cons.materials,
        cons.default_decimals,
        combined_qty_formula,
        sheet_name,
        prof,
    )

    for bc in cons.blocks:
        row += 1

        def block_qty_formula(line: ConsumptionItemLine, bid: str = bc.block_id) -> str | None:
            cell = totals.get(bid, {}).get(line.code)
            return f"={cell}" if cell is not None else None

        row, _ = _write_table(
            ws,
            styles,
            row,
            f"Block {bc.block_id}: {bc.block_name}",
            bc.lines,
            bc.totals,
            cons.default_decimals,
            block_qty_formula,
            sheet_name,
            prof,
        )

    ws.write_string(
        row + 1,
        1,
        "Quantities come from the measurement sheets and multiply by the cited coefficients "
        "(=ROUND(qty x coeff)). Items without coefficients, and materials omitted from the table "
        "(such as cement when covered separately), are excluded.",
        styles.get("value"),
    )
    write_signoff_footer(ws, styles, row + 2, prof.signoff_roles)
    apply_print_setup(ws, landscape=True, paper_code=prof.paper_code)

    summary_rows: list[tuple[str, str, Decimal | None, Status]] = []
    for mt in cons.materials:
        cell, spec = reported[mt.material_id]
        unit = spec.display_unit if spec.display_unit else spec.unit
        val = spec.display_total if spec.display_total is not None else spec.total
        summary_rows.append((f"{spec.name} ({unit})", cell, val, spec.status))
    return summary_rows
