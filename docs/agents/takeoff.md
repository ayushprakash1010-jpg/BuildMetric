# Takeoff: calculators, rules, bars and checks

Notes for coding agents, moved out of `CLAUDE.md`. The rules there come first.

## Calculators, line forms and members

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

## Bars and steel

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

## External faces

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

## Ceiling paint, `same_as`, derived lines, lifts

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

## Checks, doubts and lintels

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
  - lintels in brickwork (preset 0.10.0): `brickwork.lintel_deduction` (`none` as supplied and as
    before, `clear_width` by IS 1200 (Part 3):1976 cl. 4.1.4 Note, `full_length` with bearings;
    None in older rule sets, measured and compared as `none`: `ruleset._ADDED_RULES`), waiting for
    the engineer. A line of its own per opening, within the wall's height, its size from the
    model's `lintels`; `LINTELS_NOT_DEDUCTED` (lintels entered, brickwork measured over them, until
    a CONFIRMED rule set states `none`) and `LINTEL_NOT_ENTERED`; `tests/test_brickwork_lintels.py`.

## Unfinished models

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

## Benchmark

- a benchmark comparison, whole items or one floor (`--floor GF`), and line by line
  (`--report out.md`);
