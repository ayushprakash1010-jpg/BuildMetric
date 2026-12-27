"""Configurable Excel workbook template profiles (M7f).

Controls presentation and wording (sheet names, column headings, paper size, header colour,
optional header lines, Indian lakh vs standard thousands grouping, currency label, and
sign-off signature footers). Never computes quantities or overrides rule-set rounding.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from buildmetric import yamlio

PROFILE_PACKAGE = "buildmetric.excel.presets"
DEFAULT_PROFILE_ID = "buildmetric_pwd_default"
_INVALID_SHEET_CHARS = set("[]:*?/\\")
_PAPER_CODES = {"A4": 9, "A3": 8}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileLabels(_Strict):
    """Column headings and section labels on measurement and abstract sheets."""

    sl_no: str = Field("SL No.", min_length=1, max_length=40)
    boq_no: str = Field("BOQ No.", min_length=1, max_length=40)
    description: str = Field("Description of work", min_length=1, max_length=60)
    nos: str = Field("Nos", min_length=1, max_length=30)
    length: str = Field("Length (m)", min_length=1, max_length=30)
    breadth: str = Field("Width (m)", min_length=1, max_length=30)
    height: str = Field("Height (m)", min_length=1, max_length=30)
    quantity: str = Field("Quantity", min_length=1, max_length=30)
    unit: str = Field("Unit", min_length=1, max_length=20)
    ref: str = Field("Ref", min_length=1, max_length=20)
    status: str = Field("Status", min_length=1, max_length=20)
    notes: str = Field("Notes", min_length=1, max_length=30)


class ProfileSheets(_Strict):
    """Workbook tab names (every sheet stays within Excel's 31-character limit)."""

    summary: str = Field("Summary", min_length=1, max_length=31)
    measurement: str = Field("Measurement", min_length=1, max_length=23)
    abstract: str = Field("Abstract", min_length=1, max_length=23)
    bbs: str = Field("BBS", min_length=1, max_length=23)
    steel: str = Field("Steel Abstract", min_length=1, max_length=23)
    schedules: str = Field("Schedules", min_length=1, max_length=23)
    extra_items: str = Field("Extra Items", min_length=1, max_length=31)
    consumption: str = Field("Materials Consumption", min_length=1, max_length=31)
    comparative: str = Field("Comparative Statement", min_length=1, max_length=31)
    revised_abstract: str = Field("Revised Abstract", min_length=1, max_length=31)
    running_bill: str = Field("RA Bill", min_length=1, max_length=31)
    changes: str = Field("Changes", min_length=1, max_length=31)
    review: str = Field("Review", min_length=1, max_length=31)
    trace: str = Field("Trace", min_length=1, max_length=31)

    @model_validator(mode="after")
    def _valid_excel_names(self) -> ProfileSheets:
        all_names = {k: getattr(self, k) for k in type(self).model_fields}
        for key, name in all_names.items():
            if name.startswith("'") or name.endswith("'"):
                raise ValueError(f"sheets.{key} ('{name}'): Excel forbids leading/trailing quotes")
            if any(ch in _INVALID_SHEET_CHARS for ch in name):
                raise ValueError(
                    f"sheets.{key} ('{name}'): contains forbidden Excel character ([ ] : * ? / \\)"
                )
        for group_name, keys in (
            (
                "project sheets",
                (
                    "summary",
                    "measurement",
                    "abstract",
                    "bbs",
                    "steel",
                    "schedules",
                    "changes",
                    "review",
                    "trace",
                ),
            ),
            (
                "estimate sheets",
                (
                    "summary",
                    "comparative",
                    "revised_abstract",
                    "running_bill",
                    "abstract",
                    "extra_items",
                    "consumption",
                    "changes",
                    "review",
                    "trace",
                ),
            ),
            ("building suffixes", ("measurement", "abstract", "bbs", "steel", "schedules")),
        ):
            seen: dict[str, str] = {}
            for k in keys:
                val = all_names[k]
                folded = val.casefold()
                if folded in seen:
                    raise ValueError(
                        f"{group_name}: '{seen[folded]}' and '{val}' clash (Excel ignores case)"
                    )
                seen[folded] = val
        return self


class TemplateProfile(_Strict):
    """Workbook formatting and labelling profile."""

    id: str = Field(min_length=1, max_length=60, pattern=r"[A-Za-z0-9_-]+")
    version: str = Field("0.1.0", min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=120)
    status: Literal["CONFIRMED", "DRAFT_UNCONFIRMED"] = "DRAFT_UNCONFIRMED"
    source: str = Field(min_length=1)
    description: str = ""

    paper: Literal["A4", "A3"] = "A4"
    header_fill: str = Field("#D9E1F2", pattern=r"^#[0-9A-Fa-f]{6}$")
    font_name: str | None = Field(None, min_length=1, max_length=60)
    font_size: int | None = Field(None, ge=8, le=16)
    money_grouping: Literal["standard", "indian"] = "standard"
    currency: str = Field("Rs", min_length=1, max_length=12)
    level_prefix_style: Literal["letter", "code", "name_only"] = "letter"
    subtotal_prefix: str = Field("Total Qty.", min_length=1, max_length=40)
    header_lines: list[str] = Field(default_factory=list, max_length=5)
    signoff_roles: list[str] = Field(default_factory=list, max_length=6)
    #: The Measurement sheet prints Sl. No. to Unit; True: Ref, Status and Notes too, landscape.
    include_remarks_in_print: bool = False
    labels: ProfileLabels = Field(default_factory=ProfileLabels)
    sheets: ProfileSheets = Field(default_factory=ProfileSheets)

    @field_validator("header_lines", "signoff_roles")
    @classmethod
    def _non_blank_entries(cls, value: list[str]) -> list[str]:
        cleaned = [v.strip() for v in value]
        if any(not v for v in cleaned):
            raise ValueError("header lines and signoff roles must not be empty strings")
        return cleaned

    @property
    def paper_code(self) -> int:
        return _PAPER_CODES[self.paper]

    @property
    def is_default(self) -> bool:
        return self.id == DEFAULT_PROFILE_ID


def list_profiles() -> list[str]:
    """Names of packaged workbook template profiles (alphabetical)."""
    files = resources.files(PROFILE_PACKAGE).iterdir()
    return sorted(f.name.removesuffix(".yaml") for f in files if f.name.endswith(".yaml"))


def _load_packaged(name: str) -> TemplateProfile:
    resource = resources.files(PROFILE_PACKAGE).joinpath(f"{name}.yaml")
    if not resource.is_file():
        available = ", ".join(list_profiles())
        raise ValueError(f"unknown template profile '{name}' (available: {available})")
    return TemplateProfile.model_validate(yamlio.load(resource.read_text(encoding="utf-8")))


DEFAULT_PROFILE = _load_packaged(DEFAULT_PROFILE_ID)


def load_profile(name_or_path: str | Path | None) -> TemplateProfile:
    """Loads a packaged profile by name or from a YAML path; None returns ``DEFAULT_PROFILE``."""
    if name_or_path is None:
        return DEFAULT_PROFILE
    text_arg = str(name_or_path)
    path = Path(text_arg)
    if path.suffix.lower() in {".yaml", ".yml"} or path.exists():
        raw = yamlio.load(path.read_text(encoding="utf-8"))
        return TemplateProfile.model_validate(raw)
    return _load_packaged(text_arg)


def resolve_profile(profile: TemplateProfile | str | Path | None) -> TemplateProfile:
    if isinstance(profile, TemplateProfile):
        return profile
    return load_profile(profile)
