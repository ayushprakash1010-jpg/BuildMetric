// Reinforcement: the bar groups (what the bar bending schedule measures) and what the engine
// computed from them. Every length, count and weight shown here comes from the server
// (POST /bbs, or the takeoff); this page only edits the bar groups in the model.

import { api, projectUrl } from "./api.js";
import { badge, field, fmt, h, natural, panel, s, table } from "./dom.js";
import { render } from "./layout.js";
import { evidence, linesFrom, openItem, showLines, showOnDrawing, showRow } from "./links.js";
import { ask, toast, toastError } from "./messages.js";
import { go } from "./router.js";
import { changed, flush, saveFirst, takeoffNow } from "./saving.js";
import { state } from "./state.js";
import { cell, levelOptions, source } from "./tables.js";

// The segments of each bar shape, as model/building.py BAR_SHAPES names them
// (tests/test_reinforcement.py keeps the two in step).
const BAR_SHAPES = {
  straight: "a",
  straight_hooked: "a",
  l_bar: "ab",
  u_bar: "abc",
  crank: "abcde",
  stirrup: "abcd",
  ring: "a",
  link: "a",
  chair: "abcde",
  custom: "abcdef",
};
const BAR_SHAPE_LABELS = {
  straight: "Straight",
  straight_hooked: "Hooked",
  l_bar: "L bar",
  u_bar: "U bar",
  crank: "Cranked",
  stirrup: "Stirrup / tie",
  ring: "Ring",
  link: "Link",
  chair: "Chair",
  custom: "Custom",
};
const BAR_SHAPE_HELP = {
  straight: "One straight length a.",
  straight_hooked: "A straight length a with a 180° hook at each end.",
  l_bar: "Two legs a and b with one 90° bend.",
  u_bar: "A leg a, the length b and a leg c: two 90° bends.",
  crank: "Flat a, incline b, flat c, incline d, flat e: four 45° bends.",
  stirrup: "Four sides a to d, three 90° corners and two 135° hooks.",
  ring: "A hoop: its circumference a with two 135° hooks.",
  link: "A single leg a with a 135° hook at each end.",
  chair: "Foot a, leg b, top c, leg d, foot e: four 90° bends.",
  custom: "Segments a to f; give its bends and hooks below.",
};

// The shapes drawn in a 120 x 60 box: the bar as a polyline (or a circle), its hooks, and where
// each segment's letter goes.
const BAR_SKETCH = {
  straight: { pts: [[10, 30], [110, 30]], labels: [[60, 20]] },
  straight_hooked: { pts: [[22, 38], [98, 38]], hooks: ["M22 38 A8 8 0 0 1 22 22 L32 22", "M98 38 A8 8 0 0 0 98 22 L88 22"], labels: [[60, 50]] },
  l_bar: { pts: [[12, 46], [100, 46], [100, 8]], labels: [[56, 57], [111, 27]] },
  u_bar: { pts: [[12, 8], [12, 46], [108, 46], [108, 8]], labels: [[3, 27], [60, 57], [117, 27]] },
  crank: { pts: [[2, 46], [30, 46], [44, 16], [76, 16], [90, 46], [118, 46]], labels: [[16, 57], [30, 28], [60, 7], [90, 28], [104, 57]] },
  stirrup: { pts: [[22, 10], [98, 10], [98, 50], [22, 50], [22, 10]], hooks: ["M22 14 L33 25", "M26 10 L37 21"], labels: [[60, 1], [108, 30], [60, 60], [12, 30]] },
  ring: { circle: [60, 30, 22], hooks: ["M56 9 L65 19", "M64 9 L55 19"], labels: [[93, 30]] },
  link: { pts: [[24, 30], [96, 30]], hooks: ["M24 30 L33 40", "M96 30 L87 40"], labels: [[60, 20]] },
  chair: { pts: [[2, 50], [26, 50], [26, 14], [94, 14], [94, 50], [118, 50]], labels: [[14, 60], [16, 32], [60, 5], [104, 32], [106, 60]] },
  custom: { pts: [[2, 46], [24, 46], [36, 16], [62, 16], [74, 46], [96, 46], [116, 18]], dash: true, labels: [[13, 57], [22, 29], [49, 7], [76, 29], [85, 57], [115, 36]] },
};

/** The shape as an SVG: a small thumbnail, or (letters) a large sketch lettered a..f. */
function barSketch(shape, letters = false) {
  const sk = BAR_SKETCH[shape] || BAR_SKETCH.custom;
  const label = BAR_SHAPE_LABELS[shape] || shape;
  const svg = s("svg", letters
    ? { class: "bar-sketch", viewBox: "-10 -10 140 80", role: "img", "aria-label": `${label}${/\bbar$/i.test(label) ? "" : " bar"}, segments ${[...(BAR_SHAPES[shape] || "")].join(", ")}` }
    : { class: "bar-thumb", viewBox: "-10 -10 140 80", "aria-hidden": "true" });
  const cls = `bar${sk.dash ? " dash" : ""}`;
  if (sk.circle) svg.append(s("circle", { class: cls, cx: sk.circle[0], cy: sk.circle[1], r: sk.circle[2] }));
  if (sk.pts) svg.append(s("polyline", { class: cls, points: sk.pts.map((p) => p.join(",")).join(" ") }));
  for (const d of sk.hooks || []) svg.append(s("path", { class: "bar hook", d }));
  if (letters) [...(BAR_SHAPES[shape] || "")].forEach((name, i) => svg.append(s("text", { x: sk.labels[i][0], y: sk.labels[i][1] }, name)));
  return svg;
}

const BAR_MEMBER_KINDS = [
  ["footings", "Footing"],
  ["columns", "Column"],
  ["frame_beams", "Beam"],
  ["slabs", "Slab"],
  ["staircases", "Staircase"],
];

// The ways a bar can run in a member, as takeoff/bbs.py reads from_member.along (staircase bars
// take typed segments only).
const BAR_ALONG = {
  footings: ["length", "breadth"],
  slabs: ["length", "breadth"],
  columns: ["height", "width", "depth"],
  frame_beams: ["length", "width", "depth"],
};
const ALONG_LABELS = { length: "along L", breadth: "along B", width: "across the width", depth: "across the depth", height: "up the height" };

function barMembers() {
  const m = state.model;
  return BAR_MEMBER_KINDS.flatMap(([key, kind]) => (m[key] || []).map((entry) => ({ key, kind, entry, id: entry.id })));
}

function barMemberOf(id) {
  return id ? barMembers().find((x) => x.id === id) || null : null;
}

// The member's size as entered (Structure tab), for reference.
function memberSize({ key, entry }) {
  const m = state.model;
  if (key === "footings") {
    const t = (m.footing_types || []).find((x) => x.tag === entry.type);
    return `${entry.type ?? "?"}: ${t ? `${t.length_mm ?? "?"} × ${t.breadth_mm ?? "?"} × ${t.depth_mm ?? "?"}` : "not in the schedule"}`;
  }
  if (key === "columns") {
    const t = (m.column_types || []).find((x) => x.tag === entry.type);
    const size = !t ? "not in the schedule" : t.diameter_mm ? `${t.diameter_mm} dia` : `${t.width_mm ?? "?"} × ${t.depth_mm ?? "?"}`;
    return `${entry.type ?? "?"}: ${size}, height ${entry.height_mm ?? "of the level"}`;
  }
  if (key === "frame_beams") return `${entry.mark ? `${entry.mark}: ` : ""}${entry.length_mm ?? "?"} × ${entry.width_mm ?? "?"} × ${entry.depth_mm ?? "?"}`;
  if (key === "slabs") return `${entry.mark ? `${entry.mark}: ` : ""}${entry.length_mm ?? "?"} × ${entry.breadth_mm ?? "?"} × ${entry.thickness_mm ?? "?"}`;
  return entry.description || "";
}

function nextBarId(member) {
  const taken = new Set((state.model.bar_groups || []).map((g) => g.id));
  const base = member || "BARS";
  let n = 1;
  while (taken.has(`${base}-R${n}`)) n += 1;
  return `${base}-R${n}`;
}

// A new group shows every value it starts with; what it does not know is left empty (red).
function newBarGroup(mem) {
  const tag = !mem ? "Bars" : ["footings", "columns"].includes(mem.key) ? mem.entry.type || mem.id : mem.entry.mark || mem.id;
  const g = { id: nextBarId(mem?.id), level: mem?.entry.level ?? state.model.levels?.[0]?.id ?? null, member: mem?.id ?? null, mark: `${tag} bars`, dia_mm: null, shape: "straight" };
  if (mem && BAR_ALONG[mem.key]) g.from_member = { along: { columns: "height", frame_beams: "length" }[mem.key] ?? null, bearing_mm: 0 };
  else g.segments = {};
  if (mem && ["footings", "slabs"].includes(mem.key)) g.spacing_mm = null;
  else g.per_member = null;
  if (!mem) g.members = 1;
  return Object.assign(g, { laps: 0, layer: "none", provenance: "USER_INPUT" });
}

// "F1 along L 12Ø" -> "F1 along B 12Ø"; a mark with no direction gets one before its diameter.
function directionMark(mark, along) {
  const word = `along ${along === "length" ? "L" : "B"}`;
  if (/\balong [LB]\b/.test(mark)) return mark.replace(/\balong [LB]\b/, word);
  const m = /^(.*?)(\s+(?:\d+|\?)Ø)$/.exec(mark || "");
  return m ? `${m[1]} ${word}${m[2]}` : `${mark || ""} ${word}`.trim();
}

const spacedGroup = (g) => g.spacing_mm !== undefined || g.span_mm !== undefined;

let bbsSeq = 0;

/** The schedule of the saved model, from the server. False when a later request superseded it. */
async function loadBbs() {
  const seq = ++bbsSeq;
  let data = null;
  let error = null;
  try {
    if (state.conflict) await saveFirst(); // not another version's bars beside the ones on this page
    data = await api("POST", projectUrl("/bbs"));
    // A model with nothing to measure (no level, no BOQ item): nothing computed, and why.
    if (data.problems.length) [data, error] = [null, { message: data.message, problems: data.problems }];
  } catch (e) {
    error = { message: e.message, problems: e.detail?.problems || [] };
  }
  if (seq !== bbsSeq) return false;
  state.bbs = data;
  state.bbsError = error;
  return true;
}

/** Opens the Reinforcement tab showing these bars (member, level, diameter). */
export function showBars(filter = {}, focus = null) {
  state.barFilter = { member: null, level: null, dia: null, ...filter };
  state.rowFocus = focus;
  if (state.tab === "reinforcement") render();
  else go("reinforcement");
}

export async function viewReinforcement() {
  const m = state.model;
  m.bar_groups = m.bar_groups || [];
  const groups = m.bar_groups;
  await flush();
  await Promise.all([evidence(), loadBbs()]);
  const filter = (state.barFilter = state.barFilter || { member: null, level: null, dia: null });
  const passes = (g) => (!filter.member || g.member === filter.member) && (!filter.level || g.level === filter.level) && (filter.dia === null || g.dia_mm === filter.dia);
  const asked = groups.find((g) => g.id === state.rowFocus);
  if (asked) {
    state.barSelected = asked.id;
    if (!passes(asked)) Object.assign(filter, { member: null, level: null, dia: null });
  }
  const lineOf = (g) => state.bbs?.bbs?.lines.find((ln) => ln.group === g.id) || null;

  const statusBox = h("div");
  const filtersBox = h("div", { class: "row bar-filters" });
  const membersBox = h("div");
  const groupsInfo = h("p", { class: "notes" });
  const groupsBody = h("tbody");
  const detailBox = h("div");
  const totalsBox = h("div");
  const steelBox = h("div");
  const issuesBox = h("div");
  const computed = new Map(); // bar group -> its cells of server values
  let detailComputed = null;

  const select = (id, scroll = false) => {
    state.barSelected = id;
    drawGroups();
    drawDetail();
    if (scroll) detailBox.scrollIntoView({ block: "start" });
  };
  const setFilter = (patch) => {
    Object.assign(filter, patch);
    drawFilters();
    drawMembers();
    drawGroups();
  };
  const addGroup = (mem) => {
    const g = newBarGroup(mem);
    groups.push(g);
    if (!passes(g)) Object.assign(filter, { member: mem?.id ?? null, level: null, dia: null });
    changed();
    drawFilters();
    drawMembers();
    select(g.id, true);
  };
  const insertAfter = (g, copy) => {
    groups.splice(groups.indexOf(g) + 1, 0, copy);
    changed();
    drawMembers();
    select(copy.id, true);
  };
  const duplicate = (g) => {
    const copy = { ...structuredClone(g), id: nextBarId(g.member), provenance: "USER_INPUT" };
    delete copy.as_read; // no drawing gave the copy
    delete copy.copy_of;
    insertAfter(g, copy);
  };
  const otherDirection = (g) => {
    const along = g.from_member?.along;
    if (along !== "length" && along !== "breadth") return;
    const copy = structuredClone(g);
    copy.id = nextBarId(g.member);
    copy.from_member.along = along === "length" ? "breadth" : "length";
    copy.mark = directionMark(g.mark, copy.from_member.along);
    copy.provenance = "USER_INPUT";
    delete copy.as_read; // no drawing gave the copy
    delete copy.copy_of;
    // A span typed for one direction is not the other's: the member's other side is used.
    const span = copy.span_mm;
    delete copy.span_mm;
    if (span !== undefined && span !== null) copy.note = [copy.note, `Span ${span} mm of ${g.id} not copied: the other direction spans the member's other side.`].filter(Boolean).join(" ");
    insertAfter(g, copy);
  };
  const remove = async (g) => {
    if (!(await ask(`Delete bar group ${g.id} (${g.mark})?`, { yes: "Delete", danger: true }))) return;
    groups.splice(groups.indexOf(g), 1);
    if (state.barSelected === g.id) state.barSelected = null;
    changed();
    drawMembers();
    drawGroups();
    drawDetail();
  };
  const clearNote = (g) => {
    delete g.review_note;
    changed();
    drawGroups();
    if (state.barSelected === g.id) drawDetail();
  };
  const openLines = async (g) => {
    // The takeoff of the model as it is now (an earlier one may predate these bars).
    let result;
    try {
      result = await takeoffNow();
    } catch (e) {
      return toastError(e.detail?.problems?.length ? `${e.message}:\n${e.detail.problems.slice(0, 8).join("\n")}` : e.message);
    }
    const found = linesFrom([g.id], result);
    if (!found.length) return toast(`No measurement line weighs bar group ${g.id}: add a reinforcement item (BOQ items, in MT or Kg) for ${g.dia_mm ?? "its"} mm bars, then run the takeoff.`);
    showLines(found);
  };

  function drawFilters() {
    const levels = [...new Set(groups.map((g) => g.level).filter(Boolean))].sort(natural);
    const dias = [...new Set(groups.map((g) => g.dia_mm).filter((d) => typeof d === "number"))].sort((a, b) => a - b);
    const sel = (label, value, options, set) => field(label, h("select", { onchange: (e) => set(e.target.value || null) }, h("option", { value: "" }, "All"), options.map(([v, text]) => h("option", { value: v, selected: String(value) === String(v) }, text))));
    filtersBox.replaceChildren(
      sel("Member", filter.member, barMembers().map((x) => [x.id, `${x.id} (${x.kind})`]), (v) => setFilter({ member: v })),
      sel("Level", filter.level, levels.map((l) => [l, l]), (v) => setFilter({ level: v })),
      sel("Diameter (mm)", filter.dia, dias.map((d) => [d, d]), (v) => setFilter({ dia: v === null ? null : Number(v) })),
      h("button", { onclick: () => setFilter({ member: null, level: null, dia: null }), disabled: !filter.member && !filter.level && filter.dia === null }, "Show all bars"),
    );
  }

  function drawMembers() {
    const members = barMembers();
    if (!members.length) {
      membersBox.replaceChildren(h("p", { class: "muted" }, "No footings, columns, beams, slabs or staircases yet: enter them in the Structure tab, or apply a structural drawing."));
      return;
    }
    membersBox.replaceChildren(h("div", { class: "table-wrap", style: "max-height:260px" }, table(["", "Member", "Kind", "Level", "Size (mm)", "Count", "Bar groups", ""], members.map((mem) => h(
      "tr",
      { class: `clickable${filter.member === mem.id ? " focus" : ""}`, title: "List only its bars", onclick: () => setFilter({ member: filter.member === mem.id ? null : mem.id }) },
      h("td", {}, state.evidence?.[mem.id] ? h("button", { class: "small", title: "Show on the drawing", onclick: (e) => { e.stopPropagation(); showOnDrawing(mem.id); } }, "◎") : null),
      h("td", { class: "nowrap" }, h("a", { title: "Open its row in the Structure tab", onclick: (e) => { e.stopPropagation(); showRow(mem.id); } }, mem.id)),
      h("td", {}, mem.kind),
      h("td", {}, fmt(mem.entry.level)),
      h("td", { class: "nowrap" }, memberSize(mem)),
      h("td", { class: "num" }, fmt(mem.entry.count)),
      h("td", { class: "num" }, groups.filter((g) => g.member === mem.id).length),
      h("td", {}, h("button", { class: "small", onclick: (e) => { e.stopPropagation(); addGroup(mem); } }, "Add bars")),
    )), { num: ["Count", "Bar groups"] })));
  }

  function groupRow(g) {
    const cells = { status: h("td", { class: "nowrap" }), cutting: h("td", { class: "num" }), bars: h("td", { class: "num" }), total: h("td", { class: "num" }) };
    computed.set(g, cells);
    const along = g.from_member?.along;
    const sameDetail = () => state.barSelected === g.id && drawDetail();
    return h(
      "tr",
      { class: g.id === state.barSelected ? "focus" : null, "data-group": g.id },
      h("td", {}, state.evidence?.[g.id] ? h("button", { class: "small", title: "Show on the drawing", onclick: () => showOnDrawing(g.id) }, "◎") : null),
      h("td", { class: "nowrap" }, h("a", { title: "Edit this bar group", onclick: () => select(g.id, true) }, g.id)),
      h("td", {}, fmt(g.level)),
      h("td", { class: "nowrap" }, g.member ? h("a", { title: "Open the member in the Structure tab", onclick: () => showRow(g.member) }, g.member) : h("span", { class: "muted" }, "no member")),
      h("td", { style: "min-width:150px" }, cell(g, { key: "mark", required: true, redraw: true }, sameDetail)),
      h("td", { class: "num", style: "min-width:55px" }, cell(g, { key: "dia_mm", type: "int", required: true, redraw: true }, sameDetail)),
      h("td", { class: "thumb nowrap", title: BAR_SHAPE_HELP[g.shape] || "" }, barSketch(g.shape), h("span", { class: "prov" }, ` ${BAR_SHAPE_LABELS[g.shape] || g.shape}`)),
      h("td", { class: "nowrap" }, spacedGroup(g) ? `@ ${g.spacing_mm ?? "?"} mm` : `${g.per_member ?? "?"} a member`, g.members ? ` × ${g.members}` : "", along ? h("div", { class: "prov" }, ALONG_LABELS[along] || along) : null),
      h("td", { class: "num", style: "min-width:45px" }, cell(g, { key: "laps", type: "int", required: true, placeholder: "?", redraw: true }, sameDetail)),
      cells.status,
      cells.cutting,
      cells.bars,
      cells.total,
      h("td", { class: "notes", style: "min-width:160px;max-width:260px" }, g.review_note
        ? [h("span", { title: g.review_note }, g.review_note.length > 90 ? `${g.review_note.slice(0, 90)}…` : g.review_note), " ", h("button", { class: "small", title: "The bars are checked against the drawings: clear the note", onclick: () => clearNote(g) }, "Clear")]
        : null),
      h("td", { class: "nowrap" },
        h("button", { class: "small", title: "The same bars running the other way (along B for along L)", disabled: along !== "length" && along !== "breadth", onclick: () => otherDirection(g) }, "Other direction"), " ",
        h("button", { class: "small", onclick: () => duplicate(g) }, "Duplicate"), " ",
        h("button", { class: "small", title: "The takeoff lines that weigh these bars", onclick: () => openLines(g) }, "Lines")),
      h("td", {}, source(g)),
    );
  }

  function drawGroups() {
    computed.clear();
    const shown = groups.filter(passes);
    groupsInfo.textContent = shown.length === groups.length ? `${groups.length} bar group(s).` : `${shown.length} of ${groups.length} bar group(s) shown.`;
    groupsBody.replaceChildren(...shown.map(groupRow));
    if (!shown.length) groupsBody.append(h("tr", {}, h("td", { colspan: 16, class: "muted" }, groups.length ? "No bar group matches the filter." : "No bar groups yet: apply a structural drawing with a reinforcement schedule, or Add bars to a member above.")));
    paintRows();
  }

  function paintRows() {
    for (const [g, cells] of computed) {
      const ln = lineOf(g);
      cells.status.replaceChildren(ln ? badge(ln.status) : h("span", { class: "muted" }, "—"));
      cells.status.title = ln?.notes?.join(" ") || "";
      cells.cutting.textContent = fmt(ln?.cutting_m);
      cells.bars.textContent = fmt(ln?.bars);
      cells.total.textContent = fmt(ln?.total_m);
    }
  }

  const savedFromMember = new WeakMap();
  const savedSegments = new WeakMap();
  function drawDetail() {
    detailComputed = null;
    const g = groups.find((x) => x.id === state.barSelected);
    if (!g) {
      detailBox.replaceChildren();
      return;
    }
    const mem = barMemberOf(g.member);
    const alongs = mem ? BAR_ALONG[mem.key] : null;
    const names = [...(BAR_SHAPES[g.shape] || "")];
    const tableOnly = () => drawGroups();
    const both = () => {
      drawGroups();
      drawDetail();
    };
    const f = (label, c, draw = tableOnly) => field(label, cell(g, { redraw: true, ...c }, draw));
    const spec = (key, label, extra = {}) => f(label, {
      type: "int",
      get: (x) => (x.from_member ?? savedFromMember.get(x))?.[key] ?? null,
      set: (x, v) => {
        const target = x.from_member ?? savedFromMember.get(x);
        if (!target) return;
        if (v === null) delete target[key];
        else target[key] = v;
      },
      ...extra,
    });
    const intList = (v) => (v === "" ? null : v.split(/[\s,]+/).filter(Boolean).map((x) => (/^\d+$/.test(x) ? Number(x) : x)));
    const setShape = (shape) => {
      if (shape === g.shape) return;
      const keep = BAR_SHAPES[shape];
      const dropped = Object.keys(g.segments || {}).filter((k) => !keep.includes(k) && g.segments[k] !== null);
      for (const k of Object.keys(g.segments || {})) if (!keep.includes(k)) delete g.segments[k];
      if (shape !== "custom") {
        delete g.bends_deg;
        delete g.hooks_deg;
      }
      g.shape = shape;
      changed();
      both();
      if (dropped.length) detailBox.querySelector(".shape-note").textContent = `Segment(s) ${dropped.join(", ")} removed: a ${BAR_SHAPE_LABELS[shape]} bar has ${keep.split("").join(", ")}.`;
    };
    const setMode = (mode) => {
      if (mode === "member") {
        if (g.segments) savedSegments.set(g, structuredClone(g.segments));
        delete g.segments;
        g.from_member = savedFromMember.get(g)
          ? structuredClone(savedFromMember.get(g))
          : { along: { columns: "height", frame_beams: "length" }[mem?.key] ?? null, bearing_mm: 0 };
      } else {
        if (g.from_member) savedFromMember.set(g, structuredClone(g.from_member));
        delete g.from_member;
        g.segments = savedSegments.get(g) ? structuredClone(savedSegments.get(g)) : {};
      }
      changed();
      both();
    };
    const setCount = (mode) => {
      if (mode === "spacing") {
        delete g.per_member;
        g.spacing_mm = g.spacing_mm ?? null;
      } else {
        delete g.spacing_mm;
        delete g.span_mm;
        delete g.end_mm;
        g.per_member = g.per_member ?? null;
      }
      changed();
      both();
    };
    const fromMember = Boolean(g.from_member);
    const canFromMember = Boolean(alongs);
    const modeSel = h(
      "select",
      { onchange: (e) => setMode(e.target.value) },
      h("option", { value: "segments", selected: !fromMember }, "Segments typed (mm)"),
      h("option", { value: "member", selected: fromMember, disabled: !canFromMember && !fromMember }, "From the member's size"),
    );
    const countSel = h(
      "select",
      { onchange: (e) => setCount(e.target.value) },
      h("option", { value: "per", selected: !spacedGroup(g) }, "Bars in each member"),
      h("option", { value: "spacing", selected: spacedGroup(g) }, "At a spacing"),
    );
    const shapeFields = fromMember
      ? [
          f("Runs", { type: "select", options: (alongs || Object.keys(ALONG_LABELS)).map((a) => [a, ALONG_LABELS[a]]), placeholder: "not set", get: (x) => (x.from_member ?? savedFromMember.get(x))?.along ?? null, set: (x, v) => { const target = x.from_member ?? savedFromMember.get(x); if (target) target.along = v; } }, both),
          spec("cover_mm", "Cover (mm)", { placeholder: "rule set's" }),
          ["l_bar", "u_bar", "chair"].includes(g.shape) ? spec("leg_mm", "Leg (mm)", { placeholder: "thickness − 2 covers" }) : null,
          spec("bearing_mm", "Beyond each end (mm)", { placeholder: "not known", required: true, help: "Bearing, anchorage or lap into the next member, at each end; 0 if the bars stop at the cover" }),
          g.shape === "chair" ? [spec("foot_mm", "Foot (mm)", { required: true }), spec("top_mm", "Top (mm)", { required: true })] : null,
        ]
      : names.map((k) => f(`${k} (mm)`, { type: "int", required: true, get: (x) => (x.segments ?? savedSegments.get(x))?.[k] ?? null, set: (x, v) => { const target = x.segments ?? savedSegments.get(x); if (!target) return; if (v === null) delete target[k]; else target[k] = v; } }));
    const countFields = spacedGroup(g)
      ? [
          f("Spacing (mm)", { key: "spacing_mm", type: "int", required: true }),
          f("Span (mm)", { key: "span_mm", type: "int", dropEmpty: true, placeholder: fromMember ? "the member's" : "required", required: !fromMember }),
          f("End distance (mm)", { key: "end_mm", type: "int", dropEmpty: true, placeholder: "the cover" }),
        ]
      : [f("Bars in each member", { key: "per_member", type: "int", required: true })];
    const reviewNote = g.review_note
      ? h("div", { class: "review-note" }, h("strong", {}, "Review note: "), g.review_note, " ", h("button", { class: "small", onclick: () => clearNote(g) }, "Clear the review note"))
      : null;
    detailComputed = h("div", { class: "bar-computed" });
    detailBox.replaceChildren(panel(
      `Bar group ${g.id}`,
      h("p", { class: "hint" }, "Change the bars here. The lengths, counts and weights under Computed by the engine come from the takeoff engine, from the saved model, and update after each save."),
      reviewNote,
      h("div", { class: "bar-fields" },
        f("Id", { key: "id", required: true, set: (x, v) => { if (state.barSelected === x.id) state.barSelected = v; x.id = v; } }),
        f("Level", { key: "level", type: "select", options: levelOptions, required: true }),
        f("Member", { key: "member", type: "select", placeholder: "none (give Members)", options: barMembers().map((x) => [x.id, `${x.id} (${x.kind})`]) }, both),
        f("Mark", { key: "mark", required: true }),
        f("Dia (mm)", { key: "dia_mm", type: "int", required: true }),
        f("Layer", { key: "layer", type: "select", noBlank: true, options: [["none", "—"], ["bottom", "bottom"], ["top", "top"]], required: true, help: "Bottom or top layer of a slab or footing mat (a top mat needs chairs)" }),
      ),
      h("h3", {}, "Shape"),
      h("div", { class: "shape-picker" }, Object.keys(BAR_SHAPES).map((shape) => h("button", { class: shape === g.shape ? "active" : null, title: BAR_SHAPE_HELP[shape], "data-shape": shape, onclick: () => setShape(shape) }, barSketch(shape), BAR_SHAPE_LABELS[shape]))),
      h("p", { class: "notes shape-note" }),
      h("div", { class: "bar-layout" },
        h("div", {}, barSketch(g.shape, true), h("p", { class: "notes" }, BAR_SHAPE_HELP[g.shape] || "")),
        h("div", {},
          h("div", { class: "bar-fields" }, field("Segments", modeSel), shapeFields),
          !canFromMember && !fromMember ? h("p", { class: "notes" }, g.member ? "Bars of a staircase are given by their segments." : "Bars of no member are given by their segments.") : null,
          g.shape === "custom" ? h("div", { class: "bar-fields" },
            f("Bends (°)", { key: "bends_deg", parse: intList, dropEmpty: true, show: (v) => (v || []).join(", "), placeholder: "e.g. 90, 90" }),
            f("Hooks (°)", { key: "hooks_deg", parse: intList, dropEmpty: true, show: (v) => (v || []).join(", "), placeholder: "e.g. 135, 135" })) : null,
          h("h3", {}, "Count"),
          h("div", { class: "bar-fields" }, field("Bars", countSel), countFields,
            f("Members alike", { key: "members", type: "int", dropEmpty: true, placeholder: g.member ? "the member's count" : "required", required: !g.member })),
          h("h3", {}, "Laps and hooks"),
          h("div", { class: "bar-fields" },
            f("Laps on each bar", { key: "laps", type: "int", required: true, placeholder: "not known" }),
            f("Lap length (mm)", { key: "lap_mm", type: "int", dropEmpty: true, placeholder: "rule set's" }),
            f("Hook (diameters)", { key: "hook_d", dropEmpty: true, placeholder: "rule set's", parse: (v) => (v === "" ? null : /^\d+(\.\d+)?$/.test(v) ? Number(v) : v) })),
          h("div", { class: "bar-fields" }, f("Note", { key: "note", dropEmpty: true })),
        ),
      ),
      h("h3", {}, "Computed by the engine"),
      detailComputed,
      h("div", { class: "row", style: "margin-top:10px" },
        h("button", { onclick: () => otherDirection(g), disabled: g.from_member?.along !== "length" && g.from_member?.along !== "breadth", title: "The same bars running the other way: needs Runs along L or along B" }, "Other direction"),
        h("button", { onclick: () => duplicate(g) }, "Duplicate"),
        state.evidence?.[g.id] ? h("button", { onclick: () => showOnDrawing(g.id), title: "The schedule cell it was read from" }, "◎ Show on the drawing") : null,
        h("button", { onclick: () => openLines(g) }, "Takeoff lines"),
        g.member ? h("button", { onclick: () => showRow(g.member) }, `Member ${g.member} in Structure`) : null,
        h("span", { class: "grow" }),
        h("button", { class: "danger", onclick: () => remove(g) }, "Delete bar group")),
    ));
    paintDetail();
  }

  function paintDetail() {
    if (!detailComputed) return;
    const g = groups.find((x) => x.id === state.barSelected);
    const ln = g && lineOf(g);
    if (!ln) {
      detailComputed.replaceChildren(h("p", { class: "muted" }, state.bbsError ? "Not computed: the model has problems (see above)." : "Not computed yet: it is computed once the change is saved."));
      return;
    }
    const segs = Object.entries(ln.segments_m || {}).map(([k, v]) => `${k} ${v}`).join(", ");
    detailComputed.replaceChildren(h(
      "div",
      {},
      h("table", { class: "kv" }, h("tbody", {},
        h("tr", {}, h("th", {}, "Status"), h("td", {}, badge(ln.status))),
        h("tr", {}, h("th", {}, "Segments (m)"), h("td", {}, segs || "—")),
        h("tr", {}, h("th", {}, "Hooks (m)"), h("td", {}, fmt(ln.hooks_m))),
        h("tr", {}, h("th", {}, "Deducted at bends (m)"), h("td", {}, fmt(ln.deduction_m))),
        h("tr", {}, h("th", {}, "Laps"), h("td", {}, ln.laps === null ? "not known" : `${ln.laps}${ln.lap_m !== null && ln.lap_m !== undefined ? ` of ${ln.lap_m} m` : ""}`)),
        h("tr", {}, h("th", {}, "Cutting length (m)"), h("td", { class: "total", "data-value": "cutting" }, fmt(ln.cutting_m) || "—")),
        h("tr", {}, h("th", {}, "Bars"), h("td", { "data-value": "bars" }, ln.bars === null ? "—" : `${ln.bars}`, ln.per_member !== null && ln.members !== null ? h("span", { class: "prov" }, ` (${ln.per_member} in each of ${ln.members})`) : null)),
        h("tr", {}, h("th", {}, "Total length (m)"), h("td", { class: "total", "data-value": "total" }, fmt(ln.total_m) || "—")),
      )),
      ln.notes.length ? h("ul", { class: "issues" }, ln.notes.map((n) => h("li", {}, n))) : null,
      ln.rule_refs.length ? h("p", { class: "notes" }, `Rules: ${ln.rule_refs.join(", ")}`) : null,
    ));
  }

  function paintStatus() {
    if (state.bbsError) {
      // Wrapped: replaceChildren() would write a null as the text "null".
      statusBox.replaceChildren(h(
        "div",
        {},
        h("p", { class: "err" }, `The schedule cannot be computed yet: ${state.bbsError.message}.`),
        state.bbsError.problems.length ? h("ul", { class: "issues" }, state.bbsError.problems.slice(0, 20).map((p) => h("li", {}, p))) : null,
      ));
      return;
    }
    const lines = state.bbs?.bbs?.lines || [];
    const of = (st) => lines.filter((ln) => ln.status === st).length;
    statusBox.replaceChildren(h("p", { class: "notes" }, lines.length
      ? `Computed by the engine from the saved model: ${lines.length} bar group(s); ${of("NEEDS_REVIEW")} need review, ${of("MISSING_INFO")} miss information.`
      : "No bar groups yet."));
  }

  function paintTotals() {
    const b = state.bbs?.bbs;
    if (!b) {
      totalsBox.replaceChildren(h("p", { class: "muted" }, state.bbsError ? "Not computed." : "No bars yet."));
      return;
    }
    const row = (t, cells) => h("tr", { class: "clickable", title: "List these bars", onclick: () => setFilter({ dia: t.dia_mm, level: t.level ?? null, member: null }) }, cells, h("td", { class: "nowrap" }, badge(t.status), t.notes.length ? h("div", { class: "notes" }, t.notes.join(" ")) : null));
    const num = (v) => h("td", { class: "num" }, fmt(v));
    totalsBox.replaceChildren(
      table(["Dia (mm)", "Total (m)", "kg/m", "kg", "MT", "Status"], b.totals.map((t) => row(t, [h("td", {}, t.dia_mm), num(t.total_m), num(t.unit_kg_m), num(t.kg), num(t.mt)])), { num: ["Total (m)", "kg/m", "kg", "MT"], class: "bbs-totals" }),
      h("h3", {}, "By level"),
      table(["Level", "Dia (mm)", "Total (m)", "kg", "MT", "Status"], b.level_totals.map((t) => row(t, [h("td", {}, t.level), h("td", {}, t.dia_mm), num(t.total_m), num(t.kg), num(t.mt)])), { num: ["Total (m)", "kg", "MT"], class: "bbs-level-totals" }),
    );
  }

  function paintSteel() {
    const st = state.bbs?.steel;
    if (!st) {
      steelBox.replaceChildren(h("p", { class: "muted" }, state.bbs?.bbs ? "No steel item bills these bars: add a reinforcement item (BOQ items, in MT or Kg)." : "Not computed."));
      return;
    }
    const num = (v) => h("td", { class: "num" }, fmt(v));
    steelBox.replaceChildren(
      table(["Dia (mm)", "BBS (m)", "kg/m", "BBS kg", "Levels kg", "Billed kg", "Difference kg", "Items", "Status"], [
        ...st.diameters.map((d) => h("tr", {}, h("td", {}, d.dia_mm), num(d.total_m), num(d.unit_kg_m), num(d.bbs_kg), num(d.levels_kg), num(d.billed_kg), num(d.difference_kg), h("td", {}, d.items.join(", ") || h("span", { class: "err" }, "none")), h("td", {}, badge(d.status)))),
        h("tr", { class: "total" }, h("td", {}, "All"), h("td"), h("td"), num(st.bbs_kg), h("td"), num(st.billed_kg), num(st.difference_kg), h("td"), h("td")),
      ], { num: ["BBS (m)", "kg/m", "BBS kg", "Levels kg", "Billed kg", "Difference kg"], class: "steel-diameters" }),
      h("h3", {}, "Steel items"),
      table(["BOQ no.", "Description", "Unit", "Diameters", "Total", "MT", "Status"], st.items.map((i) => h(
        "tr",
        { class: "clickable", title: "Open the item in the takeoff", onclick: () => openItem(i.code) },
        h("td", {}, i.code),
        h("td", {}, i.description),
        h("td", {}, i.unit),
        h("td", {}, i.diameters ? i.diameters.join(", ") : "all"),
        num(i.total ?? "not measured"),
        num(i.mt),
        h("td", {}, badge(i.status)),
      )), { num: ["Total", "MT"] }),
      h("p", { class: "notes" }, `The schedule weighs ${st.bbs_mt} MT; the items' totals come to ${st.billed_mt} MT (difference ${st.difference_mt} MT, from rounding each item's total).`),
    );
  }

  function paintIssues() {
    const issues = state.bbs?.issues || [];
    const link = (id) => {
      if (id.startsWith("boq:")) return h("a", { onclick: () => go("boq") }, id);
      if (groups.some((g) => g.id === id)) return h("a", { onclick: () => { if (!passes(groups.find((g) => g.id === id))) setFilter({ member: null, level: null, dia: null }); select(id, true); } }, id);
      if (barMemberOf(id)) return h("a", { onclick: () => showRow(id) }, id);
      return id;
    };
    issuesBox.replaceChildren(issues.length
      ? table(["", "Code", "Message", "About"], issues.map((i) => h("tr", {}, h("td", {}, badge(i.severity)), h("td", {}, i.code), h("td", {}, i.message), h("td", { class: "nowrap" }, i.entities.slice(0, 12).map((e) => [link(e), " "])))))
      : h("p", { class: "muted" }, "No issues with the bars."));
  }

  const paint = () => {
    paintStatus();
    paintRows();
    paintDetail();
    paintTotals();
    paintSteel();
    paintIssues();
  };
  state.afterSave = async () => {
    statusBox.prepend(h("p", { class: "notes" }, "Updating…"));
    if (await loadBbs()) paint();
  };

  drawFilters();
  drawMembers();
  drawGroups();
  drawDetail();
  paint();
  return [
    panel(
      "Reinforcement",
      h("p", { class: "hint" }, "The bar groups of each member: what the bar bending schedule measures. Bars read from a schedule need review: check them against the drawings (sections give shapes, laps and bearing the schedule does not), complete what is missing, then clear the review note. Lengths, counts and weights are computed by the takeoff engine only."),
      filtersBox,
      statusBox,
    ),
    panel("Members", membersBox, h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: () => addGroup(null) }, "Add bars of no member"))),
    panel("Bar groups", groupsInfo, h("div", { class: "table-wrap" }, h("table", { class: "edit bar-groups" }, h("thead", {}, h("tr", {}, ["", "Id", "Level", "Member", "Mark", "Dia (mm)", "Shape", "Count", "Laps", "Status", "Cutting (m)", "Bars", "Total (m)", "Review note", "", "Source"].map((t) => h("th", { class: ["Cutting (m)", "Bars", "Total (m)"].includes(t) ? "num" : null }, t)))), groupsBody))),
    detailBox,
    panel("Totals by diameter", h("p", { class: "hint" }, "The schedule's metres and weights by diameter, and by level (what the steel items weigh). Bars missing information are not counted. Click a row to list its bars."), totalsBox),
    panel("Steel abstract", h("p", { class: "hint" }, "What the schedule weighs against what the steel items bill, by diameter."), steelBox),
    panel("Bar issues", issuesBox),
  ];
}
