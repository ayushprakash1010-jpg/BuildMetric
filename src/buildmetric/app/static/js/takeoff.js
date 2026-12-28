// Takeoff and review.

import { allowed, api, projectUrl } from "./api.js";
import { LINE_FORMS } from "./constants.js";
import { badge, field, fmt, h, panel, setChildren, table } from "./dom.js";
import { exportProfileQuery, profilePicker } from "./export.js";
import { render, renderProjectGuide, renderSeq } from "./layout.js";
import { evidence, jumpButtons, showOnDrawing } from "./links.js";
import { toast, toastError } from "./messages.js";
import { showBars } from "./reinforcement.js";
import { go } from "./router.js";
import { flush, refreshReadiness, saveFirst, takeoffNow } from "./saving.js";
import { state } from "./state.js";

export async function viewTakeoff() {
  const seq = renderSeq;
  const out = h("div");
  const pre = h("div");
  // The takeoff shown is of the model as saved: an edit not saved yet is saved first, and every
  // save drops the takeoff of the model before it (modelChanged), so it is measured again.
  await flush();
  await evidence();
  if (seq !== renderSeq) return null; // another tab was asked for meanwhile
  let runs = 0;
  const run = async () => {
    const mine = ++runs;
    out.replaceChildren(h("p", { class: "muted" }, "Running…"));
    try {
      const r = await takeoffNow();
      if (mine !== runs || seq !== renderSeq) return; // a later run, or another tab, has the page
      out.replaceChildren(...resultView(r));
    } catch (e) {
      if (mine !== runs || seq !== renderSeq) return;
      state.result = null;
      const problems = e.detail?.problems || [];
      out.replaceChildren(panel("The takeoff cannot run yet", h("p", { class: "err" }, e.message), problems.length ? h("ul", { class: "issues" }, problems.map((p) => h("li", {}, p))) : null));
    }
  };
  // A save made while this tab shows (the Copilot's changes, another window) measures again.
  state.afterSave = run;
  const failed = h("p", { class: "err" });
  const fetchFile = async (path, fallback) => {
    failed.textContent = "";
    try {
      await saveFirst();
    } catch (e) {
      failed.textContent = e.message;
      return;
    }
    const res = await fetch(projectUrl(path));
    if (!res.ok) {
      let detail = "";
      try {
        const body = await res.json();
        detail = typeof body.detail === "string" ? body.detail : body.detail?.message || "";
      } catch (_) {}
      failed.textContent = detail || "Run the takeoff first and fix the problems it lists.";
      return;
    }
    const blob = await res.blob();
    const name = /filename="?([^"]+)"?/.exec(res.headers.get("Content-Disposition") || "")?.[1] || fallback;
    const a = h("a", { href: URL.createObjectURL(blob), download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  };
  const download = () => fetchFile(`/export.xlsx${exportProfileQuery()}`, "measurement.xlsx");
  // What the check before issue finds, counted by the server (the Check tab's findings): the
  // same answer the next-step guide shows.
  const exportCheck = async () => {
    let p;
    try {
      await saveFirst();
      p = await api("GET", projectUrl("/preflight"));
    } catch (e) {
      return toastError(e.message);
    }
    state.readiness = p;
    renderProjectGuide();
    const c = p.counts || {};
    const title = p.issue_ready ? "Ready to issue" : p.ready ? "Can be exported, but not ready to issue yet" : "Not ready to issue";
    const facts = [
      c.lines ? `${c.VERIFIED || 0} of ${c.lines} line(s) verified by a reviewer` : "No line is measured yet",
      p.ruleset ? `rule set ${p.ruleset.ref}: ${p.ruleset.status.replace("_", " ")}` : null,
      c.seen ? `${c.seen} finding(s) set aside on the Check tab` : null,
    ].filter(Boolean);
    pre.replaceChildren(panel(
      title,
      h("p", { class: "notes" }, `${facts.join(" · ")}.`),
      p.blocking.length ? [h("h3", { class: "err" }, "Must be fixed"), h("ul", { class: "issues" }, p.blocking.map((b) => h("li", {}, b)))] : null,
      p.warnings.length ? [h("h3", {}, "Check before issuing"), h("ul", { class: "issues" }, p.warnings.map((w) => h("li", {}, w)))] : null,
      h("div", { class: "row" },
        h("button", { class: p.ready ? "primary" : null, onclick: () => { pre.replaceChildren(); download(); }, disabled: !c.lines }, p.ready ? "Download Excel" : "Download anyway (marked as draft lines)"),
        h("button", { onclick: () => go("check") }, "Open the full check"),
        h("button", { onclick: () => pre.replaceChildren() }, "Close")),
    ));
  };
  if (state.result) out.append(...resultView(state.result));
  else run();
  if (state.openExport) {
    state.openExport = false;
    exportCheck();
  }
  return [
    panel(
      "Takeoff",
      h("p", { class: "hint" }, "Quantities are computed by the takeoff engine from the model as saved, using the rule set; they are measured again after every change. Lines marked NEEDS REVIEW or MISSING INFO say why; MISSING INFO lines are left out of the totals until the input is given. Tick lines you have checked against the drawing and verify them; a verification lapses if the line changes or gets a new note."),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: run }, "Run takeoff"), profilePicker(), h("button", { onclick: exportCheck }, "Export Excel…"), h("button", { onclick: () => fetchFile("/markup.pdf", "markup.pdf"), title: "The drawings with every room, wall and opening read from them outlined and labelled with the Refs of the lines that use it" }, "Marked-up drawing (PDF)"), h("a", { class: "button", href: projectUrl("/model.yaml") }, "Download model.yaml")),
      failed,
    ),
    pre,
    out,
  ];
}

async function verifyLines(fingerprints, verified) {
  if (!fingerprints.length) return toast("Tick the lines first.");
  try {
    await api("POST", projectUrl("/review"), { fingerprints, verified });
    state.selected.clear();
    await takeoffNow();
    refreshReadiness();
    render();
  } catch (e) {
    toastError(e.message);
  }
}

// The lines the Takeoff tab lists (state.takeoffFilter.show). "Not verified" counts as the check
// before issue does: a line with a quantity that no reviewer verified.
const TAKEOFF_SHOWS = {
  all: ["Every line", () => true],
  attention: ["To look at (MISSING INFO, NEEDS REVIEW, UNSUPPORTED)", (ln) => ["MISSING_INFO", "NEEDS_REVIEW", "UNSUPPORTED"].includes(ln.status)],
  unverified: ["Not verified", (ln) => ln.status !== "VERIFIED" && ln.quantity !== null],
  MISSING_INFO: ["MISSING INFO", (ln) => ln.status === "MISSING_INFO"],
  NEEDS_REVIEW: ["NEEDS REVIEW", (ln) => ln.status === "NEEDS_REVIEW"],
  VERIFIED: ["VERIFIED", (ln) => ln.status === "VERIFIED"],
};

function resultView(r) {
  const f = state.takeoffFilter;
  const body = h("tbody");
  const count = h("span", { class: "muted takeoff-count" });
  const issuesBox = h("div");
  const verifiable = (ln) => ["CALCULATED", "NEEDS_REVIEW"].includes(ln.status) && ln.quantity !== null;
  const allLines = r.items.flatMap((item) => item.lines);
  const words = () => f.text.trim().toLowerCase();
  const itemShown = (item) => !words() || `${item.code} ${item.description}`.toLowerCase().includes(words());
  const lineShown = () => (TAKEOFF_SHOWS[f.show] || TAKEOFF_SHOWS.all)[1];

  const lineRow = (ln) => h(
    "tr",
    { class: state.lineFocus?.has(ln.id) ? "focus" : null },
    h("td", {}, allowed("project.verify") && (verifiable(ln) || ln.status === "VERIFIED")
      ? h("input", { type: "checkbox", checked: state.selected.has(ln.fingerprint), onchange: (e) => (e.target.checked ? state.selected.add(ln.fingerprint) : state.selected.delete(ln.fingerprint)) })
      : null),
    h("td", {}, ln.level),
    h("td", {}, ln.sources.some((src) => state.evidence?.[src])
      ? h("a", { title: "Show what it was measured from on the drawing", onclick: () => showOnDrawing(ln.sources.filter((src) => state.evidence?.[src])) }, ln.description || ln.location)
      : ln.description || h("span", { class: "muted" }, ln.location),
      LINE_FORMS[ln.form] ? h("span", { class: "prov" }, ` · ${LINE_FORMS[ln.form]}`) : null,
      ln.derived_from ? h("span", { class: "prov" }, ` · L = total of item ${ln.derived_from.item}${ln.derived_from.group ? ` (${ln.derived_from.group})` : ""}`) : null),
    ...[ln.nos, ln.length_m, ln.breadth_m, ln.height_m, ln.quantity].map((v) => h("td", { class: "num" }, fmt(v))),
    h("td", { class: "nowrap" }, badge(ln.status), ln.verified_by ? h("span", { class: "prov", title: "Verified by" }, ` ${ln.verified_by}`) : null),
    h("td", { class: "nowrap" }, ln.sources.some((src) => state.evidence?.[src]) ? h("button", { class: "small", title: "Show on the drawing", onclick: () => showOnDrawing(ln.sources) }, "◎") : null,
      ln.bar_dia_mm !== null && ln.bar_dia_mm !== undefined ? [" ", h("button", { class: "small", title: "The bar groups this line weighs, in the Reinforcement tab", onclick: () => showBars({ level: ln.level, dia: ln.bar_dia_mm }) }, "Bars")] : null),
    h("td", { class: "notes" }, ln.notes.join(" ")),
  );

  // The items and lines are drawn again in place when a filter changes or an item opens: the
  // filter keeps the focus while typing.
  const drawBody = () => {
    const rows = [];
    let items = 0;
    let lines = 0;
    for (const item of r.items) {
      if (!itemShown(item)) continue;
      const shown = item.lines.filter(lineShown());
      if (f.show !== "all" && !shown.length) continue;
      items++;
      lines += shown.length;
      const code = String(item.code);
      const open = state.openItems.has(code);
      const verifiedCount = item.lines.filter((ln) => ln.status === "VERIFIED").length;
      rows.push(h(
        "tr",
        { class: `clickable${state.itemFocus === code ? " focus" : ""}`, "data-item": code, onclick: () => { open ? state.openItems.delete(code) : state.openItems.add(code); drawBody(); } },
        h("td", {}, open ? "▾ " : "▸ ", item.code),
        h("td", {}, item.description),
        h("td", {}, item.unit),
        h("td", { class: "num total" }, item.total ?? h("span", { class: "err" }, "not measured")),
        h("td", {}, Object.entries(item.level_totals).map(([k, v]) => `${k}: ${v ?? "not measured"}`).join("  ")),
        h("td", { class: "nowrap" }, badge(item.status), h("span", { class: "prov" }, ` ${verifiedCount}/${item.lines.length} verified`)),
      ));
      if (!open) continue;
      rows.push(h("tr", { class: "sub" }, h("td", { colspan: 6 },
        f.show !== "all" ? h("p", { class: "notes" }, `${shown.length} of ${item.lines.length} line(s) shown: ${TAKEOFF_SHOWS[f.show][0]}.`) : null,
        h("table", {}, h("thead", {}, h("tr", {}, ["", "Level", "Description", "Nos", "L", "B", "H", "Qty", "Status", "", "Notes"].map((t) => h("th", { class: ["Nos", "L", "B", "H", "Qty"].includes(t) ? "num" : null }, t)))), h("tbody", {}, shown.map(lineRow))),
        allowed("project.verify") && h("div", { class: "row", style: "margin-top:6px" },
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => state.selected.has(ln.fingerprint)).map((ln) => ln.fingerprint), true) }, "Verify ticked"),
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => ln.status === "CALCULATED" && ln.quantity !== null).map((ln) => ln.fingerprint), true) }, "Verify all CALCULATED lines"),
          h("button", { class: "small", onclick: () => verifyLines(item.lines.filter((ln) => state.selected.has(ln.fingerprint) && ln.status === "VERIFIED").map((ln) => ln.fingerprint), false) }, "Remove verification of ticked")),
      )));
    }
    if (!rows.length) rows.push(h("tr", {}, h("td", { colspan: 6, class: "muted" }, "No item has lines that match the filter.")));
    setChildren(body, rows);
    const filtered = f.show !== "all" || words();
    count.textContent = filtered ? `Showing ${items} of ${r.items.length} item(s)${f.show !== "all" ? `, ${lines} of ${allLines.length} line(s)` : ""}.` : "";
    drawIssues();
  };

  // The takeoff's issues, with where each points (as the Check tab's findings): an item's lines,
  // an entry's row. Filtered by words, those about other items only are left out.
  const issueItems = (i) => [...new Set(i.entities.filter((e) => e.startsWith("boq:")).map((e) => e.slice(4)))]
    .filter((code) => r.items.some((it) => String(it.code) === code));
  const drawIssues = () => {
    const all = ["ERROR", "WARNING", "INFO"].flatMap((sev) => r.issues.filter((i) => i.severity === sev));
    const shown = words()
      ? all.filter((i) => {
        const codes = issueItems(i);
        return !codes.length || codes.some((code) => itemShown(r.items.find((it) => String(it.code) === code)));
      })
      : all;
    setChildren(issuesBox, panel(
      `Issues (${r.issues.length})`,
      shown.length < all.length ? h("p", { class: "notes" }, `${all.length - shown.length} issue(s) about other items are not shown (Item filter).`) : null,
      shown.length
        ? table(["", "Code", "Message", ""], shown.map((i) => h(
          "tr",
          { "data-code": i.code },
          h("td", {}, badge(i.severity)),
          h("td", {}, i.code),
          h("td", {}, i.message),
          h("td", { class: "nowrap" }, h("div", { class: "row" }, jumpButtons({
            items: issueItems(i),
            targets: i.entities.filter((e) => !e.startsWith("boq:")),
            tab: i.code === "RULESET_UNCONFIRMED" ? "project" : null,
          }))),
        )))
        : h("p", { class: "muted" }, "No issues."),
    ));
  };

  const counted = (key) => allLines.filter(TAKEOFF_SHOWS[key][1]).length;
  const show = h(
    "select",
    {
      "aria-label": "Lines to show",
      onchange: () => {
        f.show = show.value;
        // The items with lines of the kind asked for are opened, to show those lines.
        if (f.show !== "all") for (const item of r.items) if (item.lines.some(TAKEOFF_SHOWS[f.show][1])) state.openItems.add(String(item.code));
        drawBody();
      },
    },
    Object.entries(TAKEOFF_SHOWS).map(([key, [label]]) => h("option", { value: key, selected: key === f.show }, key === "all" ? `${label} (${allLines.length})` : `${label} (${counted(key)})`)),
  );
  const text = h("input", {
    type: "search",
    "aria-label": "Items to show",
    placeholder: "BOQ no. or words of the description",
    value: f.text,
    style: "width:260px",
    oninput: () => {
      f.text = text.value;
      drawBody();
    },
  });
  const clear = h("button", { class: "small", type: "button", onclick: () => { f.show = "all"; f.text = ""; show.value = "all"; text.value = ""; drawBody(); } }, "Show everything");
  drawBody();

  if (state.lineFocus || state.itemFocus) {
    // Lines or an item asked for (from the drawing, the Check tab, an issue): shown, then forgotten.
    setTimeout(() => {
      document.querySelector("#main tr.focus")?.scrollIntoView({ block: "center" });
      state.lineFocus = null;
      state.itemFocus = null;
    }, 0);
  }
  return [
    panel(
      "Abstract",
      h("p", { class: "notes" }, `Engine ${r.engine_version} · rule set ${r.ruleset.ref} `, badge(r.ruleset.status === "CONFIRMED" ? "CALCULATED" : "NEEDS_REVIEW"), ` ${r.ruleset.status}`),
      r.verifications_lapsed ? h("p", { class: "err" }, `${r.verifications_lapsed} earlier verification(s) no longer hold: those lines changed since they were checked, or have a note that was not there then.`) : null,
      h("div", { class: "row takeoff-filter" }, field("Show", show), field("Item", text), clear, count),
      h("table", {}, h("thead", {}, h("tr", {}, ["BOQ no.", "Description", "Unit", "Quantity", "By level", "Status"].map((t) => h("th", { class: t === "Quantity" ? "num" : null }, t)))), body),
    ),
    r.bbs ? barSchedulePanel(r) : null,
    issuesBox,
  ].filter(Boolean); // spread into replaceChildren(), which would write a null as "null"
}

// The bar bending schedule's totals and the steel abstract, as the takeoff computed them.
function barSchedulePanel(r) {
  const num = (v) => h("td", { class: "num" }, fmt(v));
  const steel = r.steel;
  return panel(
    "Bar bending schedule",
    h("p", { class: "notes" }, `${r.bbs.lines.length} bar group(s). `, h("a", { onclick: () => showBars() }, "Open the Reinforcement tab")),
    table(["Dia (mm)", "Total (m)", "kg", "MT", "Billed kg", "Difference kg", "Status"], r.bbs.totals.map((t) => {
      const d = steel?.diameters.find((x) => x.dia_mm === t.dia_mm);
      return h(
        "tr",
        { class: "clickable", title: "List these bars in the Reinforcement tab", onclick: () => showBars({ dia: t.dia_mm }) },
        h("td", {}, t.dia_mm),
        num(t.total_m),
        num(t.kg),
        num(t.mt),
        num(d?.billed_kg),
        num(d?.difference_kg),
        h("td", {}, badge(t.status)),
      );
    }), { num: ["Total (m)", "kg", "MT", "Billed kg", "Difference kg"] }),
    steel
      ? h("p", { class: "notes" }, `Steel abstract: the schedule weighs ${steel.bbs_kg} kg (${steel.bbs_mt} MT); the steel items' lines bill ${steel.billed_kg} kg, their totals ${steel.billed_mt} MT.`)
      : h("p", { class: "notes" }, "No steel item bills these bars."),
  );
}
