# BuildMetric user guide

BuildMetric reads a floor plan from CAD and prepares measurement sheets in the
`Nos × L × B × H` format, with an abstract of quantities and schedules. The quantities are
calculated by fixed rules, not guessed. Anything the drawing does not settle is marked for you
to check. You stay responsible for the figures: check them against the drawing before you issue
the workbook.

## Start the app

1. Install [uv](https://docs.astral.sh/uv/) once.
2. On Windows, double-click `BuildMetric.bat`. Otherwise run `uv run buildmetric serve` in the
   BuildMetric folder. `BuildMetric.bat` runs `uv run` (which first updates the environment) and,
   only without uv, the `.venv` an earlier `uv sync` made; `BuildMetric.bat doctor` checks the
   setup instead.
3. The app opens at http://localhost:8765. Projects are kept in the `data` folder on this
   computer, and nothing is uploaded anywhere. The one exception is the optional AI helper, off
   for every project until you allow it there: see *Preparing a project with AI* below.

**About** in the top bar shows BuildMetric's version and the licence of every package it runs
on, each with its full licence texts. One of them, PyMuPDF (which reads the PDF drawings), is
under the GNU AGPL v3. Running BuildMetric on your own computer, and showing it to someone in
person or by sharing your screen, asks nothing more. Before anyone else uses it over a network
(`--host` other than this computer, a tunnel, a hosted copy) or is given a copy, read
`LICENSING.md`.

### The home page and the samples

The home page starts with **How it works**: the four steps (drawings, model, takeoff and check,
verify and export). It is open while there is no project or estimate yet, and folded away after.
Under **New project** it says where your projects are kept, and whether the AI is available: it is
off for each project until you allow it there.

**Sample data** makes a new copy of BuildMetric's samples on each click, so you can try every
step before you have a drawing of your own. Every value in them is invented (synthetic), and they
come with BuildMetric itself, so they work in any installation:

- **Load sample project** makes a project of a one-storey block. Its floor plan (a layered PDF at
  1:100) is uploaded, read and applied to level GF, and the level's heights, the rooms' finishes
  and thirteen BOQ items are filled in. It opens on the **Takeoff** tab, already measured. The
  **Check** tab and **Export Excel…** work at once. Three lines need review (doors between two
  floor finishes), none is verified, and the rule set is not confirmed: do those steps yourself to
  see a workbook to issue.
- **Load sample estimate** makes an estimate of three sample blocks (a hostel, an annexe and a
  frame block), each a new project, priced under a sample agreement, with two running bills. It
  opens on the estimate's **Blocks** tab; press **Make the RA bill** on its **RA bill** tab to see
  a bill worked out.

With sign-in on, owners and estimators can load samples, and the samples are given to whoever
loaded them. Nothing is verified or confirmed for you, and nothing is sent anywhere.

### A project's tabs

A project's tabs are the **Assistant** (below), four stages in the order of the work, and
**More**. The bar at the top shows the stages; the row under it, the tabs of the stage open:

| Stage | Tabs |
|---|---|
| **Assistant** | what to do next, one thing at a time |
| **1 Drawings** | Drawings |
| **2 BOQ** | BOQ items, Prepare (AI) |
| **3 Model** | Levels & heights, Rooms, Openings, Walls, Structure, Reinforcement |
| **4 Takeoff & Check** | Takeoff, Check |
| **More** | Project settings (the rule set, the model file), Changes, History |

**Prepare (AI)** is in the BOQ stage because it reads both what came before it, the drawings and
the BOQ, and what it proposes is then reviewed in the Model stage. A stage's link opens the tab of
it you had open last. Each tab keeps its own address (`#/p/<project>/rooms` and so on), so links
and bookmarks still open it.

Messages appear for a few seconds at the bottom left (an error stays longer; × closes it). A
question, such as "Delete this drawing?", is asked beside the button you pressed: answer it there,
or press Escape to cancel. Nothing waits on a browser popup.

**Undo last change** (top right) goes back to the newest version History keeps (see *History*):
it names the change and the time, and asks first. History keeps a version before every import,
drawing applied, accepted suggestion and restore, and one every 10 minutes while you edit, so
Undo may take back several edits made in those 10 minutes. The model as it was is kept as a
version too: **Undo last change** again brings it back. Lines you verified whose values change
are no longer verified, as after any restore. The undo is in the activity list. Undoing a drawing
applied also undoes what is recorded of it: the **Drawings** list shows the levels it was applied
to before, and the **Check** tab says again where it was read since. The drawing itself, its
revisions and your edits on it are not undone.

### The Assistant

**Assistant** is the first of a project's tabs, and a new project opens on it. It takes you from
the drawings to the Excel on one page, one thing at a time, so that you need not know which tab
comes next. At the top is where the project stands:

**1 Drawings and BOQ** > **2 Read** > **3 Your decisions** > **4 Needed from you** >
**5 Check and confirm** > **6 Excel**

Under it is what can be done now, in this order:

1. **What one click does.** **Read the project** puts each drawing into the model at its level, the
   floors in order, when its title says which level it is and nothing has to be asked; and asks
   the AI helper what the drawing reader left open (the questions of *Prepare (AI)*). It says first
   how many questions there are and what they send. Later, **Put it into the model** applies a drawing
   again with the names and tags you gave, and **Check with AI** has the AI look the BOQ items over.
   Nothing is sent before you press the button, and only once you have allowed AI for the project:
   the Assistant asks that once, and **Go on without the AI** is always there.
2. **What only you can say**, one card at a time ("1 of 12 left"), with the place cut out of the
   drawing where there is one:
   - what the AI read: what BuildMetric's own checks confirm can be accepted together, everything
     else is decided one by one;
   - which floor a drawing shows; a page to look at for prices before it may be sent;
   - a room without a name, a door or window without a tag: type it, and it is set on the drawing;
   - heights and sizes the takeoff says are missing. A value far from the usual is asked once more;
   - the finishes of the rooms and outside walls;
   - every other finding of the check before issue, with what puts it right.
3. **What to check and confirm at the end**: the values accepted from a reading, with their review
   notes; the lines in doubt; the measurement rules; the lines to verify. BuildMetric never
   verifies or confirms anything by itself.
4. **Get the Excel.** You can also export at any time before. What is still open is said in the
   workbook: a line without a quantity stays MISSING INFO, never a guess and never 0.

**Skip for now** leaves a card out while the page is open; **It is right as it is: set it aside**
(only where a finding may be right as it is) asks for a reason, kept as on the *Check* tab. Under the
card are **Everything left**, where any card can be taken first, **Comes after** (what waits for
something before it) and **What the AI could not read**.

The Assistant works without AI too: it leaves out what only the AI does, and asks you instead.
It keeps no list of its own: it is worked out from the project each time, so what you do on any
other tab counts at once, and every button on it does what the same button on its own tab does.

### Two windows, or two people

What you type is saved as you go. When the project was changed somewhere else since this page last
saved or opened it (another window, another person), your changes are not written over theirs: a
bar at the top says **Your last changes are not saved**, who changed the project and when, and what
differs. Nothing is lost while it is there. Choose:

- **Use the newer version**: this page shows it, and what you changed here since the last save is
  dropped;
- **Keep mine**: your version replaces the newer one, which stays in **History**. An estimate
  keeps no earlier versions, so there it replaces the newer one for good.

A page with nothing unsaved shows the newest version by itself when you come back to it. Leaving a
project or an estimate with changes that could not be saved asks first. Applying a drawing, an
import, a takeoff and an export save what you typed first, and do not start if it cannot be saved.
Two reviewers may verify lines of one project at the same moment: both are kept.

## 1. Create a project and upload drawings

A new project opens on the **Assistant**, where you can add its drawings and its BOQ and be taken
through the rest. This chapter and the ones after it say what each tab does, for when you want to
work there yourself.

On the **Drawings** tab, upload either of these:

- **A PDF exported from CAD**: vector lines and real text, not a scan. A PDF that keeps the
  CAD layers reads best; one without layers is read from its pens (see below).
- **A DXF file**: model space is drawn and read. If the file states its drawing units, the
  scale is exact. If not, the scale is worked out from the dimension text. Of the paper space
  layouts only their text is read (TEXT, MTEXT and block attributes), to fill the title block
  where model space does not give a field (drawing number, title, revision, and the level the
  title names); their lines and viewports are never drawn or measured. External references
  (xrefs) that are not bound hold nothing in the DXF: the Findings and the Check tab name them
  ("2 external references not bound: bind them in CAD and export again"). Bind them, or open
  the referenced drawing, and export the DXF again. Where the units it states are doubtful (the
  header says inches, the dimensions read as drawn in mm; or the plan would be 300 m long), the
  Findings and the Check tab say so and name the likely units: the scale is not changed until
  you choose (see **Scale** below). CAD tables, multileaders and multilines are drawn as their
  lines and texts; what is not drawn (attached pictures, regions, objects of other programs) is
  counted in the Findings and the Check tab: explode it in CAD and export again.
- **A DWG file (optional local converter)**: converted on this computer only if you have installed
  **ODA File Converter** or **GNU LibreDWG** (`dwg2dxf`) and then read like a DXF. BuildMetric
  includes neither program; set `BUILDMETRIC_DWG_CONVERTER` to the program's path (`off` disables
  it, `oda` or `libredwg` chooses which) if not found automatically.
- **A scanned PDF or image (PNG, JPEG, TIFF — assisted mode)**: scanned sheets have no vector
  lines or CAD text, so BuildMetric never guesses dimensions from them automatically. Calibrate
  the scale from two points of a known dimension, use the **Draw** tools (`draw room`,
  `draw wall`, `draw opening`, or structural draw tools) to trace spaces directly over the scan,
  and optionally tick **ocr** to read one cropped text/schedule box locally with Tesseract as an
  unconfirmed proposal. An image may have up to 80 million pixels (about A1 at 300 DPI), counted
  from the image itself, whatever DPI it declares; scan larger sheets in parts or at a lower
  resolution. The draw tools appear on a scan once its scale is set; on a vector drawing they
  appear once walls (or structural members) are read, after the layer roles are set.

For a PDF with several sheets, enter the pages to read: `1`, `1,3-5` or `all`. Each page is
read on its own.

**A PDF without layers** is read in *unlayered mode*, once the scale is known. The lines are
sorted by how they are drawn: wall faces are the heaviest pen, in parallel pairs 60-460 mm
apart, with their ends; filled small rectangles are columns; open arcs are door swings; thin
lines in a wall gap, jamb to jamb, are windows. Dashed lines (beams, things above), thin lines
and heavy lines with no partner are set aside, and so is the sheet frame. The groups appear
under **Layers** as "(no layer) ..." and can be given other roles like CAD layers. The
Findings start with what was sorted and how many lines went where. When every line has the
same pen, the reader says so: check the walls closely.

**A plan drawn at an angle.** When most of the wall-layer lines slope, all at one angle (a plan
set to true north, say), the page is read again turned by that angle, so the walls are square,
and the walls, rooms and openings found are turned back onto the page: sizes are as read square,
and the overlays draw each wall and opening by its turned outline. The first Finding says the
angle. A plan already square is read as it is. Wall lines at several angles (wings set at
different angles) are not turned: the Findings say so; crop each wing (**region**) and read it on
its own, one angle per crop. Room labels are read as written, along the plan or square to the
page. On a turned plan the grid lines are not shown (a wall's description still names its grid),
lines you draw (boundaries, walls) are taken along the plan's axes, and a room you draw by hand
is taken as the box round what you drew, square to the plan: check its size.

**Text drawn as lines.** CAD text in SHX fonts is often exported as strokes, not text. The
reader finds rows of such strokes and marks them on the plan (*text as lines*). If the
Tesseract OCR program is installed on this computer, it reads them there and its text is
used like any other: check what it read. Nothing is sent online for this, and the AI helper is
not used. Without Tesseract, the Findings say how many rows could not be read: re-export the
PDF with TrueType fonts or SHX text as text, or install Tesseract (set `BUILDMETRIC_TESSERACT`
to the program's path if it is not in the usual place; `off` turns OCR off).

## 2. Check what was read

Click a drawing to open its review. The plan is shown with coloured overlays, and each one can
be switched on or off:

| Overlay | What it shows |
|---|---|
| spaces | closed rooms found between the walls |
| walls | wall bands, from pairs of parallel lines |
| openings | gaps in the walls where a door or window sits |
| schedule, tags, labels | the door/window schedule, the D1/W1 tags and the room names with sizes |
| region | the part of the sheet read, when you cropped one plan out of it |
| exterior | the outside faces of the walls (purple): round the building, and round each courtyard, cut-out or space marked open to the sky |
| text as lines | text drawn as strokes (SHX): green if local OCR read it, orange if not |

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
- **Tags with a hyphen** (`D-1`, `SD-3`) are read like `D1`, and kept as the schedule writes
  them. Where the plan writes `D1` and the schedule `D-1`, they are read as one tag, the
  schedule's, and the Findings say so. A hyphenated grid, sheet or grade label (`A-1`, `WD-01`,
  `M-20`) is not taken for a tag.
- **Schedule rows for several types or members** (`D1,D2`, `W2/W3`, `C2, C3 & C5`,
  `C6 TO C8`) are read as a row for each, and the Findings list them. A type with a row of its
  own keeps it when a range goes over it. A row whose marks cannot be told for sure (`C1-4`,
  `F6 (2 NOS)`) is not read: the Findings and the Check tab name it, to enter by hand.
- **Metres and feet**: dimensions in metres (`3.60`, `3.6 m`) give the scale like those in mm,
  also beside short ones in mm (`230`); the scale's note says how many were in metres. Sills,
  lintels, widths and heights of a schedule may be `900`, `0.90`, `0.9 m` or `3'-0"`. A level
  (`+3.60`) is no dimension.
- **A flat inserted as a mirrored or turned block** (DXF): its room names, sizes and tags are
  read where the block puts them, and drawn so that they can be read on the page.
- **Faces a few mm out of line** are ignored when listing a room's wall lengths.
- **Hairline gaps**: a space that would be closed but for a gap under 50 mm (a line that stops
  just short of the one it meets, or two lines drawn side by side) is read as closed. No door or
  window is that narrow. The Findings say how many spaces this was done for.
- **Piers beside window jambs**: short blocks of wall no longer than they are thick, standing
  against a longer wall's face, are set aside rather than read as walls (they would otherwise
  split the wall at the window). The Findings count them; add them as extra lines if they are
  brickwork.

The panels on the right list what was read: rooms with sizes and areas, walls, openings,
schedule rows and the **Findings**. Click any row to see it on the plan. Read the Findings:
they say what could not be matched, such as a tag that is not in the schedule, a room label
outside any closed space, or dimensions that disagree with the stated scale.

- **measure**: tick it and click two points to check a length on the plan.
- **Layers**: if a layer was read wrongly, for example furniture taken as walls, give it the
  right role and press **Read again with these roles**. A layer marked **edge** holds lines
  that close a space without being a wall: the outline of a cut-out, courtyard or void open to
  the sky. Layers named like `CUTOUT`, `OTS`, `COURTYARD`, `VOID` or a floor or slab
  opening (`A-FLOR-OPEN`, `SLAB-OPEN`) are marked edge for you;
  railings are not, because a stair railing would split the stair hall.
- **Boundary lines**: a space that no wall closes on one side, such as a corridor open to a
  courtyard or an entrance with no door, is not found as a room. Tick **boundary** under the
  drawing and click the two ends of the open side. The line is drawn horizontal or vertical,
  and a line clicked a little short of a wall (up to 600 mm) is taken to the wall. Press
  **Read again with these boundaries**. The space is then found:
  - its open side is listed in the room's notes ("Open on 1 stretch(es) ...");
  - the open side is left out of its wall lengths, so no plaster, paint, skirting or tiles are
    measured along it;
  - areas closed only by edge or boundary lines (the courtyard itself) are shown as open areas,
    not rooms.

  The lines are kept with the drawing. Remove one in the list and read again to undo it.
- **Plan region**: for a sheet with several plans. Tick **crop** under the drawing and click
  two opposite corners around one plan, with its dimensions and its title, then press **Read
  this region**. The tags, room labels, scale and walls are read inside the region; the
  door/window schedule and the title block are read from the whole sheet, wherever they sit. A
  plan title written in or just under the region ("FIRST FLOOR PLAN") suggests the level.
  Boundary lines are dropped when the region or the page changes. For the next plan on the
  sheet, press **Copy this drawing for another plan** and crop the copy to it. **Read the whole
  page** removes the region.
- **Scale**: the scale used, and where it came from (the dimension text, the units a DXF states,
  or you). Walls, rooms and openings are read at this scale, so check it first. If it is wrong,
  you can do any of these:
  - type it (for example `1:100`) and press **Use this scale**;
  - tick **measure**, click the two ends of a dimension line, enter the length written on it,
    and press **Set from the measured line**;
  - for a DXF whose units were set wrongly in CAD, press **Use the dimension text, not the DXF
    units**.
- **Kind of drawing**: architectural plans read rooms, walls, openings and door/window schedules;
  structural drawings (`structural`) read footing, column, beam and slab schedules and layouts
  (set **Kind of drawing** and press **Read as this kind**, or pass `--structural` in the CLI).
  For structural drawings, pick footings, columns, beams or slabs on the overlay to set their
  mark or remove false positives, or use **draw footing**, **draw column** and **draw beam**
  under the plan. When applying a framing plan to an upper floor (e.g. `FF`), columns shown
  there are skipped unless you select a lower storey under **Framing-plan columns**.

  The reinforcement written in the schedules is read too: a column headed REINFORCEMENT, MAIN
  BARS, TIES, STIRRUPS, TOP, BOTTOM, MAIN, DIST, ALONG L or the like, or under a heading over
  two such columns (REINFORCEMENT over ALONG L and ALONG B), or a row of a column schedule
  with the marks across (MAIN BARS, TIES under each floor range). Bars by number (`4-16Ø`,
  `4 NOS 16 TOR`, `4T16`, `4-#16`) and at a spacing (`8Ø @ 150 C/C`, `2L-8Ø @ 150`,
  `T12@150`, `10 DIA AT 0.15 M`) are read, with `%%c` as Ø. `#16` is read as 16 mm (the
  Indian use) with a note, since a US bar #16 is another size; on a drawing in feet and inches
  it is not read. A spacing that changes along the member (`@ 100/150`, `UPTO 600, REST @
  150`, `AT ENDS ... AT MID`), a reference to a detail, and words not understood are listed
  in the Findings and not guessed. A cell with only `-` or `NIL` says there are none.

  The page is then read again. The dimension text is still checked against a scale you set,
  and the Findings say when the two disagree.

### Select and fix on the drawing

Click a room, wall or opening on the plan to select it (shift-click to add more; a drag pans).
A click on a row of **Rooms found**, **Walls found**, **Openings found** or **External faces
found** selects the same shape. The **Selected** panel shows:

- what was read: size, tag, area, and the reader's notes;
- **In the model**: the entries made from it once the drawing is applied. Click one to open its
  row on the Rooms, Openings or Walls tab;
- the **measurement lines** that use it, once the takeoff has run. Click a line to open it in
  the takeoff.

The same works the other way: in the takeoff, click a line's description (or ◎) to open the
drawing with what the line was measured from selected; on the Rooms, Openings and Walls tabs,
◎ does the same for a row.

When the reader missed or split something, fix it from the **Selected** panel:

- **Room name**: name an unnamed space (an electrical room, a store under the stairs), or
  rename one. Select several spaces to name them all at once.
- **Not a room (shaft, void)**: the space is left out of the rooms. **Open to the sky (duct,
  light well)**: also left out of the rooms, and its walls' faces become external faces, with
  an outline of their own. **A room** undoes either.
- **Tag**: give the selected openings another tag. For one D4 of several that is a D4P (a PVC
  door where the others are flush), select it, type `D4P` and choose D4 under **A new tag takes
  the size of**: the D4P type is added with the D4 size when you apply the drawing (change its
  size if it differs).
- **Not an opening** and **Not a wall**: remove a gap read as an opening (a passage split where
  partition ends line up, the open side of a recess), or a line pair read as a wall. Either
  way the spaces on both sides become one, and a tag near a removed opening is set aside
  rather than given to another opening.

To add what was not read, tick one of the draw tools under the plan:

- **draw wall**: click the two ends of the wall's centre line, then enter its thickness. An end
  clicked a little short of a wall is taken to it. The rooms either side are read again.
- **draw opening**: click its two jambs along the wall, then give its tag.
- **draw room**: click two opposite corners. Use it where no closed space was found; where a
  wall is missing, draw the wall instead, so no area is counted twice.

Every change is listed under **Edits on the drawing**, with how many shapes it found. Edits are
kept with the drawing and applied every time it is read: with other layer roles, another scale
or another plan region. An edit that finds nothing (the drawing changed) is shown in red and
never moved to another shape. Remove an edit to undo it. Edits are dropped when the drawing's
page changes, because they are kept at their place on the page.

Apply the drawing to the model again to use the edits, or after uploading a drawing revision.
What you set by hand on the entries read again is kept: finishes, heights, materials, sill
finishes, and names and tags you entered where the drawing gave none — also when a wall or room
shifted slightly or grew on a revision. This holds also for a room whose id changed because it
was named or resized on the drawing; the beams, openings and bar groups that refer to it are
updated.

**Sizes, counts and types you change are kept too.** Each entry read from a drawing remembers what
the drawing said. Change a value (STORE read as 5700 long, measured on site as 5500) and:

- the row's **Source** says so: `CAD_GEOMETRY`, *length by hand: 5500 (read 5700)*. The workbook's
  Trace says the same for every line measured from it;
- applying the drawing again keeps 5500, and its notes name what was kept;
- if the drawing itself says something else by then (5100 on a revision), your value is kept and
  the entry gets a **review note** with all three figures. Its lines are `NEEDS_REVIEW` until you
  keep your value or enter the drawing's, and clear the note;
- to go back to the drawing's value, type it in.

This holds for rooms, openings (their type, count, rooms and wall), walls, external faces, footing
and column types, footings, columns, frame beams, slabs, and the diameter, number, spacing, layer
and direction of bars. Door and window types are never changed by applying (see below). What was
changed by hand on an entry that is no longer read (a room that is gone) is named in the notes.
Entries applied by an older BuildMetric have no such record until their drawing is applied again.
If the drawing still reads as it did, what differs is taken as yours and kept. If it reads
differently, the drawing's value is taken, and a review note gives the one it replaced.

- **Uploading a drawing revision:** open the drawing and use the **Revision** panel. The
  previous PDF or DXF is archived (available to inspect or download), while your level, drawing
  kind, layer roles, scale, plan region, boundary lines and edits are carried over automatically.
  Any edit that no longer matches a shape on the new sheet is pointed out so you can remove or
  re-pick it before pressing **Apply to model**. When a baseline exists, re-applying shows the
  net changes and lapsed verifications with a link to the **Changes** tab.
  A drawing applied to several levels (a typical floor plan) is applied again to **each** of them:
  BuildMetric records every level, and the **Check** tab lists each one still measured from the
  earlier reading, with a button to apply it there.
- **A door or window type the schedule now sizes differently** keeps the model's size when the
  drawing is applied: its size may have been measured on site. The **Check** tab says so ("W1: the
  schedule on A-101.pdf, page 1 says 1500 x 1200 mm; the model has 1500 x 1500 mm") until you use
  the schedule's size there, type the right one, or set the finding aside with a note.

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
  grouped;
- the **external faces**: one entry per outline of the outside faces of the walls, round the
  building and round each courtyard, cut-out or space marked open to the sky. Each has its
  length along the walls and the openings in it. Stretches along edge or boundary lines (no
  wall) are left out of the length, and the Findings say how long they are.

If you apply a drawing to the same level again, the entries read **from that drawing** are
replaced. Entries you typed yourself are kept, and so are the values you set by hand on the
entries read again, sizes and counts included (see Select and fix on the drawing). The app asks
first, and says what is replaced and what stays.

**Several drawings on one level.** Entries read from another drawing are never replaced:

- a **schedule on a sheet of its own** adds its door and window types and leaves the floor as it
  is;
- the **parts of a floor** on several sheets (or cropped out of one) are each applied to the same
  level, one beside the other. Applied again, each replaces only its own part;
- a **new issue of a plan** belongs on the same drawing: upload it in the **Revision** panel.
  Uploaded as a drawing of its own, it is added beside the old one and the floor is measured
  twice. The question before applying says so, and the **Check** tab then lists the rooms and
  members drawn at the same place on two drawings;
- entries whose drawing is **not recorded** (you deleted the drawing, or an older BuildMetric
  applied it) are replaced, after the question names them. A sheet that shows nothing of the
  kind (a schedule) leaves them;
- entries **copied from another floor** (see *Floors alike*) stay beside what a plan of its own
  gives that floor. The question says so: if the new plan replaces them, cancel and take the
  copies out first.

**Delete** on the list of drawings says first how many entries of the model were read from the
drawing. They stay and are measured as before, but nothing shows their place on a drawing any
more: the **Check** tab lists them (**Entries read from … deleted on …**) until you upload and
apply the drawing again or set the finding aside, and the workbook's Trace sheet names the
drawing with "(deleted since)".

A structural drawing whose schedules give reinforcement also drafts **bar groups** for the
members on the level (footings, frame beams and slabs on it; columns on the columns' level),
matched by the footing or column type, or by the **Mark** of a frame beam or slab (`FB1`,
`S1`; set by the reader from the drawing's tags, or by you in the Structure tab). A schedule
with no scale (schedules only) gives bars to members already in the model, entered by hand or
read from another drawing. Each bar callout is a group: footing and slab bars along L or B
(MAIN and DIST of a slab: the short and the long span; `BOTH WAYS`: one group each way; TOP
and BOTTOM: one group each), column main bars along the height, beam bars along the beam,
ties as closed stirrups (rings on a circular column), extra and cranked bars without lengths.
What a schedule does not say is left empty, so those bars are `MISSING_INFO` until you enter
it: the laps and how far the main bars of columns, beams and slabs run on into other members
(`laps`, `from_member.bearing_mm`; footing bars and ties are drafted with 0), a direction not
written, a zoned spacing, a diameter not read. Every drafted group has a **review note**, so
its bars are `NEEDS_REVIEW` until you check them against the drawings and clear it (in the
**Reinforcement** tab, section 4, where you also complete what is missing). Applied
again, the schedule's values come from it again (with a note where they changed, and the
review note back), and what you entered or changed on the groups is kept; bar groups you added
yourself are never touched. Applying with bars turned off (`"bars": false`, or `--no-bars` in the CLI)
leaves the bar groups as they are.

## 4. Fill in what the drawing does not say

The banner at the top lists what is still missing, in words, each with an **Open** button to where
it is filled in. The line under it (the guide) names the next step.

- **Levels & heights**: for each level, set the plaster height, brick height, **external height** (for
  outside wall faces), and **storey height** (default height for columns). A level's id can be
  changed, and a finished floor repeated on others: see *Floors alike, and a level's id* below.
- **Structure**: review **Footing types (schedule)**, **Footings** (`excavation_depth_mm`),
  **Column types (schedule)**, **Columns**, **Frame beams**, **Slabs**, **Staircases** (with
  flights and landings), **Extra-height formwork areas** and **Lintels**. Clear a row's
  **Review note** once you verify a schedule-vs-drawing conflict: while a footing or column type,
  a footing, column, beam or slab has one, the lines of its concrete and formwork, its bars on the
  bar bending schedule and the steel items weighing them stay `NEEDS_REVIEW` (their quantities do
  not change). Use **Repeat columns to levels…**
  to copy columns from a lower storey explicitly onto upper storeys. Use ◎ on any row to jump
  to the drawing overlay and schedule row.
- **Reinforcement**: the bar groups of each member, as the bar bending schedule measures them.
  Nothing on this tab is worked out in the browser: the statuses, lengths, counts and weights
  come from the takeoff engine, for the model as saved, and update after each save. A bar
  group not finished yet, or whose member is not, is left out and listed with the bar issues.
  - **Members** lists the footings, columns, frame beams, slabs and staircases with their size
    and their bar groups. Click one to list only its bars, or press **Add bars** to start a
    group for it; **Add bars of no member** is for bars no member holds (give **Members
    alike**). The **Bars (n)** link at the end of each row of the Structure tab opens the same
    list. The bars can also be listed by level and diameter.
  - **Bar groups** has a row for each group: its mark, diameter, shape, count and laps, and the
    engine's status, cutting length, number of bars and total length. **Clear** removes a
    review note once the bars are checked against the drawings. **Other direction** adds the
    same bars running the other way: a new group, entered by you, along B for bars along L (or
    along L for bars along B), with `along L` and `along B` swapped in its mark. **Duplicate**
    copies a group. **Lines** opens the takeoff lines that weigh it.
  - Click a group's id to edit it: its level, member, mark, diameter and layer; its shape,
    chosen from ten pictures, with a large sketch lettered a to f; its segments, typed in mm or
    taken **From the member's size** (the way the bars run, the cover, a leg, and how far they
    run on beyond each end); the bars in each member, or a spacing (the span and end distance
    are the member's and the cover when left empty); the laps, lap length and hook allowance
    (the rule set's when empty). A value left empty that the bars need is shown red, and they
    are MISSING INFO until it is given. **Computed by the engine** shows the segments, hooks,
    bend deductions, laps, cutting length, bars and total length, with the engine's notes.
  - **Totals by diameter**, for the whole schedule and for each level, the **Steel abstract**
    (what the schedule weighs against what the steel items bill) and the **Bar issues** are
    the engine's too. Bars missing information are not counted; their diameter says MISSING
    INFO.
  - ◎ shows on the drawing the schedule cell a group was read from. On the drawing, the
    **Bars** column of a structural schedule and a selected member list their bar groups. In
    the takeoff, **Bars** on a steel line lists the groups it weighs, and the **Bar bending
    schedule** panel gives the totals by diameter.
- **Rooms**: the finishes of each room. A finish is a short key, such as `vitrified` or `cp12`,
  that links the room to a BOQ item with the same calculator and key. Use **Set a finish for
  every room** to fill a whole group at once, or **Finishes by room name**: a row for each room
  name, a column for each kind of finish. Choosing a finish in a cell sets it for every room of
  that name. Where they have none, the cell shows in grey what the consultant memory proposes
  (choose the consultant on the Prepare tab; nothing is sent), or else what the AI suggested when
  you pressed **Ask the AI for the empty cells** (one request: the room names and the finish keys
  and descriptions of the BOQ items). **Accept n** at the head of a column sets that column's grey
  cells, each room with a review note. A finish a room has is never replaced by a proposal: a
  different one is shown beside it ("memory says kota"), and stays a suggestion. An L-shaped room is entered as its bounding
  rectangle with **cut-outs**. Check the cut-outs the reader proposes.

  A room with wall tiles (a `dado` finish) needs its **Dado ht**, and a room with skirting its
  **Skirting ht**. Plaster and paint are then measured above them, as the rule set says.

  **Beams below the slab** lists beams that drop below the slab inside a room, from the
  structural drawings: the room, the length, the depth below the slab, and the sides exposed
  (2, or 1 for a beam along a wall face). Where the rule set says so, their sides are measured
  with the room's ceiling plaster: Nos = sides × beams × rooms of the row, × length × depth.
  Their soffits are inside the room's L × B already. A **ceiling paint** finish (`ceiling_paint`:
  distemper, whitewash, emulsion on the ceiling) measures the same way, its beam sides by its
  own rule (`ceiling_paint.measure_beam_sides`, a draft in the supplied rule set that mirrors the
  plaster's: confirm it with the engineer). A beam in a room with neither a ceiling plaster nor
  a ceiling paint finish is reported.
- **Openings and Walls**: check the host wall, the rooms on either side and the wall thickness.
  In the opening types, set **Leaves** to 2 for a double door: items that count leaves use it.
  Walls are measured as brickwork unless you say otherwise. **Set the height or material of
  many walls** chooses walls by level, thickness and grid line and sets their brick height (for
  example 2100 for toilet partitions, or floor to beam bottom under a deeper beam) or their
  material; an empty height goes back to the level's brick height.
- **External faces** (Walls tab): check each outline's length and openings against the
  drawing (◎), and give it **Finish** (of an `external_plaster` item) and/or **Paint finish**
  (of an `external_paint` item). Bulk setters apply plaster or paint finish across all faces.
  A face's own **Height** overrides the level's external height, and **Count** stands for
  identical outlines (three ducts alike). Use **External face steps & gables** below the table
  to replace uniform height with stepped horizontal bays (each with its own height and optional
  openings) and/or add triangular **gable** peaks (`0.5 × base × rise`), or mark a face
  **Gable only**, or review and apply proposals read from an **Elevation drawing** (under
  **Drawings** -> set kind to Elevation drawing -> inspect bays/gables/datums -> click **Apply
  selected proposals**; reading an elevation never changes the model automatically). An outline or
  finish no item measures is reported.
- **BOQ items**: import them from the tender's Excel or CSV file. A preview is shown first, and
  you tick the rows to add.
  - A file in the old Excel format (`.xls`) is not read: the app says so and how to save it as
    `.xlsx` first. A new workbook that a portal only named `.xls` is read as it is.
  - Every sheet is read. An item that appears again on another sheet (in the abstract or a
    measurement sheet) is read once. Untick a sheet under **Sheets to read** to leave it out
    (for example a measurement sheet whose lines would otherwise be listed).
  - Rows without an item number usually belong to measurement lines, so they start unticked.
  - The agreement or BOQ number is taken as the item number, not the serial number. In the item-rate
    sheet of an e-tender portal it is the other way round: **Item Code / Make** only counts the
    lines (`item1`, `item2`, ...), so the numbers are taken from **Sl. No.**, and the preview says
    so. A header over two rows (`Quantity` over `Unit`) is read, and the line that numbers the
    columns (1, 2, 3, ...) is left out.
  - An item number is read as its cell shows it: 13.10 stays 13.10, also where Excel keeps the
    number 13.1 and only shows it with two decimals. Where the cell itself shows 13.1, that is
    what the file says. A number Excel has turned into a date (3-4 typed into a cell) is left for
    you to enter, and the preview names the row. In a model or estimate file you write yourself,
    `code: 9.10` is item 9.10 with or without quotes. Only a number that has lost its last zero
    before BuildMetric reads it (a program that wrote 9.1 for 9.10) cannot be told from 9.1.
  - A part of an item comes with the text of its item: `13.4.1 | 1:6 | sqm` under `13.4 | 12 mm
    cement plaster of mix` is read as `12 mm cement plaster of mix: 1:6`. A line is a part of the
    numbered text above it when its number goes on from that one's (13.4.1 or 1.01, never 13.10
    from 13.1) or is only a letter: `(a)` under 5.1 becomes 5.1(a). A description written over
    several rows is one item. Parts without a number say whose they are, and start unticked. Heads
    of the schedule (`Sub Head: Finishing`, `EARTH WORK`) are shown over their items and are not
    put in their descriptions.
  - A numbered line without a unit is never dropped without a word: with a quantity it is listed for
    you to choose the unit, and one with nothing below it is named above the list.
  - Common unit spellings (`Meter`, `Sq. Mtr`, `Cu.M`, `No's`, `per sqm`) are recognised; a unit
    such as `100 sqm` is not, because its rate is for a hundred: choose the unit yourself. `MT` (and
    `M.T.`, `tonne`) is read as the metric tonne, as estimates use it, never as metres.
  - A project takes the item numbers, descriptions and units only. The file's quantities,
    rates and amounts are read by an estimate's **Agreement** tab (see "The agreement in the
    app" below).

  For each item, choose the calculator that measures it and the finish key it applies to. An
  item that BuildMetric does not measure can be removed or entered as a manual item. The list
  names the calculators in groups (**Wall plaster**, **Wall paint**, **Doors and windows**, ...);
  this guide gives the name the model file uses (`wall_plaster`, `wall_paint`, `openings`).

  **More**, at the end of a row, opens the fields that calculator takes: material and thickness for
  brickwork, kinds, tags and frame for doors and windows, diameters for steel, levels for any. What
  is set there is said beside the button, so nothing set is hidden. It reads **Fill in** and opens
  by itself while something the calculator needs is missing. The Rooms and Openings tables have it
  too, for a room's own heights, cut-outs and wall lengths, an opening's wall thickness, and the
  review note.

  In every table, **Enter** keeps what you typed and goes to the same column of the next row,
  **Shift+Enter** to the row before, and the up and down arrows do the same where the cell has no
  list of its own; **Tab** goes along the row.

  - **Paste rows from Excel**: under the BOQ items, an item's typed lines, the rooms (and a room's
    extra lines), the walls and the opening types. Copy the rows in Excel, with their headings if you
    can, and paste them there, or straight into a cell of the table. Before anything is added you see
    every row as it was read:
    - which column each pasted column was taken for (change it in the list above it; one that is
      **(left out)** is not added, like the quantities, rates and amounts of a tender);
    - whether the lengths are in metres or millimetres (they are shown in mm);
    - what the rows do not say and so is the same for all of them, such as the level and the count;
    - rows left unticked, with the reason: a number the table already has, a heading without a unit,
      a total. Tick them if they are wanted.

    The rows are added below, as new ones: nothing in the table is changed or replaced. A value that
    is not understood (`12'6"`, an unknown unit or level) is added as written and marked red, and its
    row is not measured until you correct it. Excel copies what its cells show, so 5.6975 shown as
    5.70 arrives as 5.70. **Undo last change** takes the rows out again. For a whole tender file,
    **Import items from the BOQ file** also reads its sheets.

  - **Items not measured yet** (calculator `not_measured`): the items of an imported BOQ arrive
    like this, so a tender of 60 items needs no choice before the takeoff runs. Such an item is
    listed in the takeoff and in the workbook as **Not measured** with a MISSING INFO line, never
    as 0. What is derived from it, priced with it or added up over blocks says so too. The check
    before issue lists the items left (`ITEMS_NOT_MEASURED`, must be fixed), and the workbook
    stays a DRAFT until each has a calculator, or is removed. Extra lines entered on such an item
    are measured, and it still counts as unfinished.

  - **Wall tiles** (calculator `dado`) measure the rooms whose `dado` finish is the item's
    key, up to each room's dado height. Openings in the tiled zone are deducted on each tiled
    face, and their jambs are added, as the rule set says.
  - **Doors and windows** (calculator `openings`) choose opening types by **Tags** (`D1 D2`)
    or by **Kinds** (`door`, `window`, `ventilator`, `glazing`, `opening`). They give one line
    per type and level:
    - in Sqm, width × height; with **Frame (mm)**, the shutter inside a frame that wide
      (width − 2 × frame, height − frame, or − 2 × frame where the frame has a sill member);
    - in Rmt, the frame: 2 × height + width, plus the width again for a sill member;
    - in Nos, the openings, or their leaves when **Count** is set to `leaves`.

    Which kinds of frame have a sill member is a rule of the rule set. An opening whose type
    is not in the schedule gives a MISSING INFO line, because its size is unknown.
  - **External plaster & external paint** (`external_plaster` selecting `Finish`, and
    `external_paint` selecting `Paint finish`) measure the external faces — rectangular height,
    horizontal steps, plus any triangular gable peaks — less the openings listed with each face
    or step, according to the rule set's opening bands and (for painting) `surface_factor` (1.0
    for flat surfaces unless a textured/corrugated multiplier is confirmed in the rule set). In
    the supplied rule set: none up to 0.5 m²; half of it up to 3 m² (the inside face has its own
    finish); over 3 m², all of it, with the reveals (jambs, soffit and sill) added at half the
    wall thickness. A contract with different deduction bands or a painting surface coefficient
    needs an edited rule set (see Measurement rules).
  - **Footings** are read from a structural drawing (sections 2 and 3), or entered in the
    **Structure** tab or the model file (`examples/sample_frame.yaml` is a worked example): a
    footing schedule, `footing_types`, and the `footings` of each type with their
    count and excavation depth (ground to the bottom of the PCC bed). A footing type is a pad
    L × B, `depth_mm` deep, with optionally a sloped top (`slope_height_mm` up to
    `top_length_mm` × `top_breadth_mm`) and a pedestal on it, and a PCC bed under it:
    `pcc_thickness_mm` (0: no bed) and `pcc_projection_mm` beyond the footing on every side
    (0: flush). A bed left blank is not assumed: what needs it says MISSING INFO. Four
    calculators measure footings, each selecting footing types by **Tags** (empty: all):
    - `excavation`: Nos × (L + 2 × side) × (B + 2 × side) × depth, side being the rule set's
      working space, beyond the PCC bed when the rule set measures it from the bed;
    - `footing_pcc`: the bed, Nos × (L + 2 × projection) × (B + 2 × projection) × thickness;
    - `footing_concrete`: the pad, the sloped top as a frustum, and the pedestal. The column
      measured with the columns starts on top of the pedestal;
    - `footing_formwork`: the sides of the pad, the pedestal and (by the rule set) the PCC bed,
      Nos × 2(L + B) × height. A sloped top is not formed up to the rule set's inclination
      (30° in the supplied rule set); a steeper one says MISSING INFO, for an extra line.

    The filling of the trenches is a derived item: the excavation, less the PCC bed, less the
    footing concrete (group `Footings`). Enter the foundation as a level of its own.

    **Lifts** (optional): where the contract pays an "extra for every additional lift" (CPWD:
    lifts of 1.5 m), set `excavation.lift_stage_mm` (for example `1500`) in your rule set, with
    its source (for example "CPWD extra for every additional lift of 1.5 m - confirm clause
    with engineer"). Each footing's excavation is then one line per stage from the ground down,
    `Footing (FA), lift 1 (0 to 1.5 m)`, `lift 2 (1.5 to 3 m)`, `lift 3 (3 to 3.4 m)`, in the
    groups `Footings, lift 1`, `Footings, lift 2`, ... Their depths add up to the footing's
    depth exactly, and with `round_at: item_total` their volumes to the whole volume; with
    `round_at: line` each lift is rounded as every line is. The extra-for-lift item is then
    derived from those groups: factor 1 on lift 2, 2 on lift 3, and so on. The supplied rule
    set leaves it out: one line per footing, as before (a derived line from group `Footings`
    finds no such group once lifts are set, and says so).
  - **The frame** (columns, frame beams and slabs) is read from structural drawings too, or
    entered in the **Structure** tab or the model file (see `examples/sample_frame.yaml`):
    - a column schedule, `column_types` (width × depth, or a diameter), and `columns`: a count
      of one type through one storey. A column's height is its `height_mm`, or the level's
      `storey_height_mm`: from the top of the floor (or of the footing or its pedestal) to the
      top of the floor above. A column on a footing with a pedestal starts on top of the
      pedestal, which is measured with the footing;
    - `frame_beams` (not the `beams` measured with the ceiling plaster): length clear between
      the columns, width, overall depth, the thickness of the slab they carry, and
      `on_ground` for tie and plinth beams cast on the ground;
    - `slabs`: panels L × B × thickness, as measured (clear between beams where beams are
      measured their full depth), with their `openings`; a chhajja or sunshade is a slab too;
    - `lintels`: rules naming the openings that have lintels, by type (`tags`) or `kinds`, with
      their depth and bearing on each side. The lintel is (width + 2 × bearing) × the wall's
      thickness × depth; nothing is assumed, so a blank depth, bearing or wall says MISSING
      INFO. Whether brickwork deducts them is the rule set's to say (see *Lintels in
      brickwork* below); as supplied it does not.

    Eight calculators measure them, two per member: `column_concrete` and `column_formwork`
    (2(b + d) × height, or π × d × height), `beam_concrete` and `beam_formwork` (soffit and two
    sides; two sides only for a beam on the ground), `slab_concrete` and `slab_formwork` (the
    soffit), `lintel_concrete` and `lintel_formwork` (soffit and two sides). Each member's lines
    are a group (Columns, Beams, Slabs, Lintels), so one item can measure several members with
    **Also measures** and still show each; split items by level with **Levels** (up to plinth,
    above it). Which member a junction is measured with is a rule: columns their full storey
    height or to the slab soffit, beams their full depth or below the slab, beam formwork's
    sides below the slab or full depth, the soffit of a beam on the ground formed or not.
    Openings in slabs are deducted above the rule set's thresholds (0.1 m² for concrete,
    0.4 m² each for formwork, in the supplied rule set). A mix of junction rules that measures
    the slab over a column twice, or not at all, is reported.
  - **Staircases** (`staircases`), each on the level it starts from, with its `waist_mm`:
    - `flights`: width, and the inclined length (`inclined_length_mm`), or the horizontal
      `going_mm` and vertical `rise_mm`, from which the length √(going² + rise²) is computed
      exactly (the workbook writes it as `=SQRT(2.7^2+1.6^2)`); `steps` with their `tread_mm`
      and `riser_mm`; `side_edges` (0, 1 or 2 sides not against a wall); `risers`, if the
      edges count another number of risers than steps;
    - `landings`: L × B, `thickness_mm` (blank: the waist), `edge_mm` (a free edge), and
      `on_ground` for a landing cast on the ground (no soffit formwork);
    - landing beams are frame beams with `landing: true` and the waist as `slab_thickness_mm`:
      their depth below the waist, or overall, by the rule set (`concrete.landing_beam_depth`).

    `stair_concrete` measures the waist slabs (Nos × inclined length × width × waist), the
    steps (Nos × width × tread × riser / 2) and the landings; `stair_formwork` the flights'
    soffits; `landing_formwork` the landings' soffits; `edge_formwork` (in Rmt) the open sides
    of flights, the risers, and the free edges of landings and slabs (`edge_mm` on a slab), up
    to the rule set's thickness (200 mm in the supplied rule set; a thicker edge says MISSING
    INFO).
  - **Extra for height** (`extra_height_areas`): plan areas whose formwork is propped higher
    than usual (a stair well, a double-height hall), with their `prop_height_mm`.
    `extra_height_formwork` measures each area once for every stage (1 m or part, in the
    supplied rule set) above the rule set's height (3.5 m); an area at or below it gives
    nothing, and is listed.
  - **Reinforcement** (`bar_groups`, drafted from the schedules of a structural drawing (see
    section 3), or entered in the **Reinforcement** tab or the model file): each group is bars
    of one mark in a member (a footing, column, frame beam, slab or staircase entry, whose count it
    takes) or in no member (give `members`): a diameter, a shape (`straight`,
    `straight_hooked`, `l_bar`, `u_bar`, `crank`, `stirrup`, `ring`, `link`, `chair`, or
    `custom` with its own bends and hooks), its segments a to f in mm or `from_member` (to
    derive segments and spacing spans from footing, column, beam or slab dimensions and the
    rule set's `bbs.cover_mm`), the bars in each member (`per_member`, or `spacing_mm` along
    `span_mm` with `end_mm` at each end), and laps. The cutting length is the segments, plus
    the hooks and laps, less the bends, as the rule set says: in the supplied rule set nothing
    is deducted at bends, each stirrup or tie hook adds 10 diameters (at least 75 mm), laps
    are 50 diameters, cutting lengths are not rounded, and the kilograms of each diameter are
    its metres times the IS 1786 nominal mass, rounded to 3 decimals. A diameter with no mass
    in the rule set is not weighed (`MISSING_INFO`); bars over the stock length without laps,
    double mats without chairs and steel ratios (`kg/m³`) outside the indicative bands are
    flagged. The schedule is in the takeoff's JSON (`bbs`) and on the workbook's **BBS**
    sheet: a row per bar group (its segments a to f, hooks, bend deductions, laps, cutting
    length and total length, each a formula of the row), a column of metres for each diameter,
    and below them, for each level and for all levels, the metres, the unit weight, the
    kilograms (`ROUND(metres x kg/m, 3)`) and the tonnes of each diameter.
  - **Steel items** (calculator `reinforcement`, unit `MT` or `Kg`): the weight of the bars on
    the bar bending schedule, one line for each diameter at each level, whose L is that
    level's tonnes (or kilograms) on the BBS sheet. `Diameters` chooses the diameters an item
    weighs (for example `8` in one item and `10, 12` in another); empty weighs every
    diameter, and `Levels` splits the steel by level. A diameter weighed by no steel item, or
    by two, is flagged on the Review sheet. A diameter with no mass in the rule set gives a
    `MISSING_INFO` line, and bars missing information make their diameter's line
    `NEEDS_REVIEW`. In the supplied rule set (`bbs.item_round_at: item_total`) a steel item's
    lines and level totals are not rounded, only its total (to 3 decimals), so the lines add
    up to the BBS sheet's tonnes; finishes and concrete keep their own rounding
    (`rounding.round_at`). Set `bbs.item_round_at: line` to round each steel line instead.
  - **Steel Abstract** (a workbook sheet, with steel items): for each diameter, the BBS
    sheet's metres, unit weight, kilograms and tonnes, against the kilograms the steel items'
    lines bill (summed from the Measurement sheet) and the difference; then each steel item's
    total in tonnes, and the items against the schedule. Every number is a formula linked to
    the BBS and Measurement sheets. A diameter the steel items do not bill once, as each level
    weighs it, is reported (`STEEL_NOT_RECONCILED`); a difference of rounding alone (each
    level's kilograms, each item's total) is shown on the sheet only.
  - **Also measures** lists the further calculators of an item that measures more than one
    thing, such as a floor and its skirting under one item number. Set them in the model
    file, under the item's `also:`.
- **Extra measurement lines**: lines the drawing cannot give, such as a ledge, a column offset,
  or an item measured by hand. Add them under the BOQ items table for an item, or under the
  rooms table for one room and calculator. Quantity = `Nos` × each dimension given; a negative
  `Nos` is a deduction. A manual item is measured only by its extra lines.
  - **Form**: a line can take another shape than `Nos × L × B × H`, written with its own
    formula in the workbook:

    | Form | Quantity | For example |
    |---|---|---|
    | `perimeter` | Nos × 2(L + B) × H | formwork to the four sides of a column or footing |
    | `u_section` | Nos × L × (B + 2H) | formwork to a beam's soffit and two sides |
    | `two_sides` | Nos × 2 × L × H | formwork to a beam cast on the ground (no B) |
    | `frustum` | Nos × (L + B) × H, with L = A1 + A2, B = √(A1·A2), H = h/3 | the sloped part of a footing: L × B at the bottom, Top L × Top B at the top, H high |
    | `circle_area` | Nos × π × L² / 4 × H | a round column, L its diameter (no B) |
    | `circumference` | Nos × π × L × H | its formwork |

    A frustum's L, B and H are written in the workbook as formulas of its two ends and height
    (`=1.5*1.8+0.5*0.6`, `=SQRT(1.5*1.8*0.5*0.6)`, `=0.25/3`), as measurement sheets write
    them, and its quantity is computed from the exact ends.
  - **Group**: an item's lines can be put in groups (Footings, Columns from foundation to
    plinth, ...). Each group gets a heading and its own total in the workbook; the item total
    adds up the lines, not the group totals.
- **Derived lines**: a line whose L is the total of another item, or of one group of its lines,
  with a factor as its Nos: filling as the excavation (factor 1), less the PCC (−1), less the
  concrete in the footings (−1, group Footings); an "extra for" item on a share of another
  item's quantity (0.25). Add them below an item's extra lines; an item whose calculator is
  `derived` is measured by them alone. The two items must be in the same unit, and items may
  not derive from one another in a circle. In the workbook the L cell refers to the other
  item's total cell. If that total has lines to review or missing, the derived line is marked
  NEEDS REVIEW; if the group does not exist, MISSING INFO.
  - **Thickness (mm)** on a derived line is its B, and is allowed only where it changes the
    unit: a total in Sqm into this item's Cum (m² × m), or a total in Rmt into Sqm (m × m).
    Any other change is refused, and so is a thickness on a line whose unit does not change.
    In the workbook B is the thickness and the quantity is `PRODUCT(D:G)` as on every line.
- **Same as another item** (calculator `same_as`, the **Same as** column): the item measures
  the lines of the item it names again, line for line, in the same unit: a primer or putty
  under a paint, a ceiling paint over the ceiling plaster's rooms when the BOQ says so. Each
  copied line keeps its dimensions, entities and status, and notes "As item 9.". Its
  **Levels**, extra and derived lines apply as on any item. It is not a second item claiming
  the same rooms, so no overlap is reported. The item it names must exist, be another item, in
  the same unit, and not a reinforcement item (steel is billed once by its diameters); items
  may not copy or derive from one another in a circle.
- **Common items made from these** (every one a draft until the engineer confirms how the
  contract measures it):
  - *PCC 1:4:8 under floors* (sub-base): a derived item in Cum from the flooring item, factor
    1, **Thickness** the bed's (75 mm: 23.040 m² × 0.075 = 1.728 m³). Floors laid without
    that flooring (a store, a plinth protection) need their own lines.
  - *Filling under floors / plinth filling*: as the sub-base, the thickness the filling's depth.
  - *Anti-termite treatment*: a derived item in Sqm from the flooring (or the plinth area as
    an extra line), no thickness; the treatment to the trenches as extra lines.
  - *Damp-proof course*: a derived item in Sqm from an item in Rmt giving the walls' length at
    plinth (a manual item, or extra lines), **Thickness** the wall's width. Doorways the DPC
    does not run through are deducted by hand (negative extra lines).
  - *Roof waterproofing*: extra lines with the roof's plan area (or a derived line, where the
    engineer accepts another item's total as that area); the upturns at the parapet as extra
    lines.
  - *Parapets, chajjas, railings and grills, strip footings*: extra or manual lines (parapets
    also as external faces; chajjas as slabs). Their corner and junction rules (centre-line
    lengths of strip footings, parapet corners, chajja returns) are not built in: they wait on
    the engineer, so each line says how it was worked out.
- **Levels** of an item: an item measures every level unless its **Levels** column names some,
  such as the work up to plinth level in one item and above it in another. Enter the
  foundation and plinth as levels of their own for this. Extra and derived lines keep the
  level written on them.

The **Show on the drawing** button next to a room or opening shows where it was read from.

### Floors alike, and a level's id

**Repeat a floor** (Levels & heights tab) copies a finished floor onto others in one step, so that
1F entered, named and finished once gives 2F, 3F and 4F:

1. Choose the **floor to repeat**. Tick the levels it goes on, or **Add a new level**: the next
   floor's id and name are proposed, and you can change both. A new level takes the heights of the
   floor repeated; one that is there keeps its own, and takes only those it lacks.
2. Choose what is copied: rooms, openings, walls and outside faces (with ceiling beams);
   columns, beams, slabs, stairs and their bars; the lines typed for BOQ items on the floor.
3. Press **Show what is copied**. Nothing is copied yet. It counts what goes to each level and
   names what is there already, what is not finished, the review notes that go with it, and what
   is left out: footings, beams cast on the ground and their bars, and lines that take the total
   of another item. An item measured on some levels only is ticked to measure the copies too,
   unless another item measures the same there.
4. Press **Repeat 1F on 2F, 3F, 4F**. A level that is not empty is asked about first: what is on
   it gives way to the copies. **Undo last change** takes the whole step back.

Each floor then has rooms, walls and openings **of its own**, not a multiplier: every floor has its
own lines in the takeoff and the workbook, and one room of 4F can be changed without 2F and 3F.
What to know of the copies:

- **nothing copied is verified**. Review notes are copied and cleared on each floor;
- the **Source** column says "copy of 1F" (point at it for the entry), and the Trace sheet names
  the entry copied;
- the **drawing** the floor was read from is recorded as applied to the copies too, as one typical
  floor plan. Read again (a revision, a name you gave a room), it makes every one of them out of
  date: the **Check** tab has a finding, with its own **Apply again to 3F**, for each. What you
  changed by hand on one floor is kept there. Copies of entries typed by hand, or whose drawing
  is not the floor's own, say no drawing gave them;
- **changed later** by hand, the floor repeated and its copies are compared: the **Check** tab says
  what was changed on 1F since 2F was repeated from it. Nothing is changed by itself: make the
  same change there, repeat the floor again, or set the finding aside where 2F is to differ;
- check each floor against **its own drawings**: columns, beams and bars often change from floor to
  floor.

To give a level **another id**, type it in the level's row. The question names what goes with it:
the entries on it, the BOQ items that name it and what is recorded of the drawings applied to it.
**Undo last change** takes it back whole. An empty id, one another level has, or one with anything
but letters, digits, `-`, `_` and `.` is refused, and nothing changes. To BuildMetric the lines are
then those of another level, so:

- lines you **verified** on it have to be verified again (the question says how many);
- a **baseline** never changes: compared with one from before, its lines are listed as removed and
  those of the new id as added;
- findings you **set aside** on the Check tab may come back.

The ids of the entries (`1F-STORE-5700x3000`) stay as they are: they are names, not where the entry
is. **Deleting** a level (× on its row) takes what is on it too, once you confirmed how much that is.

## 5. Run the takeoff, verify and export

The **Takeoff** tab measures the model as saved: an edit not saved yet is saved first, and every
save measures again, so the quantities shown always follow the latest change (**Run takeoff**
measures again by hand).

**The model need not be finished.** One blank row does not stop the takeoff: what is finished is
measured, and what is not is left out and named, never counted as 0 and never guessed.

- A room, wall, opening, face, member or bar group with a value missing (or wrong) is left out.
  Every BOQ item that would measure it gets a MISSING INFO line naming the row and the reason, so
  its total says it is incomplete, and the row is an error of its own (`ROW_NOT_FINISHED`).
- What the row touches needs review: the walls and rooms an unfinished opening would be deducted
  from, or an opening whose room is left out. An opening without its type gives a MISSING INFO
  line wherever it would be deducted.
- A BOQ item with something missing (its finish key, its lines) stays on the list as **Not
  measured** with the reason; one line of it not finished leaves out that line alone. An item
  whose number is blank or used twice is listed as `(row 12)` or `3.1 (row 12)`.
- A level keeps what is right about it: without its plaster height, the lines that need the height
  say MISSING INFO and the others are measured.

The banner at the top lists everything not finished. The workbook can be exported as a draft at any
time: every sheet says DRAFT, and the check before issue never says "ready" while a row is left out.
Only a model with no level or no BOQ item has nothing to measure. On the command line a model file
is still refused until it is complete.

Each line shows its working (`Nos`, `L`, `B`, `H`) and a status:

| Status | Meaning |
|---|---|
| CALCULATED | worked out from complete input |
| NEEDS REVIEW | worked out, but a choice was made you should confirm (the note says which) |
| MISSING INFO | cannot be worked out; left out of the totals until the input is given |
| VERIFIED | you have checked this exact line |

Tick the lines you have checked against the drawing and press **Verify ticked**. Lines that are
still CALCULATED can be verified with **Verify all CALCULATED lines**. If a line changes later
(a size, a count or a rule), its verification lapses and the line has to be checked again. It
lapses too when the line gets a doubt it did not have when you checked it (a review note on its
room, its type or its item, say), though the quantity is the same: the line's notes then say when
it was verified and that it has to be checked again. A line you verify with its note showing stays
verified, and the open note stays listed on the **Check** tab until it is cleared. Verifications
given before BuildMetric kept the notes with them do not cover a NEEDS REVIEW line: verify those
lines once more.

**Show** lists only the lines of one kind (to look at: MISSING INFO, NEEDS REVIEW and
UNSUPPORTED; not verified; or one status), opening the items that have them; **Item** lists the
items whose number or description has the words typed. Each issue below the abstract has buttons
to where it points: **Item n** opens that item's lines, marked; **Open R2** opens the entry's
row; ◎ shows it on the drawing. The **Check** tab's findings have the same buttons.

The strip under the tabs says what to do next. Once the model is complete it follows the check
before issue (the **Check** tab's findings, counted by the server after each save): it says
**Ready to issue** only when nothing must be fixed, every line with a quantity is verified, the
rule set is confirmed and no finding is left to check. Setting a finding aside never hides an
unverified line or an unconfirmed rule set.

**Export Excel…** first shows the same check: what must be fixed, what to check before issuing,
how many lines are verified and the rule set's status. It is titled **Ready to issue** only as the
strip says so; otherwise you can still download the workbook (lines not ready are marked as draft
lines). Then it writes the workbook, with these sheets:

- Summary
- Measurement: every line, with formulas that recompute the values
- Abstract, with a check column that must read 0
- BBS, with bar groups: the bar bending schedule; and Steel Abstract, with steel items: the
  steel of each diameter on the schedule against what the steel items bill
- Schedules
- Review: every rule each quantity depended on, with its source
- Trace: every line by its Ref, with the rooms, walls or openings it was measured from, how
  each was obtained (read from the drawing text or geometry, or entered by you), which values were
  changed by hand since, with what the drawing says (`CAD_GEOMETRY [by hand: length_mm 5500
  (read 5700)]`), which entry of another floor it is a copy of (`[copy of 1F-STORE-5700x3000]`),
  the drawing and page it was read from, and the rules applied

A workbook says whether it is a draft. Until every line with a quantity is verified, no line
needs review or misses information, there is no error, and the rule set is confirmed, every sheet
prints with a page header such as `DRAFT: 114 of 114 line(s) not verified · 3 line(s) need review
· rule set DRAFT_UNCONFIRMED`. The top of the Summary then says **Readiness** (the same open
points) and **To issue** (what is left to do). Without them, the Summary states only the facts,
for example `12 of 12 line(s) verified by a reviewer · rule set india_pwd_default@0.10.0 CONFIRMED
by A. Engineer, EE on 2026-12-18`. BuildMetric never marks a workbook verified on its own: the
verifications are a reviewer's, and the confirmation is the engineer-in-charge's. An estimate's
workbook counts all its blocks, and the priced items whose review note is not cleared.

The Measurement sheet prints Sl. No. to Unit, in portrait. A template profile with
`include_remarks_in_print: true` prints the Ref, Status and Notes columns too, in landscape.

**Marked-up drawing (PDF)** gives the drawing pages the model was read from, with every room,
wall and opening outlined and labelled with its id and the Refs of the lines that use it (the
Ref column of the Measurement sheet). Grey labels saying "no line" mark what no BOQ item
measures. The marks are on their own layer, "BuildMetric markup", which a PDF viewer can hide.

### Check before issue

The **Check** tab (after Takeoff) lists what to look at before the workbook goes out. Its checks
run each time the tab opens; they cost nothing and send nothing, also with the AI helper off:

- the takeoff: MISSING INFO and NEEDS REVIEW lines (with the notes that say why), the takeoff's
  own issues, lines not verified yet and verifications that lapsed;
- what is entered but may leave something out of the quantities, though every line says
  CALCULATED:
  - a room, wall or outside face entered once for several alike (`count: 14`) whose openings do
    not share out evenly among them (one door in all: only one is deducted). The count of an
    opening is the number there is in all, so a door in each of the 14 rooms has `count: 14`;
  - openings with a room on one side only that are on no outside face, listed by level and type,
    where an outside plaster or paint item measures a face: they are not deducted from it;
  - a room without a finish that most rooms of its level, or most rooms of its name, have (a dado
    is compared between rooms of one name only). Set the finish, or set the finding aside;
- the drawings against the model: a drawing not read or not applied, one read again since it was
  applied (a new revision, a name you gave a room, an accepted schedule row), one finding for each
  level it is applied to, door and window types whose size, kind or sill is not what the schedule
  of an applied drawing says, spaces without a
  name, openings without a tag or read twice, room labels standing in no closed space, a doubtful
  scale, footings, columns, beams and slabs without a mark, and a DXF's external references not
  bound;
- entries read from a drawing that was deleted since, or that the project never had (a model file
  drafted elsewhere): they are measured, but cannot be checked against their drawing;
- rooms, footings, columns, beams and slabs of one level read at the same place from two drawings
  (a new issue applied beside the old one): they are measured twice. The two drawings are set over
  one another by the page they share or their grid lines; without those, entries written alike on
  both (at least half of the smaller drawing's) are pointed out instead;
- walls running through columns on the same level: a wall and a column whose places on the
  drawings overlap by at least 20 mm along the wall and across it. Each finding proposes the
  deduction line for the brickwork item (Nos -1 x L the length along the wall x B the wall's
  thickness x H its height, in mm) and adds nothing: whether to deduct is for the rule set and
  you; add the line on the BOQ item with a review note if it is to be deducted. The walls'
  drawing and the columns' are set over one another when they are the same page, or by at
  least two grid lines of each direction named on both (agreeing within 50 mm); otherwise **What
  was not checked** says so. Columns typed by hand have no place on a drawing and are not
  compared;
- a floor changed since it was repeated on others (**Repeat a floor**, section 4): what was changed,
  added or removed there, and on which copies. The copies stay as they are;
- values that look like a slip of the keyboard: a skirting of 1000 mm, a dado above the plaster
  height, a skirting above the dado, a door or window that reaches above its level's plaster
  height. These are only
  ranges of what is usual, not measurement rules: a value outside them may be right;
- the BOQ items' own words: a description that points to another calculator ("skirting" measured
  by flooring), says "per cu.m" for an item in Sqm, or says half brick while the item measures walls
  of every thickness. A combined item ("lintels, beams, plinth
  beams, girders...") may be measured by any member it names, or by its parts; what an item
  excludes ("excluding the cost of centering, shuttering...") is not read as what it measures.
  PCC under floors points to no calculator (none measures a floor sub-base yet);
- AI proposals still to decide on the Prepare (AI) tab, and what changed since the latest
  baseline.

Findings come in three groups:

| Group | Meaning |
|---|---|
| **Must be fixed** | Lines are left out of the totals, or the takeoff cannot run, until it is fixed. It cannot be set aside. |
| **Check before issuing** | Look at it: fix it where it points, or set it aside with a note if it is right as it is. |
| **For information** | Nothing needs doing; worth a look. |

Each finding has buttons to where it is: **Show on drawing**, **Item 1** (its lines in the
Takeoff tab), **Open R1** (its row), or the tab that holds it. A finding changes nothing by
itself.

Where the fix is certain and code alone can do it, the finding also offers it, done when you
press it (with sign-in on, by those who edit the project):

| Finding | Fix |
|---|---|
| A drawing read again since it was applied | **Apply again to GF**: as it was applied before. Values set by hand are kept, and another drawing's entries on that level stay. Entries whose drawing is not recorded are for you to decide: then it says so, and you apply it on the Drawings tab. |
| A door or window type sized differently by the schedule | **Use the schedule's size: 1500 x 1200 mm** (its kind and sill too, where they differ). The size it had is in the project's history. |
| A drawing not applied, whose title block names a level of the model | **Apply to FF**. |
| An item's words point to another calculator | **Measure by beam_concrete**, with a review note: its lines stay NEEDS REVIEW until you clear it. Not offered where the calculator needs a finish or a selector the words cannot give (skirting, plaster, openings, brickwork). |
| A door sill not measured | **Set its sill finish: vitrified**, one button for each flooring finish of the BOQ. |
| The rule set not confirmed | **Open the rule set to confirm it**: it only opens the panel; a person confirms. |

The project is checked again after each fix.

**Set aside…** asks why the finding is right as it is, and keeps your note and name. A finding set
aside stays aside only while it is the same: if what it was found on changes, it comes back. With
sign-in on, owners and reviewers set findings aside. **What was not checked** lists what the
checks could not look at (a drawing applied before BuildMetric kept a record, an elevation, the
AI's part when it was not asked), so that "nothing found" is never read as "all is right".

## 6. History

The **History** tab keeps earlier versions of the project: before every import, before every
drawing applied, before every accepted suggestion, and every 10 minutes while you edit. Press
**View** to look at a version, or **Restore** to go back to it. The current state is saved
first, so a restore can itself be undone. The activity list shows what was changed, and when. A
line that begins with **edit** is a change to the model, with what the page said it was ("edit: BOQ
imported: 12 item(s)"); every other line is something BuildMetric did itself.
**Undo last change** at the top restores the newest version in one step (see *A project's tabs*).

## 7. Baselines and changes

A baseline freezes the takeoff as it stands: every line with its dimensions, quantity and status
(VERIFIED where you verified it), and every item's total, with the rule set and the BuildMetric
version that measured them. It is written once and never changed; there is no way to edit or
delete it in the app.

On the **Changes** tab of a project, give the baseline a label (for example "Tender drawings")
and an optional note, and press **Freeze a baseline**. The model must be complete. Later, after
the drawings or the model change, press **Compare** on a baseline to see:

- the counts: lines added, removed, changed, changed in status only, and unchanged;
- each BOQ item that changed: its total then and now, and the difference;
- each line that changed: its quantity then and now, the difference, and what changed (for
  example `L 3.6 -> 3.8`, a description, or the item a derived line takes its length from);
- every line that was VERIFIED in the baseline and has changed since, or is no longer measured,
  marked in yellow. **Check again** opens the line in the takeoff, highlighted, so you can check
  it and verify it again.

A line is followed by what it measures (the room, wall or opening it comes from), not by its
quantity, so a room that grew is "changed", not "removed" and "added". A room renamed is still
the same line. Lines that are otherwise alike are paired in their order. Another rule set, or
another BuildMetric version, is named at the top. An item measured in another unit than in the
baseline gets no difference.

**Export Excel with the Changes sheet** writes the workbook with a **Changes** sheet before the
Review: the items, then the lines that changed, with the quantity now linked to the Measurement
sheet, the difference as a formula (now − baseline) and the sum of the differences. A line's
Ref links to its row on the Measurement sheet.

An estimate has a **Changes** tab too: its baseline holds every block, and the changes are
listed block by block (a block added or removed since is named). A line's Ref opens that
block's project at the takeoff.

On the command line:

```
uv run buildmetric baseline model.yaml -o tender.baseline.json --label "Tender drawings"
uv run buildmetric takeoff model.yaml -o out/now.xlsx --baseline tender.baseline.json
uv run buildmetric estimate estimate.yaml -o out/now.xlsx --baseline tender.baseline.json
```

`baseline` refuses to overwrite a file that exists. With `--baseline`, the workbook gets the
Changes sheet and the changes of each item are printed.

## Preparing a project with AI (optional)

The drawing reader reads what it can by itself: walls, spaces, schedules, tags. What it leaves
open (a room without a name, a door without a tag, a schedule it cannot follow, a BOQ item
without a calculator) the AI helper can propose. You accept or reject every proposal. The AI
never computes a quantity.

### Before you use it

1. Under **Settings**, enter a Google Gemini API key. You can get one free from Google AI Studio.
   It is stored in `data/settings.json` on this computer only. The model is
   `gemini-3.5-flash-lite`, which fits in the free tier.
2. On the project's **Prepare (AI)** tab, read *What is sent, and to whom*, then press **Allow AI
   for this project**. AI is off for every project until you do. With sign-in on, only an owner can
   allow it. **Withdraw** turns it off again and stops a run that is going on.

**With a free key, Google may use what is sent to improve its products, and people may read it.**
Allow AI only for drawings you may share in that way. For a client's drawings, get the written
permission of the design consultant or the owner first.

### The key's tier and a client's real data

Under **Settings**, an owner says which plan the key is on: **Free** (the default) or **Paid:
billing on** (billing switched on for the key's Google Cloud project). BuildMetric cannot see
Google's billing, so it goes by what the owner says. Check the plan in Google AI Studio or the
Google Cloud console before you choose paid. On a free key BuildMetric sends at most 8 requests a
minute, and when the day's requests are used up it waits until midnight Pacific time. A paid key
may go faster: set **Requests a minute** (60 if left empty, at most 1000). The model stays
`gemini-3.5-flash-lite` either way.

On the project's **Prepare (AI)** tab, an owner ticks **This project holds a client's real data**
for a project made from a real job's drawings or BOQ. While it is ticked and the key is declared
free, **nothing of the project is sent**. BuildMetric refuses before any request leaves the
computer, even a question answered before, and says why:

- Prepare is not offered;
- **Check with AI** and the copilot say why;
- the AI suggestion buttons are greyed out;
- a run going on stops;
- an estimate leaves the project's block out when it prepares or checks its blocks.

To send it, the owner declares the key paid. Declaring paid does not replace the written
permission above. Unticking the box takes the mark off again. Both are recorded in the project's
history. The box is not ticked on a new project: tick it before you allow AI for a real job.

What is sent:

- pictures of the parts of a plan with unnamed rooms or untagged openings, twice: as drawn, and
  with the reader's own marks;
- a picture of a door and window schedule the reader could not read;
- on a structural drawing, a picture of each footing, column, beam or slab schedule the reader did
  not read in full, and pictures of members found without a mark, with our labels on them;
- of a sheet with no text to read (a scan, or a schedule drawn as lines), a picture of the whole
  sheet with a lettered grid on it, to find its schedules; then each schedule found, twice;
- a picture of each other page of an uploaded PDF that is not in the project yet, its title block
  included;
- the words of the general notes;
- the number, unit and description of BOQ items without a calculator; and, from the three
  buttons below, room names and layer names;
- only when you press **Check with AI** on the Check tab (see *Checking with AI* below): each BOQ
  item's number, unit and description, the calculator, finish and selectors that measure it, and
  **the quantities and line statuses BuildMetric computed for it** (by level); and parts of applied
  plans with the room names and tags no text on them confirms;
- only when you ask the **Copilot** a question (see *The copilot* below): an overview of the
  project (levels, rooms, opening types, BOQ items with their totals and statuses, the counts of
  the check's findings, the drawings), what your question names (an entry, an item, a line with
  its dimensions and quantity, the rules it used, a drawing's spaces and openings as read) and the
  conversation's last three questions and answers. Text only: never a picture.

Never sent: rates, amounts, an agreement's quantities, or a page whose text shows prices: a
heading such as RATE, UNIT PRICE, COST (RS) or AMOUNT, or a sum of money ("basic rate Rs. ...
per sqm" in a note). Such a page is held back whole, even if the rest of it is a plan. Preparing a
project sends no quantity at all. Sums of money inside anything sent as text (a description, a
note, your question to the copilot) are blanked: "tiles @ Rs. 450/- per sqm" goes out as "tiles @
(price) per sqm".

BuildMetric can check a page for prices only where it can read it. So no picture of a page goes
out by itself when there is something on it that BuildMetric cannot read:

- the page has no text of its own (a scan, or all its text drawn as lines);
- some rows on it look like text drawn as lines and were not read, even if the rest of the page is
  ordinary text (a few symbols can look like that too);
- a picture is placed on it (a pasted table, a photo or a logo).

Its steps then say **Not sent yet** and why. Press **Look at it**, look at the whole page, and if it
shows no rates or amounts press **It shows no prices: allow it**. That holds for this revision only:
a new revision must be looked at again, and **Take back** withdraws it. If Tesseract is installed
(see *Text drawn as lines*), the page is also read on this computer first, and it is not sent if its
text looks like rates and amounts. Another page of an uploaded PDF with something unread on it is
never sent: add it on the Drawings tab first, and look at it there.

### A run

Upload the drawings and the BOQ, then press **Prepare project**. The tab lists first what would be
asked and sent; nothing goes out before you press the button. The run goes on in the background:

- questions go out at most 8 a minute, and a question answered before is never sent again;
- a busy service is asked at most three times, then the run waits 10 minutes;
- when the day's free requests are used up, the run waits until the service answers again (the
  wait it gives, or else midnight in California, Pacific time, when the free day starts again).
  What was read is kept;
- if BuildMetric is closed meanwhile, press **Go on with it** later. Nothing is asked twice.

### The review

Proposals come in three groups. BuildMetric's own checks decide the group, never the AI:

| Group | Meaning |
|---|---|
| **Conflict** | Something says otherwise: the tag's width in the schedule is not the width drawn, the name is printed in another room. Decide each one yourself. |
| **Read once** | Only the AI read it. |
| **Checked** | The drawing's own text at that place, or the BOQ item's own words, say the same. |

Each proposal shows its place cut out of the drawing. **Show on drawing** opens it there.

A small room is often named beside the plan, with a thin line running to it, and so is a door's tag.
BuildMetric follows that line in the drawing itself, also over a bend, so the picture it sends shows
the whole text, and a reading is **Checked** when the line ends in that room or at that opening. A
name whose line ends in another room is a **Conflict**. Once the door is tagged (or the room named)
as its label says, the label is not measured by itself any more. If the AI missed such a name, the step lists
it under **Not read** ("a line on the drawing runs from TOILET to it").

Accepting does what you would do by hand:

- a room name, a tag, a member's mark or a structural schedule row goes onto the drawing: apply
  the drawing to its level (again) to bring it into the model. Where the drawing is applied to one
  or more levels already, **Accept and apply to GF** (and **Accept all and apply**) does both in one
  click, on every level it is applied to:
  values set by hand are kept, another drawing's entries on the level stay, and where the level
  has entries whose drawing is not recorded the drawing is left to the **Apply to level** row
  below it. A schedule row's sizes and bars
  are read from what the AI copied by BuildMetric's own parser, as if the drawing had printed
  them; bar lengths and weights are worked out by BuildMetric only. If the members of an accepted
  row are not in the model yet, the tab says which layout to apply first;
- a schedule row, a height from the notes or an item's calculator goes into the model. A height is
  set only where none is set. The AI copies a height from the notes as printed, with its unit
  ("3.3 M", "10'-0\"", "3300 mm"); BuildMetric checks the figure and unit against the quoted words
  and converts it to mm itself (feet and inches at 25.4 mm an inch, to the nearest mm). A figure
  printed with no unit is read as mm and says so;
- an item's calculator comes with what its own words say besides, filled in by BuildMetric with no
  further question: the parts of a combined item ("lintels, beams..." measured by beam formwork
  gets a lintel formwork part), its levels ("up to plinth level": the levels whose id or name says
  foundation or plinth; "above plinth level": the others), its bar diameters (only from a list of
  sizes such as "8 mm, 10 mm and 12 mm dia"; a range such as "up to 12 mm" is left to you), per
  leaf ("per leaf", Nos) and the frame width ("in 100 mm wide frames", Sqm). "Half brick masonry"
  prints no thickness, so it gets the thickness of the project's own half brick walls (those of 90
  to 125 mm, when they are all of one thickness), and the brickwork item in Cum beside it gets the
  other thicknesses, so that no wall is measured by both; with no such wall, or several, the choice
  is left to you. They are in the same review note;
- a page is added to the drawings: press **Prepare project** again to read it.

Everything accepted keeps a **Review note**, and every line measured from it stays NEEDS REVIEW
until you clear that note in its table (Project, Rooms, Openings, Structure or BOQ items). Clear it
once you have checked the value on the drawing. A footing or column type, footing, column, beam or
slab drafted from an accepted row or mark has the note too, and so do the bar groups of that
member.

*Not a room*, *looks like a window* and *may not be an opening* are advice only: nothing changes.
What the AI did not answer is listed under **Not read: enter these by hand**.

Rows accepted from a structural schedule belong to the revision they were read from. When you
upload a new revision they are not carried over (the revision panel says how many); press
**Prepare project** again to read the new one.

### Scans

Nothing on a scan is measured from the picture. Set its scale on the Drawings tab (two points a
known distance apart) and trace its rooms, walls and openings there (**draw room**, **draw
wall**, **draw opening**; on a structural scan, **draw footing**, **draw column**, **draw beam**).
Only what you traced is named, tagged or marked by the AI. A size printed in a room is used only
to check the size you traced; a traced room with no printed size is listed under **Not read**.

### The three buttons

They need the same permission, and what you accept keeps a review note too (a layer's role does
not: you see its effect when the drawing is read again):

- **Suggest for all items** (BOQ items tab): which calculator measures each BOQ item.
- **Ask the AI for the empty cells** (Rooms tab, *Finishes by room name*; or **Suggest finishes**
  on the Prepare tab): finishes from the room names. Only finishes a room does not have are set.
- **Suggest roles (AI)** (drawing review, Layers): the role of each CAD layer.

### Checking with AI

On the **Check** tab, **Check with AI** asks the AI about what only reading words and pictures
can tell. It first lists what would be asked and sent; nothing goes out before you press it. It
runs in the background as a run of Prepare does (one run at a time for a project), and it
changes nothing in the project. With sign-in on, owners and estimators can start it. It asks:

- whether each BOQ item's description fits what measures it: the calculator, the finish, the
  levels, the unit, the quantity BuildMetric computed (20 items a question);
- whether the general notes agree with the model: storey height, skirting, dado and plaster
  heights, slab thickness. This is the question Prepare asked of the notes, so it is not sent
  again if the project was prepared;
- whether a room name or a tag that no text on the plan confirms (a name you gave, an accepted
  one) is what the drawing shows.

Each doubt is labelled by BuildMetric's own checks, never by the AI's confidence: **AI ·
checked** when BuildMetric's own data says the same (the item's words point to that calculator,
the note's value is quoted from the page, the name is printed in that room), **AI · read once**
when only the AI says so. A doubt BuildMetric's data contradicts (words that are not in the
description, a calculator that measures the item already, a name printed in another room) is set
aside, and the step says which. When what a doubt was about changes (the item, its quantity, the
model value, the drawing), it moves under **AI doubts that no longer fit**.

### The copilot

The **Copilot** button at the bottom right of a project's pages opens a drawer beside the page;
it stays open as you move between the tabs. Ask about the open project in plain words:

- *Why is ML-00012 NEEDS REVIEW?*, *How was item 3 calculated?*, *Why wasn't opening GF-D1
  deducted?*: BuildMetric looks up what the question names (a line, an item, a room, an opening, a
  level, a drawing's S5 or O7) and sends it with an overview of the project. Most questions take
  one request; when the AI needs more (a list of rooms, the rules on skirting) BuildMetric looks
  it up and asks once more, two requests at most. A question asked before, on the same data, is
  answered again without sending anything.
- *Which rooms have no skirting?*: the AI names the list, and BuildMetric filters the model itself
  and shows its own rows under the answer. Click a row to open it.
- The buttons under an answer open what it rests on: the line in the Takeoff tab, the item's
  lines, the entry's row, the drawing. An entry the AI named that BuildMetric did not send is left
  out and said so.
- A figure in the answer that stands nowhere in what was sent is pointed out in orange: the AI is
  told never to work a quantity out, and every quantity is BuildMetric's.

Ask for a change too: *Set the plaster height to 3000 on GF*, *Make the store 5800 long*, *Name
space S5 STORE*, *Tag opening O7 D3*. BuildMetric checks each change (the entry, the field, the
value, sizes in mm) and shows it under the answer as **Proposed**, with a warning when a value is
unusual. Nothing changes until someone who may edit the project presses **Apply** (or **Apply
all**); **Dismiss** drops it. A change whose entry has changed since is not applied: ask again.
An applied field gets a **Review note** ("Changed through the copilot …"), so its lines stay NEEDS
REVIEW until you clear the note. A name or a tag goes onto the drawing, as one accepted on the
Prepare tab does: apply the drawing to its level again to bring it into the model. What cannot be
changed this way (a name or an id, an entry's whole list) is not proposed, even if the AI's answer
says it is: an orange note beside the answer says so, with the reason. Change it on its tab. A value
that each door or window has of its own (*the sill finish of W1 is granite*) is proposed for every
opening of that type.

Ask for one change on many entries the same way: *Set the dado height to 2100 in every room named
Toilet*, *Set the skirting height to 150 on every GF room*. The AI writes the filter (up to three
conditions on the entries' fields, such as name contains TOILET, level is GF), never the list.
BuildMetric runs the filter on the model itself and shows the change as **N rooms where name
contains TOILET: dado height -> 2100 mm**, with the entries it found, each one a link to its row.
It checks the value on every entry. An entry the change cannot apply to, such as one already at
2100, is listed under **Left as they are**. A filter that finds nothing, or more than 200 entries,
or names a field BuildMetric does not know, is refused, and nothing is written.

**Apply to all N** applies the change to all of them at once, or to none. If any of those entries
has changed since, or the filter now finds other entries, nothing is applied: ask again. Every
entry changed gets its own review note ("Changed through the copilot, one of N rooms where …"),
so its lines stay NEEDS REVIEW until you clear the note.

With sign-in on, owners and estimators ask and apply. Reviewers read the conversations but do not
ask (they may not use the AI helper) or apply changes. Each answer shows what was sent and how many
requests it took; the footer shows the requests of the last 24 hours for the project. One
question of a project is answered at a time.

### The consultant memory

A design consultant (or a client) draws every project the same way: the same layer names, the
same door and window tags, the same finishes in rooms of the same name, the same notes. The
consultant memory keeps what a person checked on one project and proposes it on the next. It is
BuildMetric's own code: nothing is sent to the AI, it costs nothing and it works with the AI
helper off. It is on the **Prepare (AI)** tab, under **Consultant memory**.

**Remembering.** Open **Remember from this project**. It lists what stands checked in the
project, that is, entries with no review note open (typed by hand, read from the drawing, or
accepted from AI or memory with the note cleared since):

- door and window types (kind, width, height, sill, leaves) by tag;
- room finishes and plaster, skirting and dado heights, by room name ("Toilet 2" and "TOILET"
  are the same name);
- level heights, by level id;
- the calculator, finish, material, thicknesses and kinds of each BOQ item, by its description
  and unit (sums of money in it blanked);
- layer roles a person set on a drawing (**Layers** in the drawing review);
- values of the general notes a person accepted from Prepare and checked (storey height,
  skirting height, dado in toilets), with the words they came from.

Each line says where it comes from and whether the consultant has it already (the same, or
another value). Tick what this consultant always does, choose the consultant or give a new one's
name, and press **Remember ticked**. Nothing is remembered before that. Remembered again from the
same project, its new value takes the place of its old one. The project's consultant is then this
one.

**On the next project.** Upload its drawings, then choose its consultant under **Consultant
memory** (**Use**). When none is chosen, consultants whose drawings look like this project's are
suggested (most of its layer names are theirs, or its drawing numbers start with the same
letters): a person chooses, nothing is chosen for you. The memory then proposes, by code, only
where the project has nothing yet:

- a type for a tag used by openings but missing from the model, or the sizes a type lacks;
- a finish or a height for rooms of a remembered name that have none;
- a level's heights it has none of;
- the calculator of a BOQ item without one, whose description and unit are the same;
- a layer's role, where a drawing reads that layer otherwise;
- a value of the general notes, where this project's notes say it in the same words.

Each proposal says from how many projects it was remembered, and the other values remembered for
the same thing. **Accept** (or **Accept all**) sets it; a value the project has is never changed.
A changed entry keeps a **Review note** ("From the consultant memory (…): check …"), so its lines
stay NEEDS REVIEW until you check the value on this project and clear the note. A new door or
window type shows the source MEMORY. A layer role is set on the drawing and the drawing read again:
apply it to its level again. **Reject** keeps a proposal rejected.

What memory proposes is not asked of the AI: Prepare does not send the BOQ items it proposes a
calculator for, nor the notes it knows word for word, **Suggest finishes (AI)** leaves out the
room names it proposes finishes for, and **Suggest roles (AI)** the layers whose role it knows.

**The memory pages.** The home page lists the consultants; one opens its conventions with every
value remembered and the projects each came from, and the history of what was remembered (a project
you may not open is named "another project" in both). Owners rename a consultant, forget conventions or everything one project gave, and
delete a consultant; projects keep what they accepted from it. A full backup holds the memory; a
backup of chosen projects or estimates does not.

With sign-in on, everyone reads the memory; owners and estimators remember, choose and accept;
reviewers only read.

### An estimate's blocks

An estimate's **Readiness** tab shows each block: whether AI is allowed for its project, its
drawings read and applied, the check by code (what must be fixed, what to look at), its
consultant and what its memory proposes, its Prepare and AI check runs, and its requests of the
last 24 hours. **Prepare every block** and **Check every block with AI** start a run for each block
whose project allows AI (an owner allows it on that project's Prepare tab); the others are listed
with why. The runs go one after another, at most 8 requests a minute in all, on the free tier: a
question already answered for one block (the same item, the same notes) is answered from that for
the others, not sent again, and when the day's free requests are used up every run waits rather
than spend a request finding it out again. **What would Prepare ask?** lists the questions,
sending nothing. Decide each block's proposals on its own Prepare tab. **One consultant for every
block** chooses the consultant of every block's project.

### What is kept

The project keeps what the AI answered, each run (checks included), the copilot's conversations,
your decisions (on AI and memory proposals), and a log of every request (its time, kind and size,
not its content). They are included in backups. `BUILDMETRIC_AI=off` turns the helper off for the
whole server; the consultant memory still works.

## Measurement rules

Rules such as these live in a rule set:

- which openings are deducted from plaster and how;
- whether door sills are added to flooring;
- how jambs and sills are measured;
- skirting at openings;
- which openings in wall tiles are deducted, and whether their jambs are tiled;
- which kinds of door or window frame have a sill member;
- whether beam sides are measured with the ceiling plaster, and with the ceiling paint;
- which openings are deducted from external plaster, by how much, and how deep their reveals
  are;
- the working space round footing excavation, which member a column-beam-slab junction is
  measured with, and which faces of a member are formed (for the structural items to come);
- whether lintels are deducted from brickwork (see below);
- whether footing excavation is measured in lifts, and how deep each lift is (left out of the
  supplied rule set);
- rounding: to how many decimals, and where. `round_at: line` (the default) rounds each line
  and adds up the rounded lines; `round_at: item_total` leaves the lines unrounded, as many
  sheets do for excavation and concrete, and rounds only the item total.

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

### Choices made, for the engineer to confirm

Where a contract could be measured in more than one way, the supplied rule set takes one, so that
the work can go on. These are the choices worth a look first; each is changed in the project's own
rule set, or in the estimate, as told beside it.

| Question | What BuildMetric does | Where it comes from | To change it |
|---|---|---|---|
| Lintels in brickwork | not deducted; openings are, at their own size | observed in a PWD measurement sheet; IS 1200 (Part 3):1976 cl. 4.1.4 Note says otherwise | `brickwork.lintel_deduction` (below) |
| Dimensions | kept to the millimetre, not rounded to 0.01 m | observed in a PWD measurement sheet | round them as you enter them |
| Painted walls | the plaster's bands of openings, area × 1.0 | IS 1200 (Part 13) is the part for a building's surfaces; Part 15 is for doors, windows, steel and sheets | `wall_paint`, `external_paint` |
| Deviation limits | none unless you enter them; then 100% + the limit is allowed at the agreement's rate | CPWD General Conditions of Contract, clause 12.2: the limits are the contract's own (Schedule F) | the **Deviation** tab |
| Running bill | the order of CPWA Form 26; sums to the rupee, half a rupee and more counted as one | Central Public Works Account Code, paras 10.2.12, 10.2.14 and 10.2.17 | the recoveries on the **RA bill** tab; the sheet's layout is the form's |
| Security deposit, income tax, cess | none unless you enter them, each with its clause or order | the contract, and the orders in force on the bill's date | the **RA bill** tab |

### Lintels in brickwork

The supplied rule set deducts the openings from brickwork and not the lintels over them, as every
version of BuildMetric did, and as the PWD measurement sheet the other conventions were observed in
does: `lintel_deduction: none`. **The engineer-in-charge has to confirm it.** The Note to IS 1200 (Part 3):1976 cl. 4.1.4 counts a separate lintel with the size of its opening and
leaves out the lintel's end portions, so by it the lintel over the clear width is not brickwork.
In a project's own rule set, under `brickwork`:

| `lintel_deduction` | What is deducted from the wall |
|---|---|
| `none` | the opening only; the brickwork is measured over it as if there were no lintel |
| `clear_width` | the opening, and the lintel over its clear width (width × depth). The lintel counts in the opening's area where openings up to 0.1 m² are not deducted |
| `full_length` | the opening, and the whole lintel with its bearings (width + 2 × bearing), for a contract that says so |

The last two take the depth and the bearing from the model's **Lintels** (Structure tab). Each
lintel is a line of its own, only for the part of it within the wall's height. A depth or a bearing
left blank says MISSING INFO. A separate sill, which the Note counts too, is not modelled: deduct it
with an extra line on the brickwork item.

The **Check** tab says so where lintels are entered and the brickwork is measured over them, until
the engineer confirms a rule set that states the rule; and, where lintels are to be deducted, which
openings have none. On the sample hostel, 150 mm deep lintels over every opening of the 230 mm walls
would take 1.416 Cum off its 37.843 Cum with `clear_width` (3.7%), and 1.827 Cum with `full_length`
and bearings of 150 mm.

## Estimates of several blocks

An estimate often covers several buildings under one agreement (a college block and a hostel
block, say). Each block is measured as its own building model; the estimate adds up the blocks'
quantities of each BOQ item.

### In the app

1. Make one project for each block and complete it as usual (drawings, model, BOQ items, rule
   set, verified lines).
2. On the home page, under **New estimate**, type the name of work, choose the first block's
   project, and give the block an id (it begins the names of the block's sheets: "A
   Measurement") and a name. Click **Start the estimate**.
3. In the estimate's **Blocks** tab, add the other blocks one at a time. Each row shows whether
   the block's project is found, whether its model is complete (click to see its problems),
   and its rule set. Rename, reorder or remove blocks there; removing a block keeps its
   project. The estimate is saved as you go, but only when it is valid: two ids that differ
   only in capitals, an id with `[ ] : * ? / \`, or the same project twice are refused, and
   the tab lists why until you fix it. The **Readiness** tab shows how far each block is (AI
   allowed, drawings applied, the check by code, the consultant memory) and prepares or checks
   every block with AI at once (see "An estimate's blocks" under the AI helper).
4. Open the **Abstract** tab. Each block is measured from its project with the lines its
   reviewers verified, and the blocks' totals of each item are added up. A block's figure
   opens that block's Takeoff tab with the item open, where you can check and verify its
   lines; back in the estimate, verified lines show as VERIFIED. Rows not finished in a block are
   left out of its totals, which say so. If a block has nothing to measure yet (no level or no BOQ
   item), the Abstract names the block and lists its problems.
   When you change the estimate, the figures shown before are taken away, here and on the
   **Deviation** and **Materials** tabs, until they are worked out again.
5. Click **Export Excel** for the workbook of all blocks (described below). Its Trace sheet
   says on which drawing each block's entries were read, and its Summary how many lines of
   each block are verified and how many earlier verifications no longer hold.

The app has no way to delete a project. If a project's folder is removed from the data folder
by hand, its block shows "not found": remove the block from the estimate.

### On the command line

```
uv run buildmetric estimate examples/sample_estimate.yaml -o out/estimate.xlsx --json out/estimate.json
uv run buildmetric check examples/sample_estimate.yaml
```

The estimate file names the work and lists the blocks, each with an id, a name and its model
file (read relative to the estimate file):

```yaml
info:
  name_of_work: Construction of a college and hostel
blocks:
  - {id: COLLEGE, name: College block, model: college.yaml}
  - {id: HOSTEL, name: Hostel block, model: hostel.yaml}
```

- **Item codes.** An item with the same BOQ code in two blocks is the same item: its estimate
  quantity is the sum of the blocks' totals, each rounded as on that block's measurement sheet.
  It must be in the same unit in every block; otherwise it gets no estimate total and the
  Review lists an error. A different description is a warning, and the first block's is used.
- **Rule set.** Every block must be measured by the same rule set (`--rules` sets one for all).
  Blocks measured by different rules are an error, and every estimate total needs review until
  they agree. While any block's rule set is unconfirmed, the estimate's sheets say which.
- **The workbook.** It starts with a Summary and an Abstract of all blocks: each block's figure
  links to its item total on that block's own measurement sheet, and the total adds them up.
  Then come each block's sheets, named after its id ("HOSTEL Measurement", "HOSTEL Abstract",
  "HOSTEL BBS"...), and last the Review and Trace of all blocks, with a Block column.
  - Excel allows 31 characters in a sheet name, so a long block id is shortened to 16
    characters.
  - Block ids that would give the same sheet names are told apart by "~2", "~3".
  - Block ids cannot contain `[ ] : * ? / \` or differ only in capitals.

### The agreement, rates and extra items

An estimate can also carry the agreement's schedule of quantities and rates, the extra items,
and the charges (a tender premium or rebate, a cess, a tax). The workbook then prices the work:
each item's amount from the agreement and from what the blocks measure.

```yaml
agreement:                       # the agreement's rows, in its order
  - heading: Earth work
  - code: "EW-1"
    description: Earthwork in excavation in foundation trenches
    unit: Cum
    qty: 99.2                    # the quantity the agreement was let for
    rate: 245.50                 # rupees per unit
extra_items:                     # work the agreement does not have
  - code: "13"
    description: Aluminium tower bolts
    unit: Nos
    rate: 185.00
    rate_source: Schedule of rates, item 9.12
    approval: Order no. 1        # when there is one
charges:                         # applied in this order; each states its own percentage
  agreement:
    - {name: Tender premium, percent: 4.75, base: total, citation: Agreement clause ...}
    - {name: Cess, percent: 1, base: running, citation: Government order ...}
  extra:
    - {name: Cess, percent: 1, base: total, citation: Government order ...}
```

`examples/sample_estimate_priced.yaml` is a complete example (with made-up figures):

```
uv run buildmetric estimate examples/sample_estimate_priced.yaml -o out/priced.xlsx
```

- **Codes.** The blocks measure the agreement items and the extra items under the same BOQ
  codes. An item the blocks measure that is in neither list has no rate: it is listed apart,
  with an error, and left out of the amounts. A code cannot be both an agreement item and an
  extra item.
- **Amounts.** An amount is ROUND(quantity x rate, 2); a charge is ROUND(base x percent / 100,
  2), its base the items' total (`base: total`) or that total and the charges above it (`base:
  running`; a negative percentage is a rebate); the grand totals are rounded to the rupee.
  These decimals are rules of the rule set (`amounts`, india_pwd_default 0.7.0), with their
  citations, for the engineer to confirm. The percentages of the charges are never assumed:
  each is entered with its citation.
- **Nothing is taken as 0.** An item without a rate, or an agreement item without its
  quantity, has no amount: the workbook shows "-", the Review lists an error, and the totals,
  which add up the amounts there are, are marked MISSING_INFO. An agreement item no block
  measures has no measured quantity (a warning). An extra item without a rate source needs
  review.
- **Units.** An item the blocks measure in another unit than the agreement's (Sqm against Rmt,
  or quintals against MT) is not priced and is an error: quantities are never converted.
  Quintals (`Quintal`; a BOQ's "Qtl" or "Qntl" is read as it) are for materials such as
  cement; steel items are weighed in MT or Kg only.
- **Rule sets before 0.7.0** have no amount rules. Blocks measured by them still add up as
  before, but a priced estimate then has no amount at all (an error says which blocks): measure
  the blocks by the packaged preset 0.7.0, or add an `amounts` block with citations to your
  rule set. Blocks whose rule sets round money differently are an error too.
- **The workbook.** The Abstract becomes an Abstract of Cost: under A, each agreement item
  under its heading with the agreement quantity, rate and amount, each block's quantity (linked
  to its measurement sheet), the measured quantity and its amount; the total, each charge (its
  percentage in the Rate column, its citation in the Remark) and the total with the charges.
  Under B, the extra items with their charges, from the **Extra Items** sheet that follows the
  Abstract (each extra item's quantities, rate, amount, rate source and approval; its lines stay
  on the blocks' measurement sheets). Then the value of the agreement and the measured work
  priced, each a grand total. The Summary repeats the grand totals; the Review lists the amount
  rules with their citations. Every amount is a formula.

### The agreement in the app

An estimate's **Agreement**, **Extra items** and **Charges** tabs edit the same lists as its
`estimate.yaml`. Every change is saved when the estimate is valid; until then its problems are
listed and nothing is stored. Quantities, rates and percentages are kept exactly as typed (a
comma or a space is dropped, nothing else). The browser never computes a figure: every amount,
charge and total is the server's.

- **Agreement.** Headings and items in the agreement's order, each with its number,
  description, unit, agreement quantity, rate and remark; move a row with ↑ and ↓, add an item
  or a heading below the table. An item without a quantity or a rate is marked, and its amount
  stays missing, never 0.
  - **Copy the blocks' BOQ items** adds each BOQ item of the blocks' projects that neither the
    agreement nor the extra items has, with its number, description and unit only. An item the
    blocks give in different units is not added; the message says which.
  - **Import the agreement from a BOQ file** reads the agreement's BOQ (.xlsx or .csv). Besides
    numbers, descriptions and units, it reads the quantity, rate and amount where the file has
    those columns: `Qty`, `Quantity`, `Agreement Qty`, `BOQ Qty`, `Rate`, `Rate (Rs.)`,
    `Amount`. A column of executed, revised, excess or saving quantities, or of a rate in
    words, is not the agreement's and is left unread; the preview names the columns read and
    left out. Figures are read as written: `1,250.50`, `Rs. 98.20` and `1,22,799.10/-` are
    numbers; `as per actual` or `L.S.` is not a number and is not read.
  - The preview shows each row with the file's figures and the amount the estimate gives it,
    ROUND(qty x rate) as the blocks' rule set rounds money. Rows without a number, in a unit
    the estimate does not know, with a negative quantity or rate, already in the agreement or
    an extra item cannot be added; a number the file uses twice starts unticked.
  - **Update qty and rate of matching items already in the agreement** (off by default): a
    row whose number the agreement has, in the same unit, then updates that item's quantity
    and rate (shown beside what the item has now) and its note to check; its description,
    heading and place are kept. A figure the file does not give is kept, and the note says so.
    A row in another unit than the agreement's item is not updated. **Add ticked items** adds the rows ticked in the
    file's order, under the file's headings (untick **Add the file's headings** to leave them).
  - Where the file's amount is not that ROUND(qty x rate), or a figure is not a number, the
    item is added with a **note to check** (in the To check column). Nothing is corrected: the
    estimate prices the quantity and rate, and the item is NEEDS_REVIEW (a warning
    `AGREEMENT_REVIEW_NOTE`) until a person checks the figures and clicks **Clear**. Without
    amount rules in the blocks' rule sets the file's amounts are not checked, and the preview
    says so.
- **Extra items.** Number, description, unit, rate, rate source, reference, approval and
  remark. A missing rate or rate source is marked.
- **Charges.** Two ordered lists, on the agreement items and on the extra items: each charge's
  name, percentage (a rebate is negative), base (the items' total, or the running total with
  the charges above it) and citation, all required.
- **Progress.** Running account (RA) bills in chronological order, holding cumulative executed
  quantities up to each bill. Omitting an item in a submitted bill counts as 0 executed;
  use **Copy quantities from …** to start the next RA bill from the previous one. Negative
  quantities are refused; cumulative decreases or work done exceeding the revised measured qty
  are flagged (with the negative balance kept).
- **RA bill.** The latest bill of the **Progress** tab as public works pay it, in the order of CPWA
  Form 26: the account of the work (up to date, up to the bill before, and since) and the
  memorandum of payments. **Make the RA bill** works it out; **Export Excel** adds the **RA Bill**
  sheet, with live formulas. What it needs from you:
  - **Recoveries of every bill**: percentages of the work since the bill before, such as a security
    deposit or income tax. For each: of the work with its charges or of the items alone; where it
    goes (other heads of account, this work, or withheld); and, for a deposit, the percentage of the
    agreement's amount at which it stops. Each needs its clause or order; none is built in.
  - **Payments of each bill**: whether it is the first bill of the work, advance payments, secured
    advances, and sums recovered or withheld in that bill alone (a sum below 0 is released).
  - **As it was passed**: what the bill really came to, once it is passed. The next bill goes on
    from it, and a difference from what was worked out here is said.

  What was paid before the first bill you record is not taken as 0. To begin with a later bill (the
  7th, say), record the 6th too, with its cumulative quantities and what it came to as passed. Until
  then the sum to be paid says "not known". Adjustments of the **Deviation** tab are not part of a
  bill: enter them as a sum of the bill they belong to.
- **Deviation.** Optional **Original T.S.** quantities and rates (entered by hand, seeded from
  agreement items, or imported via **Import Original T.S. from file**, which prefers Original T.S.
  / Sanction columns cleanly), plus **Section C adjustments** (signed lump sums on executed,
  revised or both). **Run deviation** shows the server-computed **Comparative & Deviation
  Statement** (`Saving = MAX(Agreement - Revised, 0)`, `Excess = MAX(Revised - Agreement, 0)`,
  work done, balance to be done, section charges and `%` deviations). **Export Excel** adds the
  **Comparative Statement** and **Revised Abstract** sheets alongside **Abstract** and
  **Extra Items**. With the agreement's **deviation limits** entered (one for all items, or some
  items of their own, such as foundations), the items measured beyond their limit are listed with
  the quantity beyond it: its rate can be claimed anew.
- **Materials.** Optional materials tracked (`Bricks`, `Sand`, `Aggregate`, `Cement`, etc.,
  omitting cement when covered separately by an extra-cement item) with units, optional reporting-unit
  divisor (e.g. `Nos` → `Thousand ÷ 1000`), and cited per-item coefficients. **Run materials
  consumption** computes combined and per-block quantities on the server (uncited coefficients
  are flagged `NEEDS_REVIEW`; zero default coefficients are assumed). **Export Excel** adds the
  **Materials Consumption** sheet linked directly to each block's measurement sheet.
- **Workbook template profiles.** Choose a packaged template profile beside **Export Excel** (or
  with `--profile` on the command line; list them with `buildmetric profiles`) to switch column
  labels (`Sr. No. / Item No. / Particulars`), paper size (`A4`/`A3`), header colours/lines,
  Indian lakh/crore number grouping (`pwd_signoff_lakh`), currency labels (`INR`), renamed
  tabs, and sign-off footers. Custom unconfirmed templates add a warning banner at the top of
  each sheet so draft layouts are verified against department requirements before issuing. A
  profile's `include_remarks_in_print: true` prints the Measurement sheet's Ref, Status and Notes
  columns too (landscape); without it, the sheet prints Sl. No. to Unit.
- **Abstract.** With an agreement or extra items, the **Abstract of cost** comes first: the grand
  totals, as agreed and as measured (and how many measured items are not in them, having no
  price); each agreement item under its heading with its agreement quantity, rate and amount and
  its measured quantity and amount, the totals, each charge and the totals with the charges; the
  extra items likewise; and the items measured but not priced. The list is shown whole, and its
  last total stays at the foot of the window while the items go past.
  Each figure is the server's, with thousands separators added (2,640,434.28, on the screen and in
  the default workbook alike; the **PWD Sign-Off & Lakh Draft** template groups the workbook's in
  lakh and crore, 26,40,434.28: only how the same value is shown); a missing one says "missing",
  and the issues say why. **Export Excel** writes the priced workbook, where a note to check is
  in the item's Remark.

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

**Line by line.** Add `--report out/report.md` to write a report that compares the lines of
each item, not only its total. On each side, lines of the same size (within 20 mm) are put
together. A reference line written as `Nos × (L + B) × H` or `Nos × 2 × (L + B) × H` is read
as the wall faces it measures; a line in another formula stays whole and is marked
"[other formula]". Each group is then reported as one of:

- **same**;
- **nos differ**: the same size, counted a different number of times;
- **quantity differs**;
- **dimension differs**: one dimension apart, such as a room measured to a different height;
- **ours only** or **reference only**.

The report starts with the item totals and lists the largest differences first, so the
reasons for a gap can be read off it.

Keep real project files and their reports in `benchmarks/private/`. That folder is never
committed.

## Sign-in and users (optional)

On your own computer BuildMetric needs no sign-in, and it answers only this computer: another
computer on the network, or a page of another website open in your browser, cannot use it.

To have people sign in, make an owner first, then start the app with `--auth`:

    uv run buildmetric user add olive --role owner --name "Olive S." --data data
    uv run buildmetric serve --auth --data data

The password is typed twice and never shown. Everyone then signs in; **Account** in the top bar
changes your own password, and **Sign out** ends the session. A session ends by itself 12 hours
after your last action, and 7 days after signing in. Five wrong passwords for one login lock
it for 15 minutes.

Each user has one role:

| Role | May |
|---|---|
| owner | everything, on every project and estimate; manage users; Settings (the AI key) |
| estimator | create projects and estimates, change them, use the AI helper where an owner allowed it, freeze baselines; not verify lines or confirm rule sets |
| reviewer | open what is given, verify lines, confirm or withdraw the rule set; change nothing else |

An owner gives the others what they may open on the **Users** page: tick the projects and the
estimates in a user's row and press **Save access**. Whoever creates a project or an estimate may
open it. An estimate opens only with the projects of all its blocks too; the Users page says
when one is missing. Someone who has not been given a project sees no trace of it: it is not
listed, and opening it answers as if it did not exist. On the same page an owner adds users,
changes a role, sets a new password (which signs the user out everywhere), disables a user and
reads the sign-ins, failed sign-ins and changes made. A new password or disabling holds for a
sign-in under way at that moment too. Users are disabled, never deleted, so the
names in the records stay valid. The last owner cannot be disabled or given another role.

With sign-in, the records say who did what: the **History** tab's activity has a **By** column,
a verified line shows who verified it, and a baseline who froze it (also in the workbook's
Changes sheet). The rule set still records the name you type as the engineer who confirmed it;
the activity records who pressed **Confirm**.

The same can be done on the command line (`--data DIR` on each):

    buildmetric user list
    buildmetric user passwd LOGIN            # signs the user out everywhere
    buildmetric user role LOGIN reviewer
    buildmetric user disable LOGIN           # and enable
    buildmetric user grant LOGIN --project ID     # or --estimate ID; revoke takes it away

To let other computers reach the app, both sign-in and the names they open it at are needed;
otherwise BuildMetric refuses to start:

    buildmetric serve --auth --host 0.0.0.0 --allowed-host bm.example.org

Put it behind HTTPS (a proxy or a tunnel in front of it): without HTTPS, passwords travel in
the clear. Before anyone other than you uses it over a network, read `LICENSING.md`.

## Keeping projects in a database and a bucket (optional)

On your own computer projects stay in the data folder; nothing below is needed. For a hosted
demo, BuildMetric can keep its records in PostgreSQL (14 or later) and the drawings and
workbooks in a private S3-compatible bucket (such as Cloudflare R2). Client drawings stay on
your computer unless the client has agreed to them being uploaded (`LICENSING.md`).

Install the extra libraries once: `uv sync --extra hosted`. Then say where the stores are, in
environment variables (never in a file you share):

| Variable | What |
|---|---|
| `BUILDMETRIC_STORE` | `hosted` to use them (or `--store hosted` on `serve` and `user`) |
| `BUILDMETRIC_DATABASE_URL` | `postgresql://USER:PASSWORD@HOST/DB?sslmode=require`, the role the app signs in as |
| `BUILDMETRIC_DATABASE_ADMIN_URL` | the role that owns the tables, for `storage init` (with two roles) |
| `BUILDMETRIC_DATABASE_SCHEMA` | the schema (default `buildmetric`) |
| `BUILDMETRIC_S3_ENDPOINT`, `BUILDMETRIC_S3_BUCKET` | the bucket's https address and name |
| `BUILDMETRIC_S3_ACCESS_KEY_ID`, `BUILDMETRIC_S3_SECRET_ACCESS_KEY` | its key |
| `BUILDMETRIC_S3_REGION`, `BUILDMETRIC_S3_PREFIX` | optional (`auto`; a folder in the bucket) |

The database's certificate is always checked; `sslmode=disable` only for a database on your own
computer. Then, once:

    uv run --extra hosted buildmetric storage init --app-role APPROLE --create-bucket
    uv run --extra hosted buildmetric storage check

`storage init` creates the tables as their owner and gives the app's role only what the app
needs: it can add to an audit log but never change or delete a line of it, nor a baseline, nor
the database's rules that refuse this. With a database that has a single account, leave
`--app-role` out: the rules still refuse, but that account could remove them, and `storage check`
says so. Running `init` again changes nothing, but puts back a rule someone switched off.
`storage check` signs in as the app and checks the tables, their rules, the app's privileges and
the bucket (written, read back, never handed out without a key).

To move the projects of a data folder into the stores, stop the app, then:

    uv run --extra hosted buildmetric storage migrate --data data          # what it would copy
    uv run --extra hosted buildmetric storage migrate --data data --yes    # copies

It copies only into empty stores, never the sign-in sessions (everyone signs in again) or the AI
settings and key (`settings.json`), and lists what it leaves.

On hosted stores the AI settings are not kept by the app. `settings.json` would sit in the
server's own folder, which a container loses when it restarts. So the app ignores that file, and
**Settings** shows a notice in place of the key form, telling you to set these in the server's
environment and restart it:

| Variable | What |
|---|---|
| `GEMINI_API_KEY` | the key |
| `BUILDMETRIC_AI_TIER` | `paid` for a key on a paid plan (anything else, or nothing, is free) |
| `BUILDMETRIC_AI_REQUESTS_PER_MINUTE` | a paid key's pace, 1 to 1000 (default 60) |

**Test connection** still works. On your own computer, a key and a tier saved under **Settings**
are kept in `settings.json` as before; the same variables are used only for what is not saved. Every object is read back and
compared, and a record of each (its name, size and SHA-256) is written into the folder's
`migrations/`. A copy that stopped goes on with `--resume`. The way back, into a new folder:

    uv run --extra hosted buildmetric storage export --to exported-data

Then `uv run --extra hosted buildmetric serve --store hosted` (and `user ... --store hosted`)
use the stores; the AI settings stay in the data folder on the computer the app runs on.

For a containerized zero-cost demo (Docker, Neon PostgreSQL, Cloudflare R2, and Cloudflare Tunnel
or Render/Koyeb), see `deploy/demo/README.md` (`BUILDMETRIC_BOOTSTRAP_OWNER`,
`BUILDMETRIC_DEMO_BANNER`, `BUILDMETRIC_MAX_UPLOAD_MB`, `BUILDMETRIC_AI`, `BUILDMETRIC_SOURCE_URL`,
`/healthz`, `/readyz`). The first owner's password (`BUILDMETRIC_BOOTSTRAP_OWNER_PASSWORD`) is
blank in `deploy/demo/.env.example`: choose your own; the app refuses to start without one, and
refuses one containing `REPLACE`, the placeholders of that public file.

### Backups, schema upgrades and `doctor`

Create a single verified `.zip` backup of your projects, estimates, drawings, workbooks, baselines
and user accounts (excluding active sign-in sessions and your local `settings.json` API key) from
either a data folder or PostgreSQL + S3:

    uv run buildmetric storage backup -o backup.zip --data data
    uv run --extra hosted buildmetric storage backup -o backup.zip --store hosted

To back up one project or one estimate (with its block projects, excluding user accounts), add
`--project ID` or `--estimate ID`. Restore into an empty target folder or hosted store with
`--resume` if continuing an interrupted restore:

    uv run buildmetric storage restore backup.zip --data restored-data
    uv run --extra hosted buildmetric storage restore backup.zip --store hosted

Every file's path, size and SHA-256 is verified when writing and reading back. A full backup
holds the user accounts with their password hashes, and the audit logs: keep it as private as the
data itself (a `--project` or `--estimate` backup has no accounts). Check your setup,
stored schema versions, optional local tools and auth configuration at any time with:

    uv run buildmetric doctor --data data
    uv run buildmetric storage upgrade-schemas --data data --dry-run
    uv run buildmetric storage upgrade-schemas --data data

An upgrade only stamps the current `schema_version` on models and estimates saved without one: it
changes nothing else. A `null` list (for example `openings:` with nothing after it) is still an
error to fix, not an empty list.

## What BuildMetric does not do yet

- Automatic whole-sheet takeoff from scanned drawings: scans and images work in **assisted mode**
  (calibrate scale from two known points, trace rooms/walls/openings or structural members with
  the Draw tools, and run local Tesseract OCR on cropped boxes for unconfirmed text/schedule
  proposals).
- Sloping or curved walls within a plan, and rooms that are not built from rectangles. A plan
  drawn turned as a whole is read (section 1); a wing at another angle is cropped and read on
  its own.
- Shapes not read from drawings, waiting on sample drawings to read them from: staircases,
  lintels, chajjas (sunshades), parapets, L- and T-shaped columns, and shear walls. Enter them
  in the Structure tab (staircases, lintels), as wall heights and external faces (parapets), or
  as manual or extra lines (chajjas, odd-shaped columns, shear walls).
- Automatic wall/opening takeoff from section drawings (elevation drawings propose exterior wall
  heights, stepped bays, gable peaks, and level datums for explicit confirmation before
  applying).
- Items other than flooring, skirting, wall plaster, paint, wall tiles, ceiling plaster and
  ceiling paint (with beam sides), external plaster & external paint, brickwork, door and window shutters, frames and fittings, and
  footings (excavation, PCC bed, concrete, formwork), the frame (columns, beams, slabs and
  lintels, concrete and formwork), and reinforcement (bar bending schedule and steel items).
  Footings, columns, frame beams and slabs, and the reinforcement written in their schedules,
  are read from structural drawings; lintels, staircases, edges and the extra for height are
  entered in the Structure tab or the model file. Others are entered as manual items, derived
  items (with a thickness where the unit changes) or items the same as another.
- Spaces that walls do not close are found only where an edge layer or a boundary line you
  draw closes them (see Boundary lines in section 2).
- Beams are not read from drawings: enter them from the structural drawings under **Beams
  below the slab**.
- Services (electrical points and fittings, plumbing, fire fighting) are not counted from
  drawings: enter their counts as manual items.
- Reinforcement is read from schedules only, not from sections or bar marks on the plans;
  bars in zones, cranked and extra bars, and helical bars are left for you to enter.
- External faces are read from the plan only: the height of each face (a parapet, a plinth, a
  stepped roof) comes from what you enter.
- Raw drawing-to-drawing overlay comparisons are not drawn yet: upload a revision (keeping
  your settings and edits) and compare the takeoff with a frozen baseline on the **Changes** tab
  (section 7).
