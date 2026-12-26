// Saving: edits change state.model in place, then an autosave PUTs the whole model.

import { allowed, api, estimateUrl, needsSignIn, projectUrl } from "./api.js";
import { render, renderProblems, renderProjectGuide } from "./layout.js";
import { ask, toast, toastError } from "./messages.js";
import { state } from "./state.js";

export function changed() {
  if (!allowed("project.edit")) {
    setSaveState("Read-only: your role cannot change projects");
    return;
  }
  state.dirty = true;
  setSaveState("Unsaved changes");
  clearTimeout(state.timer);
  state.timer = setTimeout(() => flush(), 700);
}

export function flush(reason) {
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

export function modelChanged() {
  modelSaves++;
  state.result = null;
  if (state.readiness) state.readiness.stale = true;
  refreshReadiness();
}

/** The takeoff of the model as saved now; kept as state.result unless the model is saved again
 *  while it runs (that one is of the model before). */
export async function takeoffNow() {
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

export async function refreshReadiness() {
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

// -- undo the latest change ----------------------------------------------------------------------
// History keeps a version before every import, drawing applied, accepted suggestion and restore,
// and one every 10 minutes of edits. Undo goes back to the newest of them through the History
// restore route (audited as an undo); the model now is kept as a version first, so Undo again
// brings it back. Verifications of lines whose values change lapse, as after any restore.

export function renderUndo() {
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
    state.meta = r.meta; // the levels each drawing is applied to go back too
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

export async function saveWithReason(reason) {
  state.dirty = true;
  await flush(reason);
}

export function setSaveState(text) {
  document.getElementById("save-state").textContent = text;
}

export function estimateChanged() {
  if (!allowed("estimate.edit")) {
    setSaveState("Read-only: your role cannot change estimates");
    return;
  }
  state.estimateDirty = true;
  setSaveState("Unsaved changes");
  clearTimeout(state.estimateTimer);
  state.estimateTimer = setTimeout(() => saveEstimate(), 500);
}

export function saveEstimate() {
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
