# The AI helper

Notes for coding agents, moved out of `CLAUDE.md`. The rules there come first.

## Phase 1: the gateway, Prepare

- an optional Gemini AI helper that only suggests (the AI engine, Phases 1-4, below);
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

## Phase 2: structural schedules and scans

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

## Phase 3: the check before issue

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

## Phase 4: the copilot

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

## Phase 5: consultant memory and estimates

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

## Accuracy and workflow fixes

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

## Bulk changes, key tier, client-data gate, hosted settings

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

## The Assistant

- One page from the drawings to the Excel (`#/p/<id>/assistant`, first of the tabs; a new project
  opens on it). It measures nothing, stores nothing and adds no AI request of its own:
  - `app/assistant.py:assistant(...) -> View` only reads: the check before issue (`checker.view`,
    `checker.readiness`), the open proposals of the last Prepare run (`prepare.view`), the plans of
    the next runs (`plan_run`, `plan_check`: planning sends nothing) and the takeoff's own notes.
    Every button of the page is a route another tab has (accept, apply, edits, check/seen, ai/prepare,
    ai/check, the model's save), so rules, audit and consent are theirs. There is no saved progress:
    "done" is always worked out from the project;
  - `View`: `stages`; `next` (`Next`: apply, prepare and check of one click; `hold` when the cards
    after it wait); `cards` (`Card`: `group` decide / need / check / confirm, `kind` says what the
    page draws, `aside` whether it may be set aside, never for a confirm card); `waiting` (findings
    that wait for a card before them: said, never dropped); `unread`. `Card.keyed()` gives a key that
    stays while the card asks the same, for **Skip for now** (kept by the page only);
  - missing sizes come from the calculators' notes: `_WANTED` reads "set X_mm on wall W1 or level GF"
    and "X_mm not given for room R1". **A calculator that words a missing size otherwise is not
    offered as a field** (its line is then a finding card): keep to those words, and
    `tests/test_assistant.py` for a new one;
  - a finding with a card of its own is in `_OWN`; one that only repeats a card is `covered`; a new
    finding code of `app/checker.py` needs nothing (it gets a findings card), a title in `_TITLES`
    when several may come;
  - applied on the click: only a drawing whose level its title or its own applications name, and
    `reading.needs_asking` finds nothing to ask of; the floors in the order of `titleblock.FLOORS`;
    all else is a card;
  - `prepare.sources(store, pid)` marks what there is to read (the drawings and the words of the BOQ;
    not edits, not accepted rows) and is kept as `Run.basis`: the Assistant offers to prepare again
    only when it changed;
  - the page: `js/assistant.js`; `js/findings.js` has what Check, Prepare and it share (the place cut
    out of the drawing, the fix buttons, the copilot button).

## Weak spots found with the real service

- Fixes after a live run on an invented plan and BOQ (no rule or calculator changed, no new
  request):
  - pointer labels: `drawing/pointers.py` (code only: `labels` gives each name or tag written outside
    every space with the spaces and openings its thin line ends at, at most `PIECES` pieces on, a
    wall's faces and dashed lines left out). `pictures.tiles(shapes, beside, texts)` takes them into
    the picture whole and never cuts a text at the edge; `checks.check_name` / `check_tag`
    (`outside=`) confirm a reading by where the line ends, or speak against it;
    `readers/check_names.py` does not ask about a name a line confirms. It is no reading of its own:
    a label the AI missed is only said under `unread`. `pointers.place` (called by `extract_drawing`
    once there are edits) gives such a label to the opening tagged, or the space named, alike: no
    `-UNPLACED` opening and no room from the label alone is drafted beside it (it was counted twice).
    `tests/test_ai_pointers.py`;
  - half brick: `checks.half_brick`, `HALF_BRICK_MM` (which of the project's walls the words mean, a
    reading plausibility, not a rule), `readers/boq.py:_brick_walls`: the thickness comes from the
    model's walls (the drawings' while it has none), the volume item beside it gets the others, and
    more than one candidate is a note; a thickness the item prints that the AI left out is read by code
    (`Worded.walls_mm`); `value["walls_from_words"]` puts it in the review note. The
    check's `HALF_BRICK_ALL_WALLS`;
  - `checks.calculators_by_words` names nothing for anti-termite treatment, nor flooring for a water
    or damp proofing treatment that names floors;
  - copilot: `SetAside.change` marks a change the AI asked for that code did not take: the drawer
    shows it beside the answer (`data-not-proposed`), never only in the closed list. A field of the
    openings (footings, columns) asked of their type (`_OF_TYPE`) becomes a `set_where` on them.
