"""An estimate of several blocks (buildings) under one agreement.

Each block is an ordinary building model (``ProjectModel``), measured on its own; the estimate
adds up the blocks' item totals by BOQ code. A single building is an estimate of one block.
Contract data (rates, progress, charges, the original technical sanction) will belong to the
estimate, never to a block.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: Characters Excel does not allow in a sheet name (a block's id begins its sheets' names).
SHEET_NAME_FORBIDDEN = frozenset("[]:*?/\\")
MAX_BLOCK_ID = 31


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EstimateInfo(_Strict):
    name_of_work: str
    client: str | None = None
    agency: str | None = None
    agreement_no: str | None = None


class Block(_Strict):
    """One building of the estimate. Its id begins the names of its sheets in the workbook
    ("A Measurement"): letters, digits, spaces and most signs, but none of ``[ ] : * ? / \\``."""

    id: str
    name: str
    #: The block's building model: a YAML file, relative to the estimate file (command line).
    model: str | None = None
    #: Or a project of the local app, by id (the app's estimates).
    project: str | None = None

    @field_validator("id")
    @classmethod
    def _sheet_safe(cls, value: str) -> str:
        if not value or value != value.strip():
            raise ValueError("a block id must not be empty or begin or end with a space")
        if len(value) > MAX_BLOCK_ID:
            raise ValueError(f"block id '{value}' is longer than {MAX_BLOCK_ID} characters")
        bad = sorted(SHEET_NAME_FORBIDDEN & set(value))
        if bad:
            raise ValueError(
                f"block id '{value}' has {' '.join(bad)}: Excel does not allow them in sheet names"
            )
        if value.startswith("'"):
            raise ValueError(f"block id '{value}' must not begin with a quote (')")
        if any(ord(ch) < 32 for ch in value):
            raise ValueError(f"block id '{value}' has a control character")
        return value

    @model_validator(mode="after")
    def _one_source(self) -> Block:
        if (self.model is None) == (self.project is None):
            raise ValueError(
                f"block {self.id}: give either 'model' (a building model file) or 'project' "
                "(an app project), not both and not neither"
            )
        return self


class Estimate(_Strict):
    schema_version: Literal["0.1"] = "0.1"
    info: EstimateInfo
    blocks: list[Block] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_blocks(self) -> Estimate:
        # Excel compares sheet names ignoring case: so must block ids.
        seen: dict[str, str] = {}
        for block in self.blocks:
            key = block.id.casefold()
            if key in seen:
                raise ValueError(
                    f"block ids '{seen[key]}' and '{block.id}' are the same (Excel ignores case "
                    "in sheet names)"
                )
            seen[key] = block.id
        projects = [b.project for b in self.blocks if b.project is not None]
        if len(projects) != len(set(projects)):
            raise ValueError("an app project can be only one block of an estimate")
        return self

    def block(self, block_id: str) -> Block:
        return next(b for b in self.blocks if b.id == block_id)
