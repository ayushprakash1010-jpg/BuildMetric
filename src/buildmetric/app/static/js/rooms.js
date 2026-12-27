// Rooms

import { addReviewNote, aiBlocked } from "./ai.js";
import { allowed, api, projectUrl } from "./api.js";
import { calculatorLabel, ROOM_CALCULATORS } from "./constants.js";
import { datalist, field, h, natural, panel, pct, setChildren, table } from "./dom.js";
import { render } from "./layout.js";
import { roomLinesPanel } from "./lines.js";
import { evidence, evidenceButton, heightsLink, levelsFirst } from "./links.js";
import { toast, toastError } from "./messages.js";
import { reloadProject } from "./router.js";
import { changed, saveFirst, saveWithReason } from "./saving.js";
import { state } from "./state.js";
import { editTable, finishKeys, freeId, levelOptions, noteCol, provCol } from "./tables.js";

export async function viewRooms() {
  const m = state.model;
  m.rooms = m.rooms || [];
  await evidence();
  const finishCols = ROOM_CALCULATORS.map((calc) => ({
    key: calc,
    label: calc.replace("_", " "),
    help: `Finish key measured by a ${calculatorLabel(calc)} BOQ item`,
    list: `fin-${calc}`,
    width: 72,
    get: (r) => r.finishes?.[calc] ?? null,
    set: (r, v) => {
      r.finishes = r.finishes || {};
      if (v === null) delete r.finishes[calc];
      else r.finishes[calc] = v;
    },
  }));
  const cutouts = {
    label: "Cut-outs",
    help: "Parts of L × B that are not floor, e.g. 3000x2000; 600x300 (deducted from floor and ceiling)",
    detail: true,
    placeholder: "none",
    width: 220,
    get: (r) => r.cutouts ?? null,
    show: (v) => (v || []).map((c) => `${c.length_mm}x${c.breadth_mm}${c.count > 1 ? ` x${c.count}` : ""}`).join("; "),
    parse: (v) => {
      if (!v) return null;
      return v.split(/[;]+/).map((part) => {
        const mm = /^\s*(\d+)\s*[x×]\s*(\d+)(?:\s*[x×]\s*(\d+))?\s*$/i.exec(part);
        if (!mm) return { length_mm: part.trim(), breadth_mm: null };
        const cut = { length_mm: Number(mm[1]), breadth_mm: Number(mm[2]) };
        if (mm[3]) cut.count = Number(mm[3]);
        return cut;
      });
    },
    set: (r, v) => {
      if (v === null) delete r.cutouts;
      else r.cutouts = v;
    },
  };
  const roomLines = roomLinesPanel();
  const bulk = bulkFinishes();
  const grid = finishGrid();
  return [
    panel(
      "Rooms",
      h("p", { class: "hint" }, "One row per group of identical rooms (Count). Finishes link a room to BOQ items: a room with flooring = vitrified is measured by the flooring item whose finish is vitrified. A room with no finishes is not measured. ◎ shows where the room was read. The height of its walls is the level's plaster height (", heightsLink(), ") unless its own Plaster ht (More) says otherwise."),
      levelsFirst(),
      ROOM_CALCULATORS.map((c) => datalist(`fin-${c}`, finishKeys(c))),
      editTable(m.rooms, [
        evidenceButton((r) => r.id),
        { label: "Id", key: "id", required: true, width: 182 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 58 },
        { label: "Name", key: "name", required: true, width: 92 },
        { label: "L (mm)", key: "length_mm", type: "int", required: true, num: true, width: 54 },
        { label: "B (mm)", key: "breadth_mm", type: "int", required: true, num: true, width: 54 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 44 },
        ...finishCols,
        { label: "Plaster ht", key: "plaster_height_mm", type: "int", detail: true, placeholder: "level's", help: "Overrides the level's plaster height", width: 130 },
        { label: "Skirting ht", key: "skirting_height_mm", type: "int", detail: true, placeholder: "rule set's", width: 130 },
        { label: "Dado ht", key: "dado_height_mm", type: "int", detail: true, placeholder: "rule set's", width: 130 },
        cutouts,
        { label: "Wall lengths", key: "wall_lengths_mm", type: "intlist", detail: true, dropEmpty: true, placeholder: "2 × (L + B)", width: 260, help: "For non-rectangular rooms: each wall face length (replaces 2 × (L + B))" },
        { ...noteCol, detail: true, width: 380 },
        provCol,
      ], {
        newRow: () => ({ id: freeId("R", m.rooms), level: m.levels?.[0]?.id ?? null, name: null, length_mm: null, breadth_mm: null, count: 1, finishes: {} }),
        addLabel: "Add room",
        paste: { what: "rooms" },
        focus: (r) => r.id,
        onChange: () => {
          roomLines.refresh();
          bulk.refresh();
          grid.refresh();
        },
      }),
    ),
    grid,
    beamsPanel(),
    roomLines,
    bulk,
  ];
}

function beamsPanel() {
  const m = state.model;
  m.beams = m.beams || [];
  const rooms = () => (m.rooms || []).map((r) => [r.id, `${r.id} (${r.name ?? "?"})`]);
  return panel(
    "Beams below the slab",
    h("p", { class: "hint" }, "Beams that drop below the slab inside a room, from the structural drawings. Where the rule set says so, their sides are measured with the room's ceiling plaster: Nos = sides × beams × rooms of the row, length × depth below the slab (their soffits are inside the room's L × B already). A beam along a wall face has 1 side exposed."),
    editTable(m.beams, [
      { label: "Id", key: "id", required: true, width: 70 },
      { label: "Room", key: "room", type: "select", options: rooms, required: true, width: 200 },
      { label: "Description", key: "description", placeholder: "Beam", dropEmpty: true, width: 140 },
      { label: "Length (mm)", key: "length_mm", type: "int", required: true, num: true, width: 80, help: "Clear length between the walls it spans" },
      { label: "Depth below slab (mm)", key: "depth_mm", type: "int", required: true, num: true, width: 90 },
      { label: "Sides", key: "sides", type: "int", num: true, dropEmpty: true, placeholder: "2", width: 50, help: "Exposed sides: 2, or 1 for a beam flush with a wall face" },
      { label: "Count", key: "count", type: "int", num: true, dropEmpty: true, placeholder: "1", width: 50, help: "Beams like this in each room of the row" },
      provCol,
    ], {
      newRow: () => ({ id: freeId("B", m.beams), room: null, length_mm: null, depth_mm: null }),
      addLabel: "Add beam",
      focus: (b) => b.id,
      empty: "No beams.",
    }),
  );
}

function bulkFinishes() {
  const m = state.model;
  const name = h("select");
  const calc = h("select", {}, ROOM_CALCULATORS.map((c) => h("option", { value: c }, c.replace(/_/g, " "))));
  if (state.bulkFinishCalc && ROOM_CALCULATORS.includes(state.bulkFinishCalc)) calc.value = state.bulkFinishCalc;
  const key = h("input", { list: `fin-${calc.value}`, placeholder: "finish key", style: "width:140px" });
  name.addEventListener("change", () => { state.bulkFinishName = name.value; });
  calc.addEventListener("change", () => {
    state.bulkFinishCalc = calc.value;
    key.setAttribute("list", `fin-${calc.value}`);
  });
  const applyAll = () => {
    const rooms = m.rooms.filter((r) => r.name === name.value);
    if (!rooms.length) return;
    state.bulkFinishName = name.value;
    state.bulkFinishCalc = calc.value;
    for (const r of rooms) {
      r.finishes = r.finishes || {};
      if (key.value.trim()) r.finishes[calc.value] = key.value.trim();
      else delete r.finishes[calc.value];
    }
    changed();
    render();
  };
  const applyBtn = h("button", { onclick: applyAll }, "Apply");
  const refresh = () => {
    const names = [...new Set((m.rooms || []).map((r) => r.name).filter(Boolean))].sort(natural);
    const prev = name.value || state.bulkFinishName;
    setChildren(name, names.map((n) => h("option", { value: n }, `${n} (${m.rooms.filter((r) => r.name === n).length})`)));
    if (names.includes(prev)) name.value = prev;
    state.bulkFinishName = name.value || null;
    applyBtn.disabled = !names.length;
  };
  refresh();
  const root = panel(
    "Set a finish for every room of one name",
    h("div", { class: "row" }, field("Room name", name), field("Calculator", calc), field("Finish key (empty clears it)", key), applyBtn),
  );
  root.refresh = refresh;
  return root;
}

// The finish grid: a row for each room name, a column for each finish kind. A cell shows the
// finish every room of that name has; where they have none, what the consultant memory proposes
// (from GET .../memory, nothing sent) or else what the AI suggested when asked, in grey. A
// column's grey cells are accepted together: memory's by the server (only where a room has no
// value), the AI's here (only where empty); both keep a review note. A value a room has is never
// replaced by a proposal; a person changes it by choosing another in its cell.
const AI_FINISH_NOTE = "Finishes suggested by AI from the room's name: check them";

function finishGrid() {
  const root = panel("Finishes by room name");
  const body = h("div");
  let recalls = null; // the memory's proposals for rooms (null: not loaded yet)
  let busy = false;
  const ai = () => (state.finishAi?.pid === state.pid ? state.finishAi.suggestions : []);
  const groups = () => {
    const by = new Map();
    for (const r of state.model.rooms || []) {
      if (!r.name) continue;
      if (!by.has(r.name)) by.set(r.name, []);
      by.get(r.name).push(r);
    }
    return [...by.entries()].sort((a, b) => natural(a[0], b[0]));
  };
  // What is proposed for one cell: memory first, then the AI's.
  const proposal = (name, rooms, calc) => {
    const ids = new Set(rooms.map((r) => r.id));
    const mem = (recalls || []).find((x) => x.kind === "room" && x.status === "proposed" && x.value?.field === `finishes.${calc}` && x.targets.some((t) => ids.has(t)));
    if (mem) return { from: "memory", value: String(mem.value.value), key: mem.key };
    const sug = ai().find((x) => x.name === name && x.finishes?.[calc]);
    return sug ? { from: "AI", value: sug.finishes[calc] } : null;
  };
  const setAll = (rooms, calc, value) => {
    for (const r of rooms) {
      r.finishes = r.finishes || {};
      if (value) r.finishes[calc] = value;
      else delete r.finishes[calc];
    }
    changed();
    render();
  };
  const acceptColumn = async (calc) => {
    if (busy) return;
    busy = true;
    try {
      await saveFirst();
      const cells = groups().map(([name, rooms]) => [name, rooms, proposal(name, rooms, calc)]).filter(([, rooms, p]) => p && rooms.every((r) => !r.finishes?.[calc]));
      const keys = cells.filter(([, , p]) => p.from === "memory").map(([, , p]) => p.key);
      let n = 0;
      if (keys.length) {
        const r = await api("POST", projectUrl("/memory/decide"), { keys, accept: true });
        n += r.done?.accepted?.length ?? 0;
        if (!(await reloadProject())) return; // left meanwhile: never into another project's rooms
      }
      const byAi = cells.filter(([, , p]) => p.from === "AI");
      if (byAi.length) {
        for (const [name, , p] of byAi) {
          for (const room of state.model.rooms.filter((x) => x.name === name)) {
            if (room.finishes?.[calc]) continue; // set meanwhile: never replaced
            room.finishes = { ...(room.finishes || {}), [calc]: p.value };
            addReviewNote(room, AI_FINISH_NOTE);
          }
          n += 1;
        }
        if (!(await saveWithReason(`AI finish suggestions accepted: ${calc} for ${byAi.length} room name(s)`))) return;
      }
      toast(`${calc.replace(/_/g, " ")}: ${n} proposal(s) accepted, each with a review note.`, "info");
      render();
    } catch (e) {
      toastError(e.message);
    } finally {
      busy = false;
    }
  };
  const askAi = async (e) => {
    e.target.disabled = true;
    try {
      await saveFirst();
      const r = await api("POST", projectUrl("/ai/finishes"));
      state.finishAi = { pid: state.pid, suggestions: r.suggestions };
      if (!r.suggestions.length) toast("The AI suggested nothing: give BOQ items a calculator and finish key first.", "info");
      draw();
    } catch (err) {
      toastError(err.message);
    } finally {
      e.target.disabled = false;
    }
  };
  const draw = () => {
    const rows = groups();
    if (!rows.length) return setChildren(body, h("p", { class: "muted" }, "No named rooms yet: name the rooms (or apply a drawing whose rooms are named) first."));
    const mayEdit = allowed("project.edit");
    const head = ROOM_CALCULATORS.map((calc) => {
      const open = rows.filter(([name, rooms]) => rooms.every((r) => !r.finishes?.[calc]) && proposal(name, rooms, calc)).length;
      return h(
        "th",
        { "data-calc": calc },
        calc.replace(/_/g, " "),
        open && mayEdit ? h("div", {}, h("button", { class: "small", "data-accept": calc, title: "Accept the grey proposals of this column (each room keeps a review note)", onclick: () => acceptColumn(calc) }, `Accept ${open}`)) : null,
      );
    });
    const cell = (name, rooms, calc) => {
      const have = [...new Set(rooms.map((r) => r.finishes?.[calc] || ""))];
      const p = proposal(name, rooms, calc);
      const keys = [...new Set([...finishKeys(calc), ...have.filter(Boolean)])].sort(natural);
      const mixed = have.length > 1;
      const select = h(
        "select",
        { "aria-label": `${calc.replace(/_/g, " ")} of ${name}`, disabled: !mayEdit, onchange: (e) => setAll(rooms, calc, e.target.value) },
        mixed ? h("option", { value: "", selected: true, disabled: true }, "(mixed)") : null,
        h("option", { value: "" }, "—"),
        keys.map((k) => h("option", { value: k, selected: !mixed && have[0] === k }, k)),
      );
      return h(
        "td",
        { "data-calc": calc },
        select,
        mixed ? h("span", { class: "mixed" }, `mixed: ${have.map((x) => x || "none").join(", ")}`) : null,
        p && !have[0] && !mixed ? h("span", { class: "proposed", title: `Proposed by the ${p.from === "memory" ? "consultant memory" : "AI"}: not set until accepted` }, `${p.from}: ${p.value}`) : null,
        p && have[0] && !mixed && have[0] !== p.value ? h("span", { class: "proposed differs", title: "Proposed otherwise: the value set stays" }, `${p.from} says ${p.value}`) : null,
      );
    };
    const blocked = aiBlocked();
    setChildren(
      body,
      h("p", { class: "hint" }, "Each row is every room of one name; choosing a finish sets it for all of them. Grey is proposed, not set: by the consultant memory (chosen on the Prepare tab; nothing is sent) or by the AI when you ask. Accept a column's grey cells together: each room keeps a review note, and a finish a room has is never replaced."),
      h("div", { class: "table-wrap" }, table(["Room name", ...head], rows.map(([name, rooms]) => h("tr", { "data-room": name }, h("td", {}, h("strong", {}, name), h("span", { class: "muted" }, ` × ${rooms.length}`)), ...ROOM_CALCULATORS.map((calc) => cell(name, rooms, calc)))), { class: "finish-grid" })),
      h("div", { class: "row", style: "margin-top:8px" },
        blocked ? null : h("button", { disabled: !allowed("project.ai"), onclick: askAi, title: "Sends the room names and the BOQ items' finish keys and descriptions (one request)" }, ai().length ? "Ask the AI again" : "Ask the AI for the empty cells"),
        blocked),
    );
  };
  root.append(body);
  root.refresh = draw;
  draw();
  api("GET", projectUrl("/memory"))
    .then((r) => {
      recalls = r.recalls || [];
      if (root.isConnected) draw();
    })
    .catch(() => {
      recalls = [];
    });
  return root;
}

export function aiFinishes(opts = {}) {
  const out = h("div");
  const ask = async (e) => {
    e.target.disabled = true;
    out.replaceChildren(h("p", { class: "muted" }, "Asking…"));
    try {
      await saveFirst();
      const r = await api("POST", projectUrl("/ai/finishes"));
      out.replaceChildren(finishSuggestions(r.suggestions, opts));
    } catch (err) {
      out.replaceChildren(h("p", { class: "err" }, err.message));
    } finally {
      e.target.disabled = false;
    }
  };
  const blocked = aiBlocked();
  return panel(
    opts.title || "Suggest finishes (AI)",
    h("p", { class: "hint" }, "Suggests a finish of each kind for each room name, from the BOQ items that have finish keys. Sends the room names and those item descriptions only. Nothing changes until you accept; accepted rooms keep a review note."),
    h("button", { onclick: ask, disabled: Boolean(blocked) }, "Suggest finishes"),
    blocked,
    out,
  );
}

function finishSuggestions(suggestions, opts = {}) {
  if (!suggestions.length) return h("p", { class: "muted" }, "No suggestions. Give BOQ items a calculator and finish key first.");
  const accepted = new Set(suggestions.map((_, i) => i));
  const apply = async () => {
    let n = 0;
    for (const i of accepted) {
      const sug = suggestions[i];
      for (const r of state.model.rooms.filter((x) => x.name === sug.name)) {
        // A finish the room has (a person's, or accepted before) is never replaced.
        const empty = Object.entries(sug.finishes).filter(([calc, key]) => key && !r.finishes?.[calc]);
        if (!empty.length) continue;
        r.finishes = { ...(r.finishes || {}), ...Object.fromEntries(empty) };
        addReviewNote(r, "Finishes suggested by AI from the room's name: check them");
        n += 1;
      }
    }
    await saveWithReason(`AI finish suggestions accepted for ${n} room group(s)`);
    if (opts.onApplied) await opts.onApplied(n);
    else render();
  };
  return h(
    "div",
    {},
    table(["", "Room name", "Finishes", "Confidence", "Reason"], suggestions.map((sug, i) => h(
      "tr",
      {},
      h("td", {}, h("input", { type: "checkbox", checked: true, onchange: (e) => (e.target.checked ? accepted.add(i) : accepted.delete(i)) })),
      h("td", {}, sug.name),
      h("td", {}, Object.entries(sug.finishes).map(([k, v]) => `${k}: ${v}`).join(", ") || h("span", { class: "muted" }, "none")),
      h("td", { class: "num" }, pct(sug.confidence)),
      h("td", { class: "notes" }, sug.reason, " ", h("span", { class: "prov" }, sug.provenance)),
    )), { num: ["Confidence"] }),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", disabled: !allowed("project.edit"), onclick: apply }, "Accept ticked suggestions")),
  );
}
