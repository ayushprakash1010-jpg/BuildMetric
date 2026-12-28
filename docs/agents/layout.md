# Which file does what

Notes for coding agents, moved out of `CLAUDE.md`. The rules there come first.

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
  - `assistant.py`: the Assistant's page worked out from the check, the proposals and the takeoff's
    notes (reads only);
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
