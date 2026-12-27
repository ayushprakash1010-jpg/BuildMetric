// Baselines and changes: the takeoff frozen (written once by the server, never changed), and the
// takeoff now against it. Every quantity and difference is the server's (takeoff/changes.py).

import { allowed, api, estimateUrl, projectUrl } from "./api.js";
import { badge, field, h, panel, table } from "./dom.js";
import { savedEstimate } from "./estimate-forms.js";
import { projectHash } from "./estimates.js";
import { downloadFrom, exportProfileQuery, profilePicker } from "./export.js";
import { render } from "./layout.js";
import { toast } from "./messages.js";
import { go } from "./router.js";
import { flush } from "./saving.js";
import { state } from "./state.js";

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
    h("td", { class: "num total", "data-col": "difference", "data-value": item.difference ?? "" }, item.difference ?? h("span", { class: "err" }, item.total === null || item.baseline_total === null ? "not measured" : "units differ")),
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

export async function viewProjectChanges() {
  await flush();
  return changesView({
    url: projectUrl,
    save: async () => {
      const saved = await flush();
      if (!saved) toast("Your last changes are not saved, so this waits: the top of the page says why.");
      return saved;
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

export async function viewEstimateChanges() {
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
