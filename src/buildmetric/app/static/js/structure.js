// Structure

import { wordList } from "./boq.js";
import { field, h, panel, setChildren } from "./dom.js";
import { render } from "./layout.js";
import { syncPickerOptions } from "./lines.js";
import { evidence, evidenceButton } from "./links.js";
import { showBars } from "./reinforcement.js";
import { changed } from "./saving.js";
import { state } from "./state.js";
import { editTable, freeId, levelOptions, noteCol, provCol } from "./tables.js";

// How an entry read from a drawing says so: a copy made here was not.
const DRAWN = ["CAD_GEOMETRY", "CAD_TEXT", "SCHEDULE_TABLE"];

export async function viewStructure() {
  const m = state.model;
  for (const key of ["footing_types", "footings", "column_types", "columns", "frame_beams", "slabs", "staircases", "extra_height_areas", "lintels"]) {
    m[key] = m[key] || [];
  }
  await evidence();
  const footingTagOpts = () => m.footing_types.map((t) => t.tag).filter(Boolean);
  const columnTagOpts = () => m.column_types.map((t) => t.tag).filter(Boolean);
  // The member's bar groups, in the Reinforcement tab (the last column: earlier ones keep their
  // places).
  const barsCol = {
    label: "Bars",
    type: "custom",
    help: "The bar groups of this member: open them in the Reinforcement tab",
    render: (row) => (row.id
      ? h("a", { class: "nowrap", title: "Open its bars in the Reinforcement tab", onclick: () => showBars({ member: row.id }) }, `Bars (${(m.bar_groups || []).filter((b) => b.member === row.id).length})`)
      : null),
  };
  const slabOpeningsCol = {
    label: "Openings",
    help: "Openings or cut-outs through the slab, e.g. 1000x800; Duct 600x600 x2",
    type: "long",
    width: 150,
    get: (sRow) => sRow.openings ?? null,
    show: (v) => (v || []).map((o) => `${o.description && o.description !== "Opening" ? `${o.description} ` : ""}${o.length_mm}x${o.breadth_mm}${o.count > 1 ? ` x${o.count}` : ""}`).join("; "),
    parse: (v) => {
      if (!v) return [];
      return v.split(/[;]+/).map((part) => {
        const mm = /^(?:(.*?)\s+)?(\d+)\s*[x×]\s*(\d+)(?:\s*[x×]\s*(\d+))?\s*$/i.exec(part.trim());
        if (!mm) return { description: part.trim() || "Opening", length_mm: null, breadth_mm: null };
        const op = { description: (mm[1] || "Opening").trim(), length_mm: Number(mm[2]), breadth_mm: Number(mm[3]) };
        if (mm[4]) op.count = Number(mm[4]);
        return op;
      });
    },
    set: (sRow, v) => {
      sRow.openings = v || [];
    },
  };
  const repeatCols = repeatColumnsPanel();
  let stairsTable = null;
  const stairParts = stairPartsPanel(() => stairsTable?.redraw?.());
  return [
    panel(
      "Footing types (schedule)",
      h("p", { class: "hint" }, "Sizes in mm. Clear Review note once you confirm a conflict between drawing and schedule. ◎ highlights the schedule row on the drawing."),
      editTable(m.footing_types, [
        evidenceButton((t) => t.tag),
        { label: "Tag", key: "tag", required: true, width: 70 },
        { label: "L (mm)", key: "length_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "B (mm)", key: "breadth_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Depth d (mm)", key: "depth_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Top L", key: "top_length_mm", type: "int", num: true, dropEmpty: true, width: 65, help: "Sloped footing top length" },
        { label: "Top B", key: "top_breadth_mm", type: "int", num: true, dropEmpty: true, width: 65, help: "Sloped footing top breadth" },
        { label: "Slope ht", key: "slope_height_mm", type: "int", num: true, dropEmpty: true, width: 65, help: "D - d vertical height of sloped top" },
        { label: "PCC thk", key: "pcc_thickness_mm", type: "int", num: true, dropEmpty: true, width: 65 },
        { label: "PCC proj", key: "pcc_projection_mm", type: "int", num: true, dropEmpty: true, width: 65 },
        { label: "Pedestal L", key: "pedestal_length_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Pedestal B", key: "pedestal_breadth_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Pedestal ht", key: "pedestal_height_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        noteCol,
        provCol,
      ], {
        newRow: () => ({ tag: null, length_mm: null, breadth_mm: null, depth_mm: null }),
        addLabel: "Add footing type",
        focus: (t) => t.tag,
        empty: "No footing types.",
      }),
    ),
    panel(
      "Footings",
      h("p", { class: "hint" }, "Group of footings of one type. Enter Excavation depth (mm) from ground to bottom of PCC bed; empty excavation depths surface as MISSING_INFO."),
      editTable(m.footings, [
        evidenceButton((f) => f.id),
        { label: "Id", key: "id", required: true, width: 110 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
        { label: "Type", key: "type", type: "select", options: footingTagOpts, required: true, width: 80 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "Excavation depth (mm)", key: "excavation_depth_mm", type: "int", num: true, dropEmpty: true, width: 95 },
        { label: "Label", key: "label", dropEmpty: true, width: 140 },
        noteCol,
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: freeId("FDN-F", m.footings), level: m.levels?.[0]?.id ?? null, type: null, count: 1 }),
        addLabel: "Add footing",
        focus: (f) => f.id,
        empty: "No footings.",
      }),
    ),
    panel(
      "Column types (schedule)",
      h("p", { class: "hint" }, "Fill Width × Depth for rectangular columns, OR Diameter for circular columns."),
      editTable(m.column_types, [
        evidenceButton((t) => t.tag),
        { label: "Tag", key: "tag", required: true, width: 85 },
        { label: "Width (mm)", key: "width_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Depth (mm)", key: "depth_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Diameter (mm)", key: "diameter_mm", type: "int", num: true, dropEmpty: true, width: 85 },
        noteCol,
        provCol,
      ], {
        newRow: () => ({ tag: null, width_mm: null, depth_mm: null }),
        addLabel: "Add column type",
        focus: (t) => t.tag,
        empty: "No column types.",
      }),
    ),
    panel(
      "Columns",
      h("p", { class: "hint" }, "Height defaults to the level's Storey height (Levels & heights tab). Slab thickness is subtracted when concrete.column_height is to_slab_soffit."),
      editTable(m.columns, [
        evidenceButton((c) => c.id),
        { label: "Id", key: "id", required: true, width: 110 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
        { label: "Type", key: "type", type: "select", options: columnTagOpts, required: true, width: 90 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "Height (mm)", key: "height_mm", type: "int", num: true, dropEmpty: true, placeholder: "level's", width: 80 },
        { label: "Slab thk (mm)", key: "slab_thickness_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Label", key: "label", dropEmpty: true, width: 140 },
        noteCol,
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: freeId("C", m.columns), level: m.levels?.[0]?.id ?? null, type: null, count: 1 }),
        addLabel: "Add column",
        focus: (c) => c.id,
        onChange: () => repeatCols.refresh(),
        empty: "No columns.",
      }),
    ),
    repeatCols,
    panel(
      "Frame beams",
      h("p", { class: "hint" }, "Clear span between columns, width b and overall depth D. Set On ground for plinth/tie beams, or Slab thk when rule measures beams/sides below slab."),
      editTable(m.frame_beams, [
        evidenceButton((b) => b.id),
        { label: "Id", key: "id", required: true, width: 110 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
        { label: "Description", key: "description", type: "long", required: true, width: 170 },
        { label: "L (mm)", key: "length_mm", type: "int", required: true, num: true, width: 75 },
        { label: "b (mm)", key: "width_mm", type: "int", num: true, dropEmpty: true, width: 65 },
        { label: "D (mm)", key: "depth_mm", type: "int", num: true, dropEmpty: true, width: 65 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "On ground", key: "on_ground", type: "checkbox" },
        { label: "Landing", key: "landing", type: "checkbox" },
        { label: "Slab thk (mm)", key: "slab_thickness_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        noteCol,
        { label: "Mark", key: "mark", dropEmpty: true, width: 60, help: "The beam's mark in the schedule (FB1): its bars are drafted from that row" },
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: freeId("FB", m.frame_beams), level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, count: 1, on_ground: false, landing: false }),
        addLabel: "Add beam",
        focus: (b) => b.id,
        empty: "No frame beams.",
      }),
    ),
    panel(
      "Slabs",
      h("p", { class: "hint" }, "Slab panels and projections (L × B × thickness). Openings above the rule set's threshold are deducted automatically; Free edge is measured in Rmt when thin enough."),
      editTable(m.slabs, [
        evidenceButton((sRow) => sRow.id),
        { label: "Id", key: "id", required: true, width: 110 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
        { label: "Description", key: "description", type: "long", required: true, width: 170 },
        { label: "L (mm)", key: "length_mm", type: "int", required: true, num: true, width: 75 },
        { label: "B (mm)", key: "breadth_mm", type: "int", required: true, num: true, width: 75 },
        { label: "Thk (mm)", key: "thickness_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        slabOpeningsCol,
        { label: "Free edge (mm)", key: "edge_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        noteCol,
        { label: "Mark", key: "mark", dropEmpty: true, width: 60, help: "The slab's mark in the schedule (S1): its bars are drafted from that row" },
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: freeId("S", m.slabs), level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, breadth_mm: null, count: 1, openings: [] }),
        addLabel: "Add slab",
        focus: (sRow) => sRow.id,
        empty: "No slabs.",
      }),
    ),
    panel(
      "Staircases",
      h("p", { class: "hint" }, "Flights, steps and landings in each staircase, measured on the level it starts from."),
      stairsTable = editTable(m.staircases, [
        { label: "Id", key: "id", required: true, width: 90 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
        { label: "Description", key: "description", type: "long", required: true, width: 170 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "Waist (mm)", key: "waist_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Parts", type: "readonly", get: (stRow) => `${(stRow.flights || []).length} flight(s), ${(stRow.landings || []).length} landing(s)` },
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: freeId("ST", m.staircases), level: m.levels?.[0]?.id ?? null, description: null, count: 1, waist_mm: null, flights: [], landings: [] }),
        addLabel: "Add staircase",
        focus: (stRow) => stRow.id,
        onChange: () => stairParts.refresh(),
        empty: "No staircases.",
      }),
    ),
    stairParts,
    panel(
      "Extra-height formwork areas",
      h("p", { class: "hint" }, "Areas propped higher than formwork.extra_height_above_mm (stages computed per formwork.extra_height_stage_mm)."),
      editTable(m.extra_height_areas, [
        { label: "Id", key: "id", required: true, width: 90 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
        { label: "Description", key: "description", type: "long", required: true, width: 170 },
        { label: "L (mm)", key: "length_mm", type: "int", required: true, num: true, width: 75 },
        { label: "B (mm)", key: "breadth_mm", type: "int", required: true, num: true, width: 75 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "Prop ht (mm)", key: "prop_height_mm", type: "int", num: true, dropEmpty: true, width: 85 },
        provCol,
      ], {
        newRow: () => ({ id: freeId("EH", m.extra_height_areas), level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, breadth_mm: null, count: 1 }),
        addLabel: "Add extra-height area",
        focus: (a) => a.id,
        empty: "No extra-height areas.",
      }),
    ),
    panel(
      "Lintels",
      h("p", { class: "hint" }, "Lintels over openings chosen by opening tags or kinds, with explicit depth and side bearing."),
      editTable(m.lintels, [
        { label: "Tags", key: "tags", parse: wordList, dropEmpty: true, width: 120 },
        { label: "Kinds", key: "kinds", parse: (v) => wordList(v.toLowerCase()), dropEmpty: true, width: 120 },
        { label: "Depth (mm)", key: "depth_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Bearing (mm)", key: "bearing_mm", type: "int", num: true, dropEmpty: true, width: 80 },
      ], {
        newRow: () => ({ tags: null, kinds: ["door", "window"], depth_mm: null, bearing_mm: null }),
        addLabel: "Add lintel rule",
        empty: "No lintel rules.",
      }),
    ),
  ];
}

function repeatColumnsPanel() {
  const m = state.model;
  const from = h("select");
  const selectedTargets = new Set();
  const replace = h("input", { type: "checkbox" });
  const msg = h("span", { class: "muted" }, state.structNotice || "");
  state.structNotice = null;
  const boxes = h("div", { class: "row" });
  let lastKey = null;
  const refreshTargets = () => {
    const allLevels = (m.levels || []).map((l) => l.id);
    const src = from.value;
    const targets = allLevels.filter((lv) => lv !== src);
    for (const lv of [...selectedTargets]) {
      if (!targets.includes(lv)) selectedTargets.delete(lv);
    }
    setChildren(
      boxes,
      ...targets.map((lv) => h("label", {}, h("input", {
        type: "checkbox",
        checked: selectedTargets.has(lv),
        onchange: (e) => (e.target.checked ? selectedTargets.add(lv) : selectedTargets.delete(lv)),
      }), ` ${lv}`)),
    );
  };
  from.addEventListener("change", refreshTargets);
  const run = () => {
    const src = from.value;
    if (!src || !selectedTargets.size) {
      msg.textContent = "Pick source and target level(s) first.";
      return;
    }
    const sourceCols = m.columns.filter((c) => c.level === src);
    const taken = new Set(m.columns.map((c) => c.id));
    let copied = 0;
    for (const target of selectedTargets) {
      if (replace.checked) {
        m.columns = m.columns.filter((c) => c.level !== target);
        for (const id of [...taken]) if (id.startsWith(`${target}-`)) taken.delete(id);
      }
      for (const c of sourceCols) {
        const baseType = String(c.type || "").split("-")[0];
        const scopedType = m.column_types.some((t) => t.tag === `${baseType}-${target}`) ? `${baseType}-${target}` : c.type;
        let cand = `${target}-${scopedType}`;
        let idx = 2;
        while (taken.has(cand)) { cand = `${target}-${scopedType}-${idx}`; idx += 1; }
        taken.add(cand);
        const clone = { ...structuredClone(c), id: cand, level: target, type: scopedType };
        clone.copy_of = c.id;
        delete clone.as_read; // read on its own level's drawing, not on this one's
        if (DRAWN.includes(clone.provenance)) clone.provenance = "USER_INPUT";
        m.columns.push(clone);
        copied += 1;
      }
    }
    state.structNotice = `Copied ${copied} column row(s).`;
    changed();
    render();
  };
  const btn = h("button", { onclick: run }, "Repeat columns");
  const refresh = () => {
    const colLevels = [...new Set((m.columns || []).map((c) => c.level).filter(Boolean))];
    const allLevels = (m.levels || []).map((l) => l.id);
    const key = `${colLevels.map((lv) => `${lv}:${m.columns.filter((c) => c.level === lv).length}`).join("|")}//${allLevels.join(",")}`;
    if (key === lastKey) return;
    lastKey = key;
    const prev = from.value;
    setChildren(
      from,
      colLevels.length
        ? colLevels.map((lv) => h("option", { value: lv }, `${lv} (${m.columns.filter((c) => c.level === lv).length})`))
        : [h("option", { value: "" }, "No columns yet")],
    );
    if (colLevels.includes(prev)) from.value = prev;
    refreshTargets();
    btn.disabled = !colLevels.length || allLevels.length < 2;
  };
  refresh();
  const root = panel(
    "Repeat columns to levels…",
    h("p", { class: "hint" }, "A column layout applies to one storey at a time. Copy a storey's columns explicitly onto upper storeys here; column types scoped by storey (e.g. C1-FF) are matched when present."),
    h("div", { class: "row" }, field("From level", from), field("To level(s)", boxes), h("label", {}, replace, " Replace target level(s)"), btn, msg),
  );
  root.refresh = refresh;
  return root;
}

function stairPartsPanel(onPartsChange) {
  const m = state.model;
  const picker = h("select");
  const holder = h("div");
  let shownStair = null;
  const show = () => {
    const stairs = m.staircases || [];
    const stRow = stairs[Number(picker.value) || 0] || null;
    shownStair = stRow;
    if (!stRow) return setChildren(holder);
    stRow.flights = stRow.flights || [];
    stRow.landings = stRow.landings || [];
    setChildren(
      holder,
      h("h3", {}, "Flights"),
      editTable(stRow.flights, [
        { label: "Description", key: "description", width: 120 },
        { label: "Count", key: "count", type: "int", num: true, required: true, width: 50 },
        { label: "Width (mm)", key: "width_mm", type: "int", num: true, required: true, width: 70 },
        { label: "Inclined L", key: "inclined_length_mm", type: "int", num: true, dropEmpty: true, width: 75 },
        { label: "Going", key: "going_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Rise", key: "rise_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Steps", key: "steps", type: "int", num: true, width: 50 },
        { label: "Tread", key: "tread_mm", type: "int", num: true, dropEmpty: true, width: 65 },
        { label: "Riser", key: "riser_mm", type: "int", num: true, dropEmpty: true, width: 65 },
        { label: "Side edges", key: "side_edges", type: "int", num: true, width: 65 },
      ], {
        newRow: () => ({ description: "Flight", count: 1, width_mm: 1200, steps: 0, side_edges: 0 }),
        addLabel: "Add flight",
        onChange: () => onPartsChange?.(),
        empty: "No flights.",
      }),
      h("h3", {}, "Landings"),
      editTable(stRow.landings, [
        { label: "Description", key: "description", width: 120 },
        { label: "Count", key: "count", type: "int", num: true, required: true, width: 50 },
        { label: "L (mm)", key: "length_mm", type: "int", num: true, required: true, width: 70 },
        { label: "B (mm)", key: "breadth_mm", type: "int", num: true, required: true, width: 70 },
        { label: "Thk (mm)", key: "thickness_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Edge (mm)", key: "edge_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "On ground", key: "on_ground", type: "checkbox" },
      ], {
        newRow: () => ({ description: "Landing", count: 1, length_mm: 2400, breadth_mm: 1200, on_ground: false }),
        addLabel: "Add landing",
        onChange: () => onPartsChange?.(),
        empty: "No landings.",
      }),
    );
  };
  picker.addEventListener("change", show);
  const root = panel("Staircase flights and landings", h("div", { class: "row" }, field("Staircase", picker)), holder);
  const refresh = () => {
    const stairs = m.staircases || [];
    root.hidden = !stairs.length;
    syncPickerOptions(picker, stairs, (stRow) => `${stRow.id} · ${stRow.level} · ${stRow.description || "?"}`);
    const selected = stairs[Number(picker.value) || 0] || null;
    if (selected !== shownStair || !stairs.length) show();
  };
  refresh();
  root.refresh = refresh;
  return root;
}
