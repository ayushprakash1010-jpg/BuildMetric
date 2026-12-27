// BuildMetric local web app. No build step, no dependencies.
// Text from drawings, BOQ files and AI answers is untrusted: it is only ever inserted as text
// nodes, never as HTML.
//
// This entry only starts the page. The code is in js/, one module an area, loaded by the browser as
// native ES modules; a module exports only what others use and runs nothing when it is loaded, so
// modules may import one another in any order.

import { signOut } from "./js/account.js";
import { lookForNewer } from "./js/conflict.js";
import { copilot, placeCopilot, renderCopilot, toggleCopilot } from "./js/copilot.js";
import { route } from "./js/router.js";
import { flush, saveEstimate } from "./js/saving.js";
import { state } from "./js/state.js";

// What the page is showing, for the browser tests and the console; no module reads it from here.
window.state = state;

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

window.addEventListener("focus", lookForNewer);
window.addEventListener("hashchange", route);
document.getElementById("signout-link").addEventListener("click", signOut);
document.getElementById("copilot-toggle").addEventListener("click", toggleCopilot);
route();

window.addEventListener("resize", placeCopilot);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && copilot.open && !document.getElementById("copilot")?.hidden && document.activeElement?.tagName !== "SELECT") {
    copilot.open = false;
    renderCopilot();
    document.getElementById("copilot-toggle")?.focus();
  }
});
