# M4 / M5b Public Cross-Building Validation Report

Milestone 4 validates BuildMetric end-to-end across **8 diverse, openly licensed architectural drawings**, and Milestones 5b-1 & 5b-2 add **3 public structural/CAD plans** (`StructOptima` MIT + `Innerscene` CC0-1.0), all collected from public repositories/libraries outside `benchmarks/private/`. Every downloaded drawing stays git-ignored under `benchmarks/public/`, while provenance, SHA-256 checksums, test scenarios, and baseline expectations are committed in [`benchmarks/public_manifest.yaml`](../benchmarks/public_manifest.yaml).

To reproduce the suite cleanly:

```bash
uv run python benchmarks/public_validate.py --fetch
```

For each plan, the runner drives the local FastAPI app end-to-end: upload (`POST /api/projects/{pid}/drawings`) → calibrate / select page / crop region (`POST .../read`) → render PNG (`/page.png`) → draft model (`POST .../apply`) → complete minimal schema-valid building inputs → run takeoff (`POST /api/projects/{pid}/takeoff`) → export workbook (`/export.xlsx`, verifying all 6 sheets and cached values on every Excel formula via `openpyxl`) → render marked-up PDF (`/markup.pdf`).

---

## 1. Tested Drawings & Results

All 11 public plans carry verified licenses (`MIT` or `CC0-1.0`) and SHA-256 digests (`benchmarks/public/` stays separate from `benchmarks/private/`):

| ID | Source & License | Format & Units | Scenario Exercised | Read Output (Scale, Layers, Geom) | Pipeline & Export | Status |
|---|---|---|---|---|---|---|
| `autocad_mcp_nhapho` | `2ez4gcx/autocad-mcp` (`examples/Nha-pho-5x18-KT.pdf`), MIT | PDF, mm (`1:100`, 9 pages) | Layered PDF via marked-content streams (no `/OCProperties`), multi-plan sheet page 3 cropped to ground floor (`Tang 1`) | 13 layers, `1:99.98` (dims), 8 walls, 4 spaces, 6 openings, 3 tags | 7 BOQ items, 63 lines, 91 formulas, PNG + markup PDF | **Pass** |
| `archdesign_model1` | `Mhrnqaruni/architectural-design-pipeline` (`pages/models/model-1-drawings.pdf`), MIT | PDF, m (plotted `1:50` A3, 8 pages) | Lowercase AIA layers (`a-wall`, `a-wall-patt`), 50 SHX stroke-text rows (`ocr_engine=None`), manual `1:50` ratio, open porch | 14 layers, `1:50.0` (manual), 17 walls, 8 spaces, 21 openings, 2 ext loops | 7 BOQ items, 149 lines, 177 formulas, PNG + markup PDF | **Pass** |
| `floorplanner_wiscaway` | `pjm4github/FloorPlanner` (`docs/evidence/wiscaway2026-08-30R2g.pdf`), MIT | PDF, imperial (`1/8"=1'-0"` p1, `1/4"=1'-0"` p2) | Unlayered vector PDF (`unlayered.py`), continuous tick-chained feet-inches dims, `3648`/`6080` window-code distractors, 502 sloping lines (45° wing) | Unlayered, `1:95.89` (dims; `1:47.95` on p2), 37 walls, 2 closed core spaces, 12 openings | 7 BOQ items, 92 lines, 120 formulas, PNG + markup PDF | **Pass** |
| `dxfdrafting_villa_dxf` | `rmabood9-web/dxf-drafting` (`examples/villa-plan.dxf`), MIT | DXF (`$INSUNITS=6`, m) | AIA layers + `A-WALL-PATT` hatch, Unicode Arabic room names + metric room labels, `D1`–`D3` / `W1`–`W3` tags | 9 layers, `1:100.0` (units), 6 named rooms, 12 tags, 9 walls, 7 spaces, 13 openings | 6 BOQ items, 79 lines, 103 formulas, PNG + markup PDF | **Pass** |
| `dxfdrafting_villa_pdf` | `rmabood9-web/dxf-drafting` (`examples/villa-plan.pdf`), MIT | PDF, m (plotted `1:100`) | Unlayered vector PDF companion with 72 SHX stroke-text rows and stated `1:100` ratio | Unlayered, 72 stroke rows, `1:100.0` (manual), 45 walls, 9 spaces, 17 openings | 7 BOQ items, 179 lines, 207 formulas, PNG + markup PDF | **Pass** |
| `pdf2skp_demo_flat` | `jakubkowalczyk-builds/PDF2SKP` (`examples/demo-flat.dxf`), MIT | DXF (`$INSUNITS=5`, cm) | Compound NCS/ISO layers (`A-WALL-EXT-EXST`, `A-WALL-INT-EXST`, `A-WALL-OPEN-DOOR`, `A-WALL-OPEN-WIND`) | 5 layers, `1:100.0` (units), 9 walls, 5 spaces, 11 openings, 1 ext loop | 7 BOQ items, 94 lines, 122 formulas, PNG + markup PDF | **Pass** |
| `jscad_floorplan` | `jscad/sample-files` (`dxf/dxf-parser/floorplan.dxf`), MIT | DXF (`$INSUNITS=4` header, drafted in inches) | Wrong `$INSUNITS` override to dimension scale (`1:254.01`), XREF layers (`A-OPENING`), `%%u` codes, inline-gapped AutoCAD dims, 14 sloping wall lines | 17 layers, 164 spans (0 dropped), `1:254.01` (dims), 52 walls, 16 spaces, 28 openings | 7 BOQ items, 319 lines, 347 formulas, PNG + markup PDF | **Pass** |
| `bartu_2plus1_turkish` | `BartuOzasci/plan-to-walkthrough-demo` (`public/2plus1_kat_plani.dxf`), MIT | DXF (`$INSUNITS=6`, m) | Non-English Turkish CAD layers (`A-DUVAR`, `A-DUVAR-TARAMA`, `A-KAPI`, `A-PENCERE`, `A-OLCU`, `A-AKS`, `A-METIN`) auto-profiled | 10 layers, `1:100.0` (units), 21 walls, 5 spaces, 20 openings, 1 ext loop | 7 BOQ items, 145 lines, 173 formulas, PNG + markup PDF | **Pass** |
| `structoptima_sample_design` | `Ameerpeta-Srinidh/StructOptima` (`samples/sample_design.dxf`), MIT | DXF (`1:10` manual; drafted mm) | Structural layout with `FOOTINGS`, `COLUMNS`, single-line `BEAMS` (clear spans between columns) and slab bays | 5 layers, `1:10.0` (manual), 6 footings, 6 columns, 7 beams, 2 slabs | 10 BOQ items, 13 lines, 63 formulas, PNG + markup PDF | **Pass** |
| `structoptima_preplaced_columns` | `Ameerpeta-Srinidh/StructOptima` (`samples/plans/preplaced_columns.dxf`), MIT | DXF (`1:10` manual; drafted mm) | Column + single-line beam grid (`3 x 3` columns, `12` clear beam spans `3700`/`4700`, `4` bays) | 3 layers, `1:10.0` (manual), 0 footings, 9 columns, 12 beams, 4 slabs | 6 BOQ items, 8 lines, 38 formulas, PNG + markup PDF | **Pass** |
| `innerscene_factory` | Innerscene library (`factory-site-and-floor-plan-1-200`), CC0-1.0 | DXF (`$INSUNITS=4`, mm) | Free-standing `400 x 400` column squares on `A-WALL` (with finding), grid bubbles, wall hatch | 10 layers, `1:100.0` (units), 21 columns, 0 beams, 0 slabs | 2 BOQ items, 2 lines, 12 formulas, PNG + markup PDF | **Pass** |

### Ground-Truth Geometry Spot Checks on Public Sheets

Several public drawings print published room-area tables directly on the sheet:

- **`autocad_mcp_nhapho.pdf` (Page 3, `TẦNG 1` cropped):** `WC` `4.39 m²` vs `4.39 m²` printed; `SÂN PHƠI` `4.38 m²` vs `4.39 m²` printed; `BẾP + ĂN` `19.77 m²` vs `19.78 m²` printed.
- **`archdesign_model1.pdf` (Page 4, `A-102` vs sheet `A-000` area table):** `Ensuite` `2.98 m²` vs `2.99 m²`; `Master bedroom` `10.09 m²` vs `10.10 m²`; `Bedroom 2` `9.32 m²` vs `9.33 m²`; `Walk-in` `2.38 m²` vs `2.34 m²` (and `2.34 m²` exact on page 5 `A-103`).
- **`bartu_2plus1_turkish.dxf`:** Extracted closed spaces `15.39`, `11.06`, `6.15`, `9.76`, `50.79 m²` closely match the room area text written on the plan (`15.41`, `11.84`, `6.21`, `9.86`, `51.75 m²`).

---

## 2. Generalisation Fixes Implemented in `src/buildmetric/`

Each issue exposed by the public plans was fixed generically in `src/buildmetric/` and covered by synthetic unit tests:

1. **Discover CAD layers from content streams without `/OCProperties` (`pdf.py`):**
   Real CAD-exported PDFs (`autocad_mcp_nhapho.pdf`, `archdesign_model1.pdf`) often attach `/Layer` metadata to paths and spans while leaving `doc.get_ocgs()` empty, causing `ex.layers == []` even when `layer_profile` held 13–14 layers. `read_page` now unions `doc.get_ocgs()` with non-empty layer names on spans and segments.
   - Synthetic test: `test_layer_names_discovered_without_ocg_catalog` in `tests/test_drawing.py`.

2. **Layer role classification (`layers.py`):**
   - `A-WALL-OPEN-WIND` (`pdf2skp_demo_flat.dxf`) was previously matched as `"wall"` instead of `"window"` (dropping windows and fragmenting walls from 9 into 26). Updated the `"window"` regex for bounded `WIN`/`WIND`/`WINDOW` tokens; verified `walls` drops cleanly to 9 and `openings` rises to 11.
   - `A-WALL-PATT` (`dxfdrafting_villa_plan.dxf`, `archdesign_model1.pdf`, `autocad_mcp_nhapho.pdf`) fell through to `"wall"` because `PATTERN` did not match `PATT`. Hatch patterns now match bounded `PATT` before `"wall"`.
   - `A-OPEN` and `xref-...$0$A-OPENING` now match `"door"` (after `"edge"` rules keep `FP-X-OPEN-EDGE` / `OPEN TO SKY` as edges, and floor or slab openings such as `A-FLOR-OPEN` / `SLAB-OPEN` as edges, not doors).
   - Added standard non-English/ISO architectural layer patterns (including Turkish `A-DUVAR`, `A-DUVAR-TARAMA`, `A-KAPI`, `A-PENCERE`, `A-OLCU`, `A-AKS`, `A-METIN` plus common European equivalents) and `A-AREA-IDEN` text layers.
   - The full words `WINDOW` and `PATTERN` still match anywhere, as before M4, so `WINDOWFRAME` stays a window layer and `BRICKPATTERN` a hatch (not wall faces); only the short `WIN`/`WIND`/`PATT` need a word boundary. The public results are unchanged by this.
   - Synthetic test: `test_compound_hatch_open_and_multilingual_layers` in `tests/test_drawing.py`.

3. **Imperial dimension parsing, chained ticks, inline-gapped lines & distractor resistance (`patterns.py`, `scale.py`, `extract.py`):**
   - On `floorplanner_wiscaway.pdf`, bare 4-digit US opening W/H codes (`3648`, `6080`, `2448`) calibrated a false `1:382.68` scale (~4× error) because `scale.py` ignored imperial feet-inches dimensions (`19'-3"`, `112'-11"`) and continuous tick-divided dimension chains. Added `parse_imperial_mm` + `IMPERIAL_SCALE_RE` (`1/8"=1'-0"`, `1/4"=1'-0"`), split chained dimension lines at interior perpendicular extension lines and diagonal tick `marks`, and prioritized imperial feet-inches calibration over unitless integers on imperial sheets. Result: `1:95.89` on page 1 (printed `1:96`) and `1:47.95` on page 2 (printed `1:48`).
   - On AutoCAD-style inline dimensions split around center text (`jscad_floorplan.dxf`), `scale.py` now merges collinear left/right flanking dimension segments when no unbroken segment on that axis spans the text. Result: 31 of 58 dimensions agree at exact `1:254.01` (`10 × 25.4`).
   - Synthetic test: `test_imperial_scale_with_chained_and_inline_gapped_dimensions` in `tests/test_drawing.py`.

4. **DXF readable sheet scaling, control-code decoding & Unicode text (`dxf.py`):**
   - Small-coordinate or mis-unit DXFs (e.g. inches drafted with `$INSUNITS=4` on `jscad_floorplan.dxf`, or unitless `$INSUNITS=0` architectural plans) were squeezed below `60 mm` at `1:100`, dropping 163 of 164 texts as `< 0.3 pt`. `_choose_ratio` now steps down (`50..1`) whenever paper span `< 60 mm` or median text `< 0.8 pt` while preserving `1:100`/`1:250` on standard metric/cm/m DXFs.
   - `_decode_dxf_text` strips `%%u`/`%%o`/`%%k` codes and decodes `%%d`, `%%p`, `%%c`, `\U+XXXX` escapes (`%%uGREAT ROOM` → `GREAT ROOM`, `29.58 m\U+00B2` → `29.58 m²`).
   - `_insert_text` preserves non-Latin-1 Unicode text using an available system TrueType font rather than replacing characters with `?` (`dxfdrafting_villa_plan.dxf` recovered all 6 named rooms instead of `'????'`).
   - Synthetic tests: `test_small_coordinate_dxf_keeps_text_legible` and `test_dxf_decodes_control_codes_and_unicode` in `tests/test_dxf.py`.

5. **Single-space openings on internal nib/spur walls (`geometry/floor.py`):**
   - When an opening sits in a projecting nib wall inside one undivided polygon (`jscad_floorplan.dxf` `O16`), both face probes hit the same `SpaceGeom` (`['S2', 'S2']`), causing `ProjectModel` validation to reject `spaces: [R, R]` when `room.count == 1`. `_connect` now deduplicates identical space hits (`['S2']`) while keeping distinct identical-group twins (`['S1', 'S2']`).
   - Synthetic test: `test_opening_in_internal_nib_wall_does_not_repeat_the_same_space` in `tests/test_geometry.py`.

---

## 3. Known Product Limits Confirmed on Public Plans

- **Scanned raster PDFs:** Raster-only PDFs (0 vector segments) are rejected cleanly as unreadable scans rather than hallucinating geometry.
- **SHX stroke text without local OCR:** Stroke-text rows are detected and highlighted (`stroke_text` count + warning), but reading labels/tags/schedules from vector strokes still requires installing local Tesseract OCR or re-exporting CAD drawings with TrueType text.
- **Room names without `L × B` dimensions:** Plans writing only room names or `"Name / area m²"` (`autocad_mcp_nhapho.pdf`, `bartu_2plus1_turkish.dxf`, `jscad_floorplan.dxf`, `floorplanner_wiscaway.pdf`) accurately extract every room's area and wall lengths, while leaving room names `None` until assigned in the Review table or with the on-drawing `NameSpace` tool (avoiding fragile heuristics that misclassify text notes as rooms).
- **Oblique / curved walls:** Sloping walls (`45°` garage wing in `floorplanner_wiscaway.pdf`, `14` oblique lines in `jscad_floorplan.dxf`) are safely skipped and counted in `issues` for manual measurement; large open spaces bounding oblique walls remain open until closed by hand boundaries.
- **Unitless DXFs without dimensions & non-English schedules:** A DXF with `$INSUNITS=0` and zero drawn `DIMENSION` entities cannot auto-calibrate scale without user calibration by points/ratio, and schedule tables outside English heading conventions (`DOOR/WINDOW SCHEDULE`) require entering opening types in Schedules.
- **Right-to-left Unicode glyph ordering:** Embedded TrueType fallback preserves non-Latin characters cleanly (keeping `isalpha()` labels non-empty), though PyMuPDF extracts RTL scripts in visual glyph order without a bidi reordering dependency.
