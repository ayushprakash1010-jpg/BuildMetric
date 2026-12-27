// The running account (RA) bill, in the order of CPWA Form 26: what each recorded bill says of its
// payment, the recoveries of every bill, and the statement. Every sum of it is the server's.

import { money } from "./amounts.js";
import { estimateUrl } from "./api.js";
import { badge, field, fmt, h, panel, table } from "./dom.js";
import {
  addForm, estimateErrorBox, estimateNotice, figureInput, listButtons, missing, savedEstimate, statement, textInput,
} from "./estimate-forms.js";
import { downloadFrom, exportProfileQuery, profilePicker } from "./export.js";
import { estimateChanged } from "./saving.js";
import { state } from "./state.js";
import { moveByKey } from "./tables.js";

const HEADS = {
  other: "Other heads: 8 (b)",
  this_work: "This work: 8 (a)",
  withheld: "Withheld: 5 (b)",
};
const PLACES = { other: "8 (b)", this_work: "8 (a)", withheld: "5 (b)" };
const RECOVERY_BASES = { gross: "work with its charges", items: "items alone" };
const PAID_FROM = {
  first: () => "this is the first bill of the work",
  passed: (bill) => `${bill}, as it was passed`,
  worked_out: (bill) => `${bill}, as worked out here`,
};

function pickOne(obj, key, options, width) {
  const select = h("select", { "data-col": key, style: `min-width:${width}px` }, Object.entries(options).map(([v, label]) => h("option", { value: v, selected: obj[key] === v }, label)));
  select.addEventListener("change", () => {
    obj[key] = select.value;
    estimateChanged();
  });
  return select;
}

export async function viewRunningBill() {
  const draft = state.estimateDraft;
  draft.progress = draft.progress || [];
  draft.recoveries = draft.recoveries || [];
  const [errors, showErrors] = estimateErrorBox();
  const notice = estimateNotice();
  const failed = h("p", { class: "err" });
  const made = statement({
    title: "Running account bill",
    part: "running_bill",
    draw: billPanels,
    first: "Click 'Make the RA bill' to have the latest bill worked out.",
    none: "Enter a bill on the Progress tab, and the rates on the Agreement tab, to make its statement.",
  });
  const download = async () => (await savedEstimate()) && downloadFrom(estimateUrl(`/export.xlsx${exportProfileQuery()}`), "estimate.xlsx", failed);
  state.afterSave = () => {
    showErrors();
    made.afterSave();
  };
  const entries = h("div");
  const drawEntries = () => entries.replaceChildren(...(draft.progress.length ? [...draft.progress].reverse().map((bill, i) => billEntries(draft, bill, draft.progress.length - 1 - i, drawEntries)) : [panel("Payments of a bill", h("p", { class: "muted" }, "No bill is entered yet: add one with its cumulative quantities on the ", h("a", { href: `#/e/${state.eid}/progress` }, "Progress"), " tab."))]));
  drawEntries();
  return [
    panel(
      "Running account (RA) bill",
      h("p", { class: "hint" }, "The latest bill of the Progress tab as public works pay it (CPWA Form 26): the work up to date, less the bill before, and the memorandum of payments. Nothing is assumed: what is not entered is said, and never counted as nothing paid."),
      notice,
      errors,
      h("div", { class: "row" },
        h("button", { class: "primary", onclick: made.run }, "Make the RA bill"),
        profilePicker(),
        h("button", { onclick: download }, "Export Excel (RA Bill sheet)")),
      failed,
    ),
    made.out,
    recoveriesPanel(draft, drawEntries),
    entries,
  ];
}

// -- what is entered ----------------------------------------------------------------------------

function recoveriesPanel(draft, redrawBills) {
  const rows = draft.recoveries;
  const tbody = h("tbody", { onkeydown: moveByKey });
  const draw = () => {
    tbody.replaceChildren(
      ...rows.map((row, i) => {
        const name = textInput(row, "name", { required: true, width: 190 });
        let was = row.name;
        // What bills as passed say of it goes by its name.
        name.addEventListener("change", () => {
          for (const bill of draft.progress) {
            const kept = bill.as_passed?.recovered_to_date;
            if (kept && was in kept && row.name) {
              kept[row.name] = kept[was];
              if (row.name !== was) delete kept[was];
            }
          }
          was = row.name || was;
          redrawBills();
        });
        return h(
          "tr",
          { "data-recovery": row.name },
          h("td", {}, name),
          h("td", { class: "num" }, figureInput(row, "percent", { required: true, title: "Per cent, as the contract or the order says" })),
          h("td", {}, pickOne(row, "base", RECOVERY_BASES, 176)),
          h("td", {}, pickOne(row, "head", HEADS, 158)),
          h("td", { class: "num" }, figureInput(row, "limit_percent", { title: "Recovered until the total reaches this percentage of the agreement's amount; empty: no limit" })),
          h("td", {}, textInput(row, "citation", { required: true, width: 170, long: true, title: "The clause or order it comes from" })),
          listButtons(rows, i, () => {
            draw();
            redrawBills();
          }, `the recovery ${row.name}`),
        );
      }),
    );
  };
  draw();
  const add = addForm(
    [
      ["name", "Name", "text", { required: true, width: 150, placeholder: "e.g. Security deposit" }],
      ["percent", "Per cent", "figure", { required: true }],
      ["limit_percent", "Until % of agreement", "figure"],
      ["citation", "Clause or order", "text", { required: true, width: 220 }],
    ],
    "Add recovery",
    (entry) => {
      if (rows.some((r) => r.name === entry.name)) return `${entry.name} is listed already.`;
      rows.push({ ...entry, base: "gross", head: "other" });
      draw();
      redrawBills();
    },
  );
  return panel(
    "Recoveries of every bill",
    h("p", { class: "hint" }, "Percentages taken off every running bill on the work since the bill before: a security deposit, income tax, a cess. None is built in: each comes from the contract or an order, cited. A security deposit usually stops once it reaches a percentage of the agreement's amount."),
    h("div", { class: "table-wrap" }, h("table", { class: "edit recoveries" }, h("thead", {}, h("tr", {}, ["Name", "Per cent", "Of the", "Goes to", "Until % of agreement", "Clause or order", ""].map((t) => h("th", { class: ["Per cent", "Until % of agreement"].includes(t) ? "num" : null }, t)))), tbody)),
    add,
  );
}

function billEntries(draft, bill, index, redraw) {
  bill.recoveries = bill.recoveries || [];
  const latest = index === draft.progress.length - 1;
  const first = h("input", { type: "checkbox", checked: Boolean(bill.first), "data-col": "first", onchange: (e) => {
    if (e.target.checked) bill.first = true;
    else delete bill.first;
    estimateChanged();
  } });
  const tbody = h("tbody", { onkeydown: moveByKey });
  const draw = () =>
    tbody.replaceChildren(
      ...bill.recoveries.map((row, i) => h(
        "tr",
        { "data-sum": row.name },
        h("td", {}, textInput(row, "name", { required: true, width: 200 })),
        h("td", { class: "num" }, figureInput(row, "amount", { required: true, title: "In rupees; negative: released or paid back" })),
        h("td", {}, pickOne(row, "head", HEADS, 158)),
        h("td", {}, textInput(row, "note", { width: 200, long: true })),
        listButtons(bill.recoveries, i, draw, `${row.name}`),
      )),
    );
  draw();
  const add = addForm(
    [
      ["name", "What for", "text", { required: true, width: 200, placeholder: "e.g. Material issued" }],
      ["amount", "Amount (Rs.)", "figure", { required: true }],
      ["note", "Note", "text", { width: 180 }],
    ],
    "Add sum",
    (entry) => {
      bill.recoveries.push({ ...entry, head: "other" });
      draw();
    },
  );
  const body = [
    // Also where a bill moved down the list still says it is the first: only here can it be undone.
    index === 0 || bill.first
      ? h("p", {}, h("label", { class: "inline" }, first, ` ${bill.bill || "This bill"} is the first bill of the work: nothing was paid before it`))
      : null,
    h("div", { class: "row" },
      field("Advance payments for work not yet measured, up to date (Rs.)", figureInput(bill, "advance_payments", { title: "Empty: none" })),
      field("Secured advances outstanding (Rs.)", figureInput(bill, "secured_advances", { title: "On the security of materials brought to the site; empty: none" }))),
    h("h3", {}, "Sums recovered or withheld in this bill"),
    h("div", { class: "table-wrap" }, h("table", { class: "edit bill-sums" }, h("thead", {}, h("tr", {}, ["What for", "Amount (Rs.)", "Goes to", "Note", ""].map((t) => h("th", { class: t === "Amount (Rs.)" ? "num" : null }, t)))), tbody)),
    add,
    asPassed(draft, bill),
  ];
  const title = `Payments of ${bill.bill || "a bill"}${latest ? " (latest)" : ""}`;
  // The earlier bills are folded: they matter to what was paid before.
  return latest
    ? h("div", { "data-payments": bill.bill }, panel(title, body))
    : h("section", { class: "panel", "data-payments": bill.bill }, h("details", { open: index === draft.progress.length - 2 && !bill.first && !bill.as_passed }, h("summary", {}, title), body));
}

// What a bill came to as it was passed: kept only while something of it is entered.
function asPassed(draft, bill) {
  const passed = bill.as_passed || {};
  const recovered = passed.recovered_to_date || {};
  const keep = () => {
    if (Object.values(recovered).some((v) => !missing(v))) passed.recovered_to_date = recovered;
    else delete passed.recovered_to_date;
    if (Object.keys(passed).length) bill.as_passed = passed;
    else delete bill.as_passed;
  };
  const input = (obj, key) => {
    const el = figureInput(obj, key);
    el.addEventListener("change", keep);
    return el;
  };
  return h(
    "div",
    {},
    h("h3", {}, "As it was passed"),
    h("p", { class: "hint" }, "Once the bill is passed, enter what it came to: the next bill goes on from these sums. Empty: the next bill goes on from what is worked out here."),
    h("div", { class: "row", "data-passed": bill.bill },
      field("Up-to-date payment, entry (K) (Rs.)", input(passed, "paid_to_date")),
      field("Withheld and not released (Rs.)", input(passed, "withheld_to_date")),
      draft.recoveries.filter((r) => r.name).map((r) => field(`${r.name}, recovered in all (Rs.)`, input(recovered, r.name)))),
  );
}

// -- the statement ------------------------------------------------------------------------------

const unknown = () => h("span", { class: "err" }, "not known");
const sum = (v) => (v === null || v === undefined ? unknown() : money(v));
const sumTd = (v, col = null) => h("td", { class: "num", "data-col": col, "data-value": v ?? "" }, sum(v));
const qtyTd = (v) => h("td", { class: "num" }, v ?? unknown());

function billPanels(bill) {
  const memo = bill.memorandum;
  const says = (state.estimateResult?.issues || []).filter((i) => /^(BILL|RECOVERY)_/.test(i.code));
  const line = (no, label, value, note = "", total = false) => h("tr", { class: total ? "total" : null, "data-no": no }, h("td", {}, no), h("td", {}, label), sumTd(value), h("td", { class: "notes" }, note));
  const advances = memo.advances_entered ? (memo.advance_since === null ? "" : `since the bill before: ${money(memo.advance_since)}`) : "none entered";
  const memorandum = [
    line("1", "Value of work actually measured, up to date (A)", bill.value_to_date),
    line("2", "Advance payments for work not yet measured, up to date", memo.advance_to_date, advances),
    line("3", "Secured advances outstanding", memo.secured_to_date, memo.secured_entered ? "" : "none entered"),
    line("4", "Total (1 + 2 + 3)", memo.total, "", true),
    line("5 (a)", "Deduct: withheld from the previous bills", memo.withheld_previous),
    line("5 (b)", "Deduct: withheld from this bill (released: less than 0)", memo.withheld_this),
    line("6", "Up-to-date payment (4 − 5) (K)", memo.up_to_date_payment, "", true),
    line("7", "Payments already made, entry (K) of the previous bill", memo.paid_before, memo.paid_before_from ? PAID_FROM[memo.paid_before_from](bill.previous_bill) : ""),
    line("8", "Payments now to be made (6 − 7)", memo.payable, "", true),
    line("8 (a)", "By recovery of amounts creditable to this work", memo.this_work),
    line("8 (b)", "By recovery of amounts creditable to other heads of account", memo.other),
    line("8 (c)", "By cheque or transfer", memo.net, memo.net_in_words || "", true),
  ];
  const recoveries = memo.recoveries.map((r) => h(
    "tr",
    { "data-recovered": r.name },
    h("td", {}, PLACES[r.head]),
    h("td", {}, r.name),
    h("td", { class: "num" }, r.percent === null ? "" : `${r.percent}%`),
    r.percent === null ? h("td") : sumTd(r.on),
    r.limit_percent === null ? h("td") : sumTd(r.before),
    r.limit_percent === null ? h("td") : sumTd(r.limit),
    sumTd(r.amount, "amount"),
    h("td", { class: "notes" }, r.citation || ""),
  ));
  return h(
    "div",
    { class: "running-bill" },
    panel(
      `${bill.bill}${bill.date ? ` (${bill.date})` : ""}: memorandum of payments`,
      h("p", { class: "notes" }, "Status: ", badge(bill.status), bill.previous_bill ? ` · previous bill ${bill.previous_bill}${bill.previous_date ? ` (${bill.previous_date})` : ""}` : ""),
      says.length ? h("ul", { class: "issues" }, says.map((i) => h("li", { class: i.severity === "ERROR" ? "err" : i.severity === "WARNING" ? "warn" : null }, i.message))) : null,
      h("div", { class: "table-wrap whole" }, table(["Item", "Memorandum of payments", "Amount (Rs.)", ""], memorandum, { class: "memorandum", num: ["Amount (Rs.)"] })),
      recoveries.length
        ? [h("h3", {}, "Recoveries and sums withheld"), h("div", { class: "table-wrap" }, table(["In item", "Recovery", "Per cent", "Of (Rs.)", "Before (Rs.)", "Until (Rs.)", "In this bill (Rs.)", "From"], recoveries, { class: "recovered", num: ["Per cent", "Of (Rs.)", "Before (Rs.)", "Until (Rs.)", "In this bill (Rs.)"] }))]
        : null,
    ),
    account(bill),
    bill.bills.length > 1 ? soFar(bill) : null,
  );
}

function account(bill) {
  const before = (bill.previous_bill || "previous bill").replaceAll("-", "\u2011"); // RA-1 in one piece
  const heads = ["Item no.", "Description", "Unit", "Rate", "Qty to date", `Qty up to ${before}`, "Qty since", "Amount to date", `Amount up to ${before}`, "Amount since", ""];
  const rows = [];
  for (const [section, title] of [[bill.agreement, "Agreement items"], [bill.extra, "Extra items"]]) {
    if (!section) continue;
    rows.push(h("tr", { class: "heading-row" }, h("td", { colspan: heads.length }, title)));
    for (const ln of section.lines) {
      rows.push(h(
        "tr",
        { "data-item": ln.code },
        h("td", {}, ln.code), h("td", {}, ln.description), h("td", {}, ln.unit),
        h("td", { class: "num" }, missing(ln.rate) ? h("span", { class: "err" }, "not given") : fmt(ln.rate)),
        qtyTd(ln.to_date_qty), qtyTd(ln.previous_qty), qtyTd(ln.this_qty),
        sumTd(ln.to_date_amount), sumTd(ln.previous_amount), sumTd(ln.this_amount),
        h("td", { class: "notes" }, ln.status === "CALCULATED" ? null : badge(ln.status), ln.remark ? ` ${ln.remark}` : ""),
      ));
    }
    const totals = (label, pick, total) => rows.push(h("tr", { class: total ? "total" : "sub" }, h("td", { colspan: 7 }, label), sumTd(section.to_date && pick(section.to_date)), sumTd(section.previous && pick(section.previous)), sumTd(section.since && pick(section.since)), h("td")));
    totals(`Total of the ${title.toLowerCase()}`, (c) => c.items_total);
    section.charges.forEach((charge, i) => totals(`${charge.name} (${charge.percent}% of the ${charge.base === "total" ? "items' total" : "running total"})`, (c) => c.charges[i]));
    if (section.charges.length) totals("Total with the charges", (c) => c.with_charges, true);
  }
  if (!rows.length) rows.push(h("tr", {}, h("td", { colspan: heads.length, class: "muted" }, "No item has a quantity in this bill.")));
  const foot = h("tr", { class: "total" }, h("td", { colspan: 7 }, "Value of work done to date (A), up to the previous bill, and since (F)"), sumTd(bill.value_to_date, "value-to-date"), sumTd(bill.value_previous), sumTd(bill.value_since, "value-since"), h("td"));
  return panel(
    "Account of the work executed",
    bill.value_since_in_words ? h("p", { class: "notes" }, `Since the previous bill: ${bill.value_since_in_words}.`) : null,
    bill.not_executed ? h("p", { class: "notes" }, `${bill.not_executed} item(s) have nothing executed yet and are not listed.`) : null,
    h("div", { class: "table-wrap whole" }, table(heads, rows, { class: "bill-account", num: heads.slice(3, 10), foot: [foot] })),
  );
}

function soFar(bill) {
  return panel(
    "Bills so far",
    h("div", { class: "table-wrap" }, table(
      ["Bill", "Value of work to date (Rs.)", "Since the bill before (Rs.)", "Up-to-date payment (Rs.)", "Now to be paid (Rs.)", ""],
      bill.bills.map((b) => h("tr", {}, h("td", {}, b.date ? `${b.bill} (${b.date})` : b.bill), sumTd(b.value_to_date), sumTd(b.value_since), sumTd(b.up_to_date_payment), sumTd(b.net), h("td", { class: "notes" }, b.as_passed ? "payment as passed" : ""))),
      { class: "bills-so-far", num: ["Value of work to date (Rs.)", "Since the bill before (Rs.)", "Up-to-date payment (Rs.)", "Now to be paid (Rs.)"] },
    )),
  );
}
