# Estimates, BOQ files, money and the workbook

Notes for coding agents, moved out of `CLAUDE.md`. The rules there come first.

## Estimates of several blocks

- estimates of several blocks (M7a-1, command line):
  - `Estimate` (`model/estimate.py`: `info`, `blocks`, each with a `model` file or an app
    `project`; block ids make sheet names, unique ignoring case);
  - `run_estimate` (`takeoff/estimate.py`): each block's own takeoff, then each BOQ code's
    rounded block totals added up (`EstimateResult`). Blocks whose rule sets are not
    `RuleSet.same_rules` give `BLOCK_RULESETS_DIFFER` (ERROR, every total NEEDS_REVIEW; a rule
    block one of the two lacks, written before it existed, is left out: by it that block
    measures nothing, MISSING_INFO); an
    item in two units gives `BLOCK_ITEM_UNIT_DIFFERS` (ERROR, no total); another description
    gives `BLOCK_ITEM_DESCRIPTION_DIFFERS`;
  - `write_estimate_workbook`: Summary and Abstract of all blocks (links to each block's total
    cell), each block's sheets as `<prefix> Measurement`, `<prefix> Abstract`, `<prefix> BBS`,
    `<prefix> Steel Abstract`, `<prefix> Schedules`, then Review and Trace with a Block column.
    `excel/names.py` keeps names within 31 characters (prefix 16, "~n" for clashes) and quotes
    them in formulas (`sheet_ref`); a single project's workbook keeps its bare names;
  - `buildmetric estimate` and `buildmetric check` of an estimate file;
    `examples/sample_estimate.yaml`.
- estimates in the app (M7a-2):
  - stored under `data/estimates/<eid>/` (`estimate.yaml`, `meta.json`, `audit.jsonl`,
    `exports/`), only when valid: `Estimate`, and every block an existing app `project` (a
    `model` path is never followed by the app);
  - routes `GET/POST /api/estimates`, `GET/PUT /api/estimates/{eid}` (each block's state:
    project found, model problems, rule set; sheet prefixes), `POST .../takeoff`,
    `GET .../export.xlsx`, `GET .../audit`. Each block is measured from its project (`_run`)
    with its stored review applied (`app/review.py:apply_block_reviews`, lapsed counts on
    `BlockResult.verifications_lapsed`), then combined by `takeoff/estimate.py:combine_blocks`;
    a block that cannot be measured (model incomplete, project missing) is a 422 naming it
    (`detail.blocks[id].problems`). The workbook's Trace gets each block's drawing locations;
    its Summary lists verified lines and lapsed verifications per block;
  - the frontend's **Blocks** and **Abstract** tabs (`#/e/<eid>/blocks|abstract`), a
    **New estimate** panel and an **Estimates** list on the home page; a block's total opens
    that block's takeoff. The app has no project delete: a project folder removed by hand
    shows as a missing block.

## Rates, charges and the agreement

- priced estimates (M7b-1, engine, command line and workbook; the app edits them, M7b-2):
  - `Estimate.agreement` (headings and items: code, description, unit, `qty`, `rate`),
    `extra_items` (`rate`, `rate_source`, `approval`, `reference`) and `charges` (ordered lists
    `agreement` and `extra`: `name`, `percent`, `base: total | running`, `citation`; never a
    key `on`, which YAML reads as True). No percentage is in code or a rule set;
  - `RuleSet.amounts` (`AmountRules`: `item_decimals`, `charge_decimals`, `total_decimals`;
    preset 0.7.0: 2, 2, 0, cited). Optional: a 0.6.0 rule set still validates and measures
    alike (`same_rules(..., amounts=False)` groups blocks), but a priced estimate then gets
    `AMOUNT_RULES_MISSING` (ERROR) and no amount; blocks rounding money differently give
    `BLOCK_AMOUNT_RULES_DIFFER`;
  - `takeoff/amounts.py` (`price_estimate`, from `combine_blocks` when `Estimate.priced`):
    `ROUND(qty x rate)`, charges `ROUND(base x percent / 100)` in order, grand totals
    rounded; totals add the amounts known and are MISSING_INFO while one is missing. Issues:
    `RATE_MISSING`, `AGREEMENT_QTY_MISSING` (ERROR), `AGREEMENT_UNIT_DIFFERS`,
    `EXTRA_ITEM_UNIT_DIFFERS` (ERROR, never converted), `ITEM_NOT_IN_AGREEMENT` (ERROR, listed
    as unpriced), `AGREEMENT_ITEM_NOT_MEASURED`, `EXTRA_ITEM_NOT_MEASURED`,
    `EXTRA_RATE_SOURCE_MISSING`, `*_DESCRIPTION_DIFFERS` (WARNING). `EstimateResult.amounts`;
  - the workbook's priced Abstract ("Abstract of Cost": agreement qty, rate,
    `ROUND(E*F,2)`, block links, measured qty and amount, totals, charge rows with the
    percentage in the rate column, grand totals) and `Extra Items` sheet (after the Abstract);
    the Summary links the grand totals, the Review lists the amount rules;
    `examples/sample_estimate_priced.yaml`;
  - `Unit.QUINTAL` (BOQ import reads qtl, qntl, quintal); steel items stay MT or Kg
    (`STEEL_UNITS`, `by_steel_unit` raises on any other unit).
- the agreement in the app (M7b-2):
  - BOQ import reads `qty`, `rate`, `amount` as written (Decimal; `*_text` when not a number,
    never guessed), preferring agreement columns and never executed or revised ones, and each
    row's `heading`; a project's import still takes numbers, descriptions and units only;
  - `AgreementItem.review_note`: `AGREEMENT_REVIEW_NOTE` (WARNING), the item NEEDS_REVIEW
    until a person clears it; `takeoff/amounts.py:imported_amount` is what a file's amount is
    checked against;
  - `POST /api/estimates/{eid}/boq/import` (preview, then `apply` with row keys; a note where
    the file's amount is not ROUND(qty x rate) or a figure is not a number; opt-in `update` of
    matching items' qty and rate in place; negative figures not addable) and
    `POST .../agreement/seed` (the blocks' items, no qty or rate);
  - the **Agreement**, **Extra items** and **Charges** tabs and the Abstract's **Abstract of
    cost**. Figures stay strings in JS (the API sends Decimals as strings); the JS does no
    arithmetic on them, and every amount shown is the server's. The grand totals come first, and
    a table in `.table-wrap.whole` is not cut off in a box of its own: its headings and the last
    row of its `tfoot` (`table(..., { foot })`) stay in view.

## Baselines and changes

- baselines and changes (M7c-1):
  - `Baseline` (`model/changes.py`, frozen, strict): a takeoff's or an estimate's lines with a
    stable key (`takeoff/changes.py:line_keys`: block, item, level, source entities, group,
    form, bar diameter, manual and derived source, or the text when no entity; never the
    dimensions or quantity; `#n` for lines alike), quantities, statuses and item totals;
    `freeze` and `compare` (Decimal differences, pairing one to one, `verification_lapsed`
    for a VERIFIED line changed or removed, `VERIFICATION_LAPSED_SINCE_BASELINE`,
    `BASELINE_*` issues; unit-changed items suppress line differences). `app/review.py:fingerprint`
    is untouched;
  - the `Changes` sheet (`excel/changes.py`, before the Review) with links to the Measurement
    sheet and `=F-E`, `=SUM` formulas; CLI `baseline` and `--baseline`;
  - the app stores baselines under `baselines/` of a project or an estimate, written once and
    never changed; routes `.../baselines`, `.../baselines/{bid}/changes`,
    `export.xlsx?baseline=`; the **Changes** tab (projects and estimates) with **Check again**.

## Progress, deviation and materials

- progress and deviation statements (M7d):
  - `Estimate.original` (`OriginalItem`), `Estimate.progress` (`ProgressBill`: chronological,
    cumulative per BOQ item, non-negative), and `Estimate.adjustments` (`Adjustment`: signed
    lump sums in Section C); `Estimate.has_deviation`;
  - `takeoff/deviation.py:deviate_estimate` (Decimal only; wired into `combine_blocks`): saving
    `MAX(agreement - revised, 0)` and excess `MAX(revised - agreement, 0)` against agreement
    qty; omitted items in a submitted RA bill count as 0 executed; negative `to_be_done` kept on
    over-execution (`WORK_DONE_EXCEEDS_REVISED`); `PROGRESS_UNKNOWN_ITEM`,
    `PROGRESS_CUMULATIVE_DECREASED`, `ORIGINAL_UNKNOWN_ITEM`, `ORIGINAL_MISSING`; Section A & B
    ordered charge chains reused from `amounts.py`, Section C adjustments and comparative `%`s;
  - `excel/deviation.py`: **Comparative Statement** and **Revised Abstract** sheets (only when
    `result.deviation` exists, leaving existing workbooks unchanged; live `=MAX(...,0)`,
    `=ROUND(...)`, `=SUM(...)` and cross-sheet links with cached values; linked into
    `Summary`); `cli.py:_print_deviation`;
  - `boq.py` `mode="original"` (prefers Original T.S. / Sanction columns, ignores agreement,
    work-done and revised columns); `POST /api/estimates/{eid}/original/import`, `deviation` in
    estimate takeoff JSON; **Progress** and **Deviation** tabs in the app (all numbers computed
    by the server).

  - **Materials** tab (`materials`, `consumption`) and `POST /api/estimates/{eid}/takeoff`:
    - `MaterialSpec` (`model/estimate.py`: `id`, `name`, `unit`, optional paired `display_unit` /
      `divisor`, `decimals`, `display_decimals`, `citation`) and `ConsumptionRule` (`code`, optional
      expected `unit`, non-negative `coefficients` per material id, `citation`, `review_note`);
    - `takeoff/consumption.py:consume_estimate` (Decimal only; zero default coefficients; uncited
      sources or `review_note` flag `NEEDS_REVIEW`; `CONSUMPTION_UNIT_MISMATCH` refuses
      multiplying); `excel/consumption.py` writes **Materials Consumption** sheet (combined +
      per-block tables linking Measurement cells and `=ROUND(qty*coeff, dec)` / `=SUM(...)` /
      reporting-unit conversion, linked to `Summary`); `cli.py:_print_consumption`; UI
      **Materials** tab (all calculations on server).

## Running account bills and deviation limits

- Running account bills and deviation limits (December 2026, after the first meeting with a billing
  engineer; no measured quantity changed):
  - `takeoff/running_bill.py` (`running_bill`, from `combine_blocks` when priced with
    `Estimate.progress`) makes the statement of the latest bill, `EstimateResult.running_bill`, in the
    order of CPWA Form 26 (Central Public Works Account Code, paras 10.2.12, 10.2.14; to the rupee,
    para 10.2.17 Note 1): part I (up to date, up to the bill before, since: always a difference), and
    the memorandum of payments 1 to 8(c). Its inputs: `Estimate.recoveries` (`Recovery`: percent, base
    `items | gross`, head `withheld | this_work | other`, `limit_percent`, citation) and, per
    `ProgressBill`, `first`, `advance_payments`, `secured_advances`, `recoveries` (signed sums) and
    `as_passed`. No percentage is in code. What was paid before the first recorded bill is None, never
    0, unless that bill is `first` or a bill before is `as_passed`;
  - issues: `BILL_PREVIOUS_UNKNOWN` (ERROR; INFO while nothing of a payment is entered, a bill being
    recorded for the comparison alone), `RECOVERY_LIMIT_UNKNOWN`, `RECOVERY_BEFORE_UNKNOWN` (ERROR),
    `BILL_PASSED_DIFFERS`, `BILL_NO_RECOVERIES`, `BILL_LEAVES_OUT_ADJUSTMENTS` (WARNING);
  - `Estimate.deviation_limits` (`DeviationLimit`: percent, items or every other, citation; the
    contract's own, CPWD GCC clause 12.2): `EstimateDeviation.beyond_limits`,
    `DEVIATION_LIMIT_EXCEEDED` (WARNING), `DEVIATION_LIMIT_NOT_GIVEN` (INFO);
  - `excel/running_bill.py` (**RA Bill** sheet after the Revised Abstract, `ProfileSheets.running_bill`),
    quantities to date linked to the Revised Abstract (`RevisedRefs`), a block of the quantities beyond
    their limit on the Comparative Statement; `words.py:rupees_in_words`; `js/running-bill.js`;
    `tests/test_running_bill.py`. `examples/sample_estimate_priced.yaml` has two bills;
  - units of services items: `Set`, `Pair`, `Point`, `Lot`, `Job`, `LS`, `Litre`, `Hour`, `Day`, `kWp`,
    `1000 Nos` (`Unit`, `boq._UNITS`, `UNITS` and `UNIT_WORDS` of the frontend: the same words).

## Workbook templates and readiness

- Template profiles (M7f): `excel/profile.py` (`TemplateProfile`, `ProfileLabels`,
  `ProfileSheets`, `list_profiles`, `load_profile`) + YAML presets under `excel/presets/`
  (`buildmetric_pwd_default` default & `CONFIRMED`, preserving existing workbooks identically;
  `pwd_signoff_lakh` `DRAFT_UNCONFIRMED` with Indian lakh/crore grouping, `INR` headers,
  `Sr. No. / Item No. / Particulars`, level code prefixes, header lines, and sign-off footers);
  `names.py` (`SheetNames.from_sheets`), `styles.py` (`apply_print_setup`, `write_signoff_footer`,
  custom colours/fonts/lakh number format), threaded cleanly through `writer.py`, `changes.py`,
  `deviation.py`, and `consumption.py` (all cross-sheet links via `sheet_ref(...)`); CLI
  `buildmetric profiles` and `--profile` on `takeoff`/`estimate`; API `GET /api/profiles` and
  `?profile=` on `/export.xlsx` (restricted to packaged presets); UI template picker beside
  Excel export buttons.
- Demo kit and workbook clarity (M12b):
- `excel/readiness.py` (`Readiness`, `takeoff_readiness`, `estimate_readiness`), counted from
  the takeoff alone: lines with a quantity not VERIFIED, NEEDS_REVIEW, MISSING_INFO/UNSUPPORTED,
  ERROR issues, rule sets not CONFIRMED (and an estimate's priced rows with a review note or an
  agreement figure not settled). A draft gets a page header on every sheet
  (`DRAFT: n of m line(s) not verified · ... · rule set <status>`, counts only, <= 255) and
  **Readiness** / **To issue** rows atop the Summary after the heading (A3 stays the rule-set
  warning); without one the Summary states facts only, never "verified" or "ready";
- `TemplateProfile.include_remarks_in_print` (default False): the Measurement sheet prints
  through Notes, landscape; else Sl. No. to Unit (`COL_UNIT`), portrait;

## BOQ files

- Drafting variants, BOQ files and speed (audit of December 2026, step 4; no rule or calculator
  changed):
  - `boq.py`: an item number is what its cell shows (`ShownNumber`: 13.1 shown as "13.10"), never
    rounded; `_number_column` passes over a column that only counts lines (`item1`) or is empty for
    the serial number; `_Items` puts the text of an item before its parts (`BoqRow.own`, `part_of`;
    13.4.1 of 13.4, `(a)` of 5.1 as 5.1(a)), keeps heads as `heading`, and names numbered lines that
    give no item; old `.xls` files are refused in plain words by their first bytes (no library reads
    them here). Imported items stay `not_measured`;
