// Routing: #/  |  #/settings  |  #/about  |  #/users  |  #/account  |  #/memory[/<consultant>]
// |  #/p/<project>/<tab>[/<drawing>]  |  #/e/<estimate>/<tab>. Signed out (sign-in on), only the
// sign-in and About.

import { renderAccount } from "./account.js";
import { api, estimateUrl, needsSignIn, projectUrl } from "./api.js";
import { ESTIMATE_TABS, TABS } from "./constants.js";
import { render, renderProblems, showError, showLoading } from "./layout.js";
import { flush, modelChanged, refreshReadiness, saveEstimate, setSaveState } from "./saving.js";
import { state } from "./state.js";

export async function route() {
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
export async function leaveEstimate() {
  if (!state.eid) return;
  await saveEstimate();
  Object.assign(state, { eid: null, estimate: null, estimateDraft: null, estimateDirty: false, estimateErrors: [], estimateResult: null, estimateNotice: null, progressBillIndex: null });
}

export async function loadProject(pid) {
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
export function scrollWhenShown(id, tries = 40) {
  const el = document.getElementById(id);
  if (el && !el.querySelector(":scope > p.muted")) {
    el.scrollIntoView({ block: "start" });
    el.querySelector("input")?.focus();
    return;
  }
  if (tries > 0) setTimeout(() => scrollWhenShown(id, tries - 1), 100);
}

/** The project as the server has it now, after a change made there (a fix, an apply). */
export async function reloadProject() {
  const r = await api("GET", projectUrl());
  state.meta = r.meta;
  state.model = r.model;
  state.problems = r.problems;
  state.evidence = null;
  modelChanged();
  renderProblems();
}

export function go(tab, extra) {
  location.hash = `#/p/${encodeURIComponent(state.pid)}/${tab}${extra ? `/${encodeURIComponent(extra)}` : ""}`;
}
