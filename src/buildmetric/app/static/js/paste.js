// Rows pasted from Excel into an editable table: read as text, shown with the column each pasted
// column is taken for, and added as new rows once a person says so. Rows that are there are never
// written over, and nothing is left out without being said.

import { clipboardRows, guess, readCell } from "./clipboard.js";
import { field, fmt, h, setChildren } from "./dom.js";
import { assign, blank, cell, isRequired, valueOf } from "./tables.js";

const MOST_ROWS = 1000;
// Fields two rows never share: a row whose number the table has is not added unless ticked.
const ONE_OF_A_KIND = ["id", "code", "tag"];

/** The panel for pasting into ``list``. ``newRow``: a row before its cells are filled, saying
 *  nothing that a person has not seen; ``doubt(row)``: why a row may not be one to add (it starts
 *  unticked); ``done(rows)``: they were added. */
export function pastePanel(list, columns, { newRow, doubt }, done) {
  const cols = columns.filter((c) => !["custom", "readonly", "checkbox"].includes(c.type)).sort((a, b) => Boolean(a.detail) - Boolean(b.detail));
  const text = h("textarea", { rows: 3, spellcheck: "false" });
  const out = h("div");
  const box = h(
    "div",
    { class: "paste-box", hidden: true },
    h("p", { class: "hint" }, "Copy the rows in Excel (with their headings, if you can) and paste them here: they are added as new rows, and nothing in the table is changed. Excel copies what its cells show, so 5.6975 shown as 5.70 arrives as 5.70."),
    h("label", { class: "field" }, "Rows copied from the sheet", text),
    out,
  );
  let rows = [];
  let taken = null; // { columns, headings, unit }, as guessed or as a person set them
  let base = null; // what every row gets besides its cells
  let ticks = new Map(); // row -> as a person set it
  let at = null; // the column pasted into

  const start = (headings = null) => {
    rows = clipboardRows(text.value);
    ticks = new Map();
    taken = rows.length ? guess(cols, rows, at, headings) : null;
    draw();
  };
  const entry = (cells) => {
    const row = { ...structuredClone(base), ...("id" in base ? { id: newRow().id } : {}) };
    taken.columns.forEach((c, i) => {
      if (c && !(c.key === "id" && cells[i].value === null)) assign(row, c, cells[i].value);
    });
    return row;
  };
  // Every row pasted: its cells as read, and why it may not be one to add.
  const read = () => {
    const own = taken.columns.find((c) => ONE_OF_A_KIND.includes(c?.key));
    const used = new Set(list.map((row) => fmt(own && valueOf(row, own))));
    const before = new Set();
    const mapped = taken.columns.filter(Boolean).length;
    return rows.slice(taken.headings ? 1 : 0).map((raw) => {
      const cells = taken.columns.map((c, i) => (c ? readCell(c, raw[i], taken.unit) : null));
      const row = entry(cells);
      const number = own ? fmt(valueOf(row, own)) : "";
      let why = null;
      if (number && used.has(number)) why = `${number} is already in`;
      else if (number && before.has(number)) why = `${number} twice in these rows`;
      else if (mapped > 1 && cells.filter((x) => x && x.value !== null).length < 2) why = "one value only: a heading or a total?";
      else why = doubt?.(row) || null;
      before.add(number);
      return { raw, cells, why };
    });
  };
  const draw = () => {
    if (rows.length > MOST_ROWS) return setChildren(out, h("p", { class: "err" }, `${rows.length} rows: paste at most ${MOST_ROWS} at a time.`));
    if (!taken) return setChildren(out, h("div", { class: "row" }, h("button", { type: "button", onclick: close }, "Cancel")));
    const lines = read();
    const ticked = (line) => ticks.get(line.raw) ?? !line.why;
    const chosen = lines.filter(ticked);
    const mapped = taken.columns.some(Boolean);
    const strange = chosen.flatMap((line) => line.cells).filter((x) => x && !x.ok).length;
    const add = () => {
      const added = chosen.map((line) => {
        const row = entry(line.cells);
        list.push(row); // one by one: the next id is one that no row has
        return row;
      });
      close();
      done(added);
    };
    const heads = h("tr", {}, h("th", {}, "Add"), taken.columns.map((c, i) => h("th", {}, h("select", {
      "data-at": `head${i}`,
      "aria-label": `Column ${i + 1} is`,
      onchange: (e) => {
        const now = cols[Number(e.target.value)] ?? null;
        taken.columns = taken.columns.map((x, k) => (k === i ? now : x === now ? null : x));
        draw();
      },
    }, h("option", { value: "" }, "(left out)"), cols.map((x, k) => h("option", { value: k, selected: x === c }, x.label))), taken.headings ? h("div", { class: "prov" }, rows[0][i]) : null)));
    const body = lines.map((line, n) => h(
      "tr",
      { class: ticked(line) ? null : "muted" },
      h("td", {}, h("input", { type: "checkbox", "data-at": `tick${n}`, "aria-label": `Add row ${n + 1}`, checked: ticked(line), onchange: (e) => {
        ticks.set(line.raw, e.target.checked);
        draw();
      } }), line.why ? h("div", { class: "warn" }, line.why) : null),
      line.cells.map((x, i) => {
        if (!x) return h("td", { class: "left-out", title: "Left out" }, line.raw[i]);
        if (!x.ok) return h("td", { class: "err", title: "Not understood: added as written, and marked in the table" }, line.raw[i]);
        return h("td", { class: taken.columns[i].num ? "num" : null, title: line.raw[i] || null }, Array.isArray(x.value) ? x.value.join(", ") : fmt(x.value));
      }),
    ));
    // What the rows themselves do not say is the same for all of them, and is said here.
    const same = cols.filter((c) => !c.detail && !taken.columns.includes(c) && !ONE_OF_A_KIND.includes(c.key) && (isRequired(base, c) || !blank(valueOf(base, c))));
    const lengths = taken.columns.some((c) => /_mm$/.test(c?.key || ""));
    const here = out.contains(document.activeElement) ? document.activeElement.dataset.at : null;
    setChildren(
      out,
      h("div", { class: "row" },
        h("label", {}, h("input", { type: "checkbox", "data-at": "headings", checked: taken.headings, onchange: (e) => start(e.target.checked) }), " The first row is headings"),
        lengths ? field("Lengths are in", h("select", { "data-at": "unit", onchange: (e) => {
          taken.unit = e.target.value;
          draw();
        } }, [["m", "metres (shown here in mm)"], ["mm", "millimetres"]].map(([v, label]) => h("option", { value: v, selected: v === taken.unit }, label)))) : null,
        same.length ? h("div", { class: "row paste-same" }, h("span", { class: "muted" }, "The same for every row:"), same.map((c) => field(c.label, cell(base, c, draw, draw)))) : null),
      h("div", { class: "table-wrap" }, h("table", { class: "pasted" }, h("thead", {}, heads), h("tbody", {}, body))),
      taken.columns.includes(null) ? h("p", { class: "notes" }, "Columns left out are not added: choose what each is above it. Quantities, rates and amounts have no column here (BuildMetric measures the quantities).") : null,
      strange ? h("p", { class: "err" }, `${strange} value(s) are not understood. They are added as written and marked: their rows are not measured until you correct them.`) : null,
      h("div", { class: "row" },
        h("button", { type: "button", class: "primary", "data-at": "add", disabled: !mapped || !chosen.length, onclick: add }, `Add ${chosen.length} row${chosen.length === 1 ? "" : "s"}`),
        h("button", { type: "button", onclick: close }, "Cancel")),
    );
    if (here) out.querySelector(`[data-at="${here}"]`)?.focus();
  };
  const close = () => {
    box.hidden = true;
    text.value = "";
    setChildren(out);
  };
  text.addEventListener("input", () => start());
  /** Opens it, with what was pasted into the column ``into`` of the table. */
  box.show = (pasted = "", into = null) => {
    at = into;
    base = newRow();
    text.value = pasted;
    box.hidden = false;
    start();
    box.scrollIntoView({ block: "nearest" });
    text.focus({ preventScroll: true });
  };
  return box;
}
