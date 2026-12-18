"use strict";
// BuildMetric local web app. No build step, no dependencies.
// Text from drawings, BOQ files and AI answers is untrusted: it is only ever inserted as text
// nodes, never as HTML.

const ROOM_CALCULATORS = ["flooring", "skirting", "dado", "wall_plaster", "wall_paint", "ceiling_plaster", "ceiling_paint"];
const CALCULATORS = [...ROOM_CALCULATORS, "external_plaster", "external_paint", "brickwork", "openings", "excavation", "footing_pcc", "footing_concrete", "footing_formwork", "column_concrete", "column_formwork", "beam_concrete", "beam_formwork", "slab_concrete", "slab_formwork", "lintel_concrete", "lintel_formwork", "stair_concrete", "stair_formwork", "landing_formwork", "edge_formwork", "extra_height_formwork", "reinforcement", "manual", "derived", "same_as"];
const UNITS = ["Sqm", "Cum", "Rmt", "Nos", "Kg", "MT", "Quintal"];
const KINDS = ["door", "window", "ventilator", "glazing", "opening"];
const TABS = ["project", "drawings", "prepare", "rooms", "openings", "walls", "structure", "reinforcement", "boq", "takeoff", "check", "changes", "history"];
// A project's tabs in four stages, in the order of the work, and More (as index.html lists them).
// Every tab keeps its own #/p/<id>/<tab> address; a stage's link opens the tab of it last open.
const STAGES = {
  drawings: ["drawings"],
  boq: ["boq", "prepare"],
  model: ["rooms", "openings", "walls", "structure", "reinforcement"],
  takeoff: ["takeoff", "check"],
  more: ["project", "changes", "history"],
};
const stageOf = (tab) => Object.keys(STAGES).find((stage) => STAGES[stage].includes(tab)) || null;
const ESTIMATE_TABS = ["blocks", "readiness", "agreement", "extra", "charges", "progress", "deviation", "materials", "abstract", "changes"];
const ESTIMATE_TAB_LABELS = { blocks: "Blocks", readiness: "Readiness", agreement: "Agreement", extra: "Extra items", charges: "Charges", progress: "Progress", deviation: "Deviation", materials: "Materials", abstract: "Abstract", changes: "Changes" };

const state = {
  session: null, // {auth: "off"}, or {auth: "required", user, can} (GET /api/auth/session)
  lastLogin: null, // who was signed in, to keep the open project when the same person signs in again
  info: null,
  pid: null,
  tab: "home",
  stageTab: {}, // each stage's tab last open in this project (its link opens it again)
  meta: null,
  model: null,
  problems: [],
  dirty: false,
  saving: Promise.resolve(),
  timer: null,
  drawingId: null,
  result: null, // the takeoff of the model as last saved; dropped by every save (modelChanged)
  readiness: null, // GET /preflight: the check before issue, counted (the next-step guide)
  takeoffFilter: { show: "all", text: "" }, // the lines and items the Takeoff tab lists
  itemFocus: null, // BOQ code of the takeoff item to mark when the Takeoff tab opens
  openItems: new Set(),
  evidence: null, // entity id -> {drawing, page, boxes}; null until loaded
  focus: null, // boxes to highlight when the drawing view opens
  pick: null, // model entry ids whose shapes are selected when the drawing view opens
  rowFocus: null, // model entry id whose table row is highlighted when its tab opens
  lineFocus: null, // takeoff line ids highlighted when the takeoff opens
  viewBoxes: {}, // drawing id -> the viewer's zoom and pan, kept while editing
  selected: new Set(), // takeoff line fingerprints ticked for verification
  bbs: null, // the bar bending schedule and steel abstract of the saved model (POST /bbs)
  bbsError: null, // why it could not be computed: {message, problems}
  barFilter: null, // the bars the Reinforcement tab lists: {member, level, dia}
  barSelected: null, // the bar group open in the Reinforcement tab's editor
  afterSave: null, // the open view's refresh of server-computed values after each save
  // An estimate of several blocks (#/e/<estimate>/<tab>): what the server says of it, the copy
  // being edited, and its last takeoff. It is stored only when valid; problems say why not.
  eid: null,
  estimate: null, // {meta, estimate, blocks, sheets}
  estimateDraft: null,
  estimateDirty: false,
  estimateErrors: [],
  estimateSaving: Promise.resolve(),
  estimateTimer: null,
  estimateResult: null,
  estimateNotice: null, // what an import or a copy did, shown once by the next view
  revisionNotice: null, // what uploading a drawing revision carried over, and edits that stopped matching
  progressBillIndex: null, // active bill index in the Progress tab
  profiles: null, // packaged workbook template profiles from GET /api/profiles
  profileId: "", // selected workbook template profile id for Excel export ("" = default)
  selectedFaceId: null, // active ExternalFace id in the Walls steps & gables editor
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

function setChildren(el, ...children) {
  el.replaceChildren();
  appendAll(el, children);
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

// How a line's quantity follows from its dimensions, for every form but Nos x L x B x H.
const LINE_FORMS = {
  perimeter: "Nos × 2(L+B) × H",
  u_section: "Nos × L × (B+2H)",
  two_sides: "Nos × 2 × L × H",
  frustum: "Nos × (L+B) × H; L = A1+A2, B = √(A1·A2), H = h/3",
  circle_area: "Nos × π × L²/4 × H",
  circumference: "Nos × π × L × H",
};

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
    if (res.status === 401 && state.session?.user && !url.startsWith("/api/auth/")) {
      // The session ended (signed out elsewhere, or idle too long): sign in again, then carry on.
      state.session = { auth: "required", user: null };
      setTimeout(route, 0);
    }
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

// Sign-in (M10e). With sign-in off the app is one person's and everything is allowed. With it
// on, the server says what the signed-in user's role may do (`can`) and the app shows only that;
// the server checks every request either way.
const signInRequired = () => state.session?.auth === "required";
const needsSignIn = () => signInRequired() && !state.session.user;
const allowed = (action) => !signInRequired() || Boolean(state.session.user && state.session.can.includes(action));

// ---------------------------------------------------------------------------------------------
// Saving: edits change state.model in place, then an autosave PUTs the whole model.

function changed() {
  if (!allowed("project.edit")) {
    setSaveState("Read-only: your role cannot change projects");
    return;
  }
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
      modelChanged();
      renderProblems();
      setSaveState("Saved");
      // The open view shows values the server computes from the saved model: fetch them again.
      if (state.afterSave) state.afterSave();
    } catch (e) {
      state.dirty = true;
      setSaveState(`Save failed: ${e.message}`);
    }
  });
  return state.saving;
}

// Every save of the model (or a model the server replaced: an apply, an upload, a restore)
// makes the takeoff shown out of date: it is dropped, and the Takeoff tab measures again.
let modelSaves = 0;

function modelChanged() {
  modelSaves++;
  state.result = null;
  if (state.readiness) state.readiness.stale = true;
  refreshReadiness();
}

/** The takeoff of the model as saved now; kept as state.result unless the model is saved again
 *  while it runs (that one is of the model before). */
async function takeoffNow() {
  await flush();
  const saves = modelSaves;
  const r = await api("POST", projectUrl("/takeoff"));
  if (saves === modelSaves) state.result = r;
  return r;
}

// What stands between the project and a workbook to issue, as the server's check before issue
// counts it (GET /preflight, the findings of the Check tab): the next-step guide shows it. One
// request at a time; asked for meanwhile, it is asked once more when that one answers.
let readinessBusy = false;
let readinessAgain = false;

async function refreshReadiness() {
  if (!state.pid || needsSignIn()) return;
  if (readinessBusy) {
    readinessAgain = true;
    return;
  }
  readinessBusy = true;
  const pid = state.pid;
  try {
    const r = await api("GET", projectUrl("/preflight"));
    if (state.pid === pid) state.readiness = r;
  } catch {
    if (state.pid === pid) state.readiness = null; // the guide says it could not tell
  } finally {
    readinessBusy = false;
  }
  if (readinessAgain) {
    readinessAgain = false;
    refreshReadiness();
    return;
  }
  renderProjectGuide();
}

/** Saves at once and keeps a version in the history (imports, accepted suggestions...). */
// -- messages and questions in the page --------------------------------------------------------
// The browser's own alert(), confirm() and prompt() block the page; none is used. A message is a
// toast that goes by itself (an error stays longer and is also written to the console); a question
// is asked beside the button that asked it, and answered there.

/** A message that goes by itself. kind: "info", "warn" (the default) or "error". */
function toast(message, kind = "warn") {
  const box = document.getElementById("toasts");
  const text = String(message ?? "");
  if (kind === "error") console.error(`BuildMetric: ${text}`);
  if (!box) return null;
  const item = h(
    "div",
    { class: `toast toast-${kind}`, role: kind === "error" ? "alert" : "status" },
    h("span", { class: "toast-text" }, text),
    h("button", { type: "button", class: "small toast-close", "aria-label": "Dismiss", onclick: () => item.remove() }, "×"),
  );
  box.append(item);
  while (box.children.length > 4) box.firstElementChild.remove();
  setTimeout(() => item.remove(), kind === "error" ? 20000 : 8000);
  return item;
}

function toastError(message) {
  return toast(message, "error");
}

let asking = null; // the question open now: a new one answers it "no"

/** Asks beside the button that was pressed (or at the foot of the page) and resolves true or
 *  false; with ``input``, the text typed, or null. A new question, or Escape, answers "no". */
function ask(message, { yes = "Yes", no = "Cancel", danger = false, input = null } = {}) {
  if (asking) asking(null);
  const active = document.activeElement;
  const anchor = active instanceof HTMLElement && active !== document.body && active.closest("#main, #copilot") ? active : null;
  return new Promise((resolve) => {
    const field = input
      ? h("input", { type: "text", class: "ask-input", value: input.value ?? "", placeholder: input.placeholder ?? "", "aria-label": input.label ?? "Answer" })
      : null;
    const done = (answer) => {
      if (asking === done) asking = null;
      box.remove();
      if (anchor?.isConnected) anchor.focus();
      resolve(field ? (answer === null || answer === false ? null : answer) : Boolean(answer));
    };
    const yesBtn = h("button", { type: "button", class: `small ask-yes ${danger ? "danger" : "primary"}`, onclick: () => done(field ? field.value : true) }, yes);
    const noBtn = h("button", { type: "button", class: "small ask-no", onclick: () => done(null) }, no);
    const box = h(
      "div",
      { class: "ask", role: "alertdialog", "aria-label": String(message).split("\n")[0] },
      h("p", { class: "ask-text" }, String(message)),
      field,
      h("div", { class: "row" }, yesBtn, noBtn),
    );
    box.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        done(null);
      } else if (e.key === "Enter" && e.target === field) {
        e.preventDefault();
        done(field.value);
      }
    });
    asking = done;
    const cell = anchor?.closest("td, th");
    if (cell) cell.append(box);
    else if (anchor) (anchor.closest(".row") || anchor).after(box);
    else document.getElementById("asks").append(box);
    (field || (danger ? noBtn : yesBtn)).focus();
  });
}

// -- undo the latest change ----------------------------------------------------------------------
// History keeps a version before every import, drawing applied, accepted suggestion and restore,
// and one every 10 minutes of edits. Undo goes back to the newest of them through the History
// restore route (audited as an undo); the model now is kept as a version first, so Undo again
// brings it back. Verifications of lines whose values change lapse, as after any restore.

function renderUndo() {
  const btn = document.getElementById("undo-button");
  if (!btn) return;
  btn.hidden = !state.pid || needsSignIn() || !allowed("project.edit");
  btn.onclick = undoLastChange;
}

async function undoLastChange() {
  const btn = document.getElementById("undo-button");
  try {
    await flush();
    const [latest] = await api("GET", projectUrl("/history"));
    if (!latest) return toast("Nothing to undo: History keeps no earlier version yet.", "info");
    const when = new Date(latest.time).toLocaleString();
    const question = `Undo "${latest.reason}"? The model goes back to how it was at ${when}, before it: every change since then is undone. The model now is kept in History (Undo again brings it back), and verified lines whose values change are no longer verified.`;
    if (!(await ask(question, { yes: "Undo", danger: true }))) return;
    btn.disabled = true;
    const r = await api("POST", projectUrl(`/history/${encodeURIComponent(latest.id)}/restore?undo=true`));
    state.model = r.model;
    state.problems = r.problems;
    state.evidence = null;
    modelChanged();
    render();
    toast(`Undone: "${latest.reason}". The model is as it was at ${when}.`, "info");
  } catch (e) {
    toastError(e.message);
  } finally {
    btn.disabled = false;
  }
}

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
  if (state.estimateDirty) {
    saveEstimate();
    e.preventDefault();
  }
});

// Estimates are saved the same way, but only when valid: the server checks the whole estimate
// and stores nothing it would refuse to measure; its problems are shown instead.
const estimateUrl = (path = "") => `/api/estimates/${encodeURIComponent(state.eid)}${path}`;

function estimateChanged() {
  if (!allowed("estimate.edit")) {
    setSaveState("Read-only: your role cannot change estimates");
    return;
  }
  state.estimateDirty = true;
  setSaveState("Unsaved changes");
  clearTimeout(state.estimateTimer);
  state.estimateTimer = setTimeout(() => saveEstimate(), 500);
}

function saveEstimate() {
  clearTimeout(state.estimateTimer);
  state.estimateSaving = state.estimateSaving.then(async () => {
    if (!state.estimateDirty || !state.eid) return;
    state.estimateDirty = false;
    setSaveState("Saving…");
    try {
      state.estimate = await api("PUT", estimateUrl(), state.estimateDraft);
      state.estimateErrors = [];
      state.estimateResult = null; // the totals of the estimate as it was
      setSaveState("Saved");
    } catch (e) {
      state.estimateDirty = true;
      state.estimateErrors = e.detail?.problems || [e.message];
      setSaveState("Not saved: the estimate has problems");
    }
    if (state.afterSave) state.afterSave();
  });
  return state.estimateSaving;
}

// ---------------------------------------------------------------------------------------------
// Routing: #/  |  #/settings  |  #/about  |  #/users  |  #/account  |  #/memory[/<consultant>]
// |  #/p/<project>/<tab>[/<drawing>]  |  #/e/<estimate>/<tab>. Signed out (sign-in on), only the
// sign-in and About.

async function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  try {
    if (!state.session) {
      state.session = await api("GET", "/api/auth/session");
      state.lastLogin = state.session.user?.login ?? null;
    }
    renderAccount();
    if (needsSignIn()) {
      setSaveState("");
      state.tab = parts[0] === "about" ? "about" : "login";
      render();
      return;
    }
    if (!state.info) state.info = await api("GET", "/api/info");
    if (!state.profiles) {
      try {
        state.profiles = await api("GET", "/api/profiles");
      } catch {
        state.profiles = (state.info?.profiles || []).map((id) => ({ id, name: id, status: "DRAFT_UNCONFIRMED" }));
      }
    }
    if (parts[0] === "p" && parts[1]) {
      if (parts[1] !== state.pid) {
        await flush();
        await leaveEstimate();
        showLoading();
        await loadProject(parts[1]);
        state.evidence = null;
        state.revisionNotice = null;
        state.selected.clear();
        state.stageTab = {};
        // Items to open stay: an estimate's block total or a baseline's line opens them there.
        state.takeoffFilter = { show: "all", text: "" };
      } else {
        refreshReadiness(); // what a tab did (a drawing read again, findings set aside) counts
      }
      state.tab = TABS.includes(parts[2]) ? parts[2] : "project";
      state.drawingId = parts[3] || null;
    } else if (parts[0] === "e" && parts[1]) {
      if (parts[1] !== state.eid) {
        await flush();
        await leaveEstimate();
        showLoading();
        Object.assign(state, { pid: null, meta: null, model: null, problems: [] });
        await loadEstimate(parts[1]);
      }
      state.tab = ESTIMATE_TABS.includes(parts[2]) ? parts[2] : "blocks";
    } else {
      await flush();
      await leaveEstimate();
      setSaveState("");
      Object.assign(state, { pid: null, meta: null, model: null, problems: [], tab: ["settings", "about", "users", "account", "memory"].includes(parts[0]) ? parts[0] : "home" });
      state.memoryId = parts[0] === "memory" ? parts[1] || null : null;
    }
    render();
  } catch (e) {
    showError(e);
  }
}

async function loadEstimate(eid) {
  state.eid = eid;
  state.estimate = await api("GET", estimateUrl());
  state.estimateDraft = structuredClone(state.estimate.estimate);
  state.estimateErrors = [];
  state.estimateResult = null;
  setSaveState("");
}

// Leaving an estimate saves it if it can be saved; a copy the server refused is dropped.
async function leaveEstimate() {
  if (!state.eid) return;
  await saveEstimate();
  Object.assign(state, { eid: null, estimate: null, estimateDraft: null, estimateDirty: false, estimateErrors: [], estimateResult: null, estimateNotice: null, progressBillIndex: null });
}

async function loadProject(pid) {
  if (state.pid !== pid) state.readiness = null; // another project's
  state.pid = pid;
  const r = await api("GET", projectUrl());
  state.meta = r.meta;
  state.model = r.model;
  state.problems = r.problems;
  setSaveState("");
  modelChanged();
}

/** Scrolls to an element once the tab that has it is drawn (it may still be loading). */
function scrollWhenShown(id, tries = 40) {
  const el = document.getElementById(id);
  if (el && !el.querySelector(":scope > p.muted")) {
    el.scrollIntoView({ block: "start" });
    el.querySelector("input")?.focus();
    return;
  }
  if (tries > 0) setTimeout(() => scrollWhenShown(id, tries - 1), 100);
}

/** The project as the server has it now, after a change made there (a fix, an apply). */
async function reloadProject() {
  const r = await api("GET", projectUrl());
  state.meta = r.meta;
  state.model = r.model;
  state.problems = r.problems;
  state.evidence = null;
  modelChanged();
  renderProblems();
}

function go(tab, extra) {
  location.hash = `#/p/${encodeURIComponent(state.pid)}/${tab}${extra ? `/${encodeURIComponent(extra)}` : ""}`;
}

// While another project or estimate loads, the view left behind is taken away: its buttons
// would act on what is no longer open (a slow store makes the wait long enough to click).
function showLoading() {
  renderSeq++; // a view still loading for the page left behind is dropped
  document.getElementById("main").replaceChildren(h("p", { class: "muted" }, "Loading…"));
}

function showError(e) {
  const main = document.getElementById("main");
  main.replaceChildren(panel("Something went wrong", h("p", { class: "err" }, e.message || String(e))));
}

// ---------------------------------------------------------------------------------------------
// Layout

// Views load asynchronously: one that resolves after a later render (a tab clicked meanwhile)
// is dropped, or it would replace the page asked for last.
let renderSeq = 0;

function render() {
  const signedOut = needsSignIn();
  const tabs = document.getElementById("tabs");
  const subtabs = document.getElementById("subtabs");
  tabs.hidden = subtabs.hidden = !state.pid || signedOut;
  const stage = state.pid ? stageOf(state.tab) : null;
  if (stage) state.stageTab[stage] = state.tab;
  const at = (tab) => (state.pid ? `#/p/${encodeURIComponent(state.pid)}/${tab}` : "#/");
  for (const a of tabs.querySelectorAll("a[data-stage]")) {
    const on = a.dataset.stage === stage;
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "step");
    else a.removeAttribute("aria-current");
    a.href = at(state.stageTab[a.dataset.stage] || STAGES[a.dataset.stage][0]);
  }
  for (const a of subtabs.querySelectorAll("a[data-tab]")) {
    const on = a.dataset.tab === state.tab;
    a.hidden = a.dataset.stage !== stage;
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
    a.href = at(a.dataset.tab);
  }
  renderUndo();
  // The estimate's tabs exist only while an estimate is open (a project page has its own).
  const estimateTabs = document.getElementById("estimate-tabs");
  estimateTabs.hidden = !state.eid || signedOut;
  estimateTabs.replaceChildren(
    ...(state.eid
      ? ESTIMATE_TABS.map((tab) =>
          h("a", { "data-tab": tab, class: tab === state.tab ? "active" : null, href: `#/e/${encodeURIComponent(state.eid)}/${tab}` }, ESTIMATE_TAB_LABELS[tab]),
        )
      : []),
  );
  document.getElementById("settings-link").classList.toggle("active", state.tab === "settings");
  document.getElementById("about-link").classList.toggle("active", state.tab === "about");
  document.getElementById("users-link").classList.toggle("active", state.tab === "users");
  document.getElementById("account-link").classList.toggle("active", state.tab === "account");
  document.getElementById("project-name").textContent = signedOut ? "" : state.meta ? state.meta.name : state.estimate ? `Estimate: ${state.estimate.meta.name}` : "";
  renderProblems();
  renderCopilot();
  state.afterSave = null;
  const views = {
    blocks: viewBlocks,
    readiness: viewReadiness,
    agreement: viewAgreement,
    extra: viewExtraItems,
    charges: viewCharges,
    progress: viewProgress,
    deviation: viewDeviation,
    materials: viewMaterials,
    abstract: viewEstimateAbstract,
    // Both a project and an estimate have a Changes tab.
    changes: () => (state.eid ? viewEstimateChanges() : viewProjectChanges()),
    home: viewHome,
    memory: viewMemory,
    settings: viewSettings,
    about: viewAbout,
    login: viewLogin,
    account: viewAccount,
    users: viewUsers,
    project: viewProject,
    drawings: viewDrawings,
    prepare: viewPrepare,
    rooms: viewRooms,
    openings: viewOpenings,
    walls: viewWalls,
    structure: viewStructure,
    reinforcement: viewReinforcement,
    boq: viewBoq,
    takeoff: viewTakeoff,
    check: viewCheck,
    history: viewHistory,
  };
  const main = document.getElementById("main");
  main.replaceChildren();
  const seq = ++renderSeq;
  Promise.resolve(views[state.tab]())
    .then((content) => {
      if (seq !== renderSeq) return; // a later render (another tab, a page loading) has the page
      setChildren(main, content);
      // A row asked for from the drawing (or a takeoff line) is shown and marked.
      main.querySelector("tr.focus")?.scrollIntoView({ block: "center" });
      state.rowFocus = null;
    })
    .catch((e) => {
      if (seq === renderSeq) showError(e);
    });
}

function renderProblems() {
  const box = document.getElementById("problems");
  const problems = state.pid && !needsSignIn() ? state.problems : [];
  box.hidden = problems.length === 0;
  if (problems.length) {
    box.replaceChildren(
      h(
        "details",
        {},
        h("summary", {}, `${problems.length} problem(s) to fix before the takeoff can run`),
        h("ul", {}, problems.map((p) => h("li", {}, p))),
      ),
    );
  }
  renderProjectGuide();
}

function renderProjectGuide() {
  const box = document.getElementById("project-guide");
  if (!box) return;
  if (!state.pid || needsSignIn() || !state.meta || !state.model || (state.tab === "drawings" && state.drawingId)) {
    box.hidden = true;
    return;
  }
  const m = state.model;
  const drawings = state.meta.drawings || [];
  const rooms = m.rooms || [];
  const hasEntries = Boolean(
    rooms.length || (m.openings || []).length || (m.walls || []).length
    || (m.footings || []).length || (m.columns || []).length
    || (m.frame_beams || []).length || (m.slabs || []).length
    || (m.external_faces || []).length,
  );
  const boq = m.boq_items || [];
  const finishItems = boq.filter((i) => ROOM_CALCULATORS.includes(i.calculator) && i.finish);
  // A room with no finish at all is measured by no finish item. A room without one finish (no
  // dado in an office) is often right: the check before issue lists the rooms no item measures.
  const bare = finishItems.length ? rooms.filter((r) => !Object.values(r.finishes || {}).some(Boolean)) : [];
  const unapplied = drawings.filter((d) => d.kind !== "elevation" && !d.applied);
  // Past the model's own steps, the server's check before issue says what is left (/preflight).
  const ready = state.readiness;

  let text = "";
  let cls = "guide-step";
  let targets = [];
  if (!drawings.length && !hasEntries) {
    text = "Next: Upload CAD or PDF drawings";
    targets = [["drawings", "Open Drawings"]];
  } else if (drawings.length && !hasEntries) {
    text = "Next: Prepare with AI or apply drawings to levels";
    targets = [["prepare", "Open Prepare (AI)"], ["drawings", "Open Drawings"]];
  } else if (unapplied.length) {
    text = `Next: Apply ${unapplied.length} drawing(s) to level(s)`;
    targets = [["drawings", "Open Drawings"]];
  } else if (!boq.length) {
    text = "Next: Import or add BOQ items to measure";
    targets = [["boq", "Open BOQ items"]];
  } else if (boq.some((i) => !i.calculator)) {
    text = "Next: Map remaining BOQ items to calculators";
    targets = [["prepare", "Open Prepare (AI)"], ["boq", "Open BOQ items"]];
  } else if (bare.length) {
    text = `Next: Assign finishes to ${bare.length} room(s) that have none`;
    targets = [["prepare", "Open Prepare (AI)"], ["rooms", "Open Rooms"]];
  } else if ((state.problems || []).length) {
    text = `Next: Fix ${state.problems.length} problem(s) above so Takeoff can run`;
    targets = [["check", "Open Check"], ["takeoff", "Open Takeoff"]];
  } else if (!ready || (ready.stale && ready.issue_ready)) {
    // Never "ready" from an answer about the model before the last save.
    text = "Checking what is left before issue…";
    cls = "guide-wait";
    targets = [["check", "Open Check"]];
  } else if (!ready.ready) {
    const n = ready.counts.block || ready.blocking.length;
    text = `Next: Fix ${n} finding(s) that must be fixed: lines are left out of the totals until then`;
    targets = [["check", "Open Check"], ["takeoff", "Open Takeoff"]];
  } else if (!ready.issue_ready) {
    const todo = [];
    if (!ready.counts.lines) todo.push("measure something (no BOQ item has a line yet)");
    if (ready.counts.unverified) todo.push(`verify ${ready.counts.unverified} of ${ready.counts.lines} line(s)`);
    if (ready.ruleset && ready.ruleset.status !== "CONFIRMED") todo.push("confirm the rule set");
    if (ready.warnings.length) todo.push(`look at ${ready.warnings.length} finding(s) to check`);
    text = `Next before issue: ${todo.join(", ")}`;
    targets = [["check", "Open Check"], ["takeoff", "Open Takeoff"]];
    if (ready.ruleset && ready.ruleset.status !== "CONFIRMED") targets.push(["project", "Open Project (rule set)"]);
  } else {
    text = "Ready to issue: every line verified, the rule set confirmed, nothing left to check";
    cls = "guide-ready";
    targets = [["takeoff", "Open Takeoff to export"]];
  }

  const actions = targets.filter(([tab]) => tab !== state.tab).map(([tab, label]) =>
    h("button", { class: "small", type: "button", onclick: () => go(tab) }, label));
  box.hidden = false;
  box.replaceChildren(h("span", { class: cls }, text), ...actions);
}

/** Applies a drawing to a model level, prompting on conflict before replacing. Returns null on cancel/error. */
async function applyDrawingToModel(drawingId, level, extra = {}) {
  await flush();
  const send = async (replace) => {
    const r = await api("POST", projectUrl(`/drawings/${encodeURIComponent(drawingId)}/apply`), {
      level,
      replace,
      ...extra,
    });
    state.model = r.model;
    state.problems = r.problems;
    state.evidence = null;
    state.meta = (await api("GET", projectUrl())).meta;
    modelChanged();
    renderProblems();
    await evidence();
    return r;
  };
  try {
    return await send(false);
  } catch (e) {
    if (e.status === 409 && (await ask(`${e.message}\n\nReplace them? The current model is kept in the history.`, { yes: "Replace them", danger: true }))) {
      try {
        return await send(true);
      } catch (e2) {
        toastError(e2.message);
        return null;
      }
    }
    if (e.status !== 409) toastError(e.message);
    return null;
  }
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
  if (!found.length) return toast("This entry was not read from a drawing.");
  const drawing = found[0].drawing;
  state.focus = found.filter((f) => f.drawing === drawing).flatMap((f) => f.boxes);
  state.pick = [ids].flat().filter((id) => ev[id]?.drawing === drawing);
  if (state.tab === "drawings" && state.drawingId === drawing) render();
  else go("drawings", drawing);
}

// Model entries read at these boxes of a drawing (the box of a room, wall, opening or outline).
function entriesAt(drawingId, boxes) {
  const same = (a, b) => a.length === b.length && a.every((v, i) => Math.abs(v - b[i]) < 0.05);
  return Object.entries(state.evidence || {})
    .filter(([, at]) => at.drawing === drawingId && at.boxes.some((b) => boxes.some((x) => same(b, x))))
    .map(([id]) => id);
}

// The takeoff lines measured from these model entries (null until a takeoff has run).
function linesFrom(ids, result = state.result) {
  if (!result) return null;
  const wanted = new Set(ids);
  return result.items.flatMap((item) => item.lines.filter((ln) => ln.sources.some((src) => wanted.has(src))).map((ln) => ({ item, ln })));
}

// The tab that lists a model entry, and going there with its row marked.
function tabOf(id) {
  const m = state.model;
  const has = (key) => (m[key] || []).some((e) => e.id === id);
  const hasType = (key) => (m[key] || []).some((t) => t.tag === id);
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

function showRow(id) {
  state.rowFocus = id;
  goOrRender(tabOf(id));
}

function showLines(found) {
  for (const { item } of found) state.openItems.add(item.code);
  state.lineFocus = new Set(found.map(({ ln }) => ln.id));
  state.takeoffFilter = { show: "all", text: "" }; // a filter could hide them
  goOrRender("takeoff");
}

/** Opens a BOQ item's lines in the Takeoff tab, the item marked and scrolled to. */
function openItem(code) {
  state.openItems.add(String(code));
  state.itemFocus = String(code);
  state.takeoffFilter = { show: "all", text: "" };
  goOrRender("takeoff");
}

// Model entries a finding or an issue can open the row of.
const ENTRY_LISTS = ["rooms", "beams", "walls", "external_faces", "openings", "footings", "columns", "frame_beams", "slabs", "staircases", "extra_height_areas", "bar_groups"];
const TYPE_LISTS = ["opening_types", "footing_types", "column_types"];
const inModel = (id) => ENTRY_LISTS.some((k) => (state.model[k] || []).some((e) => e.id === id))
  || TYPE_LISTS.some((k) => (state.model[k] || []).some((t) => t.tag === id));

/** Where a finding of the Check tab, or an issue of the takeoff, points: the place on a drawing,
 *  the BOQ items' lines, the model entry's row (and its place), else the tab that holds it. */
function jumpButtons({ drawing = null, boxes = [], items = [], targets = [], tab = null }) {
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
  const notify = () => {
    changed();
    opts.onChange?.();
  };
  const draw = () => {
    setChildren(
      tbody,
      ...list.map((row, i) =>
        h(
          "tr",
          { class: opts.focus && state.rowFocus && opts.focus(row) === state.rowFocus ? "focus" : null },
          cols.map((c) => h("td", { class: c.num ? "num" : null, style: c.width ? `min-width:${c.width}px` : null }, cell(row, c, draw, notify))),
          h(
            "td",
            {},
            h("button", {
              class: "small danger",
              title: "Delete row",
              onclick: () => {
                list.splice(i, 1);
                draw();
                notify();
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
          draw();
          notify();
        },
      }, opts.addLabel || "Add row")
    : null;
  const wrap = h("div", {}, h("div", { class: "table-wrap" }, h("table", { class: "edit" }, h("thead", {}, head), tbody)), h("div", { class: "row", style: "margin-top:8px" }, add, opts.extra));
  wrap.redraw = draw;
  return wrap;
}

function cell(row, c, draw, onChange) {
  if (c.type === "custom") return c.render(row, draw);
  const value = c.get ? c.get(row) : row[c.key];
  if (c.type === "readonly") return h("span", { class: "prov" }, fmt(value));
  const missing = value === null || value === undefined || value === "";
  let el;
  if (c.type === "select") {
    const options = (typeof c.options === "function" ? c.options(row) : c.options).map((o) => (Array.isArray(o) ? o : [o, o]));
    el = h(
      "select",
      { onchange: (e) => update(row, c, e.target.value || null, draw, e.target, onChange) },
      c.noBlank ? null : h("option", { value: "" }, c.placeholder || "—"),
      options.map(([v, label]) => h("option", { value: v, selected: v === value }, label)),
    );
    if (!missing && !options.some(([v]) => v === value)) el.append(h("option", { value, selected: true }, `${value} (unknown)`));
  } else if (c.type === "checkbox") {
    el = h("input", {
      type: "checkbox",
      checked: Boolean(value),
      style: "width:auto",
      onchange: (e) => update(row, c, Boolean(e.target.checked), draw, e.target, onChange),
    });
  } else {
    const textVal = c.show ? c.show(value) : Array.isArray(value) ? value.join(", ") : fmt(value);
    el = h("input", {
      value: textVal,
      list: c.list || null,
      placeholder: c.placeholder || null,
      title: c.key === "review_note" && textVal ? textVal : null,
      inputmode: c.type === "int" ? "numeric" : null,
      onchange: (e) => update(row, c, parse(c, e.target.value), draw, e.target, onChange),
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

function update(row, c, value, draw, el, onChange) {
  if (c.set) c.set(row, value);
  else if (value === null && c.dropEmpty) delete row[c.key];
  else row[c.key] = value;
  el.classList.toggle("bad", Boolean(c.required) && value === null);
  if (onChange) onChange();
  else changed();
  if (c.redraw) draw();
}

const levelOptions = () => (state.model.levels || []).map((l) => [l.id, `${l.id} – ${l.name ?? ""}`]);
const finishKeys = (calc) => (state.model.boq_items || []).filter((i) => i.calculator === calc).map((i) => i.finish);
const provCol = { label: "Source", key: "provenance", type: "readonly" };
const noteCol = { label: "Review note", key: "review_note", dropEmpty: true, width: 160, help: "What is still to be checked here: the lines measured from it stay NEEDS REVIEW until you clear this note" };

// ---------------------------------------------------------------------------------------------
// Home and settings

async function viewHome() {
  const [projects, estimates, consultants] = await Promise.all([api("GET", "/api/projects"), api("GET", "/api/estimates"), api("GET", "/api/memory")]);
  const name = h("input", { placeholder: "e.g. Hostel block, Phase 2" });
  const building = h("input", { placeholder: "optional" });
  const create = async () => {
    try {
      const meta = await api("POST", "/api/projects", { name: name.value, building: building.value || null });
      location.hash = `#/p/${encodeURIComponent(meta.id)}/drawings`;
    } catch (e) {
      toastError(e.message);
    }
  };
  const empty = !projects.length && !estimates.length;
  return [
    howItWorks(empty),
    allowed("project.create")
      ? panel(
          "New project",
          h("p", { class: "hint" }, signInRequired() ? "Upload the floor plans (PDF exported from CAD, or DXF), check what was read, fill in what the drawing does not say, then run the takeoff. You and the owners can open the projects you create." : "Everything stays on this computer. Upload the floor plans (PDF exported from CAD, or DXF), check what was read, fill in what the drawing does not say, then run the takeoff."),
          h("div", { class: "row" }, field("Name of work", name), field("Building", building), h("button", { class: "primary", onclick: create }, "Create")),
        )
      : null,
    samplePanel(),
    panel(
      "Projects",
      projects.length
        ? h("div", { class: "cards" }, projects.map((p) => h("div", { class: "card", onclick: () => (location.hash = `#/p/${encodeURIComponent(p.id)}/project`) }, h("strong", {}, p.name), h("div", { class: "when" }, `Updated ${new Date(p.updated).toLocaleString()} · ${p.drawings.length} drawing(s)`))))
        : h("p", { class: "muted", "data-empty": "projects" }, allowed("project.create")
          ? "No projects yet: name the work under New project to start one, or press Load sample project above to see one measured."
          : signInRequired() && !allowed("users") ? "No projects yet: an owner gives you the projects you may open." : "No projects yet."),
    ),
    allowed("estimate.create") ? newEstimatePanel(projects) : null,
    panel(
      "Estimates",
      estimates.length
        ? h("div", { class: "cards" }, estimates.map((e) => h("div", { class: "card", onclick: () => (location.hash = `#/e/${encodeURIComponent(e.id)}/blocks`) }, h("strong", {}, e.name), h("div", { class: "when" }, `Updated ${new Date(e.updated).toLocaleString()} · ${e.blocks} block(s)`))))
        : h("p", { class: "muted", "data-empty": "estimates" }, allowed("estimate.create")
          ? "No estimates yet: an estimate adds up projects as its blocks. Start one under New estimate, or press Load sample estimate to see three sample blocks priced."
          : "No estimates yet."),
    ),
    panel(
      "Consultant memory",
      h("p", { class: "hint" }, "What people remembered from checked projects of a design consultant (or a client): door and window types, room finishes and heights, level heights, BOQ items' calculators, layer roles and values of the general notes. On the next project of the same consultant it is proposed on the Prepare tab, by BuildMetric's own code: nothing is sent, and nothing changes until you accept it."),
      consultants.length
        ? h("div", { class: "cards" }, consultants.map((c) => h("div", { class: "card", "data-consultant": c.id, onclick: () => (location.hash = `#/memory/${encodeURIComponent(c.id)}`) }, h("strong", {}, c.name), h("div", { class: "when" }, c.broken ? "Cannot be read (edited by hand)" : `${c.conventions} convention(s) from ${c.projects} project(s)`))))
        : h("p", { class: "muted" }, "Nothing remembered yet: on a checked project's Prepare tab, open \"Remember from this project\"."),
    ),
  ];
}

// The four steps of a takeoff, on the home page: shown open while there is nothing yet, folded
// away once there is.
const HOW_IT_WORKS = [
  ["Drawings", "Upload a floor plan (a PDF exported from CAD, a DXF or a DWG), check what was read (rooms, walls, doors and windows) and apply it to its level."],
  ["Model", "Fill in what the drawing does not say: the level heights, the room finishes, and the BOQ items with the calculator that measures each."],
  ["Takeoff and Check", "Run the takeoff: every quantity has its measurement lines and their source on the drawing. The Check tab lists what must be fixed and what to look at before issue."],
  ["Verify and export", "A reviewer verifies the lines and the engineer-in-charge confirms the rule set; until both are done, the Excel workbook prints as a DRAFT."],
];

function howItWorks(open) {
  const steps = h("ol", { class: "howto-steps" }, HOW_IT_WORKS.map(([title, text]) => h("li", {}, h("strong", {}, title), h("span", {}, text))));
  if (open) return h("section", { class: "panel howto", "data-howto": "open" }, h("h2", {}, "How it works"), steps);
  return h("details", { class: "panel howto", "data-howto": "folded" }, h("summary", {}, "How it works"), steps);
}

// The samples (synthetic data packaged with BuildMetric), made fresh on each click by the
// server: a project already read from its plan and completed, and a priced estimate of three
// blocks. Nothing in them is verified or confirmed for you.
function samplePanel() {
  const project = allowed("project.create");
  const estimate = allowed("estimate.create");
  if (!project && !estimate) return null;
  const status = h("span", { class: "muted", role: "status" });
  const buttons = [];
  const load = (path, open) => async () => {
    for (const b of buttons) b.disabled = true;
    status.textContent = "Making the sample…";
    try {
      location.hash = open(await api("POST", path));
    } catch (e) {
      status.textContent = e.message;
      for (const b of buttons) b.disabled = false;
    }
  };
  if (project) buttons.push(h("button", { onclick: load("/api/samples/project", (m) => `#/p/${encodeURIComponent(m.id)}/takeoff`) }, "Load sample project"));
  if (estimate) buttons.push(h("button", { onclick: load("/api/samples/estimate", (r) => `#/e/${encodeURIComponent(r.meta.id)}/blocks`) }, "Load sample estimate"));
  return panel(
    "Sample data",
    h("p", { class: "hint" }, "Synthetic demonstration data, new on each click. The sample project is a one-storey block whose floor plan is read and applied, with its heights, finishes and BOQ items: Takeoff, Check and Export Excel… work at once. The sample estimate adds up three sample blocks under a priced agreement. Nothing is verified or confirmed for you, and nothing is sent anywhere."),
    h("div", { class: "row" }, ...buttons, status),
  );
}

// An estimate starts with its name of work and its first block: one of the projects above.
function newEstimatePanel(projects) {
  const work = h("input", { placeholder: "the whole work, all blocks" });
  const project = h("select", {}, h("option", { value: "" }, "—"), projects.map((p) => h("option", { value: p.id }, p.name)));
  const id = h("input", { placeholder: "A, B, HOSTEL…", style: "min-width:90px;width:120px" });
  const blockName = h("input", { placeholder: "as the abstract names it" });
  project.addEventListener("change", () => {
    const p = projects.find((x) => x.id === project.value);
    if (p && !blockName.value.trim()) blockName.value = p.name;
  });
  const errors = h("ul", { class: "issues err" });
  const create = async () => {
    errors.replaceChildren();
    const body = {
      info: { name_of_work: work.value.trim() },
      blocks: [{ id: id.value.trim(), name: blockName.value.trim(), project: project.value || null }],
    };
    try {
      const r = await api("POST", "/api/estimates", body);
      location.hash = `#/e/${encodeURIComponent(r.meta.id)}/blocks`;
    } catch (e) {
      errors.replaceChildren(...(e.detail?.problems || [e.message]).map((p) => h("li", {}, p)));
    }
  };
  return panel(
    "New estimate",
    h("p", { class: "hint" }, "An estimate adds up several blocks (buildings) under one agreement. Each block is one of the projects above, measured on its own by its own takeoff; the estimate adds up the blocks' item totals by BOQ number. Every block must be measured by the same rules. Add more blocks in the estimate's Blocks tab."),
    projects.length
      ? h("div", { class: "row" }, field("Name of work", work), field("First block: project", project), field("Block id", id), field("Block name", blockName), h("button", { class: "primary", onclick: create }, "Start the estimate"))
      : h("p", { class: "muted" }, "Create the projects first: one for each block."),
    errors,
  );
}

// The key's tier is the owner's statement: BuildMetric cannot see Google's billing.
const TIER_NOTE =
  "BuildMetric cannot see Google's billing, so it takes the owner's word for the tier. Declare paid only if the key's Google Cloud project has billing on: under the free tier's terms Google may use what is sent to improve its products and people may read it, so nothing of a project marked as holding a client's real data is sent on a free key. Paid allows a faster pace; the model stays the same.";

async function viewSettings() {
  const r = await api("GET", "/api/settings");
  const ai = r.ai;
  const aiOff = ai.enabled === false;
  const here = ai.saved_here !== false; // on hosted stores the environment holds the settings
  const tierText = `${ai.tier === "paid" ? "paid" : "free"} (${ai.tier_source === "default" ? "the default" : `from ${ai.tier_source}`}), ${ai.requests_per_minute} request(s) a minute`;
  const tier = h("select", { disabled: aiOff || !here }, h("option", { value: "free" }, "Free (8 a minute)"), h("option", { value: "paid" }, "Paid: billing on"));
  tier.value = ai.tier === "paid" ? "paid" : "free";
  const pace = h("input", { type: "number", min: "1", max: "1000", step: "1", value: ai.tier === "paid" ? String(ai.requests_per_minute) : "", placeholder: "60", style: "width:90px", disabled: aiOff || !here || tier.value !== "paid" });
  tier.addEventListener("change", () => {
    pace.disabled = tier.value !== "paid";
  });
  const model = h("input", { value: ai.model, style: "width:220px", disabled: aiOff });
  const key = h("input", { type: "password", placeholder: ai.has_key ? "replace the stored key" : "paste the key", autocomplete: "off", style: "width:320px", disabled: aiOff });
  const status = h("span", { class: "muted" });
  const save = async () => {
    const body = { model: model.value.trim(), tier: tier.value };
    if (tier.value === "paid") body.requests_per_minute = pace.value.trim() === "" ? 0 : Number(pace.value);
    if (key.value.trim()) body.api_key = key.value.trim();
    try {
      const saved = await api("PUT", "/api/settings", body);
      if (state.info) state.info.ai_tier = saved.ai.tier;
      render();
    } catch (e) {
      toastError(e.message);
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
    if (!(await ask("Remove the stored key?", { yes: "Remove", danger: true }))) return;
    await api("PUT", "/api/settings", { clear_key: true });
    render();
  };
  return panel(
    "Settings",
    h("h3", {}, "AI helper (optional)"),
    aiOff ? h("p", { class: "demo-note" }, "The AI helper is turned off on this server.") : null,
    h("p", { class: "hint" }, "The AI helper proposes the names, tags, schedule rows and heights it reads on the drawings, which calculator measures each BOQ item, which finishes each room type gets, and what each drawing layer holds. You accept or reject every proposal; quantities are never computed by AI."),
    h("p", { class: "hint" }, "Nothing of a project is sent until an owner allows AI for it on its Prepare tab; what is sent is listed there. Rates, amounts and priced sheets are never sent (the AI's check sends the quantities BuildMetric computed, to look for doubts in them). Use a key from Google AI Studio. With a free key, Google may use what is sent to improve its products, and people may read it."),
    h(
      "p",
      {},
      "Key: ",
      ai.has_key ? h("strong", {}, `set (${ai.key_hint}, from ${ai.key_source})`) : h("span", { class: "err" }, "not set"),
      " · Tier: ",
      h("strong", { id: "ai-tier" }, tierText),
    ),
    here
      ? h(
          "div",
          {},
          h("div", { class: "row" }, field("Gemini API key", key), field("Model", model), field("Tier of the key", tier), field("Requests a minute (paid)", pace), h("button", { class: "primary", onclick: save, disabled: aiOff }, "Save")),
          h("p", { class: "notes" }, TIER_NOTE),
          h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: test, disabled: aiOff || !ai.has_key }, "Test connection"), ai.key_source === "settings" ? h("button", { class: "danger", onclick: clear, disabled: aiOff }, "Remove key") : null, status),
          h("p", { class: "notes" }, `The key is stored in ${r.data_dir}\\settings.json on this computer (never in the project files you share). The GEMINI_API_KEY environment variable is used when no key is stored.`),
        )
      : h(
          "div",
          {},
          h("p", { class: "demo-note", id: "hosted-settings" }, ai.hosted_notice),
          h("p", { class: "notes" }, TIER_NOTE),
          h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: test, disabled: aiOff || !ai.has_key }, "Test connection"), status),
        ),
  );
}

// BuildMetric's notice and the licences of the packages it runs on (LICENSING.md).
async function viewAbout() {
  const r = await api("GET", "/api/about");
  const rows = r.packages.map((p) =>
    h(
      "tr",
      {},
      h("td", {}, p.home ? h("a", { href: p.home, target: "_blank", rel: "noopener noreferrer" }, p.name) : p.name),
      h("td", {}, p.version),
      h("td", {}, p.licence),
      h("td", {}, p.built_in.map((b) => `${b.what}: ${b.licence}`).join("; ")),
      h("td", {}, p.note || ""),
      h("td", {}, h("a", { href: `/api/about/licences/${encodeURIComponent(p.name)}`, target: "_blank", rel: "noopener noreferrer" }, "Licence texts")),
    ),
  );
  return panel(
    "About BuildMetric",
    h("p", {}, `Version ${r.version}. ${r.notice}`),
    h("p", { class: "hint" }, r.licensing),
    r.source_url ? h("p", {}, "Source: ", h("a", { href: r.source_url, target: "_blank", rel: "noopener noreferrer" }, r.source_url)) : null,
    h("h3", {}, "Packages BuildMetric runs on"),
    h("div", { class: "table-wrap" }, h("table", { class: "edit about" }, h("thead", {}, h("tr", {}, ["Package", "Version", "Licence", "Built in", "Notes", ""].map((t) => h("th", {}, t)))), h("tbody", {}, rows))),
    h("h3", {}, "Programs BuildMetric can start but does not include"),
    h("ul", {}, r.external.map((e) => h("li", {}, `${e.program} (${e.licence}): ${e.use}`))),
  );
}

// ---------------------------------------------------------------------------------------------
// Sign-in, account and users (M10e)

function renderDemoBanner() {
  const el = document.getElementById("demo-banner");
  if (!el) return;
  const text = state.session?.demo_banner || "";
  el.hidden = !text;
  el.textContent = text;
}

function renderAccount() {
  renderDemoBanner();
  const user = state.session?.user;
  const badge = document.getElementById("user-badge");
  badge.hidden = !user;
  badge.textContent = user ? `${user.name} · ${user.role}` : "";
  badge.title = user ? `Signed in as ${user.login}` : "";
  document.getElementById("users-link").hidden = !(user && allowed("users"));
  document.getElementById("settings-link").hidden = !allowed("settings");
  document.getElementById("account-link").hidden = !user;
  document.getElementById("signout-link").hidden = !user;
}

function viewLogin() {
  const login = h("input", { name: "login", autocomplete: "username", autocapitalize: "none", spellcheck: "false" });
  const password = h("input", { name: "password", type: "password", autocomplete: "current-password" });
  const failed = h("p", { class: "err", role: "alert" });
  const submit = async (e) => {
    e.preventDefault();
    failed.textContent = "";
    try {
      const r = await api("POST", "/api/auth/login", { login: login.value.trim(), password: password.value });
      if (state.lastLogin !== r.user.login) {
        // Another person: nothing of what the last one had open is kept.
        Object.assign(state, { dirty: false, estimateDirty: false, pid: null, meta: null, model: null, problems: [], result: null, evidence: null, eid: null, estimate: null, estimateDraft: null, estimateResult: null });
        state.selected.clear();
        state.openItems.clear();
      }
      Object.assign(state, { session: r, lastLogin: r.user.login, info: null, profiles: null });
      await route();
    } catch (err) {
      password.value = "";
      failed.textContent = err.message;
    }
  };
  setTimeout(() => login.focus(), 0);
  return panel(
    "Sign in",
    h("form", { class: "signin", onsubmit: submit }, field("Login", login), field("Password", password), h("button", { class: "primary", type: "submit" }, "Sign in")),
    failed,
    h("p", { class: "hint" }, "An owner of this BuildMetric gives you your login. ", h("a", { href: "#/about" }, "About BuildMetric and its licences")),
  );
}

async function signOut(e) {
  e.preventDefault();
  await flush();
  await leaveEstimate();
  try {
    await api("POST", "/api/auth/logout");
  } catch (err) {
    return toastError(err.message);
  }
  Object.assign(state, { session: { auth: "required", user: null, demo_banner: state.session?.demo_banner || "" }, dirty: false, pid: null, meta: null, model: null, problems: [], result: null, evidence: null, info: null, profiles: null });
  state.selected.clear();
  state.openItems.clear();
  if (location.hash.replace(/^#\/?/, "") === "") route();
  else location.hash = "#/";
}

function viewAccount() {
  const user = state.session.user;
  const current = h("input", { type: "password", autocomplete: "current-password" });
  const next = h("input", { type: "password", autocomplete: "new-password" });
  const again = h("input", { type: "password", autocomplete: "new-password" });
  const status = h("p", { class: "err" });
  const change = async () => {
    status.className = "err";
    if (next.value !== again.value) {
      status.textContent = "The two new passwords differ.";
      return;
    }
    try {
      await api("POST", "/api/auth/password", { current: current.value, new: next.value });
      for (const input of [current, next, again]) input.value = "";
      status.className = "hint";
      status.textContent = "Password changed. You were signed out on every other computer.";
    } catch (err) {
      status.textContent = err.message;
    }
  };
  return panel(
    "Your account",
    h("p", {}, `${user.name} (login ${user.login}), ${user.role}.`),
    h("h3", {}, "Change your password"),
    h("p", { class: "hint" }, "At least 10 characters: a few words that do not go together make a good one. Changing it signs you out on every other computer."),
    h("div", { class: "row" }, field("Current password", current), field("New password", next), field("New password again", again), h("button", { class: "primary", onclick: change }, "Change password")),
    status,
  );
}

const ROLES = { owner: "everything: every project and estimate, users and settings", estimator: "creates and measures the projects and estimates given; does not verify lines or confirm rule sets", reviewer: "opens the projects and estimates given; verifies lines and confirms rule sets; changes nothing else" };

async function viewUsers() {
  const [r, activity] = await Promise.all([api("GET", "/api/users"), api("GET", "/api/users/activity?limit=100")]);
  const failed = h("div", { class: "err" });
  const act = async (method, url, body) => {
    failed.replaceChildren();
    try {
      await api(method, url, body);
      render();
    } catch (err) {
      failed.replaceChildren(err.message, h("ul", { class: "issues" }, (err.detail?.problems || []).map((p) => h("li", {}, p))));
    }
  };
  const userUrl = (u, path = "") => `/api/users/${encodeURIComponent(u.login)}${path}`;
  const roleSelect = (value, attrs = {}) => h("select", attrs, Object.keys(ROLES).map((x) => h("option", { value: x, selected: x === value }, x)));
  const estimateName = Object.fromEntries(r.estimates.map((e) => [e.id, e.name]));
  const rows = r.users.map((u) => {
    const projects = new Set(u.projects);
    const estimates = new Set(u.estimates);
    const box = (set, id, label) => h("label", {}, h("input", { type: "checkbox", "data-id": id, checked: set.has(id), onchange: (e) => (e.target.checked ? set.add(id) : set.delete(id)) }), ` ${label}`);
    const password = h("input", { type: "password", placeholder: "new password", autocomplete: "new-password", style: "width:150px" });
    const access = u.role === "owner"
      ? h("span", { class: "muted" }, "every project and estimate")
      : h(
          "details",
          {},
          h("summary", {}, `${u.projects.length} project(s), ${u.estimates.length} estimate(s)`),
          h(
            "div",
            { class: "access" },
            h("strong", {}, "Projects"),
            r.projects.length ? r.projects.map((p) => box(projects, p.id, p.name)) : h("span", { class: "muted" }, "none yet"),
            h("strong", {}, "Estimates (and the projects of all their blocks)"),
            r.estimates.length ? r.estimates.map((e) => box(estimates, e.id, e.name)) : h("span", { class: "muted" }, "none yet"),
            h("div", {}, h("button", { class: "small", onclick: () => act("PUT", userUrl(u, "/access"), { projects: [...projects], estimates: [...estimates] }) }, "Save access")),
          ),
        );
    return h(
      "tr",
      { "data-login": u.login, class: u.active ? null : "muted" },
      h("td", {}, u.login),
      h("td", {}, u.name),
      h("td", {}, roleSelect(u.role, { onchange: (e) => act("PATCH", userUrl(u), { role: e.target.value }) })),
      h("td", {}, u.active ? "active" : "disabled"),
      h("td", { class: "nowrap" }, u.last_sign_in ? new Date(u.last_sign_in).toLocaleString() : "never"),
      h("td", {}, access, u.incomplete.length ? h("div", { class: "warn" }, `Cannot open ${u.incomplete.map((id) => estimateName[id] || id).join(", ")}: give the projects of every block too.`) : null),
      h(
        "td",
        { class: "nowrap" },
        password,
        " ",
        h("button", { class: "small", onclick: () => password.value && act("PATCH", userUrl(u), { password: password.value }) }, "Set password"),
        " ",
        h("button", { class: "small", onclick: () => act("PATCH", userUrl(u), { active: !u.active }) }, u.active ? "Disable" : "Enable"),
      ),
    );
  });
  const login = h("input", { name: "new-login", placeholder: "e.g. asha", autocomplete: "off", style: "width:120px" });
  const name = h("input", { name: "new-name", placeholder: "as shown in the app", style: "width:180px" });
  const role = roleSelect("estimator", { name: "new-role" });
  const password = h("input", { name: "new-password", type: "password", autocomplete: "new-password", style: "width:160px" });
  const add = () => act("POST", "/api/users", { login: login.value.trim(), name: name.value.trim() || login.value.trim(), role: role.value, password: password.value });
  const detail = (a) => Object.entries(a).filter(([k]) => !["time", "event", "login", "by"].includes(k)).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`).join("; ");
  return [
    panel(
      "Users",
      h("p", { class: "hint" }, "Owners open every project and estimate. Everyone else opens only what is ticked here; an estimate opens only with the projects of all its blocks."),
      h("ul", {}, Object.entries(ROLES).map(([k, v]) => h("li", {}, h("strong", {}, k), `: ${v}`))),
      failed,
      h("div", { class: "table-wrap" }, table(["Login", "Name", "Role", "State", "Last signed in", "May open", ""], rows)),
    ),
    panel(
      "Add a user",
      h("div", { class: "row" }, field("Login", login), field("Name", name), field("Role", role), field("Password", password), h("button", { class: "primary", onclick: add }, "Add user")),
      h("p", { class: "hint" }, "Give the password to them in person; they change it under Account. Others using BuildMetric over a network brings in PyMuPDF's GNU AGPL v3: read LICENSING.md first."),
    ),
    panel(
      "Sign-ins and changes",
      h("div", { class: "table-wrap", style: "max-height:40vh" }, table(["When", "What", "Who", "By", "Details"], activity.map((a) => h("tr", {}, h("td", { class: "nowrap" }, new Date(a.time).toLocaleString()), h("td", {}, a.event), h("td", {}, a.login || ""), h("td", {}, a.by || ""), h("td", { class: "notes" }, detail(a)))))),
    ),
  ];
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
    if (!upload.files.length || !(await ask("Replace the whole model with this file? The current model is kept in the history.", { yes: "Replace the model", danger: true }))) return;
    const form = new FormData();
    form.append("file", upload.files[0]);
    try {
      await flush();
      const r = await api("POST", projectUrl("/model.yaml"), form, true);
      state.model = r.model;
      state.problems = r.problems;
      state.evidence = null;
      modelChanged();
      render();
    } catch (e) {
      toastError(e.message);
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
      h("p", { class: "hint" }, "Plaster height is the default wall-finish height (floor to slab soffit); brick height is floor to beam bottom; external height is the height of the outside faces measured with the level (floor to floor; for the top level, to the top of the parapet). Rooms, walls and external faces can override them."),
      editTable(m.levels, [
        { label: "Id", key: "id", required: true, width: 70 },
        { label: "Name", key: "name", required: true, width: 160 },
        { label: "Plaster height (mm)", key: "plaster_height_mm", type: "int", num: true },
        { label: "Brick height (mm)", key: "brick_height_mm", type: "int", num: true },
        { label: "External height (mm)", key: "external_height_mm", type: "int", num: true, dropEmpty: true },
        { label: "Storey height (mm)", key: "storey_height_mm", type: "int", num: true, dropEmpty: true, help: "Floor-to-floor height for columns (overridden per column if set)" },
        noteCol,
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
  const box = h("section", { class: "panel", id: "ruleset-panel" }, title(), h("p", { class: "muted" }, "Loading…"));
  const act = async (method, path, body, isForm = false) => {
    try {
      await flush();
      show(await api(method, projectUrl(path), body, isForm));
      modelChanged(); // the lines' statuses and the rule set of the takeoff shown are not these
    } catch (e) {
      toastError(e.message);
    }
  };
  const show = (r) => {
    const confirmed = r.status === "CONFIRMED";
    const by = h("input", { placeholder: "Name, designation", style: "width:220px", value: state.session?.user?.name || "" });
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
    setChildren(
      box,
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
      !allowed("project.confirm")
        ? h("p", { class: "hint" }, "An owner or a reviewer confirms the rule set.")
        : confirmed
        ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: async () => (await ask("Withdraw the confirmation? The rules stay as they are.", { yes: "Withdraw", danger: true })) && act("POST", "/ruleset/withdraw") }, "Withdraw confirmation"))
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
        r.own ? h("button", { class: "danger", onclick: async () => (await ask("Go back to the packaged preset? This project's copy and its confirmation are dropped.", { yes: "Go back", danger: true })) && act("DELETE", "/ruleset") }, "Back to the packaged preset") : null,
      ),
    );
  };
  api("GET", projectUrl("/ruleset")).then(show, (e) => box.replaceChildren(title(), h("p", { class: "err" }, e.message)));
  return box;
}

// ---------------------------------------------------------------------------------------------
// Drawings

async function viewDrawings() {
  const seq = renderSeq;
  const drawingId = state.drawingId;
  const drawings = state.meta.drawings;
  await evidence();
  if (seq !== renderSeq) return;
  const file = h("input", { type: "file", accept: "application/pdf,.pdf,.dxf,.dwg,image/png,image/jpeg,image/tiff,.png,.jpg,.jpeg,.tif,.tiff" });
  const pages = h("input", { value: "1", style: "width:90px", title: "A page number, a list such as 1,3-5, or all" });
  const status = h("span", { class: "muted" });
  const upload = async () => {
    if (!file.files.length) return toast("Choose a PDF, DXF, DWG or image first.");
    const form = new FormData();
    form.append("file", file.files[0]);
    form.append("pages", pages.value.trim() || "1");
    status.textContent = "Reading the drawing…";
    try {
      const r = await api("POST", projectUrl("/drawings"), form, true);
      await loadProject(state.pid);
      if (r.failed?.length) toast(`Some pages were not read:\n${r.failed.join("\n")}`);
      go("drawings", r.entry.id);
    } catch (e) {
      status.textContent = "";
      toastError(e.message);
    }
  };
  const maxMb = state.info?.max_upload_mb;
  const demoText = state.session?.demo_banner || "";
  const list = panel(
    "Drawings",
    demoText ? h("p", { class: "demo-note" }, demoText) : null,
    h("p", { class: "hint" }, `Upload a vector PDF exported from CAD, a DXF, a DWG (when ODA File Converter or LibreDWG is installed), or a scanned PDF / PNG / JPEG / TIFF image for assisted measuring.${maxMb ? ` Max upload size: ${maxMb} MB.` : ""}`),
    h("div", { class: "row" }, field("PDF, DXF, DWG or image", file), field("Pages (1, 1-3, all)", pages), h("button", { class: "primary", onclick: upload }, "Upload and read"), status),
    drawings.length
      ? h("div", { class: "table-wrap", style: "margin-top:12px;max-height:30vh" }, table(
          ["File", "Page", "Title", "Schedule", "Tags", "Labels", "Rooms", "Walls", "Findings", "Applied to", ""],
          drawings.map((d) => h(
            "tr",
            { class: d.id === drawingId ? "sub" : null },
            h("td", {}, h("a", { onclick: () => go("drawings", d.id) }, d.filename), d.revision > 1 ? h("span", { class: "prov", title: `Revision ${d.revision}` }, ` rev ${d.revision}`) : null, d.format === "dxf" ? h("span", { class: "prov" }, " DXF") : d.format === "dwg" ? h("span", { class: "prov", title: d.converter || "DWG converted locally" }, " DWG") : (d.format === "raster" || d.raster) ? h("span", { class: "prov", title: "Scanned PDF or image (assisted mode)" }, " scan") : null, d.kind === "structural" ? h("span", { class: "prov" }, " structural") : d.kind === "elevation" ? h("span", { class: "prov" }, " elevation") : null, d.region ? h("span", { class: "prov", title: "One plan cropped out of the sheet" }, " region") : null),
            h("td", { class: "nowrap" }, d.page === undefined ? "" : `${d.page + 1} of ${d.pages}`),
            h("td", {}, fmt(d.title)),
            h("td", { class: "num" }, fmt(d.schedule_rows)),
            h("td", { class: "num" }, fmt(d.tags)),
            h("td", { class: "num" }, fmt(d.rooms)),
            h("td", { class: "num" }, d.kind === "structural" ? `${d.footings ?? 0}F/${d.columns ?? 0}C` : d.kind === "elevation" ? `${d.elevation_bays ?? 0} bay` : d.spaces ?? h("span", { class: "muted" }, "—")),
            h("td", { class: "num" }, d.kind === "structural" ? `${d.beams ?? 0}B/${d.slabs ?? 0}S` : d.kind === "elevation" ? `${d.elevation_gables ?? 0} gable` : d.walls ?? h("span", { class: "muted" }, "—")),
            h("td", { class: "num" }, fmt(d.issues)),
            h("td", {}, fmt(d.level)),
            h("td", {}, h("button", { class: "small danger", onclick: async () => {
              if (!(await ask(`Delete ${d.filename} (page ${d.page + 1})? The model is not changed.`, { yes: "Delete", danger: true }))) return;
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
  if (!drawingId) return list;
  const r = await api("GET", projectUrl(`/drawings/${encodeURIComponent(drawingId)}`));
  if (seq !== renderSeq) return;
  return [list, drawingReview(r.entry, r.extraction)];
}

// A shape on the drawing picked for review or editing: what it is, its box, and the page point
// an edit of it applies to.
const centreOf = (b) => [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
const SPACE_KINDS = { room: "room", not_room: "not a room", open: "open to the sky" };
function shapeHit(kind, shape, at = null) {
  const point = at || (kind === "space" && shape.point) || centreOf(shape.bbox);
  return { kind, id: shape.id, bbox: shape.bbox, at: point.map((v) => Math.round(v * 100) / 100), shape };
}

function describeHit(x) {
  const sh = x.shape;
  if (x.kind === "space") return `Space ${sh.id} · ${sh.name ?? "no name"} · ${sh.length_mm} × ${sh.breadth_mm} · ${sh.area_m2.toFixed(3)} m²${sh.kind && sh.kind !== "room" ? ` · ${SPACE_KINDS[sh.kind]}` : ""}`;
  if (x.kind === "opening") return `Opening ${sh.id} · ${sh.tag ?? "no tag"} · ${sh.width_mm} wide in a ${sh.thickness_mm} wall`;
  if (x.kind === "wall") return `Wall ${sh.id} · ${sh.description} · ${sh.length_mm} × ${sh.thickness_mm}`;
  if (x.kind === "footing") return `Footing ${sh.id} · ${sh.tag ?? "no mark"} · ${sh.length_mm} × ${sh.breadth_mm}`;
  if (x.kind === "column") return `Column ${sh.id} · ${sh.tag ?? "no mark"} · ${sh.diameter_mm ? `${sh.diameter_mm} dia` : `${sh.width_mm} × ${sh.depth_mm}`}${sh.on_wall_layer ? " · found on wall layer" : ""}`;
  if (x.kind === "beam") return `Beam ${sh.id} · ${sh.tag ?? "no mark"} · L ${sh.length_mm}${sh.width_mm ? ` × ${sh.width_mm}${sh.depth_mm ? ` × ${sh.depth_mm}` : ""}` : sh.centreline ? " (single line)" : ""}`;
  if (x.kind === "slab") return `Slab ${sh.id} · ${sh.tag ?? "no mark"} · ${sh.length_mm} × ${sh.breadth_mm}${sh.thickness_mm ? ` · ${sh.thickness_mm} thk` : ""}${sh.openings?.length ? ` · ${sh.openings.length} opening(s)` : ""}${sh.rectangular === false ? " · non-rectangular" : ""}`;
  if (x.kind === "elev_bay") return `Elevation bay ${sh.id} · ${sh.description} · ${sh.length_mm} × ${sh.height_mm} mm`;
  if (x.kind === "elev_gable") return `Elevation gable ${sh.id} · ${sh.description} · base ${sh.base_mm} × rise ${sh.height_mm} mm`;
  return `External faces ${sh.id} · ${sh.kind === "outside" ? "round the building" : `round ${sh.around}`} · ${sh.length_mm} mm along walls · ${sh.openings.length} opening(s)`;
}

function drawingReview(entry, ex) {
  // Boundary lines (page points): the stored ones, plus any drawn since; read again to use them.
  const lines = (entry.boundaries || []).map((l) => [...l]);
  const g = ex.geometry;
  const st = ex.structure;
  const el = ex.elevation;
  const isStruct = ex.kind === "structural";
  const isElev = ex.kind === "elevation";
  const schedRows = ex.schedules.flatMap((sc) => sc.rows);
  const structScheds = ex.structural_schedules || [];
  const structMarks = [
    ...structScheds.flatMap((sc) => [...sc.footings, ...sc.columns, ...sc.beams, ...sc.slabs].map((r) => r.tag)),
    ...(state.model.footing_types || []).map((t) => t.tag),
    ...(state.model.column_types || []).map((t) => t.tag),
  ];
  const tagGroups = new Map([...groupBy(ex.tags, (t) => t.tag)].sort(([a], [b]) => natural(a, b)));
  const roomGroups = groupBy(ex.rooms, (r) => `${r.name ?? ""}|${r.length_mm}|${r.breadth_mm}`);
  const known = new Set(schedRows.map((r) => r.tag));
  const tb = ex.title_block || {};

  let picked = [];
  const selection = h("div");
  const pending = h("div");
  const ocrPanel = h("div");
  const runOcr = async (box, mode = "text") => {
    ocrPanel.replaceChildren(panel("Crop OCR proposals", h("p", { class: "muted" }, "Reading the selected crop locally with Tesseract…")));
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/ocr`), { box, mode });
      const modeSel = h("select", {}, [["text", "General text"], ["room", "Room label + size"], ["schedule", "Door/window rows"]].map(([v, lbl]) => h("option", { value: v, selected: v === mode }, lbl)));
      modeSel.value = mode;
      const rooms = r.proposals?.rooms || [];
      const schedRows = r.proposals?.schedule_rows || [];
      ocrPanel.replaceChildren(panel(
        "Crop OCR proposals",
        h("p", { class: r.low_confidence ? "warn-text" : "notes" }, `${r.engine}${r.min_confidence !== null ? ` · min conf ${r.min_confidence}%` : ""}${r.low_confidence ? " (verify carefully)" : ""}`),
        r.warnings?.length ? h("ul", { class: "issues" }, r.warnings.map((w) => h("li", {}, w))) : null,
        r.lines?.length
          ? h("div", { class: "table-wrap", style: "max-height:160px" }, table(["Recognized text", "Conf"], r.lines.map((ln) => h("tr", {}, h("td", {}, ln.text), h("td", { class: ln.low_confidence ? "err num" : "num" }, `${ln.confidence}%`)))))
          : h("p", { class: "muted" }, "No text recognized in this crop."),
        rooms.length ? h("div", { style: "margin-top:8px" }, h("strong", {}, "Proposed room labels:"), ...rooms.map((rm) => h("div", { class: "row", style: "margin-top:4px" }, h("span", {}, `${rm.name || "(unnamed)"} · ${rm.length_mm} × ${rm.breadth_mm} mm`), ex.scale.mm_per_pt ? h("button", { class: "small", onclick: () => drawPending("room", box, rm.name || "") }, "Draft room at crop box") : null))) : null,
        schedRows.length ? h("div", { style: "margin-top:8px" }, h("strong", {}, "Proposed schedule rows:"), h("ul", { class: "issues" }, schedRows.map((sr) => h("li", {}, `${sr.tag} (${sr.kind || "?"}) ${sr.width_mm} × ${sr.height_mm} mm`)))) : null,
        h("div", { class: "row", style: "margin-top:8px" }, field("Mode", modeSel), h("button", { class: "small", onclick: () => runOcr(box, modeSel.value) }, "Read crop again"), h("button", { class: "small", onclick: () => ocrPanel.replaceChildren() }, "Dismiss")),
      ));
    } catch (e) {
      ocrPanel.replaceChildren(panel("Crop OCR proposals", h("p", { class: "err" }, e.message), h("button", { class: "small", onclick: () => ocrPanel.replaceChildren() }, "Dismiss")));
    }
  };
  const view = viewer(ex, {
    drawingId: entry.id,
    lines,
    onPick: (hit, add) => {
      if (!add) picked = hit ? [hit] : [];
      else if (hit) picked = picked.some((x) => x.id === hit.id) ? picked.filter((x) => x.id !== hit.id) : [...picked, hit];
      view.select(picked);
      drawSelection();
    },
    onDrawn: (tool, shape) => drawPending(tool, shape),
    onOcr: (box) => runOcr(box),
  });
  const pick = (hit) => {
    picked = [hit];
    view.select(picked);
    view.highlight([hit.bbox]);
    drawSelection();
  };

  // Edits are stored with the drawing and the page read again with them.
  const addEdits = async (edits) => {
    try {
      for (const edit of edits) await api("POST", projectUrl(`/drawings/${entry.id}/edits`), edit);
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  const runTakeoff = async () => {
    try {
      await takeoffNow();
      drawSelection();
    } catch (e) {
      toastError(e.detail?.problems?.length ? `${e.message}:\n${e.detail.problems.slice(0, 8).join("\n")}` : e.message);
    }
  };

  // The bar groups of the members selected, in the Reinforcement tab.
  const barsOf = (ids) => {
    const bars = (state.model.bar_groups || []).filter((b) => b.member && ids.includes(b.member));
    if (!bars.length) return null;
    // The link is the mark (the id beside it): links named by member ids stay one per member.
    return h("p", {}, h("strong", {}, "Bars: "), bars.map((b) => [h("a", { onclick: () => showRow(b.id), title: `Open bar group ${b.id} in the Reinforcement tab` }, b.mark), h("span", { class: "prov" }, ` ${b.id}`), "  "]));
  };

  const linesBlock = (ids) => {
    if (!ids.length) return null;
    const found = linesFrom(ids);
    if (found === null) return h("div", { class: "row" }, h("span", { class: "muted" }, "Run the takeoff to see the measurement lines that use it."), h("button", { class: "small", onclick: runTakeoff }, "Run takeoff"));
    if (!found.length) return h("p", { class: "muted" }, "No measurement line uses it.");
    return h(
      "div",
      {},
      h("p", { class: "notes" }, `Measured in ${found.length} line(s); click one to open it in the takeoff.`),
      h("div", { class: "table-wrap", style: "max-height:220px" }, table(["Item", "Ref", "Description", "Qty"], found.slice(0, 60).map((f) => h(
        "tr",
        { class: "clickable", onclick: () => showLines([f]) },
        h("td", {}, f.item.code),
        h("td", { class: "nowrap" }, f.ln.id),
        h("td", {}, f.ln.description || f.ln.location),
        h("td", { class: "num" }, fmt(f.ln.quantity)),
      )), { num: ["Qty"] })),
      h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "small", onclick: () => showLines(found) }, "Show them all in the takeoff")),
    );
  };

  const actions = () => {
    const of = (kind) => picked.filter((x) => x.kind === kind);
    const spaces = of("space");
    const ops = of("opening");
    const walls = of("wall");
    const out = [];
    if (spaces.length) {
      const at = spaces.map((x) => x.at);
      const name = h("input", { value: spaces.length === 1 ? spaces[0].shape.name ?? "" : "", placeholder: "e.g. ELECTRICAL", style: "width:170px" });
      const named = () => (name.value.trim() ? addEdits([{ action: "name_space", at, name: name.value.trim() }]) : toast("Enter a name."));
      out.push(
        h("div", { class: "row" }, field(spaces.length > 1 ? `Name of the ${spaces.length} spaces` : "Room name", name), h("button", { class: "primary", onclick: named }, "Name")),
        h("div", { class: "row", style: "margin-top:6px" }, [["not_room", "Not a room (shaft, void)"], ["open", "Open to the sky (duct, light well)"], ["room", "A room"]]
          .filter(([kind]) => kind !== "room" || spaces.some((x) => x.shape.kind && x.shape.kind !== "room"))
          .map(([kind, label]) => h("button", { class: "small", onclick: () => addEdits([{ action: "space_kind", at, kind }]) }, label))),
      );
    }
    if (ops.length) {
      const at = ops.map((x) => x.at);
      const tags = [...new Set([...schedRows.map((r) => r.tag), ...(state.model.opening_types || []).map((x) => x.tag)])].filter(Boolean).sort(natural);
      const tag = h("input", { list: "dl-op-tags", placeholder: "e.g. D4P", style: "width:100px" });
      const like = h("select", {}, h("option", { value: "" }, "—"), tags.map((x) => h("option", { value: x, selected: ops[0].shape.tag === x }, x)));
      const tagged = () => (tag.value.trim() ? addEdits([{ action: "tag_opening", at, tag: tag.value.trim(), like: like.value || null }]) : toast("Enter a tag."));
      out.push(
        datalist("dl-op-tags", tags),
        h("div", { class: "row", style: "margin-top:8px" }, field(ops.length > 1 ? `Tag of the ${ops.length} openings` : "Tag", tag), field("A new tag takes the size of", like), h("button", { class: "primary", onclick: tagged }, "Set the tag")),
        h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "small danger", onclick: () => addEdits([{ action: "remove_opening", at }]) }, ops.length > 1 ? "Not openings (the spaces either side join)" : "Not an opening (the spaces either side join)")),
      );
    }
    if (walls.length) {
      out.push(h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "small danger", onclick: () => addEdits(walls.map((x) => ({ action: "remove_wall", box: x.bbox }))) }, walls.length > 1 ? "Not walls (rooms either side join)" : "Not a wall (the rooms either side join)")));
    }
    for (const elKind of ["footing", "column", "beam", "slab"]) {
      const subset = of(elKind);
      if (!subset.length) continue;
      const at = subset.map((x) => x.at);
      const tag = h("input", { list: "dl-struct-marks", placeholder: "e.g. F1 / C1 / FB1", style: "width:120px" });
      const tagged = () => (tag.value.trim() ? addEdits([{ action: "tag_structure", element: elKind, at, tag: tag.value.trim() }]) : toast("Enter a mark."));
      out.push(
        datalist("dl-struct-marks", structMarks),
        h("div", { class: "row", style: "margin-top:8px" }, field(subset.length > 1 ? `Mark for the ${subset.length} ${elKind}s` : `Mark (${elKind})`, tag), h("button", { class: "primary", onclick: tagged }, "Set the mark")),
        h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "small danger", onclick: () => addEdits([{ action: "remove_structure", element: elKind, at }]) }, `Remove ${subset.length > 1 ? `${elKind}s` : elKind} from reading`)),
      );
    }
    return out;
  };

  const drawSelection = () => {
    if (!picked.length) {
      const hintText = ex.is_raster
        ? (ex.scale.ratio
            ? "Scanned sheet calibrated: use Draw tools below (draw room, draw wall, draw opening / structural members) or Crop OCR on labels and schedules. Automatic scan takeoff is never performed."
            : "Scanned sheet: calibrate scale first using the measure tool + Scale panel, or enter 1:scale directly; then draw rooms/walls or use Crop OCR.")
        : st
          ? "Click a footing, column, beam or slab on the drawing (shift-click to add more) to see its model entries and measurement lines, or set its mark or remove a false positive. Draw missing elements with the structural draw tools."
          : g
            ? "Click a room, wall or opening on the drawing (shift-click to add more) to see its model entries and the measurement lines that use it, and to fix it: name a room, mark a duct open to the sky, give one opening another tag (a D4 that is a D4P), or remove what is not there. Draw what the reader missed with the draw tools under the drawing."
            : isStruct
              ? "No structural members were read yet. Set the scale and layer roles first."
              : isElev
                ? (el ? "Click a bay or gable on the elevation to inspect its dimensions, or review and apply proposals below." : "No elevation outline was read yet. Set the scale and layer roles first.")
                : "No walls were read, so there is nothing to select. Set the scale and the layer roles first.";
      selection.replaceChildren(panel("Select on the drawing", h("p", { class: "hint" }, hintText)));
      return;
    }
    const ids = [...new Set(picked.flatMap((x) => entriesAt(entry.id, [x.bbox])))];
    selection.replaceChildren(panel(
      picked.length > 1 ? `Selected (${picked.length})` : "Selected",
      h("ul", { class: "issues" }, picked.map((x) => h("li", {}, describeHit(x), x.shape.notes?.length ? h("div", { class: "notes" }, x.shape.notes.join(" ")) : null))),
      h("p", {}, h("strong", {}, "In the model: "), ids.length ? ids.map((id) => [h("a", { onclick: () => showRow(id), title: "Open its row" }, id), " "]) : h("span", { class: "muted" }, entry.level ? "no entry: apply the drawing again to add it." : "not applied to the model yet.")),
      barsOf(ids),
      linesBlock(ids),
      g || st ? actions() : null,
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "small", onclick: () => { picked = []; view.select([]); drawSelection(); } }, "Clear the selection")),
    ));
  };

  const drawPending = (tool, shape, presetName = "") => {
    if (!tool || !shape) return pending.replaceChildren();
    const k = ex.scale.mm_per_pt;
    const size = (a, b) => (k ? `≈ ${Math.round(a * k)}${b === undefined ? "" : ` × ${Math.round(b * k)}`} mm` : "");
    const cancel = h("button", { class: "small", onclick: () => { view.clearDrawn(); drawPending(null); } }, "Cancel");
    if (tool === "wall") {
      const thickness = h("input", { value: "115", list: "dl-thickness", inputmode: "numeric", style: "width:80px" });
      const add = () => {
        const mm = Number(thickness.value);
        if (!(Number.isInteger(mm) && mm >= 50 && mm <= 600)) return toast("The thickness is a whole number of mm, 50 to 600.");
        addEdits([{ action: "add_wall", a: shape.slice(0, 2), b: shape.slice(2), thickness_mm: mm }]);
      };
      pending.replaceChildren(panel("Add the wall drawn", h("p", { class: "hint" }, `Centre line ${size(Math.abs(shape[2] - shape[0]) + Math.abs(shape[3] - shape[1]))}; an end clicked a little short of a wall is taken to it. The rooms either side are read again.`), datalist("dl-thickness", ["75", "100", "115", "150", "230"]), h("div", { class: "row" }, field("Thickness (mm)", thickness), h("button", { class: "primary", onclick: add }, "Add this wall"), cancel)));
    } else if (tool === "opening") {
      const tags = [...new Set([...schedRows.map((r) => r.tag), ...(state.model.opening_types || []).map((x) => x.tag)])].filter(Boolean).sort(natural);
      const tag = h("input", { list: "dl-new-tags", placeholder: "e.g. D1", style: "width:90px" });
      const like = h("select", {}, h("option", { value: "" }, "—"), tags.map((x) => h("option", { value: x }, x)));
      const add = () => addEdits([{ action: "add_opening", a: shape.slice(0, 2), b: shape.slice(2), tag: tag.value.trim() || null, like: like.value || null }]);
      pending.replaceChildren(panel("Add the opening drawn", h("p", { class: "hint" }, `From jamb to jamb along its wall, ${size(Math.abs(shape[2] - shape[0]) + Math.abs(shape[3] - shape[1]))}. The rooms on either side are found from the drawing.`), datalist("dl-new-tags", tags), h("div", { class: "row" }, field("Tag", tag), field("A new tag takes the size of", like), h("button", { class: "primary", onclick: add }, "Add this opening"), cancel)));
    } else if (tool === "footing") {
      const tag = h("input", { list: "dl-new-ft", placeholder: "e.g. F1", style: "width:90px" });
      const add = () => addEdits([{ action: "add_footing", box: shape, tag: tag.value.trim() || null }]);
      pending.replaceChildren(panel("Add the footing drawn", h("p", { class: "hint" }, `Outline ${size(shape[2] - shape[0], shape[3] - shape[1])}.`), datalist("dl-new-ft", structMarks), h("div", { class: "row" }, field("Mark", tag), h("button", { class: "primary", onclick: add }, "Add this footing"), cancel)));
    } else if (tool === "column") {
      const tag = h("input", { list: "dl-new-col", placeholder: "e.g. C1", style: "width:90px" });
      const circ = h("input", { type: "checkbox" });
      const add = () => addEdits([{ action: "add_column", box: shape, tag: tag.value.trim() || null, circular: circ.checked }]);
      pending.replaceChildren(panel("Add the column drawn", h("p", { class: "hint" }, `Outline ${size(shape[2] - shape[0], shape[3] - shape[1])}.`), datalist("dl-new-col", structMarks), h("div", { class: "row" }, field("Mark", tag), h("label", {}, circ, " Circular"), h("button", { class: "primary", onclick: add }, "Add this column"), cancel)));
    } else if (tool === "beam") {
      const tag = h("input", { list: "dl-new-bm", placeholder: "e.g. FB1", style: "width:90px" });
      const w = h("input", { placeholder: "optional", inputmode: "numeric", style: "width:80px" });
      const add = () => {
        const rawW = w.value.trim();
        const widthMm = rawW ? Number(rawW) : null;
        if (rawW && !(Number.isInteger(widthMm) && widthMm >= 50 && widthMm <= 1200)) return toast("Width is 50 to 1200 mm.");
        addEdits([{ action: "add_beam", a: shape.slice(0, 2), b: shape.slice(2), width_mm: widthMm, tag: tag.value.trim() || null }]);
      };
      pending.replaceChildren(panel("Add the beam drawn", h("p", { class: "hint" }, `Span ${size(Math.abs(shape[2] - shape[0]) + Math.abs(shape[3] - shape[1]))}. Leave width blank for a single-line beam.`), datalist("dl-new-bm", structMarks), h("div", { class: "row" }, field("Mark", tag), field("Width (mm)", w), h("button", { class: "primary", onclick: add }, "Add this beam"), cancel)));
    } else {
      const name = h("input", { value: presetName, placeholder: "e.g. STORE", style: "width:150px" });
      const add = () => (name.value.trim() ? addEdits([{ action: "add_room", box: shape, name: name.value.trim() }]) : toast("Enter the room's name."));
      pending.replaceChildren(panel("Add the room drawn", h("p", { class: "hint" }, `A rectangle ${size(shape[2] - shape[0], shape[3] - shape[1])}. Use it where no closed space was found; where a wall is missing, draw the wall instead.`), h("div", { class: "row" }, field("Room name", name), h("button", { class: "primary", onclick: add }, "Add this room"), cancel)));
    }
  };

  const level = h("input", { list: "dl-levels", value: entry.level || tb.level || (state.model.levels?.[0]?.id ?? "GF"), style: "width:90px" });
  const isFramingWithCols = isStruct && st && ((st.beams?.length || st.slabs?.length) && st.columns?.length && !(st.footings || []).length);
  const colsLevelSelect = h(
    "select",
    {},
    [
      h("option", { value: "__auto__" }, "Auto (skip on upper framing plans)"),
      h("option", { value: "" }, "Skip columns from this drawing"),
      ...(state.model.levels || []).map((l) => h("option", { value: l.id }, `Also draft columns onto ${l.id}`)),
    ],
  );
  const notes = h("ul", { class: "issues" });
  const diffBox = h("div", { class: "notes", style: "margin-top:8px" });
  const refreshDiff = async (afterApply = false) => {
    try {
      const list = await api("GET", projectUrl("/baselines"));
      const latest = list.find((b) => !b.broken);
      if (!latest) return diffBox.replaceChildren();
      const openChanges = () => {
        state.changesBaseline = latest.id;
        go("changes");
      };
      if (afterApply && !state.problems.length) {
        try {
          const c = await api("GET", projectUrl(`/baselines/${encodeURIComponent(latest.id)}/changes`));
          const n = c.counts;
          return diffBox.replaceChildren(
            h(
              "div",
              { class: "row" },
              h("span", { class: n.verifications_lapsed ? "warn" : "notes" }, `Since '${latest.label}': ${n.added} added, ${n.removed} removed, ${n.changed} changed (${n.items_changed} item(s); ${n.verifications_lapsed} verification(s) lapsed).`),
              h("button", { class: "small", onclick: openChanges }, "Compare on Changes tab"),
            ),
          );
        } catch (_) {}
      }
      diffBox.replaceChildren(
        h("div", { class: "row" }, h("span", {}, `Baseline '${latest.label}' is saved.`), h("button", { class: "small", onclick: openChanges }, "Compare changes")),
      );
    } catch (_) {
      diffBox.replaceChildren();
    }
  };
  refreshDiff(false);
  const apply = async () => {
    const extra = isFramingWithCols && colsLevelSelect.value !== "__auto__" ? { columns_level: colsLevelSelect.value } : {};
    const r = await applyDrawingToModel(entry.id, level.value.trim(), extra);
    if (!r) return;
    notes.replaceChildren(...r.notes.map((n) => h("li", {}, n)));
    drawSelection();
    await refreshDiff(true);
  };
  const spaceName = (id) => g?.spaces.find((x) => x.id === id)?.name ?? id;

  const side = h(
    "div",
    { class: "side" },
    pending,
    ocrPanel,
    selection,
    kindPanel(entry, ex),
    isElev ? elevationProposalsPanel(entry, ex, view) : panel(
      "Use in the model",
      tb.title || tb.drawing_no ? h("p", { class: "notes" }, [tb.drawing_no && `Drawing ${tb.drawing_no}`, tb.title, tb.revision && `Rev ${tb.revision}`].filter(Boolean).join(" · ")) : null,
      ex.kind === "structural" ? h("p", { class: "hint" }, "Adds the footing, column, beam and slab schedules and the members drawn on this level (upper framing plans skip columns unless you pick a lower storey below; repeat columns across storeys from the Structure tab). What you set by hand is kept when reading again; schedule conflicts are marked NEEDS REVIEW.") : h("p", { class: "hint" }, g
        ? "Adds the schedule as opening types, each closed space as a room (identical rooms grouped), each wall for brickwork, each opening with its host wall and the rooms on either side, and the outlines of the external faces. Then set the finishes of the rooms and check the walls. Applying again after edits keeps what you set by hand on the entries read again."
        : "Adds the schedule as opening types, the room labels as rooms (identical rooms grouped) and one opening group per tag. No walls were read, so assign the rooms of each opening by hand."),
      entry.level ? h("p", { class: "notes" }, `Applied to ${entry.level}.${state.revisionNotice?.did === entry.id ? " Revision uploaded: review findings and edits below, then apply again to update the model." : ""}`) : null,
      datalist("dl-levels", (state.model.levels || []).map((l) => l.id)),
      h("div", { class: "row" }, field(tb.level ? `Level (the title says ${tb.level})` : "Level", level), isFramingWithCols ? field("Framing-plan columns", colsLevelSelect) : null, h("button", { class: "primary", onclick: apply }, "Apply to model")),
      notes,
      diffBox,
    ),
    revisionPanel(entry),
    panel(
      `Findings (${ex.issues.length + (entry.dxf?.notes?.length || 0)})`,
      entry.dxf ? h("p", { class: "notes" }, `Converted from DXF (units: ${entry.dxf.units}), drawn at 1:${entry.dxf.ratio}. `, entry.dxf.notes.join(" ")) : null,
      ex.issues.length ? h("ul", { class: "issues" }, ex.issues.map((i) => h("li", {}, i))) : h("p", { class: "muted" }, "Nothing to report."),
    ),
    !isElev ? editsPanel(entry, ex, view) : null,
    scalePanel(entry, ex, view),
    regionPanel(entry, ex, view),
    g ? geometryPanels(g, view, spaceName, pick) : null,
    g ? boundaryPanel(entry, ex, view, lines) : null,
    isStruct && st ? structuralGeometryPanels(st, pick) : null,
    !isElev ? (isStruct ? structuralSchedulePanels(structScheds, view, entry.id) : panel(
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
    )) : null,
    !isStruct && !isElev ? panel(
      `Tags on the plan (${ex.tags.length})`,
      table(["Tag", "Count", "In schedule"], [...tagGroups].map(([tag, hits]) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight(hits.map((t) => t.bbox)) },
        h("td", {}, tag),
        h("td", { class: "num" }, hits.length),
        h("td", {}, known.has(tag) ? "yes" : h("span", { class: "err" }, "no")),
      ))),
    ) : null,
    !isStruct && !isElev ? panel(
      `Room labels (${ex.rooms.length})`,
      table(["Name", "L × B (mm)", "Count"], [...roomGroups].map(([, labels]) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight(labels.map((l) => l.bbox)) },
        h("td", {}, labels[0].name ?? h("span", { class: "err" }, "no name")),
        h("td", { class: "nowrap" }, `${labels[0].length_mm} × ${labels[0].breadth_mm}`),
        h("td", { class: "num" }, labels.length),
      ))),
    ) : null,
    layerPanel(entry, ex),
  );

  // Opened from a model row or a takeoff line: its shapes are selected and shown.
  if (state.pick && (g || st)) {
    const boxes = state.pick.flatMap((id) => state.evidence?.[id]?.boxes || []);
    const same = (a, b) => a.every((v, i) => Math.abs(v - b[i]) < 0.05);
    const shapes = [
      ...(g ? g.openings.map((o) => shapeHit("opening", o)) : []),
      ...(g ? g.walls.map((w) => shapeHit("wall", w)) : []),
      ...(g ? g.spaces.map((sp) => shapeHit("space", sp)) : []),
      ...(g?.external || []).map((x) => shapeHit("face", x)),
      ...(st?.footings || []).map((f) => shapeHit("footing", f)),
      ...(st?.columns || []).map((c) => shapeHit("column", c)),
      ...(st?.beams || []).map((b) => shapeHit("beam", b)),
      ...(st?.slabs || []).map((sl) => shapeHit("slab", sl)),
    ];
    picked = shapes.filter((x) => boxes.some((b) => same(b, x.bbox)));
    view.select(picked);
  }
  state.pick = null;
  drawSelection();
  if (state.focus) {
    const boxes = state.focus;
    state.focus = null;
    setTimeout(() => view.highlight(boxes), 0);
  }
  return h("div", { class: "viewer-layout" }, view.el, side);
}

// Architectural, structural, or elevation: what the reader looks for.
function kindPanel(entry, ex) {
  const kind = h("select", {}, [
    ["architectural", "Architectural plan (rooms, walls, openings)"],
    ["structural", "Structural drawing (footings, columns, beams, slabs)"],
    ["elevation", "Elevation drawing (heights, steps, gables — proposals only)"],
  ].map(([v, label]) => h("option", { value: v, selected: v === ex.kind }, label)));
  kind.value = ex.kind;
  const reread = async () => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { kind: kind.value });
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  const differs = ex.suggested_kind && ex.suggested_kind !== ex.kind;
  return panel(
    "Kind of drawing",
    differs ? h("p", { class: "warn-text" }, `This looks like a ${ex.suggested_kind} drawing (from its layers, schedules and title).`) : null,
    h("div", { class: "row" }, kind, h("button", { onclick: reread }, "Read as this kind")),
  );
}

function elevationProposalsPanel(entry, ex, view) {
  const el = ex.elevation;
  const tb = ex.title_block || {};
  const levels = state.model.levels || [];
  const faces = state.model.external_faces || [];
  if (!el) {
    return panel(
      "Elevation proposals",
      h("p", { class: "muted" }, "No elevation geometry read yet. Set the drawing scale and layer roles below."),
    );
  }
  const levelSel = h(
    "select",
    { class: "elev-level-select" },
    levels.map((l) => h("option", { value: l.id, selected: l.id === (entry.level || tb.level || levels[0]?.id) }, `${l.id} – ${l.name}`)),
  );
  levelSel.value = entry.level || tb.level || levels[0]?.id || "GF";

  const targetSel = h("select", { class: "elev-target-face" });
  const descInput = h("input", { value: tb.title || `${entry.filename} elevation`, style: "width:200px" });
  const lenInput = h("input", { type: "number", value: el.total_length_mm ?? "", style: "width:100px" });

  const refreshTargets = () => {
    const lv = levelSel.value;
    const prev = targetSel.value;
    const matching = faces.filter((f) => f.level === lv);
    targetSel.replaceChildren(
      h("option", { value: "" }, "Create new external face"),
      ...matching.map((f) => h("option", { value: f.id }, `${f.id} — ${f.description || "?"} (${f.length_mm} mm)`)),
    );
    if (prev && matching.some((f) => f.id === prev)) targetSel.value = prev;
    else if (matching.length === 1) targetSel.value = matching[0].id;
    onTargetChange();
  };
  const onTargetChange = () => {
    const f = faces.find((x) => x.id === targetSel.value);
    if (f) {
      descInput.value = f.description || "";
      lenInput.value = f.length_mm ?? "";
    }
  };
  targetSel.addEventListener("change", onTargetChange);
  levelSel.addEventListener("change", refreshTargets);
  refreshTargets();

  const applyStepsBox = el.steps.length ? h("input", { type: "checkbox", checked: !el.uniform_height_mm || el.steps.length === 1, class: "elev-apply-body" }) : null;
  const uniHeightInput = el.steps.length === 1 ? h("input", { type: "number", value: el.steps[0].height_mm, style: "width:95px" }) : null;
  const stepDrafts = el.steps.map((st) => ({
    bbox: st.bbox,
    description: h("input", { value: st.description, style: "width:130px" }),
    length: h("input", { type: "number", value: st.length_mm, style: "width:80px" }),
    height: h("input", { type: "number", value: st.height_mm, style: "width:80px" }),
  }));
  const gableDrafts = el.gables.map((g) => ({
    bbox: g.bbox,
    checked: h("input", { type: "checkbox", checked: !g.needs_review }),
    description: h("input", { value: g.description, style: "width:130px" }),
    base: h("input", { type: "number", value: g.base_mm, style: "width:80px" }),
    rise: h("input", { type: "number", value: g.height_mm, style: "width:80px" }),
    eave: g.eave_height_mm,
    needsReview: g.needs_review,
  }));
  const gableOnlyBox = el.gables.length ? h("input", { type: "checkbox", class: "elev-gable-only" }) : null;
  const suggestedLvlHt = el.uniform_height_mm ?? el.datums[el.datums.length - 1]?.height_mm ?? "";
  const lvlHtCheck = h("input", { type: "checkbox", class: "elev-set-level" });
  const lvlHtInput = h("input", { type: "number", value: suggestedLvlHt, style: "width:95px" });
  const statusList = h("ul", { class: "issues" });
  const wallsLink = h("div", { style: "margin-top:6px" });

  const applySelected = async () => {
    statusList.replaceChildren();
    wallsLink.replaceChildren();
    const lv = levelSel.value;
    const isStepped = el.steps.length > 1;
    const useBody = applyStepsBox?.checked && !(gableOnlyBox?.checked);
    const body = {
      level: lv,
      target_face_id: targetSel.value || null,
      description: descInput.value.trim() || null,
      length_mm: Number(lenInput.value) || null,
      height_mm: useBody && !isStepped ? Number(uniHeightInput.value) || null : null,
      steps: useBody && isStepped
        ? stepDrafts.map((s) => ({
            description: s.description.value.trim() || "Step",
            length_mm: Number(s.length.value),
            height_mm: Number(s.height.value),
            count: 1,
          }))
        : [],
      gables: gableDrafts
        .filter((g) => g.checked.checked)
        .map((g) => ({
          description: g.description.value.trim() || "Gable",
          base_mm: Number(g.base.value),
          height_mm: Number(g.rise.value),
          count: 1,
        })),
      gable_only: Boolean(gableOnlyBox?.checked),
      set_level_external_height_mm: lvlHtCheck.checked ? (Number(lvlHtInput.value) || null) : null,
      evidence_boxes: [
        ...(useBody ? el.steps.map((s) => s.bbox) : []),
        ...gableDrafts.filter((g) => g.checked.checked).map((g) => g.bbox),
      ],
    };
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/elevation/apply`), body);
      state.model = r.model;
      state.problems = r.problems;
      state.evidence = null;
      modelChanged();
      renderProblems();
      await evidence();
      state.meta = (await api("GET", projectUrl())).meta;
      statusList.replaceChildren(...r.notes.map((n) => h("li", {}, n)));
      wallsLink.replaceChildren(h("button", { class: "small", onclick: () => go("walls") }, "Review in Walls tab"));
    } catch (e) {
      toastError(e.message);
    }
  };

  return panel(
    "Elevation proposals (review before applying)",
    h("p", { class: "hint" }, "Nothing is changed in the model automatically. Check proposed heights, steps and gable triangles against the elevation drawing, then click Apply selected proposals."),
    el.datums.length
      ? [
          h("h3", {}, `Datum labels (${el.datums.length})`),
          table(["Label", "Height (mm)", "Scaled (mm)", ""], el.datums.map((d) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([d.bbox]) },
            h("td", {}, d.label),
            h("td", { class: "num" }, d.height_mm),
            h("td", { class: "num" }, d.scaled_height_mm ?? "—"),
            h("td", {}, d.needs_review ? badge("NEEDS_REVIEW") : null, d.notes.length ? h("span", { class: "notes" }, ` ${d.notes.join(" ")}`) : null),
          )), { num: ["Height (mm)", "Scaled (mm)"] }),
        ]
      : null,
    h("h3", {}, "Target external face"),
    h("div", { class: "row" }, field("Level", levelSel), field("Target", targetSel)),
    h("div", { class: "row", style: "margin-top:6px" }, field("Description", descInput), field("Length (mm)", lenInput)),
    el.steps.length === 1
      ? h("div", { class: "row", style: "margin-top:8px" }, h("label", { class: "row", style: "gap:6px" }, applyStepsBox, "Apply uniform height (mm):"), uniHeightInput)
      : el.steps.length > 1
        ? [
            h("div", { class: "row", style: "margin-top:8px" }, h("label", { class: "row", style: "gap:6px" }, applyStepsBox, `Apply stepped wall bays (${el.steps.length}):`)),
            table(["Bay", "Length (mm)", "Height (mm)"], stepDrafts.map((s) => h(
              "tr",
              { class: "clickable", onclick: () => view.highlight([s.bbox]) },
              h("td", {}, s.description),
              h("td", { class: "num" }, s.length),
              h("td", { class: "num" }, s.height),
            ))),
          ]
        : h("p", { class: "muted" }, "No stepped or uniform wall outline detected."),
    gableDrafts.length
      ? [
          h("h3", {}, `Proposed gable peaks (${gableDrafts.length})`),
          table(["", "Description", "Base (mm)", "Rise (mm)", ""], gableDrafts.map((g) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([g.bbox]) },
            h("td", {}, g.checked),
            h("td", {}, g.description),
            h("td", { class: "num" }, g.base),
            h("td", { class: "num" }, g.rise),
            h("td", {}, g.needsReview ? badge("NEEDS_REVIEW") : null),
          ))),
          h("label", { class: "row", style: "gap:6px;margin-top:4px" }, gableOnlyBox, "Gable only (no rectangular wall body below)"),
        ]
      : null,
    h("div", { class: "row", style: "margin-top:8px" }, h("label", { class: "row", style: "gap:6px" }, lvlHtCheck, "Also set level external height (mm):"), lvlHtInput),
    h("div", { class: "row", style: "margin-top:10px" }, h("button", { class: "primary", onclick: applySelected }, "Apply selected proposals")),
    statusList,
    wallsLink,
  );
}

function revisionPanel(entry) {
  const file = h("input", { type: "file", accept: "application/pdf,.pdf,.dxf,.dwg,image/png,image/jpeg,image/tiff,.png,.jpg,.jpeg,.tif,.tiff" });
  const note = h("input", { placeholder: "e.g. Rev 2, shifted corridor wall", style: "width:220px" });
  const status = h("span", { class: "muted" });
  const upload = async () => {
    if (!file.files.length) return toast("Choose a revised PDF, DXF, DWG or image first.");
    const form = new FormData();
    form.append("file", file.files[0]);
    if (note.value.trim()) form.append("note", note.value.trim());
    status.textContent = "Reading the revised drawing…";
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/revision`), form, true);
      state.revisionNotice = { did: entry.id, carried: r.carried };
      await loadProject(state.pid);
      state.evidence = null;
      await evidence();
      render();
    } catch (e) {
      status.textContent = "";
      toastError(e.message);
    }
  };
  const notice = state.revisionNotice?.did === entry.id ? state.revisionNotice.carried : null;
  const past = [...(entry.revisions || [])].reverse();
  const rev = entry.revision || 1;
  return panel(
    `Revision (${rev})`,
    h("p", { class: "hint" }, "Upload a revised PDF or DXF of this drawing. The current file is kept in revision history; layer roles, scale, region, boundaries, edits and level are carried over, and any edit that no longer matches is pointed out."),
    entry.rev_note ? h("p", { class: "notes" }, `Current note: ${entry.rev_note}`) : null,
    notice
      ? h(
          "div",
          { class: "revision-summary", style: "margin-bottom:8px" },
          h("p", { class: "notes" }, `Carried over: ${notice.kind}, scale (${notice.scale}), ${notice.profile_layers} layer override(s), ${notice.boundaries} boundary line(s), ${notice.edits_applied} of ${notice.edits_total} edit(s)${notice.level ? `, level ${notice.level}` : ""}.`),
          notice.region_dropped ? h("p", { class: "warn-text" }, "Plan region was cleared because it fell outside the revised sheet size.") : null,
          notice.ai_rows_dropped ? h("p", { class: "warn-text" }, `${notice.ai_rows_dropped} schedule row(s) transcribed by AI were not carried to this revision: its schedule may differ. Prepare again (Prepare tab) to read them.`) : null,
          notice.lost_edits.length
            ? h(
                "div",
                {},
                h("p", { class: "err" }, `${notice.lost_edits.length} edit(s) no longer apply on this revision:`),
                h("ul", { class: "issues" }, notice.lost_edits.map((e) => h("li", {}, `${e.id}: ${e.text} (${e.found} of ${e.of}${e.note ? ` — ${e.note}` : ""})`))),
              )
            : null,
        )
      : null,
    h("div", { class: "row" }, field("Revised PDF, DXF, DWG or image", file), field("Revision note", note), h("button", { onclick: upload }, "Upload revision"), status),
    past.length
      ? h(
          "details",
          { style: "margin-top:8px" },
          h("summary", {}, `Earlier revisions (${past.length})`),
          h(
            "div",
            { class: "table-wrap", style: "margin-top:6px" },
            table(
              ["Rev", "File", "Archived", "Note", ""],
              past.map((r) => h(
                "tr",
                {},
                h("td", {}, `Rev ${r.revision}`),
                h("td", {}, r.filename),
                h("td", { class: "nowrap" }, new Date(r.archived_at).toLocaleString()),
                h("td", { class: "notes" }, r.note || ""),
                h("td", {}, h("a", { class: "button small", href: projectUrl(`/drawings/${entry.id}/revisions/${r.revision}/file`), target: "_blank" }, "Download")),
              )),
            ),
          ),
        )
      : null,
  );
}

function editsPanel(entry, ex, view) {
  const edits = entry.edits || [];
  const results = new Map((ex.edit_results || []).map((r) => [r.id, r]));
  const lost = (ex.edit_results || []).filter((r) => r.found < r.of);
  const g = ex.geometry;
  const st = ex.structure;
  const shapes = [
    ...(g ? [...g.spaces, ...g.walls, ...g.openings] : []),
    ...(st ? [...st.footings, ...st.columns, ...st.beams, ...st.slabs] : []),
  ];
  const boxOf = (id) => shapes.find((x) => x.id === id)?.bbox;
  const remove = async (id) => {
    try {
      await api("DELETE", projectUrl(`/drawings/${entry.id}/edits/${encodeURIComponent(id)}`));
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  return panel(
    `Edits on the drawing (${edits.length})`,
    h("p", { class: "hint" }, "Changes made on the drawing: rooms named, spaces marked as not rooms or open to the sky, openings tagged, removed or added, walls removed or drawn, rooms drawn. They are kept with the drawing and applied every time it is read (also with other layer roles or another scale), until removed. Apply the drawing to the model again to use them."),
    lost.length ? h("p", { class: "err" }, `${lost.length} edit(s) found nothing at some places on this reading (${lost.map((r) => r.id).join(", ")}). Remove edits that no longer belong to the drawing.`) : null,
    edits.length
      ? table(["Edit", "What", "Found", ""], edits.map((e) => {
          const r = results.get(e.id);
          const boxes = (r?.targets || []).map(boxOf).filter(Boolean);
          return h(
            "tr",
            { class: boxes.length ? "clickable" : null, onclick: () => boxes.length && view.highlight(boxes) },
            h("td", {}, e.id),
            h("td", {}, r?.text || e.action.replace("_", " ")),
            h("td", { class: !r || r.found < r.of ? "err" : null }, r ? `${r.found} of ${r.of}${r.note ? ` (${r.note})` : ""}` : "not applied"),
            h("td", {}, h("button", { class: "small", onclick: (ev) => { ev.stopPropagation(); remove(e.id); } }, "Remove")),
          );
        }))
      : h("p", { class: "muted" }, "No edits."),
  );
}

function structuralGeometryPanels(st, pick) {
  const rowList = (title, items, fmtSize, elKind) =>
    panel(
      `${title} (${items.length})`,
      items.length
        ? table(["Mark", "Size (mm)", "Notes"], items.map((m) => h(
            "tr",
            { class: "clickable", onclick: () => pick(shapeHit(elKind, m)) },
            h("td", {}, m.tag ?? h("span", { class: "err" }, "none")),
            h("td", { class: "nowrap" }, fmtSize(m)),
            h("td", { class: "notes" }, (m.notes || []).join(" ")),
          )))
        : h("p", { class: "muted" }, "None read."),
    );
  return [
    rowList("Footings found", st.footings || [], (f) => `${f.length_mm} × ${f.breadth_mm}`, "footing"),
    rowList("Columns found", st.columns || [], (c) => (c.diameter_mm ? `${c.diameter_mm} dia` : `${c.width_mm} × ${c.depth_mm}`), "column"),
    rowList("Beams found", st.beams || [], (b) => `L ${b.length_mm}${b.width_mm ? ` · ${b.width_mm}` : ""}${b.depth_mm ? ` × ${b.depth_mm}` : ""}`, "beam"),
    rowList("Slabs found", st.slabs || [], (sl) => `${sl.length_mm} × ${sl.breadth_mm}${sl.thickness_mm ? ` · ${sl.thickness_mm}` : ""}`, "slab"),
  ];
}

function structuralSchedulePanels(schedules, view, drawingId) {
  if (!schedules.length) return panel("Structural schedules (0)", h("p", { class: "muted" }, "No structural schedule found."));
  // The reinforcement read from a row: each callout as written, and the bar groups drafted from
  // it (their evidence is the callout's box).
  const barsCell = (r) => h("td", { class: "notes" }, (r.reinforcement || []).map((c) => {
    const drafted = entriesAt(drawingId, [c.bbox]).filter((id) => (state.model.bar_groups || []).some((b) => b.id === id));
    return h("div", { class: "nowrap" }, h("span", { title: c.text }, c.spec), drafted.map((id) => [" ", h("a", { title: "Open the bar group in the Reinforcement tab", onclick: (e) => { e.stopPropagation(); showRow(id); } }, id)]));
  }));
  return schedules.map((sc) => {
    const body = sc.kind === "footing"
      ? table(["Mark", "L × B", "d (D)", "Notes", "Bars"], sc.footings.map((r) => h(
          "tr",
          { class: "clickable", onclick: () => view.highlight([r.bbox]) },
          h("td", {}, r.tag),
          h("td", { class: "nowrap" }, `${r.length_mm ?? "?"} × ${r.breadth_mm ?? "?"}`),
          h("td", {}, r.total_depth_mm ? `${r.depth_mm ?? "?"} (${r.total_depth_mm})` : fmt(r.depth_mm)),
          h("td", { class: "notes" }, r.notes.join(" ")),
          barsCell(r),
        )))
      : sc.kind === "column"
        ? table(["Mark", "Size", "Levels", "Notes", "Bars"], sc.columns.map((r) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([r.bbox]) },
            h("td", {}, r.tag),
            h("td", { class: "nowrap" }, r.diameter_mm ? `${r.diameter_mm} dia` : `${r.width_mm ?? "?"} × ${r.depth_mm ?? "?"}`),
            h("td", {}, fmt(r.levels)),
            h("td", { class: "notes" }, r.notes.join(" ")),
            barsCell(r),
          )))
        : sc.kind === "beam"
          ? table(["Mark", "b × D", "Slab", "Ground", "Bars"], sc.beams.map((r) => h(
              "tr",
              { class: "clickable", onclick: () => view.highlight([r.bbox]) },
              h("td", {}, r.tag),
              h("td", { class: "nowrap" }, `${r.width_mm ?? "?"} × ${r.depth_mm ?? "?"}`),
              h("td", { class: "num" }, fmt(r.slab_thickness_mm)),
              h("td", {}, r.on_ground ? "yes" : ""),
              barsCell(r),
            )))
          : table(["Mark", "Thickness", "Notes", "Bars"], sc.slabs.map((r) => h(
              "tr",
              { class: "clickable", onclick: () => view.highlight([r.bbox]) },
              h("td", {}, r.tag),
              h("td", { class: "num" }, fmt(r.thickness_mm)),
              h("td", { class: "notes" }, r.notes.join(" ")),
              barsCell(r),
            )));
    const count = sc.footings.length + sc.columns.length + sc.beams.length + sc.slabs.length;
    return panel(`${sc.heading} (${count})`, body);
  });
}

function geometryPanels(g, view, spaceName, pick) {
  const spaces = [...g.spaces].sort((a, b) => natural(a.name ?? "~", b.name ?? "~"));
  const external = g.external || [];
  return [
    panel(
      `Rooms found (${g.spaces.length})`,
      table(["Name", "L × B (mm)", "Area m²", ""], spaces.map((sp) => h(
        "tr",
        { class: "clickable", onclick: () => pick(shapeHit("space", sp)) },
        h("td", {}, sp.name ?? h("span", { class: "err" }, "no label"), sp.kind && sp.kind !== "room" ? h("span", { class: "prov" }, ` ${SPACE_KINDS[sp.kind]}`) : null),
        h("td", { class: "nowrap" }, `${sp.length_mm} × ${sp.breadth_mm}`),
        h("td", { class: "num" }, sp.area_m2.toFixed(3)),
        h("td", { class: "notes" }, sp.notes.join(" ")),
      )), { num: ["Area m²"] }),
    ),
    panel(
      `External faces found (${external.length})`,
      h("p", { class: "hint" }, "The outside faces of the walls, from the outline of the plan: round the building, and round each courtyard, cut-out and space marked open to the sky (a duct, a light well). Measured along the walls; stretches along edge or boundary lines (no wall) are left out. Shown as the purple outline (layer “exterior”)."),
      external.length
        ? table(["Outline", "Along walls (mm)", "Openings", ""], external.map((x) => h(
            "tr",
            { class: "clickable", onclick: () => pick(shapeHit("face", x)) },
            h("td", {}, x.kind === "outside" ? "Round the building" : `Round ${x.around}`),
            h("td", { class: "num" }, x.length_mm),
            h("td", { class: "num" }, x.openings.length),
            h("td", { class: "notes" }, x.notes.join(" ")),
          )), { num: ["Along walls (mm)", "Openings"] })
        : h("p", { class: "muted" }, "No outline found."),
    ),
    panel(
      `Walls found (${g.walls.length})`,
      h("div", { class: "table-wrap", style: "max-height:260px" }, table(["Wall", "Length", "Thk", "Openings"], g.walls.map((w) => h(
        "tr",
        { class: "clickable", onclick: () => pick(shapeHit("wall", w)) },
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
        { class: "clickable", onclick: () => pick(shapeHit("opening", o)) },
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
      toastError(e.message);
    }
  };
  const typed = h("input", { placeholder: "100", inputmode: "decimal", style: "width:80px" });
  const known = h("input", { placeholder: "mm", inputmode: "decimal", style: "width:90px" });
  const fromTyped = () => {
    const ratio = Number(typed.value.replace(/^\s*1\s*:\s*/, ""));
    if (!(ratio > 0)) return toast("Enter the scale, e.g. 100 for 1:100.");
    set({ source: "ratio", ratio });
  };
  const fromLine = () => {
    const d = view.measured();
    if (!d) return toast("Tick “measure” under the drawing and click the two ends of a dimension line first.");
    const mm = Number(known.value);
    if (!(mm > 0)) return toast("Enter the real length of the measured line, in mm.");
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
      toastError(e.message);
    }
  };
  const draw = () => {
    const drawn = view.cropped();
    setChildren(
      status,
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
      toastError(e.message);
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
    setChildren(
      list,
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
      toastError(e.message);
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
      toastError(e.message);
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
      if (!r.suggestions.length) toast("No suggestions came back.");
    } catch (err) {
      toastError(err.message);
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
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: reread }, "Read again with these roles"), h("button", { onclick: suggest, disabled: Boolean(aiBlocked()), title: aiBlocked()?.textContent ?? null }, "Suggest roles (AI)")),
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

function viewer(ex, opts = {}) {
  const drawingId = opts.drawingId || state.drawingId;
  const lines = opts.lines ?? null;
  const onPick = opts.onPick || null;
  const onDrawn = opts.onDrawn || (() => {});
  const onOcr = opts.onOcr || null;
  const W = ex.width_pt;
  const H = ex.height_pt;
  const g = ex.geometry;
  const st = ex.structure;
  const isStruct = ex.kind === "structural";
  const rect = (b, cls, pad = 1.5, tip = null) => s("rect", { x: b[0] - pad, y: b[1] - pad, width: b[2] - b[0] + 2 * pad, height: b[3] - b[1] + 2 * pad, class: cls }, tip ? s("title", {}, tip) : null);
  const points = (ps) => ps.map((p) => p.join(",")).join(" ");
  const layers = {};
  if (g) {
    const kindClass = { not_room: " notroom", open: " opensky" };
    layers.spaces = s("g", {}, g.spaces.map((sp) => s("polygon", { points: points(sp.polygon), class: `ov-space${sp.name ? "" : " unnamed"}${kindClass[sp.kind] || ""}` }, s("title", {}, `${sp.name ?? "no label"} · ${sp.length_mm} × ${sp.breadth_mm} · ${sp.area_m2.toFixed(3)} m²${sp.kind && sp.kind !== "room" ? ` · ${SPACE_KINDS[sp.kind]}` : ""}`))));
    // A plan read turned (geometry.turn_deg): walls and openings are drawn by their outline.
    const shape = (x, cls, pad, tip) => (x.outline ? s("polygon", { points: points(x.outline), class: cls }, s("title", {}, tip)) : rect(x.bbox, cls, pad, tip));
    layers.walls = s("g", {}, g.walls.map((w) => shape(w, "ov-wall", 0, `${w.description} · ${w.length_mm} × ${w.thickness_mm}`)));
    layers.openings = s("g", {}, g.openings.map((o) => shape(o, o.tag ? "ov-opening" : "ov-opening untagged", 0.5, `${o.tag ?? "no tag"} · ${o.width_mm}`)));
    if (g.external?.length) layers.exterior = s("g", {}, g.external.map((x) => s("polyline", { points: points(x.ring), class: "ov-exterior" }, s("title", {}, `${x.kind === "outside" ? "outside faces" : `faces round ${x.around}`} · ${x.length_mm} mm along walls · ${x.openings.length} opening(s)`))));
    if (g.unexplained_gaps.length) layers.gaps = s("g", {}, g.unexplained_gaps.map((b) => rect(b, "ov-gap", 2, "gap in one wall face")));
    if (g.open_areas?.length) layers.open = s("g", {}, g.open_areas.map((b) => rect(b, "ov-open", 0, "open area: closed only by edge or boundary lines, not a room")));
  }
  if (st) {
    if (st.slabs?.length) {
      layers.slabs = s("g", {}, [
        ...st.slabs.map((sl) => rect(sl.bbox, sl.tag ? "ov-slab" : "ov-slab untagged", 0, `Slab ${sl.id} · ${sl.tag ?? "no mark"} · ${sl.length_mm} × ${sl.breadth_mm}`)),
        ...st.slabs.flatMap((sl) => (sl.openings || []).map((o) => rect(o.bbox, "ov-slab-opening", 0, `${o.description} · ${o.length_mm} × ${o.breadth_mm}`))),
      ]);
    }
    if (st.footings?.length) layers.footings = s("g", {}, st.footings.map((f) => rect(f.bbox, f.tag ? "ov-footing" : "ov-footing untagged", 0, `Footing ${f.id} · ${f.tag ?? "no mark"} · ${f.length_mm} × ${f.breadth_mm}`)));
    if (st.beams?.length) {
      layers.beams = s("g", {}, st.beams.map((b) => (b.centreline
        ? s("line", { x1: b.bbox[0], y1: b.bbox[1], x2: b.bbox[2], y2: b.bbox[3], class: b.tag ? "ov-beam-line" : "ov-beam-line untagged" }, s("title", {}, `Beam ${b.id} · ${b.tag ?? "no mark"} · L ${b.length_mm}`))
        : rect(b.bbox, b.tag ? "ov-beam" : "ov-beam untagged", 0, `Beam ${b.id} · ${b.tag ?? "no mark"} · ${b.length_mm} × ${b.width_mm}`))));
    }
    if (st.columns?.length) layers.columns = s("g", {}, st.columns.map((c) => rect(c.bbox, `ov-column${c.tag ? "" : " untagged"}${c.on_wall_layer ? " wall-col" : ""}`, 0, `Column ${c.id} · ${c.tag ?? "no mark"} · ${c.diameter_mm ? `${c.diameter_mm} dia` : `${c.width_mm} × ${c.depth_mm}`}`)));
  }
  if (ex.elevation) {
    const el = ex.elevation;
    if (el.steps?.length) layers["elevation bays"] = s("g", {}, el.steps.map((st) => rect(st.bbox, "ov-elev-bay", 0, `${st.description}: ${st.length_mm} × ${st.height_mm} mm`)));
    if (el.gables?.length) layers["elevation gables"] = s("g", {}, el.gables.map((gb) => s("polygon", { points: points(gb.polygon), class: "ov-elev-gable" }, s("title", {}, `${gb.description}: base ${gb.base_mm} × rise ${gb.height_mm} mm`))));
    if (el.datums?.length) layers.datums = s("g", {}, el.datums.map((d) => rect(d.bbox, "ov-elev-datum", 2, `${d.label}: ${d.height_mm} mm`)));
  }
  const drawnLines = s("g");
  if (lines) layers.boundaries = drawnLines;
  const showLines = () => drawnLines.replaceChildren(...lines.map((l, i) => s("line", { x1: l[0], y1: l[1], x2: l[2], y2: l[3], class: "ov-boundary" }, s("title", {}, `boundary line ${i + 1}`))));
  if (lines) showLines();
  if (ex.region) layers.region = s("g", {}, rect(ex.region, "ov-region", 0, "the plan region read"));
  if (ex.stroke_text?.length) layers["text as lines"] = s("g", {}, ex.stroke_text.map((t) => rect(t.bbox, t.text ? "ov-stroke" : "ov-stroke unread", 1, t.text ? `text drawn as lines, read by local OCR: ${t.text}` : "text drawn as lines, not read")));
  const allScheds = [...ex.schedules, ...(ex.structural_schedules || [])];
  if (allScheds.length) layers.schedule = s("g", {}, allScheds.map((sc) => rect(sc.bbox, "ov-schedule", 4)));
  if (ex.tags.length) layers.tags = s("g", {}, ex.tags.map((t) => rect(t.bbox, t.in_schedule ? "ov-tag" : "ov-tag unknown")));
  if (ex.rooms.length) layers.labels = s("g", {}, ex.rooms.map((r) => rect(r.bbox, r.name ? "ov-room" : "ov-room unnamed")));
  const chosen = s("g");
  const drawn = s("g");
  const hi = s("g");
  const measure = s("g");
  const svg = s(
    "svg",
    { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "xMidYMid meet" },
    drawingId ? s("image", { href: `${projectUrl(`/drawings/${encodeURIComponent(drawingId)}/page.png`)}`, x: 0, y: 0, width: W, height: H }) : null,
    Object.values(layers),
    chosen,
    drawn,
    hi,
    measure,
  );
  // A cropped drawing opens on its region; while editing, the view stays where it was.
  const home = () => {
    if (!ex.region) return { x: 0, y: 0, w: W, h: H };
    const [x0, y0, x1, y1] = ex.region;
    const pad = Math.max(10, (x1 - x0) * 0.05, (y1 - y0) * 0.05);
    return { x: x0 - pad, y: y0 - pad, w: x1 - x0 + 2 * pad, h: y1 - y0 + 2 * pad };
  };
  let vb = (drawingId && state.viewBoxes[drawingId]) || home();
  const setVb = () => {
    svg.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
    if (drawingId) state.viewBoxes[drawingId] = vb;
  };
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

  // What is under a click: an opening, else a wall, else the smallest space, else an outline.
  const inBox = (b, p, pad) => p.x >= b[0] - pad && p.x <= b[2] + pad && p.y >= b[1] - pad && p.y <= b[3] + pad;
  const inPolygon = (poly, p) => {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi, yi] = poly[i];
      const [xj, yj] = poly[j];
      if (yi > p.y !== yj > p.y && p.x < ((xj - xi) * (p.y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  };
  const nearRing = (ring, p, pad) => ring.some(([x0, y0], i) => {
    const [x1, y1] = ring[(i + 1) % ring.length];
    return p.x >= Math.min(x0, x1) - pad && p.x <= Math.max(x0, x1) + pad && p.y >= Math.min(y0, y1) - pad && p.y <= Math.max(y0, y1) + pad;
  });
  const hitAt = (p) => {
    const pad = Math.max(1, vb.w / 400);
    const at = [p.x, p.y].map((v) => Math.round(v * 100) / 100);
    const dist = (b) => Math.hypot((b[0] + b[2]) / 2 - p.x, (b[1] + b[3]) / 2 - p.y);
    if (st) {
      const col = (st.columns || []).filter((c) => inBox(c.bbox, p, pad)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
      if (col) return shapeHit("column", col);
      const beam = (st.beams || []).filter((b) => inBox(b.bbox, p, Math.max(pad, 2.5))).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
      if (beam) return shapeHit("beam", beam);
      const foot = (st.footings || []).filter((f) => inBox(f.bbox, p, pad)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
      if (foot) return shapeHit("footing", foot);
      const slab = (st.slabs || []).filter((sl) => inBox(sl.bbox, p, 0)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
      if (slab) return shapeHit("slab", slab);
      return null;
    }
    if (ex.elevation) {
      const el = ex.elevation;
      const gb = (el.gables || []).filter((x) => inPolygon(x.polygon, p))[0];
      if (gb) return shapeHit("elev_gable", gb);
      const bay = (el.steps || []).filter((x) => inBox(x.bbox, p, pad))[0];
      if (bay) return shapeHit("elev_bay", bay);
      return null;
    }
    if (!g) return null;
    const op = g.openings.filter((o) => inBox(o.bbox, p, pad)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
    if (op) return shapeHit("opening", op);
    const wall = g.walls.filter((w) => inBox(w.bbox, p, 0)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
    if (wall) return shapeHit("wall", wall);
    const space = g.spaces.filter((sp) => inPolygon(sp.polygon, p)).sort((a, b) => a.area_m2 - b.area_m2)[0];
    if (space) return shapeHit("space", space, at);
    const outline = (g.external || []).find((x) => nearRing(x.ring, p, pad));
    return outline ? shapeHit("face", outline) : null;
  };

  let drag = null;
  let tool = null; // measure, boundary, crop and the draw tools: two clicks each
  let start = null;
  let measured = null;
  let cropped = null; // a region drawn with the crop tool, not yet read
  let onCrop = () => {};
  const readout = h("div", { class: "readout" }, onPick && (g || st) ? "Scroll to zoom, drag to pan, click a shape to select it (shift-click for more)." : "Scroll to zoom, drag to pan; hover a shape for its size.");
  const mm = (d) => (ex.scale.mm_per_pt ? `≈ ${Math.round(d * ex.scale.mm_per_pt)} mm` : "scale not set");
  const round = (v) => Math.round(v * 100) / 100;
  const drawTools = isStruct
    ? { "draw footing": "footing", "draw column": "column", "draw beam": "beam" }
    : { "draw wall": "wall", "draw opening": "opening", "draw room": "room" };
  svg.addEventListener("pointerdown", (e) => {
    if (tool === "crop" || tool === "ocr" || tool === "draw room" || tool === "draw footing" || tool === "draw column") {
      const p = toSvg(e);
      const cls = tool === "crop" || tool === "ocr" ? "ov-crop" : "ov-drawn";
      if (!start) {
        start = p;
        measure.replaceChildren(s("circle", { cx: p.x, cy: p.y, r: 2, class: cls }));
        readout.textContent = tool === "crop" ? "Now click the opposite corner of the plan." : tool === "ocr" ? "Now click the opposite corner of the text region." : "Now click the opposite corner.";
      } else {
        const box = [Math.min(start.x, p.x), Math.min(start.y, p.y), Math.max(start.x, p.x), Math.max(start.y, p.y)].map(round);
        measure.replaceChildren();
        start = null;
        if (tool === "crop") {
          cropped = box;
          measure.replaceChildren(rect(box, "ov-crop", 0));
          readout.textContent = "Region drawn. Read it under Plan region.";
          onCrop();
        } else if (tool === "ocr") {
          measure.replaceChildren(rect(box, "ov-crop", 0));
          readout.textContent = "Reading crop locally with OCR…";
          if (onOcr) onOcr(box);
        } else {
          drawn.replaceChildren(rect(box, "ov-drawn", 0));
          readout.textContent = `${drawTools[tool]} drawn (${mm(box[2] - box[0])} × ${mm(box[3] - box[1])}). Add it in the panel.`;
          onDrawn(drawTools[tool], box);
        }
      }
      return;
    }
    if (tool === "boundary" || tool === "draw wall" || tool === "draw opening" || tool === "draw beam") {
      const p = toSvg(e);
      const cls = tool === "boundary" ? "ov-boundary" : "ov-drawn";
      if (!start) {
        start = p;
        measure.replaceChildren(s("circle", { cx: p.x, cy: p.y, r: 2, class: cls }));
        readout.textContent = tool === "boundary" ? "Now click the other end of the open side." : "Now click the other end.";
      } else {
        const across = Math.abs(p.x - start.x) >= Math.abs(p.y - start.y);
        const line = (across ? [start.x, start.y, p.x, start.y] : [start.x, start.y, start.x, p.y]).map(round);
        measure.replaceChildren();
        start = null;
        const length = Math.abs(line[2] - line[0]) + Math.abs(line[3] - line[1]);
        if (tool === "boundary") {
          lines.push(line);
          showLines();
          onLines();
          readout.textContent = `Boundary line ${lines.length} drawn (${mm(length)}). Read again under Boundary lines to use it.`;
        } else {
          drawn.replaceChildren(s("line", { x1: line[0], y1: line[1], x2: line[2], y2: line[3], class: "ov-drawn" }));
          readout.textContent = `${drawTools[tool]} drawn (${mm(length)}). Add it in the panel.`;
          onDrawn(drawTools[tool], line);
        }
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
    drag = { x: e.clientX, y: e.clientY, vb: { ...vb }, moved: false };
    svg.setPointerCapture(e.pointerId);
  });
  svg.addEventListener("pointermove", (e) => {
    if (!drag) return;
    if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 4) drag.moved = true;
    // With "meet", one screen pixel spans the larger of the two axis ratios.
    const ratio = Math.max(drag.vb.w / svg.clientWidth, drag.vb.h / svg.clientHeight);
    vb = { ...drag.vb, x: drag.vb.x - (e.clientX - drag.x) * ratio, y: drag.vb.y - (e.clientY - drag.y) * ratio };
    setVb();
  });
  svg.addEventListener("pointerup", (e) => {
    // A click that did not pan picks what is under it.
    if (drag && !drag.moved && onPick) onPick(hitAt(toSvg(e)), e.shiftKey || e.ctrlKey || e.metaKey);
    drag = null;
  });

  const toggles = Object.entries(layers).map(([name, layer]) =>
    h("label", {}, h("input", { type: "checkbox", checked: true, onchange: (e) => (layer.style.display = e.target.checked ? "" : "none") }), ` ${name}`),
  );
  const hints = {
    measure: "Click two points to measure.",
    boundary: "Click the two ends of an open side (a line clicked a little short of a wall is taken to it).",
    crop: "Click two opposite corners around one plan.",
    ocr: "Click two opposite corners around text, a room label, or a schedule crop to run local OCR.",
    "draw wall": "Click the two ends of the wall's centre line (an end a little short of a wall is taken to it).",
    "draw opening": "Click the two jambs of the opening, along its wall.",
    "draw room": "Click two opposite corners of the room.",
    "draw footing": "Click two opposite corners of the footing.",
    "draw column": "Click two opposite corners of the column.",
    "draw beam": "Click the two ends of the beam.",
  };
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
  // Draw tools: on what was read (walls and rooms, or structure), or on a calibrated scan, where
  // everything is traced by hand. A vector page that read nothing would keep the shapes drawn
  // but never apply them (its wall layers need roles first).
  const canDraw = onPick && (g || st || (ex.is_raster && ex.scale.mm_per_pt && ex.kind !== "elevation"));
  const el = h(
    "div",
    { class: "viewer" },
    svg,
    h("div", { class: "toolbar" }, toggles, toolToggle("measure"), lines && g ? toolToggle("boundary") : null, toolToggle("crop"), onOcr ? toolToggle("ocr") : null, canDraw ? Object.keys(drawTools).map(toolToggle) : null, reset, whole),
    readout,
  );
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
    clearDrawn() {
      drawn.replaceChildren();
    },
    // The shapes picked: outlined on the drawing.
    select(hits) {
      chosen.replaceChildren(...hits.map((x) => (
        x.kind === "space"
          ? s("polygon", { points: points(x.shape.polygon), class: "ov-selected" })
          : x.kind === "face"
            ? s("polyline", { points: points(x.shape.ring), class: "ov-selected line" })
            : x.kind === "beam" && x.shape.centreline
              ? s("line", { x1: x.bbox[0], y1: x.bbox[1], x2: x.bbox[2], y2: x.bbox[3], class: "ov-selected line" })
              : rect(x.bbox, "ov-selected", 1)
      )));
    },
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
  const roomLines = roomLinesPanel();
  const bulk = bulkFinishes();
  const grid = finishGrid();
  return [
    panel(
      "Rooms",
      h("p", { class: "hint" }, "One row per group of identical rooms (Count). Finishes link a room to BOQ items: a room with flooring = vitrified is measured by the flooring item whose finish is vitrified. A room with no finishes is not measured. ◎ shows where the room was read."),
      ROOM_CALCULATORS.map((c) => datalist(`fin-${c}`, finishKeys(c))),
      editTable(m.rooms, [
        evidenceButton((r) => r.id),
        { label: "Id", key: "id", required: true, width: 150 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 135 },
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
        noteCol,
        provCol,
      ], {
        newRow: () => ({ id: `R${m.rooms.length + 1}`, level: m.levels?.[0]?.id ?? null, name: null, length_mm: null, breadth_mm: null, count: 1, finishes: {} }),
        addLabel: "Add room",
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
      newRow: () => ({ id: `B${m.beams.length + 1}`, room: null, length_mm: null, depth_mm: null }),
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
      await flush();
      const cells = groups().map(([name, rooms]) => [name, rooms, proposal(name, rooms, calc)]).filter(([, rooms, p]) => p && rooms.every((r) => !r.finishes?.[calc]));
      const keys = cells.filter(([, , p]) => p.from === "memory").map(([, , p]) => p.key);
      let n = 0;
      if (keys.length) {
        const r = await api("POST", projectUrl("/memory/decide"), { keys, accept: true });
        n += r.done?.accepted?.length ?? 0;
        await reloadProject();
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
        await saveWithReason(`AI finish suggestions accepted: ${calc} for ${byAi.length} room name(s)`);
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
      await flush();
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

function aiFinishes(opts = {}) {
  const out = h("div");
  const ask = async (e) => {
    e.target.disabled = true;
    out.replaceChildren(h("p", { class: "muted" }, "Asking…"));
    try {
      await flush();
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

// ---------------------------------------------------------------------------------------------
// Consultant memory: conventions people remembered from checked projects of a design consultant
// (or a client), proposed on the next project by the server's own code. Nothing is sent to the
// AI, and nothing changes until a person accepts; everything shown comes from the server.

const MEMORY_KINDS = { layer_role: "Layer roles", opening_type: "Door and window types", room: "Room finishes and heights", level: "Level heights", boq_item: "BOQ items", notes: "General notes" };
const CANDIDATE_WORDS = { new: "not remembered", same: "remembered: the same", differs: "remembered otherwise", here: "remembered from here" };

/** The Prepare tab's memory panel: the project's consultant, what its memory proposes, and what
 * this project could teach. ``changed`` is told when the model or a drawing changed. */
async function memoryPanel(box, seq, changed) {
  let view;
  let against = null; // the consultant the candidates are compared with (else the project's)
  let teachOpen = false;
  const mayEdit = allowed("project.edit");
  const load = async () => {
    view = await api("GET", projectUrl(`/memory${against ? `?consultant=${encodeURIComponent(against)}` : ""}`));
  };
  try {
    await load();
  } catch (e) {
    if (seq === renderSeq) setChildren(box, panel("Consultant memory", h("p", { class: "err" }, e.message)));
    return;
  }
  const notice = h("div");
  const act = async (method, path, body) => {
    try {
      await flush();
      view = await api(method, projectUrl(path), body);
      return view;
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };
  const choose = async (mid) => {
    if (!(await act("PUT", "/memory/consultant", { consultant: mid }))) return;
    against = null;
    setChildren(notice);
    draw();
    changed();
  };
  const decide = async (recalls, accept) => {
    const r = await act("POST", "/memory/decide", { keys: recalls.map((x) => x.key), accept });
    if (!r) return;
    const d = r.done;
    if (accept) {
      if (d.model_changed || d.drawings.length) {
        await loadProject(state.pid);
        state.evidence = null;
        renderProblems();
      }
      const refused = Object.entries(d.refused);
      setChildren(
        notice,
        h(
          "p",
          { class: "notice" },
          `${d.accepted.length} accepted. `,
          d.model_changed ? "The model has them with a review note: their lines stay NEEDS REVIEW until you check each one on this project and clear its note. " : null,
          d.drawings.length ? "Layer roles are set on the drawing, and it was read again: apply it to its level again to bring what changed into the model. " : null,
        ),
        refused.length ? h("ul", { class: "issues" }, refused.map(([key, why]) => h("li", { class: "warn" }, `Not accepted: ${recalls.find((x) => x.key === key)?.text ?? key}: ${why}.`))) : null,
      );
    } else setChildren(notice);
    draw();
    changed();
  };
  const remember = async (keys, mid, name) => {
    const r = await act("POST", "/memory/remember", { keys, consultant: mid || null, name: mid ? null : name });
    if (!r) return;
    against = null;
    setChildren(notice, h("p", { class: "notice" }, `Remembered ${r.done.remembered} for ${r.done.name}${r.done.already ? ` (${r.done.already} remembered from here already)` : ""}.`));
    draw();
  };

  const consultantRow = () => {
    const c = view.consultant;
    const select = h("select", { "aria-label": "Consultant of this project" }, h("option", { value: "" }, "— none —"), view.consultants.map((x) => h("option", { value: x.id, selected: c?.id === x.id ? true : null }, `${x.name} (${x.conventions})`)));
    return h(
      "div",
      {},
      c
        ? h("p", {}, c.missing ? h("span", { class: "warn" }, "The consultant chosen is no longer in the memory (deleted): it proposes nothing. ") : h("span", {}, "Consultant: ", h("a", { href: `#/memory/${encodeURIComponent(c.id)}` }, h("strong", {}, c.name)), c.by ? h("span", { class: "notes" }, ` (chosen by ${c.by})`) : null, "."))
        : h("p", { class: "muted" }, "No consultant chosen for this project: memory proposes nothing until one is."),
      mayEdit && view.consultants.length ? h("div", { class: "row" }, field("Consultant of this project", select), h("button", { onclick: () => choose(select.value || null) }, "Use")) : null,
      !c && view.suggested.length
        ? h(
            "div",
            { class: "memory-suggested" },
            h("p", { class: "hint" }, "These consultants' drawings look like this project's. A person chooses; nothing is chosen for you."),
            h("ul", { class: "issues" }, view.suggested.map((x) => h("li", { "data-consultant": x.id }, h("strong", {}, x.name), `: ${x.why.join("; ")}. `, mayEdit ? h("button", { class: "small primary", onclick: () => choose(x.id) }, `Use ${x.name}`) : null))),
          )
        : null,
    );
  };

  const recallRow = (x) =>
    h(
      "tr",
      { "data-key": x.key },
      h("td", {}, h("strong", {}, x.text), h("ul", { class: "issues notes" }, x.reasons.map((r) => h("li", {}, r)))),
      h("td", { class: "notes" }, x.targets.join(", ")),
      h(
        "td",
        { class: "nowrap" },
        x.status === "rejected"
          ? h("span", { class: "muted" }, "rejected")
          : h("div", { class: "row" }, h("button", { class: "small primary", disabled: !mayEdit, onclick: () => decide([x], true) }, "Accept"), h("button", { class: "small", disabled: !mayEdit, onclick: () => decide([x], false) }, "Reject")),
      ),
    );

  const recallsPart = () => {
    if (!view.consultant || view.consultant.missing) return null;
    const open = view.recalls.filter((x) => x.status === "proposed");
    const rejected = view.recalls.filter((x) => x.status === "rejected");
    return h(
      "div",
      { class: "memory-recalls" },
      h("h3", {}, `Proposed from memory: ${open.length}`),
      open.length
        ? [
            Object.entries(MEMORY_KINDS).map(([kind, title]) => {
              const found = open.filter((x) => x.kind === kind);
              return found.length ? [h("h4", {}, title), h("div", { class: "table-wrap", style: "max-height:none" }, table(["Proposal", "Applies to", ""], found.map(recallRow)))] : null;
            }),
            open.length > 1 && mayEdit
              ? h(
                  "div",
                  { class: "row", style: "margin-top:8px" },
                  h(
                    "button",
                    {
                      onclick: async () => {
                        if ((await ask(`Accept ${open.length} proposal(s)? Each changed entry keeps a review note: its lines stay NEEDS REVIEW until you check it on this project.`, { yes: "Accept them" }))) decide(open, true);
                      },
                    },
                    `Accept all ${open.length}`,
                  ),
                )
              : null,
          ]
        : h("p", { class: "muted" }, "Nothing to propose: where memory has a value, this project has its own."),
      rejected.length ? h("details", {}, h("summary", {}, `Rejected (${rejected.length})`), h("div", { class: "table-wrap" }, table(["Proposal", "Applies to", ""], rejected.map(recallRow)))) : null,
    );
  };

  const teachPart = () => {
    const ticks = new Map();
    const chosen = view.against || view.consultant?.id || "";
    const target = h("select", { "aria-label": "Remember for" }, h("option", { value: "" }, "a new consultant…"), view.consultants.map((x) => h("option", { value: x.id, selected: chosen === x.id ? true : null }, x.name)));
    const name = h("input", { placeholder: "the new consultant's name", "aria-label": "New consultant's name" });
    name.hidden = Boolean(target.value);
    target.addEventListener("change", async () => {
      against = target.value || null;
      try {
        await load();
        teachOpen = true;
        draw();
      } catch (e) {
        toastError(e.message);
      }
    });
    const rows = view.candidates.map((c) => {
      const tick = h("input", { type: "checkbox", "aria-label": c.text, checked: c.status === "new" || c.status === "same" ? true : null, disabled: c.status === "here" || !mayEdit ? true : null });
      ticks.set(c.key, tick);
      return h(
        "tr",
        { "data-key": c.key },
        h("td", {}, tick),
        h("td", {}, c.text, h("div", { class: "notes" }, c.why)),
        h("td", { class: c.status === "differs" ? "warn" : "notes" }, CANDIDATE_WORDS[c.status], c.status === "differs" ? `: ${c.remembered}` : c.projects ? ` (${c.projects} project(s))` : ""),
      );
    });
    const send = () => {
      const keys = view.candidates.filter((c) => ticks.get(c.key).checked && !ticks.get(c.key).disabled).map((c) => c.key);
      if (!keys.length) return toast("Tick what to remember first.");
      if (!target.value && !name.value.trim()) return toast("Give the new consultant's name, or choose one.");
      remember(keys, target.value, name.value.trim());
    };
    return h(
      "details",
      { class: "memory-teach", open: teachOpen ? true : null, ontoggle: (e) => (teachOpen = e.target.open) },
      h("summary", {}, `Remember from this project (${view.candidates.length})`),
      h("p", { class: "hint" }, "What stands checked in this project: entries with no review note open (typed by hand, read from the drawing, or accepted and their note cleared), layer roles a person set, and values of the general notes a person accepted. Tick what this consultant always does: nothing is remembered until you press the button. Remembered again from a project, its new value takes the place of its old one."),
      view.candidates.length
        ? [
            h("div", { class: "table-wrap" }, table(["", "What", "In memory"], rows, { class: "memory-candidates" })),
            mayEdit ? h("div", { class: "row", style: "margin-top:8px" }, field("Remember for", target), name, h("button", { class: "primary", onclick: send }, "Remember ticked")) : null,
          ]
        : h("p", { class: "muted" }, "Nothing checked yet to remember."),
    );
  };

  const draw = () => {
    if (seq !== renderSeq) return;
    setChildren(
      box,
      panel(
        "Consultant memory",
        h("p", { class: "hint" }, "What people accepted on earlier projects of this project's design consultant (or client), proposed here by BuildMetric's own code: nothing is sent, and it works with the AI off. A proposal changes nothing until you accept it; then the entry keeps a review note, and its lines stay NEEDS REVIEW until you check it on this project. What memory proposes is not asked of the AI."),
        consultantRow(),
        notice,
        recallsPart(),
        teachPart(),
      ),
    );
  };
  draw();
}

async function viewMemory() {
  if (!state.memoryId) {
    const list = await api("GET", "/api/memory");
    return panel(
      "Consultant memory",
      h("p", { class: "hint" }, "Each design consultant's (or client's) conventions, remembered by a person from checked projects. Choose a consultant on a project's Prepare tab to have its memory proposed there."),
      list.length
        ? table(["Consultant", "Conventions", "Projects"], list.map((c) => h("tr", {}, h("td", {}, h("a", { href: `#/memory/${encodeURIComponent(c.id)}` }, c.name)), h("td", { class: "num" }, c.broken ? "cannot be read" : c.conventions), h("td", { class: "num" }, c.broken && allowed("settings") ? h("button", { class: "danger", onclick: async () => {
          if (!(await ask(`Delete the record of ${c.name || c.id}? It cannot be read, so nothing of it can be kept.`, { yes: "Delete", danger: true }))) return;
          try {
            await api("DELETE", `/api/memory/${encodeURIComponent(c.id)}`);
          } catch (e) {
            toastError(e.message);
          }
          route();
        } }, "Delete") : c.projects ?? ""))), { num: ["Conventions", "Projects"] })
        : h("p", { class: "muted" }, "Nothing remembered yet."),
    );
  }
  const mid = state.memoryId;
  const seq = renderSeq;
  let c = await api("GET", `/api/memory/${encodeURIComponent(mid)}`);
  const owner = allowed("settings");
  const root = h("div");
  const notice = h("div");
  const act = async (method, path, body) => {
    try {
      return await api(method, `/api/memory/${encodeURIComponent(mid)}${path}`, body);
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };
  const forget = async (body, what) => {
    if (!(await ask(`Forget ${what}? Projects keep what they accepted from it, with its review notes.`, { yes: "Forget", danger: true }))) return;
    const r = await act("POST", "/forget", body);
    if (!r) return;
    c = r;
    setChildren(notice, h("p", { class: "notice" }, `${r.forgotten} convention(s) forgotten.`));
    draw();
  };
  const draw = () => {
    if (seq !== renderSeq) return;
    const ticks = new Map();
    const name = h("input", { value: c.name, "aria-label": "Consultant's name" });
    const projectLink = (src) => (src.project ? h("a", { href: projectHash(src.project, "prepare") }, src.name) : h("span", { class: "muted" }, src.name));
    const kinds = c.kinds.map((k) =>
      k.conventions.length
        ? [
            h("h3", {}, `${k.title} (${k.conventions.length})`),
            h(
              "div",
              { class: "table-wrap", style: "max-height:none" },
              table(
                [owner ? "" : null, "What", "Remembered", "Projects"].filter((x) => x !== null),
                k.conventions.map((conv) => {
                  const tick = h("input", { type: "checkbox", "aria-label": conv.label });
                  ticks.set(conv.key, tick);
                  return h(
                    "tr",
                    { "data-key": conv.key },
                    owner ? h("td", {}, tick) : null,
                    h("td", {}, conv.label),
                    h("td", {}, conv.variants.map((v) => h("div", {}, h("strong", {}, v.text), h("span", { class: "notes" }, " from ", v.sources.map((src, i) => [i ? ", " : "", projectLink(src)]))))),
                    h("td", { class: "num" }, conv.projects),
                  );
                }),
                { num: ["Projects"] },
              ),
            ),
          ]
        : null,
    );
    const total = Object.values(c.counts).reduce((a, b) => a + b, 0);
    setChildren(
      root,
      panel(
        c.name,
        h("p", { class: "notes" }, `Created ${new Date(c.created).toLocaleString()}${c.by ? ` by ${c.by}` : ""}. ${total} convention(s). Matched to new projects by ${c.layers} layer name(s)${c.prefixes.length ? ` and drawing numbers starting ${c.prefixes.join(", ")}` : ""}.`),
        c.projects.length ? h("p", {}, "Learnt from: ", c.projects.map((p, i) => [i ? ", " : "", h("a", { href: projectHash(p.id, "prepare") }, p.name)])) : null,
        owner
          ? h(
              "div",
              { class: "row" },
              field("Name", name),
              h("button", { onclick: async () => {
                const r = await act("PATCH", "", { name: name.value });
                if (r) {
                  c = r;
                  draw();
                }
              } }, "Rename"),
              c.projects.length
                ? (() => {
                    const which = h("select", { "aria-label": "Project to forget" }, c.projects.map((p) => h("option", { value: p.id }, p.name)));
                    return [field("Forget all a project gave", which), h("button", { onclick: () => forget({ project: which.value }, `everything remembered from ${which.selectedOptions[0]?.textContent}`) }, "Forget")];
                  })()
                : null,
              h("button", { class: "danger", onclick: async () => {
                if (!(await ask(`Delete ${c.name}'s memory? Projects keep what they accepted from it; it proposes nothing more.`, { yes: "Delete", danger: true }))) return;
                if (await act("DELETE", "")) location.hash = "#/memory";
              } }, "Delete this memory"),
            )
          : h("p", { class: "muted" }, "Only an owner can rename, forget or delete."),
        notice,
      ),
      panel(
        "Conventions",
        total ? kinds : h("p", { class: "muted" }, "Nothing remembered."),
        owner && total
          ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: () => {
              const keys = [...ticks].filter(([, t]) => t.checked).map(([key]) => key);
              if (!keys.length) return toast("Tick what to forget first.");
              forget({ keys }, `${keys.length} convention(s)`);
            } }, "Forget ticked"))
          : null,
      ),
      c.log.length ? panel(null, h("details", {}, h("summary", {}, "History"), h("ul", { class: "issues notes" }, c.log.map((line) => h("li", {}, `${new Date(line.at).toLocaleString()}${line.by ? `, ${line.by}` : ""}: ${line.what}`))))) : null,
    );
  };
  draw();
  return root;
}

// ---------------------------------------------------------------------------------------------
// Prepare (AI): what the AI may read of this project, the run in the background, and its
// proposals for a person to accept or reject. Everything shown here comes from the server.

const AI_OFF = "The AI helper is turned off on this server.";
const VERDICTS = {
  conflict: ["Conflict", "s-ERROR", "Something on the drawing or in the model says otherwise. Look at each one."],
  read_once: ["Read once", "s-WARNING", "Only the AI read it; nothing confirms it or speaks against it."],
  checked: ["Checked", "s-CALCULATED", "The drawing's own text or the BOQ item's own words say the same."],
};
const RUN_WORDS = { queued: "Waiting for its turn", running: "Reading", waiting: "Waiting for the AI service", done: "Done", stopped: "Stopped", failed: "Failed" };
const STEP_WORDS = { todo: "to do", running: "reading…", done: "done", failed: "FAILED", nothing_to_ask: "nothing to ask" };

/** Why the AI buttons do not work here (an element to show), or null. */
function aiBlocked() {
  if (state.info?.ai_enabled === false) return h("p", { class: "muted" }, AI_OFF);
  if (!state.meta?.ai) return h("p", { class: "muted" }, "AI is not allowed for this project. ", h("a", { onclick: () => go("prepare") }, "Allow it on the Prepare tab"), ".");
  if (state.meta?.client_data && state.info?.ai_tier !== "paid") return clientDataBlocked();
  return null;
}

/** A project marked as holding a client's real data, on a key not declared paid: nothing sent. */
function clientDataBlocked() {
  return h("p", { class: "warn" }, "This project is marked as holding a client's real data and the AI key is declared free tier: nothing of it is sent. ", h("a", { onclick: () => go("prepare") }, "See its Prepare tab"), ".");
}

/** Adds a doubt to a model entry, beside those it has: its lines stay NEEDS REVIEW. */
function addReviewNote(entry, note) {
  const have = (entry.review_note || "").split("|").map((p) => p.trim()).filter(Boolean);
  entry.review_note = [...new Set([...have, note])].join(" | ");
}

async function viewPrepare() {
  const seq = renderSeq;
  const head = h("div");
  const work = h("div");
  const notice = h("div");
  const finishesBox = h("div");
  const review = h("div");
  const remembered = h("div");
  const root = h("div", {}, head, remembered, work, notice, finishesBox, review);
  let view = await api("GET", projectUrl("/ai"));
  if (seq !== renderSeq) return;
  let finishesKey = "";
  const refreshFinishes = () => {
    const rooms = state.model?.rooms || [];
    const mapped = (state.model?.boq_items || []).filter((i) => ROOM_CALCULATORS.includes(i.calculator) && i.finish);
    const needFinishes = view.enabled && view.consent && mapped.length > 0
      && rooms.some((r) => mapped.some((i) => !r.finishes?.[i.calculator]));
    const next = needFinishes ? `${Boolean(view.consent)}:${rooms.length}:${mapped.map((i) => `${i.code}=${i.finish}`).join(",")}` : "";
    if (next === finishesKey) return;
    finishesKey = next;
    if (!needFinishes) return setChildren(finishesBox);
    setChildren(
      finishesBox,
      aiFinishes({
        title: "Room finishes (AI)",
        onApplied: async (n) => {
          view = await api("GET", projectUrl("/ai"));
          if (seq !== renderSeq) return;
          finishesKey = "";
          refreshFinishes();
          drawHead();
          drawWork();
          drawReview();
          if (n) setChildren(notice, h("p", { class: "notice" }, `Assigned finishes to ${n} room group(s) with review notes.`));
        },
      }),
    );
  };
  // The consultant memory works with the AI off: code proposes, nothing is sent.
  memoryPanel(remembered, seq, () => {
    plan = null; // what memory proposes is not asked of the AI
    shownWork = "";
    refreshFinishes();
    if (!view.live) drawWork();
  });
  let plan = null;
  let shown = "";
  let shownWork = "";
  const pendingApply = new Set();

  const act = async (method, path, body) => {
    try {
      await flush();
      view = await api(method, projectUrl(path), body);
      draw();
      return view;
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };

  const markClientData = async (yes, box) => {
    if (yes && view.tier !== "paid" && !(await ask("Mark this project as holding a client's real data? On the free-tier key nothing of it is sent, and a run that is going on stops.", { yes: "Mark it" }))) {
      box.checked = false;
      return;
    }
    if (await act("PUT", "/ai/client-data", { client_data: yes })) {
      state.meta.client_data = view.client_data || undefined;
      plan = null;
      shownWork = "";
      draw();
    } else {
      box.checked = !yes;
    }
  };

  const consent = async (yes) => {
    if (!yes && !(await ask("Withdraw AI for this project? A run that is going on stops. What was accepted stays.", { yes: "Withdraw", danger: true }))) return;
    if (await act("PUT", "/ai/consent", { allowed: yes })) {
      state.meta.ai = view.consent || undefined;
      plan = null;
      shownWork = "";
      draw();
    }
  };

  // applyAgain: each drawing the accepted names and tags went onto is applied again to the level it
  // is applied to (its own earlier entries replaced, never another drawing's); one the server
  // refuses (409) is left to the inline row below.
  const decide = async (proposals, accept, applyAgain = false) => {
    const r = await act("POST", "/ai/decide", { keys: proposals.map((p) => p.key), accept });
    if (!r || !accept) return;
    const d = r.done;
    const appliedNow = [];
    const notAgain = [];
    if (applyAgain) {
      for (const did of d.drawings) {
        const level = appliedLevel(did);
        if (!level) continue;
        try {
          await api("POST", projectUrl(`/drawings/${encodeURIComponent(did)}/apply`), { level, again: true });
          appliedNow.push([did, level]);
        } catch (e) {
          if (e.status !== 409) toastError(e.message);
          notAgain.push(e.message);
        }
      }
    }
    await loadProject(state.pid);
    state.evidence = null;
    renderProblems();
    plan = null; // what is left to ask has changed
    shownWork = "";
    drawWork();
    refreshFinishes();
    const name = (did) => state.meta.drawings.find((x) => x.id === did);
    const link = (did) => h("a", { onclick: () => go("drawings", did) }, `${name(did)?.filename ?? did}, page ${(name(did)?.page ?? 0) + 1}`);
    for (const did of d.drawings) {
      if (name(did)?.kind !== "elevation") pendingApply.add(did);
    }
    for (const [did] of appliedNow) pendingApply.delete(did);
    const applyDrawings = [...pendingApply].filter((did) => name(did));
    const applyRows = applyDrawings.length
      ? h(
        "div",
        { class: "apply-inline" },
        datalist("dl-prepare-levels", (state.model.levels || []).map((l) => l.id)),
        applyDrawings.map((did) => {
          const entry = name(did);
          const lvl = h("input", {
            list: "dl-prepare-levels",
            style: "width:90px",
            "aria-label": `Level for ${entry?.filename ?? did}`,
            value: entry?.applied?.level || entry?.level || state.model.levels?.[0]?.id || "GF",
          });
          const status = h("span", { class: "notes" });
          const btn = h("button", {
            class: "small primary",
            disabled: !allowed("project.edit"),
            onclick: async () => {
              const target = lvl.value.trim() || "GF";
              btn.disabled = true;
              const applied = await applyDrawingToModel(did, target);
              btn.disabled = !allowed("project.edit");
              if (!applied) return;
              pendingApply.delete(did);
              status.textContent = `Applied to ${target} (${applied.notes.length} note(s)).`;
              view = await api("GET", projectUrl("/ai"));
              if (seq !== renderSeq) return;
              plan = null;
              shownWork = "";
              drawWork();
              drawReview();
              refreshFinishes();
            },
          }, "Apply to level");
          return h("div", { class: "row" }, h("span", {}, `${entry?.filename ?? did} → level:`), lvl, btn, status);
        }),
      )
      : null;
    setChildren(
      notice,
      h(
        "p",
        { class: "notice" },
        `${d.accepted.length} accepted. `,
        d.model_changed ? "The model has them with a review note; their lines stay NEEDS REVIEW until you clear the note. " : null,
        appliedNow.length ? ["Applied again: ", appliedNow.map(([did, level], i) => [i ? "; " : "", link(did), ` to ${level}`]), ". "] : null,
        d.drawings.length > appliedNow.length ? ["Names, tags, marks and schedule rows are on the drawing now: open it and apply it to its level (again) to bring them into the model: ", d.drawings.filter((did) => !appliedNow.some(([x]) => x === did)).map((did, i) => [i ? "; " : "", link(did)]), ". "] : null,
        notAgain.length ? h("span", { class: "warn" }, `Not applied in one click: ${notAgain.join("; ")}. `) : null,
        d.added.length ? ["Pages added: ", d.added.map((did, i) => [i ? "; " : "", link(did)]), ". Prepare again to read them. "] : null,
      ),
      applyRows,
      d.hints?.length ? h("ul", { class: "issues" }, d.hints.map((x) => h("li", {}, x))) : null,
      d.refused.length ? h("ul", { class: "issues" }, d.refused.map((x) => h("li", { class: "warn" }, `Not accepted: ${x.text}: ${x.why}.`))) : null,
    );
  };

  const drawHead = () => {
    const may = allowed("project.ai_consent");
    const off = !view.enabled;
    const on = Boolean(view.consent);
    setChildren(head, panel(
      "Prepare with AI",
      h("p", { class: "hint" }, "Upload the drawings (Drawings tab) and the BOQ (BOQ items tab), then press Prepare. The AI proposes what BuildMetric could not read by itself: room names, door and window tags and schedule rows, structural schedule rows with their bars, the marks of footings, columns, beams and slabs, heights from the notes and the calculator of each BOQ item. You accept or reject every proposal; quantities, bar lengths and weights are never computed by AI."),
      off ? h("p", { class: "demo-note" }, AI_OFF) : null,
      h(
        "details",
        { open: on ? null : true },
        h("summary", {}, "What is sent, and to whom"),
        h("ul", { class: "issues" },
          h("li", {}, "Sent to Google's Gemini service: pictures of parts of the plans and schedules and of other pages of the same file (title blocks and any names printed there included), the words of the general notes, and the BOQ items' numbers, units and descriptions."),
          h("li", {}, "When you check with AI (Check tab), also: each BOQ item's calculator, finish and selectors with the quantities and line statuses BuildMetric computed for it, and the names and tags held for parts of applied plans."),
          h("li", {}, "Never sent: rates, amounts, an agreement's quantities, or a page whose text has rate and amount columns. Preparing sends no quantities at all."),
          h("li", {}, "A page without text of its own (a scan) cannot be checked for prices by BuildMetric: it is sent only after a person looks at it and confirms below that it shows no rates or amounts (again for each new revision). If Tesseract is installed on this computer, the scan is also read here first and not sent if its text looks priced. Other pages of a file that are not in the project are never sent as scans."),
          h("li", {}, h("strong", {}, "With a free Gemini key, Google may use what is sent to improve its products, and people may read it."), " Allow AI only for drawings you may share in that way: ask the design consultant or the owner first."),
        ),
      ),
      h(
        "p",
        {},
        on
          ? [h("span", { class: "badge s-CALCULATED" }, "Allowed"), ` for this project since ${new Date(view.consent.at).toLocaleString()}${view.consent.by ? `, by ${view.consent.by}` : ""}. `]
          : [h("span", { class: "badge s-INFO" }, "Off"), " AI is off for this project: nothing of it is sent. "],
      ),
      may
        ? h("button", { class: on ? "danger" : "primary", disabled: off && !on, onclick: () => consent(!on) }, on ? "Withdraw" : "Allow AI for this project")
        : h("p", { class: "muted" }, "Only an owner can change this."),
      h(
        "div",
        { class: "client-data", style: "margin-top:12px" },
        h("label", {}, h("input", { type: "checkbox", id: "ai-client-data", checked: Boolean(view.client_data), disabled: !may, onchange: (e) => markClientData(e.target.checked, e.target) }), " This project holds a client's real data (the drawings or BOQ of a real job)"),
        h("p", { class: "notes" },
          "An owner's statement. Marked, nothing of the project is sent while the AI key is declared free tier (Settings), whose terms let Google use what is sent and people read it; on a key declared paid (billing on) it is sent as before. BuildMetric cannot see Google's billing: the tier is the owner's word. ",
          `The AI key is declared ${view.tier === "paid" ? "paid" : "free"} tier`,
          view.client_data ? `; this project was marked ${new Date(view.client_data.at).toLocaleString()}${view.client_data.by ? ` by ${view.client_data.by}` : ""}.` : "."),
        view.blocked ? h("p", { class: "err", id: "ai-blocked" }, `${view.blocked}.`) : null,
      ),
    ));
  };

  // A scan is sent only once a person looked at it for prices (and again for each revision).
  const looked = async (did, yes) => {
    try {
      await flush();
      await api("PUT", projectUrl(`/ai/scans/${encodeURIComponent(did)}`), { looked: yes });
      await loadProject(state.pid);
      plan = null;
      shownWork = "";
      drawWork();
    } catch (e) {
      toastError(e.message);
    }
  };
  const lookCell = (x) => {
    if (x.look === "needed") {
      return h("div", { class: "row" },
        h("button", { class: "small", onclick: () => go("drawings", x.drawing) }, "Look at it"),
        h("button", { class: "small primary", disabled: !allowed("project.ai"), onclick: async () => {
          if ((await ask("You looked at the whole page, and it shows no rates or amounts? It may then be sent to the AI service.", { yes: "It shows no prices" }))) looked(x.drawing, true);
        } }, "It shows no prices: allow it"));
    }
    if (x.look === "done") {
      const d = state.meta.drawings.find((e) => e.id === x.drawing);
      const who = d?.ai_scan?.by ? ` by ${d.ai_scan.by}` : "";
      return h("div", { class: "notes" }, `A scan: looked at for prices${who}. `, h("a", { onclick: () => looked(x.drawing, false) }, "Take back"));
    }
    return null;
  };
  const stepTable = (steps, withStatus) => h("div", { class: "table-wrap", style: "max-height:40vh" }, table(
    withStatus ? ["Step", "Questions", "Status"] : ["What is read", "Questions", "What is sent"],
    steps.map((x) => h(
      "tr",
      {},
      h("td", {}, x.title),
      h("td", { class: "num" }, x.questions),
      withStatus
        ? h("td", { class: x.status === "failed" ? "err" : null }, x.status === "running" ? h("strong", {}, STEP_WORDS[x.status]) : STEP_WORDS[x.status], x.message ? h("div", { class: "notes" }, x.message) : null)
        : h("td", {}, x.sends || h("span", { class: "muted" }, x.message || "nothing"), lookCell(x)),
    )),
    { num: ["Questions"] },
  ));

  const drawWork = () => {
    const run = view.run;
    const now = JSON.stringify([
      Boolean(view.consent),
      Boolean(view.enabled),
      view.live,
      view.requests_last_day,
      run?.id,
      run?.status,
      run?.message,
      run?.resume_at,
      run?.steps?.map((x) => [x.id, x.status, x.message, x.look]),
      plan,
    ]);
    if (now === shownWork) return;
    shownWork = now;
    const may = allowed("project.ai") && view.enabled && view.consent;
    if (view.live) {
      const done = run.steps.filter((x) => !["todo", "running"].includes(x.status)).length;
      setChildren(work, panel(
        `${RUN_WORDS[run.status]}: ${done} of ${run.steps.length} step(s)`,
        run.message ? h("p", { class: "warn" }, run.message) : null,
        run.resume_at ? h("p", {}, `It goes on by itself after ${new Date(run.resume_at).toLocaleString()}, while BuildMetric runs. What was read is kept.`) : h("p", { class: "hint" }, "You can close this page; the run goes on while BuildMetric runs."),
        h("progress", { max: run.steps.length, value: done, style: "width:100%" }),
        stepTable(run.steps, true),
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { onclick: () => act("POST", "/ai/stop"), disabled: !allowed("project.ai") }, "Stop"),
          run.status === "waiting" ? h("button", { onclick: () => act("POST", "/ai/resume"), disabled: !may }, "Try again now") : null),
      ));
      return;
    }
    const cut = run && ["queued", "running", "waiting"].includes(run.status);
    const open = run && (cut || run.status === "stopped" || run.status === "failed" || run.steps.some((x) => x.status === "failed"));
    const last = run
      ? panel(
        cut ? "The last run was interrupted" : `Last run: ${RUN_WORDS[run.status].toLowerCase()}`,
        cut ? h("p", { class: "warn" }, "BuildMetric was closed while it ran. What was read is kept.") : null,
        run.message ? h("p", { class: "warn" }, run.message) : null,
        h("p", { class: "notes" }, `${new Date(run.started).toLocaleString()}${run.by ? ` by ${run.by}` : ""}, model ${run.model}`),
        h("details", { open: run.steps.some((x) => x.status === "failed") ? true : null }, h("summary", {}, `${run.steps.length} step(s)`), stepTable(run.steps, true)),
        open ? h("button", { style: "margin-top:8px", onclick: () => act("POST", "/ai/resume"), disabled: !may }, "Go on with it") : null,
      )
      : null;
    const go_ = h("div");
    setChildren(work, view.consent && view.enabled ? go_ : null, last);
    if (!view.consent || !view.enabled) return;
    if (view.blocked) return setChildren(go_, panel("Read the project", h("p", { class: "muted" }, "Nothing of this project is sent while it is marked as holding client data on a free-tier key (above).")));
    const start = async (e) => {
      e.target.disabled = true;
      setChildren(notice);
      if (!(await act("POST", "/ai/prepare"))) e.target.disabled = false;
      plan = null;
      shownWork = "";
    };
    const drawPlan = () => setChildren(go_, panel(
      "Read the project",
      plan.steps.length
        ? [
          h("p", {}, `${plan.questions} question(s) to the AI at most. Questions answered before are not sent again; the rest go out at most 8 a minute. Sent for this project in the last 24 hours: ${view.requests_last_day}.`),
          stepTable(plan.steps, false),
          h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: start, disabled: !may }, "Prepare project")),
        ]
        : h("p", { class: "muted" }, "Nothing for the AI to read: upload drawings, or a BOQ, first. What the consultant memory proposes is not asked."),
    ));
    if (plan) return drawPlan();
    setChildren(go_, panel("Read the project", h("p", { class: "muted" }, "Looking at the drawings… (nothing is sent)")));
    const asked = view;
    api("GET", projectUrl("/ai/plan"))
      .then((r) => {
        plan = r;
        if (asked === view) drawPlan();
      })
      .catch((e) => setChildren(go_, panel("Read the project", h("p", { class: "err" }, e.message))));
  };

  const crop = (p) => {
    const size = view.run.pages[p.drawing];
    if (!size || !p.boxes.length || p.kind === "sheet") return null;
    const pad = p.boxes.length > 1 ? 10 : 25;
    const x0 = Math.max(0, Math.min(...p.boxes.map((b) => b[0])) - pad);
    const y0 = Math.max(0, Math.min(...p.boxes.map((b) => b[1])) - pad);
    const x1 = Math.min(size[0], Math.max(...p.boxes.map((b) => b[2])) + pad);
    const y1 = Math.min(size[1], Math.max(...p.boxes.map((b) => b[3])) + pad);
    return s(
      "svg",
      { class: "ai-crop", viewBox: `${x0} ${y0} ${x1 - x0} ${y1 - y0}`, role: "img", "aria-label": "Where on the drawing" },
      s("image", { href: projectUrl(`/drawings/${encodeURIComponent(p.drawing)}/page.png`), x: 0, y: 0, width: size[0], height: size[1] }),
      p.boxes.map((b) => s("rect", { class: "ov-highlight", x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1] })),
    );
  };
  const where = (p) => {
    const d = state.meta.drawings.find((x) => x.id === p.drawing);
    return d && p.boxes.length && !p.stale
      ? h("button", { class: "small", onclick: () => {
        state.focus = p.boxes;
        go("drawings", p.drawing);
      } }, "Show on drawing")
      : null;
  };
  // Proposals that become edits on a drawing, and the level that drawing is applied to (if it is).
  const ON_DRAWING = new Set(["space_name", "opening_tag", "structure_tag", "structure_row"]);
  const appliedLevel = (did) => {
    const e = state.meta.drawings.find((x) => x.id === did);
    return e && e.kind !== "elevation" ? e.applied?.level || e.level || null : null;
  };
  const againLevel = (p) => (ON_DRAWING.has(p.kind) && p.drawing ? appliedLevel(p.drawing) : null);
  const row = (p) => h(
    "tr",
    { "data-key": p.key },
    h("td", { class: "ai-crop-cell" }, p.stale ? null : crop(p)),
    h("td", {}, h("strong", {}, p.text), p.reasons.length ? h("ul", { class: "issues notes" }, p.reasons.map((r) => h("li", {}, r))) : null, p.stale ? h("div", { class: "warn" }, `No longer fits: ${p.stale}.`) : null),
    h("td", { class: "nowrap" },
      p.decision === "accepted"
        ? h("span", { class: "muted" }, "accepted")
        : h("div", { class: "row" },
          p.value && !p.stale ? h("button", { class: "small primary", disabled: !allowed("project.ai"), onclick: () => decide([p], true) }, "Accept") : null,
          p.value && !p.stale && againLevel(p) ? h("button", { class: "small", "data-again": againLevel(p), disabled: !allowed("project.ai") || !allowed("project.edit"), title: "Accept, then apply the drawing again to its level (values set by hand are kept)", onclick: () => decide([p], true, true) }, `Accept and apply to ${againLevel(p)}`) : null,
          p.decision ? h("span", { class: "muted" }, p.value ? "rejected" : "seen") : h("button", { class: "small", disabled: !allowed("project.ai"), onclick: () => decide([p], false) }, p.value ? "Reject" : "Seen"),
          where(p))),
  );

  const drawReview = () => {
    const run = view.run;
    // Drawn again only when something changed: a person may be reading it while the run goes on.
    const now = JSON.stringify([run?.id, run?.proposals.map((p) => [p.key, p.decision, p.stale]), run?.steps.map((x) => x.unread), Boolean(view.consent)]);
    if (now === shown) return;
    shown = now;
    if (!run) return setChildren(review);
    const open = run.proposals.filter((p) => !p.decision && !p.stale);
    const rest = run.proposals.filter((p) => p.decision || p.stale);
    const groups = Object.entries(VERDICTS).map(([verdict, [label, cls, help]]) => {
      const found = open.filter((p) => p.verdict === verdict);
      const usable = found.filter((p) => p.value);
      if (!found.length) return null;
      return [
        h("h3", {}, h("span", { class: `badge ${cls}` }, label), ` ${found.length}`),
        h("p", { class: "hint" }, help),
        h("div", { class: "table-wrap", style: "max-height:none" }, table(["", "Proposal", ""], found.map(row), { class: "ai-proposals" })),
        // Conflicts are decided one at a time.
        verdict !== "conflict" && usable.length > 1
          ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { disabled: !allowed("project.ai"), onclick: async () => {
            if ((await ask(`Accept ${usable.length} proposal(s)? Their lines stay NEEDS REVIEW until you clear each note.`, { yes: "Accept them" }))) decide(usable, true);
          } }, `Accept all ${usable.length} "${label.toLowerCase()}"`),
          usable.some(againLevel) && allowed("project.edit")
            ? h("button", { disabled: !allowed("project.ai"), onclick: async () => {
              if ((await ask(`Accept ${usable.length} proposal(s) and apply their drawings again to their levels? Their lines stay NEEDS REVIEW until you clear each note.`, { yes: "Accept and apply" }))) decide(usable, true, true);
            } }, `Accept all and apply`)
            : null)
          : null,
      ];
    });
    const unread = run.steps.flatMap((x) => x.unread.map((u) => h("li", {}, `${x.title}: ${u}`)));
    const failed = run.steps.filter((x) => x.status === "failed").map((x) => h("li", { class: "err" }, `${x.title}: not read. ${x.message}`));
    setChildren(
      review,
      panel(
        `Review: ${open.length} to decide`,
        h("p", { class: "hint" }, "Conflict, Read once and Checked are decided by BuildMetric's own checks, not by the AI. Accepted values keep a review note, and their lines stay NEEDS REVIEW until you clear it."),
        open.length ? groups : h("p", { class: "muted" }, run.proposals.length ? "Every proposal is decided." : "No proposals."),
      ),
      unread.length || failed.length ? panel("Not read: enter these by hand", h("ul", { class: "issues" }, failed, unread)) : null,
      rest.length ? panel(null, h("details", {}, h("summary", {}, `Decided, or no longer fitting (${rest.length})`), h("div", { class: "table-wrap" }, table(["", "Proposal", ""], rest.map(row), { class: "ai-proposals" })))) : null,
    );
  };

  const draw = () => {
    if (seq !== renderSeq) return;
    drawHead();
    drawWork();
    refreshFinishes();
    drawReview();
  };
  draw();

  // While the run goes on, its progress is asked for every two seconds, as long as this tab shows.
  const poll = async () => {
    if (seq !== renderSeq) return;
    if (view.live) {
      try {
        const was = view.live;
        view = await api("GET", projectUrl("/ai"));
        if (seq !== renderSeq) return;
        if (was && !view.live) {
          plan = null;
          shownWork = "";
          drawHead();
        }
        drawWork();
        drawReview();
      } catch {
        // The next one may answer.
      }
    }
    setTimeout(poll, 2000);
  };
  setTimeout(poll, 1000);
  return root;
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
        noteCol,
        provCol,
      ], { newRow: () => ({ tag: null, kind: null, width_mm: null, height_mm: null, sill_mm: null }), addLabel: "Add type", focus: (x) => x.tag }),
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
        noteCol,
        provCol,
      ], {
        newRow: () => ({ id: `O${m.openings.length + 1}`, type: null, level: m.levels?.[0]?.id ?? null, count: 1, spaces: [] }),
        addLabel: "Add opening",
        focus: (o) => o.id,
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
  const level = h("select");
  const thickness = h("select");
  const grid = h("select");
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
  const applyBtn = h("button", { onclick: apply }, "Apply");
  const refresh = () => {
    const sizes = [...new Set(walls.map((w) => w.thickness_mm).filter(Boolean))].sort((a, b) => a - b);
    const lines = [...new Set(walls.map(wallGridLine).filter(Boolean))].sort(natural);
    const fill = (sel, opts) => {
      const prev = sel.value;
      setChildren(sel, ...opts);
      if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
    };
    fill(level, [opt("", "every level"), ...(m.levels || []).map((l) => opt(l.id, `${l.id}${l.name ? " " + l.name : ""}`))]);
    fill(thickness, [opt("", "any thickness"), ...sizes.map((t) => opt(String(t), `${t} mm`))]);
    fill(grid, [opt("", "any grid line"), ...lines.map((g) => opt(g, `on grid line ${g}`))]);
    applyBtn.disabled = !walls.length;
    update();
  };
  refresh();
  const root = panel(
    "Set the height or material of many walls",
    h("p", { class: "hint" }, "Choose walls by level, thickness and grid line, then set their brick height (e.g. floor to beam bottom under a deeper beam, or 2100 for toilet partitions). An empty height clears it, so the level's brick height applies. Walls without a grid line in their description are matched by level and thickness only."),
    h("div", { class: "row" }, field("Level", level), field("Thickness", thickness), field("Grid line", grid), field("Height (mm)", height), field("Material", material), applyBtn, count, problem),
  );
  root.refresh = refresh;
  return root;
}

async function viewWalls() {
  const m = state.model;
  m.walls = m.walls || [];
  await evidence();
  const bulk = bulkWalls();
  let facesRef = null;
  const faceShapes = faceShapesPanel(() => facesRef?.redraw?.());
  facesRef = facesPanel(() => faceShapes.refresh());
  return [bulk, panel(
    "Walls (brickwork)",
    h("p", { class: "hint" }, "Walls are measured by brickwork items selected by material and thickness. Walls read from the drawing are split at junctions; each junction square is counted once (at a corner in the horizontal wall, at a T junction in the wall running through), also where the walls were drawn as overlapping rectangles. Material is brick unless you say otherwise."),
    editTable(m.walls, [
      evidenceButton((w) => w.id),
      { label: "Id", key: "id", required: true, width: 90 },
      { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 115 },
      { label: "Description", key: "description", required: true, width: 220 },
      { label: "Length (mm)", key: "length_mm", type: "int", required: true, num: true, width: 80 },
      { label: "Thickness (mm)", key: "thickness_mm", type: "int", required: true, num: true, width: 80 },
      { label: "Height (mm)", key: "height_mm", type: "int", num: true, width: 80, help: "Overrides the level's brick height" },
      { label: "Material", key: "material", placeholder: "brick", dropEmpty: true, width: 80 },
      { label: "Count", key: "count", type: "int", num: true, width: 50, placeholder: "1", dropEmpty: true },
      noteCol,
      provCol,
    ], {
      newRow: () => ({ id: `W${m.walls.length + 1}`, level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, thickness_mm: 230, material: "brick", count: 1 }),
      addLabel: "Add wall",
      focus: (w) => w.id,
      onChange: () => bulk.refresh(),
    }),
  ), facesRef, faceShapes];
}

function faceShapeSummary(f) {
  const parts = [];
  if (f.steps?.length) parts.push(`${f.steps.length} step(s)`);
  if (f.gables?.length) parts.push(`${f.gables.length} gable(s)`);
  if (f.gable_only) parts.push("gable only");
  return parts.length ? parts.join(", ") : "rect";
}

function facesPanel(onFacesChange) {
  const m = state.model;
  m.external_faces = m.external_faces || [];
  const faces = m.external_faces;
  const finish = h("input", { list: "fin-external_plaster", placeholder: "finish key", style: "width:140px" });
  const paintFinish = h("input", { list: "fin-external_paint", placeholder: "paint key", style: "width:140px" });
  const setAll = () => {
    for (const f of faces) {
      if (finish.value.trim()) f.finish = finish.value.trim();
      else delete f.finish;
    }
    changed();
    render();
  };
  const setAllPaint = () => {
    for (const f of faces) {
      if (paintFinish.value.trim()) f.paint_finish = paintFinish.value.trim();
      else delete f.paint_finish;
    }
    changed();
    render();
  };
  const tableEl = editTable(faces, [
    evidenceButton((f) => f.id),
    { label: "Id", key: "id", required: true, width: 70 },
    { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 115 },
    { label: "Description", key: "description", required: true, width: 170 },
    { label: "Length (mm)", key: "length_mm", type: "int", required: true, num: true, width: 85 },
    { label: "Height (mm)", key: "height_mm", type: "int", num: true, dropEmpty: true, width: 80, help: "Uniform height (leave empty when using steps or gable_only; else overrides the level's external height)" },
    { label: "Count", key: "count", type: "int", num: true, dropEmpty: true, placeholder: "1", width: 50, help: "Identical outlines (e.g. 3 ducts alike)" },
    { label: "Finish", key: "finish", list: "fin-external_plaster", dropEmpty: true, width: 95, help: "Finish key of an external plaster BOQ item" },
    { label: "Paint finish", key: "paint_finish", list: "fin-external_paint", dropEmpty: true, width: 95, help: "Finish key of an external paint BOQ item" },
    {
      label: "Openings in it",
      key: "openings",
      width: 180,
      help: "Opening entries (ids) in these faces, each with its whole count",
      parse: (v) => wordList(v) || [],
    },
    { label: "Shape", type: "readonly", get: faceShapeSummary, help: "Edit steps & gable peaks in the panel below" },
    noteCol,
    provCol,
  ], {
    newRow: () => ({ id: `X${faces.length + 1}`, level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, openings: [] }),
    addLabel: "Add external face",
    focus: (f) => f.id,
    onChange: () => onFacesChange?.(),
    empty: "No external faces. Apply a drawing with walls, or add them by hand.",
    extra: h("span", { class: "row" }, field("Finish of every face (empty clears it)", finish), h("button", { onclick: setAll, disabled: !faces.length }, "Apply"), field("Paint finish (every face)", paintFinish), h("button", { onclick: setAllPaint, disabled: !faces.length }, "Set paint")),
  });
  const root = panel(
    "External faces",
    h("p", { class: "hint" }, "The outside faces of the walls along each outline: round the building, and round each courtyard, duct or light well (mark a duct open to the sky on the drawing). Read from the drawing as the purple outline; check them there with ◎. An external_plaster item measures faces by Finish and an external_paint item measures faces by Paint finish: rectangular height (the face's, else the level's external height) or horizontal steps, plus any gable peaks below, less the openings listed."),
    datalist("fin-external_plaster", finishKeys("external_plaster")),
    datalist("fin-external_paint", finishKeys("external_paint")),
    tableEl,
  );
  root.redraw = () => tableEl.redraw();
  return root;
}

function faceShapesPanel(onShapeChange) {
  const m = state.model;
  const root = h("section", { class: "panel" });
  let renderedFaceId = null;
  let renderedHasFaces = null;
  const fill = () => {
    const faces = m.external_faces || [];
    renderedHasFaces = Boolean(faces.length);
    if (!faces.length) {
      renderedFaceId = null;
      setChildren(root, h("h2", {}, "External face steps & gables"), h("p", { class: "muted" }, "Add an external face above to define horizontal height steps or triangular gable peaks."));
      return;
    }
    let active = faces.find((f) => f.id === state.selectedFaceId);
    if (!active) {
      active = faces.find((f) => (f.steps?.length || f.gables?.length || f.gable_only)) || faces[0];
      state.selectedFaceId = active.id;
    }
    renderedFaceId = active.id;
    active.steps = active.steps || [];
    active.gables = active.gables || [];
    const pick = h(
      "select",
      {
        class: "face-shape-select",
        "aria-label": "Select external face for steps and gables",
        onchange: (e) => {
          state.selectedFaceId = e.target.value;
          fill();
        },
      },
      faces.map((f) => h("option", { value: f.id, selected: f.id === active.id }, `${f.id} (${f.level}: ${f.description || "?"})`)),
    );
    pick.value = active.id;
    const gableOnly = h("input", {
      type: "checkbox",
      class: "gable-only-check",
      checked: Boolean(active.gable_only),
      onchange: (e) => {
        if (e.target.checked) {
          active.gable_only = true;
          delete active.height_mm;
          active.steps.length = 0;
          if (!active.gables.length) {
            active.gables.push({ description: "Gable", base_mm: active.length_mm || null, height_mm: null, count: 1 });
          }
        } else {
          delete active.gable_only;
        }
        changed();
        render();
      },
    });
    setChildren(
      root,
      h("h2", {}, "External face steps & gables"),
      h("p", { class: "hint" }, "Divide a stepped wall/parapet into horizontal bays with different heights (steps replace the face's uniform height; their lengths should sum to the face length), or add triangular gable peaks (0.5 × base × rise) above eaves."),
      h("div", { class: "row", style: "margin-bottom:8px" }, field("External face", pick), h("label", { class: "row", style: "gap:6px;margin-top:16px" }, gableOnly, "Gable only (no rectangular wall below)")),
      h("h3", {}, `Steps on ${active.id}`),
      editTable(active.steps, [
        { label: "Description", key: "description", required: true, width: 160 },
        { label: "Length (mm)", key: "length_mm", type: "int", required: true, num: true, width: 90 },
        { label: "Height (mm)", key: "height_mm", type: "int", required: true, num: true, width: 90 },
        { label: "Count", key: "count", type: "int", num: true, width: 55, placeholder: "1" },
        { label: "Openings in step", key: "openings", width: 180, parse: (v) => wordList(v) || [], help: "Openings wholly inside this step (optional)" },
      ], {
        newRow: () => {
          delete active.height_mm;
          delete active.gable_only;
          return { description: `Step ${active.steps.length + 1}`, length_mm: null, height_mm: null, count: 1, openings: [] };
        },
        addLabel: "Add step",
        onChange: () => onShapeChange?.(),
        empty: "No horizontal steps (uses the face's uniform height).",
      }),
      h("h3", {}, `Gables on ${active.id}`),
      editTable(active.gables, [
        { label: "Description", key: "description", required: true, width: 160 },
        { label: "Base (mm)", key: "base_mm", type: "int", required: true, num: true, width: 90 },
        { label: "Rise (mm)", key: "height_mm", type: "int", required: true, num: true, width: 90 },
        { label: "Count", key: "count", type: "int", num: true, width: 55, placeholder: "1" },
      ], {
        newRow: () => ({ description: `Gable ${active.gables.length + 1}`, base_mm: active.length_mm || null, height_mm: null, count: 1 }),
        addLabel: "Add gable",
        onChange: () => onShapeChange?.(),
        empty: "No gable triangles on this face.",
      }),
    );
  };
  fill();
  root.refresh = () => {
    const faces = m.external_faces || [];
    const hasFaces = Boolean(faces.length);
    const active = faces.find((f) => f.id === state.selectedFaceId);
    const pick = root.querySelector(".face-shape-select");
    if (hasFaces !== renderedHasFaces || !hasFaces || !active || active.id !== renderedFaceId || !pick) {
      fill();
      return;
    }
    setChildren(pick, faces.map((f) => h("option", { value: f.id, selected: f.id === active.id }, `${f.id} (${f.level}: ${f.description || "?"})`)));
    pick.value = active.id;
  };
  return root;
}

// ---------------------------------------------------------------------------------------------
// Structure

async function viewStructure() {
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
    width: 140,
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
        { label: "Review note", key: "review_note", dropEmpty: true, width: 160 },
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
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 70 },
        { label: "Type", key: "type", type: "select", options: footingTagOpts, required: true, width: 80 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "Excavation depth (mm)", key: "excavation_depth_mm", type: "int", num: true, dropEmpty: true, width: 95 },
        { label: "Label", key: "label", dropEmpty: true, width: 140 },
        noteCol,
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: `FDN-F${m.footings.length + 1}`, level: m.levels?.[0]?.id ?? null, type: null, count: 1 }),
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
        { label: "Review note", key: "review_note", dropEmpty: true, width: 180 },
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
      h("p", { class: "hint" }, "Height defaults to the level's Storey height (Project tab). Slab thickness is subtracted when concrete.column_height is to_slab_soffit."),
      editTable(m.columns, [
        evidenceButton((c) => c.id),
        { label: "Id", key: "id", required: true, width: 110 },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 70 },
        { label: "Type", key: "type", type: "select", options: columnTagOpts, required: true, width: 90 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "Height (mm)", key: "height_mm", type: "int", num: true, dropEmpty: true, placeholder: "level's", width: 80 },
        { label: "Slab thk (mm)", key: "slab_thickness_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Label", key: "label", dropEmpty: true, width: 140 },
        noteCol,
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: `C${m.columns.length + 1}`, level: m.levels?.[0]?.id ?? null, type: null, count: 1 }),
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
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 70 },
        { label: "Description", key: "description", required: true, width: 170 },
        { label: "L (mm)", key: "length_mm", type: "int", required: true, num: true, width: 75 },
        { label: "b (mm)", key: "width_mm", type: "int", num: true, dropEmpty: true, width: 65 },
        { label: "D (mm)", key: "depth_mm", type: "int", num: true, dropEmpty: true, width: 65 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "On ground", key: "on_ground", type: "checkbox" },
        { label: "Landing", key: "landing", type: "checkbox" },
        { label: "Slab thk (mm)", key: "slab_thickness_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Review note", key: "review_note", dropEmpty: true, width: 150 },
        { label: "Mark", key: "mark", dropEmpty: true, width: 60, help: "The beam's mark in the schedule (FB1): its bars are drafted from that row" },
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: `FB${m.frame_beams.length + 1}`, level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, count: 1, on_ground: false, landing: false }),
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
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 70 },
        { label: "Description", key: "description", required: true, width: 170 },
        { label: "L (mm)", key: "length_mm", type: "int", required: true, num: true, width: 75 },
        { label: "B (mm)", key: "breadth_mm", type: "int", required: true, num: true, width: 75 },
        { label: "Thk (mm)", key: "thickness_mm", type: "int", num: true, dropEmpty: true, width: 70 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        slabOpeningsCol,
        { label: "Free edge (mm)", key: "edge_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Review note", key: "review_note", dropEmpty: true, width: 150 },
        { label: "Mark", key: "mark", dropEmpty: true, width: 60, help: "The slab's mark in the schedule (S1): its bars are drafted from that row" },
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: `S${m.slabs.length + 1}`, level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, breadth_mm: null, count: 1, openings: [] }),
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
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 135 },
        { label: "Description", key: "description", required: true, width: 180 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "Waist (mm)", key: "waist_mm", type: "int", num: true, dropEmpty: true, width: 80 },
        { label: "Parts", type: "readonly", get: (stRow) => `${(stRow.flights || []).length} flight(s), ${(stRow.landings || []).length} landing(s)` },
        provCol,
        barsCol,
      ], {
        newRow: () => ({ id: `ST${m.staircases.length + 1}`, level: m.levels?.[0]?.id ?? null, description: null, count: 1, waist_mm: null, flights: [], landings: [] }),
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
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 70 },
        { label: "Description", key: "description", required: true, width: 180 },
        { label: "L (mm)", key: "length_mm", type: "int", required: true, num: true, width: 75 },
        { label: "B (mm)", key: "breadth_mm", type: "int", required: true, num: true, width: 75 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 55 },
        { label: "Prop ht (mm)", key: "prop_height_mm", type: "int", num: true, dropEmpty: true, width: 85 },
        provCol,
      ], {
        newRow: () => ({ id: `EH${m.extra_height_areas.length + 1}`, level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, breadth_mm: null, count: 1 }),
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

// ---------------------------------------------------------------------------------------------
// Reinforcement: the bar groups (what the bar bending schedule measures) and what the engine
// computed from them. Every length, count and weight shown here comes from the server
// (POST /bbs, or the takeoff); this page only edits the bar groups in the model.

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
    data = await api("POST", projectUrl("/bbs"));
    // A model not complete yet: nothing computed, and the problems to fix.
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
function showBars(filter = {}, focus = null) {
  state.barFilter = { member: null, level: null, dia: null, ...filter };
  state.rowFocus = focus;
  if (state.tab === "reinforcement") render();
  else go("reinforcement");
}

async function viewReinforcement() {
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
  const duplicate = (g) => insertAfter(g, { ...structuredClone(g), id: nextBarId(g.member), provenance: "USER_INPUT" });
  const otherDirection = (g) => {
    const along = g.from_member?.along;
    if (along !== "length" && along !== "breadth") return;
    const copy = structuredClone(g);
    copy.id = nextBarId(g.member);
    copy.from_member.along = along === "length" ? "breadth" : "length";
    copy.mark = directionMark(g.mark, copy.from_member.along);
    copy.provenance = "USER_INPUT";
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
      h("td", {}, h("span", { class: "prov" }, fmt(g.provenance))),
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
        num(i.total),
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

// ---------------------------------------------------------------------------------------------
// BOQ items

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
const wordList = (v) => {
  const words = v.split(/[\s,;]+/).filter(Boolean);
  return words.length ? words : null;
};
// What an item's "also" parts measure, e.g. "skirting vitrified".
const partsText = (i) => (i.also || []).map((p) => [p.calculator, p.finish, p.thickness_mm?.join("/"), p.tags?.join("/"), p.kinds?.join("/")].filter(Boolean).join(" ")).join("; ");

function viewBoq() {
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
  const itemLines = itemLinesPanel();
  return [
    panel(
      "BOQ items",
      h("p", { class: "hint" }, "Each item picks a calculator. Room calculators measure the rooms whose finish for that calculator equals the item's finish key; external_plaster and external_paint measure external faces (Walls tab) via Finish and Paint finish. Brickwork items select walls by material and thickness (e.g. 230 or 115, 75). Door/window items (openings) select opening types by tag (D1, D2) or kind (door, window) and give one line per type and level: in Sqm width × height (the shutter, with a frame width), in Nos the openings (or their leaves), in Rmt the frame length."),
      datalist("dl-finishes", allFinishes),
      editTable(m.boq_items, [
        { label: "BOQ no.", key: "code", required: true, width: 70 },
        { label: "Description", key: "description", required: true, width: 320 },
        { label: "Unit", key: "unit", type: "select", options: UNITS, required: true },
        { label: "Calculator", key: "calculator", type: "select", options: CALCULATORS, required: true },
        { label: "Finish key", key: "finish", list: "dl-finishes", width: 100 },
        { label: "Material", key: "material", width: 70 },
        { label: "Thickness (mm)", key: "thickness_mm", type: "intlist", width: 80 },
        { label: "Tags", key: "tags", parse: wordList, dropEmpty: true, width: 90, help: "Door/window items: opening type tags, e.g. D1, D2. Footing and column items: footing or column type tags, e.g. FA, C1; lintel items: opening type tags (empty: all)" },
        { label: "Kinds", key: "kinds", parse: (v) => wordList(v.toLowerCase()), dropEmpty: true, width: 90, help: `Door/window items: kinds of opening (${KINDS.join(", ")})` },
        { label: "Frame (mm)", key: "frame_mm", type: "int", num: true, dropEmpty: true, width: 60, help: "Door/window items in Sqm: measure the shutter inside a frame this wide" },
        { label: "Diameters (mm)", key: "diameters", type: "intlist", dropEmpty: true, width: 80, help: "Reinforcement items (MT or Kg): the bar diameters this item weighs from the bar bending schedule, e.g. 10, 12; empty: every diameter" },
        {
          label: "Same as",
          key: "same_as",
          type: "select",
          options: (row) => (m.boq_items || []).filter((i) => i !== row && i.code !== null).map((i) => [String(i.code), `${i.code} – ${(i.description ?? "").slice(0, 40)}`]),
          placeholder: "—",
          dropEmpty: true,
          width: 120,
          help: "Calculator same_as: this item measures the lines of that item again, line for line, in the same unit (a primer or putty under a paint, a ceiling paint over the ceiling plaster)",
        },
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
        { label: "Levels", key: "levels", parse: wordList, dropEmpty: true, width: 80, help: "Measure only these levels (e.g. FDN, PL for work up to plinth level); empty: every level. Extra and derived lines keep their own levels." },
        { label: "Also measures", type: "readonly", get: (i) => partsText(i), help: "Further calculators under this item (set in the model file)" },
        { label: "Extra lines", type: "readonly", get: (i) => (i.extra_lines?.length ? `${i.extra_lines.length} (below)` : "") },
        { label: "Derived lines", type: "readonly", get: (i) => (i.derived?.length ? `${i.derived.length} (below)` : "") },
        noteCol,
      ], {
        newRow: () => ({ code: null, description: null, unit: "Sqm", calculator: null, finish: null }),
        addLabel: "Add item",
        onChange: () => itemLines.refresh(),
        extra: addTypical,
      }),
    ),
    itemLines,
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
    {
      label: "Form",
      key: "form",
      type: "select",
      options: Object.entries(LINE_FORMS),
      placeholder: "Nos × L × B × H",
      dropEmpty: true,
      width: 120,
      help: "How the quantity follows from L, B and H. A frustum (the sloped part of a footing) is L × B at the bottom, top L × B at the top, H high; a circle form takes the diameter as L.",
    },
    mm("Top L (mm)", "top_length_mm"),
    mm("Top B (mm)", "top_breadth_mm"),
    ...(withLevel ? [{ label: "Group", key: "group", dropEmpty: true, width: 100, help: "A group of the item's lines (e.g. Footings): the item shows a total for each group" }] : []),
    { label: "Note", key: "note", dropEmpty: true, width: 160 },
  ];
}

// Lines whose L is the total of another item, or of one group of its lines (filling as the
// excavation less the concrete in it). The engine computes the quantity.
function derivedEditor(item) {
  item.derived = item.derived || [];
  const others = () => (state.model.boq_items || []).filter((i) => i !== item && i.code !== null).map((i) => [String(i.code), `${i.code} – ${(i.description ?? "").slice(0, 40)}`]);
  return editTable(item.derived, [
    { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 70 },
    { label: "Description", key: "description", required: true, width: 220 },
    { label: "From item", key: "from_item", type: "select", options: others, required: true, width: 160 },
    { label: "From group", key: "from_group", dropEmpty: true, width: 100, help: "One group of that item's lines; empty for its whole total" },
    { label: "Factor", key: "factor", num: true, width: 60, help: "The line's Nos: -1 to deduct, 0.25 for a share", parse: (v) => (v === "" ? null : /^-?\d+(\.\d+)?$/.test(v) ? Number(v) : v) },
    { label: "Thickness (mm)", key: "thickness_mm", type: "int", num: true, dropEmpty: true, width: 70, help: "The line's B, only where it changes the unit: an item in Sqm into this item's Cum (a sub-base under the flooring), or one in Rmt into Sqm" },
    { label: "Group", key: "group", dropEmpty: true, width: 90 },
    { label: "Note", key: "note", dropEmpty: true, width: 140 },
  ], {
    newRow: () => ({ level: state.model.levels?.[0]?.id ?? null, description: null, from_item: null, factor: 1 }),
    addLabel: "Add derived line",
    empty: "No derived lines for this item.",
  });
}

function linesEditor(owner, key, withLevel, empty) {
  owner[key] = owner[key] || [];
  return editTable(owner[key], lineCols(withLevel), {
    newRow: () => ({ ...(withLevel ? { level: state.model.levels?.[0]?.id ?? null } : {}), description: null, nos: 1 }),
    addLabel: "Add line",
    empty,
  });
}

function syncPickerOptions(pick, list, labelOf) {
  const prev = pick.value;
  setChildren(pick, list.map((row, i) => h("option", { value: i }, labelOf(row, i))));
  if (prev !== "" && Number(prev) < list.length) pick.value = prev;
  else if (list.length) pick.value = "0";
}

function itemLinesPanel() {
  const box = h("div");
  const pick = h("select");
  let shownOwner;
  const draw = () => {
    const items = state.model.boq_items || [];
    const item = items[Number(pick.value)] || null;
    shownOwner = item;
    setChildren(
      box,
      ...(item
        ? [linesEditor(item, "extra_lines", true, "No extra lines for this item."), h("h4", {}, "Derived lines"), derivedEditor(item)]
        : [h("p", { class: "muted" }, "Add a BOQ item first.")]),
    );
  };
  const refresh = () => {
    const items = state.model.boq_items || [];
    syncPickerOptions(pick, items, (it) => `${it.code ?? "?"} – ${(it.description ?? "").slice(0, 70)}${it.extra_lines?.length ? ` (${it.extra_lines.length})` : ""}`);
    const current = items[Number(pick.value)] || null;
    if (current !== shownOwner || !items.length) draw();
  };
  pick.addEventListener("change", draw);
  refresh();
  const root = panel(
    "Extra measurement lines",
    h("p", { class: "hint" }, "Lines added to an item as written. Quantity = Nos × each dimension given: L × B for Sqm, L × B × H for Cum, L alone for Rmt, none for Nos, unless the line's form says otherwise (2(L+B) × H for the sides of a column, a frustum for a sloped footing, ...). A manual item is measured only by these lines. Use a negative Nos for a deduction. Derived lines take another item's total as L: a derived item is measured only by them."),
    field("BOQ item", pick),
    box,
  );
  root.refresh = refresh;
  return root;
}

function roomLinesPanel() {
  const box = h("div");
  const pick = h("select");
  const calc = h("select", {}, ROOM_CALCULATORS.map((c) => h("option", { value: c }, c.replace("_", " "))));
  let shownOwner;
  let shownCalc;
  const draw = () => {
    const rooms = state.model.rooms || [];
    const room = rooms[Number(pick.value)] || null;
    shownOwner = room;
    shownCalc = calc.value;
    if (!room) return setChildren(box, h("p", { class: "muted" }, "Add a room first."));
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
    setChildren(box, table);
  };
  const refresh = () => {
    const rooms = state.model.rooms || [];
    syncPickerOptions(pick, rooms, (r) => `${r.id} – ${r.name ?? ""}`);
    const current = rooms[Number(pick.value)] || null;
    if (current !== shownOwner || calc.value !== shownCalc || !rooms.length) draw();
  };
  pick.addEventListener("change", draw);
  calc.addEventListener("change", draw);
  refresh();
  const root = panel(
    "Extra lines for a room",
    h("p", { class: "hint" }, "Added where that calculator measures the room, only if the room has a finish for it. Nos is the total for the whole row of rooms (it is not multiplied by Count). Quantity = Nos × each dimension given; use a negative Nos for a deduction."),
    h("div", { class: "row" }, field("Room", pick), field("Calculator", calc)),
    box,
  );
  root.refresh = refresh;
  return root;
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
      setChildren(out, h("p", { class: "err" }, e.message), sheets ? h("button", { onclick: () => read(null) }, "Read every sheet") : null);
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
  const seq = renderSeq;
  const out = h("div");
  const pre = h("div");
  // The takeoff shown is of the model as saved: an edit not saved yet is saved first, and every
  // save drops the takeoff of the model before it (modelChanged), so it is measured again.
  await flush();
  await evidence();
  if (seq !== renderSeq) return null; // another tab was asked for meanwhile
  let runs = 0;
  const run = async () => {
    const mine = ++runs;
    out.replaceChildren(h("p", { class: "muted" }, "Running…"));
    try {
      const r = await takeoffNow();
      if (mine !== runs || seq !== renderSeq) return; // a later run, or another tab, has the page
      out.replaceChildren(...resultView(r));
    } catch (e) {
      if (mine !== runs || seq !== renderSeq) return;
      state.result = null;
      const problems = e.detail?.problems || [];
      out.replaceChildren(panel("The takeoff cannot run yet", h("p", { class: "err" }, e.message), problems.length ? h("ul", { class: "issues" }, problems.map((p) => h("li", {}, p))) : null));
    }
  };
  // A save made while this tab shows (the Copilot's changes, another window) measures again.
  state.afterSave = run;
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
  const download = () => fetchFile(`/export.xlsx${exportProfileQuery()}`, "measurement.xlsx");
  // What the check before issue finds, counted by the server (the Check tab's findings): the
  // same answer the next-step guide shows.
  const exportCheck = async () => {
    await flush();
    let p;
    try {
      p = await api("GET", projectUrl("/preflight"));
    } catch (e) {
      return toastError(e.message);
    }
    state.readiness = p;
    renderProjectGuide();
    const c = p.counts || {};
    const title = p.issue_ready ? "Ready to issue" : p.ready ? "Can be exported, but not ready to issue yet" : "Not ready to issue";
    const facts = [
      c.lines ? `${c.VERIFIED || 0} of ${c.lines} line(s) verified by a reviewer` : "No line is measured yet",
      p.ruleset ? `rule set ${p.ruleset.ref}: ${p.ruleset.status.replace("_", " ")}` : null,
      c.seen ? `${c.seen} finding(s) set aside on the Check tab` : null,
    ].filter(Boolean);
    pre.replaceChildren(panel(
      title,
      h("p", { class: "notes" }, `${facts.join(" · ")}.`),
      p.blocking.length ? [h("h3", { class: "err" }, "Must be fixed"), h("ul", { class: "issues" }, p.blocking.map((b) => h("li", {}, b)))] : null,
      p.warnings.length ? [h("h3", {}, "Check before issuing"), h("ul", { class: "issues" }, p.warnings.map((w) => h("li", {}, w)))] : null,
      h("div", { class: "row" },
        h("button", { class: p.ready ? "primary" : null, onclick: () => { pre.replaceChildren(); download(); }, disabled: !c.lines }, p.ready ? "Download Excel" : "Download anyway (marked as draft lines)"),
        h("button", { onclick: () => go("check") }, "Open the full check"),
        h("button", { onclick: () => pre.replaceChildren() }, "Close")),
    ));
  };
  if (state.result) out.append(...resultView(state.result));
  else run();
  return [
    panel(
      "Takeoff",
      h("p", { class: "hint" }, "Quantities are computed by the takeoff engine from the model as saved, using the rule set; they are measured again after every change. Lines marked NEEDS REVIEW or MISSING INFO say why; MISSING INFO lines are left out of the totals until the input is given. Tick lines you have checked against the drawing and verify them; a verification lapses if the line changes."),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: run }, "Run takeoff"), profilePicker(), h("button", { onclick: exportCheck }, "Export Excel…"), h("button", { onclick: () => fetchFile("/markup.pdf", "markup.pdf"), title: "The drawings with every room, wall and opening read from them outlined and labelled with the Refs of the lines that use it" }, "Marked-up drawing (PDF)"), h("a", { class: "button", href: projectUrl("/model.yaml") }, "Download model.yaml")),
      failed,
    ),
    pre,
    out,
  ];
}

async function verifyLines(fingerprints, verified) {
  if (!fingerprints.length) return toast("Tick the lines first.");
  try {
    await api("POST", projectUrl("/review"), { fingerprints, verified });
    state.selected.clear();
    await takeoffNow();
    refreshReadiness();
    render();
  } catch (e) {
    toastError(e.message);
  }
}

// The lines the Takeoff tab lists (state.takeoffFilter.show). "Not verified" counts as the check
// before issue does: a line with a quantity that no reviewer verified.
const TAKEOFF_SHOWS = {
  all: ["Every line", () => true],
  attention: ["To look at (MISSING INFO, NEEDS REVIEW, UNSUPPORTED)", (ln) => ["MISSING_INFO", "NEEDS_REVIEW", "UNSUPPORTED"].includes(ln.status)],
  unverified: ["Not verified", (ln) => ln.status !== "VERIFIED" && ln.quantity !== null],
  MISSING_INFO: ["MISSING INFO", (ln) => ln.status === "MISSING_INFO"],
  NEEDS_REVIEW: ["NEEDS REVIEW", (ln) => ln.status === "NEEDS_REVIEW"],
  VERIFIED: ["VERIFIED", (ln) => ln.status === "VERIFIED"],
};

function resultView(r) {
  const f = state.takeoffFilter;
  const body = h("tbody");
  const count = h("span", { class: "muted takeoff-count" });
  const issuesBox = h("div");
  const verifiable = (ln) => ["CALCULATED", "NEEDS_REVIEW"].includes(ln.status) && ln.quantity !== null;
  const allLines = r.items.flatMap((item) => item.lines);
  const words = () => f.text.trim().toLowerCase();
  const itemShown = (item) => !words() || `${item.code} ${item.description}`.toLowerCase().includes(words());
  const lineShown = () => (TAKEOFF_SHOWS[f.show] || TAKEOFF_SHOWS.all)[1];

  const lineRow = (ln) => h(
    "tr",
    { class: state.lineFocus?.has(ln.id) ? "focus" : null },
    h("td", {}, allowed("project.verify") && (verifiable(ln) || ln.status === "VERIFIED")
      ? h("input", { type: "checkbox", checked: state.selected.has(ln.fingerprint), onchange: (e) => (e.target.checked ? state.selected.add(ln.fingerprint) : state.selected.delete(ln.fingerprint)) })
      : null),
    h("td", {}, ln.level),
    h("td", {}, ln.sources.some((src) => state.evidence?.[src])
      ? h("a", { title: "Show what it was measured from on the drawing", onclick: () => showOnDrawing(ln.sources.filter((src) => state.evidence?.[src])) }, ln.description || ln.location)
      : ln.description || h("span", { class: "muted" }, ln.location),
      LINE_FORMS[ln.form] ? h("span", { class: "prov" }, ` · ${LINE_FORMS[ln.form]}`) : null,
      ln.derived_from ? h("span", { class: "prov" }, ` · L = total of item ${ln.derived_from.item}${ln.derived_from.group ? ` (${ln.derived_from.group})` : ""}`) : null),
    ...[ln.nos, ln.length_m, ln.breadth_m, ln.height_m, ln.quantity].map((v) => h("td", { class: "num" }, fmt(v))),
    h("td", { class: "nowrap" }, badge(ln.status), ln.verified_by ? h("span", { class: "prov", title: "Verified by" }, ` ${ln.verified_by}`) : null),
    h("td", { class: "nowrap" }, ln.sources.some((src) => state.evidence?.[src]) ? h("button", { class: "small", title: "Show on the drawing", onclick: () => showOnDrawing(ln.sources) }, "◎") : null,
      ln.bar_dia_mm !== null && ln.bar_dia_mm !== undefined ? [" ", h("button", { class: "small", title: "The bar groups this line weighs, in the Reinforcement tab", onclick: () => showBars({ level: ln.level, dia: ln.bar_dia_mm }) }, "Bars")] : null),
    h("td", { class: "notes" }, ln.notes.join(" ")),
  );

  // The items and lines are drawn again in place when a filter changes or an item opens: the
  // filter keeps the focus while typing.
  const drawBody = () => {
    const rows = [];
    let items = 0;
    let lines = 0;
    for (const item of r.items) {
      if (!itemShown(item)) continue;
      const shown = item.lines.filter(lineShown());
      if (f.show !== "all" && !shown.length) continue;
      items++;
      lines += shown.length;
      const code = String(item.code);
      const open = state.openItems.has(code);
      const verifiedCount = item.lines.filter((ln) => ln.status === "VERIFIED").length;
      rows.push(h(
        "tr",
        { class: `clickable${state.itemFocus === code ? " focus" : ""}`, "data-item": code, onclick: () => { open ? state.openItems.delete(code) : state.openItems.add(code); drawBody(); } },
        h("td", {}, open ? "▾ " : "▸ ", item.code),
        h("td", {}, item.description),
        h("td", {}, item.unit),
        h("td", { class: "num total" }, item.total),
        h("td", {}, Object.entries(item.level_totals).map(([k, v]) => `${k}: ${v}`).join("  ")),
        h("td", { class: "nowrap" }, badge(item.status), h("span", { class: "prov" }, ` ${verifiedCount}/${item.lines.length} verified`)),
      ));
      if (!open) continue;
      rows.push(h("tr", { class: "sub" }, h("td", { colspan: 6 },
        f.show !== "all" ? h("p", { class: "notes" }, `${shown.length} of ${item.lines.length} line(s) shown: ${TAKEOFF_SHOWS[f.show][0]}.`) : null,
        h("table", {}, h("thead", {}, h("tr", {}, ["", "Level", "Description", "Nos", "L", "B", "H", "Qty", "Status", "", "Notes"].map((t) => h("th", { class: ["Nos", "L", "B", "H", "Qty"].includes(t) ? "num" : null }, t)))), h("tbody", {}, shown.map(lineRow))),
        allowed("project.verify") && h("div", { class: "row", style: "margin-top:6px" },
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => state.selected.has(ln.fingerprint)).map((ln) => ln.fingerprint), true) }, "Verify ticked"),
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => ln.status === "CALCULATED" && ln.quantity !== null).map((ln) => ln.fingerprint), true) }, "Verify all CALCULATED lines"),
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => state.selected.has(ln.fingerprint) && ln.status === "VERIFIED").map((ln) => ln.fingerprint), false) }, "Remove verification of ticked")),
      )));
    }
    if (!rows.length) rows.push(h("tr", {}, h("td", { colspan: 6, class: "muted" }, "No item has lines that match the filter.")));
    setChildren(body, rows);
    const filtered = f.show !== "all" || words();
    count.textContent = filtered ? `Showing ${items} of ${r.items.length} item(s)${f.show !== "all" ? `, ${lines} of ${allLines.length} line(s)` : ""}.` : "";
    drawIssues();
  };

  // The takeoff's issues, with where each points (as the Check tab's findings): an item's lines,
  // an entry's row. Filtered by words, those about other items only are left out.
  const issueItems = (i) => [...new Set(i.entities.filter((e) => e.startsWith("boq:")).map((e) => e.slice(4)))]
    .filter((code) => r.items.some((it) => String(it.code) === code));
  const drawIssues = () => {
    const all = ["ERROR", "WARNING", "INFO"].flatMap((sev) => r.issues.filter((i) => i.severity === sev));
    const shown = words()
      ? all.filter((i) => {
        const codes = issueItems(i);
        return !codes.length || codes.some((code) => itemShown(r.items.find((it) => String(it.code) === code)));
      })
      : all;
    setChildren(issuesBox, panel(
      `Issues (${r.issues.length})`,
      shown.length < all.length ? h("p", { class: "notes" }, `${all.length - shown.length} issue(s) about other items are not shown (Item filter).`) : null,
      shown.length
        ? table(["", "Code", "Message", ""], shown.map((i) => h(
          "tr",
          { "data-code": i.code },
          h("td", {}, badge(i.severity)),
          h("td", {}, i.code),
          h("td", {}, i.message),
          h("td", { class: "nowrap" }, h("div", { class: "row" }, jumpButtons({
            items: issueItems(i),
            targets: i.entities.filter((e) => !e.startsWith("boq:")),
            tab: i.code === "RULESET_UNCONFIRMED" ? "project" : null,
          }))),
        )))
        : h("p", { class: "muted" }, "No issues."),
    ));
  };

  const counted = (key) => allLines.filter(TAKEOFF_SHOWS[key][1]).length;
  const show = h(
    "select",
    {
      "aria-label": "Lines to show",
      onchange: () => {
        f.show = show.value;
        // The items with lines of the kind asked for are opened, to show those lines.
        if (f.show !== "all") for (const item of r.items) if (item.lines.some(TAKEOFF_SHOWS[f.show][1])) state.openItems.add(String(item.code));
        drawBody();
      },
    },
    Object.entries(TAKEOFF_SHOWS).map(([key, [label]]) => h("option", { value: key, selected: key === f.show }, key === "all" ? `${label} (${allLines.length})` : `${label} (${counted(key)})`)),
  );
  const text = h("input", {
    type: "search",
    "aria-label": "Items to show",
    placeholder: "BOQ no. or words of the description",
    value: f.text,
    style: "width:260px",
    oninput: () => {
      f.text = text.value;
      drawBody();
    },
  });
  const clear = h("button", { class: "small", type: "button", onclick: () => { f.show = "all"; f.text = ""; show.value = "all"; text.value = ""; drawBody(); } }, "Show everything");
  drawBody();

  if (state.lineFocus || state.itemFocus) {
    // Lines or an item asked for (from the drawing, the Check tab, an issue): shown, then forgotten.
    setTimeout(() => {
      document.querySelector("#main tr.focus")?.scrollIntoView({ block: "center" });
      state.lineFocus = null;
      state.itemFocus = null;
    }, 0);
  }
  return [
    panel(
      "Abstract",
      h("p", { class: "notes" }, `Engine ${r.engine_version} · rule set ${r.ruleset.ref} `, badge(r.ruleset.status === "CONFIRMED" ? "CALCULATED" : "NEEDS_REVIEW"), ` ${r.ruleset.status}`),
      r.verifications_lapsed ? h("p", { class: "err" }, `${r.verifications_lapsed} earlier verification(s) no longer match: those lines changed since they were checked.`) : null,
      h("div", { class: "row takeoff-filter" }, field("Show", show), field("Item", text), clear, count),
      h("table", {}, h("thead", {}, h("tr", {}, ["BOQ no.", "Description", "Unit", "Quantity", "By level", "Status"].map((t) => h("th", { class: t === "Quantity" ? "num" : null }, t)))), body),
    ),
    r.bbs ? barSchedulePanel(r) : null,
    issuesBox,
  ].filter(Boolean); // spread into replaceChildren(), which would write a null as "null"
}

// The bar bending schedule's totals and the steel abstract, as the takeoff computed them.
function barSchedulePanel(r) {
  const num = (v) => h("td", { class: "num" }, fmt(v));
  const steel = r.steel;
  return panel(
    "Bar bending schedule",
    h("p", { class: "notes" }, `${r.bbs.lines.length} bar group(s). `, h("a", { onclick: () => showBars() }, "Open the Reinforcement tab")),
    table(["Dia (mm)", "Total (m)", "kg", "MT", "Billed kg", "Difference kg", "Status"], r.bbs.totals.map((t) => {
      const d = steel?.diameters.find((x) => x.dia_mm === t.dia_mm);
      return h(
        "tr",
        { class: "clickable", title: "List these bars in the Reinforcement tab", onclick: () => showBars({ dia: t.dia_mm }) },
        h("td", {}, t.dia_mm),
        num(t.total_m),
        num(t.kg),
        num(t.mt),
        num(d?.billed_kg),
        num(d?.difference_kg),
        h("td", {}, badge(t.status)),
      );
    }), { num: ["Total (m)", "kg", "MT", "Billed kg", "Difference kg"] }),
    steel
      ? h("p", { class: "notes" }, `Steel abstract: the schedule weighs ${steel.bbs_kg} kg (${steel.bbs_mt} MT); the steel items' lines bill ${steel.billed_kg} kg, their totals ${steel.billed_mt} MT.`)
      : h("p", { class: "notes" }, "No steel item bills these bars."),
  );
}

// ---------------------------------------------------------------------------------------------
// The check before issue: findings by BuildMetric's own checks (free, nothing sent) and, when a
// person asks, the AI's doubts. A finding changes nothing: it says where to look.

const CHECK_LEVELS = {
  block: ["Must be fixed", "s-ERROR", "Lines are left out of the totals, or the takeoff cannot run, until these are fixed. They cannot be set aside."],
  check: ["Check before issuing", "s-WARNING", "Look at each: fix it where it points, or set it aside with a note if it is right as it is."],
  info: ["For information", "s-INFO", "Nothing needs doing; worth a look before issuing."],
};
const DOUBT_WORDS = {
  checked: ["AI · checked", "s-CALCULATED", "The AI doubts it, and BuildMetric's own data (the item's words, the drawing's text) says the same."],
  read_once: ["AI · read once", "s-WARNING", "Only the AI doubts it; nothing BuildMetric holds confirms it."],
};

async function viewCheck() {
  const seq = renderSeq;
  const head = h("div");
  const ai = h("div");
  const list = h("div");
  const root = h("div", {}, head, ai, list);
  let view = await api("GET", projectUrl("/check"));
  if (seq !== renderSeq) return;
  await evidence();
  let plan = null;
  let shown = "";
  let shownHead = "";
  let shownAi = "";

  const act = async (method, path, body) => {
    try {
      await flush();
      view = await api(method, projectUrl(path), body);
      draw();
      refreshReadiness(); // the next-step guide counts what is set aside, as this tab does
      return view;
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };

  const drawHead = () => {
    const c = view.counts;
    const now = JSON.stringify([view.ready, c]);
    if (now === shownHead) return;
    shownHead = now;
    setChildren(head, panel(
      "Check before issue",
      h("p", { class: "hint" }, "BuildMetric's own checks run each time this tab opens: the takeoff's lines and issues, the drawings against the model, values that look like a slip of the keyboard, the BOQ's own words. They cost nothing and send nothing. The AI can also look at what only reading words and pictures can (below). A finding changes nothing: fix it where it points, or set it aside with a note."),
      h("p", {},
        view.ready ? h("span", { class: "badge s-CALCULATED" }, "Nothing must be fixed") : h("span", { class: "badge s-ERROR" }, `${c.block} must be fixed`),
        ` ${c.check} to check, ${c.info} for information${c.seen ? `, ${c.seen} set aside` : ""}. `,
        view.ready ? "Verify the lines and confirm the rule set before you issue the workbook." : "Lines are left out of the totals until these are fixed."),
      h("div", { class: "row" },
        h("button", { onclick: async () => { plan = null; shownAi = ""; await act("GET", "/check"); } }, "Check again"),
        h("button", { onclick: () => go("takeoff") }, "Takeoff and export")),
    ));
  };

  const drawAi = () => {
    const a = view.ai;
    const run = a.run;
    const now = JSON.stringify([
      a.enabled,
      Boolean(a.consent),
      a.live,
      a.requests_last_day,
      run?.id,
      run?.status,
      run?.message,
      run?.resume_at,
      run?.steps?.map((x) => [x.id, x.status, x.message, x.look]),
      plan,
    ]);
    if (now === shownAi) return;
    shownAi = now;
    if (!a.enabled) return setChildren(ai, panel("Check with AI", h("p", { class: "muted" }, AI_OFF)));
    if (!a.consent) return setChildren(ai, panel("Check with AI", aiBlocked() || h("p", { class: "muted" }, "AI is not allowed for this project. ", h("a", { onclick: () => go("prepare") }, "Allow it on the Prepare tab"), ".")));
    if (a.blocked) return setChildren(ai, panel("Check with AI", clientDataBlocked()));
    const may = allowed("project.ai");
    if (a.live) {
      const done = run.steps.filter((x) => !["todo", "running"].includes(x.status)).length;
      return setChildren(ai, panel(
        `AI check: ${RUN_WORDS[run.status].toLowerCase()}, ${done} of ${run.steps.length} step(s)`,
        run.message ? h("p", { class: "warn" }, run.message) : null,
        run.resume_at ? h("p", {}, `It goes on by itself after ${new Date(run.resume_at).toLocaleString()}, while BuildMetric runs.`) : h("p", { class: "hint" }, "You can close this page; the check goes on while BuildMetric runs. Its doubts appear below as they come."),
        h("progress", { max: run.steps.length, value: done, style: "width:100%" }),
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { onclick: () => act("POST", "/ai/stop"), disabled: !may }, "Stop"),
          run.status === "waiting" ? h("button", { onclick: () => act("POST", "/check/ai/resume"), disabled: !may }, "Try again now") : null),
      ));
    }
    const last = run
      ? h("p", { class: "notes" },
        `Last AI check: ${RUN_WORDS[run.status].toLowerCase()}, ${new Date(run.started).toLocaleString()}${run.by ? ` by ${run.by}` : ""}, model ${run.model}. `,
        run.message ? h("span", { class: "warn" }, run.message) : null,
        ["stopped", "failed", "queued", "running", "waiting"].includes(run.status) || run.steps.some((x) => x.status === "failed")
          ? h("button", { class: "small", onclick: () => act("POST", "/check/ai/resume"), disabled: !may }, "Go on with it")
          : null)
      : null;
    const start = async (e) => {
      e.target.disabled = true;
      if (!(await act("POST", "/check/ai"))) e.target.disabled = false;
      plan = null;
      shownAi = "";
    };
    const steps = (p) => h("div", { class: "table-wrap", style: "max-height:30vh" }, table(
      ["What is checked", "Questions", "What is sent"],
      p.steps.map((x) => h("tr", {},
        h("td", {}, x.title),
        h("td", { class: "num" }, x.questions),
        h("td", {}, x.sends || h("span", { class: "muted" }, x.message || "nothing"), x.look === "needed" ? h("div", {}, h("a", { onclick: () => go("prepare") }, "Look at the scan on the Prepare tab")) : null))),
      { num: ["Questions"] },
    ));
    const body = plan
      ? [
        h("p", {}, `${plan.questions} question(s) to the AI at most; questions answered before (by preparing, or an earlier check) are not sent again. Sent for this project in the last 24 hours: ${a.requests_last_day}.`),
        h("p", { class: "hint" }, "Sent with the project's consent: the BOQ items' numbers, units, descriptions, calculators and the quantities and line statuses BuildMetric computed; the words of the general notes; parts of applied plans with the names and tags no text on them confirms. Never rates, amounts, or a page with rate and amount columns."),
        plan.steps.length ? steps(plan) : null,
        h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: start, disabled: !may || !plan.questions }, "Check with AI")),
      ]
      : h("p", { class: "muted" }, "Looking at what there is to check… (nothing is sent)");
    setChildren(ai, panel("Check with AI", last, body));
    if (!plan) {
      const asked = view;
      api("GET", projectUrl("/check/plan")).then((r) => {
        plan = r;
        if (asked === view && seq === renderSeq) drawAi();
      }).catch((e) => setChildren(ai, panel("Check with AI", h("p", { class: "err" }, e.message))));
    }
  };

  const seen = async (findings, yes) => {
    let note = null;
    if (yes) {
      note = await ask(`Set aside ${findings.length} finding(s)? Why are they right as they are (optional)?`, { yes: "Set aside", input: { label: "Why they are right as they are", placeholder: "optional" } });
      if (note === null) return;
    }
    await act("PUT", "/check/seen", { keys: findings.map((f) => f.key), seen: yes, note });
  };

  const crop = (f) => {
    const size = view.pages[f.drawing];
    if (!size || !f.boxes.length) return null;
    const pad = f.boxes.length > 1 ? 10 : 25;
    const x0 = Math.max(0, Math.min(...f.boxes.map((b) => b[0])) - pad);
    const y0 = Math.max(0, Math.min(...f.boxes.map((b) => b[1])) - pad);
    const x1 = Math.min(size[0], Math.max(...f.boxes.map((b) => b[2])) + pad);
    const y1 = Math.min(size[1], Math.max(...f.boxes.map((b) => b[3])) + pad);
    return s(
      "svg",
      { class: "ai-crop", viewBox: `${x0} ${y0} ${x1 - x0} ${y1 - y0}`, role: "img", "aria-label": "Where on the drawing" },
      s("image", { href: projectUrl(`/drawings/${encodeURIComponent(f.drawing)}/page.png`), x: 0, y: 0, width: size[0], height: size[1] }),
      f.boxes.map((b) => s("rect", { class: "ov-highlight", x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1] })),
    );
  };
  const askCopilotFinding = (f) => {
    const about = f.items?.length ? ` (BOQ item(s) ${f.items.join(", ")})` : "";
    const reason = f.reasons?.length ? ` — ${f.reasons[0]}` : "";
    const q = `How should I resolve this check finding${about}: "${f.text}"${reason}?`;
    copilot.cid = null;
    copilot.open = true;
    copilot.notice = null;
    renderCopilot();
    if (!copilot.sending) askCopilot(q);
  };
  // A fix done by code on this click (the server checks it is still offered, then checks again).
  const fix = async (f, x) => {
    if (x.action === "open_ruleset") {
      go("project");
      scrollWhenShown("ruleset-panel");
      return;
    }
    try {
      await flush();
      const r = await api("POST", projectUrl("/check/fix"), { key: f.key, action: x.action, value: x.value });
      await reloadProject();
      view = r;
      draw();
    } catch (e) {
      if (e.status === 409 && x.action === "apply_drawing" && f.drawing) {
        toast(`${e.message}\n\nOpening the drawing: apply it there.`);
        go("drawings", f.drawing);
      } else {
        toastError(e.message);
      }
    }
  };
  const fixButtons = (f) => (f.fixes || []).filter((x) => allowed(x.action === "open_ruleset" ? "project.confirm" : "project.edit")).map((x) =>
    h("button", { class: "small primary", "data-fix": x.action, title: x.action === "switch_calculator" ? "Its lines stay to be reviewed (a review note) until you clear it" : null, onclick: () => fix(f, x) }, x.label));
  const jumps = (f) => {
    const out = [...fixButtons(f), ...jumpButtons(f)];
    if (view.ai.enabled && view.ai.consent && allowed("project.ai") && f.severity !== "info") {
      out.push(h("button", { class: "small", title: "Ask Copilot how to resolve this finding (uses 1 AI request)", onclick: () => askCopilotFinding(f) }, "Ask Copilot"));
    }
    return out;
  };
  const source = (f) => {
    if (f.source !== "ai") return h("span", { class: "badge s-INFO", title: "Found by BuildMetric's own checks" }, "BuildMetric");
    const [label, cls, help] = DOUBT_WORDS[f.verdict] || DOUBT_WORDS.read_once;
    return h("span", { class: `badge ${cls}`, title: help }, label);
  };
  // A column of pictures only where a finding of the table has a place on a drawing.
  const findings = (found, setAside, attrs = {}) => {
    const pictures = found.some((f) => f.drawing && f.boxes.length && view.pages[f.drawing]);
    return table(pictures ? ["", "Finding", ""] : ["Finding", ""], found.map((f) => row(f, setAside, pictures)), attrs);
  };
  const row = (f, setAside, pictures) => h(
    "tr",
    { "data-key": f.key, "data-code": f.code },
    pictures ? h("td", { class: "ai-crop-cell" }, crop(f)) : null,
    h("td", {},
      source(f), " ", h("strong", {}, f.text),
      f.reasons.length ? h("ul", { class: "issues notes" }, f.reasons.map((r) => h("li", {}, r))) : null,
      f.seen ? h("div", { class: "notes" }, `Set aside${f.seen.by ? ` by ${f.seen.by}` : ""}, ${new Date(f.seen.at).toLocaleString()}${f.seen.note ? `: ${f.seen.note}` : "."}`) : null,
      f.stale ? h("div", { class: "warn" }, `No longer fits: ${f.stale}.`) : null),
    h("td", { class: "nowrap" }, h("div", { class: "row" },
      jumps(f),
      setAside && f.severity !== "block" && allowed("project.verify")
        ? h("button", { class: "small", onclick: () => seen([f], !f.seen) }, f.seen ? "Bring back" : "Set aside…")
        : null)),
  );

  const drawList = () => {
    const now = JSON.stringify([Boolean(view.ai.enabled), Boolean(view.ai.consent), view.findings.map((f) => [f.key, Boolean(f.seen)]), view.no_longer.map((f) => f.key), view.checked, view.not_checked]);
    if (now === shown) return;
    shown = now;
    const open = view.findings.filter((f) => !f.seen);
    const aside = view.findings.filter((f) => f.seen);
    const groups = Object.entries(CHECK_LEVELS).map(([level, [label, cls, help]]) => {
      const found = open.filter((f) => f.severity === level);
      if (!found.length) return null;
      const free = found.filter((f) => f.severity !== "block");
      return [
        h("h3", {}, h("span", { class: `badge ${cls}` }, label), ` ${found.length}`),
        h("p", { class: "hint" }, help),
        h("div", { class: "table-wrap", style: "max-height:none" }, findings(found, true, { class: "ai-proposals check-findings" })),
        level === "info" && free.length > 1 && allowed("project.verify")
          ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: () => seen(free, true) }, `Set aside all ${free.length}…`))
          : null,
      ];
    });
    setChildren(
      list,
      panel(`Findings: ${open.length}`, open.length ? groups : h("p", { class: "muted" }, "Nothing found by the checks below. That is not a verification: what was not checked is listed too.")),
      aside.length ? panel(null, h("details", {}, h("summary", {}, `Set aside (${aside.length})`), h("div", { class: "table-wrap" }, findings(aside, true, { class: "ai-proposals" })))) : null,
      view.no_longer.length ? panel(null, h("details", {}, h("summary", {}, `AI doubts that no longer fit (${view.no_longer.length})`), h("div", { class: "table-wrap" }, findings(view.no_longer, false, { class: "ai-proposals" })))) : null,
      panel("What was checked", h("ul", { class: "issues" }, view.checked.map((x) => h("li", {}, x)))),
      view.not_checked.length ? panel("What was not checked", h("ul", { class: "issues" }, view.not_checked.map((x) => h("li", { class: "warn" }, x)))) : null,
    );
  };

  const draw = () => {
    if (seq !== renderSeq) return;
    drawHead();
    drawAi();
    drawList();
  };
  draw();

  // While the AI's check goes on, it is asked for every two seconds, as long as this tab shows.
  const poll = async () => {
    if (seq !== renderSeq) return;
    if (view.ai.live) {
      try {
        const was = view.ai.live;
        view = await api("GET", projectUrl("/check"));
        if (seq !== renderSeq) return;
        if (was && !view.ai.live) { plan = null; shownAi = ""; }
        draw();
      } catch {
        // The next one may answer.
      }
    }
    setTimeout(poll, 2000);
  };
  setTimeout(poll, 1000);
  return root;
}

// ---------------------------------------------------------------------------------------------
// History and audit

// What was done, newest first; who did it when it was done signed in (`by`).
function activityTable(audit, height) {
  const by = audit.some((a) => a.by);
  return h("div", { class: "table-wrap", style: `max-height:${height}` }, table(
    ["When", "Action", ...(by ? ["By"] : []), "Details"],
    audit.map((a) => h(
      "tr",
      {},
      h("td", { class: "nowrap" }, new Date(a.time).toLocaleString()),
      h("td", {}, a.action),
      by ? h("td", {}, a.by || "") : null,
      h("td", { class: "notes" }, a.detail.join("; ")),
    )),
  ));
}

async function viewHistory() {
  await flush();
  const [versions, audit] = await Promise.all([api("GET", projectUrl("/history")), api("GET", projectUrl("/audit"))]);
  const restore = async (v) => {
    if (!(await ask(`Restore the model as it was at ${new Date(v.time).toLocaleString()} (${v.reason})? The current model is kept as a version too.`, { yes: "Restore", danger: true }))) return;
    const r = await api("POST", projectUrl(`/history/${encodeURIComponent(v.id)}/restore`));
    state.model = r.model;
    state.problems = r.problems;
    state.evidence = null;
    modelChanged();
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
      activityTable(audit, "50vh"),
    ),
  ];
}

// ---------------------------------------------------------------------------------------------
// Estimates of several blocks: each block is a project, measured by its own takeoff (with its
// own verified lines); the server adds up the blocks' item totals. Nothing is computed here.

const projectHash = (pid, tab = "project") => `#/p/${encodeURIComponent(pid)}/${tab}`;

// Readiness of an estimate's blocks: AI allowed, drawings, the check by code, the consultant and
// what its memory proposes, the AI runs. Runs for every block go one after another on the one
// worker (8 requests a minute in all), and a question asked for one block is not sent again for
// another. Proposals are decided on each block's own Prepare tab.
async function viewReadiness() {
  const seq = renderSeq;
  let view = await api("GET", estimateUrl("/ai"));
  if (seq !== renderSeq) return;
  const root = h("div");
  const notice = h("div");
  const planBox = h("div");
  const may = allowed("estimate.edit");
  const act = async (method, path, body) => {
    try {
      await saveEstimate();
      view = await api(method, estimateUrl(path), body);
      draw();
      return view;
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };
  const start = async (purpose) => {
    setChildren(planBox);
    const r = await act("POST", `/ai/${purpose}`);
    if (!r) return;
    const skipped = Object.entries(r.skipped);
    setChildren(
      notice,
      h("p", { class: "notice" }, r.started.length ? `Started for block(s) ${r.started.join(", ")}: one after another, at most 8 requests a minute in all. A question already answered for another block is answered from that, not sent again. Decide each block's proposals on its Prepare tab.` : "Nothing started."),
      skipped.length ? h("ul", { class: "issues" }, skipped.map(([b, why]) => h("li", { class: "warn" }, `Block ${b}: ${why.replace(/\.$/, "")}.`))) : null,
    );
    poll();
  };
  const showPlan = async (purpose) => {
    setChildren(planBox, h("p", { class: "muted" }, "Looking at the drawings… (nothing is sent)"));
    try {
      const plan = await api("GET", estimateUrl(`/ai/plan?purpose=${purpose}`));
      setChildren(
        planBox,
        h("p", {}, `${plan.questions} question(s) at most for every block together (${purpose === "check" ? "checking" : "preparing"}). Questions answered before, for this block or another, are not sent again.`),
        table(["Block", "Questions", "Steps"], plan.blocks.map((b) => h("tr", {}, h("td", {}, b.id), h("td", { class: "num" }, b.questions), h("td", { class: "notes" }, b.steps.map((x) => x.title).join("; ") || "nothing to ask"))), { num: ["Questions"] }),
      );
    } catch (e) {
      setChildren(planBox, h("p", { class: "err" }, e.message));
    }
  };
  const live = () => view.blocks.some((b) => b.busy);
  const runCell = (b, run, tab) => {
    if (!run) return h("td", { class: "muted" }, "not run");
    const status = run.status === "interrupted" ? "Interrupted" : RUN_WORDS[run.status] || run.status;
    return h(
      "td",
      {},
      h("a", { href: projectHash(b.project, tab) }, status),
      h("div", { class: "notes" }, `${run.done} of ${run.steps} step(s)${run.failed ? `, ${run.failed} failed` : ""}`),
      tab === "prepare" && run.undecided ? h("div", { class: "warn" }, `${run.undecided} to decide`) : null,
      tab === "check" && run.doubts ? h("div", { class: "notes" }, `${run.doubts} doubt(s)`) : null,
      run.message ? h("div", { class: "notes" }, run.message) : null,
    );
  };
  const row = (b) => {
    if (b.missing) return h("tr", { "data-block": b.id }, h("td", {}, b.id), h("td", { class: "err", colspan: 9 }, b.why));
    const counts = b.check.counts;
    return h(
      "tr",
      { "data-block": b.id },
      h("td", {}, b.id),
      h("td", {}, h("a", { href: projectHash(b.project) }, b.name)),
      h("td", {}, b.consent ? h("span", { class: "badge s-CALCULATED" }, "Allowed") : h("a", { href: projectHash(b.project, "prepare"), title: "An owner allows AI on the project's Prepare tab" }, "not allowed")),
      h("td", { class: "notes" }, `${b.drawings.read} read, ${b.drawings.applied} applied of ${b.drawings.total}`),
      h("td", {}, h("a", { href: projectHash(b.project, "check") }, b.check.ready ? "ready" : `${counts.block} to fix`), h("div", { class: "notes" }, `${counts.check} to look at`)),
      h("td", {}, b.consultant ? h("a", { href: `#/memory/${encodeURIComponent(b.consultant.id)}` }, b.consultant.name || "deleted") : h("span", { class: "muted" }, "none")),
      h("td", { class: "num" }, b.recalls ? h("a", { href: projectHash(b.project, "prepare") }, b.recalls) : "0"),
      runCell(b, b.prepare, "prepare"),
      runCell(b, b.check_run, "check"),
      h("td", { class: "num" }, b.requests_last_day),
    );
  };
  let shownReadiness = "";
  const draw = () => {
    if (seq !== renderSeq) return;
    const now = JSON.stringify([view.enabled, view.requests_last_day, view.model, view.estimate, view.blocks, view.consultants]);
    if (now === shownReadiness) return;
    shownReadiness = now;
    const off = !view.enabled;
    const choice = h("select", { "aria-label": "Consultant for every block" }, h("option", { value: "" }, "— none —"), view.consultants.map((c) => h("option", { value: c.id }, c.name)));
    const est = view.estimate;
    setChildren(
      root,
      panel(
        "Readiness of the blocks",
        h("p", { class: "hint" }, "Each block is its own project. An owner allows AI for each project on its Prepare tab, and each block's proposals are decided there. Started here, the blocks' runs go one after another (at most 8 requests a minute in all, the free tier); a question already answered for one block is not sent again for another, and when the day's free requests are used up every run waits. Rates, amounts and the agreement are never sent."),
        off ? h("p", { class: "demo-note" }, AI_OFF) : null,
        est.measured
          ? h("p", {}, "The estimate measures: ", Object.keys(est.issues).length ? Object.entries(est.issues).map(([k, n], i) => [i ? ", " : "", `${n} ${k.toLowerCase()}`]) : "no issues", ". ", h("a", { href: `#/e/${encodeURIComponent(state.eid)}/abstract` }, "Abstract"))
          : h("p", { class: "warn" }, `The estimate cannot be measured yet: block(s) ${est.blocks.join(", ") || "?"} not complete.`),
        h("div", { class: "table-wrap" }, table(["Block", "Project", "AI", "Drawings", "Check by code", "Consultant", "Memory", "Prepare", "AI check", "Requests (24 h)"], view.blocks.map(row), { num: ["Memory", "Requests (24 h)"], class: "readiness" })),
        h("p", { class: "notes" }, `Requests sent for these blocks in the last 24 hours: ${view.requests_last_day}. Model: ${view.model}.`),
        h(
          "div",
          { class: "row", style: "margin-top:8px" },
          h("button", { class: "primary", disabled: off || !may || live(), onclick: () => start("prepare") }, "Prepare every block"),
          h("button", { disabled: off || !may || live(), onclick: () => start("check") }, "Check every block with AI"),
          live() ? h("button", { disabled: !may, onclick: () => act("POST", "/ai/stop") }, "Stop") : null,
          h("button", { class: "small", onclick: () => showPlan("prepare") }, "What would Prepare ask?"),
          h("button", { class: "small", onclick: () => showPlan("check") }, "What would the check ask?"),
        ),
        planBox,
        notice,
      ),
      may && view.consultants.length
        ? panel(
            "One consultant for every block",
            h("p", { class: "hint" }, "Chooses the consultant whose memory proposes to every block's project. Nothing else changes: what it proposes waits on each block's Prepare tab."),
            h("div", { class: "row" }, field("Consultant", choice), h("button", { onclick: () => act("PUT", "/consultant", { consultant: choice.value || null }) }, "Use for every block")),
          )
        : null,
    );
  };
  // While a run goes on, the runs' states are asked for every three seconds (nothing is measured
  // for that); once they end, the whole view again.
  let polling = false;
  const poll = async () => {
    if (polling) return;
    polling = true;
    while (seq === renderSeq && live()) {
      await new Promise((r) => setTimeout(r, 3000));
      if (seq !== renderSeq) break;
      try {
        const now = await api("GET", estimateUrl("/ai?light=true"));
        const runs = Object.fromEntries(now.blocks.map((b) => [b.id, b]));
        view = { ...view, requests_last_day: now.requests_last_day, blocks: view.blocks.map((b) => (runs[b.id] ? { ...b, ...runs[b.id] } : b)) };
        if (!live()) view = await api("GET", estimateUrl("/ai"));
        draw();
      } catch {
        // the next one may answer
      }
    }
    polling = false;
  };
  draw();
  poll();
  return root;
}

async function viewBlocks() {
  const draft = state.estimateDraft;
  draft.info = draft.info || {};
  const projects = await api("GET", "/api/projects");
  const projectName = (pid) => projects.find((p) => p.id === pid)?.name;
  const [errors, showErrors] = estimateErrorBox();
  const info = (key, label, required = false) => {
    const input = h("input", {
      value: fmt(draft.info[key]),
      onchange: (e) => {
        draft.info[key] = e.target.value.trim() || null;
        input.classList.toggle("bad", required && !draft.info[key]);
        estimateChanged();
      },
    });
    return field(label, input);
  };

  // The server's word on each block (project found, model complete, rule set), by project.
  const stateOf = (block) => state.estimate.blocks.find((b) => b.project === block.project && b.id === block.id) || state.estimate.blocks.find((b) => b.project === block.project);
  const tbody = h("tbody");
  const infoCells = [];
  const fillInfo = (block, cells) => {
    const found = stateOf(block);
    const prefix = state.estimate.sheets[block.id];
    cells.sheets.replaceChildren(prefix ? `${prefix} Measurement, ${prefix} Abstract…` : h("span", { class: "muted" }, "after saving"));
    cells.project.replaceChildren(
      found?.missing
        ? h("span", { class: "err" }, `${block.project}: not found`)
        : h("a", { href: projectHash(block.project) }, found?.project_name || projectName(block.project) || block.project),
    );
    cells.model.replaceChildren(
      !found
        ? h("span", { class: "muted" }, "after saving")
        : found.problems.length
          ? h("details", {}, h("summary", { class: "err" }, `${found.problems.length} problem(s)`), h("ul", { class: "issues" }, found.problems.map((p) => h("li", {}, p))), found.missing ? null : h("a", { href: projectHash(block.project) }, "Open the project"))
          : h("span", {}, badge("CALCULATED"), " complete"),
    );
    // (replaceChildren would write an array as text: the parts go in one span)
    cells.rules.replaceChildren(found?.ruleset ? h("span", {}, found.ruleset.ref, " ", badge(found.ruleset.status === "CONFIRMED" ? "CALCULATED" : "NEEDS_REVIEW"), h("span", { class: "prov" }, ` ${found.ruleset.status}`)) : "");
  };
  const draw = () => {
    infoCells.length = 0;
    tbody.replaceChildren(
      ...draft.blocks.map((block, i) => {
        const cells = { sheets: h("td", { class: "notes" }), project: h("td"), model: h("td"), rules: h("td", { class: "nowrap" }) };
        infoCells.push([block, cells]);
        fillInfo(block, cells);
        const text = (key, width) =>
          h("input", {
            value: fmt(block[key]),
            style: `min-width:${width}px`,
            onchange: (e) => {
              block[key] = e.target.value.trim();
              if (key === "id") e.target.closest("tr").dataset.block = block.id;
              estimateChanged();
            },
          });
        const move = (to) => () => {
          draft.blocks.splice(to, 0, ...draft.blocks.splice(i, 1));
          draw();
          estimateChanged();
        };
        return h(
          "tr",
          { "data-block": block.id },
          h("td", {}, text("id", 90)),
          h("td", {}, text("name", 180)),
          cells.project,
          cells.model,
          cells.rules,
          cells.sheets,
          h(
            "td",
            { class: "nowrap" },
            h("button", { class: "small", title: "Move up", disabled: i === 0, onclick: move(i - 1) }, "↑"),
            " ",
            h("button", { class: "small", title: "Move down", disabled: i === draft.blocks.length - 1, onclick: move(i + 1) }, "↓"),
            " ",
            h("button", {
              class: "small danger",
              title: "Remove the block from the estimate (its project is kept)",
              onclick: async () => {
                if (!(await ask(`Remove block ${block.id} from the estimate? Its project is kept.`, { yes: "Remove", danger: true }))) return;
                draft.blocks.splice(i, 1);
                draw();
                estimateChanged();
              },
            }, "Remove"),
          ),
        );
      }),
    );
    drawAdd();
  };

  const addRow = h("div", { class: "row", style: "margin-top:10px" });
  const drawAdd = () => {
    const used = new Set(draft.blocks.map((b) => b.project));
    const free = projects.filter((p) => !used.has(p.id));
    const project = h("select", {}, h("option", { value: "" }, "—"), free.map((p) => h("option", { value: p.id }, p.name)));
    const id = h("input", { placeholder: "A, B, HOSTEL…", style: "min-width:90px;width:120px" });
    const name = h("input", { placeholder: "as the abstract names it" });
    project.addEventListener("change", () => {
      const p = free.find((x) => x.id === project.value);
      if (p && !name.value.trim()) name.value = p.name;
    });
    const add = () => {
      if (!project.value) return toast("Choose the project of the block.");
      draft.blocks.push({ id: id.value.trim(), name: name.value.trim(), project: project.value });
      draw();
      estimateChanged();
    };
    addRow.replaceChildren(
      ...(free.length
        ? [field("Project", project), field("Block id", id), field("Block name", name), h("button", { onclick: add }, "Add block")]
        : [h("span", { class: "muted" }, "Every project is a block of this estimate. Create another project on the home page to add a block.")]),
    );
  };

  // After each save: the server's word on the blocks, the sheet prefixes and any problems.
  state.afterSave = () => {
    for (const [block, cells] of infoCells) fillInfo(block, cells);
    showErrors();
    document.getElementById("project-name").textContent = `Estimate: ${state.estimate.meta.name}`;
  };
  draw();
  const audit = await api("GET", estimateUrl("/audit"));
  return [
    panel(
      "Estimate",
      h("p", { class: "hint" }, "The work as a whole. The agreement, the extra items and the charges belong to the estimate, never to a block: see their tabs."),
      h("div", { class: "row" }, info("name_of_work", "Name of work", true), info("client", "Client"), info("agency", "Agency"), info("agreement_no", "Agreement no.")),
    ),
    panel(
      "Blocks",
      h("p", { class: "hint" }, "Each block is one of the app's projects, measured by its own takeoff with its own rule set and verified lines. A block's id begins the names of its sheets in the workbook (cut to 16 characters; Excel ignores case, so ids must differ in more than case). The Abstract tab adds the blocks up."),
      errors,
      h("div", { class: "table-wrap" }, h("table", { class: "edit blocks" }, h("thead", {}, h("tr", {}, ["Block id", "Name", "Project", "Model", "Rule set", "Sheets", ""].map((t) => h("th", {}, t)))), tbody)),
      addRow,
    ),
    panel(
      "Activity",
      activityTable(audit, "40vh"),
    ),
  ];
}

async function viewEstimateAbstract() {
  const out = h("div");
  const failed = h("p", { class: "err" });
  const run = async () => {
    await saveEstimate();
    out.replaceChildren(h("p", { class: "muted" }, "Running…"));
    try {
      state.estimateResult = await api("POST", estimateUrl("/takeoff"));
      out.replaceChildren(...estimateResultView(state.estimateResult));
    } catch (e) {
      state.estimateResult = null;
      out.replaceChildren(estimateBlocked(e));
    }
  };
  const download = async () => {
    failed.textContent = "";
    await saveEstimate();
    const res = await fetch(estimateUrl(`/export.xlsx${exportProfileQuery()}`));
    if (!res.ok) {
      let detail = "";
      try {
        const body = await res.json();
        detail = typeof body.detail === "string" ? body.detail : body.detail?.message || "";
      } catch (_) {}
      failed.textContent = detail || "Run the estimate first and fix the problems it lists.";
      return;
    }
    const blob = await res.blob();
    const name = /filename="?([^"]+)"?/.exec(res.headers.get("Content-Disposition") || "")?.[1] || "estimate.xlsx";
    const a = h("a", { href: URL.createObjectURL(blob), download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  };
  if (state.estimateResult) out.append(...estimateResultView(state.estimateResult));
  else run();
  return [
    panel(
      "Estimate",
      h("p", { class: "hint" }, "Each block is measured from its project by the takeoff engine, with the lines its reviewers verified; the estimate adds up the blocks' item totals, each rounded as its rule set says. With an agreement or extra items, the server prices them and applies the charges; every amount shown is the server's. A block's total opens that block's takeoff."),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: run }, "Run estimate"), profilePicker(), h("button", { onclick: download }, "Export Excel")),
      failed,
    ),
    out,
  ];
}

function estimateBlocked(e) {
  const blocks = e.detail?.blocks;
  if (!blocks) return panel("The estimate cannot run yet", h("p", { class: "err" }, e.message), (e.detail?.problems || []).length ? h("ul", { class: "issues" }, e.detail.problems.map((p) => h("li", {}, p))) : null);
  return panel(
    "The estimate cannot run yet",
    h("p", { class: "err" }, e.message),
    Object.entries(blocks).map(([id, why]) => h(
      "div",
      { class: "blocked", "data-block": id },
      h("h3", {}, `Block ${id}: ${why.message}`, " ", why.project && why.message !== "project not found" ? h("a", { href: projectHash(why.project) }, "Open the project") : null),
      h("ul", { class: "issues" }, why.problems.map((p) => h("li", {}, p))),
    )),
  );
}

function estimateResultView(r) {
  const unconfirmed = r.blocks.filter((b) => b.ruleset.status !== "CONFIRMED");
  const openTakeoff = (block, code) => {
    state.openItems.add(code);
    location.hash = projectHash(block.project, "takeoff");
  };
  const marked = new Set(["NEEDS_REVIEW", "MISSING_INFO", "UNSUPPORTED", "VERIFIED"]);
  const rows = r.items.map((item, i) => h(
    "tr",
    { "data-item": item.code },
    h("td", {}, String(i + 1)),
    h("td", {}, item.code),
    h("td", {}, item.description),
    h("td", {}, item.unit),
    ...r.blocks.map((b) => {
      const value = item.block_totals[b.id];
      const status = item.block_status[b.id];
      return h("td", { class: "num", "data-block": b.id }, value === undefined
        ? ""
        : [h("a", { title: `Open block ${b.id}'s takeoff of item ${item.code}`, onclick: () => openTakeoff(b, item.code) }, value), marked.has(status) ? [" ", badge(status)] : null]);
    }),
    h("td", { class: "num total" }, item.total === null ? h("span", { class: "err" }, "UNITS DIFFER") : item.total),
    h("td", {}, badge(item.status)),
  ));
  const issues = ["ERROR", "WARNING", "INFO"].flatMap((sev) => r.issues.filter((i) => i.severity === sev));
  return [
    r.amounts ? amountsPanel(r.amounts) : null,
    panel(
      "Abstract of all blocks",
      h("p", { class: "notes" }, `${r.name_of_work} · engine ${r.engine_version}`),
      unconfirmed.length
        ? h("p", { class: "warn" }, `Not confirmed: the rule set of block(s) ${unconfirmed.map((b) => b.id).join(", ")} is ${[...new Set(unconfirmed.map((b) => b.ruleset.status))].join(", ")}. An engineer has not confirmed the measurement conventions; the workbook says so on every sheet.`)
        : h("p", { class: "notes" }, "Every block's rule set is CONFIRMED."),
      h("div", { class: "table-wrap" }, table(
        ["SL No.", "BOQ no.", "Description", "Unit", ...r.blocks.map((b) => (b.name === b.id ? b.id : `${b.name} (${b.id})`)), "Total", "Status"],
        rows,
        { class: "estimate-abstract", num: [...r.blocks.map((b) => (b.name === b.id ? b.id : `${b.name} (${b.id})`)), "Total"] },
      )),
    ),
    panel(
      "Blocks",
      table(
        ["Block", "Name / building", "Rule set", "BOQ items", "Lines", "Verified", "Needs review", "Missing info", "Verifications lapsed"],
        r.blocks.map((b) => h(
          "tr",
          { "data-block": b.id },
          h("td", {}, h("a", { href: projectHash(b.project), title: "Open the block's project" }, b.id)),
          h("td", {}, `${b.name} / ${b.building}`),
          h("td", { class: "nowrap" }, b.ruleset.ref, " ", badge(b.ruleset.status === "CONFIRMED" ? "CALCULATED" : "NEEDS_REVIEW"), h("span", { class: "prov" }, ` ${b.ruleset.status}`)),
          ...[b.items, b.lines, b.verified, b.needs_review, b.missing_info].map((v) => h("td", { class: "num" }, String(v))),
          h("td", { class: b.verifications_lapsed ? "num err" : "num" }, b.verifications_lapsed === null ? "" : String(b.verifications_lapsed)),
        )),
        { class: "estimate-blocks", num: ["BOQ items", "Lines", "Verified", "Needs review", "Missing info", "Verifications lapsed"] },
      ),
      r.blocks.some((b) => b.verifications_lapsed)
        ? h("p", { class: "err" }, "Some earlier verifications no longer match: those lines changed since they were checked. Check them again in the block's Takeoff tab.")
        : null,
    ),
    panel(
      `Issues (${r.issues.length})`,
      issues.length
        ? table(["Block", "", "Code", "Message"], issues.map((i) => h("tr", {}, h("td", {}, i.block ?? "Estimate"), h("td", {}, badge(i.severity)), h("td", {}, i.code), h("td", {}, i.message))), { class: "estimate-issues" })
        : h("p", { class: "muted" }, "No issues."),
    ),
  ].filter(Boolean);
}

// ---------------------------------------------------------------------------------------------
// The estimate's contract: the agreement's items (with headings), the extra items and the
// charges on each. Quantities, rates and percentages are typed and kept as text: the server reads
// each as an exact decimal and computes every amount, charge and total. Nothing here computes
// with them; the Abstract shows the figures the server returns.

const DECIMAL_TEXT = /^[+-]?(\d+(\.\d*)?|\.\d+)$/;
const missing = (v) => v === undefined || v === null || v === "";

// The server's problems with the estimate as edited; nothing is stored until they are fixed.
function estimateErrorBox() {
  const box = h("div");
  const show = () =>
    setChildren(
      box,
      state.estimateErrors.length
        ? h("div", { class: "panel-errors" }, h("p", { class: "err" }, "Not saved: the estimate has these problems. Fix them and it is saved."), h("ul", { class: "issues err" }, state.estimateErrors.map((p) => h("li", {}, p))))
        : null,
    );
  show();
  return [box, show];
}

// A message left for the next view of the estimate (what an import or a copy did), shown once.
function estimateNotice() {
  const text = state.estimateNotice;
  state.estimateNotice = null;
  return text ? h("p", { class: "notice" }, text) : null;
}

// A figure as typed: commas and spaces dropped, nothing else changed. Empty: the key is removed
// (missing, never 0).
const figureText = (value) => value.trim().replace(/[,\s]/g, "");

function figureInput(obj, key, { required = false, title = null } = {}) {
  const input = h("input", { value: fmt(obj[key]), inputmode: "decimal", title });
  const mark = () => input.classList.toggle("bad", missing(obj[key]) ? required : !DECIMAL_TEXT.test(String(obj[key])));
  input.addEventListener("change", () => {
    const v = figureText(input.value);
    if (v) obj[key] = v;
    else delete obj[key];
    input.value = fmt(obj[key]);
    mark();
    estimateChanged();
  });
  mark();
  return input;
}

function textInput(obj, key, { required = false, keepEmpty = false, width = null, title = null } = {}) {
  const input = h("input", { value: fmt(obj[key]), style: width ? `min-width:${width}px` : null, title });
  const mark = () => input.classList.toggle("bad", required && missing(obj[key] && String(obj[key]).trim()));
  input.addEventListener("change", () => {
    const v = input.value.trim();
    if (v || keepEmpty) obj[key] = v;
    else delete obj[key];
    mark();
    estimateChanged();
  });
  mark();
  return input;
}

function unitSelect(obj) {
  const select = h("select", {}, h("option", { value: "" }, "—"), UNITS.map((u) => h("option", { value: u, selected: obj.unit === u }, u)));
  const mark = () => select.classList.toggle("bad", !obj.unit);
  select.addEventListener("change", () => {
    if (select.value) obj.unit = select.value;
    else delete obj.unit;
    mark();
    estimateChanged();
  });
  mark();
  return select;
}

// Move up, move down and remove, for a row of an ordered list of the estimate.
function listButtons(list, i, redraw, what) {
  const move = (to) => () => {
    list.splice(to, 0, ...list.splice(i, 1));
    redraw();
    estimateChanged();
  };
  return h(
    "td",
    { class: "nowrap" },
    h("button", { class: "small", title: "Move up", disabled: i === 0, onclick: move(i - 1) }, "↑"),
    " ",
    h("button", { class: "small", title: "Move down", disabled: i === list.length - 1, onclick: move(i + 1) }, "↓"),
    " ",
    h("button", {
      class: "small danger",
      title: `Remove ${what}`,
      onclick: async () => {
        if (!(await ask(`Remove ${what}?`, { yes: "Remove", danger: true }))) return;
        list.splice(i, 1);
        redraw();
        estimateChanged();
      },
    }, "Remove"),
  );
}

// A form that adds one entry to a list: plain inputs (nothing saved until "Add"), the required
// ones checked for presence only.
function addForm(fields, button, onAdd) {
  const values = {};
  const inputs = fields.map(([key, label, kind, opts = {}]) => {
    let input;
    if (kind === "unit") input = h("select", {}, h("option", { value: "" }, "—"), UNITS.map((u) => h("option", { value: u }, u)));
    else if (kind === "base") input = h("select", {}, h("option", { value: "total" }, "the items' total"), h("option", { value: "running" }, "the running total"));
    else input = h("input", { inputmode: kind === "figure" ? "decimal" : null, placeholder: opts.placeholder || null, style: opts.width ? `min-width:${opts.width}px` : null });
    values[key] = () => (kind === "figure" ? figureText(input.value) : input.value.trim());
    return [key, label, kind, opts, input];
  });
  const add = () => {
    const entry = {};
    for (const [key, label, , opts, input] of inputs) {
      const v = values[key]();
      if (!v && opts.required) {
        input.classList.add("bad");
        input.focus();
        return toast(`Give the ${label.toLowerCase()}.`);
      }
      if (v) entry[key] = v;
    }
    const refused = onAdd(entry);
    if (refused) return toast(refused);
    for (const [, , kind, , input] of inputs) {
      input.classList.remove("bad");
      if (kind !== "base") input.value = "";
    }
    estimateChanged();
  };
  return h("div", { class: "row add-form" }, inputs.map(([, label, , , input]) => field(label, input)), h("button", { onclick: add }, button));
}

// Before the server changes the stored estimate (an import, a copy): the draft saved first, so no
// edit is lost, and refused while the estimate has problems.
async function savedEstimate() {
  await saveEstimate();
  if (state.estimateErrors.length) {
    toast("Fix the estimate's problems first: they are listed on this page.");
    return false;
  }
  return true;
}

function replaceEstimate(view, notice) {
  state.estimate = view;
  state.estimateDraft = structuredClone(view.estimate);
  state.estimateResult = null;
  state.estimateNotice = notice;
  render();
}

// A row of the agreement is a heading or an item; a heading being typed may be empty.
const isHeading = (row) => row.heading !== undefined && row.heading !== null;

async function viewAgreement() {
  const draft = state.estimateDraft;
  draft.agreement = draft.agreement || [];
  const rows = draft.agreement;
  const [errors, showErrors] = estimateErrorBox();
  const summary = h("p", { class: "notes" });
  const summarize = () => {
    const items = rows.filter((r) => !isHeading(r));
    const count = (test) => items.filter(test).length;
    const parts = [`${items.length} item(s), ${rows.length - items.length} heading(s).`];
    const noRate = count((r) => missing(r.rate));
    const noQty = count((r) => missing(r.qty));
    const noted = count((r) => r.review_note);
    if (noRate) parts.push(h("span", { class: "err" }, ` ${noRate} without a rate (no amount until it is given).`));
    if (noQty) parts.push(h("span", { class: "err" }, ` ${noQty} without the agreement quantity.`));
    if (noted) parts.push(h("span", { class: "warn" }, ` ${noted} with a note to check.`));
    summary.replaceChildren(...parts);
  };
  const tbody = h("tbody");
  const draw = () => {
    tbody.replaceChildren(
      ...rows.map((row, i) => {
        if (isHeading(row)) {
          return h(
            "tr",
            { class: "heading-row", "data-heading": row.heading },
            h("td", { colspan: 7 }, textInput(row, "heading", { required: true, keepEmpty: true, title: "A heading of the agreement, printed above the items below it" })),
            listButtons(rows, i, draw, `the heading ${row.heading}`),
          );
        }
        const code = textInput(row, "code", { required: true, width: 70 });
        code.addEventListener("change", () => (code.closest("tr").dataset.code = row.code || ""));
        const note = row.review_note
          ? h(
              "span",
              {},
              h("span", { class: "warn" }, row.review_note),
              " ",
              h("button", {
                class: "small",
                title: "The figures are checked: clear the note",
                onclick: () => {
                  delete row.review_note;
                  draw();
                  summarize();
                  estimateChanged();
                },
              }, "Clear"),
            )
          : "";
        return h(
          "tr",
          { "data-code": row.code },
          h("td", {}, code),
          h("td", {}, textInput(row, "description", { required: true, width: 260 })),
          h("td", {}, unitSelect(row)),
          h("td", { class: "num" }, figureInput(row, "qty", { required: true, title: "The quantity the agreement was let for; without it the agreement amount is missing" })),
          h("td", { class: "num" }, figureInput(row, "rate", { required: true, title: "Rupees per unit; without a rate the item's amounts are missing, never 0" })),
          h("td", {}, textInput(row, "remark")),
          h("td", { class: "notes to-check" }, note),
          listButtons(rows, i, draw, `item ${row.code}`),
        );
      }),
    );
    summarize();
  };
  draw();
  state.afterSave = () => {
    showErrors();
    summarize();
  };
  const codes = () => new Set([...rows.filter((r) => !isHeading(r)).map((r) => String(r.code)), ...(draft.extra_items || []).map((x) => String(x.code))]);
  const addItem = addForm(
    [
      ["code", "Item no.", "text", { required: true, width: 70 }],
      ["description", "Description", "text", { required: true, width: 260 }],
      ["unit", "Unit", "unit", { required: true }],
      ["qty", "Agreement qty", "figure"],
      ["rate", "Rate (Rs.)", "figure"],
    ],
    "Add item",
    (entry) => {
      if (codes().has(entry.code)) return `Item ${entry.code} is already in the agreement or the extra items.`;
      rows.push(entry);
      draw();
    },
  );
  const addHeading = addForm([["heading", "Heading", "text", { required: true, width: 260 }]], "Add heading", (entry) => {
    rows.push(entry);
    draw();
  });
  const seed = async (e) => {
    if (!(await savedEstimate())) return;
    e.target.disabled = true;
    try {
      const r = await api("POST", estimateUrl("/agreement/seed"));
      let notice = r.added.length ? `Added ${r.added.length} item(s) of the blocks, without quantity or rate: ${r.added.join(", ")}.` : "Every BOQ item of the blocks is already in the agreement or the extra items.";
      if (r.skipped.length) notice += ` Not added: ${r.skipped.join("; ")}.`;
      replaceEstimate(r.estimate, notice);
    } catch (err) {
      e.target.disabled = false;
      toastError(err.message);
    }
  };
  return [
    estimateNotice(),
    panel(
      "Agreement",
      h("p", { class: "hint" }, "The items of the agreement, in its order and under its headings: each item's number, description and unit, the quantity it was let for and its rate. The server prices them (ROUND(qty × rate), as the blocks' rule set says) against the quantities the blocks measure; see the Abstract. A missing quantity or rate leaves the amount missing, never 0. Figures are kept exactly as typed."),
      summary,
      errors,
      h("div", { class: "table-wrap" }, h("table", { class: "edit agreement" }, h("thead", {}, h("tr", {}, ["Item no.", "Description", "Unit", "Agreement qty", "Rate (Rs.)", "Remark", "To check", ""].map((t) => h("th", {}, t)))), tbody)),
      addItem,
      addHeading,
      h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: seed, title: "Adds each BOQ item of the blocks' projects that the agreement and the extra items do not have, with its number, description and unit only" }, "Copy the blocks' BOQ items"), h("span", { class: "muted" }, "Quantities and rates are then entered from the agreement.")),
    ),
    agreementImport(),
  ].filter(Boolean);
}

function agreementImport() {
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm,.csv" });
  const out = h("div");
  // Off by default: rows whose number the agreement has are then left as they are.
  let updating = false;
  const read = async (sheets) => {
    if (!file.files.length) return;
    if (!(await savedEstimate())) return;
    const chosen = file.files[0];
    const form = new FormData();
    form.append("file", chosen);
    for (const s of sheets || []) form.append("sheets", s);
    form.append("update", updating ? "true" : "false");
    out.replaceChildren(h("p", { class: "muted" }, "Reading…"));
    try {
      const r = await api("POST", estimateUrl("/boq/import"), form, true);
      const update = h("input", { type: "checkbox", checked: updating });
      update.addEventListener("change", () => {
        updating = update.checked;
        read(sheets);
      });
      out.replaceChildren(agreementPreview(r, chosen, sheets, read, update));
    } catch (e) {
      setChildren(out, h("p", { class: "err" }, e.message), sheets ? h("button", { onclick: () => read(null) }, "Read every sheet") : null);
    }
  };
  file.addEventListener("change", () => read(null));
  return panel(
    "Import the agreement from a BOQ file",
    h("p", { class: "hint" }, "Reads the agreement's BOQ (.xlsx or .csv): item numbers, descriptions and units, and the quantity, rate and amount where the file has those columns, exactly as written. Executed, revised or other quantities are not the agreement's and are left unread. Where the file's amount is not ROUND(qty × rate) as the estimate prices it, or a figure is not a number, the item gets a note to check; nothing is corrected or guessed."),
    field("BOQ file", file),
    out,
  );
}

function agreementPreview(r, file, sheets, reread, update) {
  const ticked = new Set(r.rows.filter((row) => row.addable && (row.state === "new" || row.state === "update")).map((row) => row.key));
  const withHeadings = h("input", { type: "checkbox", checked: true });
  const failed = h("div");
  const many = r.sheets.length > 1;
  const add = async () => {
    if (!ticked.size) return toast("Tick the items to add.");
    if (!(await savedEstimate())) return;
    const form = new FormData();
    form.append("file", file);
    for (const s of sheets || []) form.append("sheets", s);
    for (const row of r.rows) if (ticked.has(row.key)) form.append("rows", row.key);
    form.append("headings", withHeadings.checked ? "true" : "false");
    form.append("update", update.checked ? "true" : "false");
    form.append("apply", "true");
    try {
      const done = await api("POST", estimateUrl("/boq/import"), form, true);
      const n = done.imported;
      replaceEstimate(done.estimate, `Added ${n.items} item(s) and ${n.headings} heading(s) from ${file.name}${n.updated ? `; updated ${n.updated} item(s) already in the agreement` : ""}${n.review_notes ? `; ${n.review_notes} item(s) have a note to check` : ""}.`);
    } catch (e) {
      failed.replaceChildren(h("p", { class: "err" }, e.message), h("ul", { class: "issues err" }, (e.detail?.problems || []).map((p) => h("li", {}, p))));
    }
  };
  // A figure as the file gives it; for an item the agreement has, what it says now beside it.
  const figure = (value, text, current) => h(
    "span",
    {},
    value !== null ? value : text ? h("span", { class: "err", title: "not a number: not read" }, `${text} ?`) : "",
    current !== null && current !== undefined && current !== value ? h("span", { class: "prov" }, ` was ${current}`) : null,
  );
  // What a row is beside the estimate, as a label of its own (a DOM node belongs to one row).
  const LABELS = {
    in_agreement: ["prov", " already in the agreement"],
    extra_item: ["prov", " an extra item"],
    update: ["warn", " updates the agreement's item"],
    clash: ["warn", " number used twice"],
  };
  const stateLabel = (state) => (LABELS[state] ? h("span", { class: LABELS[state][0] }, LABELS[state][1]) : null);
  const body = [];
  let heading = null;
  for (const row of r.rows) {
    if (row.heading && row.heading !== heading) body.push(h("tr", { class: "heading-row" }, h("td", { colspan: many ? 10 : 9 }, row.heading)));
    heading = row.heading;
    body.push(h(
      "tr",
      { "data-key": row.key },
      h("td", {}, h("input", { type: "checkbox", checked: ticked.has(row.key), disabled: !row.addable, title: row.why, onchange: (e) => (e.target.checked ? ticked.add(row.key) : ticked.delete(row.key)) })),
      h("td", {}, row.code || h("span", { class: "err" }, "—"), stateLabel(row.state)),
      h("td", {}, row.description),
      h("td", {}, row.unit ?? h("span", { class: "err" }, `${row.unit_text} ?`)),
      h("td", { class: "num" }, figure(row.qty, row.qty_text, row.state === "update" ? row.current_qty : null)),
      h("td", { class: "num" }, figure(row.rate, row.rate_text, row.state === "update" ? row.current_rate : null)),
      h("td", { class: "num" }, figure(row.amount, row.amount_text)),
      h("td", { class: row.amount_differs ? "num err" : "num", "data-computed": row.computed_amount ?? "" }, row.computed_amount ?? ""),
      h("td", { class: "notes" }, row.addable ? row.review_note || "" : h("span", { class: "err" }, row.why)),
      many ? h("td", { class: "muted" }, `${row.sheet}, ${row.row}`) : null,
    ));
  }
  const where = r.sheets.length ? ` on sheet${many ? "s" : ""} ${r.sheets.join(", ")}` : "";
  return h(
    "div",
    {},
    sheetPicker(r, reread),
    h("p", { class: "notes" }, `${r.rows.length} item(s) found${where}; ${r.skipped_headings} heading line(s). `, r.notes.join(" ")),
    r.figures ? null : h("p", { class: "warn" }, "The file has no quantity, rate or amount column: its items are added without figures."),
    h("div", { class: "table-wrap", style: "max-height:50vh" }, table(["", "Item no.", "Description", "Unit", "Qty", "Rate", "Amount in the file", r.item_decimals === null ? "Amount (not checked)" : `ROUND(qty × rate, ${r.item_decimals})`, "To check", ...(many ? ["Sheet, row"] : [])], body, { class: "agreement-preview", num: ["Qty", "Rate", "Amount in the file"] })),
    h(
      "div",
      { class: "row", style: "margin-top:8px" },
      h("label", {}, withHeadings, " Add the file's headings"),
      h("label", { title: "A row whose number the agreement has, in the same unit, sets that item's quantity and rate; its description, heading and place are kept" }, update, " Update qty and rate of matching items already in the agreement"),
      h("button", { class: "primary", onclick: add }, "Add ticked items"),
    ),
    failed,
  );
}

async function viewExtraItems() {
  const draft = state.estimateDraft;
  draft.extra_items = draft.extra_items || [];
  const rows = draft.extra_items;
  const [errors, showErrors] = estimateErrorBox();
  state.afterSave = showErrors;
  const tbody = h("tbody");
  const draw = () =>
    tbody.replaceChildren(
      ...rows.map((row, i) => {
        const code = textInput(row, "code", { required: true, width: 70 });
        code.addEventListener("change", () => (code.closest("tr").dataset.code = row.code || ""));
        return h(
          "tr",
          { "data-code": row.code },
          h("td", {}, code),
          h("td", {}, textInput(row, "description", { required: true, width: 240 })),
          h("td", {}, unitSelect(row)),
          h("td", { class: "num" }, figureInput(row, "rate", { required: true, title: "Rupees per unit; without a rate the amount is missing, never 0" })),
          h("td", {}, textInput(row, "rate_source", { required: true, width: 180, title: "Where the rate comes from: a schedule of rates' item or a rate analysis" })),
          h("td", {}, textInput(row, "reference", { title: "The agreement item it is an extra to, or the order that sanctioned it" })),
          h("td", {}, textInput(row, "approval", { title: "The approval of the extra item (an order's number and date)" })),
          h("td", {}, textInput(row, "remark")),
          listButtons(rows, i, draw, `extra item ${row.code}`),
        );
      }),
    );
  draw();
  const agreement = () => new Set([...(draft.agreement || []).filter((r) => !isHeading(r)).map((r) => String(r.code)), ...rows.map((x) => String(x.code))]);
  const add = addForm(
    [
      ["code", "Item no.", "text", { required: true, width: 70 }],
      ["description", "Description", "text", { required: true, width: 240 }],
      ["unit", "Unit", "unit", { required: true }],
      ["rate", "Rate (Rs.)", "figure"],
      ["rate_source", "Rate source", "text", { width: 180, placeholder: "SOR item, rate analysis…" }],
    ],
    "Add extra item",
    (entry) => {
      if (agreement().has(entry.code)) return `Item ${entry.code} is already in the agreement or the extra items.`;
      rows.push(entry);
      draw();
    },
  );
  return [
    panel(
      "Extra items",
      h("p", { class: "hint" }, "Work the agreement does not have, priced on its own: the blocks measure each extra item like any BOQ item, under its number. Give each its rate and where the rate comes from (a schedule of rates' item, a rate analysis); an extra item without a rate source needs review before it is billed."),
      errors,
      h("div", { class: "table-wrap" }, h("table", { class: "edit extra-items" }, h("thead", {}, h("tr", {}, ["Item no.", "Description", "Unit", "Rate (Rs.)", "Rate source", "Reference", "Approval", "Remark", ""].map((t) => h("th", {}, t)))), tbody)),
      add,
    ),
  ];
}

const CHARGE_BASES = { total: "the items' total", running: "the running total" };

async function viewCharges() {
  const draft = state.estimateDraft;
  draft.charges = draft.charges || {};
  const [errors, showErrors] = estimateErrorBox();
  state.afterSave = showErrors;
  const list = (key, title, noun) => {
    draft.charges[key] = draft.charges[key] || [];
    const rows = draft.charges[key];
    const tbody = h("tbody");
    const draw = () =>
      tbody.replaceChildren(
        ...rows.map((row, i) => {
          const base = h("select", {}, Object.entries(CHARGE_BASES).map(([v, label]) => h("option", { value: v, selected: row.base === v }, label)));
          base.addEventListener("change", () => {
            row.base = base.value;
            estimateChanged();
          });
          return h(
            "tr",
            { "data-charge": row.name },
            h("td", { class: "nowrap" }, String(i + 1)),
            h("td", {}, textInput(row, "name", { required: true, width: 160 })),
            h("td", { class: "num" }, figureInput(row, "percent", { required: true, title: "Per cent, as the agreement or the order says; a rebate is negative" })),
            h("td", {}, base),
            h("td", {}, textInput(row, "citation", { required: true, width: 260, title: "The clause or order that sets the charge" })),
            listButtons(rows, i, draw, `the charge ${row.name}`),
          );
        }),
      );
    draw();
    const add = addForm(
      [
        ["name", "Name", "text", { required: true, width: 160 }],
        ["percent", "Per cent", "figure", { required: true }],
        ["base", "Of", "base"],
        ["citation", "Citation", "text", { required: true, width: 260, placeholder: "clause or order" }],
      ],
      "Add charge",
      (entry) => {
        rows.push({ ...entry, base: entry.base || "total" });
        draw();
      },
    );
    return panel(
      title,
      h("p", { class: "hint" }, `Applied in this order. Of the items' total: a percentage of the total of the ${noun}; of the running total: of that total with the charges above it. Each is rounded as the rule set's amount rules say.`),
      h("div", { class: "table-wrap" }, h("table", { class: `edit charges charges-${key}` }, h("thead", {}, h("tr", {}, ["#", "Name", "Per cent", "Of", "Citation", ""].map((t) => h("th", {}, t)))), tbody)),
      add,
    );
  };
  return [
    panel("Charges", h("p", { class: "hint" }, "Premiums, rebates, cess and taxes on the agreement items and on the extra items, each in its own ordered list. No percentage is built in: each comes from the agreement or an order, cited."), errors),
    list("agreement", "Charges on the agreement items", "agreement items"),
    list("extra", "Charges on the extra items", "extra items"),
  ];
}

// Rupees as the server wrote them, with thousands separators added to the text (as the
// workbook's #,##0.00 shows them). The digits are never changed.
function money(v) {
  if (v === null || v === undefined) return null;
  const [whole, frac] = String(v).split(".");
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (frac !== undefined ? `.${frac}` : "");
}

function amountCell(v, status, attrs = {}) {
  const shown = v === null || v === undefined ? h("span", { class: "err", title: "missing: see the issues" }, "missing") : money(v);
  return h("td", { class: "num", "data-value": v ?? "", ...attrs }, shown, status && status !== "CALCULATED" ? [" ", badge(status)] : null);
}

// The quantity the blocks measure of a priced item: "missing" when it is measured but the server
// gives no quantity (in another unit, or units that do not add up), never a blank.
function measuredQty(line) {
  if (!line.measured) return h("td", { class: "num", "data-col": "measured-qty" }, h("span", { class: "muted" }, "not measured"));
  const missingQty = line.measured_qty === null || line.measured_qty === undefined;
  return h("td", { class: "num", "data-col": "measured-qty", "data-value": line.measured_qty ?? "" }, missingQty ? h("span", { class: "err", title: "missing: see the issues" }, "missing") : line.measured_qty);
}

function amountsPanel(a) {
  const parts = [];
  parts.push(
    a.rules
      ? h("p", { class: "notes" }, `Amounts rounded as rule set ${a.ruleset_ref} says: items to ${a.rules.item_decimals}, charges to ${a.rules.charge_decimals}, grand totals to ${a.rules.total_decimals} decimals.`)
      : h("p", { class: "err" }, "The blocks' rule sets give no amount rules: no amount is given. See the issues."),
  );
  const remark = (line) => h("td", { class: "notes" }, [line.remark, line.review_note ? h("span", { class: "warn" }, ` To check: ${line.review_note}`) : null]);
  const chargeLabel = (c) => h("span", {}, `${c.charge.name}: ${c.charge.percent} % of ${CHARGE_BASES[c.charge.base]}`, h("span", { class: "prov" }, ` ${c.charge.citation}`));
  const g = a.agreement;
  if (g) {
    const body = [];
    let heading = null;
    for (const line of g.lines) {
      if (line.heading && line.heading !== heading) body.push(h("tr", { class: "heading-row" }, h("td", { colspan: 10 }, line.heading)));
      heading = line.heading;
      body.push(h(
        "tr",
        { "data-item": line.code },
        h("td", {}, line.code),
        h("td", {}, line.description),
        h("td", {}, line.unit),
        h("td", { class: "num" }, line.agreement_qty ?? h("span", { class: "err" }, "missing")),
        amountCell(line.rate, null, { "data-col": "rate" }),
        amountCell(line.agreement_amount, line.agreement_status, { "data-col": "agreement" }),
        measuredQty(line),
        line.measured ? amountCell(line.measured_amount, line.measured_status, { "data-col": "measured" }) : h("td", { class: "num muted" }, "—"),
        h("td", {}, badge(line.status)),
        remark(line),
      ));
    }
    const total = (label, attr, agreed, measured, agreedStatus, measuredStatus) =>
      h("tr", { class: "total", "data-total": attr }, h("td", { colspan: 5 }, label), amountCell(agreed, agreedStatus, { "data-col": "agreement" }), h("td"), amountCell(measured, measuredStatus, { "data-col": "measured" }), h("td"), h("td"));
    body.push(total("Total of the agreement items", "agreement", g.agreement_total, g.measured_total, g.agreement_status, g.measured_status));
    g.charges.forEach((c, i) => body.push(h("tr", { "data-charge": i }, h("td", { colspan: 5 }, chargeLabel(c)), amountCell(c.agreement, null, { "data-col": "agreement" }), h("td"), amountCell(c.measured, null, { "data-col": "measured" }), h("td"), h("td"))));
    if (g.charges.length) body.push(total("Total with the charges", "agreement-with-charges", g.agreement_with_charges, g.measured_with_charges, g.agreement_status, g.measured_status));
    parts.push(h("h3", {}, "Agreement items"), h("div", { class: "table-wrap" }, table(["BOQ no.", "Description", "Unit", "Agreement qty", "Rate", "Agreement amount", "Measured qty", "Measured amount", "Status", "Remark"], body, { class: "amounts agreement-amounts", num: ["Agreement qty", "Rate", "Agreement amount", "Measured qty", "Measured amount"] })));
  }
  const x = a.extra;
  if (x) {
    const body = x.lines.map((line) => h(
      "tr",
      { "data-item": line.code },
      h("td", {}, line.code),
      h("td", {}, line.description),
      h("td", {}, line.unit),
      amountCell(line.rate, null, { "data-col": "rate" }),
      h("td", { class: line.rate_source ? "notes" : "notes err" }, line.rate_source || "no rate source"),
      measuredQty(line),
      line.measured ? amountCell(line.measured_amount, line.measured_status, { "data-col": "measured" }) : h("td", { class: "num muted" }, "—"),
      h("td", {}, badge(line.status)),
      h("td", { class: "notes" }, [line.reference && `Ref. ${line.reference}`, line.approval && `Approval ${line.approval}`, line.remark].filter(Boolean).join("; ")),
    ));
    const total = (label, attr, value) => h("tr", { class: "total", "data-total": attr }, h("td", { colspan: 6 }, label), amountCell(value, x.measured_status, { "data-col": "measured" }), h("td"), h("td"));
    body.push(total("Total of the extra items", "extra", x.measured_total));
    x.charges.forEach((c, i) => body.push(h("tr", { "data-charge": i }, h("td", { colspan: 6 }, chargeLabel(c)), amountCell(c.measured, null, { "data-col": "measured" }), h("td"), h("td"))));
    if (x.charges.length) body.push(total("Total with the charges", "extra-with-charges", x.measured_with_charges));
    parts.push(h("h3", {}, "Extra items"), h("div", { class: "table-wrap" }, table(["BOQ no.", "Description", "Unit", "Rate", "Rate source", "Measured qty", "Amount", "Status", "Reference, approval, remark"], body, { class: "amounts extra-amounts", num: ["Rate", "Measured qty", "Amount"] })));
  }
  if (a.unpriced.length) {
    parts.push(
      h("h3", {}, "Not priced"),
      h("p", { class: "err" }, "Measured by the blocks but in neither the agreement nor the extra items: not priced. Add them on the Agreement or Extra items tab."),
      table(["BOQ no.", "Description", "Unit", "Measured qty", "Status"], a.unpriced.map((line) => h("tr", { "data-item": line.code }, h("td", {}, line.code), h("td", {}, line.description), h("td", {}, line.unit), h("td", { class: "num" }, line.measured_qty ?? ""), h("td", {}, badge(line.status)))), { class: "amounts unpriced", num: ["Measured qty"] }),
    );
  }
  parts.push(
    h("h3", {}, "Grand totals"),
    table(
      ["", "Rs.", "Status"],
      [
        g ? h("tr", { "data-total": "agreement-grand" }, h("td", {}, "As agreed (the agreement items with their charges)"), amountCell(a.agreement_grand_total, null, { class: "num total" }), h("td", {}, badge(a.agreement_grand_status))) : null,
        h("tr", { "data-total": "measured-grand" }, h("td", {}, "As measured (the agreement and extra items with their charges)"), amountCell(a.measured_grand_total, null, { class: "num total" }), h("td", {}, badge(a.measured_grand_status))),
      ],
      { class: "amounts grand-totals", num: ["Rs."] },
    ),
  );
  return panel("Abstract of cost", ...parts);
}

window.addEventListener("hashchange", route);
document.getElementById("signout-link").addEventListener("click", signOut);
document.getElementById("copilot-toggle").addEventListener("click", toggleCopilot);
route();

// ---------------------------------------------------------------------------------------------
// Baselines and changes: the takeoff frozen (written once by the server, never changed), and the
// takeoff now against it. Every quantity and difference is the server's (takeoff/changes.py).

function exportProfileQuery(prefix = "?") {
  return state.profileId ? `${prefix}profile=${encodeURIComponent(state.profileId)}` : "";
}

function profilePicker() {
  const list = state.profiles || [];
  if (list.length <= 1) return null;
  const sel = h(
    "select",
    {
      class: "profile-select",
      "aria-label": "Workbook template profile",
      title: "Choose workbook layout / template profile for Excel export",
      onchange: (e) => {
        state.profileId = e.target.value;
      },
    },
    list.map((p) => {
      const val = p.id === "buildmetric_pwd_default" ? "" : p.id;
      const label = p.status === "CONFIRMED" ? p.name : `${p.name} (draft template)`;
      return h("option", { value: val, selected: (state.profileId || "") === val }, label);
    }),
  );
  sel.value = state.profileId || "";
  return h("label", { class: "row", style: "gap:6px" }, h("span", { class: "muted" }, "Template:"), sel);
}

// A file from the server (a workbook), or why not in `failed`.
async function downloadFrom(url, fallback, failed) {
  failed.textContent = "";
  const res = await fetch(url);
  if (!res.ok) {
    let detail = "";
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : body.detail?.message || "";
    } catch (_) {}
    failed.textContent = detail || "The workbook cannot be written yet: run the takeoff and fix the problems it lists.";
    return;
  }
  const blob = await res.blob();
  const name = /filename="?([^"]+)"?/.exec(res.headers.get("Content-Disposition") || "")?.[1] || fallback;
  const a = h("a", { href: URL.createObjectURL(blob), download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}

// The Changes tab of a project or an estimate. `on`: { url(path), save() -> ready?, openLine(line),
// workbook (file name) }.
async function changesView(on) {
  const list = await api("GET", on.url("/baselines"));
  const out = h("div");
  const failed = h("p", { class: "err" });
  const label = h("input", { placeholder: "e.g. Tender drawings", style: "min-width:240px" });
  const note = h("input", { placeholder: "optional", style: "min-width:280px" });
  const freezeNow = async (e) => {
    if (!label.value.trim()) {
      label.classList.add("bad");
      return toast("Give the baseline a label: what it is (the tender's drawings, revision 2…).");
    }
    if (!(await on.save())) return;
    e.target.disabled = true;
    try {
      const made = await api("POST", on.url("/baselines"), { label: label.value.trim(), note: note.value.trim() || null });
      state.changesBaseline = made.id;
      render();
    } catch (err) {
      e.target.disabled = false;
      failed.replaceChildren(err.message, h("ul", { class: "issues" }, (err.detail?.problems || []).map((p) => h("li", {}, p))));
    }
  };
  const compareWith = async (b) => {
    state.changesBaseline = b.id;
    for (const tr of rows.querySelectorAll("tr")) tr.classList.toggle("focus", tr.dataset.baseline === b.id);
    if (!(await on.save())) return;
    out.replaceChildren(h("p", { class: "muted" }, "Comparing…"));
    try {
      const changes = await api("GET", on.url(`/baselines/${encodeURIComponent(b.id)}/changes`));
      out.replaceChildren(changesPanel(changes, b, on, failed));
    } catch (err) {
      out.replaceChildren(panel("The changes cannot be shown yet", h("p", { class: "err" }, err.message), h("ul", { class: "issues" }, (err.detail?.problems || []).map((p) => h("li", {}, p)))));
    }
  };
  const rows = h(
    "tbody",
    {},
    list.map((b) => b.broken
      ? h("tr", { "data-baseline": b.id }, h("td", { colspan: 7 }, h("span", { class: "err" }, `${b.id}: ${b.broken}`)))
      : h(
          "tr",
          { "data-baseline": b.id },
          h("td", {}, b.label, b.note ? h("span", { class: "prov" }, ` ${b.note}`) : null),
          h("td", { class: "nowrap" }, new Date(b.created_at).toLocaleString(), b.created_by ? h("span", { class: "prov" }, ` by ${b.created_by}`) : null),
          ...[b.items, b.lines, b.verified].map((v) => h("td", { class: "num" }, String(v))),
          h("td", { class: "notes" }, `BuildMetric ${b.engine_version}; ${Object.values(b.rulesets).join(", ")}`),
          h("td", { class: "nowrap" }, h("button", { class: "small", onclick: () => compareWith(b) }, "Compare")),
        )),
  );
  const chosen = list.find((b) => b.id === state.changesBaseline && !b.broken);
  if (chosen) setTimeout(() => compareWith(chosen), 0);
  return [
    panel(
      "Baselines",
      h("p", { class: "hint" }, "A baseline freezes the takeoff as it is now: every line with its dimensions, quantity and status (VERIFIED where a reviewer verified it), and every item's total. It is written once and never changed. Compare it with the takeoff later, after the drawings or the model change: what was added, removed or changed, item by item, and which verified lines changed since and need checking again."),
      allowed(state.eid ? "estimate.baseline" : "project.baseline") ? h("div", { class: "row" }, field("Label", label), field("Note", note), h("button", { class: "primary", onclick: freezeNow }, "Freeze a baseline")) : null,
      failed,
      list.length
        ? h("div", { class: "table-wrap" }, h("table", { class: "baselines" }, h("thead", {}, h("tr", {}, ["Baseline", "Frozen", "Items", "Lines", "Verified", "Measured by", ""].map((t) => h("th", { class: ["Items", "Lines", "Verified"].includes(t) ? "num" : null }, t)))), rows))
        : h("p", { class: "muted" }, "No baseline yet."),
    ),
    out,
  ];
}

function changesPanel(c, b, on, failed) {
  const n = c.counts;
  const lineButton = (line, text) => line.ref
    ? h("a", { href: "#", title: "Open the line in the takeoff", onclick: (e) => { e.preventDefault(); on.openLine(line); } }, text)
    : h("span", { class: "muted" }, text);
  const items = c.items.map((item) => h(
    "tr",
    { "data-item": item.code, "data-block": item.block ?? "" },
    c.kind === "estimate" ? h("td", {}, item.block) : null,
    h("td", {}, item.code),
    h("td", {}, item.description),
    h("td", {}, item.unit),
    h("td", {}, item.change),
    h("td", { class: "num", "data-col": "baseline" }, item.baseline_total ?? "—"),
    h("td", { class: "num", "data-col": "now" }, item.total ?? "—"),
    h("td", { class: "num total", "data-col": "difference", "data-value": item.difference ?? "" }, item.difference ?? h("span", { class: "err" }, "units differ")),
    h("td", { class: "num" }, String(item.lines_changed)),
    h("td", { class: item.verifications_lapsed ? "num warn" : "num" }, String(item.verifications_lapsed)),
  ));
  const lines = c.lines.map((line) => h(
    "tr",
    { "data-key": line.key, class: line.verification_lapsed ? "lapsed" : null },
    c.kind === "estimate" ? h("td", {}, line.block) : null,
    h("td", {}, line.item_code),
    h("td", {}, line.level),
    h("td", {}, line.description || line.location),
    h("td", {}, line.change),
    h("td", { class: "num" }, line.baseline_quantity ?? "—"),
    h("td", { class: "num" }, line.quantity ?? "—"),
    h("td", { class: "num", "data-col": "difference", "data-value": line.difference ?? "" }, line.difference ?? h("span", { class: "err", title: "a quantity is missing" }, "—")),
    h("td", { class: "notes" }, line.what.join("; ")),
    h("td", { class: "nowrap" }, lineButton(line, line.ref || `was ${line.baseline_ref}`)),
    h("td", {}, line.verification_lapsed
      ? h("span", { class: "warn" }, line.change === "removed" ? "verified, no longer measured " : "verified, changed since ", line.ref ? h("button", { class: "small", onclick: () => on.openLine(line) }, "Check again") : null)
      : line.status ? badge(line.status) : ""),
  ));
  const issues = ["ERROR", "WARNING", "INFO"].flatMap((sev) => c.issues.filter((i) => i.severity === sev));
  const block = c.kind === "estimate" ? ["Block"] : [];
  return panel(
    `Changes since '${b.label}'`,
    h("p", { class: "notes" }, `Frozen ${new Date(b.created_at).toLocaleString()} by BuildMetric ${c.baseline_engine_version}; now ${c.engine_version}.`),
    h("p", { class: "change-counts" }, `Lines: ${n.added} added, ${n.removed} removed, ${n.changed} changed, ${n.status} with another status only, ${n.unchanged} unchanged. Items changed: ${n.items_changed}. `, n.verifications_lapsed ? h("span", { class: "warn" }, `Verifications lapsed: ${n.verifications_lapsed}.`) : "No verification lapsed."),
    issues.length ? h("ul", { class: "issues" }, issues.map((i) => h("li", {}, badge(i.severity), ` ${i.code}: ${i.message}`))) : null,
    h("div", { class: "row" }, profilePicker(), h("button", { onclick: () => downloadFrom(on.url(`/export.xlsx?baseline=${encodeURIComponent(b.id)}${exportProfileQuery("&")}`), on.workbook, failed) }, "Export Excel with the Changes sheet")),
    h("h3", {}, "Items"),
    c.items.length
      ? h("div", { class: "table-wrap" }, table([...block, "BOQ no.", "Description", "Unit", "Change", "Baseline", "Now", "Difference", "Lines changed", "Verifications lapsed"], items, { class: "change-items", num: ["Baseline", "Now", "Difference", "Lines changed", "Verifications lapsed"] }))
      : h("p", { class: "muted" }, "No item changed."),
    h("h3", {}, "Lines that changed"),
    c.lines.length
      ? h("div", { class: "table-wrap", style: "max-height:60vh" }, table([...block, "BOQ no.", "Level", "Description", "Change", "Baseline qty", "Qty now", "Difference", "What changed", "Ref", "Verification"], lines, { class: "change-lines", num: ["Baseline qty", "Qty now", "Difference"] }))
      : h("p", { class: "muted" }, "No line changed."),
  );
}

async function viewProjectChanges() {
  await flush();
  return changesView({
    url: projectUrl,
    save: async () => {
      await flush();
      return true;
    },
    workbook: "measurement.xlsx",
    openLine: (line) => {
      state.openItems.add(line.item_code);
      state.lineFocus = new Set([line.ref]);
      state.result = null;
      go("takeoff");
    },
  });
}

async function viewEstimateChanges() {
  return changesView({
    url: estimateUrl,
    save: savedEstimate,
    workbook: "estimate.xlsx",
    openLine: (line) => {
      const block = state.estimate.estimate.blocks.find((b) => b.id === line.block);
      if (!block?.project) return toast(`Block ${line.block} is no longer in the estimate.`);
      state.openItems.add(line.item_code);
      state.lineFocus = new Set([line.ref]);
      location.hash = projectHash(block.project, "takeoff");
    },
  });
}

// ---------------------------------------------------------------------------------------------
// Progress (cumulative RA bills) and Deviation / Comparative Statement (M7d).
// Every total, charge, saving, excess, balance and % difference comes from the server.

function billableEstimateItems(draft) {
  const out = [];
  for (const row of draft.agreement || []) {
    if (!isHeading(row) && row.code) out.push({ kind: "Agreement", code: String(row.code), description: row.description || "", unit: row.unit || "", qty: row.qty });
  }
  for (const row of draft.extra_items || []) {
    if (row.code) out.push({ kind: "Extra", code: String(row.code), description: row.description || "", unit: row.unit || "", qty: null });
  }
  return out;
}

async function viewProgress() {
  const draft = state.estimateDraft;
  draft.progress = draft.progress || [];
  const bills = draft.progress;
  const [errors, showErrors] = estimateErrorBox();
  const notice = estimateNotice();
  if (bills.length && (state.progressBillIndex === null || state.progressBillIndex >= bills.length || state.progressBillIndex < 0)) {
    state.progressBillIndex = bills.length - 1;
  } else if (!bills.length) {
    state.progressBillIndex = null;
  }

  const billsBody = h("tbody");
  const qtyBox = h("div");

  const drawQtyPanel = () => {
    if (state.progressBillIndex === null || !bills[state.progressBillIndex]) {
      qtyBox.replaceChildren(panel("Cumulative work done", h("p", { class: "muted" }, "Add a progress bill above to enter cumulative quantities up to that bill.")));
      return;
    }
    const idx = state.progressBillIndex;
    const bill = bills[idx];
    bill.quantities = bill.quantities || {};
    const items = billableEstimateItems(draft);
    const known = new Set(items.map((x) => x.code));
    const unknown = Object.keys(bill.quantities).filter((c) => !known.has(c)).sort(natural);
    const prev = idx > 0 ? bills[idx - 1] : null;
    const devLines = new Map([
      ...(state.estimateResult?.deviation?.agreement?.lines || []),
      ...(state.estimateResult?.deviation?.extra?.lines || []),
    ].map((ln) => [String(ln.code), ln]));

    const rows = [
      ...items.map((it) => ({ ...it, unknown: false })),
      ...unknown.map((c) => ({ kind: "Unknown", code: c, description: "Not in agreement or extra items", unit: "", qty: null, unknown: true })),
    ];

    const copyPrev = () => {
      if (!prev) return;
      bill.quantities = structuredClone(prev.quantities || {});
      estimateChanged();
      drawBills();
      drawQtyPanel();
    };

    qtyBox.replaceChildren(
      panel(
        `Cumulative quantities up to ${bill.bill}${idx === bills.length - 1 ? " (latest)" : ""}`,
        h("p", { class: "hint" }, "Enter cumulative executed quantities from the start of the work up to this bill. Omitting an item in a submitted bill counts as 0 executed; values cannot be negative. If cumulative work done exceeds the measured revised qty, the server flags it and keeps the negative balance."),
        prev ? h("div", { class: "row", style: "margin-bottom:8px" }, h("button", { onclick: copyPrev }, `Copy quantities from ${prev.bill}`)) : null,
        rows.length
          ? h("div", { class: "table-wrap", style: "max-height:60vh" }, h("table", { class: "edit progress-quantities" }, h("thead", {}, h("tr", {}, ["Item no.", "Section", "Description", "Unit", "Agreement qty", "Cumulative done qty", "Revised qty", "To be done"].map((t) => h("th", { class: ["Agreement qty", "Cumulative done qty", "Revised qty", "To be done"].includes(t) ? "num" : null }, t)))), h("tbody", {}, rows.map((it) => {
              const dl = devLines.get(it.code);
              const qInput = h("input", {
                value: fmt(bill.quantities[it.code]),
                inputmode: "decimal",
                "data-code": it.code,
                placeholder: "0 (if omitted)",
              });
              const mark = () => {
                const raw = bill.quantities[it.code];
                qInput.classList.toggle("bad", raw !== undefined && (!DECIMAL_TEXT.test(String(raw)) || String(raw).startsWith("-")));
              };
              qInput.addEventListener("change", () => {
                const v = figureText(qInput.value);
                if (v) bill.quantities[it.code] = v;
                else delete bill.quantities[it.code];
                qInput.value = fmt(bill.quantities[it.code]);
                mark();
                estimateChanged();
                drawBills();
              });
              mark();
              return h(
                "tr",
                { "data-code": it.code },
                h("td", {}, it.code, it.unknown ? h("span", { class: "err" }, " (unknown)") : null),
                h("td", {}, it.kind),
                h("td", {}, it.description),
                h("td", {}, it.unit),
                h("td", { class: "num" }, it.qty ?? "—"),
                h("td", { class: "num" }, qInput),
                h("td", { class: "num" }, dl?.revised_qty ?? "—"),
                h("td", { class: dl?.exceeds_revised ? "num warn" : "num" }, dl?.to_be_done_qty ?? "—"),
              );
            }))))
          : h("p", { class: "muted" }, "Add agreement or extra items first."),
      ),
    );
  };

  const drawBills = () => {
    billsBody.replaceChildren(
      ...bills.map((bill, i) => {
        const selectBtn = h("button", {
          class: i === state.progressBillIndex ? "small primary" : "small",
          onclick: () => {
            state.progressBillIndex = i;
            drawBills();
            drawQtyPanel();
          },
        }, i === state.progressBillIndex ? "Editing" : "Edit qty");
        const count = Object.keys(bill.quantities || {}).length;
        const nameInput = textInput(bill, "bill", { required: true, width: 120 });
        nameInput.addEventListener("change", () => {
          nameInput.closest("tr").dataset.bill = bill.bill || "";
          drawQtyPanel();
        });
        return h(
          "tr",
          { "data-bill": bill.bill, class: i === state.progressBillIndex ? "focus" : null },
          h("td", {}, String(i + 1)),
          h("td", {}, nameInput),
          h("td", {}, textInput(bill, "date", { width: 110, title: "YYYY-MM-DD" })),
          h("td", {}, textInput(bill, "entered_by", { width: 140 })),
          h("td", { class: "num" }, String(count)),
          h("td", {}, textInput(bill, "note", { width: 200 })),
          h("td", { class: "nowrap" }, selectBtn),
          listButtons(bills, i, () => {
            if (state.progressBillIndex !== null && state.progressBillIndex >= bills.length) {
              state.progressBillIndex = bills.length ? bills.length - 1 : null;
            }
            drawBills();
            drawQtyPanel();
          }, `bill ${bill.bill}`),
        );
      }),
    );
  };
  drawBills();
  drawQtyPanel();
  state.afterSave = showErrors;

  const addBill = addForm(
    [
      ["bill", "Bill label", "text", { required: true, width: 120, placeholder: "e.g. RA-1" }],
      ["date", "Date", "text", { width: 110, placeholder: "YYYY-MM-DD" }],
      ["entered_by", "Entered by", "text", { width: 140 }],
      ["note", "Note", "text", { width: 200 }],
    ],
    "Add bill",
    (entry) => {
      bills.push({ ...entry, quantities: {} });
      state.progressBillIndex = bills.length - 1;
      drawBills();
      drawQtyPanel();
    },
  );

  return [
    panel(
      "Progress bills (RA bills)",
      h("p", { class: "hint" }, "Record running account (RA) bills in chronological order; the last bill in this list is taken as cumulative work done to date. Saving checks that quantities are non-negative and flags unknown BOQ codes or cumulative decreases."),
      notice,
      errors,
      h("div", { class: "table-wrap" }, h("table", { class: "edit progress-bills" }, h("thead", {}, h("tr", {}, ["#", "Bill", "Date", "Entered by", "Items entered", "Note", "", ""].map((t) => h("th", { class: t === "Items entered" ? "num" : null }, t)))), billsBody)),
      addBill,
    ),
    qtyBox,
  ];
}

function originalImport() {
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm,.csv" });
  const out = h("div");
  const read = async (sheets) => {
    if (!file.files.length) return;
    if (!(await savedEstimate())) return;
    const chosen = file.files[0];
    const form = new FormData();
    form.append("file", chosen);
    for (const s of sheets || []) form.append("sheets", s);
    out.replaceChildren(h("p", { class: "muted" }, "Reading…"));
    try {
      const r = await api("POST", estimateUrl("/original/import"), form, true);
      out.replaceChildren(originalPreview(r, chosen, sheets, read));
    } catch (e) {
      setChildren(out, h("p", { class: "err" }, e.message), sheets ? h("button", { onclick: () => read(null) }, "Read every sheet") : null);
    }
  };
  file.addEventListener("change", () => read(null));
  return panel(
    "Import Original T.S. from file",
    h("p", { class: "hint" }, "Reads Original Technical Sanction (T.S.) quantities, rates and amounts from an Excel/CSV file (preferring Original T.S. / Sanction columns and leaving Agreement, Work Done or Revised columns unread). Only matching Agreement item numbers can be imported."),
    field("Original T.S. file", file),
    out,
  );
}

function originalPreview(r, file, sheets, reread) {
  const ticked = new Set(r.rows.filter((row) => row.addable).map((row) => row.key));
  const failed = h("div");
  const many = r.sheets.length > 1;
  const apply = async () => {
    if (!ticked.size) return toast("Tick the rows to import.");
    if (!(await savedEstimate())) return;
    const form = new FormData();
    form.append("file", file);
    for (const s of sheets || []) form.append("sheets", s);
    for (const row of r.rows) if (ticked.has(row.key)) form.append("rows", row.key);
    form.append("apply", "true");
    try {
      const done = await api("POST", estimateUrl("/original/import"), form, true);
      const n = done.imported;
      replaceEstimate(done.estimate, `Original T.S. imported from ${file.name}: ${n.items} added, ${n.updated} updated.`);
    } catch (e) {
      failed.replaceChildren(h("p", { class: "err" }, e.message), h("ul", { class: "issues err" }, (e.detail?.problems || []).map((p) => h("li", {}, p))));
    }
  };
  const LABELS = {
    update: ["warn", " updates existing Original T.S."],
    not_in_agreement: ["prov", " not in agreement"],
    unit_differs: ["err", " unit differs"],
    clash: ["warn", " number used twice"],
  };
  const body = r.rows.map((row) => h(
    "tr",
    { "data-key": row.key },
    h("td", {}, h("input", { type: "checkbox", checked: ticked.has(row.key), disabled: !row.addable, title: row.why, onchange: (e) => (e.target.checked ? ticked.add(row.key) : ticked.delete(row.key)) })),
    h("td", {}, row.code || "—", LABELS[row.state] ? h("span", { class: LABELS[row.state][0] }, LABELS[row.state][1]) : null),
    h("td", {}, row.description),
    h("td", {}, row.unit ?? (row.unit_text || "")),
    h("td", { class: "num" }, row.qty ?? (row.qty_text ? `${row.qty_text} ?` : "")),
    h("td", { class: "num" }, row.rate ?? (row.rate_text ? `${row.rate_text} ?` : "")),
    h("td", { class: "num" }, row.amount ?? (row.amount_text ? `${row.amount_text} ?` : "")),
    h("td", { class: row.amount_differs ? "num err" : "num" }, row.computed_amount ?? ""),
    h("td", { class: "notes" }, row.addable ? row.review_note || "" : h("span", { class: "err" }, row.why)),
  ));
  return h(
    "div",
    {},
    sheetPicker(r, reread),
    h("p", { class: "notes" }, `${r.rows.length} row(s) found${many ? ` across ${r.sheets.length} sheet(s)` : ""}. `, r.notes.join(" ")),
    h("div", { class: "table-wrap", style: "max-height:50vh" }, table(["", "Item no.", "Description", "Unit", "Orig T.S. qty", "Orig T.S. rate", "File amount", r.item_decimals === null ? "Computed" : `ROUND(qty × rate, ${r.item_decimals})`, "To check"], body, { class: "original-preview", num: ["Orig T.S. qty", "Orig T.S. rate", "File amount"] })),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: apply }, "Import ticked Original T.S. items")),
    failed,
  );
}

const APPLIES_TO = {
  both: "Executed & Revised (both)",
  executed: "Executed only",
  revised: "Revised only",
};

async function viewDeviation() {
  const draft = state.estimateDraft;
  draft.original = draft.original || [];
  draft.adjustments = draft.adjustments || [];
  const [errors, showErrors] = estimateErrorBox();
  const notice = estimateNotice();
  const out = h("div");
  const failed = h("p", { class: "err" });
  const origBody = h("tbody");
  const adjBody = h("tbody");

  const agrDesc = new Map((draft.agreement || []).filter((r) => !isHeading(r) && r.code).map((r) => [String(r.code), r.description || ""]));

  const drawOrig = () => {
    origBody.replaceChildren(
      ...draft.original.map((row, i) => {
        const code = textInput(row, "code", { required: true, width: 70 });
        code.addEventListener("change", () => (code.closest("tr").dataset.code = row.code || ""));
        return h(
          "tr",
          { "data-code": row.code },
          h("td", {}, code),
          h("td", { class: "notes" }, agrDesc.get(String(row.code)) || h("span", { class: "warn" }, "not in agreement")),
          h("td", { class: "num" }, figureInput(row, "qty")),
          h("td", { class: "num" }, figureInput(row, "rate")),
          h("td", {}, textInput(row, "remark")),
          listButtons(draft.original, i, drawOrig, `Original T.S. item ${row.code}`),
        );
      }),
    );
  };
  drawOrig();

  const seedOrig = () => {
    const have = new Set(draft.original.map((o) => String(o.code)));
    let added = 0;
    for (const r of draft.agreement || []) {
      if (!isHeading(r) && r.code && !have.has(String(r.code))) {
        draft.original.push({ code: String(r.code) });
        have.add(String(r.code));
        added += 1;
      }
    }
    if (!added) return toast("All agreement items are already listed.");
    drawOrig();
    estimateChanged();
  };

  const addOrig = addForm(
    [
      ["code", "Item no.", "text", { required: true, width: 70 }],
      ["qty", "Orig T.S. qty", "figure"],
      ["rate", "Orig T.S. rate", "figure"],
      ["remark", "Remark", "text", { width: 180 }],
    ],
    "Add Original T.S. item",
    (entry) => {
      if (draft.original.some((o) => String(o.code) === String(entry.code))) return `Item ${entry.code} is already in Original T.S.`;
      draft.original.push(entry);
      drawOrig();
    },
  );

  const drawAdj = () => {
    adjBody.replaceChildren(
      ...draft.adjustments.map((row, i) => {
        const appSel = h("select", {}, Object.entries(APPLIES_TO).map(([v, lbl]) => h("option", { value: v, selected: (row.applies_to || "both") === v }, lbl)));
        appSel.addEventListener("change", () => {
          row.applies_to = appSel.value;
          estimateChanged();
        });
        return h(
          "tr",
          { "data-adj": row.description },
          h("td", {}, textInput(row, "description", { required: true, width: 240 })),
          h("td", { class: "num" }, figureInput(row, "amount", { required: true, title: "Signed lump-sum amount in rupees; use negative for deductions/rebates" })),
          h("td", {}, appSel),
          h("td", {}, textInput(row, "citation", { width: 200 })),
          listButtons(draft.adjustments, i, drawAdj, `adjustment '${row.description}'`),
        );
      }),
    );
  };
  drawAdj();

  const addAdj = addForm(
    [
      ["description", "Description", "text", { required: true, width: 220 }],
      ["amount", "Amount (Rs.)", "figure", { required: true }],
      ["citation", "Citation", "text", { width: 180 }],
    ],
    "Add adjustment",
    (entry) => {
      draft.adjustments.push({ ...entry, applies_to: "both" });
      drawAdj();
    },
  );

  const runDeviation = async () => {
    if (!(await savedEstimate())) return;
    out.replaceChildren(h("p", { class: "muted" }, "Running deviation…"));
    try {
      state.estimateResult = await api("POST", estimateUrl("/takeoff"));
      if (state.estimateResult.deviation) {
        out.replaceChildren(deviationPanel(state.estimateResult.deviation));
      } else {
        out.replaceChildren(panel("Comparative Statement", h("p", { class: "muted" }, "Enter Original T.S. items, a Progress bill or an Adjustment to generate the Comparative Statement and Revised Abstract.")));
      }
    } catch (e) {
      state.estimateResult = null;
      out.replaceChildren(estimateBlocked(e));
    }
  };

  if (state.estimateResult?.deviation) {
    out.replaceChildren(deviationPanel(state.estimateResult.deviation));
  } else {
    out.replaceChildren(panel("Comparative Statement", h("p", { class: "muted" }, "Click 'Run deviation' to compute the Revised Abstract and Comparative Statement from the server.")));
  }
  state.afterSave = showErrors;

  return [
    panel(
      "Comparative & Deviation Statement",
      h("p", { class: "hint" }, "Saving and excess are both against the agreement quantity (MAX(Agreement - Revised, 0) and MAX(Revised - Agreement, 0)). Cumulative work done comes from the latest RA bill. All figures, charge chains, adjustments and comparative percentages are computed by the server."),
      notice,
      errors,
      h("div", { class: "row" },
        h("button", { class: "primary", onclick: runDeviation }, "Run deviation"),
        profilePicker(),
        h("button", { onclick: () => downloadFrom(estimateUrl(`/export.xlsx${exportProfileQuery()}`), "estimate.xlsx", failed) }, "Export Excel (Revised Abstract & Comparative)")),
      failed,
    ),
    out,
    panel(
      "Original Technical Sanction (T.S.)",
      h("p", { class: "hint" }, "Sanctioned quantities and rates by agreement item code. Leaving this table empty omits Original T.S. comparisons cleanly without treating them as 0."),
      h("div", { class: "table-wrap" }, h("table", { class: "edit original-ts" }, h("thead", {}, h("tr", {}, ["Item no.", "Agreement item", "Orig T.S. qty", "Orig T.S. rate", "Remark", ""].map((t) => h("th", { class: ["Orig T.S. qty", "Orig T.S. rate"].includes(t) ? "num" : null }, t)))), origBody)),
      addOrig,
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: seedOrig }, "Seed agreement item codes")),
    ),
    originalImport(),
    panel(
      "Section C adjustments (rebate / lump-sum)",
      h("p", { class: "hint" }, "Explicit signed lump-sum adjustments applied after Section A and B charges (e.g., rebate or escalation)."),
      h("div", { class: "table-wrap" }, h("table", { class: "edit adjustments" }, h("thead", {}, h("tr", {}, ["Description", "Amount (Rs.)", "Applies to", "Citation", ""].map((t) => h("th", { class: t === "Amount (Rs.)" ? "num" : null }, t)))), adjBody)),
      addAdj,
    ),
  ];
}

function deviationPanel(dev) {
  const moneyTd = (v, status, col) => h("td", { class: "num", "data-col": col, "data-value": v ?? "" }, v === null || v === undefined ? h("span", { class: "muted" }, "—") : money(v), status && status !== "CALCULATED" ? [" ", badge(status)] : null);
  const qtyTd = (v, col, warn = false) => h("td", { class: warn ? "num warn" : "num", "data-col": col, "data-value": v ?? "" }, v === null || v === undefined ? "—" : v);
  const sumRow = (label, v, extra = "") => h("tr", {}, h("td", {}, label), h("td", { class: "num total" }, v === null || v === undefined ? "—" : money(v)), h("td", { class: "notes" }, extra));
  const summaryRows = [
    sumRow("Original T.S. total", dev.original_total),
    sumRow("Agreement total", dev.agreement_total),
    sumRow(`Work done total${dev.latest_bill ? ` (${dev.latest_bill})` : ""}`, dev.done_total),
    sumRow("Work to be done total", dev.to_be_done_total),
    sumRow("Saving vs Agreement", dev.saving_total),
    sumRow("Excess vs Agreement", dev.excess_total),
    sumRow("Revised estimate total", dev.revised_total),
    sumRow("Executed vs Original T.S.", dev.executed_vs_original, dev.executed_vs_original_pct !== null && dev.executed_vs_original_pct !== undefined ? `${dev.executed_vs_original_pct}%` : ""),
    sumRow("Revised vs Original T.S.", dev.revised_vs_original, dev.revised_vs_original_pct !== null && dev.revised_vs_original_pct !== undefined ? `${dev.revised_vs_original_pct}%` : ""),
    sumRow("Revised vs Agreement", dev.revised_vs_agreement, dev.revised_vs_agreement_pct !== null && dev.revised_vs_agreement_pct !== undefined ? `${dev.revised_vs_agreement_pct}%` : ""),
  ];

  const rows = [];
  const addSection = (sec, headingLabel, isAgr) => {
    if (!sec) return;
    rows.push(h("tr", { class: "heading-row" }, h("td", { colspan: 18 }, headingLabel)));
    for (const ln of sec.lines) {
      rows.push(h(
        "tr",
        { "data-item": ln.code },
        h("td", {}, ln.code),
        h("td", {}, ln.description),
        h("td", {}, ln.unit),
        qtyTd(isAgr ? ln.original_qty : null, "orig-qty"),
        moneyTd(isAgr ? ln.original_amount : null, null, "orig-amt"),
        qtyTd(isAgr ? ln.agreement_qty : null, "agr-qty"),
        h("td", { class: "num" }, fmt(ln.rate)),
        moneyTd(isAgr ? ln.agreement_amount : null, null, "agr-amt"),
        qtyTd(ln.done_qty, "done-qty"),
        moneyTd(ln.done_amount, null, "done-amt"),
        qtyTd(ln.to_be_done_qty, "tbd-qty", ln.exceeds_revised),
        moneyTd(ln.to_be_done_amount, null, "tbd-amt"),
        qtyTd(isAgr ? ln.saving_qty : null, "saving-qty"),
        moneyTd(isAgr ? ln.saving_amount : null, null, "saving-amt"),
        qtyTd(isAgr ? ln.excess_qty : null, "excess-qty"),
        moneyTd(isAgr ? ln.excess_amount : null, null, "excess-amt"),
        qtyTd(ln.revised_qty, "rev-qty"),
        moneyTd(ln.revised_amount, ln.status, "rev-amt"),
      ));
    }
    const pushTotalRow = (label, getVal, getStatus, totalCls = false) => {
      rows.push(h(
        "tr",
        { class: totalCls ? "total" : "sub" },
        h("td", { colspan: 4 }, label),
        moneyTd(isAgr ? getVal(sec.original) : null, isAgr ? getStatus(sec.original) : null),
        h("td"),
        h("td"),
        moneyTd(isAgr ? getVal(sec.agreement) : null, isAgr ? getStatus(sec.agreement) : null),
        h("td"),
        moneyTd(getVal(sec.done), getStatus(sec.done)),
        h("td"),
        moneyTd(getVal(sec.to_be_done), getStatus(sec.to_be_done)),
        h("td"),
        moneyTd(isAgr ? getVal(sec.saving) : null, isAgr ? getStatus(sec.saving) : null),
        h("td"),
        moneyTd(isAgr ? getVal(sec.excess) : null, isAgr ? getStatus(sec.excess) : null),
        h("td"),
        moneyTd(getVal(sec.revised), getStatus(sec.revised)),
      ));
    };
    pushTotalRow(isAgr ? "Subtotal — Agreement items" : "Subtotal — Extra items", (c) => c?.items_total, (c) => c?.status);
    sec.charges.forEach((ch, idx) => {
      pushTotalRow(`${ch.name} (${ch.percent}% of ${ch.base})`, (c) => c?.charges?.[idx], () => null);
    });
    if (sec.charges.length) {
      pushTotalRow(isAgr ? "Total with charges — Agreement" : "Total with charges — Extra", (c) => c?.with_charges, (c) => c?.status, true);
    }
  };

  addSection(dev.agreement, "A. Agreement items", true);
  addSection(dev.extra, dev.agreement ? "B. Extra items" : "A. Extra items", false);
  if (dev.adjustments.length) {
    rows.push(h("tr", { class: "heading-row" }, h("td", { colspan: 18 }, "Section C adjustments")));
    for (const adj of dev.adjustments) {
      rows.push(h("tr", {}, h("td", { colspan: 8 }, adj.description, adj.citation ? h("span", { class: "prov" }, ` (${adj.citation})`) : null), h("td"), moneyTd(adj.executed_amount), h("td", { colspan: 7 }), moneyTd(adj.revised_amount)));
    }
    rows.push(h("tr", { class: "total" }, h("td", { colspan: 8 }, "Total adjustments"), h("td"), moneyTd(dev.adjustments_executed), h("td", { colspan: 7 }), moneyTd(dev.adjustments_revised)));
  }

  return h(
    "div",
    {},
    panel(
      "Deviation Summary",
      h("p", { class: "notes" }, `Status: `, badge(dev.status), dev.latest_bill ? ` · latest bill ${dev.latest_bill}${dev.latest_bill_date ? ` (${dev.latest_bill_date})` : ""}` : " · no progress bill yet"),
      h("div", { class: "table-wrap" }, table(["Metric", "Amount (Rs.)", "% Deviation"], summaryRows, { class: "deviation-summary", num: ["Amount (Rs.)", "% Deviation"] })),
    ),
    panel(
      "Comparative & Deviation Table",
      h("div", { class: "table-wrap", style: "max-height:65vh" }, table(
        ["Code", "Description", "Unit", "Orig qty", "Orig amt", "Agr qty", "Rate", "Agr amt", "Done qty", "Done amt", "To be done qty", "To be done amt", "Saving qty", "Saving amt", "Excess qty", "Excess amt", "Revised qty", "Revised amt"],
        rows,
        { class: "deviation-table", num: ["Orig qty", "Orig amt", "Agr qty", "Rate", "Agr amt", "Done qty", "Done amt", "To be done qty", "To be done amt", "Saving qty", "Saving amt", "Excess qty", "Excess amt", "Revised qty", "Revised amt"] },
      )),
    ),
  );
}

// ---------------------------------------------------------------------------------------------
// Materials consumption statement (M7e): explicit materials, cited coefficients, and server
// calculations across all blocks and per block (zero default coefficients).

function optIntInput(obj, key, title = null) {
  const input = h("input", { value: fmt(obj[key]), inputmode: "numeric", style: "max-width:72px", title });
  const mark = () => {
    const v = obj[key];
    input.classList.toggle("bad", v !== undefined && (!Number.isInteger(Number(v)) || Number(v) < 0 || Number(v) > 6));
  };
  input.addEventListener("change", () => {
    const raw = input.value.trim();
    if (!raw) delete obj[key];
    else if (/^\d+$/.test(raw)) obj[key] = Number.parseInt(raw, 10);
    else obj[key] = raw;
    input.value = fmt(obj[key]);
    mark();
    estimateChanged();
  });
  mark();
  return input;
}

async function viewMaterials() {
  const draft = state.estimateDraft;
  draft.materials = draft.materials || [];
  draft.consumption = draft.consumption || [];
  const mats = draft.materials;
  const rules = draft.consumption;
  const [errors, showErrors] = estimateErrorBox();
  const out = h("div");
  const failed = h("p", { class: "err" });
  const matsBox = h("div");
  const rulesBox = h("div");

  const contractDesc = new Map([
    ...(draft.agreement || []).filter((r) => !isHeading(r) && r.code).map((r) => [String(r.code), r.description || ""]),
    ...(draft.extra_items || []).filter((r) => r.code).map((r) => [String(r.code), r.description || ""]),
  ]);
  const measuredDesc = new Map((state.estimateResult?.items || []).map((i) => [String(i.code), i.description || ""]));

  const drawRules = () => {
    const theadCols = [
      "Item no.",
      "Description",
      "Expected unit",
      ...mats.map((m) => `${m.name} (${m.unit})`),
      "Citation",
      "Review note",
      "",
    ];
    const tbody = h(
      "tbody",
      {},
      rules.map((row, i) => {
        row.coefficients = row.coefficients || {};
        const codeIn = textInput(row, "code", { required: true, width: 70 });
        codeIn.addEventListener("change", () => (codeIn.closest("tr").dataset.code = row.code || ""));
        const unitSel = h("select", {}, h("option", { value: "" }, "(from blocks)"), UNITS.map((u) => h("option", { value: u, selected: row.unit === u }, u)));
        unitSel.addEventListener("change", () => {
          if (unitSel.value) row.unit = unitSel.value;
          else delete row.unit;
          estimateChanged();
        });
        const note = row.review_note
          ? h(
              "span",
              {},
              h("span", { class: "warn" }, row.review_note),
              " ",
              h("button", {
                class: "small",
                onclick: () => {
                  delete row.review_note;
                  drawRules();
                  estimateChanged();
                },
              }, "Clear"),
            )
          : "";
        return h(
          "tr",
          { "data-code": row.code },
          h("td", {}, codeIn),
          h("td", { class: "notes" }, measuredDesc.get(String(row.code)) || contractDesc.get(String(row.code)) || ""),
          h("td", {}, unitSel),
          ...mats.map((m) => {
            const inp = h("input", { value: fmt(row.coefficients[m.id]), inputmode: "decimal", "data-mat": m.id });
            const mark = () => {
              const raw = row.coefficients[m.id];
              inp.classList.toggle("bad", raw !== undefined && (!DECIMAL_TEXT.test(String(raw)) || String(raw).startsWith("-")));
            };
            inp.addEventListener("change", () => {
              const v = figureText(inp.value);
              if (v) row.coefficients[m.id] = v;
              else delete row.coefficients[m.id];
              inp.value = fmt(row.coefficients[m.id]);
              mark();
              estimateChanged();
            });
            mark();
            return h("td", { class: "num" }, inp);
          }),
          h("td", {}, textInput(row, "citation", { width: 160, title: "Required source citation (e.g. CPWD DAR 2021)" })),
          h("td", { class: "notes" }, note),
          listButtons(rules, i, drawRules, `consumption item ${row.code}`),
        );
      }),
    );

    const addRule = addForm(
      [
        ["code", "Item no.", "text", { required: true, width: 70 }],
        ["unit", "Expected unit", "unit"],
        ["citation", "Citation", "text", { width: 180, placeholder: "e.g. CPWD DAR 2021" }],
      ],
      "Add item row",
      (entry) => {
        if (rules.some((r) => String(r.code) === String(entry.code))) return `Item ${entry.code} is already listed.`;
        rules.push({ ...entry, coefficients: {} });
        drawRules();
      },
    );

    const seedItems = async () => {
      if (!(await savedEstimate())) return;
      let result = state.estimateResult;
      if (!result) {
        try {
          result = await api("POST", estimateUrl("/takeoff"));
          state.estimateResult = result;
        } catch (_) {}
      }
      const have = new Set(rules.map((r) => String(r.code)));
      let added = 0;
      for (const it of result?.items || []) {
        if (!have.has(String(it.code))) {
          measuredDesc.set(String(it.code), it.description || "");
          rules.push({ code: String(it.code), unit: it.unit, coefficients: {} });
          have.add(String(it.code));
          added += 1;
        }
      }
      for (const r of [...(draft.agreement || []), ...(draft.extra_items || [])]) {
        if (!isHeading(r) && r.code && !have.has(String(r.code))) {
          rules.push({ code: String(r.code), ...(r.unit ? { unit: r.unit } : {}), coefficients: {} });
          have.add(String(r.code));
          added += 1;
        }
      }
      if (!added) return toast("All BOQ items are already listed.");
      drawRules();
      estimateChanged();
    };

    rulesBox.replaceChildren(
      panel(
        "Item consumption coefficients",
        h("p", { class: "hint" }, "Enter material coefficients per unit of each BOQ item alongside a cited source (for example CPWD DAR 2021). Items or materials without a cited source stay NEEDS_REVIEW. Leaving Cement out when paid under an extra-cement item excludes it cleanly."),
        mats.length
          ? [
              h("div", { class: "table-wrap", style: "max-height:55vh" }, h("table", { class: "edit consumption-rules" }, h("thead", {}, h("tr", {}, theadCols.map((t) => h("th", {}, t)))), tbody)),
              addRule,
              h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: seedItems }, "Seed measured & agreement BOQ items")),
            ]
          : h("p", { class: "muted" }, "Add at least one material above before entering item coefficients."),
      ),
    );
  };

  const drawMats = () => {
    const tbody = h(
      "tbody",
      {},
      mats.map((row, i) => {
        const idInput = h("input", { value: fmt(row.id), style: "min-width:90px" });
        idInput.addEventListener("change", () => {
          const oldId = row.id;
          const newId = idInput.value.trim();
          if (!newId) {
            idInput.value = fmt(oldId);
            return;
          }
          row.id = newId;
          idInput.closest("tr").dataset.mat = newId;
          if (oldId && oldId !== newId) {
            for (const rule of rules) {
              if (rule.coefficients && oldId in rule.coefficients) {
                rule.coefficients[newId] = rule.coefficients[oldId];
                delete rule.coefficients[oldId];
              }
            }
          }
          drawRules();
          estimateChanged();
        });
        const move = (to) => () => {
          mats.splice(to, 0, ...mats.splice(i, 1));
          drawMats();
          drawRules();
          estimateChanged();
        };
        return h(
          "tr",
          { "data-mat": row.id },
          h("td", {}, idInput),
          h("td", {}, textInput(row, "name", { required: true, width: 130 })),
          h("td", {}, textInput(row, "unit", { required: true, width: 70 })),
          h("td", {}, textInput(row, "display_unit", { width: 90, title: "Optional reporting unit (e.g. Thousand or MT)" })),
          h("td", { class: "num" }, figureInput(row, "divisor", { title: "Positive divisor to convert unit total to reporting unit (e.g. 1000)" })),
          h("td", { class: "num" }, optIntInput(row, "decimals", "Line decimals (0..6)")),
          h("td", { class: "num" }, optIntInput(row, "display_decimals", "Reporting unit decimals (0..6)")),
          h("td", {}, textInput(row, "citation", { width: 160, title: "Source specification / schedule" })),
          h(
            "td",
            { class: "nowrap" },
            h("button", { class: "small", disabled: i === 0, onclick: move(i - 1) }, "↑"),
            " ",
            h("button", { class: "small", disabled: i === mats.length - 1, onclick: move(i + 1) }, "↓"),
            " ",
            h("button", {
              class: "small danger",
              onclick: async () => {
                if (!(await ask(`Remove material '${row.name}'? Its item coefficients will also be cleared.`, { yes: "Remove", danger: true }))) return;
                const removed = mats.splice(i, 1)[0];
                for (const rule of rules) {
                  if (rule.coefficients) delete rule.coefficients[removed.id];
                }
                drawMats();
                drawRules();
                estimateChanged();
              },
            }, "Remove"),
          ),
        );
      }),
    );

    const addMat = addForm(
      [
        ["id", "ID", "text", { required: true, width: 85, placeholder: "bricks" }],
        ["name", "Name", "text", { required: true, width: 120, placeholder: "Bricks" }],
        ["unit", "Unit", "text", { required: true, width: 70, placeholder: "Nos" }],
        ["display_unit", "Report unit", "text", { width: 90, placeholder: "Thousand" }],
        ["divisor", "Divisor", "figure", { width: 75, placeholder: "1000" }],
        ["citation", "Citation", "text", { width: 160, placeholder: "CPWD DAR 2021" }],
      ],
      "Add material",
      (entry) => {
        if (mats.some((m) => m.id.toLowerCase() === entry.id.toLowerCase())) return `Material id '${entry.id}' already exists.`;
        mats.push(entry);
        drawMats();
        drawRules();
      },
    );

    matsBox.replaceChildren(
      panel(
        "Materials tracked",
        h("p", { class: "hint" }, "Define only the materials you want in the consumption statement (for instance Bricks, Sand, Aggregate, Cement), with units and optional reporting-unit divisor (for example Nos -> Thousand ÷ 1000)."),
        h("div", { class: "table-wrap" }, h("table", { class: "edit materials-specs" }, h("thead", {}, h("tr", {}, ["ID", "Material", "Unit", "Reporting unit", "Divisor", "Decimals", "Disp dec", "Citation", ""].map((t) => h("th", {}, t)))), tbody)),
        addMat,
      ),
    );
  };

  drawMats();
  drawRules();

  const runCons = async () => {
    if (!(await savedEstimate())) return;
    out.replaceChildren(h("p", { class: "muted" }, "Running materials consumption…"));
    try {
      state.estimateResult = await api("POST", estimateUrl("/takeoff"));
      if (state.estimateResult.consumption) {
        out.replaceChildren(consumptionPanel(state.estimateResult.consumption));
      } else {
        out.replaceChildren(panel("Materials Consumption Statement", h("p", { class: "muted" }, "Add materials and coefficients below to compute consumption.")));
      }
    } catch (e) {
      state.estimateResult = null;
      out.replaceChildren(estimateBlocked(e));
    }
  };

  if (state.estimateResult?.consumption) {
    out.replaceChildren(consumptionPanel(state.estimateResult.consumption));
  } else {
    out.replaceChildren(panel("Materials Consumption Statement", h("p", { class: "muted" }, "Click 'Run materials consumption' to compute material requirements from the server.")));
  }
  state.afterSave = showErrors;

  return [
    panel(
      "Materials Consumption Statement",
      h("p", { class: "hint" }, "Multiplies each block's and the estimate's measured BOQ quantities by explicit cited coefficients on the server; zero default coefficients are assumed."),
      errors,
      h("div", { class: "row" },
        h("button", { class: "primary", onclick: runCons }, "Run materials consumption"),
        profilePicker(),
        h("button", { onclick: () => downloadFrom(estimateUrl(`/export.xlsx${exportProfileQuery()}`), "estimate.xlsx", failed) }, "Export Excel (Materials Consumption)")),
      failed,
    ),
    out,
    matsBox,
    rulesBox,
  ];
}

function consumptionPanel(cons) {
  const numCols = [];
  for (const m of cons.materials) {
    numCols.push(`${m.name} coeff`, `${m.name} (${m.unit})`);
  }
  const makeRows = (lines, totals) => [
    ...lines.map((ln) => {
      const cells = [];
      for (const m of totals) {
        const mv = ln.values?.[m.material_id];
        cells.push(h("td", { class: "num" }, mv ? mv.coefficient : ""));
        cells.push(h("td", { class: "num", "data-mat": m.material_id }, mv?.qty ?? (mv ? "—" : "")));
      }
      return h(
        "tr",
        { "data-item": ln.code },
        h("td", {}, ln.code),
        h("td", {}, ln.description),
        h("td", {}, ln.unit ?? ""),
        h("td", { class: "num" }, ln.quantity ?? "—"),
        ...cells,
        h("td", {}, badge(ln.status)),
        h("td", { class: "notes" }, ln.remark ?? ""),
      );
    }),
    h(
      "tr",
      { class: "total" },
      h("td", { colspan: 4 }, "Total"),
      ...totals.flatMap((m) => [
        h("td"),
        h("td", { class: "num", "data-total-mat": m.material_id }, m.total ?? "—"),
      ]),
      h("td", {}, badge(cons.status)),
      h("td"),
    ),
    ...(totals.some((m) => m.display_unit)
      ? [
          h(
            "tr",
            { class: "sub total" },
            h("td", { colspan: 4 }, "In reporting unit"),
            ...totals.flatMap((m) => [
              h("td", {}, m.display_unit ?? ""),
              h("td", { class: "num", "data-display-mat": m.material_id }, m.display_total ?? ""),
            ]),
            h("td"),
            h("td"),
          ),
        ]
      : []),
  ];

  const headers = ["BOQ no.", "Description", "Unit", "Measured qty", ...numCols, "Status", "Remark"];
  return h(
    "div",
    {},
    panel(
      "Material Totals — All Blocks",
      h("div", { class: "table-wrap" }, table(
        ["Material", "Unit", "Total qty", "Report unit", "Report qty", "Status", "Citation"],
        cons.materials.map((m) => h(
          "tr",
          { "data-mat-total": m.material_id },
          h("td", {}, m.name),
          h("td", {}, m.unit),
          h("td", { class: "num total" }, m.total ?? "—"),
          h("td", {}, m.display_unit ?? ""),
          h("td", { class: "num total" }, m.display_total ?? ""),
          h("td", {}, badge(m.status)),
          h("td", { class: "notes" }, m.citation ?? h("span", { class: "warn" }, "no citation")),
        )),
        { class: "consumption-totals", num: ["Total qty", "Report qty"] },
      )),
    ),
    panel(
      "Breakdown by BOQ item (all blocks combined)",
      h("div", { class: "table-wrap", style: "max-height:55vh" }, table(headers, makeRows(cons.lines, cons.materials), { class: "consumption-combined", num: ["Measured qty", ...numCols] })),
    ),
    ...cons.blocks.map((b) => panel(
      `Block ${b.block_id}: ${b.block_name}`,
      h("div", { class: "table-wrap", style: "max-height:45vh" }, table(headers, makeRows(b.lines, b.totals), { class: "consumption-block", num: ["Measured qty", ...numCols] })),
    )),
  );
}

// ---------------------------------------------------------------------------------------------
// Copilot (AI, Phase 4): questions about the open project in plain words, answered from
// BuildMetric's own data, in a drawer that stays open across the tabs. The server looks up what a
// question names, asks the AI once or twice and checks the answer (cites, figures); a list the AI
// wants shown is run by the server and shown as BuildMetric's rows; a change it proposes changes
// nothing until a person applies it here. Answers are text, never inserted as HTML.

const copilot = { pid: null, open: false, view: null, cid: null, timer: null, notice: null, sending: false, draft: "", seen: "" };
const CITE_WORDS = { line: "", item: "Item ", entry: "", level: "Level ", drawing: "Drawing ", shape: "", finding: "", rule: "Rule " };
const CHANGE_WORDS = { proposed: "Proposed", applied: "Applied", dismissed: "Dismissed", refused: "Not applied" };

function renderCopilot() {
  const button = document.getElementById("copilot-toggle");
  const box = document.getElementById("copilot");
  const here = Boolean(state.pid) && !needsSignIn();
  if (copilot.pid !== state.pid) {
    clearTimeout(copilot.timer);
    Object.assign(copilot, { pid: state.pid, view: null, cid: null, notice: null, draft: "", seen: "" });
    if (copilot.open && here) loadCopilot();
  }
  const open = copilot.open && here;
  box.hidden = !open;
  button.hidden = !here || open; // the drawer has its own close button
  document.body.classList.toggle("with-copilot", open);
  button.setAttribute("aria-expanded", String(open));
  placeCopilot();
}

// The drawer starts below the top bar, which wraps to two lines on a narrow window.
function placeCopilot() {
  const bar = document.querySelector(".topbar");
  if (bar) document.documentElement.style.setProperty("--topbar-height", `${bar.offsetHeight}px`);
}
window.addEventListener("resize", placeCopilot);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && copilot.open && !document.getElementById("copilot")?.hidden && document.activeElement?.tagName !== "SELECT") {
    copilot.open = false;
    renderCopilot();
    document.getElementById("copilot-toggle")?.focus();
  }
});

function toggleCopilot() {
  copilot.open = !copilot.open;
  renderCopilot();
  if (copilot.open) loadCopilot();
}

async function loadCopilot(cid = copilot.cid) {
  const pid = state.pid;
  if (!pid) return;
  try {
    const view = await api("GET", projectUrl(cid ? `/copilot/${encodeURIComponent(cid)}` : "/copilot"));
    if (pid !== state.pid) return;
    copilot.view = view;
    copilot.cid = view.conversation?.id ?? null;
  } catch (e) {
    if (pid !== state.pid) return;
    if (cid && e.status === 404) return loadCopilot(null);
    copilot.notice = h("p", { class: "err" }, e.message);
  }
  drawCopilot();
  pollCopilot();
}

// While a question of this conversation is being answered, it is asked for every 1.5 seconds.
function pollCopilot() {
  clearTimeout(copilot.timer);
  const turns = copilot.view?.conversation?.turns || [];
  if (!copilot.open || !turns.some((t) => t.status === "asking")) return;
  const pid = state.pid;
  copilot.timer = setTimeout(() => {
    if (copilot.open && pid === state.pid) loadCopilot();
  }, 1500);
}

async function askCopilot(question) {
  await flush();
  copilot.sending = true;
  drawCopilot();
  try {
    copilot.view = await api("POST", projectUrl("/copilot"), { question, conversation: copilot.cid });
    copilot.cid = copilot.view.conversation.id;
    copilot.notice = null;
    copilot.draft = "";
  } catch (e) {
    copilot.notice = h("p", { class: "err" }, e.message);
  }
  copilot.sending = false;
  drawCopilot();
  pollCopilot();
}

async function decideCopilot(changes, apply) {
  await flush();
  try {
    const r = await api("POST", projectUrl(`/copilot/${encodeURIComponent(copilot.cid)}/decide`), { keys: changes.map((c) => c.key), apply });
    copilot.view = r;
    const d = r.done;
    const refused = Object.entries(d.refused);
    const drawing = (did) => state.meta.drawings.find((x) => x.id === did);
    copilot.notice = h(
      "div",
      {},
      h("p", { class: "notice" },
        apply ? `${d.applied.length} applied. ` : `${changes.length} dismissed. `,
        d.model_changed ? "The model has them with a review note: their lines stay NEEDS REVIEW until you clear it. " : null,
        d.drawings.length ? ["Names and tags are on the drawing now: apply it to its level again to bring them into the model (",
          d.drawings.map((did, i) => [i ? "; " : "", h("a", { onclick: () => go("drawings", did) }, drawing(did)?.filename ?? did)]), "). "] : null),
      refused.length ? h("ul", { class: "issues" }, refused.map(([key, why]) => h("li", { class: "warn" }, `${changes.find((c) => c.key === key)?.text ?? key}: ${why}.`))) : null,
    );
    if (d.model_changed || d.drawings.length) {
      await loadProject(state.pid); // the takeoff shown is dropped (modelChanged)
      state.evidence = null;
      render(); // the page shows the project as it is now
    }
  } catch (e) {
    copilot.notice = h("p", { class: "err" }, e.message);
  }
  drawCopilot();
}

/** Opens what an answer points to: a takeoff line, an item, an entry's row, a drawing. */
async function openRef(r) {
  await flush();
  if (r.kind === "line") return openLine(r.ref);
  if (r.kind === "item") return openItem(r.ref);
  if (r.kind === "level" || r.kind === "rule") return go("project");
  if (r.kind === "drawing") return go("drawings", r.ref);
  if (r.kind === "shape") return go("drawings", r.drawing);
  if (r.kind === "finding") return go("check");
  return showRow(r.ref);
}

async function openLine(ref) {
  let result = state.result;
  if (!result) {
    try {
      result = await takeoffNow();
    } catch (e) {
      return toastError(e.message);
    }
  }
  const found = result.items.flatMap((item) => item.lines.filter((ln) => ln.id === ref).map((ln) => ({ item, ln })));
  if (!found.length) return toast(`${ref} is not in the takeoff now.`);
  showLines(found);
}

function refButton(r) {
  const title = { line: "Open the line in the Takeoff tab", item: "Open the item's lines", drawing: "Open the drawing", shape: "Open the drawing it is on", finding: "Open the Check tab", level: "Open the Project tab", rule: "Open the Project tab" }[r.kind] || "Open its row";
  return h("button", { class: "small", type: "button", title, onclick: () => openRef(r) }, `${CITE_WORDS[r.kind] ?? ""}${r.ref}`);
}

function copilotTable(found) {
  const t = found.table;
  if (!t) return null;
  const rows = t.rows.map((cells, i) => {
    const opens = t.opens?.[i];
    return h("tr", opens ? { class: "clickable", title: "Open it", onclick: () => openRef(opens) } : {}, cells.map((c) => h("td", {}, c)));
  });
  return h("div", { class: "cp-table table-wrap" }, table(t.columns, rows), t.more ? h("p", { class: "cp-meta" }, `${t.more} more row(s) not shown.`) : null);
}

// A change over a filter: the entries BuildMetric found for it (by code), each as it is now and as
// it would be, and those it leaves as they are. Applied in one decision, or not at all.
function bulkPreview(c) {
  const left = c.skipped || [];
  return h("div", { class: "cp-bulk", "data-bulk": c.key },
    h("p", { class: "cp-meta" }, `BuildMetric found ${c.matched.length} by the filter; ${c.entries.length} would change, each with a review note. Applied together, or not at all: if any of them changes first, it is refused.`),
    h("ul", { class: "cp-entries" }, c.entries.map((e) => h("li", {}, h("a", { onclick: () => showRow(e.target) }, e.target), ` ${e.text.replace(/^[^:]*: /, "")}`))),
    left.length ? h("details", {}, h("summary", { class: "cp-meta" }, `Left as they are (${left.length})`), h("ul", { class: "issues" }, left.map((x) => h("li", {}, `${x.text}: ${x.why}.`)))) : null);
}

function drawTurn(conversation, turn) {
  const mayEdit = allowed("project.edit");
  const when = turn.at ? new Date(turn.at).toLocaleString() : "";
  const parts = [h("p", { class: "cp-q" }, turn.question), h("p", { class: "cp-meta" }, `${turn.by ? `${turn.by}, ` : ""}${when}`)];
  if (turn.status === "asking") parts.push(h("p", { class: "muted" }, "Answering… BuildMetric looks up what you named, then asks the AI once or twice."));
  if (turn.status === "failed" || turn.status === "interrupted") parts.push(h("p", { class: "warn" }, turn.message || "Not answered."));
  if (turn.status === "answered") {
    parts.push(h("p", { class: "cp-a" }, turn.answer || h("span", { class: "muted" }, "(no answer)")));
    if (turn.unsure) parts.push(h("p", { class: "cp-meta" }, `Not in BuildMetric's data: ${turn.unsure}`));
    if (turn.figures.length) parts.push(h("p", { class: "warn", "data-figures": "" }, `Figures not in BuildMetric's data (the AI's own, not computed by BuildMetric): ${turn.figures.join(", ")}. Check them before you rely on them.`));
    if (turn.cites.length) parts.push(h("div", { class: "cp-cites" }, turn.cites.map(refButton)));
    if (turn.cites_dropped.length) parts.push(h("p", { class: "cp-meta" }, `Cited but not in what BuildMetric sent, so left out: ${turn.cites_dropped.join(", ")}.`));
    for (const found of turn.shown) {
      parts.push(h("h4", {}, `${found.title} (BuildMetric's rows)`), found.error ? h("p", { class: "warn" }, `Not found: ${found.error}`) : copilotTable(found));
    }
    const proposed = turn.changes.filter((c) => c.status === "proposed");
    for (const c of turn.changes) {
      parts.push(h("div", { class: `cp-change ${c.status}`, "data-change": c.key },
        h("div", {}, h("strong", {}, c.text)),
        c.why ? h("div", { class: "cp-meta" }, c.why) : null,
        c.warnings.map((w) => h("div", { class: "warn" }, w)),
        c.op === "set_where" ? bulkPreview(c) : null,
        h("div", { class: "row" },
          h("span", { class: "cp-meta" }, CHANGE_WORDS[c.status], c.decided?.by ? ` by ${c.decided.by}` : "", c.decided?.why ? `: ${c.decided.why}` : ""),
          c.status === "proposed" && mayEdit ? [
            h("button", { class: "small primary", type: "button", onclick: () => decideCopilot([c], true) }, c.op === "set_where" ? `Apply to all ${c.entries.length}` : "Apply"),
            h("button", { class: "small", type: "button", onclick: () => decideCopilot([c], false) }, "Dismiss"),
          ] : null)));
    }
    if (proposed.length > 1 && mayEdit) parts.push(h("div", { class: "row" }, h("button", { type: "button", onclick: () => decideCopilot(proposed, true) }, `Apply all ${proposed.length}`)));
    if (turn.changes.length && !mayEdit) parts.push(h("p", { class: "cp-meta" }, "Your role cannot change the project: someone who may edit it applies these."));
    if (turn.set_aside.length) {
      parts.push(h("details", {}, h("summary", { class: "cp-meta" }, `Set aside by BuildMetric (${turn.set_aside.length})`),
        h("ul", { class: "issues" }, turn.set_aside.map((x) => h("li", {}, `${x.text}: ${x.why}.`)))));
    }
    const chars = turn.sent.reduce((n, x) => n + x.chars, 0);
    parts.push(h("details", { class: "cp-sent" },
      h("summary", { class: "cp-meta" }, turn.requests ? `Sent: ${chars.toLocaleString()} characters · ${turn.requests} request(s)` : "Answered from an earlier answer: nothing sent"),
      h("ul", { class: "issues cp-meta" }, turn.sent.map((x) => h("li", {}, `${x.what}${x.chars ? ` (${x.chars.toLocaleString()} characters)` : ""}`)),
        turn.looked.filter((f) => f.error).map((f) => h("li", {}, `${f.title}: ${f.error}`)))));
  }
  return h("div", { class: "cp-turn", "data-turn": turn.id }, parts);
}

function drawCopilot() {
  const box = document.getElementById("copilot");
  if (box.hidden) return;
  const view = copilot.view;
  const conversation = view?.conversation;
  const select = h("select", { "aria-label": "Conversation", onchange: (e) => {
    copilot.cid = e.target.value || null;
    copilot.notice = null;
    if (copilot.cid) loadCopilot(copilot.cid);
    else {
      copilot.view = { ...copilot.view, conversation: null };
      drawCopilot();
    }
  } },
  h("option", { value: "" }, "New conversation"),
  (view?.conversations || []).map((c) => h(
    "option",
    { value: c.id, title: `${c.title} (${c.questions})`, selected: c.id === copilot.cid ? true : null },
    `${c.title.length > 48 ? `${c.title.slice(0, 45)}…` : c.title} (${c.questions})`,
  )));
  const head = h("header", {}, h("h2", {}, "Copilot"), select, h("button", { class: "small", type: "button", title: "Close", onclick: toggleCopilot }, "×"));
  const turns = h("div", { class: "cp-turns" });
  const ai = view?.ai;
  let blocked = null;
  if (!view) blocked = h("p", { class: "muted" }, "Loading…");
  else if (!ai.enabled) blocked = h("p", { class: "muted" }, AI_OFF);
  else if (!ai.consent) blocked = h("p", { class: "muted" }, "AI is not allowed for this project. ", h("a", { onclick: () => go("prepare") }, "An owner allows it on the Prepare tab"), ".");
  else if (ai.blocked) blocked = clientDataBlocked();
  else if (!allowed("project.ai")) blocked = h("p", { class: "muted" }, "Your role cannot ask the AI helper; you can read the conversations.");
  appendAll(turns, [
    conversation ? null : h("div", {},
      h("p", { class: "hint" }, "Ask about this project in plain words: why a line needs review, which rooms have no skirting, how an item was measured, why an opening was not deducted. You can ask for a change too (set the plaster height to 3000 on GF, name space S5 STORE): it is proposed, and changes nothing until someone who may edit the project applies it."),
      h("p", { class: "hint" }, "Answers come from BuildMetric's own data; every quantity is BuildMetric's. Lists are shown as BuildMetric's rows, and figures the AI wrote that are not in the data are pointed out.")),
    conversation ? conversation.turns.map((t) => drawTurn(conversation, t)) : null,
    copilot.notice,
  ]);
  const asking = Boolean(view?.asking);
  const text = h("textarea", { id: "copilot-question", placeholder: "Ask about this project…", maxlength: 1000, disabled: Boolean(blocked) || copilot.sending ? true : null, oninput: (e) => { copilot.draft = e.target.value; } });
  text.value = copilot.draft;
  const submit = (e) => {
    e.preventDefault();
    const question = text.value.trim();
    if (question && !copilot.sending) askCopilot(question);
  };
  text.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit(e);
  });
  const full = (conversation?.turns.length ?? 0) >= 40;
  const form = h("form", { onsubmit: submit },
    blocked,
    full ? h("p", { class: "cp-meta" }, "This conversation is full: start a new one.") : null,
    text,
    h("div", { class: "row" },
      h("button", { class: "primary", type: "submit", disabled: Boolean(blocked) || copilot.sending || asking || full ? true : null }, asking ? "Answering…" : "Ask"),
      h("span", { class: "cp-meta" }, "Ctrl+Enter")),
    ai ? h("p", { class: "cp-meta" },
      `Sent to ${ai.model} with this project's consent: an overview of the project and what the question names (model entries, the takeoff's lines and quantities, the rule set, the check's findings, drawings as read). Never rates, amounts or pictures. ${ai.requests_last_day} request(s) for this project in the last 24 hours.`) : null);
  const before = box.querySelector(".cp-turns")?.scrollTop ?? 0;
  box.replaceChildren(head, turns, form);
  // A new turn or answer scrolls the conversation to its end; otherwise it stays where it was.
  const now = JSON.stringify(conversation ? [conversation.id, conversation.turns.map((t) => t.status)] : null);
  turns.scrollTop = now !== copilot.seen ? turns.scrollHeight : before;
  copilot.seen = now;
}
