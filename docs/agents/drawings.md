# Drawings: reading them and applying them

Notes for coding agents, moved out of `CLAUDE.md`. The rules there come first.

## The reader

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

## Drafting variants and speed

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
  - speed: `dxf.convert_dxf` sets what it has drawn aside every `_AT_ONCE` lines or texts and writes
    each to the page once (PyMuPDF appends to one text and reads the page through at every commit:
    never commit a shape per entity); `tests/test_dxf.py` counts the commits, `tests/test_yamlio.py`
    how often an edit parses the model. `tests/test_drafting_variants.py`, `tests/test_boq_layouts.py`.
- Text whose box lies wholly outside the page (`pdf._spans`, against `page.rect`) is not read: CAD exports
  keep what was cropped, and a tag there was counted as a door.

## External references, angles, wall and column overlaps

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

## Elevations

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

## DWG files and scans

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

## Revisions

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

## Whose an entry is, and values changed by hand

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
