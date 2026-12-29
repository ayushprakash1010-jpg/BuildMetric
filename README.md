# BuildMetric

Turns construction drawings into measurement sheets in Excel, in the `Nos × L × B × H` format
that civil billing engineers and quantity surveyors already use.

<picture>
  <source media="(max-width: 640px) and (prefers-color-scheme:dark)" srcset="docs/images/buildmetric-narrow-dark.svg">
  <source media="(max-width: 640px)" srcset="docs/images/buildmetric-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/buildmetric-dark.svg">
  <img src="docs/images/buildmetric-light.svg" width="100%" alt="A floor plan of one room beside a measurement sheet. The floor, a wall and a door light up in turn and each fills one row. The window has no height on the drawing, so its row asks for review instead of guessing.">
</picture>

- **Code does the arithmetic.** Every quantity is calculated from a model of the building and a
  set of measurement rules you can change. AI never computes one.
- **Every line keeps its source.** Click a line to see the wall, room or opening it was measured
  from.
- **Nothing is guessed silently.** A line with a missing or doubtful size is marked for review,
  and only an engineer can mark a line as verified.
- **Your drawings stay with you.** It runs on your own computer. The AI helper is optional, and
  off until you allow it for a project.

[Quick start](#quick-start) · [User guide](docs/USER_GUIDE.md) · [Measurement rules](#measurement-rules)

## Status

- **Takeoff engine and Excel output** from a building model (YAML).
- **Drawing reader** for vector PDFs exported from CAD, and for **DXF** files. It reads:
  - the door/window schedule, the tags on the plan, and room names with size labels
    (e.g. "3600X3000");
  - the **walls**, from pairs of parallel lines, with their length, thickness and
    grid-relative description (e.g. "Grid no. - A/1 to 4"); each junction square is counted
    once, also where walls are drafted as overlapping rectangles;
  - the **rooms**, as the closed spaces between walls, with their area and any L-shaped
    cut-outs; a space open on one side (a corridor along a courtyard) is closed by the lines
    of an edge layer (a cut-out outline) or by a boundary line you draw on the plan, and no
    wall finish is measured along its open side;
  - each **opening**, with its host wall and the rooms on either side (also from the door and
    window layers, where the two jambs do not line up);
  - the **external faces**: the outline of the outside faces of the walls, round the building
    and round each courtyard, cut-out or duct open to the sky, with the openings in them;
  - the scale, title block and grid.

  One plan can be cropped out of a sheet of several; the schedule and title block are still
  read from the whole sheet. A PDF without CAD layers is read from its pens, dash patterns and
  shapes. Text exported as lines (SHX fonts) is found, and read by the Tesseract OCR program if
  it is installed on your computer. Reading a drawing sends nothing anywhere.

  It proposes model entries and never produces a quantity. Scanned PDFs and images (PNG, JPEG,
  TIFF) are supported as assisted drawings: you calibrate the scale, optionally run local Tesseract
  crop OCR, and trace rooms, walls and openings manually.
  If the scale it reads is wrong, you set it: type it, measure a dimension line, or (for a DXF)
  use the dimension text instead of the stated units.
- **Local web app.** Upload drawings and check what was read on an overlay. Click a room, wall
  or opening on the drawing to see its model entries and measurement lines, and click a line
  in the takeoff to see what it was measured from. Fix the reading on the drawing: name or
  rename spaces, mark shafts as not rooms and ducts as open to the sky, retag one opening of
  several (a D4 that is a D4P), remove what is not there, and draw missing walls, openings and
  rooms; the edits are kept with the drawing. Fill in what the
  drawing does not say: finishes, heights, extra measurement lines. Import the BOQ from every
  sheet of the tender workbook (or the sheets you choose). Set wall heights in bulk. Confirm the
  rule set (by name and date); an edited rule set has its own name. Then run the takeoff,
  verify lines, and download the workbook (with a Trace sheet: what each line was measured
  from) and a marked-up drawing (each room, wall and opening labelled with its line Refs).
  Every change is kept in the project history. Everything stays on your computer unless you
  allow the optional AI helper for a project.
- **Optional AI helper** (Google Gemini, your own key; the free tier is enough). **Prepare
  project** proposes what the reader left open: room names, door and window tags, schedule rows,
  heights from the notes, the calculator of each BOQ item, and which other pages of a PDF to add.
  Each proposal is checked by code against the drawing and shown for you to accept or reject;
  accepted values stay NEEDS REVIEW until you clear their note. It is off for every project until
  you allow it, because it sends pictures of parts of the drawings to Google (with a free key,
  Google may use them and people may read them). Rates, amounts, agreement quantities and priced
  sheets are never sent, and the AI never computes a quantity. When a person asks, the AI check
  and the copilot do send BuildMetric's computed quantities (totals, line statuses and dimensions)
  as text only; see [LICENSING.md](LICENSING.md).
- **Benchmark:** `buildmetric compare` checks a takeoff against a reference abstract or
  measurement sheet, item by item; with `--floor GF`, one floor against the lines under that
  floor's sub-headings. With `--report out.md` it also compares the lines: lines of the same
  size are grouped on each side, the sheet's own formulas (`Nos × (L + B) × H`,
  `Nos × 2 × (L + B) × H`) are read as the faces they measure, and every group is listed as
  the same or as differing in Nos, quantity or one dimension, or as found on one side only.

See [docs/BUILDMETRIC_TECHNICAL_PLAN.md](docs/BUILDMETRIC_TECHNICAL_PLAN.md) and the
[user guide](docs/USER_GUIDE.md).

Supported items:
- flooring (with door sills)
- skirting (m² or Rmt)
- internal wall plaster
- wall paint
- wall tiles to a dado height (with the jambs of openings in the tiled zone)
- ceiling plaster, with the sides of beams below the slab
- external plaster on the outside faces, less openings by the rule set's area bands (with
  reveals for large openings)
- brickwork (m³ or m²)
- doors and windows, by type: shutters (m², optionally inside a frame), frames (Rmt), and
  counts of openings or of their leaves (Nos)
- footings, from a footing schedule entered in the model: excavation with working space, the
  PCC bed, footing concrete (pad, sloped top, pedestal) and its formwork
- the frame: columns (rectangular or circular), beams (tie and plinth beams too), slabs with
  their openings, and lintels over openings, in concrete and formwork, with configurable
  junction rules
- staircases (waist slabs with exact inclined lengths, steps, landings, landing beams), formed
  edges in Rmt, and the extra for formwork propped higher than usual
- manual items, and items derived from other items' totals (such as the filling of the
  foundation trenches: excavation less the PCC and the footing concrete)

One BOQ item can measure more than one thing, for example a floor and its skirting under one
item number.

Outputs:
- the Excel workbook, with sheets Summary, Measurement, Abstract, Schedules and Review & Assumptions
- the full result as JSON

## Quick start

Requires [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run buildmetric serve                  # web app on http://localhost:8765 (projects in ./data)
```

On Windows you can also double-click `BuildMetric.bat`.

From the command line:

```
uv run buildmetric extract plan.pdf --draft out/draft.yaml --level GF   # read a drawing (PDF or DXF)
uv run buildmetric extract fdn.pdf --structural --draft out/fdn.yaml --level FDN  # foundation/column plan
uv run buildmetric extract plan.pdf --scale 1:100                        # when the scale read is wrong
uv run buildmetric takeoff examples/sample_hostel.yaml -o out/sample.xlsx --json out/sample.json
uv run buildmetric takeoff examples/sample_frame.yaml -o out/frame.xlsx      # footings
uv run buildmetric compare out/sample.json reference.xlsx --sheet "Abstract"  # benchmark
uv run buildmetric compare gf.yaml estimate.xlsx --sheet "Block A" --floor GF  # one floor
uv run buildmetric compare gf.yaml estimate.xlsx --sheet "Block A" --floor GF --report out/gf.md
uv run pytest                     # all tests, the browser test included
```

The browser test uses Playwright (a dev dependency). Without Playwright's own Chromium
(`uv run playwright install chromium`) it uses Microsoft Edge or Chrome, and it is skipped only
when no browser can be started.

### Workflow in the app

1. Create a project and upload a floor plan: a vector PDF from CAD, a DXF (or a DWG via an
   optional external converter), or a scanned PDF/image (assisted: calibrate scale and trace
   manually). For a multi-page PDF, give the pages to read (e.g. `1,3-5` or `all`).
2. Check what was read: rooms, walls, openings, schedule, tags and scale. Click a row to see
   it on the drawing.
3. Fix what was read on the drawing where needed (name rooms, retag openings, draw what was
   missed), then **Apply to model** on a level. This adds the opening types, one row per group
   of identical rooms, each wall, each opening with its host wall and rooms, and the outlines
   of the external faces.
4. Fill in what the drawing does not give: level heights, room finishes, beams, the finishes
   of the external faces, and BOQ items. You
   can import BOQ items from the tender's Excel/CSV, and optionally let the AI helper
   propose what is missing (**Prepare (AI)** tab).
5. **Run takeoff**, review the lines marked NEEDS REVIEW or MISSING INFO, verify the lines you
   have checked, then export. The export check lists anything still open.

## Measurement rules

Conventions such as opening deductions, door sills and rounding live in rule sets
(`src/buildmetric/rules/presets/`), each with its source. The default preset is
**DRAFT_UNCONFIRMED**: the engineer-in-charge must confirm it against the governing contract and
specification before the quantities are used for billing. In the app, the Project tab lists
every rule. The engineer confirms them there by name and date, and the workbook records the
confirmation. The workbook's Review sheet lists every rule each quantity depended on.

## Licence

BuildMetric's own code: Copyright (c) 2026 ayushprakash1010-jpg. All rights reserved (`LICENSE`).
It runs on third-party packages under their own licences, listed with their texts in
`THIRD_PARTY_LICENSES.md` (and on the app's **About** page). One of them, PyMuPDF, is under the
GNU AGPL v3: running BuildMetric on your own computer asks nothing more, but read
`LICENSING.md` before anyone else uses it over a network or is given a copy.
