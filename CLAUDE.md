# BuildMetric: rules for coding agents

Design reference: `docs/BUILDMETRIC_TECHNICAL_PLAN.md` (v0.1). Current phase: **Phase 1**, the
takeoff engine and Excel output from a hand-entered building model. Drawing parsing starts in Phase 2.

## Non-negotiable engineering rules

1. **Quantities are computed only in `src/buildmetric/takeoff/`.** Use Decimal arithmetic, and compute
   every line quantity through `LineFactory` / `units.line_quantity`. Never do quantity arithmetic in
   the Excel writer, CLI, UI or AI code.
2. **AI never produces a final quantity.** Future AI code (`buildmetric.ai`) must not be imported by
   `takeoff/` or `excel/`. AI output is a suggestion with provenance `AI_INFERRED`.
3. **Never set `Status.VERIFIED` in code.** Only a human review action does that.
4. **No silent defaults, no silent zeros.** Missing or ambiguous input becomes a `MISSING_INFO` or
   `NEEDS_REVIEW` line, or an `Issue`. If something could be dropped silently, add a check in
   `takeoff/checks.py`.
5. **Measurement conventions live in rule sets** (`src/buildmetric/rules/presets/*.yaml`), each
   with a citation. Never hard-code a convention (deduction thresholds, factors, heights) in a
   calculator.
6. **Every calculator change ships with tests that have hand-calculated expected values.** Write
   the arithmetic in a comment next to the assertion.
7. **Excel formulas must reproduce the engine values.** Always write a formula together with its
   cached value (`write_formula(..., value)`).
8. Building-model keys are strict (`extra="forbid"`). A typo must fail loudly.

## Confidentiality

The GitHub repository may be public. **Never commit client drawings, estimates, measurement
workbooks, or anything derived from them** (names, drawing numbers, quantities). Real project data
belongs in `benchmarks/private/` (git-ignored). Tests and examples use synthetic data only.

## Commands

```
uv sync                                   # install
uv run pytest                             # tests
uv run ruff check . && uv run ruff format --check .
uv run buildmetric takeoff examples/sample_hostel.yaml -o out/sample.xlsx --json out/sample.json
uv run buildmetric check examples/sample_hostel.yaml
```

## Layout

- `src/buildmetric/model/`: building input (`building.py`), enums, takeoff results.
- `src/buildmetric/rules/`: rule-set schema and YAML presets.
- `src/buildmetric/takeoff/`: calculators (flooring, skirting, wall_finish, ceiling, brickwork),
  checks, schedules, and the engine.
- `src/buildmetric/excel/`: workbook writer (XlsxWriter).
- `src/buildmetric/cli.py`: the `buildmetric` command.
- `tests/`: synthetic-data tests; `tests/helpers.py` holds the model builders.
