"""Cell formats for the workbook, created lazily and cached per (kind, fill)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from xlsxwriter.format import Format
from xlsxwriter.workbook import Workbook
from xlsxwriter.worksheet import Worksheet

from buildmetric.model.enums import Severity, Status

if TYPE_CHECKING:
    from buildmetric.excel.profile import TemplateProfile

FILL_FOR_STATUS: dict[Status, str] = {
    Status.NEEDS_REVIEW: "#FFE699",
    Status.MISSING_INFO: "#F8CBAD",
    Status.UNSUPPORTED: "#F8CBAD",
}

FILL_FOR_SEVERITY: dict[Severity, str] = {
    Severity.ERROR: "#F8CBAD",
    Severity.WARNING: "#FFE699",
}


def _money_format(places: int, grouping: str) -> str:
    tail = "." + "0" * places if places else ""
    if grouping == "indian":
        return f"[>=10000000]##\\,##\\,##\\,##0{tail};[>=100000]##\\,##\\,##0{tail};#,##0{tail}"
    return "#,##0" + tail


class Styles:
    def __init__(
        self,
        workbook: Workbook,
        quantity_decimals: int,
        profile: TemplateProfile | None = None,
    ) -> None:
        self._workbook = workbook
        self._profile = profile
        self._cache: dict[tuple[str, str | None], Format] = {}
        qty_format = "0." + "0" * quantity_decimals if quantity_decimals else "0"
        header_bg = profile.header_fill if profile is not None else "#D9E1F2"
        grouping = profile.money_grouping if profile is not None else "standard"
        self._grouping = grouping
        rate_tail = ".00##"
        rate_fmt = (
            f"[>=10000000]##\\,##\\,##\\,##0{rate_tail};[>=100000]##\\,##\\,##0{rate_tail};#,##0{rate_tail}"
            if grouping == "indian"
            else "#,##0.00##"
        )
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
                "bg_color": header_bg,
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
            "rate": {**cell, "num_format": rate_fmt},
            #: A material consumption coefficient (up to 6 significant decimals).
            "coeff": {**cell, "num_format": "0.######"},
            #: A charge's percentage.
            "percent": {**cell, "num_format": '0.00##"%"'},
            #: A bar diameter heading the BBS sheet's column of that diameter (a number).
            "dia_header": {
                "bold": True,
                "border": 1,
                "bg_color": header_bg,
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
                "num_format": _money_format(places, self._grouping),
            }
            if total:
                props |= {"bold": True, "top": 2}
            self._base[kind] = props
        return self.get(kind, fill)

    def get(self, kind: str, fill: str | None = None) -> Format:
        key = (kind, fill)
        if key not in self._cache:
            props = dict(self._base[kind])
            if self._profile is not None:
                if self._profile.font_name is not None:
                    props["font_name"] = self._profile.font_name
                if self._profile.font_size is not None and "font_size" not in props:
                    props["font_size"] = self._profile.font_size
            if fill:
                props["bg_color"] = fill
            self._cache[key] = self._workbook.add_format(props)
        return self._cache[key]


def apply_print_setup(ws: Worksheet, *, landscape: bool, paper_code: int = 9) -> None:
    ws.set_paper(paper_code)
    if landscape:
        ws.set_landscape()
    else:
        ws.set_portrait()
    ws.fit_to_pages(1, 0)
    ws.set_footer("&L&A&CPage &P of &N&RBuildMetric")


def write_signoff_footer(ws: Worksheet, styles: Styles, row: int, roles: list[str]) -> int:
    """Writes signature blocks (e.g. Prepared by / Checked by) when a template profile defines
    ``signoff_roles``; writes nothing when ``roles`` is empty."""
    if not roles:
        return row
    row += 1
    ws.write_string(row, 0, "Sign-off", styles.get("section"))
    row += 1
    for idx, role in enumerate(roles):
        ws.write_string(row, idx * 2, f"{role}: ________________________", styles.get("key"))
    return row + 2
