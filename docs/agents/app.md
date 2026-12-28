# The web app

Notes for coding agents, moved out of `CLAUDE.md`. The rules there come first.

## Tabs and features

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

## The code: routes and modules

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

## Stages, messages, finishes, undo

- UX simplification, feedback and undo (M13; no route but `?undo=` added, nothing measured):
  - the project's 14 tabs in four stages and More (`STAGES` in `js/constants.js`,
    `#tabs a[data-stage]` and `#subtabs a[data-tab]` in `index.html`; the Assistant is a stage of
    one tab before them, with no second row, `docs/agents/ai.md`;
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

## First steps and tables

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

## Safe saving, YAML and CI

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
  - `yamlio.py` is the only place that reads or writes YAML (a test fails otherwise): LibYAML where
    PyYAML has it, and item numbers (`code`, `same_as`, `from_item`, the keys of a bill's
    `quantities`) as the file writes them: `code: 9.10` is "9.10". `load_stored` parses a stored file
    once for as long as its bytes are the same and gives each caller a copy; a number that comes as a
    float (JSON, Python) has lost its last zero already;

## Floors alike and a level's id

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

## Samples and home page

- Demo kit and workbook clarity (M12b):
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
