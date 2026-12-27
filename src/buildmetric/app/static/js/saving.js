// Saving: edits change state.model in place, then an autosave PUTs the whole model, with the
// version it was made from.

import { allowed, api, estimateUrl, needsSignIn, projectUrl } from "./api.js";
import { conflictFound } from "./conflict.js";
import { render, renderProblems, renderProjectGuide } from "./layout.js";
import { ask, toast, toastError } from "./messages.js";
import { reloadProject } from "./router.js";
import { state } from "./state.js";

export function changed() {
  if (!allowed("project.edit")) {
    setSaveState("Read-only: your role cannot change projects");
    return;
  }
  state.dirty = true;
  if (state.conflict) return; // sent when a person chose what to keep
  setSaveState("Unsaved changes");
  clearTimeout(state.timer);
  state.timer = setTimeout(() => flush(), 700);
}

/** The saves begun so far: what was read before the last of them is not the newest model. */
export let saves = 0;

/** Saves what is not saved yet, after the save before it. False when it could not be. */
export function flush(reason) {
  clearTimeout(state.timer);
  state.saving = state.saving.then(async () => {
    if ((!state.dirty && !reason) || !state.pid) return true;
    if (state.conflict) return false;
    state.dirty = false;
    setSaveState("Saving…");
    try {
      const q = new URLSearchParams({ version: state.version, ...(reason ? { reason } : {}) });
      saves++;
      const r = await api("PUT", projectUrl(`/model?${q}`), state.model);
      state.version = r.version;
      state.problems = r.problems;
      modelChanged();
      renderProblems();
      setSaveState("Saved");
      // The open view shows values the server computes from the saved model: fetch them again.
      if (state.afterSave) state.afterSave();
      return true;
    } catch (e) {
      state.dirty = true;
      if (e.status === 409 && e.detail?.version) conflictFound(e.detail);
      else setSaveState(`Save failed: ${e.message}`);
      return false;
    }
  });
  return state.saving;
}

/** Before the server works on the saved project (measures it, applies a drawing to it, asks about
 *  it): what is typed here is saved first. When it cannot be, that waits: it would be done with
 *  another model than the one on the page. */
export async function saveFirst() {
  if (await flush()) return;
  throw new Error(unsaved());
}

function unsaved() {
  return state.conflict
    ? "Your last changes are not saved: choose above which version to keep first."
    : "Your last changes are not saved, so this waits. Try again in a moment.";
}

/** The model as the server has it now: what a change made there answered (an upload, a restore, a
 *  drawing applied), or the project read again. What was typed here meanwhile is not dropped for it:
 *  made from an older version, it waits for a person to choose. False when the project was left. */
export async function takeModel(r, pid) {
  await state.saving;
  if (state.pid !== pid) return false;
  if (r.meta) state.meta = r.meta;
  if (state.conflict || state.dirty) {
    const newer = state.conflict || { version: r.version };
    if (newer.version === r.version && r.version !== state.version) conflictFound({ ...newer, here: true });
    return true;
  }
  state.model = r.model;
  state.version = r.version;
  state.problems = r.problems;
  modelChanged();
  return true;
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
  await saveFirst();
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
  const pid = state.pid;
  try {
    await saveFirst();
    const [latest] = await api("GET", projectUrl("/history"));
    if (!latest) return toast("Nothing to undo: History keeps no earlier version yet.", "info");
    const when = new Date(latest.time).toLocaleString();
    const question = `Undo "${latest.reason}"? The model goes back to how it was at ${when}, before it: every change since then is undone. The model now is kept in History (Undo again brings it back), and verified lines whose values change are no longer verified.`;
    if (!(await ask(question, { yes: "Undo", danger: true }))) return;
    btn.disabled = true;
    // The version on the page: another one saved since is not undone unseen (409).
    const r = await api("POST", projectUrl(`/history/${encodeURIComponent(latest.id)}/restore?undo=true&version=${state.version}`));
    if (!(await takeModel(r, pid))) return; // with it, the levels each drawing is applied to
    state.evidence = null;
    render();
    toast(`Undone: "${latest.reason}". The model is as it was at ${when}.`, "info");
  } catch (e) {
    toastError(e.message);
    if (e.status === 409 && !state.conflict && (await reloadProject())) render();
  } finally {
    btn.disabled = false;
  }
}

/** Saves at once and keeps the version before it in the history (an import, accepted suggestions).
 *  False when it could not be saved: the page says why. */
export function saveWithReason(reason) {
  state.dirty = true;
  return flush(reason);
}

export function setSaveState(text) {
  const el = document.getElementById("save-state");
  el.textContent = text;
  el.title = text; // a long one is cut off in a narrow window
}

export function estimateChanged() {
  if (!allowed("estimate.edit")) {
    setSaveState("Read-only: your role cannot change estimates");
    return;
  }
  state.estimateDirty = true;
  if (state.conflict) return; // sent when a person chose what to keep
  setSaveState("Unsaved changes");
  clearTimeout(state.estimateTimer);
  state.estimateTimer = setTimeout(() => saveEstimate(), 500);
}

/** Saves the estimate if it was changed. False when it could not be: it has problems, or another
 *  version was saved meanwhile. */
export function saveEstimate() {
  clearTimeout(state.estimateTimer);
  state.estimateSaving = state.estimateSaving.then(async () => {
    if (!state.estimateDirty || !state.eid) return true;
    if (state.conflict) return false;
    state.estimateDirty = false;
    state.estimateResult = null; // the totals of the estimate before what was changed
    setSaveState("Saving…");
    let saved = false;
    try {
      state.estimate = await api("PUT", estimateUrl(`?version=${state.estimate.version}`), state.estimateDraft);
      state.estimateErrors = [];
      setSaveState("Saved");
      saved = true;
    } catch (e) {
      state.estimateDirty = true;
      if (e.status === 409 && e.detail?.version) {
        conflictFound(e.detail);
      } else {
        state.estimateErrors = e.detail?.problems || [e.message];
        setSaveState("Not saved: the estimate has problems");
      }
    }
    if (state.afterSave) state.afterSave();
    return saved;
  });
  return state.estimateSaving;
}

/** The estimate measured and priced as it is saved now; kept as state.estimateResult unless it was
 *  changed while it ran (that one is of the estimate before). */
export async function estimateNow() {
  const { eid, estimate } = state;
  const r = await api("POST", estimateUrl("/takeoff"));
  await state.estimateSaving;
  if (state.eid === eid && state.estimate?.version === estimate.version && !state.estimateDirty) state.estimateResult = r;
  return r;
}

/** The estimate as the server has it now, as takeModel. False when what was typed meanwhile waits
 *  for a person to choose. */
export function takeEstimate(view) {
  if (state.estimateDirty) {
    if (view.version !== state.estimate.version) conflictFound({ version: view.version, here: true });
    return false;
  }
  state.estimate = view;
  state.estimateDraft = structuredClone(view.estimate);
  state.estimateErrors = [];
  state.estimateResult = null;
  return true;
}
