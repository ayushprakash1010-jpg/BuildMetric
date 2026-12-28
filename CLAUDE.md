# BuildMetric: rules for coding agents

BuildMetric turns building drawings and typed data into Indian (PWD / IS 1200) measurement sheets,
BOQ abstracts, bar bending schedules, estimates and running bills, as an Excel workbook with live
formulas. Python engine, FastAPI app, no-build JavaScript frontend.

User guide: `docs/USER_GUIDE.md`. Original design: `docs/BUILDMETRIC_TECHNICAL_PLAN.md` (v0.1).

## Read the notes of an area before you change it

What is built, and why it is so, is in `docs/agents/`. Read only the file of the area you work in:

| You work on | Read first |
|---|---|
| calculators, rule sets, line forms, bars and steel, checks, doubts, unfinished models | `docs/agents/takeoff.md` |
| BOQ files, estimates of blocks, rates, charges, baselines, deviation, RA bills, materials, workbook templates | `docs/agents/estimates.md` |
| reading PDF, DXF, DWG or scans, schedules, elevations, revisions, applying a drawing to the model | `docs/agents/drawings.md` |
| the web app: routes, tabs, tables, saving, undo, floors, samples, CI | `docs/agents/app.md` |
| the AI: Prepare, Check, Copilot, consultant memory, consent, key tier; the Assistant | `docs/agents/ai.md` |
| sign-in, stores, hosting, backups, schema upgrades, licences page | `docs/agents/hosting.md` |
| which file does what | `docs/agents/layout.md` |
| every command, the hosted ones too | `docs/agents/commands.md` |

When you build something, describe it in the file of its area, not here. This file is loaded into
every request: keep it under 200 lines, with only what most tasks need.

## Non-negotiable engineering rules

1. **Quantities are computed only in `src/buildmetric/takeoff/`.** Use Decimal arithmetic, and compute
   every line quantity through `LineFactory` / `units.line_quantity`. Never do quantity arithmetic in
   the Excel writer, CLI, UI or AI code.
2. **AI never produces a final quantity.** `buildmetric.ai` must not be imported by `takeoff/` or
   `excel/`. AI output is a suggestion with provenance `AI_INFERRED`, and it changes nothing until a
   human accepts it, with a `review_note` that keeps its lines NEEDS_REVIEW. Nothing of a project is
   sent without its owner's consent for that project (off by default) and a person's click, and only
   through `ai/gateway.py`: parts of drawings, notes, BOQ descriptions, room and layer names, and
   (only for the AI's check, Phase 3) the quantities and line statuses BuildMetric computed; never
   agreement rates or quantities, amounts or priced sheets. `BUILDMETRIC_AI=off` turns it all off.
   Reading a drawing (`drawing/`, `geometry/`) sends nothing, imports no AI and no network code, and
   proposes model entries only; it never computes a quantity.
3. **Never set `Status.VERIFIED` in code.** The one exception is `app/review.py:apply_review`. It
   re-applies a human's recorded verification, and only to the exact line fingerprint the human
   checked (`tests/test_guardrails.py` enforces this). Likewise, a rule set becomes `CONFIRMED`
   only through `RuleSet.confirmed()`, called from the app's confirm route with a person's name
   and date. Uploaded rule sets are stored unconfirmed.
4. **No silent defaults, no silent zeros.** Missing or ambiguous input becomes a `MISSING_INFO` or
   `NEEDS_REVIEW` line, or an `Issue`. If something could be dropped silently, add a check in
   `takeoff/checks.py`.
5. **Measurement conventions live in rule sets** (`src/buildmetric/rules/presets/*.yaml`), each
   with a citation. Never hard-code a convention (deduction thresholds, factors, heights, which
   opening kinds count) in a calculator. `tests/test_rules.py` fails if a rule has no citation.
6. **Every calculator change ships with tests that have hand-calculated expected values.** Write
   the arithmetic in a comment next to the assertion.
7. **Excel formulas must reproduce the engine values.** Always write a formula together with its
   cached value (`write_formula(..., value)`). Never look an item number, a level id or another
   text up with `SUMIFS`, `COUNTIF` or `MATCH`: Excel reads "1.1" and "1.10" as one number, "3-4"
   and "3/4" as one date and "1.1*" as a pattern. Compare with `EXACT` (the Abstract's level
   columns); `tests/workbook_check.py` matches criteria as real Excel does.
8. Building-model keys are strict (`extra="forbid"`). A typo must fail loudly.

## What other code relies on

Easy to miss, and true whatever you work on:

- **Model:** what is not known is `None`, never 0. A new list of the model needs a name in
  `partial._NAMES` and its calculators in `takeoff/unfinished.py`; a list of entries on a level also
  goes into `floors.ON_LEVEL` and `repeat.PARTS`; a field a drawing gives goes into `hand.FIELDS`.
- **Rule sets:** a new rule is optional, so an older rule set still validates and measures alike.
- **YAML** is read and written only through `yamlio.py`.
- **Store:** whatever reads something of a project, changes it and writes it back does so within
  `Store.changing(pid)` (`changing_estimate(eid)`). Audit logs are only appended, baselines only
  created. Never hand out a path into the store.
- **Routes** are in `app/routes/`, one module an area, listed in `AREAS`; every `/api` route declares
  `need(action)`.
- **Applying a drawing** replaces only what that drawing gave, never silently a person's value or another
  drawing's entries.
- **Money:** no percentage is in code or in a rule set; each is entered with its citation.
- **Frontend:** the JS does no arithmetic on figures, every amount shown is the server's. Drawing text
  is untrusted: insert it as text, never HTML. No `alert`, `confirm` or `prompt`: use `toast` and `ask`.
  A module runs nothing when it is loaded.
- **AI:** the only model is `gemini-3.5-flash-lite`, the free tier by default; tests use `tests/ai_fakes.py`
  and never call the service.

## Confidentiality

The GitHub repository may be public. **Never commit client drawings, estimates, measurement
workbooks, or anything derived from them** (names, drawing numbers, quantities). Real project data
belongs in `benchmarks/private/` (git-ignored), and nothing of it goes to the AI service without
the written permission of the design consultant or the owner. Tests and examples use synthetic data only.

API keys live only in `data/settings.json` (git-ignored) or the `GEMINI_API_KEY` environment
variable. Never put a key in source, tests, docs or commits.

## Licences

A new or upgraded dependency: review its licence, record it in `src/buildmetric/licences/`
(`RUNTIME` or `DEV`, with what its metadata declares and any library built into it), then
`uv run python -m buildmetric.licences --write`. A licence outside `PERMISSIVE` needs a recorded
reason and a line in `tests/test_licences.py`; never add a copyleft dependency without asking.
`tests/test_licences.py` fails until the table and `THIRD_PARTY_LICENSES.md` agree with `uv.lock`.
Before BuildMetric is used by anyone else over a network or given to anyone, `LICENSING.md`
applies (PyMuPDF is AGPL): never set that up without the author's decision.

## Commands

```
uv sync                                   # install
uv run pytest                             # all tests, the Playwright browser tests included
uv run pytest tests/test_e2e.py           # browser tests only; Edge/Chrome if no Playwright Chromium
uv run ruff check . && uv run ruff format --check .
find src/buildmetric/app/static -name "*.js" -print0 | xargs -0 -n 1 node --check   # as modules
uv run python -m buildmetric.licences --check   # third-party licences up to date
uv run buildmetric takeoff examples/sample_hostel.yaml -o out/sample.xlsx --json out/sample.json
uv run buildmetric serve --data data      # local web app, http://localhost:8765
```

All others (estimates, drawings, benchmarks, accounts, hosted stores, backups): `docs/agents/commands.md`.

## Where things are

- `src/buildmetric/model/`: the building input, estimates and results; `rules/`: rule sets and presets.
- `src/buildmetric/takeoff/`: the only place that computes quantities; `excel/`: the workbook.
- `src/buildmetric/drawing/` and `geometry/`: reading drawings; `ai/`: the Gemini helper.
- `src/buildmetric/app/`: the web app (`routes/`, `store.py`, `static/js/`); `cli.py`: the command.
- `tests/`: synthetic data only; `tests/helpers.py` holds the model builders,
  `tests/drawing_builder.py` draws the test drawings, `tests/frontend.py` reads every script served.

## Not built

Not built: automatic whole-sheet takeoff from scans, sloping or curved walls within a plan (a
plan turned as a whole is read, M14), and reinforcement read from sections or plans (only
schedules are read). Phase 10 is built: M10a and M10c–M10i;
M10b (replacing PyMuPDF) was skipped by decision, so `LICENSING.md` still applies.
