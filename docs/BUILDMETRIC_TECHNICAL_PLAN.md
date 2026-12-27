# BuildMetric — Technical Planning Document (v0.1)

**Status:** Planning only. No application code has been written.
**Date:** 6 December 2026
**Inputs analysed:**
- the sample project's hostel ground-floor plan (PDF): architectural ground-floor plan, one A1 sheet
- the sample project's revised estimate (PDF): a 654-page estimate/bill workbook printed from Excel

**How to read the labels in this document**

| Label | Meaning |
|---|---|
| **[Verified]** | Checked directly in your two files during this analysis (method in Appendix B) |
| **[Public]** | From public vendor or third-party pages (sources in Appendix C) |
| **[General knowledge]** | Not researched in this session; verify before relying on it |
| **[Assumption]** | A working assumption that affects the design; listed so it can be corrected |
| **[Recommendation]** | My decision or advice |
| **[Engineer to confirm]** | Must be confirmed by the civil or billing engineer before it is encoded |

---

## 1. Executive summary

**Can it be done?** Yes, for a well-defined set of items, with an engineer reviewing the result. "No one has to do it manually" is not realistic. "The engineer reviews and corrects instead of preparing from scratch" is realistic, and that is where the value lies.

**What the analysis of your files showed:**

1. **Your drawing is machine-readable, not just an image.** [Verified] The GF plan is a vector PDF plotted from AutoCAD 2022, and it keeps **36 CAD layers** (WALL, DOOR, WINDOW, COL, BEAM, DIMENSIONS, AR - Col-Grid, brick hatch, and others). Every one of its 31,559 vector paths can be read *with its layer name*, and all 1,428 words of text (dimensions, room labels such as `ROOM 4200x3000`, and tags such as `D3` and `W2`) come out exactly, with no OCR. For this kind of input, most extraction is **deterministic geometry and text processing, not AI**. That is what makes a ₹0 MVP feasible.
2. **The scale in the title block is wrong for this file.** [Verified] The title block says `A2-1:200`. Calibrating against the 20 grid bays gives **1:112.49**, with 19 of 20 bays within ±0.2%. The system must calibrate scale from dimensions and never trust the stated scale.
3. **The engineer's conventions differ from raw geometry.** [Verified] The reference estimate bills flooring from the **room label sizes** (`Room (4200 X 3000) 14 × 4.200 × 3.000 = 176.400`), adds door-sill strips (`Door (D3) 35 × 1.000 × 0.115`), deducts shared doors in plaster at **−0.5 per adjoining room**, and uses **different heights** for brickwork (2.700 / 2.850 m) and plaster (3.050 m). These rules have to be encoded deliberately and confirmed with the engineer.
4. **A floor plan alone is not enough.** [Verified] Brick heights depend on beam depths, plaster heights on slab levels, and the structural-glazing tag `G1` appears on the plan but **is missing from the door-window schedule**. The system must detect missing information and ask for it rather than invent it.
5. **Only part of the 654-page workbook comes from drawings.** [Verified] It holds 9 report types. Detailed measurements, BBS, material consumption and extra items come from drawings. The deviation statement, RA bill abstract (work done), rates and level sheet need contract, site and survey data.
6. **Value is concentrated.** [Verified, approximate parse] About 89 of roughly 553 Revised Bill Abstract line items are measured civil items (m³, m², kg, MT, quintal), and they carry **about 76% of the BOQ value (~₹12.5 cr of ~₹16.4 cr)**. Most of the remaining line items are MEP items measured by count or running metre.

**Recommendation:**
- Build a **local-first web application** in Python with a deterministic pipeline: layered vector PDF or DXF → extraction → geometry reconstruction → engineer review → rule-based takeoff → Excel in the department's Nos × L × B × H format.
- Use AI only where it adds value (mapping BOQ descriptions, normalising layer names and notes, raster drawings later). It is **never** used for arithmetic.
- **MVP:** architectural finishing and masonry quantities (flooring, skirting, internal plaster, ceiling plaster, painting, door/window schedule, brickwork) for all floors of one building.
- **Time:** about **5–7 months full-time** (about 10–14 months part-time) for a solo developer with AI coding agents.
- **Go**, starting with Phase 0 and Phase 1, on condition that you can get the native `.xlsx` of this estimate, the full drawing set it was prepared from, and a few hours of an engineer's time.

---

## 2. Understanding the actual problem

### 2.1 What a billing engineer actually does (from the reference estimate)

[Verified] The detailed measurement sheets (Hostel Block, PDF pp. 395–515) follow one consistent pattern:

```
SL | BOQ No | Description of work            | Nos | Length | Width | Height | Quantity | Unit
42 | 42     | Providing Designation 100A B/W ...
   |        | A > Ground Floor
   |        | Grid no. - X0/Y9 to Y12         |  1  | 5.240  | 0.230 | 2.700  |  3.254   |
   |        | Deduction for Window (W1)       | -5  | 2.000  | 0.230 | 1.900  | -4.370   |
   |        | ...                             |     |        |       |        |          |
   |        |                     Total Qty. .......... (A)         | 269.465  | Cum
```

The engineer:
1. Reads the whole drawing set: architectural plans for each floor, sections and elevations, structural layouts and schedules.
2. For every BOQ item, writes **measurement lines**. Each line has a *location description* (a room name or grid reference), *Nos × L × B × H*, and deductions entered as negative Nos.
3. Totals each item per building block, then builds the abstract, BBS, material consumption, extra items and, for running bills, the work-done and deviation statements.

### 2.2 What the 654-page reference workbook contains

| Pages | Report | Data it needs | Can come from drawings? |
|---|---|---|---|
| 1–114 | Deviation chart / comparative statement (Original TS vs BOQ vs Work Done vs To Be Done, saving/excess) | quantities, rates, site progress | **Partly.** The revised design quantity can; the rest is contract and progress data (Phase 9) |
| 115–196 | Revised Bill Abstract (BOQ qty, rate, amount, work done up to the 6th RA bill, to be done, cumulative by block) | quantities, rates, RA bill data | Quantity column only |
| 197–322 | Detailed Measurements: main building | drawings | **Yes (core)** |
| 323–394 | Detail Measurement of Reinforcement (BBS): main building | structural drawings | Yes, later (Phase 8) |
| 395–515 | Detailed Measurements: Hostel Block | drawings | **Yes (core)** |
| 516–640 | BBS: Hostel (about 272 t of steel; unit weights 0.395 to 3.850 kg/m) | structural drawings | Yes, later (Phase 8) |
| 641–646 | Materials Consumption Statement (coefficient × quantity) | quantities + coefficient table | Yes, deterministic once quantities exist |
| 647–650 | Extra Items (e.g. FRP fire doors) | drawings + new rates | Quantities yes, rates no |
| 651–654 | Level sheet (BS/IS/FS/HI/RL survey) | site survey | **No** |

### 2.3 The real problem in one sentence

> Convert **a drawing set + the contract BOQ + the governing measurement rules** into **traceable measurement lines that an engineer is willing to sign**, and render them in the department's Excel format.

The arithmetic is the easy part. The hard parts are:
- **(a)** reconstructing rooms, walls and openings reliably from drawings made by different consultants;
- **(b)** reproducing the engineer's measurement conventions exactly;
- **(c)** collecting data that lives on *other* drawings (heights, beam depths, schedules), and flagging it when it is missing.

### 2.4 Expectations to correct

| Expectation | Reality | Consequence for the design |
|---|---|---|
| "AI reads the drawing and generates the full Excel." | For CAD-origin PDFs, *deterministic* extraction is more accurate than AI vision. Vision models can misread small dimension text and can invent values. | Deterministic core. AI is an optional assistant. |
| "No one has to do it manually." | Conventions, missing data and drawing errors always need judgement. | Engineer-in-the-loop review is a core feature, not an afterthought. |
| "Generate all 654 pages." | Rates, work done, survey levels and MEP items are not in architectural drawings. | Scope: design quantities first; contract and billing layers later. |
| "One floor plan is enough." | Heights, beam depths and finishes come from other drawings or specifications. | A required-information matrix, with `MISSING_INFO` statuses. |
| "Support scanned drawings too, from day one." | Raster takeoff is research-grade and accuracy is unproven. | Vector PDF and DXF first; assisted measuring for scans later. |
| "Zero cost forever." | Development and local running can be ₹0. Sending *client* drawings to free AI tiers is not acceptable (§16). | AI off by default; spending gated on measured value (§19). |

---

## 3. Product scope and boundaries

### 3.1 Scope by stage

| Stage | In scope |
|---|---|
| **MVP** | Layered vector PDF (AutoCAD-plotted) and DXF input. Architectural floor plans for all floors of one building. Sheet register, scale calibration, door/window and room schedules. Flooring, skirting, internal wall plaster, ceiling plaster, internal painting, door/window counts and areas, brickwork (115 and 230 mm). Engineer review UI. Excel: detailed measurement, abstract, schedules, review and assumptions. |
| **Post-MVP** | AI assistance (BOQ mapping, layer and notes interpretation), external finishes from elevations, structural concrete and formwork from structural drawings, BBS and steel, multiple buildings, drawing revisions and deviation statement, materials consumption, department template profiles, DWG input, unlayered vector PDFs. |
| **Much later / research** | Scanned and raster *automatic* takeoff, MEP takeoff, BIM/IFC import, cloud multi-tenant SaaS, AutoCAD plugin channel. |
| **Out of scope** | Creating rate analyses, recording site work-done (RA bills need site progress, not drawings), survey level sheets, tender management. |

### 3.2 What is possible, practical, demonstrable and production-ready

| Capability | Technically possible | Practical solo | MVP-demonstrable | Production-ready when | Engineer verification |
|---|---|---|---|---|---|
| Text, dimensions and schedules from layered vector PDF or DXF | Yes (verified) | Yes | Yes | Tested on 10+ consultants' sheets | Low |
| Scale calibration from dimensions | Yes (verified) | Yes | Yes | Yes | Confirm per sheet |
| Room, wall and opening reconstruction (layered vector) | Yes | Yes, with significant effort | Yes, on benchmark drawings | Diverse drafting styles handled | Review every floor |
| Finishing quantities | Yes | Yes | Yes | After pilot | Rules must be confirmed |
| Brickwork | Yes, given heights from structure | Yes | Yes, with parameters | After pilot | Rules + heights |
| Structural concrete from schedules | Yes | Yes | No (post-MVP) | Phase 7 + benchmark | Yes |
| Automatic BBS | Possible for regular members with schedules | Hard; months of work | No | Long-term | Essential |
| Unlayered vector PDF | Partly (heuristics, ML) | Medium | Partial | Later | Yes |
| Automatic takeoff from scans and photos | Research-grade | No (assisted measuring: yes) | Assisted only | Long-term | High |
| Deviation statement | Yes, once quantities, BOQ, rates and progress data exist | Yes (data plumbing) | No | Phase 9 | Yes |

---

## 4. Competitor and workflow analysis

| Product | Input | Approach | What is publicly documented | Source confidence |
|---|---|---|---|---|
| **AutoScan** (Newton Software, India) | AutoCAD drawings, inside AutoCAD | CAD geometry (add-on) | BOQ for major items. **LBD measurement sheets and abstracts.** Concrete for footing, column, beam and slab with shuttering. Finishing items: plaster, paint, flooring, skirting, dado, waterproofing. | [Public] directory listings, not vendor documentation |
| **AutoSteel** | (from your demo) | (from your demo) | I found **no public documentation** in this search, so I make no claims beyond what you saw. | — |
| **Togal.AI** | PDFs and images | Computer vision / ML | Detects walls, floors, ceilings, doors and windows; areas and lengths; export to Excel/PDF; positioned as AI-*assisted*. Vendor claims "up to 98%" on floor plans, with no stated methodology. Reviewers note weaker civil/sitework. | [Public] vendor + G2/Capterra |
| **Kreo** | PDF, CAD, images | AI-assisted takeoff | Auto Measure, Auto Count, Auto Scale, chat-style search of drawings; newer "agentic" features. Some reviewers say auto-measure output needs significant clean-up. | [Public] vendor help + reviews |
| **PlanSwift**, **Bluebeam Revu** | PDF / images | Mainly on-screen manual or assisted measuring | Click-to-measure areas, lengths and counts, with calibration. | [General knowledge] |
| **Autodesk Takeoff**, **RIB CostX**, **Glodon Cubicost** | 2D drawings and/or BIM models | 2D measuring plus model-based quantities; Cubicost builds a 3D model from CAD for building and rebar quantities | — | [General knowledge]; verify before citing |

**Lessons**

1. **There are two families of product.** CAD and model geometry is deterministic and accurate when the drawing is correct, but tied to CAD formats or licences. Image AI is flexible with inputs, but every vendor positions it as *assisted* and reviewers report clean-up work. Neither family removes the human.
2. **The gap BuildMetric can fill:** the **Indian public-works measurement format** (Nos × L × B × H lines with grid and room descriptions, IS 1200 / CPWD-style deductions, department abstracts), produced from the **PDFs contractors actually receive**, **without an AutoCAD licence**, with **line-level traceability** back to the drawing. AutoScan covers the format but runs inside AutoCAD on DWG. The Western AI tools do not target this format or these measurement rules.
3. **Differentiators to design for:**
   - the layered-PDF path (verified viable on your sheet);
   - configurable rule sets per department, such as CPWD, a state PWD or a state building corporation;
   - every Excel line linked to highlighted drawing evidence;
   - revision diffs feeding deviation statements.

---

## 5. Functional requirements

| ID | Requirement | Stage |
|---|---|---|
| FR-01 | Create a project with header data: name of work, client, agreement no., building blocks, floors | MVP |
| FR-02 | Upload vector PDF and DXF. DWG via a user-installed converter. | MVP (DWG later) |
| FR-03 | Detect file and page type: vector with layers, vector without layers, raster, SHX-text-as-geometry | MVP |
| FR-04 | Sheet register: drawing no., title, revision, discipline, floor. Auto-filled, then confirmed by the user. | MVP |
| FR-05 | Scale calibration per view region from dimension strings and grid, with a residual report. Flag a conflict with the stated scale. | MVP |
| FR-06 | Extract schedule tables (door/window first) | MVP |
| FR-07 | Detect the grid system (axis labels and positions) | MVP |
| FR-08 | Reconstruct rooms (name, label size, polygon), openings (tag, type, host wall, adjoining rooms), walls (thickness class, length, grid reference) and columns | MVP |
| FR-09 | Cross-checks produce a list of issues: missing, conflicting, low confidence | MVP |
| FR-10 | Review UI: overlay highlights, edit, verify, statuses, issues queue | MVP |
| FR-11 | Project parameters: floor, plaster and brick heights; finish per room type; skirting and dado heights | MVP |
| FR-12 | Import the contract BOQ (item no., description, unit, rate) and map items to calculators. Manual in MVP; AI-suggested in Phase 6. | MVP |
| FR-13 | Deterministic takeoff using a versioned, configurable rule set | MVP |
| FR-14 | Excel export: measurement sheets, abstract, schedules, review sheet. Formulas stay live. | MVP |
| FR-15 | Traceability: line → source entities, sheet, region, rule, parameters, corrections | MVP |
| FR-16 | Append-only audit log of corrections and approvals | MVP |
| FR-17 | Floor-wise and block-wise totals | MVP |
| FR-18 | Marked-up drawing PDF with numbered highlights matching line IDs | MVP stretch |
| FR-19 | Drawing revisions: upload, diff, re-apply corrections | Phase 9 |
| FR-20 | Structural concrete, excavation, PCC, formwork | Phase 7 |
| FR-21 | Reinforcement / BBS and steel abstract | Phase 8 |
| FR-22 | Materials consumption, extra items, deviation statement | Phase 9 |
| FR-23 | Assisted measuring on raster drawings | Phase 10 |

## 6. Non-functional requirements

| Area | Requirement |
|---|---|
| Accuracy | No quantity is marked `VERIFIED` without a human action. Every difference from the reference is explainable. |
| Determinism | The same files, rule-set version, parameters and corrections produce identical measurement lines. Stable entity IDs. |
| Traceability | Every exported quantity carries a line ID that resolves to its sources, rule and inputs. |
| Confidentiality | Local-first. Drawings never leave the machine unless the user enables a provider for that project. |
| Performance (target) | One A1 layered sheet processed in under 60 s on the i5-1240P laptop. Full re-takeoff after a correction in under 2 s. |
| Offline | The full MVP works offline. |
| Extensibility | New item calculators, rule sets, layer profiles and Excel templates can be added without touching the pipeline core. |
| Testability | Golden tests per calculator, benchmark harness per release, Excel formula recalculation tests. |
| Cost | ₹0 infrastructure for the MVP. |
| Platform | Windows 11 first; the browser UI is platform-agnostic. |
| Maintainability | A modular monolith one developer can hold in their head. No microservices. |

---

## 7. Recommended architecture

### 7.1 Style

[Recommendation] A **local-first modular monolith**: one Python process with a background worker, a browser UI on `localhost`, and SQLite plus a file store on disk.
- The drawing pipeline is a chain of **pure stages** with typed inputs and outputs.
- Each stage's output is saved as JSON. That makes every stage debuggable, cacheable and testable on its own.
- Hosting later means deploying the same app to a server; nothing has to be rewritten.

### 7.2 Architecture diagram

```mermaid
flowchart TB
    subgraph CLIENT["Engineer's browser (localhost)"]
        UI["React review workspace<br/>PDF.js viewer + SVG overlays<br/>entity tables, issues, takeoff lines"]
    end

    subgraph APP["BuildMetric app: single Python process (modular monolith)"]
        API["FastAPI<br/>REST API + serves built UI"]
        JOBS["Job runner<br/>background worker + jobs table"]

        subgraph PIPE["Drawing pipeline: deterministic, stage artifacts saved as JSON"]
            ING["Ingest<br/>hash, file/page type, layer detection"]
            EXT["Primitive extraction<br/>vector PDF, DXF (raster later)"]
            SHT["Sheet understanding<br/>title block, view regions, scale, tables"]
            SEM["Semantics<br/>layer profile, text classes"]
            GEO["Geometry reconstruction<br/>grid, walls, columns, openings, rooms"]
            VAL["Validation<br/>cross-checks to issues"]
        end

        subgraph QTY["Quantity side: deterministic"]
            REV["Review patches<br/>corrections applied as overlays"]
            MAP["BOQ item to calculator mapping"]
            TKO["Takeoff engine<br/>calculators + rule sets + parameters"]
            XLS["Excel writer<br/>templates, formulas, trace"]
        end

        AIG["AI gateway (optional, off by default)<br/>provider adapters, cache, eval logs"]
    end

    DB[("SQLite now, PostgreSQL when hosted<br/>projects, sheets, entities, lines, audit")]
    FS[("File store<br/>originals, renders, stage JSON, exports")]

    UI <--> API
    API --> JOBS
    JOBS --> ING --> EXT --> SHT --> SEM --> GEO --> VAL
    VAL --> DB
    API <--> DB
    DB --> REV --> TKO
    MAP --> TKO
    TKO --> XLS --> FS
    ING --> FS
    EXT --> FS
    SEM -.->|suggest layer and text classes| AIG
    MAP -.->|suggest item mappings| AIG
    SHT -.->|raster title blocks, later| AIG
```

### 7.3 Data flow

```mermaid
flowchart LR
    F["Drawing file<br/>PDF or DXF"] --> P["PrimitiveSet<br/>paths + layer, text spans + bbox"]
    P --> S["SheetModel<br/>regions, scale, title block, tables"]
    S --> FM["FloorModel<br/>grid, walls, columns, openings, rooms"]
    FM --> I["Issues<br/>missing, conflict, low confidence"]
    FM --> R{"Engineer review"}
    I --> R
    R -->|audited patches| VFM["Reviewed FloorModel"]
    PRM["Project parameters<br/>heights, finishes per room type"] --> T
    BOQ["Contract BOQ<br/>item no, description, unit, rate"] --> MAP["Item to calculator mapping"] --> T
    RS["Rule set, versioned<br/>IS 1200 / CPWD / dept practice"] --> T
    VFM --> T["Takeoff engine"]
    T --> ML["MeasurementLines<br/>Nos x L x B x H, provenance, status"]
    ML --> X["Excel workbook<br/>+ marked-up drawing PDF"]
```

### 7.4 Module responsibilities

| # | Responsibility | Module | Nature | Uses AI? | Runs async? | Human gate |
|---|---|---|---|---|---|---|
| A | Drawing ingestion | `ingest` | Deterministic | No | Yes (job) | — |
| B | PDF and CAD parsing | `extract.pdf_vector`, `extract.dxf` | Deterministic | No | Yes | — |
| C | Image preprocessing | `extract.raster` (later) | Conventional CV | No | Yes | — |
| D | OCR and text extraction | Vector: embedded text, **no OCR needed** (verified). Raster: OCR engine, later. | Deterministic / ML | Optional (raster) | Yes | Confirm low-confidence text |
| E | CAD geometry extraction | `extract.*` | Deterministic | No | Yes | — |
| F | AI drawing interpretation | `ai` (gateway + task modules) | Probabilistic | Yes | Yes | **Always** confirmed by the user |
| G | Structured engineering data | `model` (Pydantic schemas) | Schema | No | — | — |
| H | Geometry reconstruction | `geometry` | Deterministic algorithms | No (raster ML later) | Yes | Floor review |
| I | Quantity calculation | `takeoff` | Deterministic | **Never** | Sync (fast) | — |
| J | Rules and deductions | `rules` | Deterministic, configurable | **Never** | — | Engineer confirms the rule set per project |
| K | Validation and confidence | `validate` | Deterministic checks | Optional second opinion, later | Yes | Issues resolved by a human |
| L | Human review and correction | `review` + UI | — | — | — | Core |
| M | Excel generation | `excel` | Deterministic | No | Sync | Export preflight |
| N | Project and version management | `store`, `revisions` | — | — | — | Confirm the sheet register |
| O | Logging and audit | `audit` | Append-only | — | — | — |

### 7.5 Human approval gates

1. **Sheet register:** which file is which floor, discipline and revision.
2. **Scale and layer profile:** shown with calibration residuals.
3. **Floor model review:** rooms, openings, walls; every issue resolved or accepted.
4. **Project parameters and BOQ mapping:** heights, finishes, which calculator serves which BOQ item.
5. **Export preflight:** count of unverified lines and of `MISSING_INFO` items; the user chooses to block or to export with flags.

### 7.6 Error handling

- Each stage returns `result + issues[]`. It does not throw on bad drawings.
- A crash in one sheet does not stop the others.
- Parsing runs in a subprocess with a timeout and memory guard, as protection against malformed PDFs.
- A failure becomes an `UNSUPPORTED` or `MISSING_INFO` status that appears in the UI and in the Excel review sheet. It never becomes a silent zero.

### 7.7 Scaling without premature complexity

| Trigger | Change |
|---|---|
| Single user, local | SQLite, in-process worker (MVP) |
| First hosted pilot, a few users | Same app on a small VPS. SQLite is still fine at that load, or move to PostgreSQL (Alembic migrations make this a configuration change). |
| Concurrent heavy processing | Separate worker process; still no Redis, because the jobs table is the queue |
| Many tenants | PostgreSQL, object storage, authentication; reconsider a queue only when measured contention exists |

---

## 8. Technology stack and decisions

| Concern | Choice | Why | Rejected or deferred |
|---|---|---|---|
| Language | **Python** (one version pinned with `uv`: the newest one all dependencies ship Windows wheels for; your installed 3.14 already runs PyMuPDF) | Best ecosystem for PDF, CAD, geometry and Excel; strong support from AI coding agents; one language for pipeline and API | Node/TS backend (weak CAD and geometry libraries); C#/.NET AutoCAD plugin (needs an AutoCAD licence and ties you to Autodesk; a possible future channel) |
| Vector PDF text, paths, layers, rendering | **PyMuPDF** | [Verified] gives the layer of every path, text with coordinates, table geometry and fast rendering | pdfminer.six / pdfplumber (MIT; I did not verify they expose layer membership); pypdfium2 (rendering and text, weaker path access). Kept as licence fallbacks behind an adapter. |
| DXF | **ezdxf** (MIT) | Mature; entities, blocks, DIMENSION, HATCH; can render to SVG/PDF for the viewer | — |
| DWG | **ODA File Converter** (freeware, installed by the user) → DXF → ezdxf | Free; ezdxf has an add-on for it | LibreDWG (GPL, licensing friction); commercial ODA SDK later if needed |
| Geometry | **shapely 2 + numpy** | Polygonize, buffer, union, STRtree spatial index | CGAL (heavy); custom code (bug-prone) |
| Raster CV (later) | OpenCV | Standard | — |
| OCR (later) | PaddleOCR or Tesseract, plus a vision LLM for hard crops, all decided by benchmark | Free and local | Cloud OCR (cost and privacy) |
| Schemas | **Pydantic v2** | Validation; the same JSON Schemas drive LLM structured output | Plain dataclasses |
| API | **FastAPI** | Typed, Pydantic-native, small | Django (heavy), Flask (less typing) |
| Database | **SQLite (WAL) + SQLAlchemy 2 + Alembic**; PostgreSQL when hosted | Zero setup; backup is a file copy; migration path ready | PostgreSQL from day 1 (operations overhead); MongoDB (relations and audit fit SQL) |
| Jobs | In-process worker + jobs table | Drawings take seconds to minutes; no infrastructure | Celery, Redis, RQ (not needed until there are many users) |
| Excel | **openpyxl** | Formulas, styles, merged cells, number formats, print setup, **loads existing templates** | XlsxWriter (cannot edit templates; possible fast path for huge outputs); pandas (no formatting control) |
| Excel verification | **LibreOffice headless** recalculation in tests | Free; proves the formulas match Python's values | formulas / pycel libraries (partial function coverage) |
| Frontend | **React + TypeScript + Vite**; **PDF.js** viewer with SVG overlay; TanStack Table or AG Grid Community | Interactive drawing and table review; a static build served by FastAPI | Next.js (no server-side rendering needed); Streamlit or Gradio (too limited for a synchronised viewer and tables); Electron (only for later packaging) |
| LLM access | A **thin in-house provider interface** (about 200 lines) over the official SDKs, using JSON-schema structured output | No lock-in, testable, cacheable | LangChain / LlamaIndex (heavy and fast-changing); **autonomous agent frameworks** (a takeoff must be deterministic and auditable, so no long-running autonomous agent is needed) |
| Testing | pytest, hypothesis (property tests), golden files, Playwright (end-to-end) | Free | — |
| Tooling | uv, ruff, pyright/mypy, pre-commit, Git with a private GitHub repo | Free | — |

**Licensing flags to resolve before selling** [Public / General knowledge; verify]
- **PyMuPDF** is dual-licensed: **AGPL-3.0** or a **commercial licence** from Artifex. It is fine for prototyping. Before a closed-source *hosted* product, either buy the commercial licence, release your source under AGPL, or switch implementations behind the `PdfVectorSource` adapter.
- **ODA File Converter** is free to download, but its terms for commercial use and redistribution must be checked. Do not bundle it; let users install it.
- **LibreDWG** is GPLv3. Avoid linking it into proprietary code.

---

## 9. Drawing-processing strategy

### 9.1 Input formats: reliability and order of support

| Format | Geometry reliability | Text | Layers / semantics | Support |
|---|---|---|---|---|
| **DXF** (exported from DWG) | Exact (model units) | Exact | Layers, **blocks with names and attributes**, DIMENSION entities with measured values | **MVP** |
| **Layered vector PDF** (AutoCAD plot with layer info) | Exact on paper, scaled by calibration | Exact (TrueType text) | Layers preserved (verified); blocks *exploded* into loose paths | **MVP, first priority** (what contractors actually receive) |
| **DWG** | Exact | Exact | Full | MVP-optional via ODA → DXF |
| **Vector PDF without layers** | Exact on paper | Exact | None; inferred from line weight, colour, hatch, arcs | Phase 6+ |
| **Vector PDF with SHX text drawn as strokes** | Exact | **No text layer**; OCR on a render | Varies | Detect in MVP and route to OCR later |
| **Scanned PDF / photo** | Approximate (skew, distortion, resolution) | OCR | None | Phase 10, *assisted* mode first |

**First supported format:** [Recommendation] layered vector PDF *and* DXF, because the downstream model is the same for both. Your sample proves the PDF route. DXF gives even more: block names, exact model units, and DIMENSION entities.

### 9.2 Evidence from your GF plan [Verified]

| Property | Value |
|---|---|
| Producer | AutoCAD 2022 (pdfplot16), single page, 2384 × 1684 pt = A1 (841 × 594 mm) |
| Layers (optional content groups) | 36, e.g. `WALL` (2,645 paths), `brick hatch` (4,760), `DOOR` (274), `WINDOW` (2,946), `COL` (131), `coloumn hatch` (131), `BEAM` (132), `AR - Col-Grid` (2,221), `A-Anno-Dims` (2,316), `DIMENSIONS` (925), `DOOR WINDOW TAGS` (112), `furniture` (6,080, which is noise and can be filtered by layer) |
| Vector content | 31,559 paths, 84,210 segments (77,137 lines, 6,724 Bézier curves for door swings and similar, 349 quads) |
| Text | 1,428 words with exact coordinates; mostly horizontal, with 323 vertical lines of text |
| Stated scale | `A2-1:200` |
| Calibrated scale | **1:112.49** from 20 grid bays (Y1 to Y20, total 47,975 mm); 19 of 20 bays within ±0.2%; the shortest bay (315 mm) at +0.48% |
| Door/window schedule | 12 types extracted from the table: D1 2000×2100 … V2 600×600, with sill and lintel levels |
| Tag counts on plan | D1 5, D2 4, D3 34, D4 27, D5 4, W1 8, W2 30, W2′ 2, W3′ 1, W4 2, V1 2, V2 1, **G1 2 (not in the schedule)** |
| Room labels | Inconsistent formats in the same sheet (`3000X4200`, `4200x3000`, `4200X3000`) |
| Label vs geometry (crude ray test) | Exact where geometry is clean (e.g. the lift `1900x2500` measured 1899 × 2500; several rooms measured exactly 3000 or 2999 in one direction). Off where rays escape through door gaps or stop at wardrobe niches. This confirms the need for gap closing and a label-first approach. |

### 9.3 Vector pipeline (layered PDF and DXF)

1. **Ingest:** SHA-256 hash, page count, vector/raster ratio, layer list, text density. Detect SHX text drawn as geometry: many tiny stroke paths and almost no text spans.
2. **Primitive extraction:** every path segment → `{layer, kind, points, width, colour, dash}`; every text span → `{text, bbox, rotation, font size}`. For DXF: entities in model space with block references resolved but **block names kept**.
3. **Region segmentation:** a sheet usually contains several "views": the main plan, the schedule table, the title block, key plans and details, *possibly at different scales*. Find the title-block and table frames from long straight lines on the `Format` layer and table grids. Cluster the remaining geometry into view regions.
4. **Title block parsing:** labelled fields (DRG NO, DRG TITLE, SCALE, REV, DATE) by spatial key-value matching. Floor and discipline come from the title text, e.g. "BLOCK GROUND FLOOR PLAN" → level GF, architectural.
5. **Scale calibration per region** (§9.4).
6. **Text classification:** done mostly by rules.

   | Class | Example |
   |---|---|
   | Dimension | `4315` near a dimension line |
   | Room label | `ROOM` + `4200x3000` |
   | Opening tag | `D3`, `W2'` |
   | Grid label | `X13'`, `Y8'` |
   | Level | `+600MM`, `±0.00` |
   | Note | — |

7. **Table extraction:** cells from line geometry, then text assigned to cells, then rows → typed records (opening types).
8. **Layer profile:** map each layer name to a semantic class (`WALL` → wall, `brick hatch` → wall fill, `furniture` → ignore). Start from a built-in dictionary. Unknown layers go to the user, with AI suggestions in Phase 6. Save one **profile per consultant** for reuse.
9. **Geometry reconstruction** (§9.6) → FloorModel.
10. **Validation** (§9.10) → issues.

### 9.4 Scale identification and verification

- **Never trust the title-block scale alone.** It was wrong in your sample, probably because the sheet was plotted "fit to paper" or the text is stale [Assumption].
- **Primary method:** pair dimension *text* values with their dimension-line *lengths* in the same region. Fit mm-per-point with a robust median, and report the residual of every sample. In your file, the grid chain alone gave 20 consistent samples.
- **DXF:** model units are real units. Verify `$INSUNITS` and also check against dimension values, because drafters sometimes **override** dimension text. An override is reported as a conflict.
- **Accept** when at least 5 samples agree within 0.5%. Otherwise mark the region `NEEDS_REVIEW` and offer two-point manual calibration.
- **Multiple scales on one sheet:** calibrate each view region separately.

### 9.5 Dimension extraction

- **PDF:** a dimension is a text span plus a nearby dimension line (often two extension lines and tick marks or arrows, on a dimension layer). Associate them by proximity and orientation. Check the parsed value against the measured length × scale, and report disagreement above tolerance as `DIM_TEXT_GEOMETRY_CONFLICT`. Such disagreements are common where drafters hand-edit dimension text.
- **DXF:** DIMENSION entities give definition points and the actual measurement. Compare that with any text override.
- **Chains:** sum chained dimensions and compare with the overall dimension (e.g. the Y1 to Y20 chain sums to 47,975).

### 9.6 Geometry reconstruction (layered vector)

| Element | Method |
|---|---|
| **Grid** | Long dashed lines on the grid layer (cluster dashed segments by x or y; this worked in the spike) + bubble labels → named axes with real-world positions |
| **Columns** | Closed shapes on the COL and column-hatch layers → rectangles with size; snapped to grid intersections |
| **Walls** | The union of wall-hatch regions plus pairs of parallel lines on the WALL layer at standard spacings (115, 230, 300 mm …) → wall footprint polygons. Wall centrelines and thickness class come from the medial axis of the footprint. Split walls at columns and junctions. |
| **Wall grid reference** | Nearest grid axis + span between bounding axes → `Grid X1 / Y8 to Y9`, the engineer's own description format |
| **Openings** | A gap in the wall footprint + a door arc (Bézier on the DOOR layer) or window lines (WINDOW/GLASS) + the nearest tag (assignment by distance with uniqueness constraints) → opening `{type, width, host wall, side}`. Width checked against the schedule. |
| **Rooms** | Free space = floor region − walls − columns, with opening gaps **closed by virtual lines**. Then `polygonize` → faces. Each label is assigned by point-in-polygon. Faces with no label become `UNLABELLED_SPACE` issues (corridor, shaft …). |
| **Adjacency** | Each opening links the 1–2 rooms on its sides. This drives the "−0.5 per adjoining room" plaster deductions and door sills. |
| **Label vs geometry** | Compare label dimensions with the polygon's bounding dimensions. Outside tolerance → issue. Which value is *billed* is a rule-set choice (§11). |

### 9.7 Unlayered PDFs, SHX text, and blocks

- **No layers:** classify by line weight (in your sheet, walls are drawn heavier), hatch patterns, arcs for doors, and text cues. This is less reliable, so surface the classification to the user. Phase 6 can add a small learned classifier or vision-LLM labelling of *regions*, always confirmed by the user.
- **SHX text drawn as strokes:** detect it, render the page, OCR the text-shaped clusters, and mark that text `OCR` provenance, which always needs review.
- **Blocks:** PDFs lose block identity, so doors are identified by arcs and tags. DXF keeps it: `INSERT` names such as `DOOR-1000` and their attributes are strong evidence.

### 9.8 Raster and scanned drawings (later)

Pipeline: render → deskew → denoise → OCR (labels, dimensions) → line detection (LSD/Hough) → wall segmentation (an ML model would need training data) → calibration.

[Recommendation] Ship **assisted measuring** first: the user clicks corners and the app snaps to detected lines, with OCR-prefilled labels. Full automation only if a benchmark proves it.

### 9.9 Incomplete drawing sets: the required-information matrix

Each calculator declares what it needs. If an input is missing, every line it would produce becomes `MISSING_INFO`, with a specific request such as *"Provide beam depth for walls on grid Y9 (structural drawing) or enter parameter"*.

| Item | From plan | From schedule | From sections / structural | From engineer / parameters |
|---|---|---|---|---|
| Flooring | Rooms (labels, polygons), doors | Door widths | — | Finish per room type; wall thickness at sills |
| Skirting | Room perimeters, doors | Door widths | — | Skirting height; which rooms |
| Internal plaster | Perimeters, openings, column offsets | Opening sizes | Ceiling / slab soffit height, beam drops | Plaster height convention, deduction rule |
| Ceiling plaster | Room areas | — | Beam sides and soffits | Rule |
| Painting | (from plaster) | — | — | Coats, which rooms |
| Brickwork | Walls (length, thickness, grid ref), openings | Opening sizes, lintel levels | Floor heights, beam depths | Thresholds; lintels measured separately? |

### 9.10 Conflict and missing-information detection (examples)

- Stated scale ≠ calibrated scale. **Seen in your sheet.**
- A tag on the plan is missing from the schedule. **Seen: `G1`.**
- A schedule type is never used on the plan.
- An opening's gap width differs from its schedule width.
- Room label ≠ polygon dimensions beyond tolerance.
- Dimension text ≠ measured length (an overridden dimension).
- A dimension chain sum ≠ the overall dimension.
- Grid labels differ between architectural and structural sheets. **Seen:** the estimate's brickwork references grids `X0` and `Y20'`, which do not exist on this plan (it has X1–X20, X13′, Y1–Y20, Y8′). The estimate was therefore prepared from a different grid set or revision.
- A floor has no section or structural data for heights.
- Two sheets claim the same floor and revision with different content.

### 9.11 Revisions

- Each upload is a `DrawingRevision` linked to a sheet identity (drawing no.).
- Entity IDs are stable hashes of (sheet identity, type, rounded geometry), so unchanged rooms keep their IDs.
- Corrections are **patches keyed by entity ID**. On a new revision they re-apply where the entity still matches; patches that no longer match become issues.
- A diff (rooms added or resized, openings changed) produces changed measurement lines. This later feeds the deviation statement.

### 9.12 Automatic vs requires confirmation

| Automatic (still shown) | Requires engineer confirmation |
|---|---|
| Text, schedule rows, tag counts, scale *calculation*, grid, layer-based geometry, quantities from verified inputs | Sheet → floor and revision mapping; accepting the calibrated scale; layer profile for a new consultant; label-vs-geometry conflicts; all heights; finish per room; BOQ mapping; rule-set choice; any AI-suggested value; anything `MISSING_INFO` |

---

## 10. AI model strategy

### 10.1 Where AI is and is not used

| Task | AI needed? | Approach |
|---|---|---|
| Text and geometry from vector PDF / DXF | **No** | PyMuPDF / ezdxf (verified) |
| Scale calibration | **No** | Dimension and grid fitting |
| Schedule tables | Mostly no | Table geometry + text; text-only LLM fallback for irregular tables |
| Layer name → semantic class | Helpful | Dictionary first; LLM suggestion for unknown names (text only); user confirms; saved per consultant |
| Room-name and label normalisation | Mostly no | Regex; LLM only for odd vocabulary |
| Wall, room and opening reconstruction (vector) | **No** | Computational geometry |
| General notes and specs → assumptions (e.g. "all internal walls 115 thk unless noted") | **Yes** | LLM extracts structured assumptions **with a quote of the source text**; user confirms |
| BOQ item description → calculator + parameters (e.g. "12 mm cement plaster 1:6" → `plaster_internal`, t = 12, mix 1:6) | **Yes** (high value) | LLM suggestion + confirmation; cached per SOR item; reusable across projects |
| Unlayered PDF element classification | Maybe | Heuristics first; vision model on cropped regions, confirmed by the user |
| Raster title block, page type and labels | Yes (later) | OCR + vision model |
| **Quantity arithmetic** | **Never** | Deterministic engine |
| Review summaries ("what changed since revision R0") | Optional | Generated from structured diffs, not from images |

**Long-running autonomous agents:** not used in the product. The workflow is a fixed pipeline with a few AI calls. An autonomous agent would add non-determinism and audit problems for no gain. ("AI agent" can still be the product's marketing description.)

### 10.2 Provider-independent design

- **One interface:** `complete_structured(task, schema, inputs) → (object, evidence, usage)`. Adapters for Gemini, Claude, any OpenAI-compatible endpoint, and local models (Ollama).
- **Task registry:** each AI task has a prompt version, a JSON schema, a default model tier, an eval set and a cost log.
- **Model tiers:** choose per task by benchmark, *not by price or brand*.
  - small and cheap (classification, names);
  - mid (BOQ mapping, notes);
  - multimodal (raster only).
- **Local models:** the GTX 1650 (4 GB) can run only small quantised models. CPU with 16 GB RAM can run about 7–8B quantised models slowly. That is good enough for layer-name classification of confidential projects; not for drawing vision. [General knowledge; measure on your machine]

### 10.3 Preventing inconsistent outputs

- Structured output against a JSON schema, temperature 0, versioned prompts.
- **Grounding rule:** every AI-extracted value must cite a source (text span ID, table cell, or quoted note). A value that does not exist in the source is rejected.
- Domain validators (a door width must be a schedule value; a layer class must be from the enum).
- For high-impact tasks, run twice or across two models. Disagreement → `NEEDS_REVIEW`.
- AI output is always a *suggestion* with provenance `AI_INFERRED`, and is never auto-`VERIFIED`.
- Cache by `(task, prompt version, model, input hash)`, so reruns are free and identical.

### 10.4 Cost control

- The core MVP pipeline makes **zero** AI calls.
- Send **text, not images**, wherever possible: layer lists, BOQ descriptions and notes are a few KB each.
- When vision is needed, send **cropped regions** at the lowest resolution that works.
- Batch similar items (e.g. 300 BOQ descriptions in a few calls). Cache permanently.
- A per-project token budget, with usage logged in the audit table.

### 10.5 Confidentiality

See §16. In short:
- AI is **off by default** per project.
- The Gemini **unpaid** tier may use submitted content to improve Google's products, including human review, and its terms say not to submit confidential information. Use it only on your own or public test data. [Public; check the current terms]
- Client drawings require providers whose terms exclude training use (paid tiers), or local models.
- Your **Claude Pro / Google AI Pro subscriptions are development tools** for coding with agents. They are generally not a licensed runtime backend for your own application; the app needs API keys. [General knowledge; check current terms]

### 10.6 Benchmarking models

For each AI task, an eval set with gold answers. Examples:

| Eval set | Size |
|---|---|
| Layer names across consultants | 300 |
| BOQ descriptions → calculator + parameters | 150 |
| Title blocks | 50 |
| Notes → assumptions | 50 |

Measure accuracy, abstention rate (correctly saying "not sure"), cost per item and latency. Rerun whenever a prompt or model changes. Ship an AI task only if it **beats the rules baseline** on its eval set.

---

## 11. Engineering calculation strategy

### 11.1 Principles

1. The **measurement line** is the atomic unit: description, Nos, L, B, H, quantity, unit, sign, rule references, input provenance, status.
2. **Calculators are plain, tested Python functions** per item family. Each declares its required inputs (§9.9). No formula DSL in the MVP; that would be disproportionate effort.
3. **Rule sets are versioned YAML** of parameters and thresholds. Each rule carries a citation field and a `confirmed_by` field. A project binds to one rule-set version.
4. **Units:** model in mm internally (integers where possible) and output in m with 3 decimals, as the reference does. Rounding is a rule-set setting (§11.4).
5. **Recalculate everything** after any correction. It is fast. Then diff against the previous lines to show what changed. Changed lines that were `VERIFIED` revert to `NEEDS_REVIEW`.

### 11.2 Quantity categories

Deduction thresholds marked *TBC* follow common IS 1200 / CPWD practice as I understand it. **All are [Engineer to confirm]** against the governing contract and specification.

| Category | Required drawing info | Formula (core) | Unit | Depends on | Deductions / additions (TBC) | Validation | Phase |
|---|---|---|---|---|---|---|---|
| Room areas | Room polygons / labels | L × B (or polygon area) | m² | Rooms | — | Label vs polygon; Σ rooms + walls ≈ gross floor area | MVP |
| Wall lengths and areas | Walls, grid, columns | Clear length between columns × H | m, m² | Grid, columns | Openings per item rule | Per-grid totals vs grid spacing | MVP |
| **Flooring** | Rooms, doors, finish per room | Σ(Nos × L × B) + door sills (W × wall t) − areas with a different finish | m² | Rooms, openings, finishes | Observed: door sills added (`D3 35 × 1.000 × 0.115`) | Floor area ≈ Σ room areas | MVP |
| **Skirting** | Room perimeters, doors | (Perimeter − door widths) × height (or running metre) | m² or m (per BOQ unit) | Rooms, openings | Door widths deducted; jambs? *TBC* | ≤ perimeter | MVP |
| Dado | Rooms (toilets, kitchen), openings | (Perimeter − openings) × dado height | m² | Rooms, openings | Openings within dado height *TBC* | ≤ wall area | MVP stretch |
| **Internal plaster** | Room perimeters, openings, column offsets | Σ(2 × L × H) + Σ(2 × B × H) + column offsets − openings | m² | Rooms, openings, heights | Common rule *TBC*: ≤ 0.5 m² no deduction; 0.5–3 m² deduct one face, no jambs added; > 3 m² deduct both faces, add jambs/soffits/sills. **Observed:** shared doors −0.5 per adjoining room. | Each room ≥ 0 | MVP |
| Ceiling plaster | Room areas, beams | L × B + beam sides (Nos = sides × beams) × length × drop, per rule | m² | Rooms, beams entered | Beam sides measured: rule `ceiling.measure_beam_sides` *TBC* | ≈ floor area | MVP (beam sides M3c) |
| External plaster | External face outlines from the plan, heights | Outline length × height − openings (by area band) + reveals of large openings | m² | Plan, heights entered | Rule-set bands (IS 1200 Part 12); observed: −0.5 per external opening *TBC* | Outline ≈ building perimeter | Built (M3c; heights entered, elevations not read) |
| Painting (internal / external) | From plaster | = plaster area (× coefficient for some finishes) | m² | Plaster | Per spec *TBC* | ≈ plaster area | MVP (internal) |
| Doors and windows | Tags, schedule | Count × W × H; frame lengths | Nos, m² | Openings | — | Tag count vs detected openings | MVP |
| **Brickwork** | Walls, grid, openings, heights | Nos × clear L × t × (floor-to-beam-bottom height) − openings (W × H × t) | m³ | Walls, heights, openings | Small-opening threshold *TBC*; lintels and bands measured separately? *TBC* | Σ wall length per thickness class | MVP |
| Excavation | Footing layout + schedule, depths | Nos × (L + working space) × (B + ws) × D | m³ | Footings | Per spec | ≥ footing volume | Phase 7 |
| PCC | Footing schedule | Nos × L × B × t | m³ | Footings | — | — | Phase 7 |
| RCC footings | Footing schedule | Block: L × B × D; sloped: h/3 (A1 + A2 + √(A1·A2)) | m³ | Footings | — | — | Phase 7 |
| Columns | Column schedule, heights | Nos × b × d × clear height | m³ | Floors | — | — | Phase 7 |
| Beams | Beam layout and schedule | Clear span × b × (D − slab t) per convention | m³ | Grid, columns | Junction convention *TBC* | — | Phase 7 |
| Slabs | Panels, thickness, openings | Panel area × t − openings > threshold | m³ | Grid, beams | Threshold *TBC* | — | Phase 7 |
| Staircases | Stair details | Waist slab + steps (½ × R × T × width × n) | m³ | Sections | — | — | Phase 7 |
| Shuttering / formwork | From concrete elements | Contact areas per element type | m² | Concrete | Per item (the reference splits by element type) | — | Phase 7 |
| Reinforcement / BBS | Bar details per member | Bars × cutting length; CL = Σ segments + hooks − bend deductions + laps | m → kg | Concrete members | Conventions *TBC* (IS 2502 / project) | Steel kg/m³ per member type within typical bands | Phase 8 |
| Steel weight | BBS | Length × d²/162 kg/m (the reference uses 0.395, 0.617, 0.888, 1.580, 2.470, 3.850) | kg, MT | BBS | — | Totals by dia | Phase 8 |
| Material consumption | Quantities + coefficient table | Qty × coefficient (cement, sand, aggregate, bricks per unit) | various | All items | — | — | Phase 9 |
| Extra items | Drawings + new item definitions | As per item | as per item | — | — | — | Phase 9 |
| Floor-wise abstract | All lines | Σ by item × floor × block | — | All | — | Ties to measurement totals | MVP |
| Deviation statement | Quantities over revisions + BOQ + rates + progress | Δqty × rate | ₹ | Revisions | — | — | Phase 9 |
| BOQ | Contract BOQ import | Quantities linked to items | — | Mapping | — | — | MVP (quantity column) |

**Standards** [Engineer to confirm which apply]
- IS 1200 (method of measurement, by part: earthwork, concrete, brickwork, plastering, flooring, painting and so on).
- CPWD Specifications and the CPWD analysis practice.
- State or department schedules of rates (the reference appears to be a state building corporation's project).
- IS 2502 for bar bending.

**Do not assume universality.** The rule set is bound per project and shows "unconfirmed" until an engineer confirms it.

### 11.3 Rule-set configuration (illustrative)

```yaml
ruleset: india_pwd_default
version: 0.1.0
status: DRAFT_UNCONFIRMED          # becomes CONFIRMED only with engineer + date
rounding:
  dimension_decimals: 3            # reference records 3 decimals (e.g. 5.240, 0.230, 2.700)
  quantity_decimals: 3
  round_at: line                   # line | item_total   -- TBC
flooring:
  dimension_source: room_label     # observed convention; alternative: geometry
  label_geometry_tolerance_mm: 50  # beyond this -> NEEDS_REVIEW
  include_door_sills: true         # observed: "Door (D3) 35 x 1.000 x 0.115"
plaster_internal:
  height_param: plaster_height     # reference uses 3.050 m
  shared_opening_factor: 0.5       # observed: -0.5 per adjoining room
  opening_bands:                   # TBC: IS 1200 Pt 12 as commonly applied
    - { max_area_m2: 0.5,  deduct_faces: 0, add_jambs: false }
    - { max_area_m2: 3.0,  deduct_faces: 1, add_jambs: false }
    - { max_area_m2: null, deduct_faces: 2, add_jambs: true }
  citation: "IS 1200 Pt 12 (TBC); reference estimate PDF p.459"
brickwork:
  height_rule: floor_to_beam_bottom   # reference uses 2.700 / 2.850 m
  min_deductible_opening_m2: 0.1      # TBC (IS 1200 Pt 3 / contract)
  measure_between: columns
```

### 11.4 Rounding and units

- Compute in mm and m² at full precision.
- Apply rounding *only* where the rule set says: per line or per total, and to how many decimals. The reference shows 3-decimal dimensions and quantities [Verified]. IS 1200's general rules specify their own rounding; which convention applies is *TBC*.
- Excel shows the same rounding through `ROUND` in formulas, so the workbook and the engine agree.

### 11.5 Calculation flow: worked example (Hostel GF)

**Flooring, BOQ item 63** (600 × 600 vitrified tiles) [Verified against the reference values]

```
Input  : 14 rooms labelled 4200 x 3000 (CAD_TEXT), finish = vitrified (project parameter)
Line   : "Room (4200 X 3000)"   Nos 14 × L 4.200 × B 3.000            = 176.400 m²  ✓ matches reference
Input  : 35 openings of type D3 (width 1000 from schedule), host walls 115 thick
Line   : "Door (D3)"            Nos 35 × L 1.000 × B 0.115            =   4.025 m²
...
Total Qty (A) = Σ lines  →  linked to Abstract item 63
```

**Internal plaster, one hostel room** (illustrative; the external-window convention is *TBC*)

```
Room 4200 x 3000, plaster height 3.050 (parameter)
  Walls     2 × 4.200 × 3.050 = 25.620
            2 × 3.000 × 3.050 = 18.300
  D3 (1.0 × 2.1 = 2.10 m², band 0.5–3, shared with corridor) : −0.5 × 1.000 × 2.100 = −1.050
  W2 (1.5 × 1.9 = 2.85 m², band 0.5–3, external wall)         : −1   × 1.500 × 1.900 = −2.850   (TBC)
  Room total = 40.020 m²
```

**Observed point for the engineer:** in the Dining Hall the reference also applies −0.5 to **D1 (2.0 × 2.1 = 4.2 m², i.e. > 3 m²)**. That appears to differ from the ">3 m² → both faces + jambs" rule as commonly stated. Either the project follows a different practice, or I am reading the sheet wrongly. This is exactly why rules must be configurable and confirmed (Appendix A, Q4).

### 11.6 Validation checks (deterministic)

- Σ room areas + wall footprint + shafts ≈ gross floor area (within tolerance).
- Every opening tag maps to a schedule type, and each type is used.
- Opening count by type equals the tag count; each opening has 1–2 adjoining spaces.
- Wall heights ≤ floor height; plaster height ≥ brick height.
- No room's plaster quantity is negative; no item total is negative.
- Floor-to-floor consistency: typical floors give similar quantities (outliers are flagged).
- Steel ratios (kg/m³) per member type within configurable sanity bands (Phase 8).

---

## 12. Excel generation strategy

### 12.1 Template approach

- [Recommendation] **Our own default template** that mirrors the reference format: an `SL | BOQ No | Description | Nos | L | B | H | Qty | Unit` block, `A > Ground Floor` group headers, `Total Qty. .......... (A)` rows, and a header block with name of work, agency and agreement no.
- **User templates later**, through *template profiles*: a mapping from logical fields to columns and styles, for the 2–3 department formats you meet most often. Filling arbitrary user workbooks is high effort and fragile, so it is postponed.
- Excel is an **output, not the source of truth**. Corrections happen in the app, and the app regenerates the workbook. Engineers can still edit the exported workbook, because its formulas are live. Importing edited workbooks back into the app is postponed.

### 12.2 Smallest useful workbook (MVP)

```
BuildMetric_<Project>_<Building>_<date>_v<N>.xlsx
├── 1  Project Summary        header, drawing register (no., rev, file hash), rule-set version, parameters
├── 2  Measurement - <Block>  detailed Nos×L×B×H lines grouped BOQ item → floor → room/grid, live formulas
├── 3  Abstract               item, description, unit, qty per floor + total (formula links to sheet 2)
├── 4  Room Schedule          room, floor, label size, polygon size, finish, status
├── 5  Door-Window Schedule   type, size, sill, lintel, counts per floor (from drawing schedule + tags)
├── 6  Review & Assumptions   every non-VERIFIED line, MISSING_INFO, conflicts, assumptions with sources
└── 7  Trace (hidden-able)    line ID → sheet, drawing no., page, entity IDs, bbox, rule refs, provenance
```

**Later sheets:**

| Sheet | Phase |
|---|---|
| BOQ with rates and amounts | Phase 6/9 |
| Floor-wise quantities pivot | Phase 5 |
| Plaster & painting and flooring & tiles detail views | Phase 5 |
| Concrete measurements | Phase 7 |
| Reinforcement / BBS | Phase 8 |
| Material consumption | Phase 9 |
| Extra items | Phase 9 |
| Deviations and comparisons | Phase 9 |
| Change log | Phase 9 |

### 12.3 Formulas and references

| Cell | Formula | Notes |
|---|---|---|
| Qty (row 12) | `=IF(COUNT(D12:G12)=0,"",ROUND(PRODUCT(D12:G12),3))` | Blanks are ignored by PRODUCT; deduction rows carry a negative Nos |
| Item total | `=SUM(H10:H40)` | Within the item block |
| Abstract qty | `='Measurement - Hostel'!H41` | Never retyped |
| Amount (later) | `=ROUND(D5*E5,2)` | Qty × rate |

- Python computes every value independently. Tests recalculate the workbook in **LibreOffice headless** and assert that the formula results equal the Python values.
- Number formats are `0.000` for dimensions and quantities and `#,##0.00` for amounts, with units in their own column.
- Formatting: openpyxl styles, merged header cells, borders, wrapped descriptions, print titles (repeating header rows), A4 portrait/landscape, and footers `Page &P of &N` as in the reference.

### 12.4 Traceability, corrections and audit

- Each line has a **Ref** column (`ML-000412`). A cell comment carries a short provenance note ("label `4200x3000` on A-101 R0; count 14 rooms"). Status is shown by colour: no fill = verified, amber = needs review, red = missing info.
- Optionally, a **marked-up drawing PDF** with numbered highlights matching the Ref IDs (PyMuPDF annotations). This is one of the cheapest and strongest trust builders.
- The app keeps an append-only correction log. The workbook's Summary records drawing hashes, rule-set version and export version, so any workbook can be reproduced.

---

## 13. User experience and application modules

### 13.1 Platform

[Recommendation] A **local-first web app**: FastAPI serves the React UI on `localhost`.
- ₹0 hosting, and drawings never leave the machine.
- Works on any OS.
- Becomes hosted later without a rewrite, and can be packaged as a desktop app if users want one.

Rejected for now:
- **AutoCAD plugin:** needs an AutoCAD licence and .NET work, and excludes users who only receive PDFs.
- **Pure desktop:** more packaging effort, harder to iterate.

### 13.2 Screens

1. **Projects:** create a project (name of work, client, agreement, buildings, floors, rule-set preset).
2. **Drawings and sheet register:** upload. The auto-detected drawing no., title, revision, floor, discipline, vector/layer status and scale status are shown in a table and confirmed by the user (gate 1).
3. **Sheet setup:** calibrated scale with a residual chart, layer mapping panel (toggle layers on the drawing), and view regions (gate 2).
4. **Floor review (the main screen):** see the wireframe below.
5. **Parameters and finishes:** heights per floor, finish per room type (vitrified for rooms, ceramic for toilets …), skirting and dado heights.
6. **BOQ and mapping:** import BOQ Excel; map items to calculators (AI suggestions in Phase 6).
7. **Takeoff lines:** grouped by BOQ item → floor → room/grid, with provenance badges. Clicking a line highlights its sources on the drawing.
8. **Export:** preflight (unresolved issues, unverified lines), sheet selection, download, plus the marked-up PDF.

```
┌ Sample project ▸ Hostel ▸ GF Plan A-101 R0 │ Scale 1:112.49 ✓ (20 samples) │ Issues 3 ┐
│ ┌──────── Drawing (PDF.js + overlay) ────────┐ ┌ Rooms 27 │ Openings │ Walls │ Issues ┐│
│ │ [Layers▾] [Fit] [+] [-]                     │ │ ROOM 4200×3000  12.600 m² ✓ Verified  ││
│ │   ▭ selected room polygon (blue)            │ │ ROOM 3000×4200  12.600 m² ⚠ Δ label   ││
│ │   ◯ D3 tag ─ host wall highlighted          │ │ DINING 18420×10890 200.594 • Calc     ││
│ │   ▲ G1 issue marker                         │ │ ...                                   ││
│ └─────────────────────────────────────────────┘ └───────────────────────────────────────┘│
│ Selected: rm_0014 · label "4200x3000" (txt_0881) · polygon 4200×2999 (Δ −1 mm)            │
│ Finish: Vitrified 600×600 (BOQ 63) · Openings: D3 (corridor), W2 (external)               │
│ [Edit] [Mark verified ✓] [Next issue ⏎]                                                   │
└───────────────────────────────────────────────────────────────────────────────────────────┘
```

**Design principles:**
- Dense, keyboard-driven tables (Enter = next issue, V = verify).
- Engineering number formatting.
- Every number links to its evidence.
- Nothing is hidden behind "AI magic".

---

## 14. Data models and structured extraction schema

### 14.1 Entities

```mermaid
erDiagram
    PROJECT ||--o{ BUILDING : has
    BUILDING ||--o{ LEVEL : has
    PROJECT ||--o{ DRAWING_FILE : uploads
    DRAWING_FILE ||--o{ SHEET : contains
    SHEET }o--|| LEVEL : depicts
    SHEET ||--o{ ENTITY : yields
    ENTITY ||--o{ CORRECTION : "patched by"
    PROJECT ||--o{ BOQ_ITEM : "contract BOQ"
    BOQ_ITEM ||--o{ ITEM_MAPPING : "mapped to"
    ITEM_MAPPING ||--o{ MEASUREMENT_LINE : produces
    MEASUREMENT_LINE }o--o{ ENTITY : "traces to"
    LEVEL ||--o{ PARAMETER : "heights etc"
    PROJECT ||--|| RULESET_BINDING : uses
    PROJECT ||--o{ EXPORT : "workbook versions"
    PROJECT ||--o{ AUDIT_EVENT : logs
```

`ENTITY` is a typed union: `Room | Opening | OpeningType | Wall | Column | GridAxis | TextSpan | Issue`. Each entity has a stable ID, provenance, status, confidence and source references (sheet, entity or path IDs, bbox).

### 14.2 Statuses and provenance

| Status | Meaning |
|---|---|
| `EXTRACTED` | Read directly from the drawing (text, table, geometry) |
| `CALCULATED` | Derived deterministically from inputs that pass all checks |
| `NEEDS_REVIEW` | Low confidence, a failed cross-check, or a conflict |
| `MISSING_INFO` | A required input is absent; a specific request is shown |
| `UNSUPPORTED` | No calculator, or an unsupported format or geometry (e.g. a curved wall) |
| `VERIFIED` | Approved by a named user, with a timestamp; **only a human can set this** |
| `OVERRIDDEN` (flag) | Value changed manually; the original is kept in the audit log |

Provenance values: `CAD_TEXT`, `CAD_GEOMETRY`, `SCHEDULE_TABLE`, `DXF_DIMENSION`, `OCR`, `USER_INPUT`, `PARAMETER`, `RULE_DEFAULT`, `AI_INFERRED`.

```mermaid
stateDiagram-v2
    [*] --> EXTRACTED: read from drawing
    [*] --> MISSING_INFO: required input absent
    [*] --> UNSUPPORTED: no calculator or format
    EXTRACTED --> CALCULATED: checks pass
    EXTRACTED --> NEEDS_REVIEW: low confidence or conflict
    CALCULATED --> NEEDS_REVIEW: cross-check fails
    MISSING_INFO --> CALCULATED: engineer supplies value
    NEEDS_REVIEW --> CALCULATED: engineer corrects
    CALCULATED --> VERIFIED: engineer approves
    NEEDS_REVIEW --> VERIFIED: engineer accepts as-is
    VERIFIED --> NEEDS_REVIEW: upstream input or revision changed
```

### 14.3 Example extraction JSON (values from your GF plan where marked)

```json
{
  "schema_version": "0.1",
  "sheet": {
    "id": "sht_a101_r0",
    "file_sha256": "…",
    "page": 1,
    "kind": "VECTOR_PDF_LAYERED",
    "producer": "AutoCAD 2022 / pdfplot16",
    "paper_mm": [841.0, 594.1],
    "title_block": {
      "drawing_no": "PRJ/ARCH/A-101",
      "title": "HOSTEL BLOCK GROUND FLOOR PLAN",
      "revision": "R0",
      "issued": "2024-01-01",
      "stated_scale": "A2-1:200",
      "provenance": "CAD_TEXT",
      "status": "EXTRACTED"
    },
    "classification": { "discipline": "ARCHITECTURAL", "view": "FLOOR_PLAN", "level": "GF", "status": "NEEDS_REVIEW" },
    "scale": {
      "ratio": 112.49,
      "mm_per_pt": 39.684,
      "method": "GRID_DIMENSION_CHAIN",
      "samples": 20,
      "max_residual_pct": 0.48,
      "stated_ratio": 200,
      "status": "CALCULATED",
      "issues": ["ISS-001"]
    }
  },
  "layer_profile": {
    "WALL": "wall", "wall thin": "wall_thin", "brick hatch": "wall_fill",
    "COL": "column", "coloumn hatch": "column_fill", "BEAM": "beam_projection",
    "DOOR": "door", "WINDOW": "window", "AR - Window": "window", "GLASS": "glazing",
    "DOOR WINDOW TAGS": "opening_tag", "AR - Col-Grid": "grid",
    "A-Anno-Dims": "dimension", "DIMENSIONS": "dimension",
    "furniture": "ignore", "FUR": "ignore", "d-fittings": "ignore"
  },
  "grid": {
    "y_axes": [
      { "label": "Y1", "pos_mm": 0 }, { "label": "Y2", "pos_mm": 4315 },
      { "label": "Y3", "pos_mm": 6945 }, { "label": "Y20", "pos_mm": 47975 }
    ],
    "x_axes": "…"
  },
  "opening_types": [
    { "tag": "D3", "width_mm": 1000, "height_mm": 2100, "sill_mm": null, "lintel_mm": 2100,
      "source": { "type": "SCHEDULE_TABLE", "row": 3 }, "status": "EXTRACTED" },
    { "tag": "W2", "width_mm": 1500, "height_mm": 1900, "sill_mm": 900, "lintel_mm": 2800,
      "source": { "type": "SCHEDULE_TABLE", "row": 8 }, "status": "EXTRACTED" },
    { "tag": "G1", "status": "MISSING_INFO", "issues": ["ISS-002"] }
  ],
  "openings": [
    { "id": "opn_7c21", "tag": "D3", "type_ref": "D3", "host_wall": "wal_0331",
      "adjoining": ["rm_0014", "sp_corridor_02"], "gap_width_mm": 1000,
      "provenance": "CAD_GEOMETRY", "status": "CALCULATED" }
  ],
  "rooms": [
    { "id": "rm_0014", "name": "ROOM", "label_text": "4200x3000", "label_dims_mm": [4200, 3000],
      "polygon_dims_mm": [4200, 2999], "area_m2_label": 12.600,
      "dimension_source": "LABEL",
      "checks": [{ "rule": "label_vs_geometry", "delta_mm": [0, -1], "result": "PASS" }],
      "finish": { "floor": "BOQ-63", "status": "PARAMETER" },
      "status": "CALCULATED" }
  ],
  "issues": [
    { "id": "ISS-001", "severity": "WARNING", "type": "SCALE_CONFLICT",
      "message": "Title block states A2-1:200; geometry calibrates to 1:112.49 on this A1 sheet (20 samples, max residual 0.48%). Using calibrated scale.",
      "needs": "CONFIRM" },
    { "id": "ISS-002", "severity": "ERROR", "type": "TAG_NOT_IN_SCHEDULE",
      "message": "Tag G1 (structural glazing) appears 2x on plan but is absent from DOOR-WINDOW SCHEDULE. Size unknown; dependent deductions cannot be computed.",
      "needs": "INPUT" },
    { "id": "ISS-003", "severity": "ERROR", "type": "MISSING_INFO",
      "message": "Floor height, beam depths and plaster height are not on this sheet. Brickwork and plaster lines for GF are blocked until a section/structural drawing is added or parameters are entered.",
      "needs": "INPUT" }
  ]
}
```

(Values such as `rm_0014`'s polygon size are illustrative of the structure. The scale, schedule, tag and issue facts are verified.)

### 14.4 Example measurement line

```json
{
  "id": "ML-000412",
  "boq_item": "63",
  "calculator": "flooring@1.0.0",
  "ruleset": "india_pwd_default@0.1.0",
  "group": { "building": "Hostel", "level": "GF" },
  "description": "Room (4200 X 3000)",
  "nos": 14, "length_m": 4.200, "breadth_m": 3.000, "height_m": null,
  "quantity": 176.400, "unit": "Sqm",
  "inputs": [
    { "field": "length_m", "value": 4.2, "provenance": "CAD_TEXT",
      "source": { "sheet": "sht_a101_r0", "entities": ["txt_0881"] } },
    { "field": "nos", "value": 14, "provenance": "CAD_GEOMETRY",
      "source": { "rooms": ["rm_0014", "rm_0015", "…"] } }
  ],
  "rule_refs": ["flooring.dimension_source=room_label"],
  "status": "CALCULATED",
  "verified": null,
  "corrections": []
}
```

---

## 15. API and module boundaries

### 15.1 Internal module contracts (pure functions; each stage's output is persisted)

| Stage | Contract |
|---|---|
| ingest | `inspect(file) → FileInfo` (type, pages, vector/raster, layers, text density) |
| extract | `extract_primitives(file, page) → PrimitiveSet` |
| sheet | `understand_sheet(PrimitiveSet) → SheetModel` (regions, title block, tables, scale per region) |
| semantics | `apply_layer_profile(SheetModel, LayerProfile) → ClassifiedSheet`; `classify_text(...)` |
| geometry | `reconstruct_floor(ClassifiedSheet) → FloorModel` |
| validate | `check(FloorModel, Schedules, context) → list[Issue]` |
| review | `apply_patches(FloorModel, list[Correction]) → FloorModel` |
| takeoff | `run_takeoff(models, params, ruleset, mappings) → list[MeasurementLine]` |
| excel | `write_workbook(lines, project, template_profile) → bytes` |
| ai | `complete_structured(task, schema, inputs) → Suggestion` (never called from `takeoff`) |

**Dependency rule:** `takeoff` and `excel` must not import `ai`. Enforce this with an import-linter check in CI.

### 15.2 REST API (MVP)

| Method | Path | Purpose |
|---|---|---|
| POST / GET | `/projects`, `/projects/{id}` | Create and read projects |
| POST | `/projects/{id}/drawings` | Upload → returns a job |
| GET | `/jobs/{id}` | Processing status |
| GET / PATCH | `/sheets/{id}` | Sheet register fields, scale, layer profile |
| GET | `/sheets/{id}/overlay` | Entities in sheet coordinates for the viewer |
| GET | `/projects/{id}/model?level=` | Rooms, openings, walls with status |
| PATCH | `/entities/{id}` | Correction → audited patch |
| POST | `/entities/{id}/verify` | Human verification |
| GET | `/projects/{id}/issues` | Issues queue |
| PUT | `/projects/{id}/parameters` | Heights, finishes |
| POST / PUT | `/projects/{id}/boq`, `/projects/{id}/mappings` | BOQ import and mapping |
| POST | `/projects/{id}/takeoff` | Run takeoff → lines + diff |
| GET | `/projects/{id}/export.xlsx`, `/projects/{id}/markup.pdf` | Outputs |

### 15.3 Suggested repository structure (not created yet)

```
BuildMetric/
├── docs/                       # this plan, split per §25 recommendation
├── backend/
│   ├── buildmetric/
│   │   ├── ingest/             # intake, hashing, type & layer detection
│   │   ├── extract/            # pdf_vector.py (adapter), dxf.py, raster/ (later)
│   │   ├── sheet/              # title block, regions, scale calibration, tables
│   │   ├── semantics/          # layer profiles, text classifiers
│   │   ├── geometry/           # grid, walls, columns, openings, rooms, adjacency
│   │   ├── model/              # Pydantic domain + JSON schemas
│   │   ├── validate/           # cross-checks → issues
│   │   ├── review/             # patches, stable IDs, revision matching
│   │   ├── rules/              # rule-set loader + YAML presets
│   │   ├── takeoff/            # calculators per item family
│   │   ├── excel/              # writer, styles, template profiles
│   │   ├── ai/                 # gateway, provider adapters, tasks, prompts, eval
│   │   ├── store/              # SQLAlchemy models, repositories, file store
│   │   ├── jobs/               # worker
│   │   └── api/                # FastAPI routers
│   └── tests/{unit,golden,excel,api}/
├── frontend/                   # React + Vite + TS
├── benchmarks/
│   ├── projects/<id>/{drawings/, reference.xlsx, ground_truth/*.json}
│   └── runs/<date>/report.html
├── rules/                      # india_pwd_default.yaml, <dept>_variant.yaml
├── templates/                  # measurement_v1.xlsx styles
└── AGENTS.md / CLAUDE.md       # rules for AI coding agents (see §23)
```

---

## 16. Security and privacy

- **Confidential by nature** [Verified]: your plan's title block states that it is the sole property of the design consultant and must not be reproduced or used for other purposes. Get the client's permission before using any drawing as test data, and never put client drawings in a public repo.
- **Local-first:** files, database and exports stay on the engineer's machine. No telemetry.
- **AI is off by default** per project. When enabled:
  - send minimal data (text snippets, cropped regions), never whole drawing sets;
  - log exactly what was sent;
  - use providers whose terms exclude training on your data (paid tiers), or local models;
  - use the **Gemini unpaid tier** only with your own or public data. Its terms allow use of content for product improvement and human review, and advise against submitting confidential information. [Public; verify the current terms]
- **Integrity:** hash every upload; store rule-set versions; exported workbooks embed hashes, so results are reproducible and evidence is tamper-evident.
- **File safety:** parse in a subprocess with timeouts; validate type by content sniffing and size limits.
- **Secrets:** API keys in environment variables or the OS keychain; never committed.
- **When hosted (later):**
  - authentication: built in M10e (scrypt password hashes, server-side sessions, roles, access to each project and estimate; see 18.3);
  - storage: built in M10d (records in PostgreSQL, files in a private S3-compatible bucket, TLS with the certificate checked; audit logs only grow and baselines are written once, enforced by the database's triggers; see 18.3);
  - per-tenant data isolation;
  - TLS (Let's Encrypt);
  - encrypted disks and backups;
  - retention and deletion policy;
  - access logs;
  - dependency vulnerability scanning;
  - a data-processing agreement with clients.

---

## 17. Accuracy and benchmarking strategy

### 17.1 Benchmark dataset

- **Unit of benchmark:** a project = drawing set + the engineer's native `.xlsx` measurement workbook + the rule set the engineer confirmed.
- **Start with what you have:** Hostel Block GF (the plan + the reference rows). The **native `.xlsx`** and the **exact drawing revision** are needed: the PDF printout can be parsed, but columns are messy, and the grid labels differ between plan and sheet.
- **Grow to** at least 3 projects from at least 2 consultants before calling the MVP done, then about 10 for production. Include flawed drawings on purpose.
- **Ground truth for extraction:** annotate rooms, openings and walls using BuildMetric's own review UI. A corrected model *is* the annotation.
- **The reference is not automatically the truth:** an engineer adjudicates differences, and the golden set records the adjudicated value.

### 17.2 Metrics (separate per layer)

| Layer | Metric |
|---|---|
| Text extraction | Span recall (vector: expected ~100%, since text is embedded); character error rate for OCR (raster) |
| Dimension extraction | % of dimension strings associated with the correct dimension line; exact value match rate; override conflicts found |
| Scale | Residual % across samples; count of wrong-scale incidents (target: 0 undetected) |
| Room detection | Precision and recall (matched by label + polygon IoU ≥ threshold); mean and max area error % |
| Geometry reconstruction | Wall-length error per wall and per thickness class; column count accuracy |
| Opening detection | Count precision and recall per type; host-wall and adjacency accuracy |
| Quantity calculation | Exact match to hand calculations in golden tests (**must be 100%**, deterministic) |
| Excel correctness | Formula recalculation equals engine values; structure checks (totals linked, headers, print setup) |
| End-to-end | Per-item total Δ%; line match rate; missing lines (false negatives); extra lines (false positives); **value-weighted error** = Σ\|Δqty × rate\| / Σ(qty × rate) |
| Effort | Review and correction minutes per floor vs the engineer's manual baseline; corrections per 100 lines; % of lines accepted unchanged |

### 17.3 Comparing against the engineer's workbook

1. Parse the reference `.xlsx` into normalised lines `{item, block, level, location text, nos, L, B, H, qty}`.
2. Normalise location keys: room names with sizes; grid references such as `X1/Y8-Y9`.
3. Align lines within each item and level by optimal assignment (cost = text distance + dimension distance).
4. Classify each difference:

   | Class | Meaning |
   |---|---|
   | exact | Same line, same values |
   | dimension Δ | Same location, different L, B or H |
   | Nos Δ | Same location, different count |
   | missing | In the reference only (false negative) |
   | extra | In BuildMetric only (false positive) |
   | convention Δ | Explained by a rule toggle |
   | reference error | Adjudicated in BuildMetric's favour |

5. Report per item (Δ and Δ%), counts per class, the top root causes, and a clickable HTML report plus an `.xlsx` diff.
6. Track trends across runs. A regression fails CI.

### 17.4 Thresholds

Do not promise percentages. Set the MVP acceptance thresholds **after a measured baseline in Phase 5**, together with the engineer.

Candidate targets to validate (not guarantees):
- 0 undetected scale errors;
- 0 silent errors, meaning every difference traces to a flagged line or a documented convention;
- per-item totals within a tolerance the engineer accepts for supported items;
- review time a clear fraction of manual preparation time.

---

## 18. Phase-wise implementation roadmap

### 18.1 Why the order differs from the suggested phases

| Your phase | Where it goes | Why |
|---|---|---|
| P4 calculation engine, P5 Excel | **Moved to Phase 1** | They define the target contract (what "correct" means). They do not depend on extraction, are useful on their own, and let the benchmark run from week 3. |
| P1 + P2 ingestion and extraction | Merged into Phase 2 | One coherent "drawing → scaled, classified primitives" stage |
| P6 review UI | Phase 4, **before** broad extraction work | Extraction will never be 100%; review is the product |
| P7 benchmarking | **Continuous from Phase 0**, formalised in Phase 5 | Accuracy is the top priority, so it must be measured from the start |
| P8 structural + BBS | Split into Phase 7 (concrete) and Phase 8 (BBS) | BBS alone is a large module |
| P9 production | Phases 9 (lifecycle) and 10 (production and inputs) | Different risks |

### 18.2 Overview

| Phase | Name | Full-time weeks | Direct cost |
|---|---|---|---|
| 0 | Discovery, rules and golden benchmark | 2 | ₹0 |
| 1 | Domain model, takeoff engine and Excel (no drawings yet) | 3–4 | ₹0 |
| 2 | Vector ingestion and sheet understanding | 4–5 | ₹0 |
| 3 | Geometry reconstruction | 6–8 | ₹0 |
| 4 | Review and correction workspace | 4–6 | ₹0 |
| 5 | Pilot, benchmarking and **MVP release** | 3–4 | ₹0 |
| 6 | AI assistance layer | 3–5 | ₹0, then small |
| 7 | Structural concrete, excavation and formwork | 5–7 | ₹0 |
| 8 | Reinforcement and BBS | 6–10 | ₹0 |
| 9 | Lifecycle: revisions, deviation, materials, templates, external finishes | 5–7 | ₹0 |
| 10 | Production readiness and broader inputs | 6–10+ | Hosting, licences |

```mermaid
gantt
    title BuildMetric roadmap, full-time solo estimate (multiply by 1.7 to 2 if part-time)
    dateFormat YYYY-MM-DD
    axisFormat %b %y
    section MVP
    P0 Discovery and golden benchmark          :p0, 2026-12-14, 2w
    P1 Takeoff engine and Excel                :p1, after p0, 4w
    P2 Vector ingestion and sheet model        :p2, after p1, 5w
    P3 Geometry reconstruction                 :p3, after p2, 8w
    P4 Review and correction workspace         :p4, after p3, 5w
    P5 Pilot benchmark and MVP release         :p5, after p4, 4w
    section Post-MVP
    P6 AI assistance layer                     :p6, after p5, 4w
    P7 Structural concrete and formwork        :p7, after p6, 6w
    P8 Reinforcement and BBS                   :p8, after p7, 8w
    P9 Lifecycle revisions deviation materials :p9, after p8, 6w
    P10 Production and broader inputs          :p10, after p9, 8w
```

Some overlap is possible and sensible. For example, the viewer part of Phase 4 can start during Phase 3.

### 18.3 Phase details

#### Phase 0: Discovery, rules and golden benchmark (2 weeks, ₹0)

| Aspect | Detail |
|---|---|
| Objective | Define "correct" before building anything. |
| Features / work | Engineer interview (Appendix A). Obtain the native `.xlsx` + the exact drawing set and revisions (all floors, sections, structural). Rank items by the engineer's manual effort to confirm the MVP list. Write rule book v0 per MVP item. Transcribe the reference lines for the MVP items (Hostel GF, ideally all floors) into golden JSON. Write the benchmark protocol. |
| Technical implementation | A small script to parse the reference `.xlsx` into normalised lines (the first code written, in Phase 0's last days). |
| Modules | `benchmarks/`, `docs/` |
| Dependencies | Engineer availability; client permission to use the drawings |
| Deliverables | `PRODUCT_REQUIREMENTS.md`, `ENGINEERING_RULES_DISCOVERY.md` (each rule marked confirmed or unconfirmed), `ACCURACY_BENCHMARK_PLAN.md`, golden dataset v0 |
| Acceptance criteria | Golden lines re-sum exactly to the reference item totals. The engineer has answered Q1–Q8. The MVP item list is agreed. |
| Testing | Checks on the golden data (totals, units, no orphan lines) |
| Risks | No engineer access; no `.xlsx`. Fallback: parse the PDF printout. |
| Definition of done | The rule book and golden set are committed, and the engineer has signed off the MVP item list. |

#### Phase 1: Domain model, takeoff engine and Excel (3–4 weeks, ₹0). **First milestone**

| Aspect | Detail |
|---|---|
| Objective | Given a *correct* building model entered by hand (YAML or an Excel input template), produce measurement lines identical to the engineer's. |
| Features | Pydantic domain models. Rule-set loader. Calculators: flooring, skirting, internal plaster, ceiling plaster, internal painting, door/window schedule, brickwork. Provenance on every line. Excel writer (Summary, Measurement, Abstract, Schedules, Review). CLI: `buildmetric takeoff model.yaml -o out.xlsx`. |
| Technical implementation | Pure functions; mm integers internally; openpyxl with style presets; LibreOffice headless recalculation in tests. |
| Modules | `model`, `rules`, `takeoff`, `excel` |
| Dependencies | Phase 0 golden set and rule book |
| Deliverables | A working CLI. This is **already useful**: an engineer fills the input template and gets formatted, formula-driven sheets. |
| Acceptance criteria | For the golden MVP items, every line matches the reference (Nos, L, B, H, Qty), or the difference is explained by a documented rule toggle. Item totals match to 0.001. Formula recalculation equals engine values. |
| Testing | Unit tests per formula; property tests (deductions never make a room negative; totals equal Σ lines); golden tests; Excel recalculation tests |
| Risks | Unclear conventions (handled by rule flags); scope creep into a formula DSL (refuse it) |
| Definition of done | Golden tests green in CI; the engineer has looked at the output workbook and accepts the format. |

#### Phase 2: Vector ingestion and sheet understanding (4–5 weeks, ₹0)

| Aspect | Detail |
|---|---|
| Objective | Turn a layered PDF or DXF into a normalised, scaled, classified sheet model. |
| Features | Upload and hash. File and page type detection (including SHX-as-geometry). Primitive extraction with layers. Region segmentation. Title-block parsing. Scale calibration per region with residuals. Text classification. Schedule-table extraction. Layer-profile dictionary and editor. DXF adapter (DIMENSION, INSERT, HATCH, LWPOLYLINE). Optional DWG via ODA. Debug overlay renders. **First vertical slice:** rooms from labels → flooring lines → Excel, with no polygons yet. |
| Technical implementation | PyMuPDF behind a `PdfVectorSource` adapter; ezdxf; shapely for regions. Stage outputs saved as JSON. |
| Modules | `ingest`, `extract`, `sheet`, `semantics` |
| Dependencies | Phase 1 models |
| Deliverables | `buildmetric inspect <file>` → SheetModel JSON + an HTML/PNG debug report; end-to-end flooring from drawing labels |
| Acceptance criteria | On benchmark sheets: 100% of embedded text spans captured. Scale calibrated with at least 5 samples, residual ≤ 0.5%, or flagged. Schedule rows extracted equal the rows on the drawing. Tag and room-label recall measured (expected ≈ 100% for embedded text). Title-block conflicts flagged. |
| Testing | Fixture sheets (your GF plan + synthetic DXFs); snapshot tests of SheetModel JSON |
| Risks | Multiple viewports at different scales; rotated text; unlayered PDFs; SHX text |
| Definition of done | Your GF plan and at least 2 other sheets produce correct SheetModels; the flooring slice matches the golden lines that use labels. |

#### Phase 3: Geometry reconstruction (6–8 weeks, ₹0). **Highest technical risk**

| Aspect | Detail |
|---|---|
| Objective | Build the FloorModel: grid, columns, walls (thickness, grid reference), openings (type, host, adjoining rooms), rooms (polygon + label). |
| Features | §9.6 algorithms; label-vs-geometry checks; adjacency; wall descriptions in the engineer's grid format |
| Technical implementation | shapely (union, buffer, polygonize, STRtree); robust snapping tolerances in real mm; optimal assignment for tag association |
| Modules | `geometry`, `validate` |
| Dependencies | Phase 2 |
| Deliverables | FloorModel JSON + overlay render; issues list; plaster, skirting and brickwork now driven from the drawing |
| Acceptance criteria | Measured on benchmark floors and *recorded*, not promised: room precision and recall; area error; opening count by type vs tags; adjacency accuracy; wall length by thickness class vs reference. **Hard rule: no labelled room or tagged opening is dropped silently.** Each is matched or raised as an issue. |
| Testing | Synthetic DXF floor plans with known answers (generated programmatically: exact ground truth for free); real sheets with annotations; regression snapshots |
| Risks | Drafting variability (duplicate or overlapping lines, gaps, exploded hatches, curved walls, labels outside rooms) |
| Definition of done | Benchmark metrics recorded; the top 10 failure causes fixed or turned into flagged issues. |

#### Phase 4: Review and correction workspace (4–6 weeks, ₹0)

| Aspect | Detail |
|---|---|
| Objective | Let the engineer verify and correct quickly, with every quantity traceable. |
| Features | FastAPI + SQLite persistence; screens 1–8 (§13.2); patches and audit; statuses; issues queue; parameters; manual BOQ mapping; takeoff lines with trace; export with preflight; marked-up PDF (stretch) |
| Technical implementation | React/Vite/TS; PDF.js + SVG overlay in PDF coordinates; DXF rendered to PDF via ezdxf's drawing add-on, so there is one viewer for both |
| Modules | `api`, `store`, `review`, `jobs`, `frontend` |
| Dependencies | Phases 1–3 |
| Deliverables | A local app started with one command |
| Acceptance criteria | Every Excel line opens its evidence on the drawing. Corrections persist, recompute and are logged. No line is exported as `VERIFIED` without a user action. The engineer completes the GF hostel review unaided. |
| Testing | API tests; Playwright end-to-end tests for upload → review → export; a usability session with the engineer |
| Risks | UI scope creep. Mitigation: build only the screens in §13.2. |
| Definition of done | The engineer can complete one full floor end to end. |

#### Phase 5: Pilot, benchmarking and MVP release (3–4 weeks, ₹0)

| Aspect | Detail |
|---|---|
| Objective | Measure real accuracy and effort; fix the top causes; release the MVP. |
| Features | Benchmark harness (§17.3) with HTML diff reports; run on at least 3 floor sets from at least 2 projects; timed review sessions; floor-wise abstract; packaging (one-command start; installer later) |
| Dependencies | Phase 4; benchmark data |
| Deliverables | Benchmark report v1; MVP release; short user guide |
| Acceptance criteria | Thresholds agreed with the engineer *after* the baseline; zero silent errors; the engineer gives a go or no-go for real use |
| Testing | The benchmark suite in CI as a regression gate |
| Risks | Results below expectations. Response: narrow the supported items rather than widen. |
| Definition of done | Report published; go/no-go decision recorded. |

#### Phase 6: AI assistance layer (3–5 weeks, ₹0, then small)

- **Objective:** reduce setup effort without risking accuracy.
- **Features:**
  - provider-agnostic gateway;
  - BOQ description → calculator mapping;
  - layer-name mapping for new consultants;
  - notes → assumptions (grounded quotes);
  - unlayered-PDF classification assist;
  - eval sets and cost logs.
- **Acceptance:** each task beats its rules baseline on its eval set; all output is labelled `AI_INFERRED` and requires confirmation; core takeoff has no import path to `ai`.
- **Risks:** terms of free tiers; model drift. Mitigate with eval reruns and caching.

#### Phase 7: Structural concrete, excavation and formwork (5–7 weeks)

- **Inputs:** footing layout + footing schedule; column schedule; beam layouts and schedules; slab panels; sections.
- **Outputs:** excavation, PCC, RCC by element, shuttering by element type, all in the reference format (`Footing (F1) 4 × 2.000 × 2.600 × 2.500`).
- **Note:** footing and column quantities from *schedules* are largely text and table work. They may be faster to deliver than architectural geometry. **If the engineer says structural takeoff costs them the most time, swap Phase 7 ahead of parts of the architectural scope.**
- **Delivered as milestone M5**, in steps:
  - **M5a-1 (built):** line forms besides Nos × L × B × H (perimeter, beam soffit and sides, two sides, frustum with exact Excel terms, circular sections); derived lines (another item's total, or one group of it, such as filling = excavation − PCC − concrete in footings); line groups with subtotals; a `levels` selector on items; `rounding.round_at: line | item_total`; rule-set sections for excavation, concrete junctions and formwork faces, cited to IS 1200 Part 1:1992, Part 2:1974 and Part 5:1982 (all marked confirm; the defaults follow the observed sheet where it differs from IS 1200).
  - **M5a-2 (built):** footing schedule and footings; excavation (working space beyond the PCC bed or the footing), PCC bed (its projection is drawing data on the footing type, never a rule default), footing concrete (pad, sloped top as a frustum, pedestal), footing formwork (pad, pedestal and bed sides; a slope steeper than the rule set's angle is flagged), filling as a derived item; checks for footings measured twice or not at all; `examples/sample_frame.yaml`.
  - **M5a-3 (built):** column schedule and columns (rectangular and circular), frame beams (tie and plinth beams on the ground), slab panels with openings and projections, lintel rules over openings; concrete and formwork per member, with the junction rules both ways (columns full storey or to the slab soffit; beams overall or below the slab; beam formwork sides; ground-beam soffits), slab-opening thresholds, a check for mixed junction rules, and checks for members measured twice or not at all.
  - **M5a-4 (built):** staircases (flights with exact inclined lengths written as `=SQRT(run^2+rise^2)`, steps as width × tread × riser / 2, landings, landing beams under `concrete.landing_beam_depth`), formed edges in Rmt up to `formwork.edge_rmt_max_mm`, the extra for formwork propped higher than `formwork.extra_height_above_mm` in stages; a private structural benchmark of the conventions (kept in `benchmarks/private/`).
  - **M5b:** structural schedules and layouts read from drawings, and a review workspace, validated on public structural drawings:
    - **M5b-1 (built):** drawing `kind: architectural | structural` (`suggested_kind` from layers, schedules, title; `--structural` on CLI); footing and beam/slab layer roles; footing and column schedule readers (`mm`, metres, feet-and-inches, row-based & transposed Indian column tables); `geometry/structure.py` footing & column layout reading (nested-outline filtering, dashed PCC exclusion, circular columns, free-standing wall-layer square fallback); `apply_structure` with level-scoped column tags on floor-varying schedules, kept human fields, and `review_note` → `NEEDS_REVIEW` propagation on schedule-vs-geometry doubts; 3 structural plans in `benchmarks/public_manifest.yaml` (StructOptima MIT + Innerscene CC0-1.0).
    - **M5b-2 (built):** beam & slab framing schedule readers (metric, metres, feet-and-inches, plinth/ground headings); `geometry/structure.py` parallel beam bands & single-line centrelines trimmed to clear spans between column faces, closed slab panels & diagonal/word voids / cut-out openings; nullable `FrameBeam`/`Slab` dimensions with `review_note` → `NEEDS_REVIEW` on disagreements; framing-plan `FF` column skipping with explicit `columns_level`; updated StructOptima baselines (beams & slabs) in `public_manifest.yaml` / `public_validate.py`.
    - **M5b-3 (built):** **Structure** review tab (editable tables for footing types, footings, column types, columns, frame beams, slabs, staircases + flights/landings, extra-height areas, and lintels; explicit *"Repeat columns to levels…"* action; framing-plan column target selector; `Storey height (mm)` in Levels; *"Add typical structural items"* in BOQ); structural overlays, two-way drawing/table/takeoff links, and structural drawing edits (`TagStructure`, `RemoveStructure`, `AddFooting`, `AddColumn`, `AddBeam`) in `geometry/edits.py`, UI, and `/markup.pdf`; Playwright browser test `test_structural_journey`.

#### Phase 8: Reinforcement and BBS (6–10 weeks)

- Bar shapes (shape codes), cutting-length conventions, hooks, bend deductions, laps, chairs, distribution bars.
- Output in the reference BBS layout: dimensions a–f, cutting length, length distributed by diameter, totals × unit weight → kg and MT.
- Validation by steel ratio bands per member type.
- **Requires** confirmed conventions (Q11).
- **Delivered as milestone M6**, in steps:
  - **M6a-1 (built):** rule-set section `bbs` (bend deductions none or IS 2502, the steel and its bend radius k, IS 2502 Table II hook allowances, stirrup hooks per IS 13920, laps, stock length, rounding of kilograms or of cutting lengths per IS 2502 cl. 5.1.1 / IS 1200 Pt 8 cl. 3.5.1, IS 1786 nominal masses, count rounding, indicative steel ratios), `Unit.MT`, bar shapes and `bar_groups`, and the schedule engine `takeoff/bbs.py` (Decimal; unweighed diameters MISSING_INFO).
  - **M6a-2 (built):** `bbs.cover_mm` (IS 456:2000 cl. 26.4.2 & Table 16, confirm), circular `ring` shape, parametric `from_member` generators (footings, rectangular/circular columns, beams, slabs), post-takeoff checks (`BAR_EXCEEDS_STOCK_LENGTH`, `MAT_NO_CHAIRS`, indicative `STEEL_RATIO_OUT_OF_BAND` reusing member concrete calculators), and parametric reinforcement in `examples/sample_frame.yaml`.
  - **M6b-1 (built):** the workbook's `BBS` sheet (rows per bar group with a..f, hooks, bend deductions, laps, cutting and total lengths as formulas; a column per diameter by `IF`; metres, `ROUND(m x kg/m, 3)` kg and MT per level and in all), the `reinforcement` calculator (`MT`/`Kg`, `diameters` selector) with L linked to the sheet's per-level totals, billing checks (`BAR_DIAMETER_NOT_BILLED`, `BAR_DIAMETER_BILLED_TWICE`), `MT` read as the metric tonne in BOQ import, Trace rows for bars, and `IF`/`ROUNDUP`/`MROUND` in the test recalculation. Preset 0.6.0: `bbs.item_round_at: item_total` (steel lines unrounded, only steel item totals rounded; finishes keep `rounding.round_at: line`).
  - **M6b-2 (built):** the steel abstract: `takeoff/steel.py` reconciles each diameter's kilograms on the schedule (and its levels) with what the steel items' lines bill (`TakeoffResult.steel`); `STEEL_NOT_RECONCILED` warns when a weighed diameter is not billed once as its levels weigh it; the workbook's `Steel Abstract` sheet links the BBS sheet's metres, kg and MT and sums the billed kg by `SUMIFS` over the Measurement sheet's hidden diameter and unit columns, with each steel item's MT; `SUMIFS` in the test recalculation. A private BBS benchmark (git-ignored, `benchmarks/private/`) converts a reference schedule's bar rows to bar groups and compares rows, diameter totals and steel items: the packaged conventions reproduce every self-consistent row and diameter total exactly; the differences are errors of the reference, reported there and not copied into the presets.
  - **M6c (built):** reinforcement read from schedules on drawings; a Reinforcement tab in the app:
    - **M6c-1 (built):** `drawing/rebar.py` reads bar notation in schedule cells (by number and at a spacing; Ø, φ, ⌀, `%%c`, `#`, `DIA`, `T`/`Y`/`R`, `TOR`; legs; metres and inches; directions, layers, ties, rings, extra and cranked bars from the cell or its header), each as a `BarCallout` on the footing, column, beam and slab schedule rows (split and two-tier bar headers; with the marks across, the MAIN BARS / TIES rows of each floor range). `#n` is n mm on a metric drawing with a note, not read on an imperial one; zoned spacings, references to details and words not understood are findings, never guesses; a `-`/`NIL` cell is none. `drawing/draft_bars.py` drafts `bar_groups` for the members of the levels applied (types for footings and columns; the new optional `mark` on `FrameBeam` and `Slab`), one per callout and direction/layer, with `from_member`, everything unknown left None (`along`, the laps and `bearing_mm` of column, beam and slab longitudinal bars; footing bars and ties 0), a `review_note` on each (`NEEDS_REVIEW`), `SCHEDULE_TABLE` provenance and the cell as evidence. Applied again (`apply_structure(..., bars=True)`, a `DraftConflict` without `replace`): matched by member, mark and order, the schedule's values replace the old with a note, a person's values and cleared notes are kept, groups no longer given are removed, `USER_INPUT` groups are untouched. `bbs.py`: `laps: None` and `bearing_mm: None` on bars along the member are `MISSING_INFO`; `review_note` makes a line `NEEDS_REVIEW`. CLI `--no-bars`; API `ApplyDrawing.bars`; bar-group evidence kept; a Mark column on frame beams and slabs.
    - **M6c-2 (built):** `POST /api/projects/{pid}/bbs` gives the engine's bar bending schedule (`bbs`: lines, totals, level totals), steel abstract (`steel`) and the bar issues (`BAR_`, `MAT_`, `STEEL_`, `BBS_`) of the saved model; while the model is incomplete it answers 200 with nothing computed and the `problems` (the tab asks after every save; the takeoff keeps its 422). The takeoff summary carries `bbs` and `steel`. The **Reinforcement** tab: members (footings, columns, frame beams, slabs, staircases) with their size and bar groups, filters by member, level and diameter, **Add bars** (visible starting values: straight, `from_member` with along by member kind, bearing 0, laps 0); a groups table (◎ evidence, mark, diameter and laps edited in place, shape thumbnail, count, the server's status, cutting length, bars and total, review note with **Clear**, **Other direction** (enabled for bars along L or B: a `USER_INPUT` copy along the other side, `along L`/`along B` swapped in the mark, a typed span not copied), **Duplicate**, **Lines**); an editor with a picker of the 10 shapes (SVG thumbnails) and a large sketch lettered a..f, typed segments or `from_member` (along by member kind, cover, leg, bearing, chair foot/top), per member or spacing (span, end), members, laps, lap length, hook allowance, custom bends and hooks, and the engine's breakdown (segments, hooks, deduction, laps, cutting length, bars, total, notes, rules); totals by diameter and level, the steel abstract and the bar issues. Nothing is computed in the browser: computed values are refreshed from the server after each save (`state.afterSave`, latest request wins). Links: Structure rows' **Bars (n)** (appended last, so earlier columns keep their places), Drawings (a structural schedule's **Bars** column linking each callout to the groups drafted from it; the bar groups of selected members), Takeoff (**Bars** on steel lines filters by level and diameter; a **Bar bending schedule** panel), and back (◎, member links, **Lines**). `BAR_SHAPES` in `app.js` is tested against the model's. Tests: the endpoint with hand-calculated values, and `test_reinforcement_journey` (Playwright).

#### Phase 9: Project lifecycle (5–7 weeks)

Multiple blocks; revision diff and patch re-application; deviation / comparative statement (original vs revised vs executed, with progress entered by the user); materials consumption (coefficient tables); extra items; department template profiles; external plaster and painting from elevations.

- **Delivered as milestone M7**, in steps, in this order:
  - M7a-1 and M7a-2: estimates of several blocks (engine, CLI and workbook; then the app);
  - M7b-1 and M7b-2: the agreement BOQ with rates, amounts, charges and extra items;
  - M7c-1 and M7c-2: baselines, the takeoff diff and drawing revisions:
    - **M7c-1 (built):** `model/changes.py` (`Baseline`, frozen and strict: every line with
      its stable key, dimensions, quantity, status and Ref, every item total, the rule sets and
      engine version; `TakeoffChanges`); `takeoff/changes.py`: `line_keys` (a key from what a
      line measures: block, item, level, the model entities it comes from, group, form, bar
      diameter, manual and derived source, or its location and description when it has no
      entity; never `nos`, L, B, H or the quantity; lines alike numbered `#n` in order, so
      pairing is one to one), `freeze` (a `TakeoffResult` or an `EstimateResult`) and `compare`
      (pairs by key, then by text, preferring the same values, text, sources and order; lines
      added, removed, changed (what changed, in words) or changed in status only; item totals
      then and now with Decimal differences; a VERIFIED line changed or removed since is
      `verification_lapsed`, with `VERIFICATION_LAPSED_SINCE_BASELINE` per item; issues for a
      block added or removed, another rule set or engine, an item in another unit (no
      difference)). `app/review.py:fingerprint` is unchanged. The workbook's `Changes` sheet
      (before the Review; a project's or an estimate's): items and lines that changed, the
      quantity now linked to the Measurement sheet, `=now-baseline` and `=SUM` of the
      differences with cached values, lapsed verifications marked, Refs linked to their rows.
      CLI `baseline` (never overwrites) and `--baseline` on `takeoff` and `estimate`. App:
      `data/projects/<pid>/baselines/<id>.json` and `data/estimates/<eid>/baselines/`, written
      once (`open("xb")`) with no route to change or delete them; `GET/POST .../baselines`,
      `GET .../baselines/{bid}/changes`, `export.xlsx?baseline=`; the **Changes** tab of a
      project and of an estimate (freeze, compare, **Check again** opening the line in the
      takeoff, export).
    - **M7c-2 (built):** `drawing/draft.py:match_by_place` (shared with `drawing/draft_structure.py`:
      deterministic reading overlap/proximity tolerance `PLACE_OVERLAP_MIN` and
      `PLACE_MIN_EXTENT_PT`, strictly in `drawing/`, not `RuleSet`) carries manual settings and
      member/bar-group references across slightly moved or resized entities on re-apply (refusing
      far or ambiguous matches; wall and external-face ids, numbered in reading order, pair by id
      only where their places agree or still touch, and only entries not read again have their
      references renamed). `Store.revise_drawing` archives superseded PDF/DXF/extraction
      files under `drawings/revisions/<did>/rN.*` non-destructively (preserving sibling shared
      files); `POST /api/projects/{pid}/drawings/{did}/revision` validates and reads atomically
      before replacing, carries `level`, `kind`, `profile`, `scale`, `region` (when inside the
      revised page), `boundaries` and `edits`, and reports `lost_edits` (`found < of`);
      `GET .../revisions/{rev}[/file]`. UI **Revision** panel in Drawings review and post-apply
      baseline diff summary jumping directly to **Changes**. Also suppresses `LineChange.difference`
      when item units differ between baseline and current takeoff.
    - **M7d (built):** `model/estimate.py` (`OriginalItem`, `ProgressBill`, `Adjustment`,
      `Estimate.has_deviation`) and `model/results.py` (`ColumnAmounts`, `DeviationLine`,
      `DeviationSection`, `AdjustmentResult`, `EstimateDeviation`); `takeoff/deviation.py`:
      `deviate_estimate` (saving and excess both against agreement qty; cumulative work done
      from the latest RA bill, keeping negative `to_be_done` on over-execution; checks
      `WORK_DONE_EXCEEDS_REVISED`, `PROGRESS_UNKNOWN_ITEM`, `PROGRESS_CUMULATIVE_DECREASED`,
      `ORIGINAL_UNKNOWN_ITEM`, `ORIGINAL_MISSING`; Section A & B charge chains reused from
      `amounts.py`, Section C adjustments and `%` deviations; wired into `combine_blocks`);
      `excel/deviation.py` writes **Comparative Statement** (`=MAX(Agr-Rev,0)`,
      `=MAX(Rev-Agr,0)`, charge chains, comparative summary) and **Revised Abstract** (when
      `result.deviation` is present, leaving existing workbooks unchanged; linked to `Summary`
      and recalculated by `tests/workbook_check.py` with `MAX` support); `cli.py:_print_deviation`;
      `boq.py` (`mode="original"`), `POST /api/estimates/{eid}/original/import` and **Progress** /
      **Deviation** tabs in the app (all Decimal numbers from the server; zero JS math). Tests in
      `test_deviation.py`, `test_boq.py`, `test_app_estimate.py`, and
      `test_progress_and_deviation_journey` in `test_e2e.py`.
    - **Running account bills and deviation limits (built after the first meeting with a billing
      engineer):** `model/estimate.py` (`Recovery`, `BillRecovery`, `BillAsPassed`,
      `DeviationLimit`, and the payment fields of `ProgressBill`); `takeoff/running_bill.py`
      (`running_bill`: CPWA Form 26, parts I and III; nothing about what was paid before is
      assumed) into `EstimateResult.running_bill`; `takeoff/deviation.py:_beyond_limits` (CPWD
      GCC clause 12.2) into `EstimateDeviation.beyond_limits`; `excel/running_bill.py` (**RA
      Bill** sheet, live formulas) and a block on the **Comparative Statement**; `words.py`
      (rupees in words); the **RA bill** tab and the limits on the **Deviation** tab; units of
      services items (`Set`, `Point`, `Lot`, `Litre`, `kWp`, `1000 Nos` and others). Tests in
      `test_running_bill.py` and `test_a_running_account_bill_is_made_and_exported`.
    - **M7e (built):** `model/estimate.py` (`MaterialSpec`, `ConsumptionRule`,
      `Estimate.has_consumption`) and `model/results.py` (`ConsumptionMaterialValue`,
      `ConsumptionItemLine`, `MaterialTotal`, `BlockConsumption`, `EstimateConsumption`);
      `takeoff/consumption.py`: `consume_estimate` (Decimal only; explicit cited coefficients
      with zero unverified defaults; uncited sources / `review_note` flag `NEEDS_REVIEW`;
      `CONSUMPTION_UNIT_MISMATCH`, `CONSUMPTION_ITEM_UNITS_DIFFER`, `CONSUMPTION_UNKNOWN_ITEM`,
      `CONSUMPTION_ITEM_NOT_MEASURED`; combined across all blocks plus per-block breakdown and
      reporting-unit divisor conversion); `excel/consumption.py`: **Materials Consumption**
      sheet (`=ROUND(qty*coeff, dec)`, `=SUM(...)`, reporting-unit conversion rows, linked to
      measurement sheets and `Summary`); `cli.py:_print_consumption`; `Materials` UI tab in
      `app.js` (seed BOQ items, zero JS math). Tests in `test_consumption.py`,
      `test_app_estimate.py`, and `test_materials_consumption_journey` in `test_e2e.py`.
  - M7f: template profiles:
    - **M7f (built):** `excel/profile.py` (`TemplateProfile`, `ProfileLabels`, `ProfileSheets`,
      `list_profiles`, `load_profile`, `resolve_profile`) + YAML presets under
      `excel/presets/` (`buildmetric_pwd_default` default & `CONFIRMED`, preserving single-project
      and estimate workbooks cell-for-cell; `pwd_signoff_lakh` `DRAFT_UNCONFIRMED` with Indian
      lakh/crore grouping, `INR` currency, `Sr. No. / Item No. / Particulars`, level code
      headings, header lines, and `Prepared by / Checked by / Engineer-in-Charge` sign-off
      footers); `names.py` (`SheetNames.from_sheets`), `styles.py` (`apply_print_setup`,
      `write_signoff_footer`, custom fill/font/lakh number format), threaded cleanly through
      `writer.py`, `changes.py`, `deviation.py`, and `consumption.py` (all cross-sheet formulas
      via `sheet_ref(...)`); CLI `buildmetric profiles` and `--profile` on `takeoff`/`estimate`;
      API `GET /api/profiles` and `?profile=` on `/export.xlsx` (restricted to packaged presets);
      UI template picker beside Export buttons; `tests/test_profiles.py` (including full
      `excel_eval` recalculation across custom-renamed sheets), `tests/test_app_estimate.py`,
      and `test_template_profile_picker_export_journey` in `test_e2e.py`.
  - M7g-1 and M7g-2: elevations:
    - **M7g-1 (built):** manual horizontal wall **steps**, triangular **gables** (`0.5 x base x height`
      or `gable_only`), and **`external_paint`** (`ExternalStep`, `ExternalGable`,
      `ExternalFace.paint_finish` / `steps` / `gables` / `gable_only`; `ExternalPaintRules` with
      `surface_factor > 0`, required; the block is optional for pre-`0.8.0` rule sets, and
      `RuleSet.same_rules` leaves out a rule block either rule set lacks, so blocks on 0.6.0,
      0.7.0 and 0.8.0 still add up; preset `india_pwd_default@0.8.0`
      sets `surface_factor: 1.0` and mirrors `external_plaster` bands with `DRAFT_UNCONFIRMED`
      citations; `takeoff/external.py`, `checks.py` `FACE_STEPS_LENGTH_MISMATCH`, `draft.py`
      carry-over & `step.openings` remapping; Walls UI paint finish + steps/gables editor;
      tests in `test_external.py`, `test_rules.py`, and `test_external_gables_steps_and_paint_journey`
      in `test_e2e.py`).
    - **M7g-2 (built):** elevation drawing reader proposals: `drawing/pdf.py` (`SlopingLine` with
      directed endpoints), `geometry/models.py` (`ElevationDatum`, `ProposedStep`, `ProposedGable`,
      `ElevationGeometry`), and `geometry/elevation.py:read_elevation` (reads datum annotations
      with scaled cross-check, horizontal facade steps/uniform bays, and paired pitched or
      `NEEDS_REVIEW` mono-pitch gables); `DrawingKind` adds `"elevation"` (`drawing/extract.py`
      `_suggest_kind` + `_elevation_issues`, CLI `extract --elevation`); API
      `POST /api/projects/{pid}/drawings/{did}/elevation/apply` (`ApplyElevationProposal`) and
      SVG overlays + **Elevation proposals (review before applying)** UI panel in `app.js`
      (proposals only: reading never mutates `external_faces` until explicitly applied; strict
      request bodies; a face created there is `USER_INPUT`, kept when the plan is read again; an
      existing face keeps its plan evidence); tests in
      `tests/test_elevation.py` and `test_elevation_proposals_review_journey` in `tests/test_e2e.py`.
- **Decisions** (2026-12-09):
  - an estimate groups blocks, and each block is an ordinary building model (in the app, one project);
  - every block is measured by the same rules (`RuleSet.same_rules`), and an unconfirmed rule set in any block is shown on the estimate's sheets;
  - an item's estimate quantity is the sum of the blocks' rounded item totals;
  - contract data (rates, progress, charges, original TS) belongs to the estimate only, so a single building is a one-block estimate;
  - block sheets are named `<prefix> Measurement` etc.
- **Guidance for later steps:**
  - item amounts `ROUND(qty × rate, 2)` and the grand total to the rupee;
  - separate ordered charge chains for agreement and extra items;
  - `Unit.QUINTAL`;
  - an Extra Items sheet with rate and rate source;
  - saving and excess both against the agreement quantity;
  - work done cumulative per item;
  - original TS typed or imported;
  - the overlap tolerance for moved entities is a reading tolerance in `drawing/`;
  - consumption coefficients, painting deductions and department formats stay open until their step (no unverified defaults).
  - **M7a-1 (built):** estimates of several blocks, from the command line.
    - **Model:** `Estimate` (`model/estimate.py`: `info`; `blocks` with an id, a name and a `model` file or an app `project`). Block ids are checked as sheet-name prefixes (no `[ ] : * ? / \`, no leading quote, at most 31 characters) and must be unique ignoring case.
    - **Engine:** `run_estimate` (`takeoff/estimate.py`) runs each block's takeoff and adds up each BOQ code's rounded block totals in Decimal (`EstimateResult`: blocks, items with block totals and total, issues). Blocks whose rule sets differ give `BLOCK_RULESETS_DIFFER` (ERROR; every total NEEDS_REVIEW). An item in two units gives `BLOCK_ITEM_UNIT_DIFFERS` (ERROR; no total). Another description gives `BLOCK_ITEM_DESCRIPTION_DIFFERS` (WARNING).
    - **Workbook:** `write_estimate_workbook` writes:
      - a Summary (rule set and rounding of each block, a table of the blocks, the levels of each block);
      - an Abstract of all blocks (each block's figure links to its item-total cell; the total is `ROUND(SUM(...))`; an item in two units shows UNITS DIFFER);
      - each block's sheets (`<prefix> Measurement`, `Abstract`, `BBS`, `Steel Abstract`, `Schedules`);
      - a Review and a Trace with a Block column.
    - **Sheet names:** `excel/names.py` cuts prefixes to 16 characters (31 − " Steel Abstract") and tells clashes apart by "~n", ignoring case and in block order. `sheet_ref` quotes names in formulas and doubles quotes.
    - **Unchanged single-project workbook:** the writer's sheet functions take the resolved names, so a single project keeps bare `Measurement!` references; its workbook is unchanged cell by cell.
    - **CLI:** `buildmetric estimate` and `check` of an estimate file. Block models are read relative to the estimate, and a block's rule-set file relative to its model; `--rules` sets one rule set for all blocks.
    - **Example:** `examples/sample_estimate.yaml` (three synthetic blocks, with the new `sample_annexe.yaml`).
    - **Tests:**
      - hand-calculated sums, units, rules and descriptions;
      - sheet names and quoting;
      - every formula of the three-block workbook recalculated, with quoted sheet names parsed by `tests/workbook_check.py`;
      - a LibreOffice headless recalculation of the three-block workbook, which runs when `soffice` is installed.
    - **Private check** (git-ignored): the GF model as an estimate's only block gives the single-project takeoff and sheets exactly.
  - **M7a-2 (built):** estimates in the local web app.
    - **Store:** `data/estimates/<eid>/` holds `estimate.yaml`, `meta.json`, `audit.jsonl` and `exports/`. Ids are checked like project ids, and writes are atomic. An estimate is stored only when it validates (`Estimate`) and every block names an existing app project. A `model` path is never followed by the app.
    - **Routes:**
      - `GET /api/estimates` and `POST /api/estimates` (201, or 422 with `problems`, nothing stored);
      - `GET /api/estimates/{eid}`: the estimate, each block's state (project found, model problems, rule set, without measuring), the sheet prefixes;
      - `PUT /api/estimates/{eid}`: strict, audited;
      - `POST .../takeoff`, `GET .../export.xlsx` and `GET .../audit`.
    - **Review carried through:** each block is measured from its project (`_run`), and its stored human review is applied by `app/review.py:apply_block_reviews`. Lapsed counts go on `BlockResult.verifications_lapsed`. Then `takeoff/estimate.py:combine_blocks` adds the blocks up, so the estimate's statuses are the reviewed ones. `run_estimate` is `run_takeoff` per block, then `combine_blocks`.
    - **Blocks that cannot be measured:** a model that is not complete, a project folder removed by hand, or a rule set that is not a packaged preset gives a 422. Its `detail.blocks[<id>]` holds the project, a message and the problems, and `detail.problems` repeats them prefixed with the block id.
    - **Workbook:** the export passes each block's drawing locations to the shared Trace sheet (`where`). The Summary lists, per block, the verified lines and the verifications that lapsed ("(no review)" on the command line).
    - **Frontend:**
      - the **Blocks** tab: information, blocks with their state, add, rename, reorder and remove, saved as edited and only when valid, with the problems shown otherwise, and an activity log;
      - the **Abstract** tab: block totals, total and status per item, a block's figure opening its project's takeoff with the item open; then the blocks with their rule set and verified, review and missing counts and lapsed verifications; then the issues, and the export;
      - on the home page, **New estimate** and **Estimates**.
      - Every figure and count comes from the API.
    - **Kept as they were:** the single-project routes and tabs.
    - **Fixed on the way:** the hidden project tab bar was shown (`.tabs` overrode `[hidden]`).
    - **No project delete:** the app cannot delete a project, so the guard is on references. A missing project is reported by its block on reading, measuring and saving.
    - **Tests:**
      - `tests/test_app_estimate.py` (API: hand-calculated sums, reviews and lapses into the totals and the workbook, Trace locations, incomplete and missing blocks, strict saving and audit, unsafe ids, a file broken by hand, differing rules and units);
      - `test_estimate_journey` in `tests/test_e2e.py`;
      - a guardrail test that `takeoff/` and `excel/` never import the app.
  - **M7b-1 (built):** a priced estimate: the agreement BOQ with quantities and rates, extra items, ordered charges, and the amounts worked out by the engine.
    - **Model** (`model/estimate.py`, strict):
      - `Estimate.agreement`: rows in the agreement's order, each a heading (`heading` alone) or an item (`code`, `description`, `unit`, `qty`, `rate`, `remark`); a quantity or rate left out is missing, never 0;
      - `Estimate.extra_items`: `code`, `description`, `unit`, `rate`, `rate_source`, `approval`, `reference`, `remark`;
      - `Estimate.charges`: ordered lists `agreement` and `extra` of `Charge` (`name`, `percent` from -100 to 100, `base: total | running`, `citation`, all required). The key is `base`, not `on`: PyYAML reads an unquoted `on:` as True;
      - codes unique in each list and never in both; charges only for a list that has items.
    - **Rules:** `RuleSet.amounts: AmountRules | None` (`item_decimals`, `charge_decimals`, `total_decimals`, every field required). Preset `india_pwd_default` 0.7.0 states 2, 2 and 0, each cited (common practice, to be confirmed against the contract). No charge percentage is a rule. Rule sets before 0.7.0 have none and still validate; `same_rules(other, amounts=False)` leaves the amount rules and their citations aside, so blocks measured by 0.6.0 and 0.7.0 add up without `BLOCK_RULESETS_DIFFER`.
    - **Engine** (`takeoff/amounts.py`, Decimal, called by `combine_blocks` when the estimate has agreement or extra items; `EstimateResult.amounts`):
      - an amount is `round_half_up(qty x rate, item_decimals)`, for the agreement quantity and for the measured quantity (the blocks' total);
      - a section's total adds up the amounts known (MISSING_INFO while one is missing, as Excel's SUM leaves a "-" out); the charges follow in order, `round_half_up(base x percent / 100, charge_decimals)`, `running` taking the total and the charges before; then the total with the charges;
      - the value of the agreement is its section's agreement total with charges, rounded to `total_decimals`; the measured work priced is both sections' measured totals with charges, rounded likewise;
      - without amount rules in every block (`AMOUNT_RULES_MISSING`, ERROR, naming the blocks), or with blocks that differ (`BLOCK_AMOUNT_RULES_DIFFER`, ERROR), no amount is worked out: every amount None and MISSING_INFO, the quantities and rates still listed;
      - issues: `RATE_MISSING`, `AGREEMENT_QTY_MISSING`, `AGREEMENT_UNIT_DIFFERS` and `EXTRA_ITEM_UNIT_DIFFERS` (ERROR: a quantity in another unit is never priced nor converted), `ITEM_NOT_IN_AGREEMENT` (ERROR: measured, but neither an agreement item nor an extra item; listed as unpriced), `AGREEMENT_ITEM_NOT_MEASURED`, `EXTRA_ITEM_NOT_MEASURED`, `EXTRA_RATE_SOURCE_MISSING` (NEEDS_REVIEW), `AGREEMENT_DESCRIPTION_DIFFERS` and `EXTRA_ITEM_DESCRIPTION_DIFFERS` (WARNING).
    - **Workbook** (only for a priced estimate; an unpriced one is as before):
      - the Abstract becomes an "Abstract of Cost": A, each agreement item under its headings with agreement qty, rate, `=ROUND(E*F,2)`, the block links, the measured qty `=ROUND(SUM(...),3)` and `=ROUND(qty*F,2)`; the total `=SUM`, each charge `=ROUND(base*pct/100,2)` (the percentage in the Rate column, the base the total cell or `SUM(total:previous charge)`, the citation in the Remark), the total with charges; B, the extra items with their charges, linked from the Extra Items sheet; items measured with no rate; the grand totals `=ROUND(...,0)`. A missing figure is "-" (no formula);
      - the `Extra Items` sheet after the Abstract (SL, code, reference, description, unit, block links, quantity, rate, amount, rate source, approval, status, remark; total, charges, total with charges). An extra item's measurement lines stay on the blocks' measurement sheets, where the takeoff puts every BOQ item; the sheet links to their totals (a deviation from moving the lines themselves, which would split one block's takeoff across sheets);
      - the Summary gives the amount rules and counts and links the grand totals; the Review gets "4. Amount rules used" with the citations; "Extra Items" is a reserved sheet name.
    - **Steel and quintals:** `Unit.QUINTAL` ("Quintal"); BOQ import reads qtl, qtls, quintal(s), qntl(s). Steel items stay MT or Kg (`STEEL_UNITS`): a reinforcement item in quintals fails validation, and `by_steel_unit` (used by `reinforcement.py`, `steel.py` and the BBS and Steel Abstract cells) raises on any other unit instead of falling into tonnes. The app's unit list matches `Unit`.
    - **CLI:** `buildmetric estimate` prints the amounts the engine gives. **App:** the estimate's contract data is stored and saved back as loaded, its changes audited ("agreement changed", "extra items changed", "charges changed"); `POST .../takeoff` carries `amounts`; the export is the priced workbook. Entering the agreement in the app and reading rates from a BOQ workbook are M7b-2.
    - **Example:** `examples/sample_estimate_priced.yaml` (the three synthetic blocks, 29 agreement items under 8 headings, 2 extra items, synthetic charges).
    - **Tests:** `tests/test_amounts.py` (hand-calculated amounts, charges in order, half-up ties, rebates, every missing and mismatched case, rule sets without or with differing amount rules, strict contract data, quintals, every workbook formula recalculated, the priced example and the CLI); the version pins moved to 0.7.0; quintal spellings in `tests/test_boq.py`; the app round trip in `tests/test_app_estimate.py`.
  - **M7b-2 (built):** the agreement, extra items and charges edited in the app, and a BOQ file's quantities, rates and amounts read into the agreement.
    - **BOQ import** (`boq.py`): `read_boq` also finds a quantity, a rate and an amount column (`Qty`, `Qnty`, `Quantity`, `Rate`, `Amount`, `Amt`), preferring one named for the agreement (`Agreement`, `Tender`, `BOQ`, `Estimated`, `Sanctioned`, `Quoted`) and never taking one of executed, revised, excess, saving, deviation, previous, cumulative or balance quantities, or a rate in words; a code or serial column is never a figure column. `BoqRow` gains `qty`, `rate`, `amount` (Decimal, read as written: a spreadsheet float through `format(value, ".15g")`, so 0.1 + 0.2 reads 0.3; text with `Rs.`, `INR`, `₹`, `/-`, commas and spaces is a number when what is left is one) and `qty_text`, `rate_text`, `amount_text` (a cell that is not a number, kept as text and never guessed; "-" and "nil" are blank), and `heading` (the last heading line above it). `BoqImport.figures` and the notes name the columns read and those left unread. A project's import is unchanged: it takes numbers, descriptions and units only. `find_header` (the benchmark's) still returns the old roles.
    - **Model and engine:** `AgreementItem.review_note` (an item only). `takeoff/amounts.py`: an agreement item with a note gets `AGREEMENT_REVIEW_NOTE` (WARNING) and both its statuses NEEDS_REVIEW; its amounts are still the engine's. `imported_amount(qty, rate, rules)` is the amount a BOQ file's amount is checked against, `ROUND(qty x rate, item_decimals)`; `amount_rules_of` (block id and rule set pairs) gives the blocks' amount rules to the app. The workbook writes the note in the item's Remark ("To check: ...").
    - **API:**
      - `POST /api/estimates/{eid}/boq/import` (form: `file`, `sheets`, `rows`, `headings`, `apply`): a preview of every row (`key` = `sheet!row`; `state`: new, no_code, unit_unknown, in_agreement, extra_item, clash; `addable`, `why`; `computed_amount`, `amount_differs`, `review_note`; `item_decimals`). With `apply`, the rows named (every new addable row when none are named) are added in the file's order, a heading row whenever the heading changes (unless `headings` is false), each item with code, description, unit, qty, rate and its note; then the estimate is validated, stored, audited ("agreement imported from a BOQ file") and returned. A row named that is not in the file or cannot be added is a 422 listing them, and nothing is stored.
      - `update` (off by default): a row whose code the agreement has, in the same unit, is state `update` (with `current_qty`, `current_rate`); applied, it sets that item's `qty` and `rate` where the file gives them (a figure it does not give is kept and noted) and replaces its `review_note`, keeping description, heading and order. Another unit is `unit_differs`, a code the file gives twice `clash`, both not addable. A negative quantity or rate is `negative`, not addable, in the preview.
      - The note: the file's amount against `ROUND(qty x rate, d) = ...` when they differ; figures that are not numbers; an amount that cannot be checked for want of a quantity or rate. Without amount rules in the blocks (`amount_rules_of`), nothing is checked and a note says why.
      - `POST /api/estimates/{eid}/agreement/seed`: each BOQ item of the blocks' projects that neither list has, with code, description and unit (no qty, no rate); an item without description or known unit, or in units that differ between blocks, is skipped and named; audited.
    - **App** (`app.js`, `app.css`): estimate tabs **Blocks**, **Agreement**, **Extra items**, **Charges**, **Abstract**.
      - Agreement: headings and items with ↑/↓/Remove, an add-item and an add-heading form, missing quantity or rate marked, the note with **Clear**, **Copy the blocks' BOQ items**, and the BOQ import with its preview (sheets to read, the file's figures and the server's ROUND(qty × rate), rows that cannot be added disabled) and **Add ticked items**. Extra items: rate and rate source marked when missing. Charges: the two ordered lists, base and citation.
      - Figures are text in the draft and in JSON (the API sends Decimals as strings); empty is a removed key. The JS never does arithmetic on them: the **Abstract of cost** panel shows the takeoff's `amounts` (thousands separators added to the text) with `data-value` attributes holding the server's strings.
      - An import or a copy first saves the draft (refused while the estimate has problems), then takes the estimate the server returns.
    - **Tests:** `tests/test_boq.py` (figures read as written, text never guessed, the columns read and left unread, headings, binary noise, a quantity column never the item number, executed figures unread, lists without figures as before); `tests/test_amounts.py` (a review note: NEEDS_REVIEW until cleared, amounts unchanged; `imported_amount` half up; the note in the workbook); `tests/test_app_estimate.py` (preview states and the cross-check, apply with headings and notes, exact decimal strings through PUT, YAML and takeoff, refused rows, no check without amount rules, the copy from the blocks); `test_priced_estimate_journey` in `tests/test_e2e.py`.

#### Phase 10: Production readiness and broader inputs (6–10+ weeks)

Hosting (VPS), authentication, backups, PostgreSQL, installers, licence decisions (PyMuPDF, ODA), DWG robustness, assisted raster measuring, OCR, monitoring.

The aim is a demo that costs nothing to run: on the author's computer (H1), or hosted on free tiers (Docker, Neon Postgres, Cloudflare R2, Cloudflare Tunnel) behind a login (H3). It is not yet aimed at selling; licensing is revisited before that. Order: M10a, M10c, M10e, M10d, M10f, M10g, M10h, M10i. M10b (replacing PyMuPDF with permissively licensed libraries) is skipped: the PDF code works and stays.

- **M10a (built): licences and notices.**
  - `LICENSE`: BuildMetric's own code, "Copyright (c) 2026 ayushprakash1010-jpg. All rights reserved." (the holder is the author's GitHub user name until a legal name replaces it there and in `licences.OWN_NOTICE`).
  - `LICENSING.md`: what the licences ask in three cases. **A**, on the author's computer or shown in person: nothing more. **B**, others use it over a network: PyMuPDF's GNU AGPL v3 (read as cautiously as Artifex reads it) asks for BuildMetric's complete source under the AGPL, or an Artifex commercial licence, or replacing PyMuPDF (M10b). **C**, a copy given away: the same. Also: client drawings stay local, and hosted demos use synthetic or public drawings unless a client agrees in writing.
  - `src/buildmetric/licences/`: the reviewed licence of every package in `uv.lock`'s runtime closure (`RUNTIME`, every platform's packages) and development group (`DEV`), each with what its metadata declares and the libraries built into it (`Part`); a licence outside `PERMISSIVE` needs a recorded reason (PyMuPDF AGPL-3.0; Shapely's GEOS LGPL-2.1 and the Windows MSVC runtime; NumPy's GCC runtime with its exception; fontTools' test fonts under OFL-1.1). `AGPL-3.0.txt` is the FSF's text (checksum pinned), since PyMuPDF's wheel carries a one-line COPYING. `python -m buildmetric.licences --write | --check`.
  - `THIRD_PARTY_LICENSES.md` (generated): the tables, then the licence texts of the installed packages, naming the platform they were copied from (the tables are the same on every platform; a build for another platform regenerates the texts).
  - `pyproject.toml`: `license = "LicenseRef-BuildMetric-All-Rights-Reserved"`, `license-files`, the classifier `Private :: Do Not Upload`, `hatchling>=1.27` (PEP 639; checked: the sdist and wheel build without warnings on Python 3.12 and 3.14, Metadata-Version 2.5 with `License-Expression` and three `License-File` entries).
  - App: `GET /api/about` (version, notice, the installed runtime packages and their licences) and `GET /api/about/licences/{name}` (a runtime package's licence texts as plain text, `nosniff`; any other name 404); the **About** link in the top bar (`#/about`).
  - Tests: `tests/test_licences.py` (the table against `uv.lock`, the installed versions and the declared licences; the generated file up to date; exactly the reviewed non-permissive licences; a reason required; the lock closure over platforms; the AGPL checksum; the notice everywhere; `pyproject.toml`; the routes), `test_about_page_lists_the_licences` in `tests/test_e2e.py`.
- **M10c (built): the storage seam.** Everything the app stores goes through object stores, so a database and a bucket (M10d) can replace the data folder without touching a route.
  - `app/objects.py`: `ObjectStore` (get; put, written whole; create, only if the key is new; append; delete; delete_prefix; move; files and folders one level down; `local_file`, a file on this computer for a `with` block). Keys are names joined by "/", each starting with a letter, digit or "_", so no key leaves the store. `LocalObjects(root)` is the data folder's files, written as before (atomic replace, `open("xb")` for create, hidden temporary files never listed); `MemoryObjects` is for tests, its `local_file` a temporary copy removed strictly afterwards (a reader that left it open fails on Windows).
  - `app/store.py`: `Store(data)` as before, or `Store(docs=..., blobs=...)`. `_BLOB_KEY` alone decides the store of a key: drawings, their readings, renders and revision archives, and exported workbooks go to `blobs`; meta, models, rule sets, history, audit, evidence, review, baselines and estimates to `docs`. The paths it used to hand out (`drawing_path`, `revision_path`, `export_dir`, `estimate_export_dir`) are gone: `drawing_bytes`, `drawing_file`, `revision_bytes`, `render` / `save_render` / `drop_render`, `save_export`, `save_estimate_export`. An audit line is now appended as bytes ending in LF (Windows text mode wrote CRLF; both read). The AI settings (`settings.json`, the key) stay a local file outside the store.
  - `app/api.py`: `create_app(data_dir, *, store=None)`; the revision file, page image, workbooks and marked-up PDF are `Response`s from bytes with the Content-Disposition Starlette sends for a file; workbooks are written to a temporary file, kept with `save_export`, then sent. PyMuPDF reads the bytes of the file it is given (`open_page` opens a stream), so it never holds a temporary copy open.
  - Checked: the same walk through the app (a drawing read, revised and rendered, a model saved, lines verified, evidence, a confirmed rule set, baselines, workbooks, a marked-up PDF, an estimate) leaves the same files and folders on the M10a code and on this one, with the same response headers.
  - Tests: `tests/test_objects.py` (one contract over both stores: writes, create only if new, append, listing one level, delete and move, `local_file`, unsafe keys, a failed local write keeping the old file, a temporary copy left open on Windows); `tests/test_store.py` (the documented layout from that walk, the same layout on memory stores with every file key in `blobs` and none in `docs`, a data folder written before read the same, Windows line ends in its audit included, unsafe ids, a store needs both); a guardrail that `api.py` has no path into the data folder and `store.py` no file access; `tests/conftest.py`: `BUILDMETRIC_TEST_STORE=memory` runs every app the tests create, the browser test's server included, on two separate memory stores.
- **M10e (built): sign-in, sessions and roles.** Off by default: `buildmetric serve` on this computer needs no sign-in, as always, and then answers this computer only. With `--auth` (or `BUILDMETRIC_AUTH=required`) every `/api` route needs a signed-in user whose role allows it. Only the standard library is used.
  - `app/auth.py`. Passwords: scrypt (`hashlib`), N=2^15, r=8, p=3 (32 MiB; OWASP's equal of its N=2^17, p=1 minimum; about 1 s here, one hash at a time), a random 16-byte salt each, the setting stored with the hash (a password is hashed again at its next sign-in when the setting changes), constant-time comparison, a stand-in hash for an unknown login; 10 to 256 characters and not the login, no other rules (NIST SP 800-63B). Sessions: a random 256-bit token in the cookie `bm_session` (`HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` over HTTPS); the store keeps only its SHA-256, so it can be ended (sign-out, a new password, a disabled user) and a copy of the data signs nobody in. A session ends 12 hours after the last request and 7 days after signing in; signing in always starts a new one. Failed sign-ins: 5 for one login in 15 minutes lock it for 15 minutes, 20 from one address refuse the address (in memory, one server process); the answer never says whether the login or the password was wrong.
  - Kept in `docs` under `auth/` (never inside a project or an estimate): `users/<login>.json`, `sessions/<sha256>.json`, `access/projects/<pid>.json` and `access/estimates/<eid>.json` (who may open it), `audit.jsonl` (sign-ins, failures, changes to users and access).
  - `auth.Guard`, in front of the app in both modes: a Host the app was not started for is refused (DNS rebinding: this computer's names, `--allowed-host`); a request that changes something is refused when the browser says it comes from another site (`Origin`, else `Sec-Fetch-Site`, else `Referer`; a request naming none is not a browser's), which also closes the cross-site form upload the app took before; with sign-in off only this computer's addresses are answered; with it on, `/api` routes but the public ones need a session. Public: the page and its files, `/api/auth/session`, `login`, `logout`, `/api/about` and the licence texts. The API's own documentation moved to `/api/openapi.json`.
  - Roles (one a user): **owner** (everything, every project and estimate; users; settings and the AI key), **estimator** (creates projects and estimates, edits, asks the AI helper, freezes baselines; does not verify lines or confirm rule sets), **reviewer** (opens, verifies lines, confirms or withdraws the rule set; changes nothing else). Each route declares its action (`need(...)`); a test fails for a route that declares none. A user who is not an owner sees only the projects and estimates given (the creator is given what they create); one not given answers 404 exactly as one that does not exist; an estimate given opens only with every block's project too, else a 403 that names no block, project or count; a block of a project not given is reported as not found when an estimate is saved.
  - Who did what: audit lines carry `by` (the login) when signed in (set once a request, `store.ACTOR`; edits by two people are never merged into one line); a verification records `by` (not part of the fingerprint) and the takeoff shows it; `Baseline.created_by` (the Changes tab and sheet show it); a rule set keeps its typed "confirmed by" (the engineer who vouches may have no account), and the audit line records who confirmed it. With sign-in off, every record is as before.
  - Starting: sign-in required with no active owner, an address other computers reach without sign-in, or `0.0.0.0` without `--allowed-host`, and `serve` refuses to start. `uvicorn` trusts `X-Forwarded-*` from `BUILDMETRIC_TRUSTED_PROXIES` (127.0.0.1 by default), so a proxy in front supplies the scheme and the client's address. `buildmetric user add | list | passwd | role | disable | enable | grant | revoke` (passwords typed twice without echo, or `--password-stdin`, never an argument; the last active owner stays an owner).
  - App: a sign-in screen (About open before it), the user's name and role in the top bar, **Account** (own password), **Sign out**, **Users** for owners (add, role, disable, set a password, the projects and estimates each may open, estimates a user still cannot open, sign-ins and changes); what the role cannot use is not shown, from the server's `can` list.
  - Tests: `tests/test_auth.py` (the RFC 7914 vector, salts, the recommended setting, re-hashing, the stand-in hash; the cookie and its hash; idle and absolute expiry; sign-out, a new sign-in, a new password and a disabled user ending sessions; the throttle; one answer for every failure; Host, this computer only, another site's requests and sign-in; the public routes; settings for owners; every route declaring its action; a permission matrix written out by hand; lists, 404s and estimates for users who are not owners; who did what; users and access; the commands and `serve`); `test_sign_in_roles_and_users` in `tests/test_e2e.py`. The tests take Starlette's test client as this computer (`conftest.py`, as Django's test runner adds "testserver") and hash with a cheap setting.
- **M10d (built): PostgreSQL and a bucket.** The project store on PostgreSQL (records) and an S3-compatible bucket (drawings, readings, renders, revision archives, workbooks), for a hosted demo (Neon and Cloudflare R2 in M10f). Optional: the data folder stays the default, and running on this computer installs nothing new.
  - The extra `buildmetric[hosted]` (`uv sync --extra hosted`): pg8000 (BSD-3-Clause; pure Python, with scramp, MIT-0, and asn1crypto, MIT) and boto3 (Apache-2.0; botocore, which carries Mozilla's list of certificate authorities under MPL-2.0 unmodified, s3transfer, jmespath, python-dateutil, urllib3, six). Only `app/hosted.py` imports them, when a hosted store is opened (a test checks that `cli`, `api` and `hosted` load neither). `licences.HOSTED` reviews the extra's closure in `uv.lock` (less the runtime's); `THIRD_PARTY_LICENSES.md` has its table and, written with the extra installed, its texts; `--write` needs the extra, `--check` compares the whole file only with it (the tables always).
  - Two key rules in `objects.py`, enforced by every store, the data folder and memory included: an audit log (`APPEND_ONLY`) is written only by `append`, a baseline (`CREATE_ONLY`) only by `create`, and `delete_prefix` refuses a prefix holding either (`KeyRuleError`). `LocalObjects.append` holds a lock (Windows emulates append mode, and two threads lost lines).
  - Autosaves of the same thing within `AUDIT_MERGE_S` used to rewrite the log's last line; now each appends a line marked `"merge": true`, which `audit_log` folds into the entry before it exactly as the rewrite did (same action and `by`, details de-duplicated, the last 30 kept). A test checks `audit_log(limit)` against the old algorithm on 12 random streams of events, on new, old (CRLF) and mixed logs. The raw log keeps every autosave.
  - `app/hosted.py`, `PostgresObjects`: schema version 1 (`bm_objects`: key, data, modified; `bm_lines`: one row per append; `bm_schema`), the key rules as CHECK constraints and triggers (`bm_lines_only_grow`, `bm_lines_never_truncated`, `bm_objects_keep_baselines`, `bm_objects_never_truncated`). With two roles (the default) the owner runs `init_schema` and the app's role gets SELECT and INSERT on the lines, SELECT, INSERT, UPDATE and DELETE on the objects, SELECT on `bm_schema`, nothing else: it can neither change a line nor drop a trigger. With one role (a managed database with a single account) the triggers still refuse; only that role could drop them, and `storage check` says so. PostgreSQL 14 or later; `init_schema` runs in one transaction under an advisory lock, changes nothing when run again (but re-enables a disabled trigger and re-applies the grants), and refuses a schema written by a later version. Connections: a small pool, one idle for 30 s checked before use (a free database suspends), a broken one replaced and a statement never retried; TLS with the certificate checked unless the URL says `sslmode=disable` (`prefer` and `allow` are refused: pg8000 would fall back to an unencrypted connection); statements time out after 30 s. `digest(key)`: PostgreSQL's own SHA-256 of an object.
  - `S3Objects` (boto3): path-style requests, checksums only where an operation needs one, `create` with `If-None-Match: *`, `append` a rewrite with `If-Match` retried on a conflict, `move` a copy then a delete.
  - Settings: `BUILDMETRIC_STORE=hosted` (or `--store hosted` on `serve` and every `user` command); `BUILDMETRIC_DATABASE_URL` (the app's role), `BUILDMETRIC_DATABASE_ADMIN_URL` (the owner, for `storage init`), `BUILDMETRIC_DATABASE_SCHEMA` (default `buildmetric`), `BUILDMETRIC_S3_ENDPOINT`, `_BUCKET`, `_ACCESS_KEY_ID`, `_SECRET_ACCESS_KEY`, `_REGION` (default `auto`), `_PREFIX`. A bucket on another computer needs https; a password or a key is never printed.
  - `app/transfer.py` and `buildmetric storage`: `init [--app-role ROLE] [--create-bucket]`; `check` (as the app: the schema version, the owner and the app's role, the triggers enabled, the app role's privileges on the lines, the bucket written, read back, conditionally written and refusing an unsigned read, with a probe object deleted after); `migrate --data DIR` (shows what it would copy and copies nothing without `--yes`; never copies sign-in sessions, `settings.json` or anything that is not a stored object, and lists each; refuses a target that is not empty, `--resume` goes on with an unchanged one; every object read back and compared by size and SHA-256, PostgreSQL's own included; a record of every key, size and SHA-256 in the data folder's `migrations/`); `export --to DIR` (the way back, into a new or empty folder).
  - `deploy/hosted-test/`: Docker Compose with `postgres:17.12-alpine` and SeaweedFS 4.57 (Apache-2.0; MinIO's community images are no longer distributed), both on 127.0.0.1 only, roles for two-role and one-role databases, synthetic settings (`test.env`). `BUILDMETRIC_TEST_STORE=hosted` runs every app the tests create on a schema and a key prefix of its own, removed at the end.
  - Found by the browser tests on the slower stores: the app left the view of the project it was leaving clickable while the next one loaded, its buttons then acting on nothing open (`/api/projects/null/...`), and it now shows "Loading…" there; a view that loads asynchronously could resolve after a later render (a tab clicked meanwhile) and replace the page asked for last, and `render()` now drops a stale view (likely the intermittent timeout seen once in `test_estimate_journey`).
  - Tests: `tests/test_objects.py` (the contract over the data folder, memory, PostgreSQL with two roles and with one, and S3: the key rules, 16 racing creates with one winner, 96 racing appends with no line lost); `tests/test_hosted.py` (settings and URLs, the extra not loaded, the database refusing changes to lines and baselines with two roles and one, the app role unable to drop or disable a trigger, `init_schema` again and its refusals, a dropped connection replaced, the bucket refusing unsigned reads); `tests/test_transfer.py` (a data folder to memory stores, and to PostgreSQL and S3, and back, byte for byte, CRLF audit lines included; empty target, resume, a changed object; `verify` finding a changed byte, a missing object and an extra one); `tests/test_cli_storage.py` (the commands with two roles and one, a weakened schema found and repaired, migrate then export byte for byte); `tests/test_store.py` (the layout on the hosted stores, the audit fold against the old rewrite).
- **M10f (built): hosting and deployment kit.** Hardened app settings and container bundle for zero-cost demo hosting (PC with Docker Compose + Cloudflare Tunnel, Neon PostgreSQL, Cloudflare R2, or no-shell platforms such as Render/Koyeb):
  - App changes (`app/auth.py`, `app/api.py`, `app/hosted.py`, `app/objects.py`, `app/store.py`, `cli.py`, static UI):
    - `BUILDMETRIC_BOOTSTRAP_OWNER` (+ `_PASSWORD` or `_PASSWORD_FILE`): creates an active owner once (`by="(bootstrap)"`) when no active owner exists, no-ops cleanly on subsequent restarts once an active owner exists, refuses when the named login is an existing non-owner or disabled account, refuses a password containing `REPLACE` (the published `.env.example` placeholders start so; its bootstrap password is left blank), never echoes secrets.
    - `BUILDMETRIC_DEMO_BANNER` (rendered strictly as plain text on every view including sign-in, and repeated on the drawing upload panel), `BUILDMETRIC_AI=off` (403 on AI routes and disabled UI controls), `BUILDMETRIC_SOURCE_URL` (optional About link for AGPL source disclosure; anything but an http(s) URL is a one-line error from `serve`, and a problem for `doctor`).
    - `/healthz` (public, Host-exempt, process-only so Neon free compute stays asleep after 5 idle minutes) and `/readyz` (public, Host-exempt, checks DB + bucket via `Store.ready()`, bare 503 with zero detail on failure).
    - `BodyLimitMiddleware` (`BUILDMETRIC_MAX_UPLOAD_MB`, default 200 locally, 90 in container): answers 413 to a `Content-Length` over the limit before FastAPI parses the form, and stops a streamed (chunked) body as soon as it passes the limit, also with a 413 (the error is an `HTTPException`, which FastAPI's form parsing passes on instead of turning into a 400), across all upload routes.
    - `SecurityAndLogMiddleware`: sets CSP (`default-src 'self'`, `script-src 'self'`, `style-src-attr 'unsafe-inline'`, `img-src 'self' data:`, `frame-ancestors 'none'`), `nosniff`, `DENY`, `no-referrer`, HTTPS-only HSTS; emits clean JSON request logs to stdout (`method`, `path` without query string, `status`, `ms`, `user`, `client`).
    - CLI `--port` falls back to `PORT`; `.trycloudflare.com` / `*.trycloudflare.com` suffix allowlisting validates DNS labels; `storage check` warns on `-pooler` database hostnames.
  - Deployment kit: two-stage `Dockerfile` (pinned `python:3.12-slim-bookworm` + `ghcr.io/astral-sh/uv:0.11.16`, regenerates Linux `THIRD_PARTY_LICENSES.md` and verifies `licences --check`, `ARG INSTALL_OCR=0`, non-root UID 10001, `/healthz` healthcheck), allow-list `.dockerignore`, and `deploy/demo/` (`compose.yaml` with `read_only: true`, `/tmp` tmpfs, dropped caps, no published app port, internal subnet trusted proxy, pinned `cloudflare/cloudflared:2026.3.0` with `quick` and `named` profiles; `.env.example` placeholders; `README.md`).
  - Tests: `tests/test_hosting_app.py`, `test_demo_banner_csp_and_disabled_ai` in `tests/test_e2e.py` (with CSP-compliant arrow `wait_for_function`), and `tests/test_container_kit.py` (allow-list `.dockerignore`, compose/Dockerfile/placeholder checks, plus opt-in `BUILDMETRIC_TEST_CONTAINER=1` Docker build & hardened live smoke test). Checked end-to-end through an ephemeral `cloudflared:2026.3.0` Quick Tunnel (`Host`, `X-Forwarded-Proto: https`, `X-Forwarded-For`, `Secure` cookie, `HSTS`, `same_origin` PDF upload, `90 MB` cap safely below Cloudflare's `502` on `101 MB`).
- **M10g (built): backups, restores, stored schema migrations and local diagnostics.**
  - `model/migrations.py`: `CURRENT_MODEL_SCHEMA` / `CURRENT_ESTIMATE_SCHEMA` (`"0.1"`), `SchemaVersionError` refusing newer/unknown versions across CLI loaders, `Store.model`/`Store.estimate`, API (`400` JSON detail), and backup restores before touching any object; `upgrade_model_data` / `upgrade_estimate_data` stamp a missing or `"0.0"` version `"0.1"` and change nothing else. No format older than 0.1 exists, so there is nothing to translate: a `null` list stays `null` and validation refuses it, as before M10g (an earlier version turned it into an empty list, so `openings: null` measured with no openings; found in the 2026-12-10 audit).
  - `app/store.py`: `check_schemas()` and `upgrade_schemas()` (checks every item first and writes nothing if one fails; then writes them one by one, not as one transaction, snapshotting each upgraded project YAML into `history/` and recording `audit` / `estimate_audit`).
  - `app/backup.py`: `buildmetric-backup-v1` single-file `.zip` backups and verified restores (`create_backup`, `inspect_backup`, `restore_backup`) working identically on local folders and PostgreSQL + S3, supporting full or selective `--project`/`--estimate` backups, skipping `auth/sessions/` and `settings.json`, verifying member paths (no zip-slip / duplicate / unlisted files), sizes, SHA-256 digests and PostgreSQL `digest()` read-back. A full backup holds the accounts with their password hashes (scrypt) and the audit logs: it is kept as privately as the data itself.
  - CLI & Windows launcher: `buildmetric storage backup|restore|upgrade-schemas`, `buildmetric doctor [--json]` (reads `BUILDMETRIC_AUTH` exactly as `serve` does), and `BuildMetric.bat` (`uv run` first so the environment is brought up to date, the `.venv` as it is only without uv; `BUILDMETRIC_DATA`; `doctor` keeping its exit code; labels instead of `( )` blocks so folder names with spaces, parentheses or `&` work; CRLF).
  - Tests: `tests/test_backup_and_migrations.py` (schema upgrades & future refusal across CLI/API/Store, atomic `upgrade_schemas` snapshot + audit, local & hosted backup/restore round trips, selective estimate backup, tampered payload / zip-slip / future-schema backup refusals, `doctor`, and `BuildMetric.bat`).
- **M10h (built): optional external DWG converters.**
  - `drawing/dwg.py`: local-only subprocess integration (`OdaConverter` and `LibreDwgConverter`) via `BUILDMETRIC_DWG_CONVERTER` (`off` disables, `oda`/`libredwg` selects, or explicit path) with zero network imports; validates `AC10xx` binary DWG headers before spawning a subprocess inside an isolated `TemporaryDirectory` under fixed filenames (`drawing.dwg` -> `drawing.dxf`) and passes converted DXF through `drawing/dxf.py`.
  - Wired into CLI `extract` / `doctor`, `app/api.py` (drawing upload, revision, copy; `400` without converter), `app/store.py` (stale `converter` cleared on revision), `app/static/app.js` (`accept=".pdf,.dxf,.dwg"`, `DWG` badge), and `licences.EXTERNAL` (`ODA File Converter` & `GNU LibreDWG (dwg2dxf)` after `Tesseract OCR`) with regenerated `THIRD_PARTY_LICENSES.md`.
  - Tests: `tests/test_dwg.py` (header guard before subprocess execution, ODA/LibreDWG subprocess argument contracts using real `build_floor_dxf` output, discovery env handling, upload/revision/copy API journeys, missing converter 400 error, CLI `extract`/`doctor`, `licences.EXTERNAL`, and `test_guardrails.py` network/import checks).
- **M10i (built): assisted raster / scanned drawings and on-demand local crop OCR.**
  - `drawing/raster.py`: validates PNG/JPEG/TIFF magic bytes, refuses images over `MAX_RASTER_PIXELS` real pixels (every frame, read from the image headers by `image_pixels` before anything is decoded; the 2026-12-10 audit found the first version compared the page size in points, pixels x 72 / DPI, which an image declaring a high DPI shrinks) and converts image uploads losslessly into 1-page PDFs via PyMuPDF; `DrawingExtraction.is_raster` detects image-only scans cleanly (`images > 0`, `spans == 0`, `vector_lines == 0`, `slopes == 0`).
  - `drawing/extract.py`: runs calibrated `read_floor`/`apply_edits` (for architectural `AddRoom`/`AddWall`/`AddOpening`) and `apply_structure_edits` on raster scans even with zero CAD wall layers, providing clear assisted guidance without automatic takeoff.
  - `drawing/ocr.py`: adds `TesseractReader.read_region` / `parse_tsv_lines` and `read_crop` (~300 DPI grayscale render, confidence warning below 80%, room label & schedule candidates returned strictly as proposals with zero network/AI calls).
  - API, CLI & UI: PNG/JPEG/TIFF upload & revision routes, `"raster"` flag on drawing entries, `POST /api/projects/{pid}/drawings/{did}/ocr` (`need("project.edit")`), CLI `extract` for image scans, `app.js` image `accept` filters, `scan` pill, draw tools where walls or structure were read or on a calibrated scan (never on a vector page that read nothing, where a shape drawn would be kept but not applied), `ocr` crop tool, and `Crop OCR proposals` sidebar card.
  - Tests: `tests/test_raster_and_ocr.py` and `test_assisted_raster_upload_calibrate_and_trace_journey` in `tests/test_e2e.py`.

### 18.4 Explicitly postponed

- Automatic takeoff from scans.
- MEP quantities.
- BIM/IFC.
- Filling arbitrary user templates.
- Excel round-trip import.
- Multi-user cloud.
- Mobile.
- A formula DSL.
- An AutoCAD plugin.
- Rate analysis.
- RA bill work-done tracking (beyond user-entered progress; the bill itself is made since).

---

## 19. Time and cost estimates

### 19.1 Time (solo developer with AI coding agents)

| Milestone | Full-time (~40 h/week) | Part-time (~20 h/week) |
|---|---|---|
| First useful tool (Phase 1 CLI: input model → department-format Excel) | ~6 weeks | ~3 months |
| First drawing → Excel slice (flooring from labels) | ~2.5–3 months | ~5 months |
| **MVP** (Phases 0–5) | **~5–7 months** | **~10–14 months** |
| Structural + BBS + lifecycle (Phases 6–9) | +5–8 months | +10–15 months |
| Production readiness (Phase 10) | +2–3 months | +4–6 months |

AI coding agents speed up boilerplate: API, UI, Excel styling, tests. They do not remove the time-dominant parts: geometry edge cases, engineering conventions, and feedback cycles with the engineer. Those are limited by test data and access to the engineer.

### 19.2 Direct costs (separated)

| Bucket | MVP | Later | Notes |
|---|---|---|---|
| Development | **₹0 incremental** | ₹0 | Existing laptop; VS Code / Antigravity; Python and open-source libraries; free private GitHub repo. Your Claude Pro / Google AI Pro subscriptions are existing costs. |
| AI API | **₹0** (the core pipeline uses no AI) | Small for text tasks; more for vision | Phase 6 starts on a free tier with **non-confidential data only**. Client data needs a paid tier with no-training terms or local models. Set a monthly cap and log tokens per project. |
| Hosting | **₹0** (local-first) | Small VPS for a pilot (indicative: low thousands of ₹ per month; verify current prices) + domain | TLS is free (Let's Encrypt). |
| Production | — | VPS or managed DB, backups, monitoring (free tiers exist), paid AI, **PyMuPDF commercial licence** (or switch), ODA terms if bundling, code-signing certificate for a desktop installer | Get quotes when needed. |

### 19.3 When spending becomes justified

1. **Paid AI API:** when a pilot client's confidential drawings need an AI task that has **proven** better than the rules baseline on its eval set.
2. **Hosting:** when at least one pilot customer needs remote or multi-user access. Until then, run locally on their machine.
3. **PyMuPDF commercial licence:** before selling a closed-source *hosted* product, unless you have switched the PDF backend.
4. **General rule:** spend only after the Phase 5 benchmark shows a measurable time saving on real projects.

---

## 20. Technical risks and mitigation

| # | Risk | Likelihood / impact | Mitigation |
|---|---|---|---|
| 1 | **Geometry reconstruction does not generalise across consultants' drafting styles** | High / High | Per-consultant layer profiles; label-first quantities with geometry as a cross-check; synthetic DXF tests; benchmarking diverse drawings early; review UI; flag rather than guess |
| 2 | **Output does not match the engineer's conventions** | High / High | Phase 0 + Phase 1 golden tests; configurable, versioned rules; engineer sign-off |
| 3 | **Incomplete drawing sets** (heights, beam depths, finishes) | High / Med | Required-information matrix; `MISSING_INFO`; parameters with provenance |
| 4 | **Input variety** (unlayered PDFs, SHX text, scans) | Med-High / Med | Detect and route; clear "unsupported" messages; assisted mode later |
| 5 | **Wrong scale** | Med / High | Calibration with residuals; multi-region support; never trust the title block alone |
| 6 | **Revision drift breaks corrections** | Med / Med | Stable IDs; patch re-matching; conflicts raised as issues |
| 7 | **Licensing** (PyMuPDF AGPL, ODA terms) | Med / Med | Adapter interface; decide before commercial launch |
| 8 | **Confidentiality / AI terms** | Med / High | Local-first; AI off by default; paid or local for client data |
| 9 | **Solo-developer scope creep** | High / High | Strict MVP; go/no-go phase gates; "postponed" list |
| 10 | **Errors in the reference workbook** | Med / Med | Adjudication step; golden set stores adjudicated values |
| 11 | **Quality of AI-generated code** | Med / Med | Tests first; golden tests; small modules; import-linter boundaries; reviewing every diff |
| 12 | **Department format expectations** | Low-Med / Med | Template profiles; early engineer review of output |
| 13 | **User trust** | Med / High | Traceability; marked-up PDF; statuses; no silent verification |

---

## 21. MVP definition

**BuildMetric MVP** is a local web app. An engineer:
1. uploads **layered AutoCAD-plotted PDFs or DXFs** of the **architectural floor plans of one building**;
2. confirms the sheet register, scale and layer profile;
3. reviews the auto-detected rooms, openings and walls and resolves the issues;
4. enters heights and per-room finishes;
5. maps BOQ items to calculators (manually);
6. exports an Excel workbook (§12.2) plus a marked-up drawing PDF (stretch).

**Supported items:**
- flooring (with door sills);
- skirting;
- internal wall plaster;
- ceiling plaster;
- internal painting;
- door/window counts and areas;
- brickwork (115 and 230 mm).

**Success criteria (measured in Phase 5, thresholds agreed with the engineer):**
- reproduces the adjudicated reference on at least 3 benchmark floors from at least 2 projects, within the agreed tolerances;
- zero silent errors;
- review and correction time is clearly below manual preparation time, timed against the engineer's own baseline.

**Not in the MVP:** structural, BBS, external finishes, scans, DWG robustness, AI features, hosting, deviation statements.

## 22. Future expansion roadmap

1. Structural concrete and formwork (Phase 7), possibly earlier if engineer effort data supports it.
2. BBS and steel abstract (Phase 8).
3. Revisions, deviation statements, materials consumption, extra items, department templates, external finishes (Phase 9).
4. Hosted multi-user version; DWG robustness; assisted raster takeoff (Phase 10).
5. Possible later directions:
   - learned classifiers trained on corrected review data (your own data becomes the moat);
   - MEP counts and lengths from MEP drawings;
   - IFC/BIM import for projects that have models;
   - an AutoCAD plugin channel for firms that work in DWG;
   - a rate-library integration for complete BOQ amounts.

---

## 23. Final recommended development sequence

1. **Week 0–1:** share Appendix A with the engineer. Get the native `.xlsx`, the full drawing set and revisions for the Hostel Block (all floors, sections, structural), plus 1–2 more projects if possible. Get permission to use them.
2. Set up the repository and tooling: uv, ruff, pyright, pytest, pre-commit, and an `AGENTS.md` / `CLAUDE.md` with these rules for coding agents:
   - no arithmetic outside `takeoff`;
   - `takeoff` must not import `ai`;
   - every calculator ships with golden tests;
   - never mark anything `VERIFIED` in code.
3. Parse the reference workbook into the golden set (Phase 0).
4. **Phase 1:** flooring calculator → Excel → golden test green. Then skirting, plaster, ceiling plaster, painting, brickwork. The engineer reviews the workbook format.
5. **Phase 2:** primitive extraction + scale calibration + schedule, tag and label extraction (the analysis scripts from this session are a starting point). Ship the flooring-from-labels slice.
6. **Phase 3:** grid → columns → walls → openings → rooms → adjacency, each with synthetic-DXF tests first and then real sheets.
7. **Phase 4:** viewer + tables + patches + export.
8. **Phase 5:** benchmark on at least 3 floors; fix the top failure causes; MVP go/no-go.
9. Only then: AI assistance (Phase 6), then structural or BBS according to the engineer's priorities.

---

## 24. Final answers

**A. Recommended MVP**
- **Input:** layered vector PDF or DXF architectural floor plans for one building.
- **Process:** engineer-reviewed extraction of rooms, openings and walls.
- **Output:** a department-format Excel workbook (Detailed Measurement Nos × L × B × H with live formulas, Abstract, Room and Door/Window schedules, Review & Assumptions, Trace).
- **Items:** flooring, skirting, internal plaster, ceiling plaster, internal painting, door/window, brickwork.
- **Runs** locally at ₹0.

**B. The single most important first development milestone**
**"Same numbers as the engineer"** (Phase 1). Given a correct model of the Hostel GF, BuildMetric's Excel reproduces the reference measurement lines for flooring, plaster, skirting and brickwork. Every line must match exactly, or the difference must be explained by a documented, engineer-confirmed rule. Until this exists, extraction work has no target.

**C. The biggest technical risk**
Reliable **geometry reconstruction across different consultants' drafting styles**: turning raw lines into correct walls, openings, rooms and adjacency. It is closely followed by the product risk of **not matching the engineer's measurement conventions**.

**D. The most important information to obtain from the civil engineer**
The **matched pair**: the **native Excel measurement workbook** together with **the exact drawing set and revisions it was prepared from**, plus their **confirmation of the measurement conventions**: plaster deduction bands, which room sizes are billed, how heights are derived, and rounding. This pair is both the specification and the test.

**E. Realistic solo-developer timeline**

| Milestone | Full-time | Part-time |
|---|---|---|
| Useful CLI | ~6 weeks | — |
| First drawing → Excel slice | ~2.5–3 months | — |
| MVP | ~5–7 months | ~10–14 months |
| Structural + BBS + lifecycle | +5–8 months | — |
| Production | +2–3 months | — |

**F. Should development begin?**
**Yes. Begin with Phase 0 now and Phase 1 immediately after**, on two conditions:
- you can obtain the native `.xlsx` + the matching drawing set;
- you get roughly 2–4 hours of an engineer's time up front, plus short reviews at each phase gate.

Do **not** start with the UI or with AI features. Re-decide at the Phase 1 gate (can we reproduce the engineer?) and at the Phase 5 gate (does it save measurable time on real projects?).

---

## 25. Recommended documents to save (after you approve this plan)

Split this file into:

| File | Contents |
|---|---|
| `docs/PRODUCT_REQUIREMENTS.md` | §§1–6, 13, 21 |
| `docs/SYSTEM_ARCHITECTURE.md` | §§7, 14, 15 |
| `docs/TECHNOLOGY_DECISIONS.md` | §8 + licensing; as ADR-style entries |
| `docs/ENGINEERING_RULES_DISCOVERY.md` | §11 + Appendix A answers; becomes the confirmed rule book |
| `docs/ACCURACY_BENCHMARK_PLAN.md` | §17 |
| `docs/IMPLEMENTATION_ROADMAP.md` | §§18–20, 23 |

---

## Appendix A: Questions for the civil / billing engineer (prioritised)

1. **Source data:**
   - Can we have the **native `.xlsx`** of this revised estimate, and **the exact drawings and revisions** it was prepared from (all floors, sections, elevations, structural GA, footing, column and beam schedules)?
   - The brickwork sheet refers to grids **X0** and **Y20′**, which are not on the GF plan we have (X1–X20, X13′, Y1–Y20, Y8′). Which grid set and revision did you use?
2. **Priorities:** which items take you the most hours to measure manually? Please rank your top 10. This decides the MVP items.
3. **Governing rules:** which method of measurement governs this client or department (IS 1200 parts, CPWD specifications, state rules), and where does your practice deviate?
4. **Plaster deductions:**
   - Your sheet deducts −0.5 per adjoining room for D3 (2.1 m²) and, it appears, also for D1 (4.2 m²). Do you apply the ">3 m²: both faces + jambs/soffits" rule?
   - How do you treat windows in external walls for internal vs external plaster?
5. **Heights:** how are brick heights (2.700 / 2.850 m) and plaster height (3.050 m) derived (floor-to-floor, beam depth, slab thickness)? Do they vary by floor or wall?
6. **Room sizes:** do you always bill flooring from the labelled size (e.g. "4200 X 3000")? What do you do when the label and the actual dimensions differ?
7. **Rounding:** 3 decimals for dimensions and quantities? Rounded per line or at the totals?
8. **Finishes:** where is the per-room finish specified (flooring type, skirting and dado heights): a finish schedule, the specifications, or your judgement?
9. **Inputs:** what do consultants usually send you: DWG, layered PDF, flattened PDF or scans? Roughly in what proportions?
10. **Brickwork:**
    - What are the small-opening deduction thresholds?
    - Are lintels and bands measured separately and deducted?
    - Are walls always measured clear between columns?
11. **BBS conventions:** hook lengths, bend deductions, lap length, chairs, rounding of cutting length.
12. **Formats:** is any measurement-sheet or abstract format **mandated** by the department? Please send a blank template.
13. **Sign-off and trust:** who verifies the measurements? What evidence would make you trust the output (for example a marked-up PDF with numbered lines)?
14. **Baseline:** how many hours does a manual measurement take for a building like the Hostel Block, per item group? How many such projects do you handle per month?
15. **Data gaps:** what is the size of **G1** (structural glazing)? It is tagged on the GF plan but missing from the door-window schedule.

## Appendix B: Feasibility evidence (what was actually run)

Read-only analysis with PyMuPDF and pdftotext, in a temporary folder. Nothing was installed and no project code was created.

| Check | Result |
|---|---|
| PDF metadata | AutoCAD 2022 plot, 1 page, A1 |
| Layers (OCGs) | 36 layers; **every vector path carries its layer name** (`get_drawings()["layer"]`) |
| Text | 1,428 words with coordinates; schedule table readable |
| Scale | Grid layer dashed segments clustered into 21 axes; ratio per bay = dimension ÷ paper distance → 1:112.42 to 1:113.03, overall **1:112.49**; title block says 1:200 |
| Room label vs geometry | Crude ray-casting from each label to WALL/COL/WINDOW layers: exact matches where geometry is clean (lift 1900 × 2500 → 1899 × 2500; several rooms exactly 3000 or 2999); misses through door gaps and wardrobe niches. This motivates gap closing and label-first quantities. |
| Tags vs schedule | All schedule types used; **G1 is on the plan but not in the schedule** |
| Estimate structure | 654 pages; Excel-generated (`EXCEL.EXE`); nine sections mapped by page headers (§2.2) |
| Measurement format | Hostel brickwork (PDF pp. ~433–434), flooring (~451) and plaster (~459) examined: grid-referenced walls, negative-Nos deductions, label-based room sizes, heights 2.700 / 2.850 / 3.050 m |
| BOQ composition | Revised Bill Abstract: about 553 line items; about 89 in m³, m², kg, MT, quintal ≈ ₹12.5 cr of ≈ ₹16.4 cr (≈ 76%) by BOQ amount. **Approximate**, from text-position parsing. |
| BBS | Unit weights 0.395 / 0.617 / 0.888 / 1.580 / 2.470 / 3.850 kg/m; hostel total ≈ 272 t |

## Appendix C: Sources (public)

- AutoScan listings: [SourceForge](https://www.sourceforge.net/software/product/AutoScan), [Capterra](https://www.capterra.com/p/146715/AutoScan/)
- Togal.AI: [How it works](https://togal.ai/how-it-works), [togal.ai/llms.txt](https://www.togal.ai/llms.txt), [Blog: workflow](https://www.togal.ai/blog/supercharge-your-estimating-workflow-using-togal-ai), [G2 reviews](https://g2.com/products/togal-ai/reviews?page=3), [Capterra](https://www.capterra.com/p/10001876/Togal-AI/)
- Kreo: [Kreo site](https://kreo.net), [AI-powered tools (help)](https://intercom.help/kreo-software-ltd/en/collections/3084772-ai-powered-tools), [How AI works in Kreo](https://www.kreo.net/news-2d-takeoff/how-does-artificial-intelligence-work-in-kreo), [Capterra reviews](https://www.capterra.com/p/231342/Kreo-2D-Takeoff/reviews/)
- Gemini API terms (unpaid vs paid data use): [Terms archive](https://ai.google.dev/gemini-api/terms-archive/terms_09_25_25), [Terms preview](https://ai.google.dev/gemini-api/terms_preview)
- DWG handling: [ezdxf ODA File Converter add-on](https://ezdxf.readthedocs.io/en/stable/addons/odafc.html), [ezdxf introduction](https://ezdxf.readthedocs.io/en/stable/introduction.html), [GNU LibreDWG](https://www.gnu.org/software/libredwg/), [FreeCAD: DWG import](https://wiki.freecad.org/FreeCAD_and_DWG_Import)
