// Editable tables bound to arrays in state.model

import { fmt, h, setChildren } from "./dom.js";
import { changed } from "./saving.js";
import { state } from "./state.js";

export function editTable(list, cols, opts = {}) {
  const tbody = h("tbody");
  const head = h("tr", {}, cols.map((c) => h("th", { class: c.num ? "num" : null, title: c.help || null }, c.label)), h("th"));
  const notify = () => {
    changed();
    opts.onChange?.();
  };
  const draw = () => {
    setChildren(
      tbody,
      ...list.map((row, i) =>
        h(
          "tr",
          { class: opts.focus && state.rowFocus && opts.focus(row) === state.rowFocus ? "focus" : null },
          cols.map((c) => h("td", { class: c.num ? "num" : null, style: c.width ? `min-width:${c.width}px` : null }, cell(row, c, draw, notify))),
          h(
            "td",
            {},
            h("button", {
              class: "small danger",
              title: "Delete row",
              onclick: () => {
                list.splice(i, 1);
                draw();
                notify();
              },
            }, "×"),
          ),
        ),
      ),
    );
    if (!list.length) tbody.append(h("tr", {}, h("td", { colspan: cols.length + 1, class: "muted" }, opts.empty || "Nothing yet.")));
  };
  draw();
  const add = opts.newRow
    ? h("button", {
        onclick: () => {
          list.push(opts.newRow());
          draw();
          notify();
        },
      }, opts.addLabel || "Add row")
    : null;
  const wrap = h("div", {}, h("div", { class: "table-wrap" }, h("table", { class: "edit" }, h("thead", {}, head), tbody)), h("div", { class: "row", style: "margin-top:8px" }, add, opts.extra));
  wrap.redraw = draw;
  return wrap;
}

export function cell(row, c, draw, onChange) {
  if (c.type === "custom") return c.render(row, draw);
  const value = c.get ? c.get(row) : row[c.key];
  if (c.type === "readonly") return h("span", { class: "prov" }, fmt(value));
  const missing = value === null || value === undefined || value === "";
  let el;
  if (c.type === "select") {
    const options = (typeof c.options === "function" ? c.options(row) : c.options).map((o) => (Array.isArray(o) ? o : [o, o]));
    el = h(
      "select",
      { onchange: (e) => update(row, c, e.target.value || null, draw, e.target, onChange) },
      c.noBlank ? null : h("option", { value: "" }, c.placeholder || "—"),
      options.map(([v, label]) => h("option", { value: v, selected: v === value }, label)),
    );
    if (!missing && !options.some(([v]) => v === value)) el.append(h("option", { value, selected: true }, `${value} (unknown)`));
  } else if (c.type === "checkbox") {
    el = h("input", {
      type: "checkbox",
      checked: Boolean(value),
      style: "width:auto",
      onchange: (e) => update(row, c, Boolean(e.target.checked), draw, e.target, onChange),
    });
  } else {
    const textVal = c.show ? c.show(value) : Array.isArray(value) ? value.join(", ") : fmt(value);
    el = h("input", {
      value: textVal,
      list: c.list || null,
      placeholder: c.placeholder || null,
      title: c.key === "review_note" && textVal ? textVal : null,
      inputmode: c.type === "int" ? "numeric" : null,
      onchange: (e) => update(row, c, parse(c, e.target.value), draw, e.target, onChange),
    });
  }
  if (c.required && missing) el.classList.add("bad");
  return el;
}

function parse(c, raw) {
  const v = raw.trim();
  if (c.parse) return c.parse(v);
  if (v === "") return null;
  if (c.type === "int") return /^\d+$/.test(v) ? Number(v) : v;
  if (c.type === "intlist") return v.split(/[\s,]+/).filter(Boolean).map((x) => (/^\d+$/.test(x) ? Number(x) : x));
  return v;
}

// Runs once no mouse button is held: a click elsewhere ends an edit when it is pressed, and a row
// that grew before it is released would move from under it, and lose the click.
function whenReleased(run) {
  setTimeout(() => (document.querySelector("body:active") ? whenReleased(run) : run()), 30);
}

function update(row, c, value, draw, el, onChange) {
  if (c.set) c.set(row, value);
  else if (value === null && c.dropEmpty) delete row[c.key];
  else row[c.key] = value;
  el.classList.toggle("bad", Boolean(c.required) && value === null);
  whenReleased(() => el.closest("tr")?.querySelector(".source")?.replaceWith(source(row)));
  if (onChange) onChange();
  else changed();
  if (c.redraw) draw();
}

export const levelOptions = () => (state.model.levels || []).map((l) => [l.id, `${l.id} – ${l.name ?? ""}`]);
export const finishKeys = (calc) => (state.model.boq_items || []).filter((i) => i.calculator === calc).map((i) => i.finish);
export const provCol = { label: "Source", key: "provenance", type: "custom", render: (row) => source(row), help: "Where the entry came from, and which of its values were changed by hand since it was read from a drawing: applying the drawing again keeps those" };

// A value as it is compared with the drawing's (the same as model/hand.py): nothing is null
// however it is written, and lists count by what is in them.
function plain(v) {
  if (v === undefined || v === null || v === false || v === "" || v === "none") return null;
  if (Array.isArray(v)) return v.length ? v.map(plain).map(String).sort().join(" + ") : null;
  if (typeof v === "object") return `${v.length_mm} x ${v.breadth_mm}${(v.count || 1) === 1 ? "" : ` (${v.count} nos)`}`;
  return String(v);
}

// The values of an entry that are not what the drawing gave (as_read): [field, now, read].
function byHand(row) {
  const now = (k) => (k === "along" ? row.from_member?.along : row[k]);
  return Object.entries(row.as_read || {})
    .filter(([k]) => k !== "along" || row.from_member)
    .map(([k, read]) => [k, plain(now(k)), plain(read)])
    .filter(([, value, read]) => value !== read);
}

// Where an entry came from, and what of it was changed by hand.
export function source(row) {
  const changedByHand = byHand(row);
  return h("span", { class: "prov source" }, fmt(row.provenance), changedByHand.length
    ? h("span", { class: "by-hand", title: "Changed by hand: applying the drawing again keeps it" }, changedByHand.map(([k, now, read]) => h("span", {}, `${k.replace(/_mm$/, "").replaceAll("_", " ")} by hand: ${now ?? "none"} (${read === null ? "not read" : `read ${read}`})`)))
    : null);
}

export const noteCol = { label: "Review note", key: "review_note", dropEmpty: true, width: 160, help: "What is still to be checked here: the lines measured from it stay NEEDS REVIEW until you clear this note" };
