// Routing: #/  |  #/settings  |  #/about  |  #/users  |  #/account  |  #/memory[/<consultant>]
// |  #/p/<project>/<tab>[/<drawing>]  |  #/e/<estimate>/<tab>. Signed out (sign-in on), only the
// sign-in and About.

import { renderAccount } from "./account.js";
import { api, needsSignIn, projectUrl } from "./api.js";
import { ESTIMATE_TABS, TABS } from "./constants.js";
import { render, renderProblems, showError, showLoading } from "./layout.js";
import { flush, modelChanged, refreshReadiness, saveEstimate, setSaveState } from "./saving.js";
import { state } from "./state.js";

// The pages asked for so far, counted. route() waits for the server several times, and the address
// may change meanwhile (a link opened while the page starts): only the newest call goes on. An
// older one stops where it waits and changes nothing more, or it would close what the newer opened.
let asked = 0;

export async function route() {
  const page = ++asked;
  const still = async (answer) => {
    const got = await answer;
    if (page !== asked) throw new Error("Another page was asked for."); // never shown: see the catch
    return got;
  };
  const parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  try {
    if (!state.session) {
      state.session = await still(api("GET", "/api/auth/session"));
      state.lastLogin = state.session.user?.login ?? null;
    }
    renderAccount();
    if (needsSignIn()) {
      setSaveState("");
      state.tab = parts[0] === "about" ? "about" : "login";
      render();
      return;
    }
    if (!state.info) state.info = await still(api("GET", "/api/info"));
    if (!state.profiles) {
      const named = (state.info?.profiles || []).map((id) => ({ id, name: id, status: "DRAFT_UNCONFIRMED" }));
      state.profiles = await still(api("GET", "/api/profiles").catch(() => named));
    }
    if (parts[0] === "p" && parts[1]) {
      if (parts[1] !== state.pid) {
        await still(flush());
        await leaveEstimate(still);
        showLoading();
        takeProject(parts[1], await still(api("GET", `/api/projects/${encodeURIComponent(parts[1])}`)));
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
        await still(flush());
        await leaveEstimate(still);
        showLoading();
        Object.assign(state, { pid: null, meta: null, model: null, problems: [] });
        await loadEstimate(parts[1], still);
      }
      state.tab = ESTIMATE_TABS.includes(parts[2]) ? parts[2] : "blocks";
    } else {
      await still(flush());
      await leaveEstimate(still);
      setSaveState("");
      Object.assign(state, { pid: null, meta: null, model: null, problems: [], tab: ["settings", "about", "users", "account", "memory"].includes(parts[0]) ? parts[0] : "home" });
      state.memoryId = parts[0] === "memory" ? parts[1] || null : null;
    }
    render();
  } catch (e) {
    if (page === asked) showError(e);
  }
}

async function loadEstimate(eid, still) {
  const estimate = await still(api("GET", `/api/estimates/${encodeURIComponent(eid)}`));
  state.eid = eid;
  state.estimate = estimate;
  state.estimateDraft = structuredClone(state.estimate.estimate);
  state.estimateErrors = [];
  state.estimateResult = null;
  setSaveState("");
}

// Leaving an estimate saves it if it can be saved; a copy the server refused is dropped. route()
// gives its own wait: an estimate opened again while it was saved stays open.
export async function leaveEstimate(still = (saved) => saved) {
  if (!state.eid) return;
  await still(saveEstimate());
  Object.assign(state, { eid: null, estimate: null, estimateDraft: null, estimateDirty: false, estimateErrors: [], estimateResult: null, estimateNotice: null, progressBillIndex: null });
}

// A project as the server gave it, taken all at once: state.pid always names the model beside it.
function takeProject(pid, r) {
  if (state.pid !== pid) state.readiness = null; // another project's
  state.pid = pid;
  state.meta = r.meta;
  state.model = r.model;
  state.problems = r.problems;
  setSaveState("");
  modelChanged();
}

/** The open project, read again after a change made on the server. False when it was left
 *  meanwhile: what the server answers is then dropped, for another page is open. */
export async function loadProject(pid) {
  const r = await api("GET", projectUrl());
  if (state.pid !== pid) return false;
  takeProject(pid, r);
  return true;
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

/** The project as the server has it now, after a change made there (a fix, an apply). False when
 *  it was left meanwhile, as loadProject. */
export async function reloadProject() {
  const pid = state.pid;
  const r = await api("GET", projectUrl());
  if (state.pid !== pid) return false;
  state.meta = r.meta;
  state.model = r.model;
  state.problems = r.problems;
  state.evidence = null;
  modelChanged();
  renderProblems();
  return true;
}

export function go(tab, extra) {
  location.hash = `#/p/${encodeURIComponent(state.pid)}/${tab}${extra ? `/${encodeURIComponent(extra)}` : ""}`;
}
