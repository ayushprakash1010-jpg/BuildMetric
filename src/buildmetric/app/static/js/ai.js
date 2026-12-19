// Words and checks every tab with AI shares: why it is off, verdicts, and what a run is doing.

import { h } from "./dom.js";
import { go } from "./router.js";
import { state } from "./state.js";

export const AI_OFF = "The AI helper is turned off on this server.";
export const VERDICTS = {
  conflict: ["Conflict", "s-ERROR", "Something on the drawing or in the model says otherwise. Look at each one."],
  read_once: ["Read once", "s-WARNING", "Only the AI read it; nothing confirms it or speaks against it."],
  checked: ["Checked", "s-CALCULATED", "The drawing's own text or the BOQ item's own words say the same."],
};
export const RUN_WORDS = { queued: "Waiting for its turn", running: "Reading", waiting: "Waiting for the AI service", done: "Done", stopped: "Stopped", failed: "Failed" };
export const STEP_WORDS = { todo: "to do", running: "reading…", done: "done", failed: "FAILED", nothing_to_ask: "nothing to ask" };

/** Why the AI buttons do not work here (an element to show), or null. */
export function aiBlocked() {
  if (state.info?.ai_enabled === false) return h("p", { class: "muted" }, AI_OFF);
  if (!state.meta?.ai) return h("p", { class: "muted" }, "AI is not allowed for this project. ", h("a", { onclick: () => go("prepare") }, "Allow it on the Prepare tab"), ".");
  if (state.meta?.client_data && state.info?.ai_tier !== "paid") return clientDataBlocked();
  return null;
}

/** A project marked as holding a client's real data, on a key not declared paid: nothing sent. */
export function clientDataBlocked() {
  return h("p", { class: "warn" }, "This project is marked as holding a client's real data and the AI key is declared free tier: nothing of it is sent. ", h("a", { onclick: () => go("prepare") }, "See its Prepare tab"), ".");
}

/** Adds a doubt to a model entry, beside those it has: its lines stay NEEDS REVIEW. */
export function addReviewNote(entry, note) {
  const have = (entry.review_note || "").split("|").map((p) => p.trim()).filter(Boolean);
  entry.review_note = [...new Set([...have, note])].join(" | ");
}
