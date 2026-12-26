// History and audit

import { api, projectUrl } from "./api.js";
import { h, panel, table } from "./dom.js";
import { render } from "./layout.js";
import { ask } from "./messages.js";
import { flush, modelChanged } from "./saving.js";
import { state } from "./state.js";

// What was done, newest first; who did it when it was done signed in (`by`).
export function activityTable(audit, height) {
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

export async function viewHistory() {
  await flush();
  const [versions, audit] = await Promise.all([api("GET", projectUrl("/history")), api("GET", projectUrl("/audit"))]);
  const restore = async (v) => {
    if (!(await ask(`Restore the model as it was at ${new Date(v.time).toLocaleString()} (${v.reason})? The current model is kept as a version too.`, { yes: "Restore", danger: true }))) return;
    const r = await api("POST", projectUrl(`/history/${encodeURIComponent(v.id)}/restore`));
    state.model = r.model;
    state.meta = r.meta; // the levels each drawing is applied to go back too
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
