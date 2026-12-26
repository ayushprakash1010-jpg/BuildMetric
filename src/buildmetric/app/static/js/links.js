// Evidence: where on which drawing a model entry was read

import { api, projectUrl } from "./api.js";
import { h } from "./dom.js";
import { render } from "./layout.js";
import { toast } from "./messages.js";
import { go } from "./router.js";
import { state } from "./state.js";

export async function evidence() {
  if (!state.evidence) state.evidence = await api("GET", projectUrl("/evidence"));
  return state.evidence;
}

export async function showOnDrawing(ids) {
  const ev = await evidence();
  const found = [ids].flat().map((id) => ev[id]).filter(Boolean);
  if (!found.length) return toast("This entry was not read from a drawing.");
  const drawing = found[0].drawing;
  state.focus = found.filter((f) => f.drawing === drawing).flatMap((f) => f.boxes);
  state.pick = [ids].flat().filter((id) => ev[id]?.drawing === drawing);
  if (state.tab === "drawings" && state.drawingId === drawing) render();
  else go("drawings", drawing);
}

// Model entries read at these boxes of a drawing (the box of a room, wall, opening or outline).
// The levels a drawing is applied to, in the model's order of levels.
export function appliedLevels(d) {
  const levels = [d.applied?.level || d.level, ...Object.keys(d.applied_also || {})].filter(Boolean);
  const order = (state.model.levels || []).map((l) => l.id);
  const at = (x) => (order.includes(x) ? order.indexOf(x) : order.length);
  return [...new Set(levels)].sort((a, b) => at(a) - at(b));
}

export function entriesAt(drawingId, boxes) {
  const same = (a, b) => a.length === b.length && a.every((v, i) => Math.abs(v - b[i]) < 0.05);
  return Object.entries(state.evidence || {})
    .filter(([, at]) => at.drawing === drawingId && at.boxes.some((b) => boxes.some((x) => same(b, x))))
    .map(([id]) => id);
}

// The takeoff lines measured from these model entries (null until a takeoff has run).
export function linesFrom(ids, result = state.result) {
  if (!result) return null;
  const wanted = new Set(ids);
  return result.items.flatMap((item) => item.lines.filter((ln) => ln.sources.some((src) => wanted.has(src))).map((ln) => ({ item, ln })));
}

// The tab that lists a model entry, and going there with its row marked.
function tabOf(id) {
  const m = state.model;
  const has = (key) => (m[key] || []).some((e) => e.id === id);
  const hasType = (key) => (m[key] || []).some((t) => t.tag === id);
  if (has("levels")) return "levels";
  if (has("bar_groups")) return "reinforcement";
  if (has("rooms") || has("beams")) return "rooms";
  if (has("walls") || has("external_faces")) return "walls";
  if (
    has("footings") ||
    has("columns") ||
    has("frame_beams") ||
    has("slabs") ||
    has("staircases") ||
    has("extra_height_areas") ||
    hasType("footing_types") ||
    hasType("column_types")
  ) return "structure";
  return "openings";
}

// Going to the tab open already changes no address: the tab is drawn again, with the row marked.
function goOrRender(tab) {
  if (state.tab === tab && !state.drawingId) render();
  else go(tab);
}

export function showRow(id) {
  state.rowFocus = id;
  goOrRender(tabOf(id));
}

export function showLines(found) {
  for (const { item } of found) state.openItems.add(item.code);
  state.lineFocus = new Set(found.map(({ ln }) => ln.id));
  state.takeoffFilter = { show: "all", text: "" }; // a filter could hide them
  goOrRender("takeoff");
}

/** Opens a BOQ item's lines in the Takeoff tab, the item marked and scrolled to. */
export function openItem(code) {
  state.openItems.add(String(code));
  state.itemFocus = String(code);
  state.takeoffFilter = { show: "all", text: "" };
  goOrRender("takeoff");
}

// Model entries a finding or an issue can open the row of.
const ENTRY_LISTS = ["levels", "rooms", "beams", "walls", "external_faces", "openings", "footings", "columns", "frame_beams", "slabs", "staircases", "extra_height_areas", "bar_groups"];
const TYPE_LISTS = ["opening_types", "footing_types", "column_types"];
const inModel = (id) => ENTRY_LISTS.some((k) => (state.model[k] || []).some((e) => e.id === id))
  || TYPE_LISTS.some((k) => (state.model[k] || []).some((t) => t.tag === id));

/** Where a finding of the Check tab, or an issue of the takeoff, points: the place on a drawing,
 *  the BOQ items' lines, the model entry's row (and its place), else the tab that holds it. */
export function jumpButtons({ drawing = null, boxes = [], items = [], targets = [], tab = null }) {
  const out = [];
  if (drawing && boxes.length) {
    out.push(h("button", { class: "small", onclick: () => { state.focus = boxes; go("drawings", drawing); } }, "Show on drawing"));
  }
  for (const code of items.slice(0, 3)) {
    out.push(h("button", { class: "small", title: "Open the item's lines in the Takeoff tab", onclick: () => openItem(code) }, `Item ${code}`));
  }
  const ids = drawing ? [] : targets.filter(inModel);
  if (ids.length) {
    out.push(h("button", { class: "small", title: "Open its row", onclick: () => showRow(ids[0]) }, `Open ${ids[0]}`));
    if (ids.some((id) => state.evidence?.[id])) out.push(h("button", { class: "small", title: "Show on the drawing", onclick: () => showOnDrawing(ids) }, "◎"));
  }
  const label = document.querySelector(`#subtabs a[data-tab="${tab}"]`)?.textContent || tab;
  if (tab && !out.length && tab !== state.tab) out.push(h("button", { class: "small", onclick: () => go(tab) }, `Open the ${label} tab`));
  return out;
}

// The lists of a model as its problems name them: the tab with their rows, and one in words.
const LISTS = {
  project: ["project", "Project"], levels: ["levels", "Level"], opening_types: ["openings", "Opening type"],
  rooms: ["rooms", "Room"], openings: ["openings", "Opening"], walls: ["walls", "Wall"], beams: ["rooms", "Ceiling beam"],
  external_faces: ["walls", "External face"], footing_types: ["structure", "Footing type"], footings: ["structure", "Footing"],
  column_types: ["structure", "Column type"], columns: ["structure", "Column"], frame_beams: ["structure", "Beam"],
  slabs: ["structure", "Slab"], lintels: ["structure", "Lintel rule"], staircases: ["structure", "Staircase"],
  extra_height_areas: ["structure", "Extra-height area"], bar_groups: ["reinforcement", "Bar group"], boq_items: ["boq", "BOQ item"],
};

/** A problem of the model as a person reads it ("Room 2 (R2), name: not filled in", where the
 *  server says "rooms[1] R2 > name: not filled in"), and a button to where it is put right. */
export function problemLine(text) {
  const at = /^([a-z_]+)(?:\[(\d+)\](?: ([^>:]*?))?)?((?: > [^>:]+)*): ([\s\S]*)$/.exec(text);
  const [tab, what] = (at && LISTS[at[1]]) || [];
  if (!tab) {
    // An entry that does not fit the others: "room R2: unknown level 'GF'".
    const id = /^[a-z][a-z -]*? (\S+): /.exec(text)?.[1];
    return [text, id && inModel(id) ? h("button", { class: "small", title: "Open its row", onclick: () => showRow(id) }, "Open") : null];
  }
  const [, key, index, name, path, said] = at;
  const words = path.split(" > ").filter(Boolean).map((k) => k.replace(/_mm\b/, "").replaceAll("_", " "));
  const who = index === undefined ? (key === "project" ? what : `${what}s`) : `${what} ${Number(index) + 1}${name ? ` (${name})` : ""}`;
  const open = () => {
    state.rowFocus = name || null;
    goOrRender(tab);
  };
  return [`${[who, ...words].join(", ")}: ${said}`, h("button", { class: "small", title: "Open where it is put right", onclick: open }, "Open")];
}

/** On a tab whose rows belong to a level, while the model has none: a level comes first. */
export function levelsFirst() {
  if ((state.model.levels || []).length) return null;
  return h("p", { class: "warn levels-first" }, "No level (floor) yet: every row here belongs to one. ", h("button", { class: "small", onclick: () => go("levels") }, "Add the levels"));
}

/** The way from a tab to the heights its rows are measured by. */
export const heightsLink = () => h("button", { class: "linklike", type: "button", onclick: () => go("levels") }, "Levels & heights");

export function evidenceButton(idOf) {
  return {
    label: "",
    type: "custom",
    render: (row) => {
      const id = idOf(row);
      const ev = state.evidence;
      if (!id || !ev || !ev[id]) return null;
      return h("button", { class: "small", title: "Show on the drawing", onclick: () => showOnDrawing(id) }, "◎");
    },
  };
}
