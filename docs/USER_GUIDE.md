# BuildMetric user guide

BuildMetric reads a floor plan from CAD and prepares measurement sheets in the
`Nos × L × B × H` format, with an abstract of quantities and schedules. The quantities are
calculated by fixed rules, not guessed. Anything the drawing does not settle is marked for you
to check. You stay responsible for the figures: check them against the drawing before you issue
the workbook.

## Start the app

1. Install [uv](https://docs.astral.sh/uv/) once.
2. On Windows, double-click `BuildMetric.bat`. Otherwise run `uv run buildmetric serve` in the
   BuildMetric folder.
3. The app opens at http://localhost:8765. Projects are kept in the `data` folder on this
   computer, and nothing is uploaded anywhere. The one exception is the optional AI helper:
   see the AI helper section below.

## 1. Create a project and upload drawings

On the **Drawings** tab, upload either of these:

- **A PDF exported from CAD**: vector lines and real text, not a scan. A PDF that keeps the
  CAD layers reads best.
- **A DXF file**: model space is read. If the file states its drawing units, the scale is
  exact. If not, the scale is worked out from the dimension text.

For a PDF with several sheets, enter the pages to read: `1`, `1,3-5` or `all`. Each page is
read on its own.

Scanned drawings and photos cannot be read. The app tells you when a page looks like one.

## 2. Check what was read

Click a drawing to open its review. The plan is shown with coloured overlays, and each one can
be switched on or off:

| Overlay | What it shows |
|---|---|
| spaces | closed rooms found between the walls |
| walls | wall bands, from pairs of parallel lines |
| openings | gaps in the walls where a door or window sits |
| schedule, tags, labels | the door/window schedule, the D1/W1 tags and the room names with sizes |

Faint marks show gaps in a single wall face. These are often a drawing fault, an open front
(a toilet cubicle, a passage) or an opening drawn without a jamb.

Some things are read from how plans are usually drafted:

- **Walls drawn as overlapping rectangles** (each wall drawn whole, through the corners and
  junctions): each junction square is counted once, at a corner in the horizontal wall and at a
  T junction in the wall running through. The Findings say how many junctions this was done for.
- **Openings whose two jambs do not line up**, or that run on into a column: where a door
  (leaf and swing) or a window is drawn across the gap on a door or window layer, the opening
  is taken as wide as that drawing. Such openings carry a note, "Found from the drawing on
  layer ...": check their widths.
- **Faces a few mm out of line** are ignored when listing a room's wall lengths.

The panels on the right list what was read: rooms with sizes and areas, walls, openings,
schedule rows and the **Findings**. Click any row to see it on the plan. Read the Findings:
they say what could not be matched, such as a tag that is not in the schedule, a room label
outside any closed space, or dimensions that disagree with the stated scale.

- **measure**: tick it and click two points to check a length on the plan.
- **Layers**: if a layer was read wrongly, for example furniture taken as walls, give it the
  right role and press **Read again with these roles**.
- **Scale**: the scale used, and where it came from (the dimension text, the units a DXF states,
  or you). Walls, rooms and openings are read at this scale, so check it first. If it is wrong,
  you can do any of these:
  - type it (for example `1:100`) and press **Use this scale**;
  - tick **measure**, click the two ends of a dimension line, enter the length written on it,
    and press **Set from the measured line**;
  - for a DXF whose units were set wrongly in CAD, press **Use the dimension text, not the DXF
    units**.

  The page is then read again. The dimension text is still checked against a scale you set,
  and the Findings say when the two disagree.

## 3. Apply to the model

Pick the level (the title usually suggests one, e.g. GF) and press **Apply to model**. This
adds:

- the opening types from the schedule;
- one row per group of identical rooms. Same name and size are counted as `Nos`. A room with a
  size label (e.g. `3600X3000`) takes the size written on the label, because the written
  dimensions govern. When the drawn space differs (a recess, a cupboard, a column notch), a
  note says so. A space without a label takes its drawn size, and its notches (anything at
  least 20 mm deep) become cut-outs;
- each wall, described by grid lines (e.g. `Grid no. - A/1 to 4`);
- each opening, with its host wall and the rooms on either side. Identical openings are
  grouped.

If you apply a drawing to the same level again, the entries that came from a drawing are
replaced. Entries you typed yourself are kept. The app asks before it replaces anything.

## 4. Fill in what the drawing does not say

The banner at the top lists what is still missing.

- **Project**: for each level, set the plaster height and brick height.
- **Rooms**: the finishes of each room. A finish is a short key, such as `vitrified` or `cp12`,
  that links the room to a BOQ item with the same calculator and key. Use **Set a finish for
  every room** to fill a whole group at once. An L-shaped room is entered as its bounding
  rectangle with **cut-outs**. Check the cut-outs the reader proposes.
- **Openings and Walls**: check the host wall, the rooms on either side and the wall thickness.
  Walls are measured as brickwork unless you say otherwise. **Set the height or material of
  many walls** chooses walls by level, thickness and grid line and sets their brick height (for
  example 2100 for toilet partitions, or floor to beam bottom under a deeper beam) or their
  material; an empty height goes back to the level's brick height.
- **BOQ items**: import them from the tender's Excel or CSV file. A preview is shown first, and
  you tick the rows to add.
  - Every sheet is read. An item that appears again on another sheet (in the abstract or a
    measurement sheet) is read once. Untick a sheet under **Sheets to read** to leave it out
    (for example a measurement sheet whose lines would otherwise be listed).
  - Rows without an item number usually belong to measurement lines, so they start unticked.
  - The agreement or BOQ number is taken as the item number, not the serial number.
  - Common unit spellings (`Meter`, `Sq. Mtr`, `Cu.M`, `No's`) are recognised. `MT` is left for
    you to choose, because in estimates it means metric tonne.

  For each item, choose the calculator that measures it and the finish key it applies to. An
  item that BuildMetric does not measure can be removed or entered as a manual item.
- **Extra measurement lines**: lines the drawing cannot give, such as a ledge, a column offset,
  or an item measured by hand. Add them under the BOQ items table for an item, or under the
  rooms table for one room and calculator. Quantity = `Nos` × each dimension given; a negative
  `Nos` is a deduction. A manual item is measured only by its extra lines.

The **Show on the drawing** button next to a room or opening shows where it was read from.

## 5. Run the takeoff, verify and export

On the **Takeoff** tab, press **Run takeoff**. Each line shows its working (`Nos`, `L`, `B`,
`H`) and a status:

| Status | Meaning |
|---|---|
| CALCULATED | worked out from complete input |
| NEEDS REVIEW | worked out, but a choice was made you should confirm (the note says which) |
| MISSING INFO | cannot be worked out; left out of the totals until the input is given |
| VERIFIED | you have checked this exact line |

Tick the lines you have checked against the drawing and press **Verify ticked**. Lines that are
still CALCULATED can be verified with **Verify all CALCULATED lines**. If a line changes later
(a size, a count or a rule), its verification lapses and the line has to be checked again.

**Export Excel…** first lists what is still open: unverified lines, NEEDS REVIEW lines and an
unconfirmed rule set. Then it writes the workbook, with these sheets:

- Summary
- Measurement: every line, with formulas that recompute the values
- Abstract, with a check column that must read 0
- Schedules
- Review: every rule each quantity depended on, with its source
- Trace: every line by its Ref, with the rooms, walls or openings it was measured from, how
  each was obtained (read from the drawing text or geometry, or entered by you), the drawing and
  page it was read from, and the rules applied

**Marked-up drawing (PDF)** gives the drawing pages the model was read from, with every room,
wall and opening outlined and labelled with its id and the Refs of the lines that use it (the
Ref column of the Measurement sheet). Grey labels saying "no line" mark what no BOQ item
measures. The marks are on their own layer, "BuildMetric markup", which a PDF viewer can hide.

## 6. History

The **History** tab keeps earlier versions of the project: before every import, before every
drawing applied, before every accepted suggestion, and every 10 minutes while you edit. Press
**View** to look at a version, or **Restore** to go back to it. The current state is saved
first, so a restore can itself be undone. The activity list shows what was changed, and when.

## AI helper (optional)

Under **Settings** you can enter a Google Gemini API key. You can get one free from Google AI
Studio. The key is stored in `data/settings.json` on this computer only. Once it is set, three
buttons appear:

- **Suggest for all items** (BOQ items tab): which calculator measures each BOQ item.
- **Suggest finishes (AI)** (Rooms tab): finishes from the room names.
- **Suggest roles (AI)** (drawing review, Layers): the role of each CAD layer.

Only short texts are sent to Google: BOQ descriptions, room names and layer names. Drawings,
sizes and quantities are never sent. The AI never produces a quantity. Its answers are shown
as suggestions, nothing changes until you tick them and accept, and every request is recorded
in the activity list.

On Google's free tier, the text you send may be used to improve Google's products. Do not use
the AI helper on confidential tender documents unless your client agrees, or use a paid key.

## Measurement rules

Rules such as these live in a rule set:

- which openings are deducted from plaster and how;
- whether door sills are added to flooring;
- how jambs and sills are measured;
- skirting at openings;
- rounding.

The supplied rule set, `india_pwd_default`, is **DRAFT_UNCONFIRMED**. It follows common
IS 1200 / CPWD practice, but the engineer-in-charge must confirm it against the contract before
the quantities are used for billing. Every rule has a note on its source, and the workbook's
Review sheet lists them.

On the **Project** tab, **Measurement rules** lists every rule with its value and source.

- **To confirm**: the engineer-in-charge checks each rule, enters their name and the date,
  ticks that every rule was checked, and presses **Confirm rule set**. The confirmation applies
  to this project only. The workbook's Summary then names who confirmed the rules and when.
- **To change a rule**: download the rule set, edit the value and its source, give the rule set
  its own `id` (for example `india_pwd_default_block_c`), and upload it. The workbook then names
  your rule set and the preset it was edited from, never the preset alone. An edited file that
  keeps the preset's id is refused. An uploaded rule set starts unconfirmed, and a rule without
  a source is refused.
- **To undo**: **Withdraw confirmation**, or **Back to the packaged preset**.

Each of these steps is recorded in the activity list.

## Benchmark against a past estimate

To see how BuildMetric compares with a measurement already made by hand:

```
uv run buildmetric takeoff project.yaml -o out/project.xlsx --json out/project.json
uv run buildmetric compare out/project.json reference-abstract.xlsx --csv out/compare.csv
```

The reference is an Excel or CSV file with item-number and quantity columns. It can be laid out
two ways:

- **An abstract**: one row per item.
- **A measurement sheet**: an item row, its measurement lines, then a total row. The item's
  quantity is read from its last total row, which may be a conversion to the BOQ unit (for
  example Cum to quintal).

If several sheets have quantities (an estimate for two buildings), name the one to use with
`--sheet "Sheet name"`. Each item is reported as one of:

- **match**, within 0.5 % (change this with `--tolerance`);
- **differs**;
- **unit differs**: the reference is in another unit, so the item is not compared;
- **not in reference**;
- **not measured**.

**One floor of a taller building.** An estimate for several floors usually gives each item one
quantity for the whole building, so a takeoff of one floor cannot be compared with it. Where an
item's lines are written under floor sub-headings ("Ground floor", "1st floor", ...), add
`--floor GF` (or `FF`, `SF`, `TF`). Then:

- only the lines under that floor's sub-headings are added up; total rows and unit conversions
  are not;
- lines under a heading naming two floors (a stair flight "ground floor to 1st floor") are not
  added, and the notes name those items;
- the model's level `GF` is compared (another level id: `--level L0`);
- items with one quantity for the building are reported as **not split by floor**.

Keep real project files in `benchmarks/private/`. That folder is never committed.

## What BuildMetric does not do yet

- Scanned drawings: they would need OCR.
- Sloping or curved walls, and rooms that are not built from rectangles.
- Sections and elevations: heights come from what you enter.
- Items other than flooring, skirting, wall plaster, paint, ceiling plaster and brickwork.
  Others are entered as manual items.
