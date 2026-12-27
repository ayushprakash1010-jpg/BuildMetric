// Two windows on one project (or estimate), or two people. Each window saves the whole of it, named
// by the version it was made from; the server refuses a save made from an older version (409).
// Nothing is dropped then, here or there: what was typed stays on the page, nothing more is sent,
// and a person says which of the two to keep.

import { api, estimateUrl, needsSignIn, projectUrl } from "./api.js";
import { h, setChildren } from "./dom.js";
import { render } from "./layout.js";
import { toast, toastError } from "./messages.js";
import { reloadProject } from "./router.js";
import { saveEstimate, saveWithReason, setSaveState, takeEstimate, takeModel } from "./saving.js";
import { state } from "./state.js";

/** What the server said of the newer version: {version, at, by, changes}; ``here`` when it was made
 *  by what this window asked for (a drawing applied, an undo) while a person typed on. */
export function conflictFound(newer) {
  state.conflict = { changes: [], ...newer };
  setSaveState("Not saved");
  renderConflict();
}

export function renderConflict() {
  const box = document.getElementById("conflict");
  if (!box) return;
  const c = state.conflict;
  box.hidden = !c || needsSignIn();
  if (box.hidden) return setChildren(box);
  const what = state.pid ? "project" : "estimate";
  const other = c.by && c.by !== state.session?.user?.login;
  const by = c.here ? "by what you asked for here, while you were typing" : other ? `by ${c.by}` : "in another window";
  const at = c.at ? ` (${new Date(c.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})` : "";
  setChildren(
    box,
    h("p", {}, h("b", {}, "Your last changes are not saved."), ` This ${what} was changed ${by}${at} after this page last saved or opened it. Nothing is lost yet: choose which version to keep.`),
    c.changes.length
      ? h("details", {}, h("summary", {}, "What keeping mine would change in the newer version"), h("ul", {}, c.changes.map((line) => h("li", {}, line))))
      : null,
    h(
      "div",
      { class: "row" },
      h("button", { type: "button", class: "small primary", onclick: useNewer }, "Use the newer version"),
      h("span", { class: "notes" }, "What you changed here since the last save is dropped."),
      h("button", { type: "button", class: "small", onclick: keepMine }, "Keep mine"),
      h("span", { class: "notes" }, state.pid
        ? "It replaces the newer version, which stays in History."
        : "It replaces the newer version for good: an estimate keeps no earlier versions."),
    ),
  );
}

async function useNewer() {
  const { pid, eid } = state;
  try {
    const newer = await api("GET", pid ? projectUrl() : estimateUrl());
    if (state.pid !== pid || state.eid !== eid) return;
    Object.assign(state, { conflict: null, dirty: false, estimateDirty: false, evidence: null });
    if (pid) await takeModel(newer, pid);
    else takeEstimate(newer);
    setSaveState("");
    render();
  } catch (e) {
    toastError(e.message);
  }
}

async function keepMine() {
  const c = state.conflict;
  state.conflict = null;
  let saved = false;
  if (state.pid) {
    state.version = c.version;
    saved = await saveWithReason("kept over a version saved meanwhile");
  } else {
    state.estimate.version = c.version;
    state.estimateDirty = true;
    saved = await saveEstimate();
  }
  // Not saved (the server did not answer, or yet another version came): the choice is still open.
  if (!saved) state.conflict ||= c;
  else render();
  renderConflict();
}

let looked = 0;

/** A person came back to this window: with nothing unsaved in it, it shows the newest version. */
export async function lookForNewer() {
  if (needsSignIn() || state.conflict || !(state.pid || state.eid) || Date.now() - looked < 1500) return;
  looked = Date.now();
  await Promise.all([state.saving, state.estimateSaving]);
  const { pid, eid } = state;
  if (!pid && !eid) return;
  const shown = () => (pid ? state.version : state.estimate?.version);
  const busy = () => state.dirty || state.estimateDirty || state.conflict;
  const typed = () => document.activeElement?.closest?.("#main")?.querySelector(":focus")?.value;
  const [version, typing] = [shown(), typed()];
  if (busy()) return;
  try {
    const now = await api("GET", pid ? projectUrl("/version") : estimateUrl("/version"));
    await Promise.all([state.saving, state.estimateSaving]);
    // Saved, left or typed in meanwhile: a conflict, if it is one, is found by the next save.
    if (now.version === version || state.pid !== pid || state.eid !== eid || shown() !== version || busy() || typed() !== typing) return;
    if (pid) {
      if (!(await reloadProject()) || state.conflict) return;
    } else {
      const newer = await api("GET", estimateUrl());
      if (state.eid !== eid || !takeEstimate(newer)) return;
    }
  } catch {
    return; // the server is not there: the next save says so
  }
  render();
  toast(`This ${pid ? "project" : "estimate"} was changed in another window or by another person: this page shows it as it is now.`, "info");
}
