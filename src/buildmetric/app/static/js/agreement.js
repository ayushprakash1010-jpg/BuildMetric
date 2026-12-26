// The estimate's contract: the agreement's items (with headings), the extra items and the
// charges on each. Quantities, rates and percentages are typed and kept as text: the server reads
// each as an exact decimal and computes every amount, charge and total. Nothing here computes
// with them; the Abstract shows the figures the server returns.

import { api, estimateUrl } from "./api.js";
import { sheetPicker } from "./boq.js";
import { field, h, panel, setChildren, table } from "./dom.js";
import {
  addForm, estimateErrorBox, estimateNotice, figureInput, listButtons, missing, replaceEstimate,
  savedEstimate, textInput, unitSelect,
} from "./estimate-forms.js";
import { toast, toastError } from "./messages.js";
import { estimateChanged } from "./saving.js";
import { state } from "./state.js";
import { moveByKey } from "./tables.js";

// A row of the agreement is a heading or an item; a heading being typed may be empty.
export const isHeading = (row) => row.heading !== undefined && row.heading !== null;

export async function viewAgreement() {
  const draft = state.estimateDraft;
  draft.agreement = draft.agreement || [];
  const rows = draft.agreement;
  const [errors, showErrors] = estimateErrorBox();
  const summary = h("p", { class: "notes" });
  const summarize = () => {
    const items = rows.filter((r) => !isHeading(r));
    const count = (test) => items.filter(test).length;
    const parts = [`${items.length} item(s), ${rows.length - items.length} heading(s).`];
    const noRate = count((r) => missing(r.rate));
    const noQty = count((r) => missing(r.qty));
    const noted = count((r) => r.review_note);
    if (noRate) parts.push(h("span", { class: "err" }, ` ${noRate} without a rate (no amount until it is given).`));
    if (noQty) parts.push(h("span", { class: "err" }, ` ${noQty} without the agreement quantity.`));
    if (noted) parts.push(h("span", { class: "warn" }, ` ${noted} with a note to check.`));
    summary.replaceChildren(...parts);
  };
  const tbody = h("tbody", { onkeydown: moveByKey });
  const draw = () => {
    tbody.replaceChildren(
      ...rows.map((row, i) => {
        if (isHeading(row)) {
          return h(
            "tr",
            { class: "heading-row", "data-heading": row.heading },
            h("td", { colspan: 7 }, textInput(row, "heading", { required: true, keepEmpty: true, title: "A heading of the agreement, printed above the items below it" })),
            listButtons(rows, i, draw, `the heading ${row.heading}`),
          );
        }
        const code = textInput(row, "code", { required: true, width: 70 });
        code.addEventListener("change", () => (code.closest("tr").dataset.code = row.code || ""));
        const note = row.review_note
          ? h(
              "span",
              {},
              h("span", { class: "warn" }, row.review_note),
              " ",
              h("button", {
                class: "small",
                title: "The figures are checked: clear the note",
                onclick: () => {
                  delete row.review_note;
                  draw();
                  summarize();
                  estimateChanged();
                },
              }, "Clear"),
            )
          : "";
        return h(
          "tr",
          { "data-code": row.code },
          h("td", {}, code),
          h("td", {}, textInput(row, "description", { required: true, width: 260, long: true })),
          h("td", {}, unitSelect(row)),
          h("td", { class: "num" }, figureInput(row, "qty", { required: true, title: "The quantity the agreement was let for; without it the agreement amount is missing" })),
          h("td", { class: "num" }, figureInput(row, "rate", { required: true, title: "Rupees per unit; without a rate the item's amounts are missing, never 0" })),
          h("td", {}, textInput(row, "remark")),
          h("td", { class: "notes to-check" }, note),
          listButtons(rows, i, draw, `item ${row.code}`),
        );
      }),
    );
    summarize();
  };
  draw();
  state.afterSave = () => {
    showErrors();
    summarize();
  };
  const codes = () => new Set([...rows.filter((r) => !isHeading(r)).map((r) => String(r.code)), ...(draft.extra_items || []).map((x) => String(x.code))]);
  const addItem = addForm(
    [
      ["code", "Item no.", "text", { required: true, width: 70 }],
      ["description", "Description", "text", { required: true, width: 260 }],
      ["unit", "Unit", "unit", { required: true }],
      ["qty", "Agreement qty", "figure"],
      ["rate", "Rate (Rs.)", "figure"],
    ],
    "Add item",
    (entry) => {
      if (codes().has(entry.code)) return `Item ${entry.code} is already in the agreement or the extra items.`;
      rows.push(entry);
      draw();
    },
  );
  const addHeading = addForm([["heading", "Heading", "text", { required: true, width: 260 }]], "Add heading", (entry) => {
    rows.push(entry);
    draw();
  });
  const seed = async (e) => {
    if (!(await savedEstimate())) return;
    e.target.disabled = true;
    try {
      const r = await api("POST", estimateUrl("/agreement/seed"));
      let notice = r.added.length ? `Added ${r.added.length} item(s) of the blocks, without quantity or rate: ${r.added.join(", ")}.` : "Every BOQ item of the blocks is already in the agreement or the extra items.";
      if (r.skipped.length) notice += ` Not added: ${r.skipped.join("; ")}.`;
      replaceEstimate(r.estimate, notice);
    } catch (err) {
      e.target.disabled = false;
      toastError(err.message);
    }
  };
  return [
    estimateNotice(),
    panel(
      "Agreement",
      h("p", { class: "hint" }, "The items of the agreement, in its order and under its headings: each item's number, description and unit, the quantity it was let for and its rate. The server prices them (ROUND(qty × rate), as the blocks' rule set says) against the quantities the blocks measure; see the Abstract. A missing quantity or rate leaves the amount missing, never 0. Figures are kept exactly as typed."),
      summary,
      errors,
      h("div", { class: "table-wrap" }, h("table", { class: "edit agreement" }, h("thead", {}, h("tr", {}, ["Item no.", "Description", "Unit", "Agreement qty", "Rate (Rs.)", "Remark", "To check", ""].map((t) => h("th", {}, t)))), tbody)),
      addItem,
      addHeading,
      h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: seed, title: "Adds each BOQ item of the blocks' projects that the agreement and the extra items do not have, with its number, description and unit only" }, "Copy the blocks' BOQ items"), h("span", { class: "muted" }, "Quantities and rates are then entered from the agreement.")),
    ),
    agreementImport(),
  ].filter(Boolean);
}

function agreementImport() {
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm,.csv" });
  const out = h("div");
  // Off by default: rows whose number the agreement has are then left as they are.
  let updating = false;
  const read = async (sheets) => {
    if (!file.files.length) return;
    if (!(await savedEstimate())) return;
    const chosen = file.files[0];
    const form = new FormData();
    form.append("file", chosen);
    for (const s of sheets || []) form.append("sheets", s);
    form.append("update", updating ? "true" : "false");
    out.replaceChildren(h("p", { class: "muted" }, "Reading…"));
    try {
      const r = await api("POST", estimateUrl("/boq/import"), form, true);
      const update = h("input", { type: "checkbox", checked: updating });
      update.addEventListener("change", () => {
        updating = update.checked;
        read(sheets);
      });
      out.replaceChildren(agreementPreview(r, chosen, sheets, read, update));
    } catch (e) {
      setChildren(out, h("p", { class: "err" }, e.message), sheets ? h("button", { onclick: () => read(null) }, "Read every sheet") : null);
    }
  };
  file.addEventListener("change", () => read(null));
  return panel(
    "Import the agreement from a BOQ file",
    h("p", { class: "hint" }, "Reads the agreement's BOQ (.xlsx or .csv): item numbers, descriptions and units, and the quantity, rate and amount where the file has those columns, exactly as written. Executed, revised or other quantities are not the agreement's and are left unread. Where the file's amount is not ROUND(qty × rate) as the estimate prices it, or a figure is not a number, the item gets a note to check; nothing is corrected or guessed."),
    field("BOQ file", file),
    out,
  );
}

function agreementPreview(r, file, sheets, reread, update) {
  const ticked = new Set(r.rows.filter((row) => row.addable && (row.state === "new" || row.state === "update")).map((row) => row.key));
  const withHeadings = h("input", { type: "checkbox", checked: true });
  const failed = h("div");
  const many = r.sheets.length > 1;
  const add = async () => {
    if (!ticked.size) return toast("Tick the items to add.");
    if (!(await savedEstimate())) return;
    const form = new FormData();
    form.append("file", file);
    for (const s of sheets || []) form.append("sheets", s);
    for (const row of r.rows) if (ticked.has(row.key)) form.append("rows", row.key);
    form.append("headings", withHeadings.checked ? "true" : "false");
    form.append("update", update.checked ? "true" : "false");
    form.append("apply", "true");
    try {
      const done = await api("POST", estimateUrl("/boq/import"), form, true);
      const n = done.imported;
      replaceEstimate(done.estimate, `Added ${n.items} item(s) and ${n.headings} heading(s) from ${file.name}${n.updated ? `; updated ${n.updated} item(s) already in the agreement` : ""}${n.review_notes ? `; ${n.review_notes} item(s) have a note to check` : ""}.`);
    } catch (e) {
      failed.replaceChildren(h("p", { class: "err" }, e.message), h("ul", { class: "issues err" }, (e.detail?.problems || []).map((p) => h("li", {}, p))));
    }
  };
  // A figure as the file gives it; for an item the agreement has, what it says now beside it.
  const figure = (value, text, current) => h(
    "span",
    {},
    value !== null ? value : text ? h("span", { class: "err", title: "not a number: not read" }, `${text} ?`) : "",
    current !== null && current !== undefined && current !== value ? h("span", { class: "prov" }, ` was ${current}`) : null,
  );
  // What a row is beside the estimate, as a label of its own (a DOM node belongs to one row).
  const LABELS = {
    in_agreement: ["prov", " already in the agreement"],
    extra_item: ["prov", " an extra item"],
    update: ["warn", " updates the agreement's item"],
    clash: ["warn", " number used twice"],
  };
  const stateLabel = (state) => (LABELS[state] ? h("span", { class: LABELS[state][0] }, LABELS[state][1]) : null);
  const body = [];
  let heading = null;
  for (const row of r.rows) {
    if (row.heading && row.heading !== heading) body.push(h("tr", { class: "heading-row" }, h("td", { colspan: many ? 10 : 9 }, row.heading)));
    heading = row.heading;
    body.push(h(
      "tr",
      { "data-key": row.key },
      h("td", {}, h("input", { type: "checkbox", checked: ticked.has(row.key), disabled: !row.addable, title: row.why, onchange: (e) => (e.target.checked ? ticked.add(row.key) : ticked.delete(row.key)) })),
      h("td", {}, row.code || h("span", { class: "err" }, "—"), stateLabel(row.state)),
      h("td", {}, row.description),
      h("td", {}, row.unit ?? h("span", { class: "err" }, `${row.unit_text} ?`)),
      h("td", { class: "num" }, figure(row.qty, row.qty_text, row.state === "update" ? row.current_qty : null)),
      h("td", { class: "num" }, figure(row.rate, row.rate_text, row.state === "update" ? row.current_rate : null)),
      h("td", { class: "num" }, figure(row.amount, row.amount_text)),
      h("td", { class: row.amount_differs ? "num err" : "num", "data-computed": row.computed_amount ?? "" }, row.computed_amount ?? ""),
      h("td", { class: "notes" }, row.addable ? row.review_note || "" : h("span", { class: "err" }, row.why)),
      many ? h("td", { class: "muted" }, `${row.sheet}, ${row.row}`) : null,
    ));
  }
  const where = r.sheets.length ? ` on sheet${many ? "s" : ""} ${r.sheets.join(", ")}` : "";
  return h(
    "div",
    {},
    sheetPicker(r, reread),
    h("p", { class: "notes" }, `${r.rows.length} item(s) found${where}; ${r.skipped_headings} heading line(s). `, r.notes.join(" ")),
    r.figures ? null : h("p", { class: "warn" }, "The file has no quantity, rate or amount column: its items are added without figures."),
    h("div", { class: "table-wrap", style: "max-height:50vh" }, table(["", "Item no.", "Description", "Unit", "Qty", "Rate", "Amount in the file", r.item_decimals === null ? "Amount (not checked)" : `ROUND(qty × rate, ${r.item_decimals})`, "To check", ...(many ? ["Sheet, row"] : [])], body, { class: "agreement-preview", num: ["Qty", "Rate", "Amount in the file"] })),
    h(
      "div",
      { class: "row", style: "margin-top:8px" },
      h("label", {}, withHeadings, " Add the file's headings"),
      h("label", { title: "A row whose number the agreement has, in the same unit, sets that item's quantity and rate; its description, heading and place are kept" }, update, " Update qty and rate of matching items already in the agreement"),
      h("button", { class: "primary", onclick: add }, "Add ticked items"),
    ),
    failed,
  );
}

export async function viewExtraItems() {
  const draft = state.estimateDraft;
  draft.extra_items = draft.extra_items || [];
  const rows = draft.extra_items;
  const [errors, showErrors] = estimateErrorBox();
  state.afterSave = showErrors;
  const tbody = h("tbody", { onkeydown: moveByKey });
  const draw = () =>
    tbody.replaceChildren(
      ...rows.map((row, i) => {
        const code = textInput(row, "code", { required: true, width: 70 });
        code.addEventListener("change", () => (code.closest("tr").dataset.code = row.code || ""));
        return h(
          "tr",
          { "data-code": row.code },
          h("td", {}, code),
          h("td", {}, textInput(row, "description", { required: true, width: 240, long: true })),
          h("td", {}, unitSelect(row)),
          h("td", { class: "num" }, figureInput(row, "rate", { required: true, title: "Rupees per unit; without a rate the amount is missing, never 0" })),
          h("td", {}, textInput(row, "rate_source", { required: true, width: 180, long: true, title: "Where the rate comes from: a schedule of rates' item or a rate analysis" })),
          h("td", {}, textInput(row, "reference", { title: "The agreement item it is an extra to, or the order that sanctioned it" })),
          h("td", {}, textInput(row, "approval", { title: "The approval of the extra item (an order's number and date)" })),
          h("td", {}, textInput(row, "remark")),
          listButtons(rows, i, draw, `extra item ${row.code}`),
        );
      }),
    );
  draw();
  const agreement = () => new Set([...(draft.agreement || []).filter((r) => !isHeading(r)).map((r) => String(r.code)), ...rows.map((x) => String(x.code))]);
  const add = addForm(
    [
      ["code", "Item no.", "text", { required: true, width: 70 }],
      ["description", "Description", "text", { required: true, width: 240 }],
      ["unit", "Unit", "unit", { required: true }],
      ["rate", "Rate (Rs.)", "figure"],
      ["rate_source", "Rate source", "text", { width: 180, placeholder: "SOR item, rate analysis…" }],
    ],
    "Add extra item",
    (entry) => {
      if (agreement().has(entry.code)) return `Item ${entry.code} is already in the agreement or the extra items.`;
      rows.push(entry);
      draw();
    },
  );
  return [
    panel(
      "Extra items",
      h("p", { class: "hint" }, "Work the agreement does not have, priced on its own: the blocks measure each extra item like any BOQ item, under its number. Give each its rate and where the rate comes from (a schedule of rates' item, a rate analysis); an extra item without a rate source needs review before it is billed."),
      errors,
      h("div", { class: "table-wrap" }, h("table", { class: "edit extra-items" }, h("thead", {}, h("tr", {}, ["Item no.", "Description", "Unit", "Rate (Rs.)", "Rate source", "Reference", "Approval", "Remark", ""].map((t) => h("th", {}, t)))), tbody)),
      add,
    ),
  ];
}

export const CHARGE_BASES = { total: "the items' total", running: "the running total" };

export async function viewCharges() {
  const draft = state.estimateDraft;
  draft.charges = draft.charges || {};
  const [errors, showErrors] = estimateErrorBox();
  state.afterSave = showErrors;
  const list = (key, title, noun) => {
    draft.charges[key] = draft.charges[key] || [];
    const rows = draft.charges[key];
    const tbody = h("tbody", { onkeydown: moveByKey });
    const draw = () =>
      tbody.replaceChildren(
        ...rows.map((row, i) => {
          const base = h("select", {}, Object.entries(CHARGE_BASES).map(([v, label]) => h("option", { value: v, selected: row.base === v }, label)));
          base.addEventListener("change", () => {
            row.base = base.value;
            estimateChanged();
          });
          return h(
            "tr",
            { "data-charge": row.name },
            h("td", { class: "nowrap" }, String(i + 1)),
            h("td", {}, textInput(row, "name", { required: true, width: 160 })),
            h("td", { class: "num" }, figureInput(row, "percent", { required: true, title: "Per cent, as the agreement or the order says; a rebate is negative" })),
            h("td", {}, base),
            h("td", {}, textInput(row, "citation", { required: true, width: 260, title: "The clause or order that sets the charge" })),
            listButtons(rows, i, draw, `the charge ${row.name}`),
          );
        }),
      );
    draw();
    const add = addForm(
      [
        ["name", "Name", "text", { required: true, width: 160 }],
        ["percent", "Per cent", "figure", { required: true }],
        ["base", "Of", "base"],
        ["citation", "Citation", "text", { required: true, width: 260, placeholder: "clause or order" }],
      ],
      "Add charge",
      (entry) => {
        rows.push({ ...entry, base: entry.base || "total" });
        draw();
      },
    );
    return panel(
      title,
      h("p", { class: "hint" }, `Applied in this order. Of the items' total: a percentage of the total of the ${noun}; of the running total: of that total with the charges above it. Each is rounded as the rule set's amount rules say.`),
      h("div", { class: "table-wrap" }, h("table", { class: `edit charges charges-${key}` }, h("thead", {}, h("tr", {}, ["#", "Name", "Per cent", "Of", "Citation", ""].map((t) => h("th", {}, t)))), tbody)),
      add,
    );
  };
  return [
    panel("Charges", h("p", { class: "hint" }, "Premiums, rebates, cess and taxes on the agreement items and on the extra items, each in its own ordered list. No percentage is built in: each comes from the agreement or an order, cited."), errors),
    list("agreement", "Charges on the agreement items", "agreement items"),
    list("extra", "Charges on the extra items", "extra items"),
  ];
}
