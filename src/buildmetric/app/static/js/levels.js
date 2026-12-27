// The levels (floors) and their heights: a level renamed or deleted with everything on it.

import { allowed, api, projectUrl } from "./api.js";
import { ON_LEVEL } from "./constants.js";
import { h, panel } from "./dom.js";
import { render } from "./layout.js";
import { appliedLevels } from "./links.js";
import { ask, toast, toastError } from "./messages.js";
import { repeatFloorPanel } from "./repeat.js";
import { changed, saveFirst, saveWithReason, takeModel } from "./saving.js";
import { state } from "./state.js";
import { editTable, freeId, noteCol } from "./tables.js";

export function viewLevels() {
  const m = state.model;
  m.levels = m.levels || [];
  const again = repeatFloorPanel();
  return [panel(
    "Levels",
    h("p", { class: "hint" }, "Each floor (and the foundation) of the building, with the heights everything on it is measured by unless its own row says otherwise. Every room, wall, opening and column belongs to one level: applying a drawing adds its level here, without the heights a plan does not show. Another id typed for a level goes to everything on it, after asking."),
    editTable(m.levels, [
      { label: "Id", key: "id", type: "custom", render: idCell, width: 70, help: "Short, as it heads the workbook's columns: GF, 1F. Everything on the level is renamed with it" },
      { label: "Name", key: "name", required: true, width: 160 },
      { label: "Plaster height (mm)", key: "plaster_height_mm", type: "int", num: true, help: "Of the walls plastered and painted inside: floor to slab soffit" },
      { label: "Brick height (mm)", key: "brick_height_mm", type: "int", num: true, help: "Of the brickwork: floor to beam bottom" },
      { label: "External height (mm)", key: "external_height_mm", type: "int", num: true, dropEmpty: true, help: "Of the outside faces: floor to floor; for the top level, to the top of the parapet" },
      { label: "Storey height (mm)", key: "storey_height_mm", type: "int", num: true, dropEmpty: true, help: "Of the columns: floor to floor (a column's own height overrides it)" },
      { label: "On it", key: "on_it", type: "custom", render: onItCell, width: 60, help: "How many rooms, openings, walls and other entries are on the level" },
      noteCol,
    ], {
      newRow: () => ({ id: freeId("L", m.levels), name: null, plaster_height_mm: null, brick_height_mm: null }),
      addLabel: "Add level",
      beforeRemove: deleteFloor,
      onChange: () => again.refresh(),
      focus: (l) => l.id,
      empty: "No level yet: add one for each floor (for example GF, Ground floor), or apply a floor plan to a level on the Drawings tab.",
    }),
    h("ul", { class: "hint heights" },
      h("li", {}, h("strong", {}, "Plaster height"), ": the walls plastered and painted inside, floor to slab soffit. A room can have its own."),
      h("li", {}, h("strong", {}, "Brick height"), ": the brickwork, floor to beam bottom. A wall can have its own."),
      h("li", {}, h("strong", {}, "External height"), ": the outside faces, floor to floor; for the top level, to the top of the parapet. A face can have its own."),
      h("li", {}, h("strong", {}, "Storey height"), ": the columns, floor to floor. A column can have its own.")),
  ), again];
}

// -- what is on a level ----------------------------------------------------------------------------

// The entries on a level, by list. A ceiling beam is on the level of its room.
export function onLevel(id) {
  const m = state.model;
  const rooms = new Set((m.rooms || []).filter((r) => r.level === id).map((r) => r.id));
  return Object.fromEntries(Object.keys(ON_LEVEL).map((key) => [
    key,
    (m[key] || []).filter((e) => (key === "beams" ? rooms.has(e.room) : e.level === id)),
  ]));
}

export const tally = (found) => Object.values(found).reduce((n, list) => n + list.length, 0);
export const counted = (n, [one, many]) => `${n} ${n === 1 ? one : many}`;
const ENTRY = ["entry", "entries"];

function inWords(found) {
  const parts = Object.keys(ON_LEVEL).filter((key) => found[key].length).map((key) => counted(found[key].length, ON_LEVEL[key]));
  return parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts.join("");
}

// The BOQ items that name a level: in their choice of levels, or by a line typed on it.
const itemsNaming = (id) => (state.model.boq_items || []).filter((item) => (item.levels || []).includes(id)
  || [...(item.extra_lines || []), ...(item.derived || [])].some((ln) => ln.level === id));

const onDrawings = (id) => (state.meta.drawings || []).some((d) => appliedLevels(d).includes(id)
  || [d.applied, ...Object.values(d.applied_also || {})].some((record) => record?.columns_level === id));

function onItCell(row) {
  const found = onLevel(row.id);
  const n = row.id ? tally(found) : 0;
  return h("span", { class: "prov", title: n ? inWords(found) : "Nothing is on this level yet" }, n ? `${n} ${n === 1 ? "entry" : "entries"}` : "nothing yet");
}

// -- renaming --------------------------------------------------------------------------------------

function idCell(row) {
  const el = h("input", { value: row.id ?? "", "data-col": "id", onchange: () => setId(row, el) });
  if (!row.id) el.classList.add("bad");
  return el;
}

// Why an id cannot be a level's, before anything is asked of the server (which checks it again).
function idProblem(id, row) {
  if (!id) return "A level needs an id, for example GF or 1F.";
  if (!/^[A-Za-z0-9_.-]{1,40}$/.test(id)) return `"${id}" cannot be a level's id: use letters, digits, "-", "_" and "." (the name can be anything).`;
  const other = state.model.levels.find((l) => l !== row && String(l.id ?? "").toLowerCase() === id.toLowerCase());
  return other ? `${other.id} is already the id of another level (${other.name || "no name"}).` : null;
}

async function setId(row, el) {
  const [old, id] = [row.id, el.value.trim()];
  const back = () => { el.value = old ?? ""; };
  if (id === (old ?? "")) return back();
  const problem = idProblem(id, row);
  if (problem) {
    toast(problem);
    return back();
  }
  const shared = state.model.levels.some((l) => l !== row && l.id === old);
  // Nothing names it (a level just added), or what does may be another level's of the same id.
  if (!old || shared || !(tally(onLevel(old)) || itemsNaming(old).length || onDrawings(old))) {
    row.id = id;
    el.value = id;
    el.classList.remove("bad");
    return changed();
  }
  if (!allowed("project.edit")) {
    changed(); // says that the role cannot
    return back();
  }
  const pid = state.pid;
  try {
    await saveFirst();
    const what = await api("POST", projectUrl("/levels/rename"), { level: old, to: id });
    el.focus(); // the question stands in the level's own cell
    if (!(await ask(what.text, { yes: `Rename to ${id}`, no: `Keep ${old}` }))) return back();
    await saveFirst();
    const r = await api("POST", projectUrl("/levels/rename"), { level: old, to: id, apply: true, version: state.version });
    if (!(await takeModel(r, pid))) return;
    state.evidence = null;
    render();
    toast(`${old} is ${id} now, with everything on it. Undo last change takes it back.`, "info");
  } catch (e) {
    back();
    toastError(e.message);
  }
}

// -- deleting --------------------------------------------------------------------------------------

// A level's row deleted: with everything on it, once a person said so. True: the table takes the
// row out (nothing was on it); false: it is done here, or not at all.
async function deleteFloor(row) {
  const { model: m, pid } = state;
  const found = onLevel(row.id);
  const [n, items] = [tally(found), itemsNaming(row.id)];
  if (!row.id || (!n && !items.length) || m.levels.some((l) => l !== row && l.id === row.id)) return true;
  const all = n ? ` with the ${counted(n, ENTRY)} on it` : "";
  const naming = items.length ? ` BOQ item${items.length === 1 ? "" : "s"} ${items.map((i) => i.code).join(", ")} no longer measure${items.length === 1 ? "s" : ""} it: lines typed on it go too.` : "";
  const question = `Delete ${row.id}${all}${n ? ` (${inWords(found)})` : ""}?${naming} Undo last change brings it back.`;
  if (!(await ask(question, { yes: "Delete the level", danger: true })) || state.pid !== pid || state.model !== m) return false;
  for (const [key, entries] of Object.entries(found)) if (entries.length) m[key] = m[key].filter((e) => !entries.includes(e));
  for (const item of items) {
    for (const key of ["extra_lines", "derived"]) if (item[key]) item[key] = item[key].filter((ln) => ln.level !== row.id);
    // An item measured on this level only keeps naming it: without a level it would measure all.
    if (item.levels?.length > 1) item.levels = item.levels.filter((id) => id !== row.id);
  }
  m.levels.splice(m.levels.indexOf(row), 1);
  const saved = await saveWithReason(`level ${row.id} deleted${all}`);
  render();
  if (saved) toast(`${row.id} is deleted${all}. Undo last change brings it back.`, "info");
  return false;
}
