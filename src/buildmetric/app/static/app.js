"use strict";
// BuildMetric local web app. No build step, no dependencies.
// Text from drawings, BOQ files and AI answers is untrusted: it is only ever inserted as text
// nodes, never as HTML.

const ROOM_CALCULATORS = ["flooring", "skirting", "dado", "wall_plaster", "wall_paint", "ceiling_plaster"];
const CALCULATORS = [...ROOM_CALCULATORS, "brickwork", "openings", "manual"];
const UNITS = ["Sqm", "Cum", "Rmt", "Nos", "Kg"];
const KINDS = ["door", "window", "ventilator", "glazing", "opening"];
const TABS = ["project", "drawings", "rooms", "openings", "walls", "boq", "takeoff", "history"];

const state = {
  info: null,
  pid: null,
  tab: "home",
  meta: null,
  model: null,
  problems: [],
  dirty: false,
  saving: Promise.resolve(),
  timer: null,
  drawingId: null,
  result: null,
  openItems: new Set(),
  evidence: null, // entity id -> {drawing, page, boxes}; null until loaded
  focus: null, // boxes to highlight when the drawing view opens
  selected: new Set(), // takeoff line fingerprints ticked for verification
};

// ---------------------------------------------------------------------------------------------
// DOM helpers

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  setAttrs(el, attrs);
  appendAll(el, children);
  return el;
}

function s(tag, attrs, ...children) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  setAttrs(el, attrs);
  appendAll(el, children);
  return el;
}

function setAttrs(el, attrs) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.setAttribute("class", v);
    else el.setAttribute(k, v === true ? "" : v);
  }
}

function appendAll(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

function badge(status) {
  return h("span", { class: `badge s-${status}` }, String(status).replace("_", " "));
}

function panel(title, ...children) {
  return h("section", { class: "panel" }, title ? h("h2", {}, title) : null, ...children);
}

function field(label, input) {
  return h("label", { class: "field" }, label, input);
}

function datalist(id, values) {
  return h("datalist", { id }, [...new Set(values.filter(Boolean))].sort().map((v) => h("option", { value: v })));
}

function fmt(v) {
  return v === null || v === undefined ? "" : String(v);
}

function table(head, rows, opts = {}) {
  return h(
    "table",
    { class: opts.class || null },
    h("thead", {}, h("tr", {}, head.map((t) => h("th", { class: (opts.num || []).includes(t) ? "num" : null }, t)))),
    h("tbody", {}, rows),
  );
}

const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });
const pct = (x) => `${Math.round(x * 100)}%`;

// ---------------------------------------------------------------------------------------------
// API

async function api(method, url, body, isForm = false) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else {
      opts.body = JSON.stringify(body);
      opts.headers["Content-Type"] = "application/json";
    }
  }
  const res = await fetch(url, opts);
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" ? data.detail ?? data : data;
    const message = typeof detail === "string" ? detail : detail?.message || (Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : res.statusText);
    const err = new Error(message);
    err.status = res.status;
    err.detail = detail;
    throw err;
  }
  return data;
}

const projectUrl = (path = "") => `/api/projects/${encodeURIComponent(state.pid)}${path}`;

// ---------------------------------------------------------------------------------------------
// Saving: edits change state.model in place, then an autosave PUTs the whole model.

function changed() {
  state.dirty = true;
  setSaveState("Unsaved changes");
  clearTimeout(state.timer);
  state.timer = setTimeout(() => flush(), 700);
}

function flush(reason) {
  clearTimeout(state.timer);
  state.saving = state.saving.then(async () => {
    if ((!state.dirty && !reason) || !state.pid) return;
    state.dirty = false;
    setSaveState("Saving…");
    try {
      const q = reason ? `?reason=${encodeURIComponent(reason)}` : "";
      const r = await api("PUT", projectUrl(`/model${q}`), state.model);
      state.problems = r.problems;
      renderProblems();
      setSaveState("Saved");
    } catch (e) {
      state.dirty = true;
      setSaveState(`Save failed: ${e.message}`);
    }
  });
  return state.saving;
}

/** Saves at once and keeps a version in the history (imports, accepted suggestions...). */
async function saveWithReason(reason) {
  state.dirty = true;
  await flush(reason);
}

function setSaveState(text) {
  document.getElementById("save-state").textContent = text;
}

window.addEventListener("beforeunload", (e) => {
  if (state.dirty) {
    flush();
    e.preventDefault();
  }
});

// ---------------------------------------------------------------------------------------------
// Routing: #/  |  #/settings  |  #/p/<project>/<tab>[/<drawing>]

async function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  try {
    if (!state.info) state.info = await api("GET", "/api/info");
    if (parts[0] === "p" && parts[1]) {
      if (parts[1] !== state.pid) {
        await flush();
        await loadProject(parts[1]);
        state.result = null;
        state.evidence = null;
        state.selected.clear();
      }
      state.tab = TABS.includes(parts[2]) ? parts[2] : "project";
      state.drawingId = parts[3] || null;
    } else {
      await flush();
      Object.assign(state, { pid: null, meta: null, model: null, problems: [], tab: parts[0] === "settings" ? "settings" : "home" });
    }
    render();
  } catch (e) {
    showError(e);
  }
}

async function loadProject(pid) {
  state.pid = pid;
  const r = await api("GET", projectUrl());
  state.meta = r.meta;
  state.model = r.model;
  state.problems = r.problems;
  setSaveState("");
}

function go(tab, extra) {
  location.hash = `#/p/${encodeURIComponent(state.pid)}/${tab}${extra ? `/${encodeURIComponent(extra)}` : ""}`;
}

function showError(e) {
  const main = document.getElementById("main");
  main.replaceChildren(panel("Something went wrong", h("p", { class: "err" }, e.message || String(e))));
}

// ---------------------------------------------------------------------------------------------
// Layout

function render() {
  const tabs = document.getElementById("tabs");
  tabs.hidden = !state.pid;
  for (const a of tabs.querySelectorAll("a")) {
    a.classList.toggle("active", a.dataset.tab === state.tab);
    a.href = state.pid ? `#/p/${encodeURIComponent(state.pid)}/${a.dataset.tab}` : "#/";
  }
  document.getElementById("settings-link").classList.toggle("active", state.tab === "settings");
  document.getElementById("project-name").textContent = state.meta ? state.meta.name : "";
  renderProblems();
  const views = {
    home: viewHome,
    settings: viewSettings,
    project: viewProject,
    drawings: viewDrawings,
    rooms: viewRooms,
    openings: viewOpenings,
    walls: viewWalls,
    boq: viewBoq,
    takeoff: viewTakeoff,
    history: viewHistory,
  };
  const main = document.getElementById("main");
  main.replaceChildren();
  Promise.resolve(views[state.tab]())
    .then((content) => main.replaceChildren(...[content].flat()))
    .catch(showError);
}

function renderProblems() {
  const box = document.getElementById("problems");
  const problems = state.pid ? state.problems : [];
  box.hidden = problems.length === 0;
  if (!problems.length) return;
  box.replaceChildren(
    h(
      "details",
      {},
      h("summary", {}, `${problems.length} problem(s) to fix before the takeoff can run`),
      h("ul", {}, problems.map((p) => h("li", {}, p))),
    ),
  );
}

// ---------------------------------------------------------------------------------------------
// Evidence: where on which drawing a model entry was read

async function evidence() {
  if (!state.evidence) state.evidence = await api("GET", projectUrl("/evidence"));
  return state.evidence;
}

async function showOnDrawing(ids) {
  const ev = await evidence();
  const found = [ids].flat().map((id) => ev[id]).filter(Boolean);
  if (!found.length) return alert("This entry was not read from a drawing.");
  const drawing = found[0].drawing;
  state.focus = found.filter((f) => f.drawing === drawing).flatMap((f) => f.boxes);
  if (state.tab === "drawings" && state.drawingId === drawing) render();
  else go("drawings", drawing);
}

function evidenceButton(idOf) {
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

// ---------------------------------------------------------------------------------------------
// Editable tables bound to arrays in state.model

function editTable(list, cols, opts = {}) {
  const tbody = h("tbody");
  const head = h("tr", {}, cols.map((c) => h("th", { class: c.num ? "num" : null, title: c.help || null }, c.label)), h("th"));
  const draw = () => {
    tbody.replaceChildren(
      ...list.map((row, i) =>
        h(
          "tr",
          {},
          cols.map((c) => h("td", { class: c.num ? "num" : null, style: c.width ? `min-width:${c.width}px` : null }, cell(row, c, draw))),
          h(
            "td",
            {},
            h("button", {
              class: "small danger",
              title: "Delete row",
              onclick: () => {
                list.splice(i, 1);
                changed();
                draw();
              },
            }, "×"),
          ),
        ),
      ),
    );
    if (!list.length) tbody.append(h("tr", {}, h("td", { colspan: cols.length + 1, class: "muted" }, opts.empty || "Nothing yet.")));
  };
  draw();
  const add = opts.newRow
    ? h("button", {
        onclick: () => {
          list.push(opts.newRow());
          changed();
          draw();
        },
      }, opts.addLabel || "Add row")
    : null;
  return h("div", {}, h("div", { class: "table-wrap" }, h("table", { class: "edit" }, h("thead", {}, head), tbody)), h("div", { class: "row", style: "margin-top:8px" }, add, opts.extra));
}

function cell(row, c, draw) {
  if (c.type === "custom") return c.render(row, draw);
  const value = c.get ? c.get(row) : row[c.key];
  if (c.type === "readonly") return h("span", { class: "prov" }, fmt(value));
  const missing = value === null || value === undefined || value === "";
  let el;
  if (c.type === "select") {
    const options = (typeof c.options === "function" ? c.options(row) : c.options).map((o) => (Array.isArray(o) ? o : [o, o]));
    el = h(
      "select",
      { onchange: (e) => update(row, c, e.target.value || null, draw, e.target) },
      h("option", { value: "" }, c.placeholder || "—"),
      options.map(([v, label]) => h("option", { value: v, selected: v === value }, label)),
    );
    if (!missing && !options.some(([v]) => v === value)) el.append(h("option", { value, selected: true }, `${value} (unknown)`));
  } else {
    el = h("input", {
      value: c.show ? c.show(value) : Array.isArray(value) ? value.join(", ") : fmt(value),
      list: c.list || null,
      placeholder: c.placeholder || null,
      inputmode: c.type === "int" ? "numeric" : null,
      onchange: (e) => update(row, c, parse(c, e.target.value), draw, e.target),
    });
  }
  if (c.required && missing) el.classList.add("bad");
  return el;
}

function parse(c, raw) {
  const v = raw.trim();
  if (c.parse) return c.parse(v);
  if (v === "") return null;
  if (c.type === "int") return /^\d+$/.test(v) ? Number(v) : v;
  if (c.type === "intlist") return v.split(/[\s,]+/).filter(Boolean).map((x) => (/^\d+$/.test(x) ? Number(x) : x));
  return v;
}

function update(row, c, value, draw, el) {
  if (c.set) c.set(row, value);
  else if (value === null && c.dropEmpty) delete row[c.key];
  else row[c.key] = value;
  el.classList.toggle("bad", Boolean(c.required) && value === null);
  changed();
  if (c.redraw) draw();
}

const levelOptions = () => (state.model.levels || []).map((l) => [l.id, `${l.id} – ${l.name ?? ""}`]);
const finishKeys = (calc) => (state.model.boq_items || []).filter((i) => i.calculator === calc).map((i) => i.finish);
const provCol = { label: "Source", key: "provenance", type: "readonly" };

// ---------------------------------------------------------------------------------------------
// Home and settings

async function viewHome() {
  const projects = await api("GET", "/api/projects");
  const name = h("input", { placeholder: "e.g. Hostel block, Phase 2" });
  const building = h("input", { placeholder: "optional" });
  const create = async () => {
    try {
      const meta = await api("POST", "/api/projects", { name: name.value, building: building.value || null });
      location.hash = `#/p/${encodeURIComponent(meta.id)}/drawings`;
    } catch (e) {
      alert(e.message);
    }
  };
  return [
    panel(
      "New project",
      h("p", { class: "hint" }, "Everything stays on this computer. Upload the floor plans (PDF exported from CAD, or DXF), check what was read, fill in what the drawing does not say, then run the takeoff."),
      h("div", { class: "row" }, field("Name of work", name), field("Building", building), h("button", { class: "primary", onclick: create }, "Create")),
    ),
    panel(
      "Projects",
      projects.length
        ? h("div", { class: "cards" }, projects.map((p) => h("div", { class: "card", onclick: () => (location.hash = `#/p/${encodeURIComponent(p.id)}/project`) }, h("strong", {}, p.name), h("div", { class: "when" }, `Updated ${new Date(p.updated).toLocaleString()} · ${p.drawings.length} drawing(s)`))))
        : h("p", { class: "muted" }, "No projects yet."),
    ),
  ];
}

async function viewSettings() {
  const r = await api("GET", "/api/settings");
  const ai = r.ai;
  const model = h("input", { value: ai.model, style: "width:220px" });
  const key = h("input", { type: "password", placeholder: ai.has_key ? "replace the stored key" : "paste the key", autocomplete: "off", style: "width:320px" });
  const status = h("span", { class: "muted" });
  const save = async () => {
    const body = { model: model.value.trim() };
    if (key.value.trim()) body.api_key = key.value.trim();
    try {
      await api("PUT", "/api/settings", body);
      render();
    } catch (e) {
      alert(e.message);
    }
  };
  const test = async () => {
    status.textContent = "Testing…";
    try {
      const t = await api("POST", "/api/settings/test");
      status.textContent = t.ok ? "The key works." : "The model answered, but not as expected.";
    } catch (e) {
      status.textContent = e.message;
    }
  };
  const clear = async () => {
    if (!confirm("Remove the stored key?")) return;
    await api("PUT", "/api/settings", { clear_key: true });
    render();
  };
  return panel(
    "Settings",
    h("h3", {}, "AI helper (optional)"),
    h("p", { class: "hint" }, "The AI helper suggests which calculator measures each BOQ item, which finishes each room type gets, and what each drawing layer holds. You accept or reject every suggestion; quantities are never computed by AI."),
    h("p", { class: "hint" }, "What is sent, and only when you click a Suggest button: BOQ item numbers, units and descriptions; room names; layer names. Drawings, quantities, client and project names are never sent. Use a key from Google AI Studio; on the free tier Google may use the text to improve its models."),
    h(
      "p",
      {},
      "Key: ",
      ai.has_key ? h("strong", {}, `set (${ai.key_hint}, from ${ai.key_source})`) : h("span", { class: "err" }, "not set"),
    ),
    h("div", { class: "row" }, field("Gemini API key", key), field("Model", model), h("button", { class: "primary", onclick: save }, "Save")),
    h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: test, disabled: !ai.has_key }, "Test connection"), ai.key_source === "settings" ? h("button", { class: "danger", onclick: clear }, "Remove key") : null, status),
    h("p", { class: "notes" }, `The key is stored in ${r.data_dir}\\settings.json on this computer (never in the project files you share). The GEMINI_API_KEY environment variable is used when no key is stored.`),
  );
}

// ---------------------------------------------------------------------------------------------
// Project

function viewProject() {
  const m = state.model;
  m.project = m.project || {};
  m.levels = m.levels || [];
  const info = (key, label) =>
    field(label, h("input", { value: fmt(m.project[key]), onchange: (e) => { m.project[key] = e.target.value.trim() || null; changed(); } }));
  const rules = h(
    "select",
    { onchange: (e) => { m.ruleset = e.target.value; changed(); } },
    state.info.rulesets.map((r) => h("option", { value: r, selected: r === m.ruleset }, r)),
  );
  const upload = h("input", { type: "file", accept: ".yaml,.yml" });
  upload.addEventListener("change", async () => {
    if (!upload.files.length || !confirm("Replace the whole model with this file? The current model is kept in the history.")) return;
    const form = new FormData();
    form.append("file", upload.files[0]);
    try {
      await flush();
      const r = await api("POST", projectUrl("/model.yaml"), form, true);
      state.model = r.model;
      state.problems = r.problems;
      state.evidence = null;
      render();
    } catch (e) {
      alert(e.message);
    }
  });
  return [
    panel(
      "Project",
      h("div", { class: "row" }, info("name_of_work", "Name of work"), info("building", "Building"), info("client", "Client"), info("agency", "Agency"), info("agreement_no", "Agreement no.")),
      h("div", { class: "row", style: "margin-top:12px" }, field("Measurement rule set", rules)),
      h("p", { class: "hint" }, "The rule set holds the measurement conventions (deductions, sills, rounding). See Measurement rules below to read and confirm them."),
    ),
    rulesetPanel(),
    panel(
      "Levels",
      h("p", { class: "hint" }, "Plaster height is the default wall-finish height (floor to slab soffit); brick height is floor to beam bottom. Rooms and walls can override them."),
      editTable(m.levels, [
        { label: "Id", key: "id", required: true, width: 70 },
        { label: "Name", key: "name", required: true, width: 160 },
        { label: "Plaster height (mm)", key: "plaster_height_mm", type: "int", num: true },
        { label: "Brick height (mm)", key: "brick_height_mm", type: "int", num: true },
      ], { newRow: () => ({ id: `L${m.levels.length + 1}`, name: "", plaster_height_mm: null, brick_height_mm: null }), addLabel: "Add level" }),
    ),
    panel(
      "Model file",
      h("p", { class: "hint" }, "The model is a YAML file you can keep, version and edit by hand. Earlier versions are in the History tab."),
      h("div", { class: "row" }, h("a", { class: "button", href: projectUrl("/model.yaml") }, "Download model.yaml"), field("Replace from file", upload)),
    ),
  ];
}

function rulesetPanel() {
  const title = () => h("h2", {}, "Measurement rules");
  const box = h("section", { class: "panel" }, title(), h("p", { class: "muted" }, "Loading…"));
  const act = async (method, path, body, isForm = false) => {
    try {
      await flush();
      show(await api(method, projectUrl(path), body, isForm));
    } catch (e) {
      alert(e.message);
    }
  };
  const show = (r) => {
    const confirmed = r.status === "CONFIRMED";
    const by = h("input", { placeholder: "Name, designation", style: "width:220px" });
    const on = h("input", { type: "date", value: new Date().toISOString().slice(0, 10) });
    const checked = h("input", { type: "checkbox" });
    const upload = h("input", { type: "file", accept: ".yaml,.yml" });
    upload.addEventListener("change", () => {
      if (!upload.files.length) return;
      const form = new FormData();
      form.append("file", upload.files[0]);
      act("POST", "/ruleset.yaml", form, true);
    });
    const rows = r.rules.map((x) => h(
      "tr",
      {},
      h("td", { class: "nowrap" }, x.ref),
      h("td", {}, x.value),
      h("td", { class: "notes" }, x.citation || h("span", { class: "err" }, "no citation")),
    ));
    box.replaceChildren(
      title(),
      h(
        "p",
        { class: confirmed ? "notes" : "warn" },
        confirmed
          ? `${r.ref}: CONFIRMED by ${r.confirmed_by} on ${r.confirmed_on}.`
          : `${r.ref}: ${r.status}. No engineer has confirmed these conventions; the workbook marks every rule NEEDS REVIEW until one does.`,
        r.based_on
          ? ` This project's own rule set, edited from ${r.based_on}.`
          : r.own
            ? " This project has its own copy of the packaged preset."
            : " The packaged preset is used.",
      ),
      r.problems.length ? h("ul", { class: "issues" }, r.problems.map((x) => h("li", {}, x))) : null,
      h("details", {}, h("summary", {}, `The ${r.rules.length} rules and their sources`), h("div", { class: "table-wrap" }, table(["Rule", "Value", "Source / justification"], rows))),
      confirmed
        ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: () => confirm("Withdraw the confirmation? The rules stay as they are.") && act("POST", "/ruleset/withdraw") }, "Withdraw confirmation"))
        : h(
            "div",
            {},
            h("p", { class: "hint" }, "The engineer-in-charge checks every rule above against the agreement and records it here. To change a rule, download the file, edit the value and its source, give the rule set its own id (for example india_pwd_default_block_c: the workbook then never names the packaged preset for rules that differ from it) and upload it; an uploaded rule set starts unconfirmed."),
            h(
              "div",
              { class: "row" },
              field("Confirmed by", by),
              field("On", on),
              h("label", {}, checked, " Every rule was checked against the agreement"),
              h("button", { class: "primary", onclick: () => act("POST", "/ruleset/confirm", { confirmed_by: by.value.trim(), confirmed_on: on.value, checked: checked.checked }) }, "Confirm rule set"),
            ),
          ),
      h(
        "div",
        { class: "row", style: "margin-top:10px" },
        h("a", { class: "button", href: projectUrl("/ruleset.yaml") }, "Download rule set"),
        field("Upload edited rule set", upload),
        r.own ? h("button", { class: "danger", onclick: () => confirm("Go back to the packaged preset? This project's copy and its confirmation are dropped.") && act("DELETE", "/ruleset") }, "Back to the packaged preset") : null,
      ),
    );
  };
  api("GET", projectUrl("/ruleset")).then(show, (e) => box.replaceChildren(title(), h("p", { class: "err" }, e.message)));
  return box;
}

// ---------------------------------------------------------------------------------------------
// Drawings

async function viewDrawings() {
  const drawings = state.meta.drawings;
  await evidence();
  const file = h("input", { type: "file", accept: "application/pdf,.pdf,.dxf" });
  const pages = h("input", { value: "1", style: "width:90px", title: "A page number, a list such as 1,3-5, or all" });
  const status = h("span", { class: "muted" });
  const upload = async () => {
    if (!file.files.length) return alert("Choose a PDF or DXF first.");
    const form = new FormData();
    form.append("file", file.files[0]);
    form.append("pages", pages.value.trim() || "1");
    status.textContent = "Reading the drawing…";
    try {
      const r = await api("POST", projectUrl("/drawings"), form, true);
      await loadProject(state.pid);
      if (r.failed?.length) alert(`Some pages were not read:\n${r.failed.join("\n")}`);
      go("drawings", r.entry.id);
    } catch (e) {
      status.textContent = "";
      alert(e.message);
    }
  };
  const list = panel(
    "Drawings",
    h("p", { class: "hint" }, "Upload a vector PDF exported from CAD (not a scan), or a DXF. Each page is read on its own: the door/window schedule, tags, room labels, walls and room shapes, grid lines, title block and scale."),
    h("div", { class: "row" }, field("PDF or DXF", file), field("Pages (1, 1-3, all)", pages), h("button", { class: "primary", onclick: upload }, "Upload and read"), status),
    drawings.length
      ? h("div", { class: "table-wrap", style: "margin-top:12px;max-height:30vh" }, table(
          ["File", "Page", "Title", "Schedule", "Tags", "Labels", "Rooms", "Walls", "Findings", "Applied to", ""],
          drawings.map((d) => h(
            "tr",
            { class: d.id === state.drawingId ? "sub" : null },
            h("td", {}, h("a", { onclick: () => go("drawings", d.id) }, d.filename), d.format === "dxf" ? h("span", { class: "prov" }, " DXF") : null, d.region ? h("span", { class: "prov", title: "One plan cropped out of the sheet" }, " region") : null),
            h("td", { class: "nowrap" }, d.page === undefined ? "" : `${d.page + 1} of ${d.pages}`),
            h("td", {}, fmt(d.title)),
            h("td", { class: "num" }, fmt(d.schedule_rows)),
            h("td", { class: "num" }, fmt(d.tags)),
            h("td", { class: "num" }, fmt(d.rooms)),
            h("td", { class: "num" }, d.spaces ?? h("span", { class: "muted" }, "—")),
            h("td", { class: "num" }, d.walls ?? h("span", { class: "muted" }, "—")),
            h("td", { class: "num" }, fmt(d.issues)),
            h("td", {}, fmt(d.level)),
            h("td", {}, h("button", { class: "small danger", onclick: async () => {
              if (!confirm(`Delete ${d.filename} (page ${d.page + 1})? The model is not changed.`)) return;
              await api("DELETE", projectUrl(`/drawings/${d.id}`));
              await loadProject(state.pid);
              state.evidence = null;
              go("drawings");
            } }, "Delete")),
          )),
          { num: ["Schedule", "Tags", "Labels", "Rooms", "Walls", "Findings"] },
        ))
      : null,
  );
  if (!state.drawingId) return list;
  const r = await api("GET", projectUrl(`/drawings/${encodeURIComponent(state.drawingId)}`));
  return [list, drawingReview(r.entry, r.extraction)];
}

function drawingReview(entry, ex) {
  // Boundary lines (page points): the stored ones, plus any drawn since; read again to use them.
  const lines = (entry.boundaries || []).map((l) => [...l]);
  const view = viewer(ex, lines);
  const g = ex.geometry;
  const schedRows = ex.schedules.flatMap((sc) => sc.rows);
  const tagGroups = new Map([...groupBy(ex.tags, (t) => t.tag)].sort(([a], [b]) => natural(a, b)));
  const roomGroups = groupBy(ex.rooms, (r) => `${r.name ?? ""}|${r.length_mm}|${r.breadth_mm}`);
  const known = new Set(schedRows.map((r) => r.tag));
  const tb = ex.title_block || {};

  const level = h("input", { list: "dl-levels", value: entry.level || tb.level || (state.model.levels?.[0]?.id ?? "GF"), style: "width:90px" });
  const notes = h("ul", { class: "issues" });
  const apply = async (replace = false) => {
    await flush();
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/apply`), { level: level.value.trim(), replace });
      state.model = r.model;
      state.problems = r.problems;
      state.evidence = null;
      renderProblems();
      notes.replaceChildren(...r.notes.map((n) => h("li", {}, n)));
      state.meta = (await api("GET", projectUrl())).meta;
      await evidence();
    } catch (e) {
      if (e.status === 409 && confirm(`${e.message}\n\nReplace them? The current model is kept in the history.`)) return apply(true);
      if (e.status !== 409) alert(e.message);
    }
  };
  const spaceName = (id) => g?.spaces.find((x) => x.id === id)?.name ?? id;

  const side = h(
    "div",
    { class: "side" },
    panel(
      "Use in the model",
      tb.title || tb.drawing_no ? h("p", { class: "notes" }, [tb.drawing_no && `Drawing ${tb.drawing_no}`, tb.title, tb.revision && `Rev ${tb.revision}`].filter(Boolean).join(" · ")) : null,
      h("p", { class: "hint" }, g
        ? "Adds the schedule as opening types, each closed space as a room (identical rooms grouped), each wall for brickwork, and each opening with its host wall and the rooms on either side. Then set the finishes of the rooms and check the walls."
        : "Adds the schedule as opening types, the room labels as rooms (identical rooms grouped) and one opening group per tag. No walls were read, so assign the rooms of each opening by hand."),
      datalist("dl-levels", (state.model.levels || []).map((l) => l.id)),
      h("div", { class: "row" }, field(tb.level ? `Level (the title says ${tb.level})` : "Level", level), h("button", { class: "primary", onclick: () => apply(false) }, "Apply to model")),
      notes,
    ),
    panel(
      `Findings (${ex.issues.length + (entry.dxf?.notes?.length || 0)})`,
      entry.dxf ? h("p", { class: "notes" }, `Converted from DXF (units: ${entry.dxf.units}), drawn at 1:${entry.dxf.ratio}. `, entry.dxf.notes.join(" ")) : null,
      ex.issues.length ? h("ul", { class: "issues" }, ex.issues.map((i) => h("li", {}, i))) : h("p", { class: "muted" }, "Nothing to report."),
    ),
    scalePanel(entry, ex, view),
    regionPanel(entry, ex, view),
    g ? geometryPanels(g, view, spaceName) : null,
    g ? boundaryPanel(entry, ex, view, lines) : null,
    panel(
      `Schedule (${schedRows.length})`,
      schedRows.length
        ? table(["Tag", "Kind", "W × H", "Sill", "Lintel", ""], schedRows.map((r) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([r.bbox]) },
            h("td", {}, r.tag),
            h("td", {}, fmt(r.kind) || h("span", { class: "err" }, "?")),
            h("td", { class: "nowrap" }, `${r.width_mm} × ${r.height_mm}`),
            h("td", { class: "num" }, r.sill_mm === null ? h("span", { class: "err" }, "?") : r.sill_mm),
            h("td", { class: "num" }, fmt(r.lintel_mm)),
            h("td", {}, r.needs_review ? badge("NEEDS_REVIEW") : null, r.notes.length ? h("div", { class: "notes" }, r.notes.join(" ")) : null),
          )))
        : h("p", { class: "muted" }, "No schedule found."),
    ),
    panel(
      `Tags on the plan (${ex.tags.length})`,
      table(["Tag", "Count", "In schedule"], [...tagGroups].map(([tag, hits]) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight(hits.map((t) => t.bbox)) },
        h("td", {}, tag),
        h("td", { class: "num" }, hits.length),
        h("td", {}, known.has(tag) ? "yes" : h("span", { class: "err" }, "no")),
      ))),
    ),
    panel(
      `Room labels (${ex.rooms.length})`,
      table(["Name", "L × B (mm)", "Count"], [...roomGroups].map(([, labels]) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight(labels.map((l) => l.bbox)) },
        h("td", {}, labels[0].name ?? h("span", { class: "err" }, "no name")),
        h("td", { class: "nowrap" }, `${labels[0].length_mm} × ${labels[0].breadth_mm}`),
        h("td", { class: "num" }, labels.length),
      ))),
    ),
    layerPanel(entry, ex),
  );
  if (state.focus) {
    const boxes = state.focus;
    state.focus = null;
    setTimeout(() => view.highlight(boxes), 0);
  }
  return h("div", { class: "viewer-layout" }, view.el, side);
}

function geometryPanels(g, view, spaceName) {
  const spaces = [...g.spaces].sort((a, b) => natural(a.name ?? "~", b.name ?? "~"));
  return [
    panel(
      `Rooms found (${g.spaces.length})`,
      table(["Name", "L × B (mm)", "Area m²", ""], spaces.map((sp) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight([sp.bbox]) },
        h("td", {}, sp.name ?? h("span", { class: "err" }, "no label")),
        h("td", { class: "nowrap" }, `${sp.length_mm} × ${sp.breadth_mm}`),
        h("td", { class: "num" }, sp.area_m2.toFixed(3)),
        h("td", { class: "notes" }, sp.notes.join(" ")),
      )), { num: ["Area m²"] }),
    ),
    panel(
      `Walls found (${g.walls.length})`,
      h("div", { class: "table-wrap", style: "max-height:260px" }, table(["Wall", "Length", "Thk", "Openings"], g.walls.map((w) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight([w.bbox]) },
        h("td", {}, w.description),
        h("td", { class: "num" }, w.length_mm),
        h("td", { class: "num" }, w.thickness_mm),
        h("td", { class: "num" }, w.openings.length || ""),
      )), { num: ["Length", "Thk", "Openings"] })),
    ),
    panel(
      `Openings found (${g.openings.length})`,
      h("div", { class: "table-wrap", style: "max-height:260px" }, table(["Tag", "Width", "Between", ""], [...g.openings].sort((a, b) => natural(a.tag ?? "~", b.tag ?? "~")).map((o) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight([o.bbox]) },
        h("td", {}, o.tag ?? h("span", { class: "err" }, "no tag")),
        h("td", { class: "num" }, o.width_mm),
        h("td", {}, o.spaces.map(spaceName).join(" ↔ ") || h("span", { class: "err" }, "?")),
        h("td", { class: "notes" }, o.notes.join(" ")),
      )), { num: ["Width"] })),
    ),
  ];
}

function scalePanel(entry, ex, view) {
  const sc = ex.scale;
  const choice = entry.scale?.source || "auto";
  const set = async (scale) => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { scale });
      await loadProject(state.pid);
      render();
    } catch (e) {
      alert(e.message);
    }
  };
  const typed = h("input", { placeholder: "100", inputmode: "decimal", style: "width:80px" });
  const known = h("input", { placeholder: "mm", inputmode: "decimal", style: "width:90px" });
  const fromTyped = () => {
    const ratio = Number(typed.value.replace(/^\s*1\s*:\s*/, ""));
    if (!(ratio > 0)) return alert("Enter the scale, e.g. 100 for 1:100.");
    set({ source: "ratio", ratio });
  };
  const fromLine = () => {
    const d = view.measured();
    if (!d) return alert("Tick “measure” under the drawing and click the two ends of a dimension line first.");
    const mm = Number(known.value);
    if (!(mm > 0)) return alert("Enter the real length of the measured line, in mm.");
    set({ source: "points", paper_pt: d, real_mm: mm });
  };
  const from = { dimensions: "read from the dimension text", units: "from the units the DXF states", manual: "set by hand" }[sc.source];
  return panel(
    "Scale",
    h(
      "p",
      { class: sc.ratio ? "notes" : "err" },
      sc.ratio ? `1:${+sc.ratio.toFixed(2)}, ${from}. ` : "Not calibrated. ",
      sc.note,
      sc.stated.length ? ` Stated on the sheet: ${sc.stated.join(", ")}.` : "",
    ),
    h("p", { class: "hint" }, "Walls, rooms and openings are read at this scale. If it is wrong, set it here and the page is read again. The dimension text is still checked against it."),
    h("div", { class: "row" }, field("Scale 1 :", typed), h("button", { class: "small", onclick: fromTyped }, "Use this scale")),
    h("div", { class: "row" }, field("Measured line is", known), h("button", { class: "small", onclick: fromLine }, "Set from the measured line")),
    h(
      "div",
      { class: "row", style: "margin-top:6px" },
      entry.known_ratio && choice !== "dimensions" ? h("button", { class: "small", onclick: () => set({ source: "dimensions" }) }, "Use the dimension text, not the DXF units") : null,
      choice !== "auto" ? h("button", { class: "small", onclick: () => set({ source: "auto" }) }, entry.known_ratio ? "Back to the DXF units" : "Back to the dimension text") : null,
    ),
  );
}

function regionPanel(entry, ex, view) {
  const k = ex.scale.mm_per_pt;
  const size = (b) => (k ? ` (≈ ${Math.round((b[2] - b[0]) * k)} × ${Math.round((b[3] - b[1]) * k)} mm)` : "");
  const status = h("div");
  const read = async (region) => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { region });
      await loadProject(state.pid);
      render();
    } catch (e) {
      alert(e.message);
    }
  };
  const draw = () => {
    const drawn = view.cropped();
    status.replaceChildren(
      h("p", { class: "notes" }, ex.region ? `Reading a region of the page${size(ex.region)}; the schedule and title block come from the whole page.` : "Reading the whole page."),
      drawn ? h("p", { class: "warn" }, `New region drawn${size(drawn)}: read it to use it.`) : null,
      h(
        "div",
        { class: "row" },
        drawn ? h("button", { class: "primary", onclick: () => read(drawn) }, "Read this region") : null,
        ex.region ? h("button", { class: "small", onclick: () => read([]) }, "Read the whole page") : null,
        h("button", { class: "small", onclick: copy }, "Copy this drawing for another plan"),
      ),
    );
  };
  const copy = async () => {
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/copy`));
      await loadProject(state.pid);
      go("drawings", r.entry.id);
    } catch (e) {
      alert(e.message);
    }
  };
  view.onCrop(draw);
  draw();
  return panel(
    "Plan region",
    h("p", { class: "hint" }, "A sheet with several plans: tick “crop” under the drawing and click two opposite corners around one plan (with its dimensions), then read that region. Tags, room labels, the scale and the walls are read inside it; the door/window schedule and the title block are read from the whole sheet, wherever they are. Boundary lines are dropped when the region changes. For the next plan on the sheet, copy this drawing and crop the copy to it."),
    status,
  );
}

function boundaryPanel(entry, ex, view, lines) {
  const k = ex.scale.mm_per_pt;
  const stored = JSON.stringify(entry.boundaries || []);
  const list = h("div");
  const draw = () => {
    const changed = JSON.stringify(lines) !== stored;
    list.replaceChildren(
      lines.length
        ? table(["Line", "Length", ""], lines.map((l, i) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([[Math.min(l[0], l[2]), Math.min(l[1], l[3]), Math.max(l[0], l[2]), Math.max(l[1], l[3])]]) },
            h("td", {}, `${i + 1}`),
            h("td", { class: "num" }, k ? `≈ ${Math.round((Math.abs(l[2] - l[0]) + Math.abs(l[3] - l[1])) * k)} mm` : ""),
            h("td", {}, h("button", { class: "small", onclick: (e) => { e.stopPropagation(); lines.splice(i, 1); view.showLines(); draw(); } }, "Remove")),
          )), { num: ["Length"] })
        : h("p", { class: "muted" }, "No boundary lines."),
      changed ? h("p", { class: "warn" }, "Changed: read again to use these lines.") : null,
    );
  };
  view.onLines(draw);
  draw();
  const reread = async () => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { boundaries: lines });
      await loadProject(state.pid);
      render();
    } catch (e) {
      alert(e.message);
    }
  };
  return panel(
    "Boundary lines",
    h("p", { class: "hint" }, "Where a space has no wall on one side (a corridor open to a courtyard, an entrance with no door), nothing on the drawing closes it. Tick “boundary” under the drawing and click the two ends of the open side; a line clicked a little short of a wall is taken to the wall (up to 600 mm). Read again: the space is found, open on that side, and no wall finish is measured along it. The line is kept with this drawing."),
    list,
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: reread }, "Read again with these boundaries")),
  );
}

function layerPanel(entry, ex) {
  const roles = state.info.layer_roles;
  const chosen = { ...ex.layer_profile };
  const marks = {};
  const rows = h("tbody");
  const draw = () => rows.replaceChildren(...Object.keys(chosen).sort().map((layer) => h(
    "tr",
    {},
    h("td", {}, layer),
    h("td", {}, h("select", { onchange: (e) => { chosen[layer] = e.target.value; marks[layer] = "changed"; draw(); } }, roles.map((r) => h("option", { value: r, selected: r === chosen[layer] }, r)))),
    h("td", { class: "prov" }, marks[layer] || ""),
  )));
  draw();
  const reread = async () => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { profile: chosen });
      await loadProject(state.pid);
      render();
    } catch (e) {
      alert(e.message);
    }
  };
  const suggest = async (e) => {
    e.target.disabled = true;
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/ai/layers`));
      for (const sug of r.suggestions) {
        if (sug.role !== chosen[sug.layer]) {
          chosen[sug.layer] = sug.role;
          marks[sug.layer] = "AI suggestion";
        }
      }
      draw();
      if (!r.suggestions.length) alert("No suggestions came back.");
    } catch (err) {
      alert(err.message);
    } finally {
      e.target.disabled = false;
    }
  };
  return h(
    "details",
    { class: "panel", open: !ex.geometry && Object.keys(chosen).length ? true : null },
    h("summary", {}, `Layers (${Object.keys(chosen).length}): what each holds`),
    h("p", { class: "hint" }, "Walls and rooms are read from the layers marked wall (and column). Lines on layers marked edge (the outline of a cut-out, courtyard or void) close a space without being a wall: that side of the space is open, so no wall finish is measured on it. Roles are guessed from the layer names; correct them and read again. AI suggestions send the layer names only."),
    ex.unlayered && Object.keys(chosen).length ? h("p", { class: "notes" }, "This PDF has no CAD layers. The “(no layer)” groups were made by the reader from how the lines are drawn: wall faces are heavy lines in parallel pairs, door swings open arcs, windows thin lines in wall gaps, and dashed, thin and unpaired heavy lines are set aside. Give a group another role if it is wrong.") : null,
    Object.keys(chosen).length
      ? h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Layer"), h("th", {}, "Role"), h("th"))), rows)
      : h("p", { class: "muted" }, ex.unlayered ? "The PDF has no layers. Set the scale: the reader then sorts its lines by pen, dash pattern and shape into groups that can be given roles here. Or export it from CAD with layers." : "The PDF has no layers: export it from CAD with layers (PDF/A off, layers on)."),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: reread }, "Read again with these roles"), h("button", { onclick: suggest }, "Suggest roles (AI)")),
  );
}

function groupBy(list, key) {
  const map = new Map();
  for (const item of list) {
    const k = key(item);
    if (!map.has(k)) map.set(k, []);
    map.get(k).push(item);
  }
  return map;
}

function viewer(ex, lines = null) {
  const W = ex.width_pt;
  const H = ex.height_pt;
  const g = ex.geometry;
  const rect = (b, cls, pad = 1.5, tip = null) => s("rect", { x: b[0] - pad, y: b[1] - pad, width: b[2] - b[0] + 2 * pad, height: b[3] - b[1] + 2 * pad, class: cls }, tip ? s("title", {}, tip) : null);
  const layers = {};
  if (g) {
    layers.spaces = s("g", {}, g.spaces.map((sp) => s("polygon", { points: sp.polygon.map((p) => p.join(",")).join(" "), class: sp.name ? "ov-space" : "ov-space unnamed" }, s("title", {}, `${sp.name ?? "no label"} · ${sp.length_mm} × ${sp.breadth_mm} · ${sp.area_m2.toFixed(3)} m²`))));
    layers.walls = s("g", {}, g.walls.map((w) => rect(w.bbox, "ov-wall", 0, `${w.description} · ${w.length_mm} × ${w.thickness_mm}`)));
    layers.openings = s("g", {}, g.openings.map((o) => rect(o.bbox, o.tag ? "ov-opening" : "ov-opening untagged", 0.5, `${o.tag ?? "no tag"} · ${o.width_mm}`)));
    if (g.unexplained_gaps.length) layers.gaps = s("g", {}, g.unexplained_gaps.map((b) => rect(b, "ov-gap", 2, "gap in one wall face")));
    if (g.open_areas?.length) layers.open = s("g", {}, g.open_areas.map((b) => rect(b, "ov-open", 0, "open area: closed only by edge or boundary lines, not a room")));
  }
  const drawnLines = s("g");
  if (lines) layers.boundaries = drawnLines;
  const showLines = () => drawnLines.replaceChildren(...lines.map((l, i) => s("line", { x1: l[0], y1: l[1], x2: l[2], y2: l[3], class: "ov-boundary" }, s("title", {}, `boundary line ${i + 1}`))));
  if (lines) showLines();
  if (ex.region) layers.region = s("g", {}, rect(ex.region, "ov-region", 0, "the plan region read"));
  if (ex.stroke_text?.length) layers["text as lines"] = s("g", {}, ex.stroke_text.map((t) => rect(t.bbox, t.text ? "ov-stroke" : "ov-stroke unread", 1, t.text ? `text drawn as lines, read by local OCR: ${t.text}` : "text drawn as lines, not read")));
  layers.schedule = s("g", {}, ex.schedules.map((sc) => rect(sc.bbox, "ov-schedule", 4)));
  layers.tags = s("g", {}, ex.tags.map((t) => rect(t.bbox, t.in_schedule ? "ov-tag" : "ov-tag unknown")));
  layers.labels = s("g", {}, ex.rooms.map((r) => rect(r.bbox, r.name ? "ov-room" : "ov-room unnamed")));
  const hi = s("g");
  const measure = s("g");
  const svg = s(
    "svg",
    { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "xMidYMid meet" },
    s("image", { href: `${projectUrl(`/drawings/${encodeURIComponent(state.drawingId)}/page.png`)}`, x: 0, y: 0, width: W, height: H }),
    Object.values(layers),
    hi,
    measure,
  );
  // A cropped drawing opens on its region.
  const home = () => {
    if (!ex.region) return { x: 0, y: 0, w: W, h: H };
    const [x0, y0, x1, y1] = ex.region;
    const pad = Math.max(10, (x1 - x0) * 0.05, (y1 - y0) * 0.05);
    return { x: x0 - pad, y: y0 - pad, w: x1 - x0 + 2 * pad, h: y1 - y0 + 2 * pad };
  };
  let vb = home();
  const setVb = () => svg.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
  setVb();
  const toSvg = (e) => {
    const p = svg.createSVGPoint();
    p.x = e.clientX;
    p.y = e.clientY;
    return p.matrixTransform(svg.getScreenCTM().inverse());
  };

  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const p = toSvg(e);
    const k = e.deltaY < 0 ? 0.8 : 1.25;
    const w = Math.min(Math.max(vb.w * k, W / 200), W * 2);
    const f = w / vb.w;
    vb = { x: p.x - (p.x - vb.x) * f, y: p.y - (p.y - vb.y) * f, w, h: vb.h * f };
    setVb();
  }, { passive: false });

  let drag = null;
  let tool = null; // "measure", "boundary" or "crop": two clicks each
  let start = null;
  let measured = null;
  let cropped = null; // a region drawn with the crop tool, not yet read
  let onCrop = () => {};
  const readout = h("div", { class: "readout" }, "Scroll to zoom, drag to pan; hover a shape for its size.");
  const mm = (d) => (ex.scale.mm_per_pt ? `≈ ${Math.round(d * ex.scale.mm_per_pt)} mm` : "scale not set");
  svg.addEventListener("pointerdown", (e) => {
    if (tool === "crop") {
      const p = toSvg(e);
      if (!start) {
        start = p;
        measure.replaceChildren(s("circle", { cx: p.x, cy: p.y, r: 2, class: "ov-crop" }));
        readout.textContent = "Now click the opposite corner of the plan.";
      } else {
        const box = [Math.min(start.x, p.x), Math.min(start.y, p.y), Math.max(start.x, p.x), Math.max(start.y, p.y)].map((v) => Math.round(v * 100) / 100);
        cropped = box;
        measure.replaceChildren(rect(box, "ov-crop", 0));
        readout.textContent = "Region drawn. Read it under Plan region.";
        start = null;
        onCrop();
      }
      return;
    }
    if (tool === "boundary") {
      const p = toSvg(e);
      if (!start) {
        start = p;
        measure.replaceChildren(s("circle", { cx: p.x, cy: p.y, r: 2, class: "ov-boundary" }));
        readout.textContent = "Now click the other end of the open side.";
      } else {
        // Horizontal or vertical, whichever the two clicks are nearer to.
        const across = Math.abs(p.x - start.x) >= Math.abs(p.y - start.y);
        const line = across ? [start.x, start.y, p.x, start.y] : [start.x, start.y, start.x, p.y];
        lines.push(line.map((v) => Math.round(v * 100) / 100));
        measure.replaceChildren();
        showLines();
        onLines();
        readout.textContent = `Boundary line ${lines.length} drawn (${mm(Math.abs(line[2] - line[0]) + Math.abs(line[3] - line[1]))}). Read again under Boundary lines to use it.`;
        start = null;
      }
      return;
    }
    if (tool === "measure") {
      const p = toSvg(e);
      if (!start) {
        start = p;
        measure.replaceChildren();
      } else {
        const d = Math.hypot(p.x - start.x, p.y - start.y);
        measured = d;
        measure.replaceChildren(s("line", { x1: start.x, y1: start.y, x2: p.x, y2: p.y, class: "ov-measure" }));
        readout.textContent = ex.scale.mm_per_pt
          ? `Distance ≈ ${Math.round(d * ex.scale.mm_per_pt)} mm at 1:${+ex.scale.ratio.toFixed(2)} (check against a dimension; a wrong scale can be set from this line under Scale).`
          : "Scale not calibrated: enter this line's real length under Scale to set it.";
        start = null;
      }
      return;
    }
    drag = { x: e.clientX, y: e.clientY, vb: { ...vb } };
    svg.setPointerCapture(e.pointerId);
  });
  svg.addEventListener("pointermove", (e) => {
    if (!drag) return;
    // With "meet", one screen pixel spans the larger of the two axis ratios.
    const ratio = Math.max(drag.vb.w / svg.clientWidth, drag.vb.h / svg.clientHeight);
    vb = { ...drag.vb, x: drag.vb.x - (e.clientX - drag.x) * ratio, y: drag.vb.y - (e.clientY - drag.y) * ratio };
    setVb();
  });
  svg.addEventListener("pointerup", () => (drag = null));

  const toggles = Object.entries(layers).map(([name, layer]) =>
    h("label", {}, h("input", { type: "checkbox", checked: true, onchange: (e) => (layer.style.display = e.target.checked ? "" : "none") }), ` ${name}`),
  );
  const hints = { measure: "Click two points to measure.", boundary: "Click the two ends of an open side (a line clicked a little short of a wall is taken to it).", crop: "Click two opposite corners around one plan." };
  const tools = {};
  const toolToggle = (name) => {
    tools[name] = h("input", { type: "checkbox", onchange: (e) => {
      tool = e.target.checked ? name : null;
      for (const [other, box] of Object.entries(tools)) if (other !== name) box.checked = false;
      start = null;
      measure.replaceChildren(...(cropped && tool === "crop" ? [rect(cropped, "ov-crop", 0)] : []));
      svg.classList.toggle("measuring", tool !== null);
      readout.textContent = hints[tool] || "Scroll to zoom, drag to pan.";
    } });
    return h("label", {}, tools[name], ` ${name}`);
  };
  const reset = h("button", { class: "small", onclick: () => { vb = home(); setVb(); hi.replaceChildren(); } }, "Fit");
  const whole = ex.region ? h("button", { class: "small", onclick: () => { vb = { x: 0, y: 0, w: W, h: H }; setVb(); } }, "Whole page") : null;

  let onLines = () => {};
  const el = h("div", { class: "viewer" }, svg, h("div", { class: "toolbar" }, toggles, toolToggle("measure"), lines ? toolToggle("boundary") : null, toolToggle("crop"), reset, whole), readout);
  return {
    el,
    measured: () => measured,
    cropped: () => cropped,
    // The region panel offers to read a region when one is drawn.
    onCrop(fn) {
      onCrop = fn;
    },
    // The boundary panel redraws its list when a line is drawn, and the viewer when one goes.
    onLines(fn) {
      onLines = fn;
    },
    showLines,
    highlight(boxes) {
      if (!boxes.length) return;
      hi.replaceChildren(...boxes.map((b) => rect(b, "ov-highlight", 4)));
      const x0 = Math.min(...boxes.map((b) => b[0]));
      const y0 = Math.min(...boxes.map((b) => b[1]));
      const x1 = Math.max(...boxes.map((b) => b[2]));
      const y1 = Math.max(...boxes.map((b) => b[3]));
      const pad = Math.max(40, (x1 - x0) * 0.25, (y1 - y0) * 0.25);
      vb = { x: x0 - pad, y: y0 - pad, w: x1 - x0 + 2 * pad, h: y1 - y0 + 2 * pad };
      setVb();
    },
  };
}

// ---------------------------------------------------------------------------------------------
// Rooms

async function viewRooms() {
  const m = state.model;
  m.rooms = m.rooms || [];
  await evidence();
  const finishCols = ROOM_CALCULATORS.map((calc) => ({
    label: calc.replace("_", " "),
    help: `Finish key measured by a ${calc} BOQ item`,
    list: `fin-${calc}`,
    width: 90,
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
    width: 110,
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
  return [
    panel(
      "Rooms",
      h("p", { class: "hint" }, "One row per group of identical rooms (Count). Finishes link a room to BOQ items: a room with flooring = vitrified is measured by the flooring item whose finish is vitrified. A room with no finishes is not measured. ◎ shows where the room was read."),
      ROOM_CALCULATORS.map((c) => datalist(`fin-${c}`, finishKeys(c))),
      editTable(m.rooms, [
        evidenceButton((r) => r.id),
        { label: "Id", key: "id", required: true, width: 150 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 70 },
        { label: "Name", key: "name", required: true, width: 120 },
        { label: "L (mm)", key: "length_mm", type: "int", required: true, num: true, width: 70 },
        { label: "B (mm)", key: "breadth_mm", type: "int", required: true, num: true, width: 70 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 50 },
        { label: "Plaster ht", key: "plaster_height_mm", type: "int", num: true, help: "Overrides the level's plaster height", width: 70 },
        { label: "Skirting ht", key: "skirting_height_mm", type: "int", num: true, width: 70 },
        { label: "Dado ht", key: "dado_height_mm", type: "int", num: true, width: 70 },
        ...finishCols,
        cutouts,
        { label: "Wall lengths", key: "wall_lengths_mm", type: "intlist", dropEmpty: true, width: 110, help: "For non-rectangular rooms: each wall face length (replaces 2 × (L + B))" },
        provCol,
      ], {
        newRow: () => ({ id: `R${m.rooms.length + 1}`, level: m.levels?.[0]?.id ?? null, name: null, length_mm: null, breadth_mm: null, count: 1, finishes: {} }),
        addLabel: "Add room",
      }),
    ),
    roomLinesPanel(),
    bulkFinishes(),
    aiFinishes(),
  ];
}

function bulkFinishes() {
  const m = state.model;
  const names = [...new Set(m.rooms.map((r) => r.name).filter(Boolean))].sort(natural);
  const name = h("select", {}, names.map((n) => h("option", { value: n }, `${n} (${m.rooms.filter((r) => r.name === n).length})`)));
  const calc = h("select", {}, ROOM_CALCULATORS.map((c) => h("option", { value: c }, c)));
  const key = h("input", { list: "fin-flooring", placeholder: "finish key", style: "width:140px" });
  calc.addEventListener("change", () => key.setAttribute("list", `fin-${calc.value}`));
  const applyAll = () => {
    const rooms = m.rooms.filter((r) => r.name === name.value);
    if (!rooms.length) return;
    for (const r of rooms) {
      r.finishes = r.finishes || {};
      if (key.value.trim()) r.finishes[calc.value] = key.value.trim();
      else delete r.finishes[calc.value];
    }
    changed();
    render();
  };
  return panel(
    "Set a finish for every room of one name",
    h("div", { class: "row" }, field("Room name", name), field("Calculator", calc), field("Finish key (empty clears it)", key), h("button", { onclick: applyAll, disabled: !names.length }, "Apply")),
  );
}

function aiFinishes() {
  const out = h("div");
  const ask = async (e) => {
    e.target.disabled = true;
    out.replaceChildren(h("p", { class: "muted" }, "Asking…"));
    try {
      await flush();
      const r = await api("POST", projectUrl("/ai/finishes"));
      out.replaceChildren(finishSuggestions(r.suggestions));
    } catch (err) {
      out.replaceChildren(h("p", { class: "err" }, err.message));
    } finally {
      e.target.disabled = false;
    }
  };
  return panel(
    "Suggest finishes (AI)",
    h("p", { class: "hint" }, "Suggests a finish of each kind for each room name, from the BOQ items that have finish keys. Sends the room names and those item descriptions only. Nothing changes until you accept."),
    h("button", { onclick: ask }, "Suggest finishes"),
    out,
  );
}

function finishSuggestions(suggestions) {
  if (!suggestions.length) return h("p", { class: "muted" }, "No suggestions. Give BOQ items a calculator and finish key first.");
  const accepted = new Set(suggestions.map((_, i) => i));
  const apply = async () => {
    let n = 0;
    for (const i of accepted) {
      const sug = suggestions[i];
      for (const r of state.model.rooms.filter((x) => x.name === sug.name)) {
        r.finishes = { ...(r.finishes || {}), ...sug.finishes };
        n += 1;
      }
    }
    await saveWithReason(`AI finish suggestions accepted for ${n} room group(s)`);
    render();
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
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: apply }, "Accept ticked suggestions")),
  );
}

// ---------------------------------------------------------------------------------------------
// Openings and walls

async function viewOpenings() {
  const m = state.model;
  m.opening_types = m.opening_types || [];
  m.openings = m.openings || [];
  await evidence();
  const roomsOn = (op) => (m.rooms || []).filter((r) => r.level === op.level).map((r) => [r.id, `${r.id} (${r.name ?? "?"})`]);
  const wallsOn = (op) => (m.walls || []).filter((w) => w.level === op.level).map((w) => [w.id, `${w.id} – ${w.description ?? ""}`]);
  const spaceCol = (i) => ({
    label: `Room ${i + 1}`,
    type: "select",
    options: roomsOn,
    width: 150,
    get: (op) => op.spaces?.[i] ?? null,
    set: (op, v) => {
      const spaces = [op.spaces?.[0] ?? null, op.spaces?.[1] ?? null];
      spaces[i] = v;
      op.spaces = spaces.filter(Boolean);
    },
  });
  const typeInfo = (op) => {
    const t = m.opening_types.find((x) => x.tag === op.type);
    return t ? `${t.kind ?? "?"} ${t.width_mm}×${t.height_mm}` : "not in schedule";
  };
  return [
    panel(
      "Opening types (schedule)",
      h("p", { class: "hint" }, "Sizes in mm. Sill is the height of the opening's bottom above floor level (0 for doors)."),
      editTable(m.opening_types, [
        evidenceButton((t) => t.tag),
        { label: "Tag", key: "tag", required: true, width: 60 },
        { label: "Kind", key: "kind", type: "select", options: KINDS, required: true },
        { label: "Width", key: "width_mm", type: "int", required: true, num: true, width: 70 },
        { label: "Height", key: "height_mm", type: "int", required: true, num: true, width: 70 },
        { label: "Sill", key: "sill_mm", type: "int", required: true, num: true, width: 70 },
        { label: "Leaves", key: "leaves", type: "int", num: true, dropEmpty: true, width: 50, placeholder: "1", help: "Shutter leaves (2 for a double door); counted by door/window items set to count leaves" },
        provCol,
      ], { newRow: () => ({ tag: null, kind: null, width_mm: null, height_mm: null, sill_mm: null }), addLabel: "Add type" }),
    ),
    panel(
      "Openings",
      h("p", { class: "hint" }, "Count openings of one type that connect the same rooms. Room 1 and Room 2 are the rooms on either side (one room for an external wall). Wall thickness is needed for door sills and jambs when no host wall is given. Split a row to assign different rooms."),
      datalist("fin-floor-op", finishKeys("flooring")),
      editTable(m.openings, [
        evidenceButton((o) => o.id),
        { label: "Id", key: "id", required: true, width: 110 },
        { label: "Type", key: "type", type: "select", options: () => m.opening_types.map((t) => t.tag), required: true, redraw: true },
        { label: "Size", type: "readonly", get: typeInfo },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, redraw: true },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 50 },
        spaceCol(0),
        spaceCol(1),
        { label: "Host wall", key: "wall", type: "select", options: wallsOn },
        { label: "Wall thk (mm)", key: "wall_thickness_mm", type: "int", num: true, width: 70 },
        { label: "Sill finish", key: "sill_finish", list: "fin-floor-op", width: 90, help: "Floor finish that gets the door-sill strip when the two rooms differ" },
        provCol,
      ], {
        newRow: () => ({ id: `O${m.openings.length + 1}`, type: null, level: m.levels?.[0]?.id ?? null, count: 1, spaces: [] }),
        addLabel: "Add opening",
        extra: h("span", { class: "muted" }, "Tip: to split a group, add a row with the same type and reduce the first row's count."),
      }),
    ),
  ];
}

// The grid line a wall read from the drawing lies on ("Grid no. - B/1 to 2"), if any.
function wallGridLine(w) {
  const on = /^Grid no\. - ([^/,]+)\//.exec(w.description || "");
  return on ? on[1].trim() : null;
}

function bulkWalls() {
  const m = state.model;
  const walls = m.walls;
  const opt = (value, text) => h("option", { value }, text);
  const level = h("select", {}, [opt("", "every level"), ...(m.levels || []).map((l) => opt(l.id, `${l.id}${l.name ? " " + l.name : ""}`))]);
  const sizes = [...new Set(walls.map((w) => w.thickness_mm).filter(Boolean))].sort((a, b) => a - b);
  const thickness = h("select", {}, [opt("", "any thickness"), ...sizes.map((t) => opt(String(t), `${t} mm`))]);
  const lines = [...new Set(walls.map(wallGridLine).filter(Boolean))].sort(natural);
  const grid = h("select", {}, [opt("", "any grid line"), ...lines.map((g) => opt(g, `on grid line ${g}`))]);
  const height = h("input", { type: "number", min: 1, step: 1, placeholder: "empty: the level's", style: "width:140px" });
  const material = h("input", { placeholder: "unchanged", style: "width:100px" });
  const count = h("span", { class: "muted" });
  const problem = h("span", { class: "err" });
  const matching = () =>
    walls.filter(
      (w) =>
        (!level.value || w.level === level.value) &&
        (!thickness.value || String(w.thickness_mm) === thickness.value) &&
        (!grid.value || wallGridLine(w) === grid.value),
    );
  const update = () => (count.textContent = ` ${matching().length} of ${walls.length} wall(s) match.`);
  for (const c of [level, thickness, grid]) c.addEventListener("change", update);
  update();
  const apply = () => {
    const chosen = matching();
    const ht = height.value.trim();
    if (ht && !(Number.isInteger(Number(ht)) && Number(ht) > 0)) {
      problem.textContent = " The height is a whole number of mm.";
      return;
    }
    if (!chosen.length) return;
    for (const w of chosen) {
      if (ht) w.height_mm = Number(ht);
      else delete w.height_mm;
      if (material.value.trim()) w.material = material.value.trim();
    }
    changed();
    render();
  };
  return panel(
    "Set the height or material of many walls",
    h("p", { class: "hint" }, "Choose walls by level, thickness and grid line, then set their brick height (e.g. floor to beam bottom under a deeper beam, or 2100 for toilet partitions). An empty height clears it, so the level's brick height applies. Walls without a grid line in their description are matched by level and thickness only."),
    h("div", { class: "row" }, field("Level", level), field("Thickness", thickness), field("Grid line", grid), field("Height (mm)", height), field("Material", material), h("button", { onclick: apply, disabled: !walls.length }, "Apply"), count, problem),
  );
}

async function viewWalls() {
  const m = state.model;
  m.walls = m.walls || [];
  await evidence();
  return [bulkWalls(), panel(
    "Walls (brickwork)",
    h("p", { class: "hint" }, "Walls are measured by brickwork items selected by material and thickness. Walls read from the drawing are split at junctions; each junction square is counted once (at a corner in the horizontal wall, at a T junction in the wall running through), also where the walls were drawn as overlapping rectangles. Material is brick unless you say otherwise."),
    editTable(m.walls, [
      evidenceButton((w) => w.id),
      { label: "Id", key: "id", required: true, width: 90 },
      { label: "Level", key: "level", type: "select", options: levelOptions, required: true },
      { label: "Description", key: "description", required: true, width: 220 },
      { label: "Length (mm)", key: "length_mm", type: "int", required: true, num: true, width: 80 },
      { label: "Thickness (mm)", key: "thickness_mm", type: "int", required: true, num: true, width: 80 },
      { label: "Height (mm)", key: "height_mm", type: "int", num: true, width: 80, help: "Overrides the level's brick height" },
      { label: "Material", key: "material", placeholder: "brick", dropEmpty: true, width: 80 },
      { label: "Count", key: "count", type: "int", num: true, width: 50, placeholder: "1", dropEmpty: true },
      provCol,
    ], {
      newRow: () => ({ id: `W${m.walls.length + 1}`, level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, thickness_mm: 230, material: "brick", count: 1 }),
      addLabel: "Add wall",
    }),
  )];
}

// ---------------------------------------------------------------------------------------------
// BOQ items

const TYPICAL_ITEMS = [
  { description: "Flooring with vitrified tiles", unit: "Sqm", calculator: "flooring", finish: "vitrified" },
  { description: "Skirting with vitrified tiles", unit: "Sqm", calculator: "skirting", finish: "vitrified" },
  { description: "Glazed wall tiles in dado", unit: "Sqm", calculator: "dado", finish: "ceramic" },
  { description: "12 mm cement plaster to walls", unit: "Sqm", calculator: "wall_plaster", finish: "plaster12" },
  { description: "Acrylic emulsion paint to walls", unit: "Sqm", calculator: "wall_paint", finish: "emulsion" },
  { description: "6 mm cement plaster to ceiling", unit: "Sqm", calculator: "ceiling_plaster", finish: "plaster6" },
  { description: "Brickwork in superstructure", unit: "Cum", calculator: "brickwork", material: "brick", thickness_mm: [230] },
  { description: "Door shutters", unit: "Sqm", calculator: "openings", kinds: ["door"] },
  { description: "Windows and ventilators", unit: "Sqm", calculator: "openings", kinds: ["window", "ventilator"] },
];

// A list of words typed as "D1, D2" or "door window".
const wordList = (v) => {
  const words = v.split(/[\s,;]+/).filter(Boolean);
  return words.length ? words : null;
};
// What an item's "also" parts measure, e.g. "skirting vitrified".
const partsText = (i) => (i.also || []).map((p) => [p.calculator, p.finish, p.thickness_mm?.join("/"), p.tags?.join("/"), p.kinds?.join("/")].filter(Boolean).join(" ")).join("; ");

function viewBoq() {
  const m = state.model;
  m.boq_items = m.boq_items || [];
  const allFinishes = [...new Set((m.rooms || []).flatMap((r) => Object.values(r.finishes || {})))];
  const addTypical = h("button", { onclick: () => {
    if (!confirm(`Add ${TYPICAL_ITEMS.length} typical items? Enter each item's BOQ number and check its description and unit.`)) return;
    for (const t of TYPICAL_ITEMS) m.boq_items.push({ code: null, ...structuredClone(t) });
    changed();
    render();
  } }, "Add typical items");
  return [
    panel(
      "BOQ items",
      h("p", { class: "hint" }, "Each item picks a calculator. Room calculators measure the rooms whose finish for that calculator equals the item's finish key. Brickwork items select walls by material and thickness (e.g. 230 or 115, 75). Door/window items (openings) select opening types by tag (D1, D2) or kind (door, window) and give one line per type and level: in Sqm width × height (the shutter, with a frame width), in Nos the openings (or their leaves), in Rmt the frame length."),
      datalist("dl-finishes", allFinishes),
      editTable(m.boq_items, [
        { label: "BOQ no.", key: "code", required: true, width: 70 },
        { label: "Description", key: "description", required: true, width: 320 },
        { label: "Unit", key: "unit", type: "select", options: UNITS, required: true },
        { label: "Calculator", key: "calculator", type: "select", options: CALCULATORS, required: true },
        { label: "Finish key", key: "finish", list: "dl-finishes", width: 100 },
        { label: "Material", key: "material", width: 70 },
        { label: "Thickness (mm)", key: "thickness_mm", type: "intlist", width: 80 },
        { label: "Tags", key: "tags", parse: wordList, dropEmpty: true, width: 90, help: "Door/window items: opening type tags, e.g. D1, D2" },
        { label: "Kinds", key: "kinds", parse: (v) => wordList(v.toLowerCase()), dropEmpty: true, width: 90, help: `Door/window items: kinds of opening (${KINDS.join(", ")})` },
        { label: "Frame (mm)", key: "frame_mm", type: "int", num: true, dropEmpty: true, width: 60, help: "Door/window items in Sqm: measure the shutter inside a frame this wide" },
        {
          label: "Count",
          type: "select",
          options: [["leaves", "leaves"]],
          placeholder: "openings",
          help: "Door/window items in Nos: count openings, or the leaves of each",
          get: (i) => (i.per_leaf ? "leaves" : null),
          set: (i, v) => {
            if (v) i.per_leaf = true;
            else delete i.per_leaf;
          },
        },
        { label: "Also measures", type: "readonly", get: (i) => partsText(i), help: "Further calculators under this item (set in the model file)" },
        { label: "Extra lines", type: "readonly", get: (i) => (i.extra_lines?.length ? `${i.extra_lines.length} (below)` : "") },
      ], {
        newRow: () => ({ code: null, description: null, unit: "Sqm", calculator: null, finish: null }),
        addLabel: "Add item",
        extra: addTypical,
      }),
    ),
    itemLinesPanel(),
    boqImport(),
    aiBoq(),
  ];
}

// Extra measurement lines: what the drawing cannot give (column offsets, a ledge, an item measured
// by hand). Nos may be negative for a deduction; the engine computes every quantity.
function lineCols(withLevel) {
  const nos = {
    label: "Nos",
    key: "nos",
    num: true,
    required: true,
    width: 60,
    help: "Number (negative for a deduction, e.g. -2)",
    parse: (v) => (v === "" ? null : /^-?\d+(\.\d+)?$/.test(v) ? Number(v) : v),
  };
  const mm = (label, key) => ({ label, key, type: "int", num: true, dropEmpty: true, width: 70 });
  return [
    ...(withLevel ? [{ label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 70 }] : []),
    { label: "Description", key: "description", required: true, width: 260 },
    nos,
    mm("L (mm)", "length_mm"),
    mm("B (mm)", "breadth_mm"),
    mm("H (mm)", "height_mm"),
    { label: "Note", key: "note", dropEmpty: true, width: 160 },
  ];
}

function linesEditor(owner, key, withLevel, empty) {
  owner[key] = owner[key] || [];
  return editTable(owner[key], lineCols(withLevel), {
    newRow: () => ({ ...(withLevel ? { level: state.model.levels?.[0]?.id ?? null } : {}), description: null, nos: 1 }),
    addLabel: "Add line",
    empty,
  });
}

function itemLinesPanel() {
  const items = state.model.boq_items || [];
  const box = h("div");
  const pick = h("select", {}, items.map((it, i) => h("option", { value: i }, `${it.code ?? "?"} – ${(it.description ?? "").slice(0, 70)}${it.extra_lines?.length ? ` (${it.extra_lines.length})` : ""}`)));
  const draw = () => {
    const item = items[Number(pick.value)];
    box.replaceChildren(item ? linesEditor(item, "extra_lines", true, "No extra lines for this item.") : h("p", { class: "muted" }, "Add a BOQ item first."));
  };
  pick.addEventListener("change", draw);
  draw();
  return panel(
    "Extra measurement lines",
    h("p", { class: "hint" }, "Lines added to an item as written. Quantity = Nos × each dimension given: L × B for Sqm, L × B × H for Cum, L alone for Rmt, none for Nos. A manual item is measured only by these lines. Use a negative Nos for a deduction."),
    field("BOQ item", pick),
    box,
  );
}

function roomLinesPanel() {
  const rooms = state.model.rooms || [];
  const box = h("div");
  const pick = h("select", {}, rooms.map((r, i) => h("option", { value: i }, `${r.id} – ${r.name ?? ""}`)));
  const calc = h("select", {}, ROOM_CALCULATORS.map((c) => h("option", { value: c }, c.replace("_", " "))));
  const draw = () => {
    const room = rooms[Number(pick.value)];
    if (!room) return box.replaceChildren(h("p", { class: "muted" }, "Add a room first."));
    room.extra_lines = room.extra_lines || {};
    const lines = room.extra_lines;
    const holder = { lines: lines[calc.value] || [] };
    const table = linesEditor(holder, "lines", false, `No extra ${calc.value.replace("_", " ")} lines for this room.`);
    // Keep the room's mapping tidy: an empty list is removed, a new one attached.
    table.addEventListener("change", () => sync(), true);
    table.addEventListener("click", () => setTimeout(sync), true);
    const sync = () => {
      if (holder.lines.length) lines[calc.value] = holder.lines;
      else delete lines[calc.value];
      if (!Object.keys(lines).length) delete room.extra_lines;
    };
    box.replaceChildren(table);
  };
  pick.addEventListener("change", draw);
  calc.addEventListener("change", draw);
  draw();
  return panel(
    "Extra lines for a room",
    h("p", { class: "hint" }, "Added where that calculator measures the room, only if the room has a finish for it. Nos is the total for the whole row of rooms (it is not multiplied by Count). Quantity = Nos × each dimension given; use a negative Nos for a deduction."),
    h("div", { class: "row" }, field("Room", pick), field("Calculator", calc)),
    box,
  );
}

function boqImport() {
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm,.csv" });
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
      out.replaceChildren(h("p", { class: "err" }, e.message), sheets ? h("button", { onclick: () => read(null) }, "Read every sheet") : null);
    }
  };
  file.addEventListener("change", () => read(null));
  return panel(
    "Import items from the BOQ file",
    h("p", { class: "hint" }, "Reads item numbers, descriptions and units from the department's BOQ (.xlsx or .csv). Quantities and rates in the file are ignored. Choose a calculator for each item afterwards, or ask the AI helper."),
    field("BOQ file", file),
    out,
  );
}

function sheetPicker(r, reread) {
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
      m.boq_items.push({ code: row.code, description: row.description, unit: row.unit, calculator: null });
    }
    await saveWithReason(`BOQ imported: ${ticked.size} item(s)`);
    render();
  };
  const where = r.sheets.length ? ` on sheet${many ? "s" : ""} ${r.sheets.join(", ")}` : "";
  return h(
    "div",
    {},
    reread ? sheetPicker(r, reread) : null,
    h("p", { class: "notes" }, `${r.rows.length} item(s) found${where}; ${r.skipped_headings} heading line(s) skipped. `, r.notes.join(" ")),
    h("div", { class: "table-wrap", style: "max-height:40vh" }, table(["", "BOQ no.", "Description", "Unit", ...(many ? ["Sheet, row"] : [])], r.rows.map((row, i) => h(
      "tr",
      {},
      h("td", {}, h("input", { type: "checkbox", checked: ticked.has(i), onchange: (e) => (e.target.checked ? ticked.add(i) : ticked.delete(i)) })),
      h(
        "td",
        {},
        fmt(row.code),
        have.has(String(row.code)) ? h("span", { class: "prov" }, " already in") : null,
        row.clash ? h("span", { class: "warn" }, " number used twice") : null,
      ),
      h("td", {}, row.description),
      h("td", {}, row.unit ?? h("span", { class: "err" }, `${row.unit_text} ?`)),
      many ? h("td", { class: "muted" }, `${row.sheet}, ${row.row}`) : null,
    )))),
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
      await flush();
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
  return panel(
    "Suggest calculators (AI)",
    h("p", { class: "hint" }, "Suggests the calculator, finish key, material and thickness of each BOQ item from its description. Sends item numbers, units and descriptions only. Nothing changes until you accept."),
    h("button", { onclick: ask }, "Suggest for all items"),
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
        ? [h("strong", {}, sg.calculator), sg.finish ? ` · finish ${sg.finish}` : "", sg.material ? ` · ${sg.material}` : "", sg.thickness_mm ? ` · ${sg.thickness_mm.join(", ")} mm` : "", sg.kinds ? ` · ${sg.kinds.join(", ")}` : ""]
        : h("span", { class: "muted" }, "not measured here (tick to remove it from the list)")),
      h("td", { class: "num" }, pct(sg.confidence)),
      h("td", { class: "notes" }, sg.reason, sg.notes.length ? h("div", { class: "err" }, sg.notes.join(" ")) : null),
    )), { num: ["Confidence"] })),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: apply }, "Accept ticked suggestions"), h("span", { class: "prov" }, "AI_INFERRED until you accept")),
  );
}

// ---------------------------------------------------------------------------------------------
// Takeoff, review and export

async function viewTakeoff() {
  const out = h("div");
  const pre = h("div");
  await evidence();
  const run = async () => {
    await flush();
    out.replaceChildren(h("p", { class: "muted" }, "Running…"));
    try {
      state.result = await api("POST", projectUrl("/takeoff"));
      out.replaceChildren(...resultView(state.result));
    } catch (e) {
      state.result = null;
      const problems = e.detail?.problems || [];
      out.replaceChildren(panel("The takeoff cannot run yet", h("p", { class: "err" }, e.message), problems.length ? h("ul", { class: "issues" }, problems.map((p) => h("li", {}, p))) : null));
    }
  };
  const failed = h("p", { class: "err" });
  const fetchFile = async (path, fallback) => {
    failed.textContent = "";
    await flush();
    const res = await fetch(projectUrl(path));
    if (!res.ok) {
      let detail = "";
      try {
        const body = await res.json();
        detail = typeof body.detail === "string" ? body.detail : body.detail?.message || "";
      } catch (_) {}
      failed.textContent = detail || "Run the takeoff first and fix the problems it lists.";
      return;
    }
    const blob = await res.blob();
    const name = /filename="?([^"]+)"?/.exec(res.headers.get("Content-Disposition") || "")?.[1] || fallback;
    const a = h("a", { href: URL.createObjectURL(blob), download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  };
  const download = () => fetchFile("/export.xlsx", "measurement.xlsx");
  const exportCheck = async () => {
    await flush();
    const p = await api("GET", projectUrl("/preflight"));
    pre.replaceChildren(panel(
      p.ready ? "Ready to export" : "Not ready to issue",
      p.blocking.length ? [h("h3", { class: "err" }, "Must be fixed"), h("ul", { class: "issues" }, p.blocking.map((b) => h("li", {}, b)))] : null,
      p.warnings.length ? [h("h3", {}, "Check before issuing"), h("ul", { class: "issues" }, p.warnings.map((w) => h("li", {}, w)))] : null,
      h("div", { class: "row" },
        h("button", { class: p.ready ? "primary" : null, onclick: () => { pre.replaceChildren(); download(); }, disabled: !p.counts?.lines }, p.ready ? "Download Excel" : "Download anyway (marked as draft lines)"),
        h("button", { onclick: () => pre.replaceChildren() }, "Close")),
    ));
  };
  if (state.result) out.append(...resultView(state.result));
  else run();
  return [
    panel(
      "Takeoff",
      h("p", { class: "hint" }, "Quantities are computed by the takeoff engine from the model, using the rule set. Lines marked NEEDS REVIEW or MISSING INFO say why; MISSING INFO lines are left out of the totals until the input is given. Tick lines you have checked against the drawing and verify them; a verification lapses if the line changes."),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: run }, "Run takeoff"), h("button", { onclick: exportCheck }, "Export Excel…"), h("button", { onclick: () => fetchFile("/markup.pdf", "markup.pdf"), title: "The drawings with every room, wall and opening read from them outlined and labelled with the Refs of the lines that use it" }, "Marked-up drawing (PDF)"), h("a", { class: "button", href: projectUrl("/model.yaml") }, "Download model.yaml")),
      failed,
    ),
    pre,
    out,
  ];
}

async function verifyLines(fingerprints, verified) {
  if (!fingerprints.length) return alert("Tick the lines first.");
  try {
    await api("POST", projectUrl("/review"), { fingerprints, verified });
    state.selected.clear();
    state.result = await api("POST", projectUrl("/takeoff"));
    render();
  } catch (e) {
    alert(e.message);
  }
}

function resultView(r) {
  const body = h("tbody");
  const verifiable = (ln) => ["CALCULATED", "NEEDS_REVIEW"].includes(ln.status) && ln.quantity !== null;
  for (const item of r.items) {
    const open = state.openItems.has(item.code);
    const verifiedCount = item.lines.filter((ln) => ln.status === "VERIFIED").length;
    body.append(h(
      "tr",
      { class: "clickable", onclick: () => { open ? state.openItems.delete(item.code) : state.openItems.add(item.code); render(); } },
      h("td", {}, open ? "▾ " : "▸ ", item.code),
      h("td", {}, item.description),
      h("td", {}, item.unit),
      h("td", { class: "num total" }, item.total),
      h("td", {}, Object.entries(item.level_totals).map(([k, v]) => `${k}: ${v}`).join("  ")),
      h("td", { class: "nowrap" }, badge(item.status), h("span", { class: "prov" }, ` ${verifiedCount}/${item.lines.length} verified`)),
    ));
    if (open) {
      const lineRows = item.lines.map((ln) => h(
        "tr",
        {},
        h("td", {}, verifiable(ln) || ln.status === "VERIFIED"
          ? h("input", { type: "checkbox", checked: state.selected.has(ln.fingerprint), onchange: (e) => (e.target.checked ? state.selected.add(ln.fingerprint) : state.selected.delete(ln.fingerprint)) })
          : null),
        h("td", {}, ln.level),
        h("td", {}, ln.description || h("span", { class: "muted" }, ln.location)),
        ...[ln.nos, ln.length_m, ln.breadth_m, ln.height_m, ln.quantity].map((v) => h("td", { class: "num" }, fmt(v))),
        h("td", {}, badge(ln.status)),
        h("td", {}, ln.sources.some((src) => state.evidence?.[src]) ? h("button", { class: "small", title: "Show on the drawing", onclick: () => showOnDrawing(ln.sources) }, "◎") : null),
        h("td", { class: "notes" }, ln.notes.join(" ")),
      ));
      body.append(h("tr", { class: "sub" }, h("td", { colspan: 6 },
        h("table", {}, h("thead", {}, h("tr", {}, ["", "Level", "Description", "Nos", "L", "B", "H", "Qty", "Status", "", "Notes"].map((t) => h("th", { class: ["Nos", "L", "B", "H", "Qty"].includes(t) ? "num" : null }, t)))), h("tbody", {}, lineRows)),
        h("div", { class: "row", style: "margin-top:6px" },
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => state.selected.has(ln.fingerprint)).map((ln) => ln.fingerprint), true) }, "Verify ticked"),
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => ln.status === "CALCULATED" && ln.quantity !== null).map((ln) => ln.fingerprint), true) }, "Verify all CALCULATED lines"),
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => state.selected.has(ln.fingerprint) && ln.status === "VERIFIED").map((ln) => ln.fingerprint), false) }, "Remove verification of ticked")),
      )));
    }
  }
  const issues = ["ERROR", "WARNING", "INFO"].flatMap((sev) => r.issues.filter((i) => i.severity === sev));
  return [
    panel(
      "Abstract",
      h("p", { class: "notes" }, `Engine ${r.engine_version} · rule set ${r.ruleset.ref} `, badge(r.ruleset.status === "CONFIRMED" ? "CALCULATED" : "NEEDS_REVIEW"), ` ${r.ruleset.status}`),
      r.verifications_lapsed ? h("p", { class: "err" }, `${r.verifications_lapsed} earlier verification(s) no longer match: those lines changed since they were checked.`) : null,
      h("table", {}, h("thead", {}, h("tr", {}, ["BOQ no.", "Description", "Unit", "Quantity", "By level", "Status"].map((t) => h("th", { class: t === "Quantity" ? "num" : null }, t)))), body),
    ),
    panel(
      `Issues (${r.issues.length})`,
      issues.length
        ? table(["", "Code", "Message"], issues.map((i) => h("tr", {}, h("td", {}, badge(i.severity)), h("td", {}, i.code), h("td", {}, i.message))))
        : h("p", { class: "muted" }, "No issues."),
    ),
  ];
}

// ---------------------------------------------------------------------------------------------
// History and audit

async function viewHistory() {
  await flush();
  const [versions, audit] = await Promise.all([api("GET", projectUrl("/history")), api("GET", projectUrl("/audit"))]);
  const restore = async (v) => {
    if (!confirm(`Restore the model as it was at ${new Date(v.time).toLocaleString()} (${v.reason})? The current model is kept as a version too.`)) return;
    const r = await api("POST", projectUrl(`/history/${encodeURIComponent(v.id)}/restore`));
    state.model = r.model;
    state.problems = r.problems;
    state.result = null;
    state.evidence = null;
    render();
  };
  return [
    panel(
      `Earlier versions (${versions.length})`,
      h("p", { class: "hint" }, "A version is kept before every import, drawing applied, accepted suggestion and restore, and every 10 minutes while editing."),
      versions.length
        ? h("div", { class: "table-wrap", style: "max-height:40vh" }, table(["Saved", "Before", "Size", ""], versions.map((v) => h(
            "tr",
            {},
            h("td", { class: "nowrap" }, new Date(v.time).toLocaleString()),
            h("td", {}, v.reason),
            h("td", { class: "num" }, `${Math.ceil(v.bytes / 1024)} KB`),
            h("td", { class: "nowrap" }, h("a", { class: "button small", href: projectUrl(`/history/${encodeURIComponent(v.id)}`), target: "_blank" }, "View"), " ", h("button", { class: "small", onclick: () => restore(v) }, "Restore")),
          )), { num: ["Size"] }))
        : h("p", { class: "muted" }, "No earlier versions yet."),
    ),
    panel(
      "Activity",
      h("p", { class: "hint" }, "What was done in this project, newest first. Drawing content is not recorded here."),
      h("div", { class: "table-wrap", style: "max-height:50vh" }, table(["When", "Action", "Details"], audit.map((a) => h(
        "tr",
        {},
        h("td", { class: "nowrap" }, new Date(a.time).toLocaleString()),
        h("td", {}, a.action),
        h("td", { class: "notes" }, a.detail.join("; ")),
      )))),
    ),
  ];
}

window.addEventListener("hashchange", route);
route();
