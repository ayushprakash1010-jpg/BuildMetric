# BuildMetric: rules for coding agents

Design reference: `docs/BUILDMETRIC_TECHNICAL_PLAN.md` (v0.1); user guide: `docs/USER_GUIDE.md`.
Built:
- the takeoff engine and Excel output: flooring, skirting, wall plaster and paint, dado tiles,
  ceiling plaster and ceiling paint (with beam sides), external plaster, brickwork, and
  door/window shutters,
  frames and counts; one BOQ item can measure with several calculators (`also` parts);
- line forms beyond Nos x L x B x H (`LineForm`: perimeter, u_section, two_sides, frustum,
  circle_area, circumference), each with its own Excel formula; derived lines (L = another
  item's total, or one group's); line groups with subtotals; an item-wide `levels` selector;
  `rounding.round_at: line | item_total`;
- footings (M5a-2): a footing schedule (`footing_types`: pad, optional sloped top and pedestal,
  PCC bed) and `footings`, measured by `excavation`, `footing_pcc`, `footing_concrete` and
  `footing_formwork`; filling is a derived item. Example: `examples/sample_frame.yaml`;
- the frame (M5a-3): `column_types`/`columns`, `frame_beams` (distinct from the ceiling
  `beams`), `slabs` with openings, `lintels` rules over openings; concrete and formwork
  calculators per member (`takeoff/frame.py`), with the junction rules of the rule set
  (`concrete.column_height`, `concrete.beam_depth`, `formwork.beam_sides`,
  `formwork.ground_beam_soffit`) and the slab-opening thresholds;
- staircases (M5a-4): `staircases` (flights with exact inclined lengths, steps, landings),
  landing beams as frame beams with `landing`, edges in Rmt, `extra_height_areas`
  (`takeoff/stairs.py`); thresholds in `formwork.edge_rmt_max_mm`,
  `formwork.extra_height_above_mm` and `formwork.extra_height_stage_mm`;
- the bar bending schedule core (M6a-1, M6a-2): `bar_groups` (a shape from `BAR_SHAPES`,
  including `ring`, with explicit segments a..f or `from_member` dimensions derived from
  footings, columns, beams and slabs using `bbs.cover_mm`; a member or `members`; bars per
  member or spacing, laps, hooks), computed in `takeoff/bbs.py` into `TakeoffResult.bbs`
  (cutting and total lengths, metres, kg and MT by diameter) under `bbs`; `takeoff/checks.py`
  (`check_bbs`) flags stock-length exceedance, double-layer mats without chairs, unweighed
  diameters (`MISSING_INFO`) and indicative `kg/m3` steel ratios (`INFO`);
- the BBS sheet and steel items (M6b-1): the workbook's `BBS` sheet (only with bar groups,
  after the Abstract) has a row per bar group (a..f, hooks, bend deductions, laps, cutting
  and total lengths as formulas) and a column of metres per diameter (`IF`), with metres, kg
  (`ROUND(m x kg/m, bbs.kg_decimals)`) and MT for each level and for all; the `reinforcement`
  calculator (`MT` or `Kg`, `diameters` selector; `takeoff/reinforcement.py`) gives one line
  per diameter and level whose L links to that level's total on the BBS sheet
  (`BarSchedule.level_totals`, `MeasurementLine.bar_dia_mm`); `check_bbs` flags a diameter
  weighed by no reinforcement item or by two (`BAR_DIAMETER_NOT_BILLED`,
  `BAR_DIAMETER_BILLED_TWICE`); BOQ import reads `MT` as the metric tonne; bars have Trace rows;
  steel items round as `bbs.item_round_at` says (preset: `item_total`, lines unrounded), every
  other item as `rounding.round_at` (`RuleSet.line_places(calculator)`);
- the steel abstract (M6b-2): `takeoff/steel.py` (`steel_abstract`, `TakeoffResult.steel`)
  sets, for each diameter, the kilograms the BBS weighs against those the steel items' lines
  bill; `check_steel` warns `STEEL_NOT_RECONCILED` when a weighed diameter is billed other than
  as its levels weigh it. The workbook's `Steel Abstract` sheet (after the BBS sheet, only with
  steel items) links each diameter's metres, kg and MT to the BBS sheet, sums what the items
  bill with `SUMIFS` over the Measurement sheet's hidden diameter and unit columns (O, P), and
  shows the difference, then each steel item's total in MT. A private BBS benchmark (the
  reference's bar rows converted to bar groups) lives under `benchmarks/private/` only;
- a drawing reader for vector PDFs and DXF: schedule, tags, room labels, scale, title block, and
  walls / rooms / openings from geometry (junction squares counted once; openings also from
  door/window layers; piers beside window jambs set aside). Spaces open on a side are closed by
  edge-layer lines or boundary lines a person draws, and their open sides get no wall finish.
  One plan can be cropped out of a sheet of several (the schedule and title block are still read
  from the whole sheet). External faces are outlined from the plan (`geometry/exterior.py`).
  Edits a person makes on the drawing (name a space, mark it not a room or open to the sky,
  retag an opening `like` another type, remove or add openings and walls, draw a room) are
  stored with the drawing at page points and applied on every reading (`geometry/edits.py`);
  applying again keeps values set by hand on the entries read again. A PDF without layers is sorted by pen, dash pattern and shape
  (`unlayered.py`). Text drawn as lines (SHX) is found (`strokes.py`) and read only by a local
  OCR program, Tesseract, if installed (`ocr.py`); drawings never leave the computer.
  Structural drawings (`kind="structural"`, `--structural`, `M5b-1/M5b-2`) read
  footing, column, beam and slab schedules (`structural_schedule.py`, including transposed
  floor-range column schedules and feet-and-inches) and outlines/centrelines/panels
  (`geometry/structure.py`, with a wall-layer column square fallback, clear beam spans between
  columns, slab cut-outs and voids), drafting `footing_types`, `footings`, `column_types`,
  `columns`, `frame_beams` and `slabs` via `draft_structure.apply_structure` with
  schedule-vs-drawing conflicts marked `NEEDS_REVIEW` (`review_note`);
- reinforcement read from structural schedules (M6c-1): `drawing/rebar.py` parses bar notation
  (`4-16Ø`, `8Ø @ 150 C/C`, `2L-`, `%%c`, `#n` as n mm with a note on metric drawings only,
  zones and unread words as findings) into `BarCallout`s on schedule rows (split and two-tier
  bar headers, MAIN BARS / TIES rows by floor range); `drawing/draft_bars.py` drafts
  `bar_groups` for the members applied (by type, or the `mark` of frame beams and slabs), with
  unknowns None (`along`; laps and `from_member.bearing_mm` of column, beam and slab main bars)
  and a `review_note` on each; applied again, a person's values and cleared notes are kept and
  `USER_INPUT` groups untouched (`apply_structure(..., bars=True)`, CLI `--no-bars`);
- a local web app with:
  - review, verification and history;
  - two-way links between drawing shapes, model rows and takeoff lines;
  - **Structure** tab (`footing_types`, `footings`, `column_types`, `columns`, `frame_beams`,
    `slabs`, `staircases` + flights/landings, `extra_height_areas`, `lintels`) with explicit
    **Repeat columns to levels…** and structural drawing overlays/tools (`TagStructure`,
    `RemoveStructure`, `AddFooting`, `AddColumn`, `AddBeam`), a **Bars (n)** link last on
    each member row;
  - **Reinforcement** tab (M6c-2): members and their bar groups, a shape picker (10 SVG
    thumbnails) and a large sketch lettered a..f, `segments` or `from_member` editing,
    **Other direction** (a `USER_INPUT` copy along the other side), review-note clearing,
    totals by diameter and level, the steel abstract and bar issues, all as the server
    computes them (`POST /api/projects/{pid}/bbs`: `bbs`, `steel`, bar issues, and `problems`
    with a 200 while the model is incomplete; the takeoff summary has `bbs` and `steel` too),
    refreshed after each save (`state.afterSave`); two-way links with the Structure, Drawings
    (schedule **Bars** column, selected members) and Takeoff (**Bars** on steel lines, the
    **Bar bending schedule** panel) tabs; `BAR_SHAPES` in `js/reinforcement.js` is checked
    against the model's;
  - a scale set by hand;
  - BOQ import from every sheet, or the sheets chosen;
  - extra-line editors and bulk wall heights;
  - rule-set confirmation (an edited rule set has its own id and `based_on`);
  - a marked-up drawing PDF and a Trace sheet;
- an optional Gemini AI helper that only suggests (the AI engine, Phases 1-4, below);
- a benchmark comparison, whole items or one floor (`--floor GF`), and line by line
  (`--report out.md`);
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
- drawing revisions (M7c-2):
  - `drawing/draft.py:match_by_place` (shared with `drawing/draft_structure.py`: exact id,
    exact boxes, then unique bounding-box overlap `PLACE_OVERLAP_MIN` with thin-box padding
    `PLACE_MIN_EXTENT_PT`, strictly a reading tolerance in `drawing/`, not in `RuleSet`),
    carrying manual finishes, heights, materials, sill finishes and bar-group member links over
    when an entity shifts or resizes on a revision. Wall and external-face ids are numbered in
    reading order (`positional_ids`): such an id pairs only where the places agree, or where
    the boxes still touch and nothing else took either entry. References are renamed only in
    entries not read again (and in steps carried from an earlier face);
  - non-destructive revision archiving (`Store.revise_drawing`, `drawings/revisions/<did>/rN.*`,
    preserving sibling `file` shares, atomic validation before overwriting); `POST
    .../drawings/{did}/revision` (carries `level`, `kind`, `profile`, `scale`, `region`,
    `boundaries`, `edits`, and reports `lost_edits`), `GET .../revisions/{rev}[/file]`;
  - UI **Revision** panel in Drawings review (upload, note, carried summary, lost-edit warnings,
    archived downloads) and post-apply baseline diff link to **Changes**.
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
  - External faces with gables/steps and external painting (M7g-1):
    - `ExternalStep`, `ExternalGable`, `ExternalFace.paint_finish` / `steps` / `gables` /
      `gable_only` (`model/building.py`, strict mutual-exclusion and opening-uniqueness
      validation), `calculator: external_paint` in `FINISH_CALCULATORS` (`Sqm`);
    - `RuleSet.external_paint` (`ExternalPaintRules` extending `ExternalFinishRules` with
      `surface_factor > 0`, required, no default; the block is optional for pre-0.8.0 rule sets,
      which `same_rules` leaves out; preset `india_pwd_default`
      `0.8.0` sets flat `1.0` and mirrors `external_plaster` bands as a `DRAFT_UNCONFIRMED`
      starting point, never inventing unverified rough/corrugated coefficients or Part 15
      bands);
    - `takeoff/external.py` (`external_plaster` & `external_paint` sharing `_external_finish`:
      stepped wall lines + per-step or whole-face openings, `0.5 x base x height` gable peaks,
      `surface_factor` applied uniformly to `Nos` for Excel formula parity);
    - `takeoff/checks.py`: `FACE_STEPS_LENGTH_MISMATCH` and `FACE_NOT_MEASURED` on `paint_finish`;
      `drawing/draft.py`: `_KEPT_FIELDS["external_faces"]` carries `paint_finish`, `steps`,
      `gables`, `gable_only` across revisions & remaps `step["openings"]`;
    - Walls UI **Paint finish** column/bulk setter + **External face steps & gables** editor.
  - Elevation drawing reader proposals (M7g-2):
    - `geometry/models.py` (`ElevationDatum`, `ProposedStep`, `ProposedGable`, `ElevationGeometry`)
      and `drawing/pdf.py` (`SlopingLine` with directed endpoints preserved for gable roofs);
    - `geometry/elevation.py:read_elevation` reads datum labels (`GL`/`FFL`/`EAVE`/`RIDGE` with
      scaled height cross-check -> `NEEDS_REVIEW` on disagreement), uniform/stepped horizontal
      wall bays, and paired symmetric or `NEEDS_REVIEW` mono-pitch roof gables;
    - `DrawingKind` adds `"elevation"` (`drawing/extract.py`: `_suggest_kind` from elevation
      titles, `extract --elevation` in `cli.py`);
    - API `POST /api/projects/{pid}/drawings/{did}/elevation/apply` (`ApplyElevationProposal`)
      and viewer overlays (`.ov-elev-bay`, `.ov-elev-gable`, `.ov-elev-datum`) + **Elevation
      proposals (review before applying)** panel (proposals only — uploading/reading
      never overwrites `external_faces` until explicitly applied). The request bodies are
      strict; a face the route creates is `USER_INPUT` (a person applied every value), so
      reading the level's plan again keeps it; a length is never guessed from unequal gables.
      Applied onto an existing face, the face keeps its evidence (the plan's boxes, by which a
      plan revision finds it); only a face created there, or one without evidence, gets the
      elevation's boxes.
  - Licences and notices (M10a): `LICENSE` (all rights reserved for now), `LICENSING.md` (local,
    networked and copied use against PyMuPDF's GNU AGPL v3), `THIRD_PARTY_LICENSES.md` generated by
    `src/buildmetric/licences/` (the reviewed licence of every package in `uv.lock`, built-in
    libraries, reasons for each non-permissive licence, the FSF's AGPL text), PEP 639 metadata in
    `pyproject.toml` (`Private :: Do Not Upload`), `GET /api/about` and the **About** page.
  - The storage seam (M10c): `app/objects.py` (`ObjectStore`: get, put atomic, create only if
    new, append, delete, delete_prefix, move, files, folders, `local_file`; strict keys that never
    leave the store; `LocalObjects` = the data folder's files as always, `MemoryObjects` for
    tests) under `app/store.py` (`Store(data)` or `Store(docs=..., blobs=...)`: drawings, readings,
    renders, revision archives and exports go to `blobs`, records to `docs`, by `_BLOB_KEY`).
    Routes take bytes from the store (`drawing_bytes`, `revision_bytes`, `render`,
    `save_export`) or a file for a `with` block (`drawing_file`), never a path; the data folder's
    layout is unchanged. `BUILDMETRIC_TEST_STORE=memory` runs the tests on memory stores.
  - Sign-in, sessions and roles (M10e), off unless `serve --auth` / `BUILDMETRIC_AUTH=required`
    (`app/auth.py`, standard library only):
    - scrypt hashes (N=2^15, r=8, p=3; salt and setting stored); a random session token in an
      `HttpOnly`, `SameSite=Lax` cookie whose SHA-256 alone is stored; 12 h idle, 7 days at most;
      failed sign-ins throttled. Kept in `docs` under `auth/` (users, sessions, access, audit);
    - `Guard` in both modes: Host allowlist, cross-site requests that change something refused
      (Origin / Sec-Fetch-Site / Referer), this computer only with sign-in off, a session for
      every `/api` route but the public ones (`auth.PUBLIC_PATHS`);
    - roles owner, estimator, reviewer (`auth.PERMISSIONS`); every route declares `need(action)`
      (a test fails otherwise). Others see only projects and estimates given (`auth/access/`),
      one not given answers 404 as a missing one, an estimate needs every block's project
      (else a 403 naming none);
    - attribution: `by` on audit lines (`store.ACTOR`), verifications (`review.record(by=)`, not
      in the fingerprint) and `Baseline.created_by`; the typed rule-set "confirmed by" stays;
    - `serve` refuses sign-in without an owner, another computer's address without sign-in, and
      `0.0.0.0` without `--allowed-host`; `buildmetric user add|list|passwd|role|disable|enable|
      grant|revoke`; the app's sign-in screen, Account, Sign out and **Users** (owners).
    The tests take Starlette's test client as this computer and hash cheaply (`conftest.py`).
  - Hosted stores (M10d), optional (`uv sync --extra hosted`: pg8000, boto3; imported only by
    `app/hosted.py`; `licences.HOSTED`):
    - key rules in `objects.py` for every store: audit logs (`APPEND_ONLY`) only appended,
      baselines (`CREATE_ONLY`) only created, `delete_prefix` refuses either (`KeyRuleError`);
      a merged autosave appends a `"merge": true` line that `Store._log` folds as the old
      rewrite did (never rewrite a log line);
    - `PostgresObjects` (schema v1: `bm_objects`, `bm_lines` one row per append, `bm_schema`;
      CHECK constraints and triggers refusing changes to lines and baselines; owner and app roles,
      or one role, where the triggers still refuse; PostgreSQL 14+; TLS checked unless
      `sslmode=disable`) and `S3Objects` (path-style, `If-None-Match` create, `If-Match` append);
    - settings `BUILDMETRIC_STORE=hosted` (`--store hosted` on `serve`, `user`),
      `BUILDMETRIC_DATABASE_URL`, `_ADMIN_URL`, `_SCHEMA`, `BUILDMETRIC_S3_ENDPOINT`, `_BUCKET`,
      `_ACCESS_KEY_ID`, `_SECRET_ACCESS_KEY`, `_REGION`, `_PREFIX`;
    - `buildmetric storage init|check|migrate|export` (`app/transfer.py`: copies only into an
      empty store or `--resume`, never sessions or `settings.json`, every object checked by size
      and SHA-256, a manifest in `migrations/`; migrate copies nothing without `--yes`);
    - `deploy/hosted-test/` (Compose: PostgreSQL 17, SeaweedFS; synthetic `test.env`);
      `BUILDMETRIC_TEST_STORE=hosted` runs the tests on it (`tests/hosted_env.py`).
  - Hosting & deployment kit (M10f):
    - app hardening: `BUILDMETRIC_BOOTSTRAP_OWNER` (`_PASSWORD`, `_PASSWORD_FILE`, active-owner
      idempotency & non-owner refusal, a password containing `REPLACE` refused as the published
      example's placeholder, audit `"(bootstrap)"`), `BUILDMETRIC_DEMO_BANNER`
      (plain text across sign-in & drawing upload), `BUILDMETRIC_AI=off`,
      `BUILDMETRIC_SOURCE_URL` (refused by `serve` and `doctor` unless http(s)),
      `BUILDMETRIC_MAX_UPLOAD_MB` ASGI limit (`BodyLimitMiddleware`: 413 from `Content-Length`
      before parsing, or once a streamed body passes the limit, then also a 413 through FastAPI),
      `SecurityAndLogMiddleware` (CSP `script-src 'self'` + `style-src-attr 'unsafe-inline'` +
      `img-src 'self' data:`, `nosniff`, `DENY`, `no-referrer`, HTTPS-only HSTS; clean JSON
      request logs), `/healthz` (process-only) and `/readyz` (bare 503 on store failure), `PORT`
      env fallback, `.trycloudflare.com` DNS-label suffix hosts, `-pooler` DB URL warning;
    - container kit: two-stage `Dockerfile` (pinned `python:3.12-slim-bookworm` + `uv:0.11.16`,
      regenerates Linux `THIRD_PARTY_LICENSES.md`, `ARG INSTALL_OCR=0`, non-root UID 10001,
      `/healthz` healthcheck), allow-list `.dockerignore`, and `deploy/demo/` (`compose.yaml` with
      read-only rootfs, `/tmp` tmpfs, dropped caps, no published app port, pinned
      `cloudflared:2026.3.0` quick & named tunnel profiles; placeholder `.env.example` with the
      bootstrap password left blank; `README.md` for Neon + R2 + Render/Koyeb).
  - Backups, stored-schema migrations and diagnostics (M10g):
    - `model/migrations.py`: `CURRENT_MODEL_SCHEMA = "0.1"`, `CURRENT_ESTIMATE_SCHEMA = "0.1"`,
      `SchemaVersionError` (refuses newer/unknown `schema_version` across `inputs.py`, `store.py`,
      `api.py` HTTP 400, and archive preflight); `upgrade_model_data` / `upgrade_estimate_data`
      stamp a missing or `"0.0"` version `"0.1"` and change nothing else (a `null` list stays
      `null` and validation refuses it); `Store.check_schemas()` & `Store.upgrade_schemas()`
      (checks every item first and writes nothing if one fails, then writes them one by one,
      snapshotting each project and logging audit lines);
    - `app/backup.py`: `buildmetric-backup-v1` single-file `.zip` backup and verified restore
      across local folders and PostgreSQL + S3 (`--project`/`--estimate` selective or full store,
      excludes `auth/sessions/` & `settings.json`, blocks zip-slip & duplicate/unlisted entries,
      checks sizes & SHA-256 on create and restore, verifies restored bytes & Postgres `digest()`;
      a full backup holds the accounts, password hashes included: keep it private);
    - CLI `buildmetric storage backup|restore|upgrade-schemas` and `buildmetric doctor` (`--json`;
      reads `BUILDMETRIC_AUTH` as `serve` does, reports runtime settings `serve` would refuse),
      plus `BuildMetric.bat` (`uv run` first, else `.venv` as it is; `BUILDMETRIC_DATA`; `doctor`
      with its exit code; no `( )` blocks, so any folder name works; CRLF line ends).
  - Optional external DWG converters (M10h):
    - `drawing/dwg.py`: local-only optional subprocess support for ODA File Converter and GNU
      LibreDWG (`dwg2dxf`) via `BUILDMETRIC_DWG_CONVERTER` (neither binary bundled; zero network
      imports; checks `AC10xx` binary DWG magic header before spawning a subprocess; uses fixed
      temp filenames in an isolated `TemporaryDirectory`; feeds DXF through `drawing/dxf.py`);
    - wired into CLI `extract`, `doctor`, API drawing upload/revision/copy, the frontend
      (`accept=".pdf,.dxf,.dwg"` + `DWG` badge), and `licences.EXTERNAL` (`Tesseract OCR` first,
      followed by ODA File Converter and GNU LibreDWG).
  - Assisted raster / scanned drawings & on-demand local crop OCR (M10i):
    - `drawing/raster.py`: validates PNG/JPEG/TIFF magic bytes, refuses more than
      `MAX_RASTER_PIXELS` real pixels (all frames, read from the headers by `image_pixels` before
      anything is decoded; the page size alone is pixels x 72 / DPI) and
      wraps images losslessly into 1-page PDFs via PyMuPDF; `DrawingExtraction.is_raster` detects
      image-only scanned pages cleanly (`images > 0`, `spans == 0`, `vector_lines == 0`);
    - `drawing/extract.py`: allows calibrated `AddRoom`/`AddWall`/`AddOpening` and structural
      draw edits on raster scans without CAD wall layers; never auto-measures from scans;
    - `drawing/ocr.py`: `read_crop` & `TesseractReader.read_region` run local Tesseract OCR on
      user-cropped page boxes (~300 DPI grayscale), flag `< 80%` confidence, and return room/schedule
      **proposals only** via `POST /api/projects/{pid}/drawings/{did}/ocr` (`need("project.edit")`);
    - UI: accepts scanned images, shows `scan` pill, offers the draw tools where walls
      or structure were read, or on a calibrated non-elevation scan (`ex.is_raster`) only, adds
      `ocr` crop tool + `Crop OCR proposals` review panel.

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
  - `buildmetric/samples/` (packaged, so wheels and containers have it): `plan.py`
    (`sample_plan_pdf`, a deterministic layered 1:100 plan), `sample_project.yaml` (heights,
    finishes by room name, BOQ items) and byte copies of `examples/` hostel, annexe, frame and
    priced estimate (a test keeps them alike); `app/samples.py` (`create_sample_project`: a
    project, the plan uploaded, read and applied by `reading.apply_drawing`, the route's code,
    then completed; `create_sample_estimate`: a project per block, the blocks' `model` replaced
    by `project`); routes `POST /api/samples/project` (`project.create`) and
    `POST /api/samples/estimate` (`estimate.create`), each given to its maker (`give`);
  - Home: **How it works** (4 steps, open while empty, folded after), **Sample data** with
    **Load sample project** (opens its Takeoff) and **Load sample estimate** (its Blocks), and
    empty states that name the next action.
- AI accuracy and workflow fixes (M12c; no new request, no rule or calculator changed):
  - notes: the AI gives a length as printed with its unit (`mm`, `cm`, `m`, `ft-in`) and the
    quote; `ai/checks.py:check_quote(value, unit, quote, text)` finds it in the quote
    (`lengths`: feet-and-inches first, then metric) and converts to whole mm by code
    (`note_length`, ROUND_HALF_UP, 25.4 mm an inch); the same length in another unit is no
    conflict; a figure with no unit is read as mm with a note;
  - BOQ words: `checks.calculators_by_words` (every member a combined CPWD item names, the main
    one first; `_EXCLUDED` words stripped; floor PCC names none), `check_item(..., also=)` counts
    the parts; `checks.item_words` (code only: `also` parts, "up to / above plinth", bar
    `diameters` from a list of IS 1786 sizes, `per_leaf`, `frame_mm`) filled into Prepare's BOQ
    proposals (`readers/boq.py:_from_words`, levels by id or name) and kept in the review note;
  - `ai/client.py:next_pacific_midnight`: a 429 daily limit without a wait waits until midnight
    in America/Los_Angeles (zoneinfo, else the US DST rule in code: no tzdata dependency);
  - Check fixes: `checker.Fix` on findings (apply a drawing again or to the level its title
    block names; switch an item to the calculator its words name, never one needing a finish or
    selector; a sill's finish from the BOQ's flooring finishes; open the rule set), done only by
    `POST .../check/fix` (`app/fixes.py`, `project.edit`; the checker still only reads);
    `reading.apply_again` (as applied before; `applied` records a structural drawing's
    `columns_level` and `bars`; its own entries replaced, another drawing's never; a 409 where a
    person has to decide, `needs_asking`), also `ApplyDrawing.again` for Prepare's **Accept and
    apply to <level>**.
- UX simplification, feedback and undo (M13; no route but `?undo=` added, nothing measured):
  - the project's 14 tabs in four stages and More (`STAGES` in `js/constants.js`,
    `#tabs a[data-stage]` and `#subtabs a[data-tab]` in `index.html`;
    `tests/test_frontend_m13.py` keeps them alike):
    Drawings; BOQ (BOQ items, Prepare (AI)); Model (Levels & heights, Rooms, Openings,
    Walls, Structure, Reinforcement); Takeoff & Check; More (Project settings, Changes, History). `#/p/<id>/<tab>`
    addresses are unchanged; a stage link opens its tab last open (`state.stageTab`); the
    browser tests open tabs with `test_e2e.open_tab`;
  - no `alert()`, `confirm()` or `prompt()` (a test fails on one): `toast(message, kind)` and
    `toastError` (`#toasts`; an error is also `console.error`, so the browser tests still fail on
    one), `ask(message, {yes, danger, input})` asked beside the button pressed (else `#asks`),
    Escape or a new question answers no; `test_e2e.answer(page)` answers it;
  - **Finishes by room name** on the Rooms tab (`finishGrid`): room names by `ROOM_CALCULATORS`;
    grey proposals from the consultant memory (`GET .../memory` recalls, accepted through
    `POST .../memory/decide`) or else the AI (`POST .../ai/finishes`), accepted a column at a
    time, only into empty cells, with a review note; a value set is never replaced (the AI
    suggestions panel no longer overwrites a room's finishes either);
  - **Undo last change** (`#undo-button`, `project.edit`): restores History's newest version
    through `POST .../history/{hid}/restore?undo=true` (audited `undo: back to version …`; the
    model before is kept, so undo again brings it back; verifications lapse as after a restore).
- Drawing reading accuracy (M14; reading only, nothing measured, no AI request):
  - DXF: inserts of external references not bound are named (`DxfConversion.xrefs`, `_is_xref`
    in `_walk`; the note "N external references not bound: bind them in CAD and export again",
    finding `DXF_XREFS_NOT_BOUND`), never dropped silently; paper space layouts give their text
    only (`_paper_title`: TEXT, MTEXT, attributes; never their lines), read into
    `DxfConversion.title_block` / `title_layout` and filling the fields the page lacks
    (`extract_drawing(paper_title=)`, `reading.extract_with_entry`, the revision route, CLI).
    Rotated DXF text is drawn counter-clockwise as in CAD (`morph` with `Matrix(angle)`; it was
    turned the wrong way);
  - plans drawn at an angle (`drawing/rotation.py`): `dominant_angle` (wall-layer lines mostly
    sloping, 60% of that length within 0.5 degrees of one angle mod 90; square plans and wings at
    several angles untouched, the latter with a finding to crop one angle per crop);
    `pdf.read_page(turn=)` reads every path point and text centre turned (`turn_matrix`, lines
    within 0.05 degrees snapped square); `extract._read_turned` runs the unchanged `read_floor`
    in the frame (labels read along the plan or as drawn, whichever names more; lines, points
    and edits turned in; a removed wall's page box matched to its frame box), then
    `Frame.geometry_back`: polygons and rings exact, boxes round the turned shapes,
    `WallGeom.outline` / `OpeningGeom.outline` (drawn by the overlay), `FloorGeometry.turn_deg`,
    no grid. The new fields are `exclude_if` None, so square readings keep their fingerprint;
  - `checker._wall_columns` (`WALL_COLUMN_OVERLAP`, a `check`): walls and columns of one level
    whose evidence boxes overlap by `OVERLAP_MIN_MM` along and across the wall, the drawings set
    over one another by a shared page or `GRID_MIN_COMMON` grid lines per direction agreeing
    within `GRID_AGREE_MM` (`_set_over`); the deduction line's dimensions are proposed in the
    finding, never added; pairs that cannot be set over one another are in `not_checked`.
  - Not read, waiting on sample drawings (no heuristics): staircases, lintels, chajjas,
    parapets, L-/T-shaped columns, shear walls.
- Takeoff calculators, `same_as`, unit-changing derived lines and lifts (M15; preset 0.9.0, every
  existing rule unchanged, so earlier takeoffs measure alike):
  - `ceiling_paint` (`ROOM_CALCULATORS`, Sqm): `takeoff/ceiling.py` for both ceiling items, each
    reading its own block (`RULE_BLOCK`: `ceiling`, `ceiling_paint`); `RuleSet.ceiling_paint`
    (`CeilingRules`, optional, so `same_rules` leaves it out of older rule sets; preset a DRAFT
    mirror of the plaster's beam sides, cited "confirm with engineer"); `BEAM_NOT_MEASURED` /
    `BEAM_SIDES_NOT_MEASURED` know it; words in `ai/checks._BY_WORDS` (after `wall_paint`, so
    "walls and ceilings" stays wall paint), `ai/tasks` guide, the frontend's lists and a typical item;
  - `same_as` (calculator and `BoqItem.same_as`): the source item's result lines copied by
    `LineFactory.same` (quantity worked out again at the item's places, note "As item X.",
    its own `levels`, extra and derived lines); `model/building.item_sources` gives
    `_in_dependency_order` and `_derivation_cycle` both dependencies; refused: unknown, itself,
    another unit, a reinforcement source, `also` parts, `same_as` on another calculator; no
    finish, so never `ITEMS_OVERLAP`; `checker._measured_by` follows the chain for the words
    check; `fixes._ONLY` drops it on a switch; the BOQ tab's **Same as** column;
  - `DerivedLine.thickness_mm` (B of the line, `mm_to_m`, through `line_quantity`), only for
    `DERIVED_UNIT_CHANGES` (Sqm -> Cum, Rmt -> Sqm) and required for them; the workbook writes
    it as B (`PRODUCT(D:G)`); the derived-lines editor's **Thickness (mm)**. Floor PCC,
    filling, anti-termite, DPC and roof waterproofing are documented as derived or manual items
    (no `floor_pcc` calculator; floor PCC words still name none); parapets, chajjas, railings and
    strip footings stay extra or manual lines (their junction rules await the engineer);
  - `ExcavationRules.lift_stage_mm` (default None, no rule, the preset leaves it out with the
    CPWD note in a comment): `footings.lifts` splits each depth from the ground down, the last
    the rest, lines `..., lift n (a to b m)` in `lift_group(n)` ("Footings, lift n") with rule
    ref `excavation.lift_stage_mm`, for extra-for-lift items derived by group;
  - no second template profile (waits for a real department sheet). Tests:
    `tests/test_m15_takeoff.py`.
- Copilot bulk changes, the declared key tier and hosted AI settings (M16; nothing measured):
  - `set_where` (`ai/copilot.py`: `Change.where` (`Where`, at most 3), `matched`, `entries`
    (`BulkEntry`: target, before, text), `skipped`; `keyed()` unchanged for single changes): the AI
    gives the filter, never the list; `app/copilot.py:StoreDesk._set_where` checks the collection
    and the filter's fields, expands it by code (`select`, the list lookup's `_matches`), refuses
    none found or more than `MAX_BULK` (200), checks each entry as `_set` does (those that cannot
    change are `skipped`); `apply_changes` → `_apply_where`, all or nothing: refused when the filter
    now selects other entries or an entry's value changed, else every entry with its own
    `review_note` (`_bulk_note`). The drawer's preview (`bulkPreview`, **Apply to all N**);
    `tests/test_copilot_bulk.py`;
  - `AISettings.tier` (`free` default | `paid`, the owner's statement: BuildMetric cannot see
    Google's billing) and `requests_per_minute` (paid only; `pace()`: free always 8, paid as set,
    else `BUILDMETRIC_AI_REQUESTS_PER_MINUTE`, else 60; `BUILDMETRIC_AI_TIER` when none saved);
    `client.pacer_for` (one `Pacer` per pace in the process), `GeminiClient(tier=)` (the
    Pacific-midnight wait kept); the model unchanged;
  - the client-data gate: `Store.client_data` / `set_client_data` (`meta["client_data"]`
    {at, by}, audited; not marked by default), `PUT .../ai/client-data` (`project.ai_consent`);
    `gateway.blocked(client_data, tier)` → `ClientDataOnFreeTier` (a `NotAllowed`) in
    `Gateway.ask` before the cache and the client (`Book.client_data()`), and a 403 in
    `Context.gateway`; `ai_view`, the copilot view and `/api/info` (`ai_tier`) show it; estimates skip
    such blocks; the Prepare tab's checkbox; `tests/test_ai_tier.py`;
  - hosted stores (`create_app(hosted=)`, else `BUILDMETRIC_STORE=hosted`): the AI settings come
    from the environment only (`settings.json` not read), `PUT /api/settings` is a 409
    (`HOSTED_SETTINGS`), `GET` gives `saved_here: false` and `hosted_notice`, shown on Settings in
    place of the key form.
- The code split (M17; nothing a person or a client of the API sees changed):
  - `app/api.py` (M17a) puts the app together: options, middleware, the errors every route answers
    alike, the static files. The routes are in `app/routes/`, one module an area (`AREAS` in its
    `__init__.py`: system, projects, levels, samples, drawings, revisions, elevations, takeoff, settings,
    ai, check, copilot, memory, estimate_ai, estimates, agreement, auth), each with
    `register(app, ctx)`. Not `APIRouter`: this FastAPI nests an included router, so `app.routes`
    would no longer list its routes and the `need(action)` test would read nothing. `context.py`
    (`Context`: store, gate, accounts, `runs`, uploads, AI settings, `client`, `gateway`; `by`) is
    what the areas share of one app, `common.py` the helpers several use. A new area goes into
    `AREAS`; `tests/test_guardrails.py` reads every module of `routes/` (`_routes_source`) and
    fails on an area not registered or a route declared elsewhere;
  - `static/app.js` (M17b) only starts the page (`index.html` loads it as a module; it sets the
    listeners, calls `route()` and gives `window.state` for the browser tests). The code is in
    `static/js/`, native ES modules, still no build step: `constants`, `state` (the one state,
    changed in place), `dom` (`h`, `s`, `panel`, `table`), `api`, `saving` (autosave, undo,
    readiness), `messages` (`toast`, `ask`), `router`, `layout` (`render`), `links` (cross-links,
    `jumpButtons`, `openItem`), `tables` (`editTable`), then one module a tab or group of panels.
    Modules import one another both ways, so a module runs nothing when it is loaded, and a `let`
    (`renderSeq`, `modelSaves`) is written only where it is declared. `app/package.json` (not
    served, nothing to install) makes `node --check` read these files as modules: without it, it
    passes a broken one. It finds no missing import: `tests/test_frontend_modules.py` does (each
    import a real export, each name of another module imported, every module reached from `app.js`
    and served as a script). Tests reading the frontend go through `tests/frontend.py`
    (`scripts`, `constant`), never `app.js` alone;
  - `route()` waits for the server several times, and only the newest call goes on: every wait in it
    goes through `still(...)`, which stops a call once another page was asked for (its error is not
    shown either). A project or an estimate is taken all at once when its answer comes, so
    `state.pid` always names `state.model`; until then the one open stays open. `loadProject` and
    `reloadProject` read the open project again and return false, changing nothing, when it was
    left meanwhile: a caller that goes on with `state.model` or `state.meta` stops there.
- Drawings own what they gave (audit of December 2026, step 1):
  - applying a drawing replaces only the entries of the level read from that drawing: the
    evidence says whose each entry is (`reading.owners`; an elevation owns none), passed as
    `others` to `apply_extraction`, `apply_structure` and the bar groups (`draft.by_owner`). A
    sheet with nothing to place (schedules only) replaces nothing; a member barred from another
    drawing is not barred twice; bar groups of the drawing's other levels stay. An entry whose
    drawing is not recorded (deleted, or no evidence) is replaced once a person was asked. A
    direct call without `others` (CLI, tests) knows no owner and replaces as before;
  - the 409 (`draft.conflict_text`) says what is replaced and what stays, and that a new issue
    belongs on the same drawing as a revision; the Check tab finds one place of a level read from
    two drawings (`DRAWN_ON_TWO_DRAWINGS`: `_set_over` by page or grid lines, else entries
    written alike); `tests/test_drawing_ownership.py`.
  - every level a drawing was applied to is recorded with how it was applied there (`applied` the
    latest, `applied_also` the others; `reading.applications` also finds, by the evidence, those an
    older project did not record): the Check tab finds each level that is stale
    (`DRAWING_CHANGED_SINCE_APPLIED`, one a level) and applies it again as that level was;
  - applying never changes an opening type the model has: where a row of an applied drawing's
    schedule says another size, kind or sill, `SCHEDULE_SIZE_DIFFERS` says so until a person takes
    it (the fix `take_schedule_size`) or sets it aside; `tests/test_stale_levels.py`;
  - values changed by hand (`model/hand.py`): each entry read from a drawing keeps what it gave in
    `as_read` (`hand.FIELDS` by list; in the model, so it travels with the history and exports),
    written only by applying a drawing (`hand.record`, `renew`) and by `take_schedule_size`. A
    value that differs is by hand (`by_hand`): the Trace ("CAD_GEOMETRY [by hand: length_mm 5500
    (read 5700)]") and the tables' **Source** (`tables.js:source`, the same comparison) say so,
    and `hand.carry` keeps it when the drawing is applied again, with a review note where the
    drawing says something else than it did. Entries without `as_read` (older projects): kept
    while the reading is the one applied (`same_reading`), else the drawing's with a review note.
    A new field a drawing gives goes into `FIELDS`; a copy of an entry drops `as_read`;
    `tests/test_hand_values.py`.
- Silent quantities (audit of December 2026, step 2; no quantity changed):
  - `takeoff/checks.py` warns of what is left out while every line says CALCULATED (warnings, so
    Check findings with jumps; nothing is corrected): `OPENING_COUNT_MISMATCH` (a room, wall, face
    or step with a count whose openings, added up by type, do not share out evenly),
    `OPENING_NOT_ON_FACE` (an opening with a room on one side only, on no external face, where an
    external item measures one and its band is not `none`; one a level and type) and
    `FINISH_LEFT_OUT` (a room without a finish that most rooms of its level, or of its name, have;
    a dado by name only, no skirting asked of a room with a dado); `tests/test_silent_gaps.py`;
  - `takeoff/doubts.py:bar_doubts`: the bars of a member take the review notes of the member
    (footing, column, frame beam, slab), of its type and of the level whose height it takes, on
    the bar bending schedule (`takeoff/bbs.py`) and on the steel items weighing them, whether
    their lengths are typed or `from_member`; `REVIEW_NOTES_OPEN` counts types, beams, slabs and
    bar groups too;
  - a verification keeps the status and the notes the line had (`review.record`), and
    `apply_review` does not apply it to a NEEDS_REVIEW line with a note not among them (nor one
    recorded without notes, before this): the line stays NEEDS_REVIEW, says so in its notes and
    counts as lapsed. `fingerprint` is unchanged; a cleared note never ends a verification;
  - deleting a drawing that gave entries (`reading.given_by`) needs `DELETE ...?confirm=true` (a
    409 says how many, `reading.shares`; the app's question counts them too). Their evidence stays
    as it was, naming a drawing kept only in `meta["drawings_deleted"]` (id -> `title`, `at`;
    `Store.deleted_drawings`): nobody owns them and `Store.places` leaves them out, while the
    Check tab lists them (`DRAWING_DELETED`; entries of a drawing provenance with no known drawing
    are `DRAWING_NOT_RECORDED`) and the Trace says "(deleted since)";
  - each version in the history keeps beside it (`history/<hid>.json`) the evidence and how each
    drawing was applied then; `Store.restore_version` (restore and Undo) puts them back with the
    model, so a level whose application was undone is stale again. Readings and edits on drawings
    are not undone; older versions have no such file and restore the model only;
  - lintels in brickwork (preset 0.10.0): `brickwork.lintel_deduction` (`none` as supplied and as
    before, `clear_width` by IS 1200 (Part 3):1976 cl. 4.1.4 Note, `full_length` with bearings;
    None in older rule sets, measured and compared as `none`: `ruleset._ADDED_RULES`), waiting for
    the engineer. A line of its own per opening, within the wall's height, its size from the
    model's `lintels`; `LINTELS_NOT_DEDUCTED` (lintels entered, brickwork measured over them, until
    a CONFIRMED rule set states `none`) and `LINTEL_NOT_ENTERED`; `tests/test_brickwork_lintels.py`.
- Unfinished models (audit of December 2026, step 3; no measured quantity changed):
  - `calculator: not_measured` (any unit; every imported BOQ item; `building.unmapped`): one
    MISSING_INFO line, no quantity. What is not known is not 0: `ItemResult.total`,
    `level_totals`, `EstimateItem.block_totals`, material and steel totals are None when nothing
    is known (`engine._known`), the workbook writes "Not measured" (never a formula giving 0), a
    sum adds the figures known and says it is incomplete. One ERROR issue names all of them
    (`ITEMS_NOT_MEASURED`), the readiness counts them; the AI is never offered this calculator;
    `tests/test_not_measured.py`;
  - one unfinished row never stops the app's takeoff: `partial.py:measurable` checks each entry
    alone, then against the others (`building.reference_problems`, structured; the strict
    validation's messages are the same), and sets aside what is not finished (`Unfinished`; a
    level keeps what is right, a BOQ item waits as `not_measured`, a line of an item is left out
    alone, an opening without a type is measured as `NO_TAG`). `run_takeoff(partial=)`
    (`takeoff/unfinished.py`) puts a MISSING_INFO line in every item that would measure the row
    and one `ROW_NOT_FINISHED` ERROR for it; `Doubt`s make what it touches NEEDS_REVIEW
    (`doubts.py`). Nothing is filled in or guessed. `app/measure.py:take_off` uses it, so every
    route does; still refused: no level, no BOQ item, a key the model does not have, a list that
    is none, another schema. The command line stays strict. A new list of the model needs a name
    in `partial._NAMES` and its calculators in `takeoff/unfinished.py`; `tests/test_unfinished.py`
    blanks every field of the examples and fails on a changed total that says CALCULATED.
- First steps and dense tables (audit of December 2026, step 3; nothing measured changed):
  - no validator's words reach a person: `inputs.plain_message` words every kind of error ("not
    filled in", "must be a whole number, not '3.2m'"), `describe_errors` keeps the place in front
    (`rooms[1] R2 > name: ...`), which the banner shows as "Room 2 (R2), name: ..." with an **Open**
    button (`links.js:problemLine`); `tests/test_plain_words.py` blanks and mistypes every field;
  - levels have their own tab (**Levels & heights**, first in the Model stage); the guide asks for a
    height only when something is measured by it (`layout.js:heightsWanted`). The home page says
    where the projects are kept (`/api/info` `kept`: `here` | `hosted`) and what the AI is sent;
  - `tables.js:editTable`: a column with `detail` (true, or whether this row uses the field) is one
    of the row's further fields, opened below it by **More** (**Fill in**, open by itself, while a
    `required` one is missing) and said beside the button when set, so nothing set is hidden; a row
    is drawn again alone, never while a person types in it; `moveByKey` (Enter, Shift+Enter, up and
    down); options `[value, label, short]` show the short form when closed; `type: "long"` is a text
    of several lines. Every column needs a `width`: `test_the_dense_tables_are_readable_on_a_laptop`
    fails on a table that scrolls sideways or cuts a text off at 1280 or 1440 px, in this
    computer's font or in a wide one (Linux: DejaVu Sans). Calculators are
    chosen by name (`CALCULATOR_GROUPS`; `tests/test_frontend_tables.py` checks them against the
    model). A new row's id is `freeId`, never the count. Tests address a cell by `[data-col=key]`;
  - rows pasted from a spreadsheet (`opts.paste` of `editTable`: BOQ items, typed lines of items and
    rooms, rooms, walls, opening types; the button, or several cells pasted into one): `clipboard.js`
    reads them (columns by their headings, else by order and by what is in the cells; metres to mm
    by moving the decimal point in the text; units as `boq.py` has them), `paste.js` shows them
    first. Rows are only added, never written over; what is not understood is kept as written and
    marked; what no pasted column says (level, count, material) is shown as the same for every
    row, so a table's `paste.newRow` must not assume a value a person has not seen; one save with
    a reason, so Undo takes them out. `tests/test_paste_rows.py` (Node);
- Drafting variants, BOQ files and speed (audit of December 2026, step 4; no rule or calculator
  changed):
  - tags (`drawing/patterns.py`): `D-1` and `D1` are one tag (`tag_key`, `written_tag`), shown as the
    schedule writes it (`as_scheduled`); outside the schedule a hyphenated text is a tag only on a
    layer named for tags, or with a prefix of the schedule or D, W, V (LAB-2 stays a room name).
    Compare tags by `tag_key`, never as text;
  - rows for several (`drawing/groups.py`: `several_tags`): `C1,C4,C9`, `D1 & D2`, `C1 TO C4` are a
    row each, a cell wrapped over lines is joined; what cannot be split for certain is in the
    schedule's `unread` (finding, Check code `SCHEDULE_ROWS_NOT_READ`), never dropped;
  - metres: `scale.calibrate` takes `3.60` and `3.60 m` with the mm dimensions, and says how many
    were in metres; schedule sizes and sills go through `patterns.parse_length` (mm, metres, feet
    and inches, to whole mm);
  - DXF: text in a mirrored or turned block is set upright where CAD shows it (`dxf._readable`,
    `_restack`); units stated in the header that the dimensions, or the size of the plan, contradict
    are doubted by name (`extract._units_doubt`, `ScaleEstimate.doubt`, Check code
    `SCALE_UNITS_DOUBT`) and never changed; `ACAD_TABLE`, `MULTILEADER` and `MLINE` are drawn through
    ezdxf's `virtual_entities`, what is not drawn is named (`not_drawn`, Check code `DXF_NOT_DRAWN`);
  - `boq.py`: an item number is what its cell shows (`ShownNumber`: 13.1 shown as "13.10"), never
    rounded; `_number_column` passes over a column that only counts lines (`item1`) or is empty for
    the serial number; `_Items` puts the text of an item before its parts (`BoqRow.own`, `part_of`;
    13.4.1 of 13.4, `(a)` of 5.1 as 5.1(a)), keeps heads as `heading`, and names numbered lines that
    give no item; old `.xls` files are refused in plain words by their first bytes (no library reads
    them here). Imported items stay `not_measured`;
  - `yamlio.py` is the only place that reads or writes YAML (a test fails otherwise): LibYAML where
    PyYAML has it, and item numbers (`code`, `same_as`, `from_item`, the keys of a bill's
    `quantities`) as the file writes them: `code: 9.10` is "9.10". `load_stored` parses a stored file
    once for as long as its bytes are the same and gives each caller a copy; a number that comes as a
    float (JSON, Python) has lost its last zero already;
  - speed: `dxf.convert_dxf` sets what it has drawn aside every `_AT_ONCE` lines or texts and writes
    each to the page once (PyMuPDF appends to one text and reads the page through at every commit:
    never commit a shape per entity); `tests/test_dxf.py` counts the commits, `tests/test_yamlio.py`
    how often an edit parses the model. `tests/test_drafting_variants.py`, `tests/test_boq_layouts.py`.
- Safe saving, sign-in and CI (audit of December 2026, step 5; nothing measured changed):
  - whatever reads something of a project, changes it and writes it back does so within
    `Store.changing(pid)` (`changing_estimate(eid)`): one re-entrant lock a project, for `meta`, the
    model, the review and the evidence alike. It is held in one server process: the command line, or
    a second server on the same store, is not seen. `tests/test_simultaneous.py` (`meanwhile`: another
    change made at the very moment of a read) fails on a path without it; a new one goes there;
  - versions: `version_of(bytes)` of the model or the estimate comes with every answer that shows it
    (`common.stored_model`, `estimate_payload`), and a save names the one it was made from
    (`?version=`): `Stale`, a 409 with who, when and what differs, never a merge and never a silent
    replacement. A save that names none (scripts, tests) replaces as before. `js/conflict.js` shows the
    choice; `flush()` says whether it saved, and what starts an action of the server goes through
    `saveFirst()`; an answer that brings a model is taken by `takeModel(r, pid)` (`takeEstimate`), never
    assigned. `tests/test_two_tabs.py`;
  - `Accounts.sign_in` gives `(record, token)`: a password takes most of a second to check, so the
    account is read again and the session begun within the lock (`_as_checked`), as is a change of
    password: an account disabled or reset meanwhile stays so;
  - a statement of an estimate (Abstract, Deviation, Materials) is of the estimate saved:
    `state.estimateResult` is dropped when a save begins, and the tabs draw it through
    `estimate-forms.js:statement`;
  - a consultant's history (`LogLine.project`, `name`) never names a project in its words: `_log_view`
    does, for who may open it;
  - `yamlio.load` refuses aliases (`NotRead`: a YAML error and a ValueError, with the line), nesting
    beyond 100 and values that are no date or number; `stored=True`, for files of the store only, reads
    the aliases a file from before may have, up to ten times what it has written. `dump` writes none;
  - `PUT .../model?reason=` is a person's word: its audit action and its history are always "edit: ...".
    An action worded by the server never starts with text of a person;
  - CI (`.github/workflows/ci.yml`, `tests/test_ci.py`): every check below but the hosted and the
    container tests, on Ubuntu and Python 3.12, the container's, with the Dockerfile's uv and
    Playwright's Chromium (`BUILDMETRIC_TEST_BROWSER=required`: no browser fails, not skips). It only
    reads the repository; actions are named by commit.
- Floors alike and a level's id (audit of December 2026, step 6; nothing measured changed):
  - `model/floors.py:rename_level` renames a level in everything that names it (each `level` field, an
    item's `levels`, typed and derived lines, `repeats`), `app/floors.py` with it what is recorded of
    the drawings (`_RECORDED_LEVELS`: a new field of such a record that names a level goes there), as
    one change under the project's lock: `POST .../levels/rename` (first what goes with it, and how
    many verifications and which baselines name the old id; then `apply`). Entry ids, verifications,
    baselines and the history stay as they are. The Levels tab (`js/levels.js`) asks before a typed id,
    or a row deleted, does anything; `tests/test_level_rename.py` finds a new field naming a level;
  - a typical floor is **copied levels, never a multiplier**: `model/repeat.py:repeat_level` gives every
    floor entries of its own (`copy_of` names the source entry; review notes are copied, verifications
    never) and `Level.repeats` (`RepeatedFloor`: hashes of what the floor was then). Not copied:
    footings, ground beams, their bars, derived lines. An item of some levels takes the target too,
    unless another item that does not measure the source measures the same there (`selecting`);
  - `app/repeat.py` (`POST .../levels/repeat`: what is copied, then `apply`; a 409 where a target is
    not empty, unless `replace`) decides whose the copies are: a drawing all of whose entries on the
    source are copied is recorded on the target too (`applied_also`, `repeated_from`), so each floor is
    stale and is applied again by itself; copies of anything else are `USER_INPUT` without `as_read` or
    evidence. `reading.apply_again` of a copied floor renews the copies (`draft.Earlier.repeated`,
    `follow_ids`); a drawing of another floor leaves them beside its own (`copies_stay`);
  - a source floor changed later: `repeat.changed_since`, Check finding `FLOOR_CHANGED_SINCE_REPEATED`
    (changes read from the drawing are left to `DRAWING_CHANGED_SINCE_APPLIED`); the takeoff's
    `FLOORS_REPEATED` (INFO) and the Trace's `[copy of ...]` say it in the workbook. A new list of
    entries on a level goes into `floors.ON_LEVEL` and `repeat.PARTS`; `js/repeat.js`;
    `tests/test_repeat_floor.py`.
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
- The AI engine, Phase 1 (approved 2026-12-18, kept at zero cost: the free tier of
  `gemini-3.5-flash-lite`, no other model in the code):
  - `ai/client.py` (the only code that talks to the service: the Interactions API by `urllib`,
    `store: false`; one `Pacer` at 8 requests a minute; a busy service asked 3 times at most;
    `DailyLimit` never asked again, since failed requests count in the day's quota),
    `ai/gateway.py` (the only way a project's content is sent: the project's consent before each
    request, answers kept by the hash of the question, a log without content; it blanks the sums
    of money of every text itself, whoever asks), `ai/prices.py` (`looks_priced`: a page with a
    heading of a rate, price, cost or amount, or a sum of money, is never sent, nor are pages
    without text of their own among a file's other pages; `without_prices`: blank a text before
    cutting it short; both stop at RS1, a rolling shutter), `ai/proposals.py` (`Proposal`, `Step`, `Run`), `ai/checks.py`
    (verdicts `checked`, `read_once`, `conflict` decided by code, never by the model's
    confidence), `ai/pictures.py` (a plan sent twice, as drawn and with our labels; the answer
    names our shapes, never a position), `ai/readers/` (plan, schedule, notes, sheets, boq) and
    `ai/prepare.py`;
  - `app/prepare.py` (`StoreProject`, `StoreBook`, and `accept`: names and tags become drawing
    edits with a `review_note`, the rest model entries with one; a stale place is refused) and
    `app/jobs.py` (`Runs`: one worker thread, the run written after each step, `waiting` until
    `resume_at` on the daily limit or a busy service, resumed by a person after a restart; it
    writes only `projects/<pid>/ai/`);
  - routes `GET .../ai`, `PUT .../ai/consent` (`project.ai_consent`, owners only), `GET .../ai/plan`,
    `POST .../ai/prepare|resume|stop|decide`; the older suggestion routes need the consent too;
    the **Prepare (AI)** tab;
  - `review_note` on levels, opening types, rooms, openings, walls, external faces and BOQ items
    (`model/notes.py`; `takeoff/doubts.py` marks their lines NEEDS_REVIEW and never changes a
    quantity; `REVIEW_NOTES_OPEN`). A note that starts with `notes.FROM_DRAWING` is renewed by
    applying the drawing again, and stays cleared once a person cleared it;
  - tests use `tests/ai_fakes.py` (`FakeClient` as `app.state.ai_model`); none calls the service.
- The AI engine, Phase 2 (structural schedules, bars and scans; the same model and free tier):
  - `ai/readers/structure.py`: structural schedules the reader did not read in full (an unusual
    heading, rows with doubts), or could not see (a page without text, or 3+ unread stroke rows):
    found with our lettered grid (`ai/readers/tables.py`, `pictures.grid_picture`) and read twice
    from two pictures. The AI copies cells and bar notation as printed; BuildMetric parses them
    (`structural_schedule.row_from_cells`, `rebar.parse_reinforcement`) and checks them
    (`ai/checks.py`: the PDF's text on the row's line, `STRUCT_RANGES` (reading plausibility, not
    rules), IS 1786 sizes, members drawn with the mark within `SIZE_TOLERANCE_MM`, the model, the
    two readings, foot marks);
  - accepted rows are drawing state (`entry["ai_rows"]`, `TranscribedRow`, at most 500), parsed at
    every reading (`with_transcribed`: they replace the reader's rows of that kind and mark) and
    drafted by applying the drawing: types `AI_INFERRED` with the row's `review_note` (cleared
    stays cleared while the values stay), bars with `TRANSCRIBED_BARS_NOTE`; dropped on a new
    revision (`ai_rows_dropped`), copied with a drawing; hints when the members are not in the model;
  - `ai/readers/members.py`: marks of members without one, accepted as `TagStructure` edits with a
    `review_note`, carried to the member geometry and to `Footing`/`Column` entries;
    `takeoff/doubts.py` keeps their lines and their members' bar groups NEEDS_REVIEW;
  - pages not read in full (`common.unread`: no text of its own, any row of strokes that looks like
    text and was not read, looked for again on every layer because the drawing reader drops a few
    among many texts, or a picture placed on it) are sent as a picture only after a person confirmed
    for that revision that the page shows no rates or amounts (`entry["ai_scan"]`,
    `PUT .../ai/scans/{did}`, `project.ai`), and never when local Tesseract reads prices on it
    (`StoreProject.local_text`, `LOCAL_PRICED`); a new reader that sends a picture asks
    `common.look` in its step and `common.blocked` before sending; rooms and openings only as traced at a person's
    scale (a printed size only checks the traced one); door/window schedules on scans found with
    the grid and read twice; `ai/readers/sheets.py` refuses other pages not read in full.
- The AI engine, Phase 3 (the check before issue; the same model and free tier):
  - checks by code first, at no cost and with the AI off (`app/checker.py:run_checks`, run on
    every `GET .../check`, reading only: `tests/test_guardrails.py`): the takeoff's
    MISSING_INFO / NEEDS_REVIEW lines, issues (ERROR → `block`, WARNING → `check`, INFO →
    `info`), unverified lines and lapsed verifications; drawings not read or applied, or read again
    since applied (`entry["applied"]["reading"]` against `DrawingExtraction.fingerprint()`),
    unnamed spaces, untagged or doubled openings, labels outside spaces, scale doubts, unmarked
    members; `PLAUSIBLE_MM` (ranges of typing plausibility, not measurement rules) and height
    relations; BOQ words pointing to another calculator or unit; undecided AI proposals; changes
    since the latest baseline. `app/measure.py:take_off` is the takeoff the routes and the checker
    share;
  - the AI's check is a background run (`Runs`, purpose `check`, stored in `ai/checks/<id>.json`;
    one run of either purpose per project) planned by `ai/check.py` over
    `ai/readers/check_items.py` (each item with its calculator, finish, selectors and **the
    quantities and line statuses BuildMetric computed**, `StoreProject.measured()`, descriptions
    `without_prices`), `check_notes.py` (Prepare's notes question, answered from the cache, values
    compared by code with `COMPARED` fields) and `check_names.py` (names and tags of applied plans
    that no text on them confirms). Each answer is a `Doubt` whose verdict (`checked`,
    `read_once`) code decides, or that code sets aside; its `basis` makes it stale
    (`checker.doubt_stale`) when what it was about changes;
  - `Finding` (key = hash of code, source, place, targets, items, basis or text); set aside by a
    person with a note (`check/seen.json`, `project.verify`), never a `block`, and only while the
    finding keeps its key. Routes `GET .../check`, `GET .../check/plan`, `POST .../check/ai`,
    `POST .../check/ai/resume`, `PUT .../check/seen`; the **Check** tab (after Takeoff) with jumps
    to the drawing, the item's lines and the entry's row, and what was not checked;
  - one readiness (M12a): `GET .../preflight` is `checker.readiness` over `run_checks` (the same
    findings, counted: `ready` = nothing to fix; `issue_ready` = besides, every line with a
    quantity verified, the rule set CONFIRMED, no open finding to check; set-asides never hide
    either). The Export dialog and the `#project-guide` strip show it, fetched again after each
    save (`js/saving.js`: `modelChanged`, `refreshReadiness`); takeoff issues name items `boq:<code>`, so
    their findings carry `items`. Every save drops `state.result` and the Takeoff tab measures
    the saved model again (`takeoffNow`); Takeoff lists lines by status and items by words, and
    its issues have the Check tab's jumps (`jumpButtons`, `openItem`).
- The AI engine, Phase 4 (the project copilot; the same model and free tier):
  - `ai/copilot.py` (`answer`: code looks up what the question names (`named`: lines, items,
    entries, a drawing's shapes and room names) and sends it with an overview; the AI answers or
    names up to `MAX_LOOKUPS` lookups (entry, item, line, list, rules, findings, changes,
    drawing), which code runs before asking once more: two requests at most, `without_prices` on
    every part, no picture). Code checks the answer: cites only of what was sent
    (`cites_dropped`), figures not in what was sent (`unsupported_figures`), lists the AI wants
    shown run by code (`shown`), changes checked by the `Desk` (`set` of a scalar field of an
    `EDITABLE` entry, `finishes.<kind>`, `name_space`, `tag_opening`) and never applied;
  - `app/copilot.py`: `StoreDesk` (the project read once per question: model, the reviewed
    takeoff, `run_checks`, the rule set without `amounts.*`, readings, the latest baseline;
    nothing of an estimate), `Copilot` (one worker thread; conversations in
    `projects/<pid>/ai/copilot/<id>.json` through `Store.copilot_conversation(s)`; a turn left
    `asking` by a restart shows `interrupted`) and `apply_changes` (only from `Copilot.decide`:
    a field only if it is as proposed, with a `review_note`; names and tags through
    `prepare.accept(note=, reason=)` as drawing edits whose note starts with `notes.FROM_DRAWING`);
  - routes `GET .../copilot`, `GET .../copilot/{cid}` (`project.read`), `POST .../copilot`
    (`project.ai`, consent, 409 while one question of the project is answered) and
    `POST .../copilot/{cid}/decide` (`project.edit`); the **Copilot** drawer (a launcher at the bottom
    right, open across the tabs; cites open the line, item, row or drawing); `tests/test_copilot.py`, guardrail
    `test_asking_the_copilot_only_reads`.
- The AI engine, Phase 5 (consultant memory and estimates of several blocks; no AI call of its own,
  the same model and free tier, never the Batch API):
  - `model/memory.py` (`Consultant`: `layers` and drawing-number `prefixes` to match by,
    `conventions` by key, each with every `Variant` value and its `Source` projects, `best()` the
    commonest, then the latest; a bounded `log`; `Provenance.MEMORY`) kept as `memory/<id>.json`
    (`Store.consultant(s)`, `save_consultant`, `delete_consultant`; `transfer.ROOTS` has
    `memory`, so migrate, export and full backups carry it; a selective backup does not);
  - `app/memory.py` (code only: `tests/test_guardrails.py` allows of `buildmetric.ai` only
    `without_prices` and the notes reader's `notes_block`): `candidates` (what stands checked:
    entries without an open review note, layer roles in a drawing's `profile`, notes values a
    person accepted and checked, quoted), written only by `remember` (a person's ticks; a project
    remembered again replaces its own source); `recalls` (proposals, only from the project's
    chosen consultant, `meta["consultant"]`, only where the project has nothing: a type or its
    missing sizes, room fields by `room_name`, level fields, a BOQ item's mapping by unit and
    description, a layer read otherwise, notes values whose quote is in this project's notes,
    which win over a room's or level's remembered value); `accept` (never overwrites; a
    `review_note` "From the consultant memory (…)", not `FROM_DRAWING`; layer roles into the
    drawing's `profile`, read again) and `reject` (`projects/<pid>/memory/decisions.json`);
    `suggest` (layer names, drawing-number prefixes; never chosen by code); `covered`, through
    `StoreProject.remembered` and `readers.common.remembered`: BOQ items and notes Prepare does
    not ask, room names and layers the suggestion routes do not send;
  - routes `GET /api/memory[/{mid}]` (`signed_in`; sources of projects the person may not open
    named "another project"), `PATCH|DELETE /api/memory/{mid}`, `POST .../forget` (`settings`),
    `GET /api/projects/{pid}/memory` (`project.read`), `PUT .../memory/consultant`,
    `POST .../memory/remember|decide` (`project.edit`);
  - estimates: `GET /api/estimates/{eid}/ai` (each block's consent, drawings, `run_checks`
    counts, consultant, recalls, runs, requests) and `.../ai/plan` (`estimate.read`);
    `POST .../ai/prepare|check|stop`, `PUT .../consultant` (`estimate.edit`): a run per block
    whose project allows AI (`Runs.start(estimate=, shared=)`, `Run.estimate`, `Run.shared`;
    `StoreBook` takes another block's answer to the same question and keeps a copy with
    `from_project`), on the one worker; `Runs` holds every queued run on the day's limit one
    run found (`_limit_until`);
  - UI: **Consultant memory** on the Prepare tab (works with AI off), the home page's list and
    `#/memory/<mid>`, the estimate's **Readiness** tab; `tests/test_memory.py`, guardrail
    `test_the_consultant_memory_sends_nothing_and_writes_only_on_a_click`.

Not built: automatic whole-sheet takeoff from scans, sloping or curved walls within a plan (a
plan turned as a whole is read, M14), and reinforcement read from sections or plans (only
schedules are read). Phase 10 is built: M10a and M10c–M10i;
M10b (replacing PyMuPDF) was skipped by decision, so `LICENSING.md` still applies.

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
uv run pytest                             # tests, the Playwright browser test included
BUILDMETRIC_TEST_STORE=memory uv run pytest   # the same, the app on memory object stores
uv run ruff check . && uv run ruff format --check .
find src/buildmetric/app/static -name "*.js" -print0 | xargs -0 -n 1 node --check   # as modules
uv run python -m buildmetric.licences --check   # third-party licences up to date (also with
                                                # --extra hosted; --write needs the extra)
uv run buildmetric takeoff examples/sample_hostel.yaml -o out/sample.xlsx --json out/sample.json
uv run buildmetric check examples/sample_hostel.yaml
uv run buildmetric takeoff examples/sample_frame.yaml -o out/frame.xlsx   # footings (synthetic)
uv run buildmetric estimate examples/sample_estimate.yaml -o out/estimate.xlsx   # three blocks
uv run buildmetric estimate examples/sample_estimate_priced.yaml -o out/priced.xlsx  # priced
uv run buildmetric extract plan.pdf --draft out/draft.yaml --level GF   # PDF or DXF
uv run buildmetric extract fdn.pdf --structural --draft out/fdn.yaml --level FDN
uv run buildmetric extract plan.pdf --scale 1:100                        # scale given by hand
uv run buildmetric compare out/sample.json reference.xlsx --sheet NAME   # benchmark
uv run buildmetric compare gf.yaml reference.xlsx --sheet NAME --floor GF  # one floor
uv run buildmetric compare gf.yaml reference.xlsx --sheet NAME --floor GF --report out/gf.md
uv run pytest tests/test_e2e.py           # browser test only; Edge/Chrome if no Playwright Chromium
uv run buildmetric serve --data data       # local web app, http://localhost:8765
uv run buildmetric user add NAME --role owner --data data   # an account (asks the password)
uv run buildmetric serve --auth --data data                  # sign-in required
uv sync --extra hosted                                       # the hosted stores' libraries
docker compose -f deploy/hosted-test/compose.yaml up -d --wait   # PostgreSQL + S3, synthetic
BUILDMETRIC_TEST_STORE=hosted uv run --extra hosted pytest       # the tests on them
uv run --extra hosted buildmetric storage init|check|migrate|export   # deploy/hosted-test/README.md
uv run buildmetric storage backup -o backup.zip [--data data] [--store local|hosted]
uv run buildmetric storage restore backup.zip [--data data] [--store local|hosted] [--resume]
uv run buildmetric storage upgrade-schemas [--data data] [--store local|hosted] [--dry-run]
uv run buildmetric doctor [--data data] [--store local|hosted] [--json]
```

## Layout

- `src/buildmetric/model/`: building input (`building.py`), estimates of several blocks
  (`estimate.py`), enums, takeoff and estimate results, stored schema migrations (`migrations.py`),
  a consultant's memory (`memory.py`).
- `src/buildmetric/rules/`: rule-set schema and YAML presets.
- `src/buildmetric/takeoff/`: calculators (flooring, skirting, wall_finish for plaster, paint
  and dado, ceiling with beam sides, external for external plaster, brickwork, openings for
  doors and windows, footings for footing excavation, PCC bed, concrete and formwork, frame
  for columns, beams, slabs and lintels, stairs for staircases, edges and the extra for
  height, bbs for the bar bending schedule, reinforcement for steel items by weight, steel
  for the steel abstract), checks,
  schedules, the engine, estimate for estimates of several blocks, amounts for a priced
  estimate's amounts and charges, and changes for baselines and the takeoff diff.
- `src/buildmetric/excel/`: workbook writer (XlsxWriter); the BBS sheet only with bar groups,
  the Steel Abstract only with steel items too (`sheet_names`); the estimate workbook
  (`estimate_sheet_names`), sheet names and quoting (`names.py`), and the Changes sheet
  (`changes.py`).
- `src/buildmetric/drawing/`:
  - `pdf.py`: the PDF reader;
  - schedule; tags and room labels (`labels.py`);
  - scale calibration; title block; layer roles;
  - `dxf.py`: DXF converted to a layered PDF, with an exact scale when the units are stated;
  - `dwg.py`: optional local external DWG -> DXF converters (ODA File Converter / LibreDWG
    `dwg2dxf`, never bundled, zero network calls);
  - `raster.py`: PNG/JPEG/TIFF scans wrapped as 1-page PDFs for assisted measuring (M10i);
  - `markup.py`: the marked-up drawing PDF (draws only);
  - `unlayered.py`: lines of a PDF without layers sorted into "(no layer) ..." groups;
  - `strokes.py` and `ocr.py`: text drawn as lines, and reading it with Tesseract run locally
    (never the AI helper, never a network call; `tests/test_guardrails.py` checks the imports);
  - `draft.py`: extraction → draft model entries. Unknowns stay `None`, so validation fails until
    a human fills them in;
  - `structural_schedule.py` and `draft_structure.py`: structural schedules, and the members
    drafted from them and the layout;
  - `rebar.py` (bar notation in schedule cells) and `draft_bars.py` (bar groups drafted from it;
    no arithmetic: lengths and counts are computed only by `takeoff/bbs.py`).
- `src/buildmetric/geometry/`: walls from parallel face pairs, rooms as closed spaces,
  openings, cut-outs and grid-relative wall descriptions; `exterior.py` (outlines of the
  outside faces) and `edits.py` (edits made on the drawing; they change the reading only).
- `src/buildmetric/ai/`: the Gemini client, the gateway, the readers and their checks, settings
  (key in `data/`) and the text suggestion tasks.
- `src/buildmetric/app/`:
  - `api.py`: the FastAPI app put together (`create_app`, its options and middleware); `routes/`:
    its routes, one module an area (M17), `context.py` and `common.py` what they share;
  - `auth.py`: sign-in, sessions, roles and access (M10e); every `/api` route declares
    `need(action)`;
  - `store.py`: the project store (model history, audit log, evidence and review records,
    drawings, baselines, estimates) over `objects.py`: the files under `data/` (git-ignored), or
    any other object store; never hand out a path into it;
  - `hosted.py`: PostgreSQL and S3 object stores, their settings, `storage init|check` (M10d);
    `transfer.py`: copying a project store, checked object by object (`storage migrate|export`);
    `backup.py`: verified ZIP backups and restores (`storage backup|restore`, M10g);
  - `prepare.py` and `jobs.py`: a stored project for the AI's readers, accepting proposals, and the
    background runs (preparing and checking); `reading.py`: reading a stored drawing again with
    everything kept with it; `checker.py`: the check before issue (findings by code, the AI's
    doubts merged); `measure.py`: the project's takeoff as the routes and the checker run it;
    `floors.py` and `repeat.py`: a level renamed, a floor repeated, with what is recorded beside
    the model; `copilot.py`: the copilot's view of a project, its conversations and worker, and applying
    the changes a person chose; `memory.py`: the consultant memory (what a project can teach,
    what memory proposes, accepting it);
  - `review.py`: human verifications (also applied to each block of an estimate);
  - `static/`: the no-build frontend: `index.html`, `app.css`, the entry `app.js` and its ES
    modules in `js/` (M17). Drawing text is untrusted: insert it as text, never HTML.
- `src/buildmetric/boq.py`: BOQ import. `src/buildmetric/benchmark.py`: compare with a reference.
- `src/buildmetric/yamlio.py`: reading and writing YAML (every module goes through it).
- `src/buildmetric/cli.py`: the `buildmetric` command.
- `tests/`: synthetic-data tests.
  - `tests/helpers.py` holds the model builders; `tests/frontend.py` reads every script served.
  - `tests/drawing_builder.py` draws synthetic layered PDFs and DXFs at test time (no binary
    fixtures).
