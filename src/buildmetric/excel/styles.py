"""Cell formats for the workbook, created lazily and cached per (kind, fill)."""

from __future__ import annotations

from typing import Any

from xlsxwriter.format import Format
from xlsxwriter.workbook import Workbook

from buildmetric.model.enums import Severity, Status

FILL_FOR_STATUS: dict[Status, str] = {
    Status.NEEDS_REVIEW: "#FFE699",
    Status.MISSING_INFO: "#F8CBAD",
    Status.UNSUPPORTED: "#F8CBAD",
}

FILL_FOR_SEVERITY: dict[Severity, str] = {
    Severity.ERROR: "#F8CBAD",
    Severity.WARNING: "#FFE699",
}


class Styles:
    def __init__(self, workbook: Workbook, quantity_decimals: int) -> None:
        self._workbook = workbook
        self._cache: dict[tuple[str, str | None], Format] = {}
        qty_format = "0." + "0" * quantity_decimals if quantity_decimals else "0"
        cell = {"border": 1, "valign": "top"}
        self._base: dict[str, dict[str, Any]] = {
            "title": {"bold": True, "font_size": 13},
            "subtitle": {"italic": True},
            "warn": {
                "bold": True,
                "font_color": "#9C0006",
                "bg_color": "#FFC7CE",
                "text_wrap": True,
                "valign": "vcenter",
            },
            "header": {
                "bold": True,
                "border": 1,
                "bg_color": "#D9E1F2",
                "text_wrap": True,
                "align": "center",
                "valign": "vcenter",
            },
            "text": {**cell, "text_wrap": True},
            "center": {**cell, "align": "center"},
            "item": {**cell, "text_wrap": True, "bold": True},
            "level": {**cell, "bold": True, "italic": True},
            "group": {**cell, "italic": True, "text_wrap": True},
            "subtotal_label": {**cell, "italic": True, "align": "right"},
            "subtotal": {**cell, "italic": True, "num_format": qty_format},
            "nos": {**cell, "num_format": "General"},
            "dim": {**cell, "num_format": "0.000"},
            "qty": {**cell, "num_format": qty_format},
            "int": {**cell, "num_format": "0"},
            "total_label": {**cell, "bold": True, "align": "right"},
            "total": {**cell, "bold": True, "num_format": qty_format, "top": 2},
            "key": {"bold": True, "valign": "top"},
            "value": {"text_wrap": True, "valign": "top"},
            "section": {"bold": True, "font_size": 11, "bottom": 1},
            #: A rate in rupees: 2 decimals, up to 4 when it has them.
            "rate": {**cell, "num_format": "#,##0.00##"},
            #: A material consumption coefficient (up to 6 significant decimals).
            "coeff": {**cell, "num_format": "0.######"},
            #: A charge's percentage.
            "percent": {**cell, "num_format": '0.00##"%"'},
            #: A bar diameter heading the BBS sheet's column of that diameter (a number).
            "dia_header": {
                "bold": True,
                "border": 1,
                "bg_color": "#D9E1F2",
                "align": "center",
                "valign": "vcenter",
                "num_format": '0" mm"',
            },
        }

    def money(self, places: int, *, total: bool = False, fill: str | None = None) -> Format:
        """Rupees to ``places`` decimals, with thousands separators (bold, ruled above, for a
        total)."""
        kind = f"money{places}{'_total' if total else ''}"
        if kind not in self._base:
            props: dict[str, Any] = {
                "border": 1,
                "valign": "top",
                "num_format": "#,##0" + ("." + "0" * places if places else ""),
            }
            if total:
                props |= {"bold": True, "top": 2}
            self._base[kind] = props
        return self.get(kind, fill)

    def get(self, kind: str, fill: str | None = None) -> Format:
        key = (kind, fill)
        if key not in self._cache:
            props = dict(self._base[kind])
            if fill:
                props["bg_color"] = fill
            self._cache[key] = self._workbook.add_format(props)
        return self._cache[key]
