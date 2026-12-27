// Progress (cumulative RA bills) and Deviation / Comparative Statement (M7d).
// Every total, charge, saving, excess, balance and % difference comes from the server.

import { isHeading } from "./agreement.js";
import { money } from "./amounts.js";
import { estimateUrl } from "./api.js";
import { badge, fmt, h, panel, table } from "./dom.js";
import {
  addForm, estimateErrorBox, estimateNotice, figureInput, listButtons, savedEstimate, statement, textInput,
} from "./estimate-forms.js";
import { downloadFrom, exportProfileQuery, profilePicker } from "./export.js";
import { toast } from "./messages.js";
import { originalImport } from "./progress.js";
import { estimateChanged } from "./saving.js";
import { state } from "./state.js";
import { moveByKey } from "./tables.js";

const APPLIES_TO = {
  both: "Executed & Revised (both)",
  executed: "Executed only",
  revised: "Revised only",
};

export async function viewDeviation() {
  const draft = state.estimateDraft;
  draft.original = draft.original || [];
  draft.adjustments = draft.adjustments || [];
  const [errors, showErrors] = estimateErrorBox();
  const notice = estimateNotice();
  const failed = h("p", { class: "err" });
  const origBody = h("tbody");
  const adjBody = h("tbody", { onkeydown: moveByKey });

  const agrDesc = new Map((draft.agreement || []).filter((r) => !isHeading(r) && r.code).map((r) => [String(r.code), r.description || ""]));

  const drawOrig = () => {
    origBody.replaceChildren(
      ...draft.original.map((row, i) => {
        const code = textInput(row, "code", { required: true, width: 70 });
        code.addEventListener("change", () => (code.closest("tr").dataset.code = row.code || ""));
        return h(
          "tr",
          { "data-code": row.code },
          h("td", {}, code),
          h("td", { class: "notes" }, agrDesc.get(String(row.code)) || h("span", { class: "warn" }, "not in agreement")),
          h("td", { class: "num" }, figureInput(row, "qty")),
          h("td", { class: "num" }, figureInput(row, "rate")),
          h("td", {}, textInput(row, "remark")),
          listButtons(draft.original, i, drawOrig, `Original T.S. item ${row.code}`),
        );
      }),
    );
  };
  drawOrig();

  const seedOrig = () => {
    const have = new Set(draft.original.map((o) => String(o.code)));
    let added = 0;
    for (const r of draft.agreement || []) {
      if (!isHeading(r) && r.code && !have.has(String(r.code))) {
        draft.original.push({ code: String(r.code) });
        have.add(String(r.code));
        added += 1;
      }
    }
    if (!added) return toast("All agreement items are already listed.");
    drawOrig();
    estimateChanged();
  };

  const addOrig = addForm(
    [
      ["code", "Item no.", "text", { required: true, width: 70 }],
      ["qty", "Orig T.S. qty", "figure"],
      ["rate", "Orig T.S. rate", "figure"],
      ["remark", "Remark", "text", { width: 180 }],
    ],
    "Add Original T.S. item",
    (entry) => {
      if (draft.original.some((o) => String(o.code) === String(entry.code))) return `Item ${entry.code} is already in Original T.S.`;
      draft.original.push(entry);
      drawOrig();
    },
  );

  const drawAdj = () => {
    adjBody.replaceChildren(
      ...draft.adjustments.map((row, i) => {
        const appSel = h("select", {}, Object.entries(APPLIES_TO).map(([v, lbl]) => h("option", { value: v, selected: (row.applies_to || "both") === v }, lbl)));
        appSel.addEventListener("change", () => {
          row.applies_to = appSel.value;
          estimateChanged();
        });
        return h(
          "tr",
          { "data-adj": row.description },
          h("td", {}, textInput(row, "description", { required: true, width: 240, long: true })),
          h("td", { class: "num" }, figureInput(row, "amount", { required: true, title: "Signed lump-sum amount in rupees; use negative for deductions/rebates" })),
          h("td", {}, appSel),
          h("td", {}, textInput(row, "citation", { width: 200 })),
          listButtons(draft.adjustments, i, drawAdj, `adjustment '${row.description}'`),
        );
      }),
    );
  };
  drawAdj();

  const addAdj = addForm(
    [
      ["description", "Description", "text", { required: true, width: 220 }],
      ["amount", "Amount (Rs.)", "figure", { required: true }],
      ["citation", "Citation", "text", { width: 180 }],
    ],
    "Add adjustment",
    (entry) => {
      draft.adjustments.push({ ...entry, applies_to: "both" });
      drawAdj();
    },
  );

  const made = statement({
    title: "Comparative Statement",
    part: "deviation",
    draw: deviationPanel,
    first: "Click 'Run deviation' to compute the Revised Abstract and Comparative Statement from the server.",
    none: "Enter Original T.S. items, a Progress bill or an Adjustment to generate the Comparative Statement and Revised Abstract.",
  });
  const download = async () => (await savedEstimate()) && downloadFrom(estimateUrl(`/export.xlsx${exportProfileQuery()}`), "estimate.xlsx", failed);
  state.afterSave = () => {
    showErrors();
    made.afterSave();
  };

  return [
    panel(
      "Comparative & Deviation Statement",
      h("p", { class: "hint" }, "Saving and excess are both against the agreement quantity (MAX(Agreement - Revised, 0) and MAX(Revised - Agreement, 0)). Cumulative work done comes from the latest RA bill. All figures, charge chains, adjustments and comparative percentages are computed by the server."),
      notice,
      errors,
      h("div", { class: "row" },
        h("button", { class: "primary", onclick: made.run }, "Run deviation"),
        profilePicker(),
        h("button", { onclick: download }, "Export Excel (Revised Abstract & Comparative)")),
      failed,
    ),
    made.out,
    panel(
      "Original Technical Sanction (T.S.)",
      h("p", { class: "hint" }, "Sanctioned quantities and rates by agreement item code. Leaving this table empty omits Original T.S. comparisons cleanly without treating them as 0."),
      h("div", { class: "table-wrap" }, h("table", { class: "edit original-ts" }, h("thead", {}, h("tr", {}, ["Item no.", "Agreement item", "Orig T.S. qty", "Orig T.S. rate", "Remark", ""].map((t) => h("th", { class: ["Orig T.S. qty", "Orig T.S. rate"].includes(t) ? "num" : null }, t)))), origBody)),
      addOrig,
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: seedOrig }, "Seed agreement item codes")),
    ),
    originalImport(),
    limitsPanel(draft),
    panel(
      "Section C adjustments (rebate / lump-sum)",
      h("p", { class: "hint" }, "Explicit signed lump-sum adjustments applied after Section A and B charges (e.g., rebate or escalation)."),
      h("div", { class: "table-wrap" }, h("table", { class: "edit adjustments" }, h("thead", {}, h("tr", {}, ["Description", "Amount (Rs.)", "Applies to", "Citation", ""].map((t) => h("th", { class: t === "Amount (Rs.)" ? "num" : null }, t)))), adjBody)),
      addAdj,
    ),
  ];
}

// How far a quantity may exceed the agreement's before its rate can be claimed anew: the contract's.
function limitsPanel(draft) {
  draft.deviation_limits = draft.deviation_limits || [];
  const rows = draft.deviation_limits;
  const tbody = h("tbody", { onkeydown: moveByKey });
  const codes = (text) => text.split(/[,;\s]+/).filter(Boolean);
  const draw = () =>
    tbody.replaceChildren(
      ...rows.map((row, i) => {
        const items = h("input", { value: (row.items || []).join(", "), "data-col": "items", placeholder: "every other item", style: "min-width:200px" });
        items.addEventListener("change", () => {
          row.items = codes(items.value);
          items.value = row.items.join(", ");
          estimateChanged();
        });
        return h(
          "tr",
          { "data-limit": row.name },
          h("td", {}, textInput(row, "name", { required: true, width: 160 })),
          h("td", { class: "num" }, figureInput(row, "percent", { required: true, title: "Per cent above the agreement's quantity" })),
          h("td", {}, items),
          h("td", {}, textInput(row, "citation", { required: true, width: 200, long: true })),
          listButtons(rows, i, draw, `the limit ${row.name}`),
        );
      }),
    );
  draw();
  const add = addForm(
    [
      ["name", "For", "text", { required: true, width: 160, placeholder: "e.g. Building work" }],
      ["percent", "Per cent", "figure", { required: true }],
      ["items", "Items (empty: every other)", "text", { width: 200, placeholder: "2, 3.1, 3.2" }],
      ["citation", "Clause", "text", { required: true, width: 200 }],
    ],
    "Add limit",
    (entry) => {
      rows.push({ ...entry, items: codes(entry.items || "") });
      draw();
    },
  );
  return panel(
    "Deviation limits of the agreement",
    h("p", { class: "hint" }, "How far a quantity may exceed the agreement's at the agreement's rate; the rate of what is beyond can be claimed anew (CPWD's General Conditions of Contract, clause 12.2: the limits are the contract's own, in its Schedule F). None is built in."),
    h("div", { class: "table-wrap" }, h("table", { class: "edit deviation-limits" }, h("thead", {}, h("tr", {}, ["For", "Per cent", "Items", "Clause", ""].map((t) => h("th", { class: t === "Per cent" ? "num" : null }, t)))), tbody)),
    add,
  );
}

function beyondLimits(dev) {
  if (!dev.beyond_limits.length) return null;
  const rows = dev.beyond_limits.map((b) => h(
    "tr",
    { "data-beyond": b.code },
    h("td", {}, b.code), h("td", {}, b.description), h("td", {}, b.unit),
    h("td", { class: "num" }, `${b.percent}%`), h("td", { class: "num" }, b.agreement_qty), h("td", { class: "num" }, b.limit_qty),
    h("td", { class: "num" }, b.revised_qty), h("td", { class: "num warn" }, b.beyond_qty),
    h("td", { class: "num" }, b.beyond_amount === null ? "—" : money(b.beyond_amount)),
    h("td", { class: "notes" }, `${b.limit}: ${b.citation}`),
  ));
  const num = ["Limit", "Agr qty", "Within the limit", "Revised qty", "Beyond it", "At the agreement rate"];
  return panel(
    "Quantities beyond the deviation limit",
    h("p", { class: "hint" }, "The rate of these quantities can be claimed anew: the amounts here are at the agreement's rate until another is fixed."),
    h("div", { class: "table-wrap" }, table(["Code", "Description", "Unit", ...num, "Clause"], rows, { class: "beyond-limits", num })),
  );
}

function deviationPanel(dev) {
  const moneyTd = (v, status, col) => h("td", { class: "num", "data-col": col, "data-value": v ?? "" }, v === null || v === undefined ? h("span", { class: "muted" }, "—") : money(v), status && status !== "CALCULATED" ? [" ", badge(status)] : null);
  const qtyTd = (v, col, warn = false) => h("td", { class: warn ? "num warn" : "num", "data-col": col, "data-value": v ?? "" }, v === null || v === undefined ? "—" : v);
  const sumRow = (label, v, extra = "") => h("tr", {}, h("td", {}, label), h("td", { class: "num total" }, v === null || v === undefined ? "—" : money(v)), h("td", { class: "notes" }, extra));
  const summaryRows = [
    sumRow("Original T.S. total", dev.original_total),
    sumRow("Agreement total", dev.agreement_total),
    sumRow(`Work done total${dev.latest_bill ? ` (${dev.latest_bill})` : ""}`, dev.done_total),
    sumRow("Work to be done total", dev.to_be_done_total),
    sumRow("Saving vs Agreement", dev.saving_total),
    sumRow("Excess vs Agreement", dev.excess_total),
    sumRow("Revised estimate total", dev.revised_total),
    sumRow("Executed vs Original T.S.", dev.executed_vs_original, dev.executed_vs_original_pct !== null && dev.executed_vs_original_pct !== undefined ? `${dev.executed_vs_original_pct}%` : ""),
    sumRow("Revised vs Original T.S.", dev.revised_vs_original, dev.revised_vs_original_pct !== null && dev.revised_vs_original_pct !== undefined ? `${dev.revised_vs_original_pct}%` : ""),
    sumRow("Revised vs Agreement", dev.revised_vs_agreement, dev.revised_vs_agreement_pct !== null && dev.revised_vs_agreement_pct !== undefined ? `${dev.revised_vs_agreement_pct}%` : ""),
  ];

  const rows = [];
  const addSection = (sec, headingLabel, isAgr) => {
    if (!sec) return;
    rows.push(h("tr", { class: "heading-row" }, h("td", { colspan: 18 }, headingLabel)));
    for (const ln of sec.lines) {
      rows.push(h(
        "tr",
        { "data-item": ln.code },
        h("td", {}, ln.code),
        h("td", {}, ln.description),
        h("td", {}, ln.unit),
        qtyTd(isAgr ? ln.original_qty : null, "orig-qty"),
        moneyTd(isAgr ? ln.original_amount : null, null, "orig-amt"),
        qtyTd(isAgr ? ln.agreement_qty : null, "agr-qty"),
        h("td", { class: "num" }, fmt(ln.rate)),
        moneyTd(isAgr ? ln.agreement_amount : null, null, "agr-amt"),
        qtyTd(ln.done_qty, "done-qty"),
        moneyTd(ln.done_amount, null, "done-amt"),
        qtyTd(ln.to_be_done_qty, "tbd-qty", ln.exceeds_revised),
        moneyTd(ln.to_be_done_amount, null, "tbd-amt"),
        qtyTd(isAgr ? ln.saving_qty : null, "saving-qty"),
        moneyTd(isAgr ? ln.saving_amount : null, null, "saving-amt"),
        qtyTd(isAgr ? ln.excess_qty : null, "excess-qty"),
        moneyTd(isAgr ? ln.excess_amount : null, null, "excess-amt"),
        qtyTd(ln.revised_qty, "rev-qty"),
        moneyTd(ln.revised_amount, ln.status, "rev-amt"),
      ));
    }
    const pushTotalRow = (label, getVal, getStatus, totalCls = false) => {
      rows.push(h(
        "tr",
        { class: totalCls ? "total" : "sub" },
        h("td", { colspan: 4 }, label),
        moneyTd(isAgr ? getVal(sec.original) : null, isAgr ? getStatus(sec.original) : null),
        h("td"),
        h("td"),
        moneyTd(isAgr ? getVal(sec.agreement) : null, isAgr ? getStatus(sec.agreement) : null),
        h("td"),
        moneyTd(getVal(sec.done), getStatus(sec.done)),
        h("td"),
        moneyTd(getVal(sec.to_be_done), getStatus(sec.to_be_done)),
        h("td"),
        moneyTd(isAgr ? getVal(sec.saving) : null, isAgr ? getStatus(sec.saving) : null),
        h("td"),
        moneyTd(isAgr ? getVal(sec.excess) : null, isAgr ? getStatus(sec.excess) : null),
        h("td"),
        moneyTd(getVal(sec.revised), getStatus(sec.revised)),
      ));
    };
    pushTotalRow(isAgr ? "Subtotal — Agreement items" : "Subtotal — Extra items", (c) => c?.items_total, (c) => c?.status);
    sec.charges.forEach((ch, idx) => {
      pushTotalRow(`${ch.name} (${ch.percent}% of ${ch.base})`, (c) => c?.charges?.[idx], () => null);
    });
    if (sec.charges.length) {
      pushTotalRow(isAgr ? "Total with charges — Agreement" : "Total with charges — Extra", (c) => c?.with_charges, (c) => c?.status, true);
    }
  };

  addSection(dev.agreement, "A. Agreement items", true);
  addSection(dev.extra, dev.agreement ? "B. Extra items" : "A. Extra items", false);
  if (dev.adjustments.length) {
    rows.push(h("tr", { class: "heading-row" }, h("td", { colspan: 18 }, "Section C adjustments")));
    for (const adj of dev.adjustments) {
      rows.push(h("tr", {}, h("td", { colspan: 8 }, adj.description, adj.citation ? h("span", { class: "prov" }, ` (${adj.citation})`) : null), h("td"), moneyTd(adj.executed_amount), h("td", { colspan: 7 }), moneyTd(adj.revised_amount)));
    }
    rows.push(h("tr", { class: "total" }, h("td", { colspan: 8 }, "Total adjustments"), h("td"), moneyTd(dev.adjustments_executed), h("td", { colspan: 7 }), moneyTd(dev.adjustments_revised)));
  }

  return h(
    "div",
    {},
    panel(
      "Deviation Summary",
      h("p", { class: "notes" }, `Status: `, badge(dev.status), dev.latest_bill ? ` · latest bill ${dev.latest_bill}${dev.latest_bill_date ? ` (${dev.latest_bill_date})` : ""}` : " · no progress bill yet"),
      h("div", { class: "table-wrap" }, table(["Metric", "Amount (Rs.)", "% Deviation"], summaryRows, { class: "deviation-summary", num: ["Amount (Rs.)", "% Deviation"] })),
    ),
    beyondLimits(dev),
    panel(
      "Comparative & Deviation Table",
      h("div", { class: "table-wrap", style: "max-height:65vh" }, table(
        ["Code", "Description", "Unit", "Orig qty", "Orig amt", "Agr qty", "Rate", "Agr amt", "Done qty", "Done amt", "To be done qty", "To be done amt", "Saving qty", "Saving amt", "Excess qty", "Excess amt", "Revised qty", "Revised amt"],
        rows,
        { class: "deviation-table", num: ["Orig qty", "Orig amt", "Agr qty", "Rate", "Agr amt", "Done qty", "Done amt", "To be done qty", "To be done amt", "Saving qty", "Saving amt", "Excess qty", "Excess amt", "Revised qty", "Revised amt"] },
      )),
    ),
  );
}
