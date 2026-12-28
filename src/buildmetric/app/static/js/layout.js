// Layout: the page drawn around the open tab, its problems and the project guide.

import { viewAccount, viewLogin, viewUsers } from "./account.js";
import { viewAgreement, viewCharges, viewExtraItems } from "./agreement.js";
import { needsSignIn } from "./api.js";
import { viewAssistant } from "./assistant.js";
import { viewBoq } from "./boq.js";
import { viewEstimateChanges, viewProjectChanges } from "./changes.js";
import { viewCheck } from "./check.js";
import {
  ESTIMATE_TAB_LABELS, ESTIMATE_TABS, isUnmapped, ROOM_CALCULATORS, stageOf, STAGES,
} from "./constants.js";
import { renderConflict } from "./conflict.js";
import { renderCopilot } from "./copilot.js";
import { viewDeviation } from "./deviation.js";
import { viewRunningBill } from "./running-bill.js";
import { h, panel, setChildren } from "./dom.js";
import { viewDrawings } from "./drawings.js";
import { viewBlocks, viewEstimateAbstract, viewReadiness } from "./estimates.js";
import { viewHistory } from "./history.js";
import { viewHome } from "./home.js";
import { viewLevels } from "./levels.js";
import { problemLine } from "./links.js";
import { viewMaterials } from "./materials.js";
import { viewMemory } from "./memory.js";
import { viewOpenings } from "./openings.js";
import { viewPrepare } from "./prepare.js";
import { viewProgress } from "./progress.js";
import { viewProject } from "./project.js";
import { viewReinforcement } from "./reinforcement.js";
import { viewRooms } from "./rooms.js";
import { go } from "./router.js";
import { renderUndo } from "./saving.js";
import { viewAbout, viewSettings } from "./settings.js";
import { state } from "./state.js";
import { viewStructure } from "./structure.js";
import { viewTakeoff } from "./takeoff.js";
import { viewWalls } from "./walls.js";

// While another project or estimate loads, the view left behind is taken away: its buttons
// would act on what is no longer open (a slow store makes the wait long enough to click).
export function showLoading() {
  renderSeq++; // a view still loading for the page left behind is dropped
  document.getElementById("main").replaceChildren(h("p", { class: "muted" }, "Loading…"));
}

export function showError(e) {
  const main = document.getElementById("main");
  main.replaceChildren(panel("Something went wrong", h("p", { class: "err" }, e.message || String(e))));
}

// Views load asynchronously: one that resolves after a later render (a tab clicked meanwhile)
// is dropped, or it would replace the page asked for last.
export let renderSeq = 0;

export function render() {
  const signedOut = needsSignIn();
  const tabs = document.getElementById("tabs");
  const subtabs = document.getElementById("subtabs");
  tabs.hidden = !state.pid || signedOut;
  subtabs.hidden = tabs.hidden || state.tab === "assistant"; // the one page of its stage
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
  renderConflict();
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
    bill: viewRunningBill,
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
    assistant: viewAssistant,
    project: viewProject,
    drawings: viewDrawings,
    prepare: viewPrepare,
    levels: viewLevels,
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

export function renderProblems() {
  const box = document.getElementById("problems");
  // The Assistant has a card for each of them.
  const problems = state.pid && !needsSignIn() && state.tab !== "assistant" ? state.problems : [];
  box.hidden = problems.length === 0;
  if (problems.length) {
    box.replaceChildren(
      h(
        "details",
        { open: Boolean(box.querySelector("details")?.open) }, // a save draws the list again: open stays open
        h("summary", {}, `${problems.length} thing(s) not finished in the model: the takeoff measures the rest, and says what it leaves out`),
        h("ul", {}, problems.map((p) => h("li", {}, ...problemLine(p)))),
      ),
    );
  }
  renderProjectGuide();
}

export function renderProjectGuide() {
  const box = document.getElementById("project-guide");
  if (!box) return;
  // The Assistant says what comes next itself.
  if (!state.pid || needsSignIn() || !state.meta || !state.model || state.tab === "assistant" || (state.tab === "drawings" && state.drawingId)) {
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
  const unmapped = boq.filter(isUnmapped).length;
  const finishItems = boq.filter((i) => ROOM_CALCULATORS.includes(i.calculator) && i.finish);
  // A room with no finish at all is measured by no finish item. A room without one finish (no
  // dado in an office) is often right: the check before issue lists the rooms no item measures.
  const bare = finishItems.length ? rooms.filter((r) => !Object.values(r.finishes || {}).some(Boolean)) : [];
  const heights = heightsWanted(m);
  const unapplied = drawings.filter((d) => d.kind !== "elevation" && !d.applied);
  // Past the model's own steps, the server's check before issue says what is left (/preflight).
  const ready = state.readiness;

  let text = "";
  let cls = "guide-step";
  let targets = [];
  if (!drawings.length && !hasEntries) {
    text = "Next: Upload CAD or PDF drawings (or enter the building by hand, its levels first)";
    targets = [["drawings", "Open Drawings"], ["levels", "Open Levels & heights"]];
  } else if (drawings.length && !hasEntries) {
    text = "Next: Prepare with AI or apply drawings to levels";
    targets = [["prepare", "Open Prepare (AI)"], ["drawings", "Open Drawings"]];
  } else if (unapplied.length) {
    text = `Next: Apply ${unapplied.length} drawing(s) to level(s)`;
    targets = [["drawings", "Open Drawings"]];
  } else if (!(m.levels || []).length) {
    text = "Next: Add the levels (floors): every room, wall and opening belongs to one";
    targets = [["levels", "Open Levels & heights"]];
  } else if (!boq.length) {
    text = "Next: Import or add BOQ items to measure";
    targets = [["boq", "Open BOQ items"]];
  } else if (unmapped === boq.length) {
    text = "Next: Choose a calculator for the first BOQ items (the others can wait: they are listed as not measured)";
    targets = [["boq", "Open BOQ items"], ["prepare", "Open Prepare (AI)"]];
  } else if (bare.length) {
    text = `Next: Assign finishes to ${bare.length} room(s) that have none`;
    targets = [["prepare", "Open Prepare (AI)"], ["rooms", "Open Rooms"]];
  } else if (heights.length) {
    text = `Next: Give the ${heights.join("; ")}: what is measured by a height waits for it`;
    targets = [["levels", "Open Levels & heights"]];
  } else if ((state.problems || []).length) {
    text = `Next: Finish the ${state.problems.length} thing(s) listed above (the takeoff leaves them out until then)`;
    targets = [["check", "Open Check"], ["takeoff", "Open Takeoff"]];
  } else if (unmapped) {
    text = `Next: Choose a calculator for ${unmapped} of ${boq.length} BOQ item(s) not measured yet (the takeoff measures the others)`;
    targets = [["boq", "Open BOQ items"], ["takeoff", "Open Takeoff"], ["prepare", "Open Prepare (AI)"]];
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
  const assistant = h("button", { class: "small primary", type: "button", title: "What is left, one thing at a time, up to the Excel", onclick: () => go("assistant") }, "Go on with the Assistant");
  box.replaceChildren(h("span", { class: cls }, text), ...actions, assistant);
}

// The levels' heights that something on them is measured by and that are not given anywhere: a
// plan shows no height, so a level read from a drawing has none until a person gives it.
function heightsWanted(m) {
  const items = m.boq_items || [];
  const uses = (...calcs) => items.some((i) => calcs.includes(i.calculator));
  const plastered = (r) => ["wall_plaster", "wall_paint"].some((k) => r.finishes?.[k] && uses(k));
  const out = [];
  for (const level of m.levels || []) {
    const on = (list) => (list || []).filter((x) => x.level === level.id);
    const wanted = [];
    if (!level.plaster_height_mm && on(m.rooms).some((r) => !r.plaster_height_mm && plastered(r))) wanted.push("plaster");
    if (!level.brick_height_mm && uses("brickwork") && on(m.walls).some((w) => !w.height_mm)) wanted.push("brick");
    if (!level.external_height_mm && on(m.external_faces).some((f) => (f.finish || f.paint_finish) && !f.height_mm && !f.steps?.length && !f.gable_only)) wanted.push("external");
    if (wanted.length) out.push(`${wanted.join(" and ")} height of ${level.id}`);
  }
  return out;
}
