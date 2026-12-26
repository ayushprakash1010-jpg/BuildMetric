// The abstract of cost: the amounts the server returns, as they are.

import { CHARGE_BASES } from "./agreement.js";
import { badge, h, panel, table } from "./dom.js";

// Rupees as the server wrote them, with thousands separators added to the text (as the
// workbook's #,##0.00 shows them). The digits are never changed.
export function money(v) {
  if (v === null || v === undefined) return null;
  const [whole, frac] = String(v).split(".");
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (frac !== undefined ? `.${frac}` : "");
}

function amountCell(v, status, attrs = {}) {
  const shown = v === null || v === undefined ? h("span", { class: "err", title: "missing: see the issues" }, "missing") : money(v);
  return h("td", { class: "num", "data-value": v ?? "", ...attrs }, shown, status && status !== "CALCULATED" ? [" ", badge(status)] : null);
}

// The quantity the blocks measure of a priced item: "missing" when it is measured but the server
// gives no quantity (in another unit, or units that do not add up), never a blank.
function measuredQty(line) {
  if (!line.measured) return h("td", { class: "num", "data-col": "measured-qty" }, h("span", { class: "muted" }, "not measured"));
  const missingQty = line.measured_qty === null || line.measured_qty === undefined;
  return h("td", { class: "num", "data-col": "measured-qty", "data-value": line.measured_qty ?? "" }, missingQty ? h("span", { class: "err", title: "missing: see the issues" }, "missing") : line.measured_qty);
}

export function amountsPanel(a) {
  const parts = [];
  parts.push(
    a.rules
      ? h("p", { class: "notes" }, `Amounts rounded as rule set ${a.ruleset_ref} says: items to ${a.rules.item_decimals}, charges to ${a.rules.charge_decimals}, grand totals to ${a.rules.total_decimals} decimals.`)
      : h("p", { class: "err" }, "The blocks' rule sets give no amount rules: no amount is given. See the issues."),
  );
  const remark = (line) => h("td", { class: "notes" }, [line.remark, line.review_note ? h("span", { class: "warn" }, ` To check: ${line.review_note}`) : null]);
  const chargeLabel = (c) => h("span", {}, `${c.charge.name}: ${c.charge.percent} % of ${CHARGE_BASES[c.charge.base]}`, h("span", { class: "prov" }, ` ${c.charge.citation}`));
  const g = a.agreement;
  const x = a.extra;
  parts.push(
    h("h3", {}, "Grand totals"),
    table(
      ["", "Rs.", "Status"],
      [
        g ? h("tr", { "data-total": "agreement-grand" }, h("td", {}, "As agreed (the agreement items with their charges)"), amountCell(a.agreement_grand_total, null, { class: "num total" }), h("td", {}, badge(a.agreement_grand_status))) : null,
        h("tr", { "data-total": "measured-grand" }, h("td", {}, "As measured (the agreement and extra items with their charges)"), amountCell(a.measured_grand_total, null, { class: "num total" }), h("td", {}, badge(a.measured_grand_status))),
      ],
      { class: "amounts grand-totals", num: ["Rs."] },
    ),
    a.unpriced.length ? h("p", { class: "err" }, `Not in these totals: ${a.unpriced.length} item(s) measured by the blocks without a price (Not priced, below).`) : null,
  );
  if (g) {
    const body = [];
    let heading = null;
    for (const line of g.lines) {
      if (line.heading && line.heading !== heading) body.push(h("tr", { class: "heading-row" }, h("td", { colspan: 10 }, line.heading)));
      heading = line.heading;
      body.push(h(
        "tr",
        { "data-item": line.code },
        h("td", {}, line.code),
        h("td", {}, line.description),
        h("td", {}, line.unit),
        h("td", { class: "num" }, line.agreement_qty ?? h("span", { class: "err" }, "missing")),
        amountCell(line.rate, null, { "data-col": "rate" }),
        amountCell(line.agreement_amount, line.agreement_status, { "data-col": "agreement" }),
        measuredQty(line),
        line.measured ? amountCell(line.measured_amount, line.measured_status, { "data-col": "measured" }) : h("td", { class: "num muted" }, "—"),
        h("td", {}, badge(line.status)),
        remark(line),
      ));
    }
    const total = (label, attr, agreed, measured, agreedStatus, measuredStatus) =>
      h("tr", { class: "total", "data-total": attr }, h("td", { colspan: 5 }, label), amountCell(agreed, agreedStatus, { "data-col": "agreement" }), h("td"), amountCell(measured, measuredStatus, { "data-col": "measured" }), h("td"), h("td"));
    const foot = [total("Total of the agreement items", "agreement", g.agreement_total, g.measured_total, g.agreement_status, g.measured_status)];
    g.charges.forEach((c, i) => foot.push(h("tr", { "data-charge": i }, h("td", { colspan: 5 }, chargeLabel(c)), amountCell(c.agreement, null, { "data-col": "agreement" }), h("td"), amountCell(c.measured, null, { "data-col": "measured" }), h("td"), h("td"))));
    if (g.charges.length) foot.push(total("Total with the charges", "agreement-with-charges", g.agreement_with_charges, g.measured_with_charges, g.agreement_status, g.measured_status));
    parts.push(h("h3", {}, "Agreement items"), h("div", { class: "table-wrap whole" }, table(["BOQ no.", "Description", "Unit", "Agreement qty", "Rate", "Agreement amount", "Measured qty", "Measured amount", "Status", "Remark"], body, { class: "amounts agreement-amounts", foot, num: ["Agreement qty", "Rate", "Agreement amount", "Measured qty", "Measured amount"] })));
  }
  if (x) {
    const body = x.lines.map((line) => h(
      "tr",
      { "data-item": line.code },
      h("td", {}, line.code),
      h("td", {}, line.description),
      h("td", {}, line.unit),
      amountCell(line.rate, null, { "data-col": "rate" }),
      h("td", { class: line.rate_source ? "notes" : "notes err" }, line.rate_source || "no rate source"),
      measuredQty(line),
      line.measured ? amountCell(line.measured_amount, line.measured_status, { "data-col": "measured" }) : h("td", { class: "num muted" }, "—"),
      h("td", {}, badge(line.status)),
      h("td", { class: "notes" }, [line.reference && `Ref. ${line.reference}`, line.approval && `Approval ${line.approval}`, line.remark].filter(Boolean).join("; ")),
    ));
    const total = (label, attr, value) => h("tr", { class: "total", "data-total": attr }, h("td", { colspan: 6 }, label), amountCell(value, x.measured_status, { "data-col": "measured" }), h("td"), h("td"));
    const foot = [total("Total of the extra items", "extra", x.measured_total)];
    x.charges.forEach((c, i) => foot.push(h("tr", { "data-charge": i }, h("td", { colspan: 6 }, chargeLabel(c)), amountCell(c.measured, null, { "data-col": "measured" }), h("td"), h("td"))));
    if (x.charges.length) foot.push(total("Total with the charges", "extra-with-charges", x.measured_with_charges));
    parts.push(h("h3", {}, "Extra items"), h("div", { class: "table-wrap whole" }, table(["BOQ no.", "Description", "Unit", "Rate", "Rate source", "Measured qty", "Amount", "Status", "Reference, approval, remark"], body, { class: "amounts extra-amounts", foot, num: ["Rate", "Measured qty", "Amount"] })));
  }
  if (a.unpriced.length) {
    parts.push(
      h("h3", {}, "Not priced"),
      h("p", { class: "err" }, "Measured by the blocks but in neither the agreement nor the extra items: not priced. Add them on the Agreement or Extra items tab."),
      table(["BOQ no.", "Description", "Unit", "Measured qty", "Status"], a.unpriced.map((line) => h("tr", { "data-item": line.code }, h("td", {}, line.code), h("td", {}, line.description), h("td", {}, line.unit), h("td", { class: "num" }, line.measured_qty ?? ""), h("td", {}, badge(line.status)))), { class: "amounts unpriced", num: ["Measured qty"] }),
    );
  }
  return panel("Abstract of cost", ...parts);
}
