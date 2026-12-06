# BuildMetric

Construction drawing → quantity takeoff → engineering measurement sheets in Excel.

BuildMetric is for civil billing engineers and quantity surveyors. It produces detailed
measurement sheets in the familiar `Nos × L × B × H` format, plus an abstract of quantities and
schedules. Every quantity is calculated deterministically from a building model and a
configurable rule set, and every line traces back to its source. The engineer reviews and
corrects; nothing uncertain is silently marked as verified.

## Status

**Phase 1:** the takeoff engine and Excel output, working from a hand-entered building model
(YAML). Drawing ingestion (layered PDF / DXF) is Phase 2. See
[docs/BUILDMETRIC_TECHNICAL_PLAN.md](docs/BUILDMETRIC_TECHNICAL_PLAN.md).

Supported items:
- flooring (with door sills)
- skirting (m² or Rmt)
- internal wall plaster
- wall paint
- ceiling plaster
- brickwork (m³ or m²)
- manual items

Outputs:
- the Excel workbook, with sheets Summary, Measurement, Abstract, Schedules and Review & Assumptions
- the full result as JSON

## Quick start

Requires [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run buildmetric takeoff examples/sample_hostel.yaml -o out/sample.xlsx
uv run pytest
```

## Measurement rules

Conventions such as opening deductions, door sills and rounding live in rule sets
(`src/buildmetric/rules/presets/`). The default preset is **DRAFT_UNCONFIRMED**: it must be
confirmed by the engineer-in-charge against the governing contract and specification before the
quantities are used for billing. The workbook's Review sheet lists every rule each quantity
depended on.
