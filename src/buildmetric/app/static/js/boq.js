// BOQ items

import { addReviewNote, aiBlocked } from "./ai.js";
import { api, projectUrl } from "./api.js";
import { calculatorLabel, calculatorOptions, FINISH_CALCULATORS, isUnmapped, KINDS, TAGGED_CALCULATORS, UNITS } from "./constants.js";
import { datalist, field, h, panel, pct, setChildren, table } from "./dom.js";
import { render } from "./layout.js";
import { itemLinesPanel } from "./lines.js";
import { unitOf } from "./clipboard.js";
import { ask } from "./messages.js";
import { changed, saveFirst, saveWithReason } from "./saving.js";
import { state } from "./state.js";
import { editTable, noteCol } from "./tables.js";

const TYPICAL_ITEMS = [
  { description: "Flooring with vitrified tiles", unit: "Sqm", calculator: "flooring", finish: "vitrified" },
  { description: "Skirting with vitrified tiles", unit: "Sqm", calculator: "skirting", finish: "vitrified" },
  { description: "Glazed wall tiles in dado", unit: "Sqm", calculator: "dado", finish: "ceramic" },
  { description: "12 mm cement plaster to walls", unit: "Sqm", calculator: "wall_plaster", finish: "plaster12" },
  { description: "Acrylic emulsion paint to walls", unit: "Sqm", calculator: "wall_paint", finish: "emulsion" },
  { description: "6 mm cement plaster to ceiling", unit: "Sqm", calculator: "ceiling_plaster", finish: "plaster6" },
  { description: "Distempering ceilings", unit: "Sqm", calculator: "ceiling_paint", finish: "distemper" },
  { description: "Cement plaster to external walls", unit: "Sqm", calculator: "external_plaster", finish: "external" },
  { description: "Weatherproof exterior paint to external walls", unit: "Sqm", calculator: "external_paint", finish: "ext_paint" },
  { description: "Brickwork in superstructure", unit: "Cum", calculator: "brickwork", material: "brick", thickness_mm: [230] },
  { description: "Door shutters", unit: "Sqm", calculator: "openings", kinds: ["door"] },
  { description: "Windows and ventilators", unit: "Sqm", calculator: "openings", kinds: ["window", "ventilator"] },
];

const TYPICAL_STRUCTURAL_ITEMS = [
  { description: "Earthwork excavation for footings", unit: "Cum", calculator: "excavation" },
  { description: "PCC bed under footings", unit: "Cum", calculator: "footing_pcc" },
  { description: "RCC in footings", unit: "Cum", calculator: "footing_concrete" },
  { description: "Formwork for footings", unit: "Sqm", calculator: "footing_formwork" },
  { description: "RCC in columns", unit: "Cum", calculator: "column_concrete" },
  { description: "Formwork for columns", unit: "Sqm", calculator: "column_formwork" },
  { description: "RCC in beams", unit: "Cum", calculator: "beam_concrete" },
  { description: "Formwork for beams", unit: "Sqm", calculator: "beam_formwork" },
  { description: "RCC in slabs", unit: "Cum", calculator: "slab_concrete" },
  { description: "Formwork for slabs", unit: "Sqm", calculator: "slab_formwork" },
  { description: "Steel reinforcement for RCC work", unit: "MT", calculator: "reinforcement" },
];

// A list of words typed as "D1, D2" or "door window".
export const wordList = (v) => {
  const words = v.split(/[\s,;]+/).filter(Boolean);
  return words.length ? words : null;
};

// What an item's "also" parts measure, e.g. "skirting vitrified".
const partsText = (i) => (i.also || []).map((p) => [calculatorLabel(p.calculator), p.finish, p.thickness_mm?.join("/"), p.tags?.join("/"), p.kinds?.join("/")].filter(Boolean).join(" ")).join("; ");

export function viewBoq() {
  const m = state.model;
  m.boq_items = m.boq_items || [];
  const allFinishes = [...new Set([
    ...(m.rooms || []).flatMap((r) => Object.values(r.finishes || {})),
    ...(m.external_faces || []).flatMap((f) => [f.finish, f.paint_finish].filter(Boolean)),
  ])];
  const addTypicalFrom = (source, label) => h("button", { onclick: async () => {
    const kind = label ? `${label} ` : "";
    if (!(await ask(`Add ${source.length} typical ${kind}items? Enter each item's BOQ number and check its description and unit.`, { yes: "Add them" }))) return;
    for (const t of source) m.boq_items.push({ code: null, ...structuredClone(t) });
    changed();
    render();
  } }, `Add typical ${label ? `${label} ` : ""}items`);
  const addTypical = h("span", { class: "row" }, addTypicalFrom(TYPICAL_ITEMS, ""), addTypicalFrom(TYPICAL_STRUCTURAL_ITEMS, "structural"));
  let itemsTable = null;
  const itemLines = itemLinesPanel((item) => itemsTable.redrawRow(item));
  const uses = (...calcs) => (i) => calcs.includes(i.calculator);
  const linesOf = (key) => (i) => (i[key]?.length ? `${i[key].length} (below)` : "");
  const openings = uses("openings");
  return [
    panel(
      "BOQ items",
      h("p", { class: "hint" }, "Each item picks a calculator; More opens what else that calculator takes. An item you have not got to yet can stay Not measured yet: it is listed without a quantity, never as 0, and the workbook stays a draft."),
      h("details", { class: "hint" }, h("summary", {}, "What each calculator measures"), h("ul", {},
        h("li", {}, h("strong", {}, "Rooms"), " (flooring, wall plaster, wall paint, ...): the rooms whose finish for that calculator equals the item's finish key. ", h("strong", {}, "Wall plaster"), " and ", h("strong", {}, "wall paint"), " are separate finishes of a room."),
        h("li", {}, h("strong", {}, "Outside faces"), ": the external faces (Walls tab) with this Finish (external plaster) or Paint finish (external paint)."),
        h("li", {}, h("strong", {}, "Brickwork"), ": the walls of a material and thickness, e.g. 230 or 115, 75."),
        h("li", {}, h("strong", {}, "Doors and windows"), ": the opening types with these tags (D1, D2) or of these kinds (door, window), one line per type and level: in Sqm width × height (the shutter, with a frame width), in Nos the openings (or their leaves), in Rmt the frame length."),
        h("li", {}, h("strong", {}, "Typed lines, From other items, Same as an item"), ": lines you type, another item's total, or another item's lines again."))),
      datalist("dl-finishes", allFinishes),
      itemsTable = editTable(m.boq_items, [
        { label: "BOQ no.", key: "code", required: true, width: 84 },
        { label: "Description", key: "description", type: "long", required: true, width: 324 },
        { label: "Unit", key: "unit", type: "select", options: UNITS, required: true, width: 100, paste: unitOf },
        { label: "Calculator", key: "calculator", type: "select", options: calculatorOptions, required: true, redraw: true, width: 186 },
        { label: "Finish key", key: "finish", list: "dl-finishes", required: (i) => FINISH_CALCULATORS.includes(i.calculator), placeholder: (i) => (FINISH_CALCULATORS.includes(i.calculator) ? "e.g. vitrified" : "–"), width: 116, help: "The rooms (or outside faces) with this finish for the calculator are measured by the item. Other calculators have none" },
        { label: "Material", key: "material", detail: uses("brickwork"), dropEmpty: true, placeholder: "any", width: 130, help: "Brickwork items: the walls of this material (empty: any)" },
        { label: "Thickness (mm)", short: "Thickness", key: "thickness_mm", type: "intlist", detail: uses("brickwork"), dropEmpty: true, placeholder: "any", width: 130, help: "Brickwork items: the walls this thick, e.g. 230 or 115, 75 (empty: any)" },
        { label: "Kinds", key: "kinds", parse: (v) => wordList(v.toLowerCase()), detail: openings, required: (i) => openings(i) && !i.tags?.length, redraw: true, dropEmpty: true, placeholder: "door, window", width: 190, help: `Door and window items: kinds of opening (${KINDS.join(", ")}); give kinds or tags` },
        { label: "Tags", key: "tags", parse: wordList, detail: uses(...TAGGED_CALCULATORS), required: (i) => openings(i) && !i.kinds?.length, redraw: true, dropEmpty: true, placeholder: "D1, D2", width: 190, help: "Door and window items: opening type tags, e.g. D1, D2. Footing and column items: footing or column type tags, e.g. FA, C1; lintel items: opening type tags (empty: all)" },
        { label: "Frame (mm)", short: "Frame", key: "frame_mm", type: "int", detail: (i) => openings(i) && i.unit === "Sqm", dropEmpty: true, placeholder: "none", width: 130, help: "Door and window items in Sqm: measure the shutter inside a frame this wide" },
        {
          label: "Count",
          type: "select",
          detail: (i) => openings(i) && i.unit === "Nos",
          options: [["leaves", "leaves"]],
          placeholder: "openings",
          width: 130,
          help: "Door and window items in Nos: count openings, or the leaves of each",
          get: (i) => (i.per_leaf ? "leaves" : null),
          set: (i, v) => {
            if (v) i.per_leaf = true;
            else delete i.per_leaf;
          },
        },
        { label: "Diameters (mm)", short: "Diameters", key: "diameters", type: "intlist", detail: uses("reinforcement"), dropEmpty: true, placeholder: "every diameter", width: 150, help: "Reinforcement items (MT or Kg): the bar diameters this item weighs from the bar bending schedule, e.g. 10, 12; empty: every diameter" },
        {
          label: "Same as",
          key: "same_as",
          type: "select",
          detail: uses("same_as"),
          required: uses("same_as"),
          options: (row) => (m.boq_items || []).filter((i) => i !== row && i.code !== null).map((i) => [String(i.code), `${i.code} – ${(i.description ?? "").slice(0, 60)}`]),
          placeholder: "—",
          dropEmpty: true,
          width: 380,
          help: "This item measures the lines of that item again, line for line, in the same unit (a primer or putty under a paint, a ceiling paint over the ceiling plaster)",
        },
        { label: "Levels", key: "levels", parse: wordList, detail: (i) => !isUnmapped(i), dropEmpty: true, placeholder: "every level", width: 150, help: "Measure only these levels (e.g. FDN, PL for work up to plinth level); empty: every level. Extra and derived lines keep their own levels." },
        { label: "Also measures", short: "Also", type: "readonly", detail: () => false, get: (i) => partsText(i), width: 260, help: "Further calculators under this item (set in the model file)" },
        { label: "Extra lines", type: "readonly", detail: uses("manual"), required: uses("manual"), get: linesOf("extra_lines"), placeholder: "none yet", help: "Typed in the panel Extra measurement lines below the table" },
        { label: "Derived lines", type: "readonly", detail: uses("derived"), required: uses("derived"), get: linesOf("derived"), placeholder: "none yet", help: "Typed in the panel Extra measurement lines below the table" },
        {
          label: "Its lines",
          type: "custom",
          detail: uses("manual", "derived"),
          width: 180,
          render: (i) => h("button", { class: "small", type: "button", onclick: () => itemLines.show(i) }, "Edit its lines below"),
        },
        noteCol,
      ], {
        newRow: () => ({ code: null, description: null, unit: "Sqm", calculator: null, finish: null }),
        addLabel: "Add item",
        paste: {
          what: "BOQ items",
          newRow: () => ({ code: null, description: null, unit: null, calculator: "not_measured" }),
          doubt: (i) => (i.unit ? null : "no unit: a heading?"),
        },
        focus: (i) => (i.code === null ? null : String(i.code)),
        onChange: () => itemLines.refresh(),
        extra: addTypical,
      }),
    ),
    itemLines,
    boqImport(),
    aiBoq(),
  ];
}

function boqImport() {
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm,.xls,.csv" });
  const out = h("div");
  // Sheets to read (null: all). Re-reading with fewer sheets also drops their repeats.
  const read = async (sheets) => {
    if (!file.files.length) return;
    const form = new FormData();
    form.append("file", file.files[0]);
    for (const s of sheets || []) form.append("sheets", s);
    out.replaceChildren(h("p", { class: "muted" }, "Reading…"));
    try {
      const r = await api("POST", projectUrl("/boq/import"), form, true);
      out.replaceChildren(importPreview(r, read));
    } catch (e) {
      setChildren(out, h("p", { class: "err" }, e.message), sheets ? h("button", { onclick: () => read(null) }, "Read every sheet") : null);
    }
  };
  file.addEventListener("change", () => read(null));
  return panel(
    "Import items from the BOQ file",
    h("p", { class: "hint" }, "Reads item numbers, descriptions and units from the department's BOQ (.xlsx or .csv). Quantities and rates in the file are ignored. The items arrive as Not measured yet: the takeoff lists them without a quantity, and measures each one once you choose its calculator (or ask the AI helper), a few at a time."),
    field("BOQ file", file),
    out,
  );
}

export function sheetPicker(r, reread) {
  if (r.available.length < 2) return null;
  const chosen = new Set(r.available.filter((s) => !r.left_out.includes(s)));
  return h(
    "p",
    { class: "sheets" },
    "Sheets to read: ",
    ...r.available.map((s) =>
      h(
        "label",
        { style: "margin-right:1em" },
        h("input", {
          type: "checkbox",
          checked: chosen.has(s),
          onchange: (e) => {
            e.target.checked ? chosen.add(s) : chosen.delete(s);
            reread(r.available.filter((x) => chosen.has(x)));
          },
        }),
        " " + s,
      ),
    ),
    h("span", { class: "muted" }, " (leave out measurement or abstract sheets that repeat the BOQ)"),
  );
}

/** The number of a row read from a BOQ file; for a part without one, whose part it is. */
export function itemNumber(row) {
  if (row.code) return row.code;
  return h("span", { class: "err" }, row.part_of ? `part of ${row.part_of}: no number` : "—");
}

/** The unit of a row read from a BOQ file, or what stands there instead of one. */
export const unitRead = (row) => row.unit ?? h("span", { class: "err" }, row.unit_text ? `${row.unit_text} ?` : "no unit");

function importPreview(r, reread) {
  const m = state.model;
  const have = new Set(m.boq_items.map((i) => String(i.code)));
  // Rows without an item number start unticked when others have one (they are usually
  // measurement lines); so do later rows reusing an item number with another description.
  const anyCode = r.rows.some((row) => row.code);
  const ticked = new Set(
    r.rows
      .map((row, i) => (have.has(String(row.code)) || row.clash || (anyCode && !row.code) ? null : i))
      .filter((i) => i !== null),
  );
  const many = r.sheets.length > 1;
  const add = async () => {
    for (const i of ticked) {
      const row = r.rows[i];
      m.boq_items.push({ code: row.code, description: row.description, unit: row.unit, calculator: "not_measured" });
    }
    await saveWithReason(`BOQ imported: ${ticked.size} item(s)`);
    render();
  };
  const where = r.sheets.length ? ` on sheet${many ? "s" : ""} ${r.sheets.join(", ")}` : "";
  // The headings of the file are shown over their items; a project does not keep them.
  const over = (row, before) => row.heading && row.heading !== before?.heading
    ? [h("tr", { class: "heading-row" }, h("td", { colspan: many ? 5 : 4 }, row.heading))]
    : [];
  return h(
    "div",
    {},
    reread ? sheetPicker(r, reread) : null,
    h("p", { class: "notes" }, `${r.rows.length} item(s) found${where}; ${r.skipped_headings} heading line(s) skipped. `, r.notes.join(" ")),
    h("div", { class: "table-wrap", style: "max-height:40vh" }, table(["", "BOQ no.", "Description", "Unit", ...(many ? ["Sheet, row"] : [])], r.rows.flatMap((row, i) => [...over(row, r.rows[i - 1]), h(
      "tr",
      {},
      h("td", {}, h("input", { type: "checkbox", checked: ticked.has(i), onchange: (e) => (e.target.checked ? ticked.add(i) : ticked.delete(i)) })),
      h(
        "td",
        {},
        itemNumber(row),
        have.has(String(row.code)) ? h("span", { class: "prov" }, " already in") : null,
        row.clash ? h("span", { class: "warn" }, " number used twice") : null,
      ),
      h("td", {}, row.description),
      h("td", {}, unitRead(row)),
      many ? h("td", { class: "muted" }, `${row.sheet}, ${row.row}`) : null,
    )]))),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: add }, "Add ticked items")),
  );
}

function aiBoq() {
  const out = h("div");
  const ask = async (e) => {
    e.target.disabled = true;
    const n = state.model.boq_items.length;
    out.replaceChildren(h("p", { class: "muted" }, `Asking about ${n} item(s)${n > 60 ? ` in ${Math.ceil(n / 60)} batches; this can take a minute or two` : ""}…`));
    try {
      await saveFirst();
      const r = await api("POST", projectUrl("/ai/boq"), {});
      const missing = r.asked - r.suggestions.length;
      out.replaceChildren(
        missing > 0 ? h("p", { class: "warn" }, `No suggestion came back for ${missing} of ${r.asked} item(s); set those by hand.`) : "",
        boqSuggestions(r.suggestions),
      );
    } catch (err) {
      out.replaceChildren(h("p", { class: "err" }, err.message));
    } finally {
      e.target.disabled = false;
    }
  };
  const blocked = aiBlocked();
  return panel(
    "Suggest calculators (AI)",
    h("p", { class: "hint" }, "Suggests the calculator, finish key, material and thickness of each BOQ item from its description. Sends item numbers, units and descriptions only. Nothing changes until you accept; accepted items keep a review note."),
    h("button", { onclick: ask, disabled: Boolean(blocked) }, "Suggest for all items"),
    blocked,
    out,
  );
}

function boqSuggestions(suggestions) {
  if (!suggestions.length) return h("p", { class: "muted" }, "No suggestions came back.");
  const byCode = new Map(state.model.boq_items.map((i) => [String(i.code), i]));
  // Items BuildMetric does not measure start unticked; ticking one removes it from the list
  // (it is measured elsewhere). A manual item would need measurement lines.
  const accepted = new Set(suggestions.filter((sg) => sg.calculator).map((sg) => sg.code));
  const apply = async () => {
    const m = state.model;
    for (const sg of suggestions) {
      const item = byCode.get(String(sg.code));
      if (!item || !accepted.has(sg.code)) continue;
      if (!sg.calculator) {
        m.boq_items.splice(m.boq_items.indexOf(item), 1);
        continue;
      }
      item.calculator = sg.calculator;
      if (sg.finish) item.finish = sg.finish;
      else delete item.finish;
      // Selectors of another calculator would make the item invalid.
      if (sg.calculator !== "brickwork") for (const k of ["material", "thickness_mm"]) delete item[k];
      if (sg.calculator !== "openings") for (const k of ["tags", "kinds", "frame_mm", "per_leaf"]) delete item[k];
      if (sg.material) item.material = sg.material;
      if (sg.thickness_mm) item.thickness_mm = sg.thickness_mm;
      if (sg.kinds && !item.tags) item.kinds = sg.kinds;
      addReviewNote(item, `Calculator chosen by AI: check that ${sg.calculator} measures this item`);
    }
    await saveWithReason(`AI calculator suggestions accepted for ${accepted.size} item(s)`);
    render();
  };
  return h(
    "div",
    {},
    h("div", { class: "table-wrap", style: "max-height:50vh" }, table(["", "BOQ no.", "Description", "Suggestion", "Confidence", "Reason"], suggestions.map((sg) => h(
      "tr",
      {},
      h("td", {}, h("input", { type: "checkbox", checked: accepted.has(sg.code), onchange: (e) => (e.target.checked ? accepted.add(sg.code) : accepted.delete(sg.code)) })),
      h("td", {}, sg.code),
      h("td", {}, byCode.get(String(sg.code))?.description ?? ""),
      h("td", {}, sg.calculator
        ? [h("strong", {}, calculatorLabel(sg.calculator)), sg.finish ? ` · finish ${sg.finish}` : "", sg.material ? ` · ${sg.material}` : "", sg.thickness_mm ? ` · ${sg.thickness_mm.join(", ")} mm` : "", sg.kinds ? ` · ${sg.kinds.join(", ")}` : ""]
        : h("span", { class: "muted" }, "BuildMetric has no calculator for it: it stays as not measured (tick to remove it from the list instead)")),
      h("td", { class: "num" }, pct(sg.confidence)),
      h("td", { class: "notes" }, sg.reason, sg.notes.length ? h("div", { class: "err" }, sg.notes.join(" ")) : null),
    )), { num: ["Confidence"] })),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: apply }, "Accept ticked suggestions"), h("span", { class: "prov" }, "AI_INFERRED until you accept")),
  );
}
