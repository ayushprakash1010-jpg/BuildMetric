// Progress: cumulative RA bills, and the original sanction (M7d).

import { isHeading } from "./agreement.js";
import { api, estimateUrl } from "./api.js";
import { itemNumber, sheetPicker, unitRead } from "./boq.js";
import { field, fmt, h, natural, panel, setChildren, table } from "./dom.js";
import {
  addForm, DECIMAL_TEXT, estimateErrorBox, estimateNotice, figureText, listButtons, replaceEstimate,
  savedEstimate, textInput,
} from "./estimate-forms.js";
import { toast } from "./messages.js";
import { estimateChanged } from "./saving.js";
import { state } from "./state.js";

function billableEstimateItems(draft) {
  const out = [];
  for (const row of draft.agreement || []) {
    if (!isHeading(row) && row.code) out.push({ kind: "Agreement", code: String(row.code), description: row.description || "", unit: row.unit || "", qty: row.qty });
  }
  for (const row of draft.extra_items || []) {
    if (row.code) out.push({ kind: "Extra", code: String(row.code), description: row.description || "", unit: row.unit || "", qty: null });
  }
  return out;
}

export async function viewProgress() {
  const draft = state.estimateDraft;
  draft.progress = draft.progress || [];
  const bills = draft.progress;
  const [errors, showErrors] = estimateErrorBox();
  const notice = estimateNotice();
  if (bills.length && (state.progressBillIndex === null || state.progressBillIndex >= bills.length || state.progressBillIndex < 0)) {
    state.progressBillIndex = bills.length - 1;
  } else if (!bills.length) {
    state.progressBillIndex = null;
  }

  const billsBody = h("tbody");
  const qtyBox = h("div");

  const drawQtyPanel = () => {
    if (state.progressBillIndex === null || !bills[state.progressBillIndex]) {
      qtyBox.replaceChildren(panel("Cumulative work done", h("p", { class: "muted" }, "Add a progress bill above to enter cumulative quantities up to that bill.")));
      return;
    }
    const idx = state.progressBillIndex;
    const bill = bills[idx];
    bill.quantities = bill.quantities || {};
    const items = billableEstimateItems(draft);
    const known = new Set(items.map((x) => x.code));
    const unknown = Object.keys(bill.quantities).filter((c) => !known.has(c)).sort(natural);
    const prev = idx > 0 ? bills[idx - 1] : null;
    const devLines = new Map([
      ...(state.estimateResult?.deviation?.agreement?.lines || []),
      ...(state.estimateResult?.deviation?.extra?.lines || []),
    ].map((ln) => [String(ln.code), ln]));

    const rows = [
      ...items.map((it) => ({ ...it, unknown: false })),
      ...unknown.map((c) => ({ kind: "Unknown", code: c, description: "Not in agreement or extra items", unit: "", qty: null, unknown: true })),
    ];

    const copyPrev = () => {
      if (!prev) return;
      bill.quantities = structuredClone(prev.quantities || {});
      estimateChanged();
      drawBills();
      drawQtyPanel();
    };

    qtyBox.replaceChildren(
      panel(
        `Cumulative quantities up to ${bill.bill}${idx === bills.length - 1 ? " (latest)" : ""}`,
        h("p", { class: "hint" }, "Enter cumulative executed quantities from the start of the work up to this bill. Omitting an item in a submitted bill counts as 0 executed; values cannot be negative. If cumulative work done exceeds the measured revised qty, the server flags it and keeps the negative balance."),
        prev ? h("div", { class: "row", style: "margin-bottom:8px" }, h("button", { onclick: copyPrev }, `Copy quantities from ${prev.bill}`)) : null,
        rows.length
          ? h("div", { class: "table-wrap", style: "max-height:60vh" }, h("table", { class: "edit progress-quantities" }, h("thead", {}, h("tr", {}, ["Item no.", "Section", "Description", "Unit", "Agreement qty", "Cumulative done qty", "Revised qty", "To be done"].map((t) => h("th", { class: ["Agreement qty", "Cumulative done qty", "Revised qty", "To be done"].includes(t) ? "num" : null }, t)))), h("tbody", {}, rows.map((it) => {
              const dl = devLines.get(it.code);
              const qInput = h("input", {
                value: fmt(bill.quantities[it.code]),
                inputmode: "decimal",
                "data-code": it.code,
                placeholder: "0 (if omitted)",
              });
              const mark = () => {
                const raw = bill.quantities[it.code];
                qInput.classList.toggle("bad", raw !== undefined && (!DECIMAL_TEXT.test(String(raw)) || String(raw).startsWith("-")));
              };
              qInput.addEventListener("change", () => {
                const v = figureText(qInput.value);
                if (v) bill.quantities[it.code] = v;
                else delete bill.quantities[it.code];
                qInput.value = fmt(bill.quantities[it.code]);
                mark();
                estimateChanged();
                drawBills();
              });
              mark();
              return h(
                "tr",
                { "data-code": it.code },
                h("td", {}, it.code, it.unknown ? h("span", { class: "err" }, " (unknown)") : null),
                h("td", {}, it.kind),
                h("td", {}, it.description),
                h("td", {}, it.unit),
                h("td", { class: "num" }, it.qty ?? "—"),
                h("td", { class: "num" }, qInput),
                h("td", { class: "num" }, dl?.revised_qty ?? "—"),
                h("td", { class: dl?.exceeds_revised ? "num warn" : "num" }, dl?.to_be_done_qty ?? "—"),
              );
            }))))
          : h("p", { class: "muted" }, "Add agreement or extra items first."),
      ),
    );
  };

  const drawBills = () => {
    billsBody.replaceChildren(
      ...bills.map((bill, i) => {
        const selectBtn = h("button", {
          class: i === state.progressBillIndex ? "small primary" : "small",
          onclick: () => {
            state.progressBillIndex = i;
            drawBills();
            drawQtyPanel();
          },
        }, i === state.progressBillIndex ? "Editing" : "Edit qty");
        const count = Object.keys(bill.quantities || {}).length;
        const nameInput = textInput(bill, "bill", { required: true, width: 120 });
        nameInput.addEventListener("change", () => {
          nameInput.closest("tr").dataset.bill = bill.bill || "";
          drawQtyPanel();
        });
        return h(
          "tr",
          { "data-bill": bill.bill, class: i === state.progressBillIndex ? "focus" : null },
          h("td", {}, String(i + 1)),
          h("td", {}, nameInput),
          h("td", {}, textInput(bill, "date", { width: 110, title: "YYYY-MM-DD" })),
          h("td", {}, textInput(bill, "entered_by", { width: 140 })),
          h("td", { class: "num" }, String(count)),
          h("td", {}, textInput(bill, "note", { width: 200 })),
          h("td", { class: "nowrap" }, selectBtn),
          listButtons(bills, i, () => {
            if (state.progressBillIndex !== null && state.progressBillIndex >= bills.length) {
              state.progressBillIndex = bills.length ? bills.length - 1 : null;
            }
            drawBills();
            drawQtyPanel();
          }, `bill ${bill.bill}`),
        );
      }),
    );
  };
  drawBills();
  drawQtyPanel();
  state.afterSave = showErrors;

  const addBill = addForm(
    [
      ["bill", "Bill label", "text", { required: true, width: 120, placeholder: "e.g. RA-1" }],
      ["date", "Date", "text", { width: 110, placeholder: "YYYY-MM-DD" }],
      ["entered_by", "Entered by", "text", { width: 140 }],
      ["note", "Note", "text", { width: 200 }],
    ],
    "Add bill",
    (entry) => {
      bills.push({ ...entry, quantities: {} });
      state.progressBillIndex = bills.length - 1;
      drawBills();
      drawQtyPanel();
    },
  );

  return [
    panel(
      "Progress bills (RA bills)",
      h("p", { class: "hint" }, "Record running account (RA) bills in chronological order; the last bill in this list is taken as cumulative work done to date. Saving checks that quantities are non-negative and flags unknown BOQ codes or cumulative decreases."),
      notice,
      errors,
      h("div", { class: "table-wrap" }, h("table", { class: "edit progress-bills" }, h("thead", {}, h("tr", {}, ["#", "Bill", "Date", "Entered by", "Items entered", "Note", "", ""].map((t) => h("th", { class: t === "Items entered" ? "num" : null }, t)))), billsBody)),
      addBill,
    ),
    qtyBox,
  ];
}

export function originalImport() {
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm,.xls,.csv" });
  const out = h("div");
  const read = async (sheets) => {
    if (!file.files.length) return;
    if (!(await savedEstimate())) return;
    const chosen = file.files[0];
    const form = new FormData();
    form.append("file", chosen);
    for (const s of sheets || []) form.append("sheets", s);
    out.replaceChildren(h("p", { class: "muted" }, "Reading…"));
    try {
      const r = await api("POST", estimateUrl("/original/import"), form, true);
      out.replaceChildren(originalPreview(r, chosen, sheets, read));
    } catch (e) {
      setChildren(out, h("p", { class: "err" }, e.message), sheets ? h("button", { onclick: () => read(null) }, "Read every sheet") : null);
    }
  };
  file.addEventListener("change", () => read(null));
  return panel(
    "Import Original T.S. from file",
    h("p", { class: "hint" }, "Reads Original Technical Sanction (T.S.) quantities, rates and amounts from an Excel/CSV file (preferring Original T.S. / Sanction columns and leaving Agreement, Work Done or Revised columns unread). Only matching Agreement item numbers can be imported."),
    field("Original T.S. file", file),
    out,
  );
}

function originalPreview(r, file, sheets, reread) {
  const ticked = new Set(r.rows.filter((row) => row.addable).map((row) => row.key));
  const failed = h("div");
  const many = r.sheets.length > 1;
  const apply = async () => {
    if (!ticked.size) return toast("Tick the rows to import.");
    if (!(await savedEstimate())) return;
    const form = new FormData();
    form.append("file", file);
    for (const s of sheets || []) form.append("sheets", s);
    for (const row of r.rows) if (ticked.has(row.key)) form.append("rows", row.key);
    form.append("apply", "true");
    try {
      const done = await api("POST", estimateUrl("/original/import"), form, true);
      const n = done.imported;
      replaceEstimate(done.estimate, `Original T.S. imported from ${file.name}: ${n.items} added, ${n.updated} updated.`);
    } catch (e) {
      failed.replaceChildren(h("p", { class: "err" }, e.message), h("ul", { class: "issues err" }, (e.detail?.problems || []).map((p) => h("li", {}, p))));
    }
  };
  const LABELS = {
    update: ["warn", " updates existing Original T.S."],
    not_in_agreement: ["prov", " not in agreement"],
    unit_differs: ["err", " unit differs"],
    clash: ["warn", " number used twice"],
  };
  const body = r.rows.map((row) => h(
    "tr",
    { "data-key": row.key },
    h("td", {}, h("input", { type: "checkbox", checked: ticked.has(row.key), disabled: !row.addable, title: row.why, onchange: (e) => (e.target.checked ? ticked.add(row.key) : ticked.delete(row.key)) })),
    h("td", {}, itemNumber(row), LABELS[row.state] ? h("span", { class: LABELS[row.state][0] }, LABELS[row.state][1]) : null),
    h("td", {}, row.description),
    h("td", {}, unitRead(row)),
    h("td", { class: "num" }, row.qty ?? (row.qty_text ? `${row.qty_text} ?` : "")),
    h("td", { class: "num" }, row.rate ?? (row.rate_text ? `${row.rate_text} ?` : "")),
    h("td", { class: "num" }, row.amount ?? (row.amount_text ? `${row.amount_text} ?` : "")),
    h("td", { class: row.amount_differs ? "num err" : "num" }, row.computed_amount ?? ""),
    h("td", { class: "notes" }, row.addable ? row.review_note || "" : h("span", { class: "err" }, row.why)),
  ));
  return h(
    "div",
    {},
    sheetPicker(r, reread),
    h("p", { class: "notes" }, `${r.rows.length} row(s) found${many ? ` across ${r.sheets.length} sheet(s)` : ""}. `, r.notes.join(" ")),
    h("div", { class: "table-wrap", style: "max-height:50vh" }, table(["", "Item no.", "Description", "Unit", "Orig T.S. qty", "Orig T.S. rate", "File amount", r.item_decimals === null ? "Computed" : `ROUND(qty × rate, ${r.item_decimals})`, "To check"], body, { class: "original-preview", num: ["Orig T.S. qty", "Orig T.S. rate", "File amount"] })),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: apply }, "Import ticked Original T.S. items")),
    failed,
  );
}
