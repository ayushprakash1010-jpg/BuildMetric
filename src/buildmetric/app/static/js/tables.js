// Editable tables bound to arrays in state.model

import { allowed } from "./api.js";
import { clipboardRows } from "./clipboard.js";
import { fmt, h, setChildren } from "./dom.js";
import { toast } from "./messages.js";
import { pastePanel } from "./paste.js";
import { changed, saveWithReason } from "./saving.js";
import { state } from "./state.js";

// The rows whose further fields a person opened or closed, for as long as the page is open.
const opened = new WeakSet();
const closed = new WeakSet();

export const valueOf = (row, c) => (c.get ? c.get(row) : row[c.key]);
export const blank = (v) => v === null || v === undefined || v === "" || v === false || (Array.isArray(v) && !v.length);
export const isRequired = (row, c) => (typeof c.required === "function" ? c.required(row) : Boolean(c.required));
const wanting = (row, c) => isRequired(row, c) && blank(valueOf(row, c));
const nameOf = (c) => c.key || c.label;

/** A table of rows a person edits in place. A column with ``detail`` (true, or whether this row
 *  uses the field) is not a column: it is one of the row's further fields, opened below the row
 *  by its last button. What is set there is said beside the button, so nothing set is hidden, and
 *  a field still needed opens them. With ``opts.paste`` ({ what, newRow, doubt }: see paste.js)
 *  rows copied from a spreadsheet can be added too. ``opts.beforeRemove(row)``: whether the row
 *  can be taken out by itself (false: it was not, or everything about it is done already). */
export function editTable(list, cols, opts = {}) {
  const more = cols.some((c) => c.detail);
  // The source of a row with further fields is said with them: one narrow column less.
  const beside = more ? cols.find((c) => c === provCol) : null;
  const main = cols.filter((c) => !c.detail && c !== beside);
  const tbody = h("tbody");
  const drawn = new Map(); // row -> its tr, and that of its further fields
  const head = h(
    "tr",
    {},
    main.map((c) => h("th", { class: c.num ? "num" : null, title: c.help || null }, c.label)),
    more ? h("th", { title: "Fields fewer rows need: what is set is said here" }, beside ? "Source, more" : "More") : null,
    h("th"),
  );
  const notify = () => {
    changed();
    opts.onChange?.();
  };
  const fields = (row) => cols.filter((c) => c.detail && (c.detail === true || c.detail(row) || !blank(valueOf(row, c))));
  const isOpen = (row, shown) => {
    if (!opened.has(row) && !closed.has(row) && shown.some((c) => wanting(row, c))) opened.add(row);
    return shown.length > 0 && opened.has(row);
  };
  const cellOf = (row, c) => cell(row, c, () => whenReleased(() => redraw(row)), () => {
    notify();
    whenReleased(() => refresh(row));
  });
  // What of the further fields is set, in words, and the source.
  const said = (row) => {
    const shown = fields(row);
    const set = shown.filter((c) => !blank(valueOf(row, c)) && c.type !== "custom");
    return h("div", { class: "more-said" },
      beside ? source(row) : null,
      set.map((c) => h("span", { class: c === noteCol ? "more-note" : null, title: `${c.label}: ${brief(row, c)}` }, h("b", {}, c.short || c.label), " ", brief(row, c))));
  };
  const toggle = (row, shown, open) => {
    const needs = shown.filter((c) => wanting(row, c)).map((c) => c.label);
    return h("button", {
      class: `small more-button${needs.length ? " bad" : ""}`,
      "aria-expanded": String(open),
      title: needs.length ? `Still needed: ${needs.join(", ")}` : shown.map((c) => c.label).join(", "),
      onclick: () => {
        opened[open ? "delete" : "add"](row);
        closed[open ? "add" : "delete"](row);
        redraw(row);
      },
    }, needs.length ? "Fill in " : "More ", h("span", { "aria-hidden": "true" }, open ? "▴" : "▾"));
  };
  const build = (row) => {
    const shown = fields(row);
    const open = isOpen(row, shown);
    const tr = h(
      "tr",
      { class: opts.focus && state.rowFocus && opts.focus(row) === state.rowFocus ? "focus" : null },
      main.map((c) => h("td", { class: c.num ? "num" : null, style: c.width ? `min-width:${c.width}px` : null }, cellOf(row, c))),
      more ? h("td", { class: "more" }, shown.length ? toggle(row, shown, open) : null, said(row)) : null,
      h("td", {}, h("button", { class: "small danger", title: "Delete row", onclick: () => remove(row) }, "×")),
    );
    const sub = open
      ? h("tr", { class: "detail" }, h("td", { colspan: main.length + 2 }, h("div", { class: "details" }, shown.map((c) => h(
        "label",
        { class: "field", title: c.help || null, style: `width:${Math.max(c.width || 0, 130)}px` },
        c.label,
        cellOf(row, c),
      )))))
      : null;
    return { tr, sub };
  };
  // One row drawn again, the person left in the cell they are in; while they type in it, only
  // once they leave it.
  let typing = null;
  const waiting = new Set();
  const redraw = (row) => {
    const old = drawn.get(row);
    if (!old?.tr.isConnected) return;
    const has = (el) => Boolean(el) && (old.tr.contains(el) || Boolean(old.sub?.contains(el)));
    if (has(typing)) {
      waiting.add(row);
      return;
    }
    const at = document.activeElement;
    const inside = has(at);
    const [col, from, to] = inside ? [at.dataset.col, at.selectionStart, at.selectionEnd] : [];
    const button = inside && at.classList.contains("more-button");
    const now = build(row);
    drawn.set(row, now);
    old.sub?.remove();
    old.tr.replaceWith(now.tr, ...(now.sub ? [now.sub] : []));
    if (!inside) return;
    const back = [now.tr, now.sub].filter(Boolean).map((el) => el.querySelector(button ? ".more-button" : `[data-col="${CSS.escape(col || "")}"]`)).find(Boolean);
    back?.focus();
    if (back?.setSelectionRange && typeof from === "number") back.setSelectionRange(from, to);
  };
  // What is said of the row beside its cells: they stay as they are, a person may be in one.
  const refresh = (row) => {
    const now = drawn.get(row);
    if (!now?.tr.isConnected) return;
    if (more) now.tr.querySelector(".more-said").replaceWith(said(row));
    else now.tr.querySelector(".source")?.replaceWith(source(row));
  };
  const remove = async (row) => {
    if (opts.beforeRemove && !(await opts.beforeRemove(row))) return;
    const at = list.indexOf(row);
    list.splice(at, 1);
    draw();
    notify();
    drawn.get(list[Math.min(at, list.length - 1)])?.tr.querySelector("button.danger").focus();
  };
  const draw = () => {
    drawn.clear();
    setChildren(tbody, ...list.map((row) => {
      const now = build(row);
      drawn.set(row, now);
      return [now.tr, now.sub];
    }));
    if (!list.length) tbody.append(h("tr", {}, h("td", { colspan: main.length + 2, class: "muted" }, opts.empty || "Nothing yet.")));
  };
  draw();
  tbody.addEventListener("keydown", moveByKey);
  tbody.addEventListener("input", (e) => {
    if (e.target.matches("input:not([type=checkbox]), textarea")) typing = e.target;
  });
  tbody.addEventListener("focusout", () => {
    typing = null;
    for (const row of waiting) whenReleased(() => redraw(row));
    waiting.clear();
  });
  const add = opts.newRow
    ? h("button", {
        onclick: () => {
          const row = opts.newRow();
          list.push(row);
          draw();
          notify();
          drawn.get(row).tr.querySelector("[data-col]")?.focus();
        },
      }, opts.addLabel || "Add row")
    : null;
  const paste = opts.paste && allowed("project.edit")
    ? pastePanel(list, cols, { newRow: opts.newRow, ...opts.paste }, async (rows) => {
        draw();
        opts.onChange?.();
        drawn.get(rows[0]).tr.scrollIntoView({ block: "nearest" });
        const said = `${rows.length} row${rows.length === 1 ? "" : "s"}`;
        await saveWithReason(`${said} pasted into the ${opts.paste.what}`);
        toast(`${said} added to the ${opts.paste.what}. Undo last change takes them out again.`, "info");
      })
    : null;
  // Several cells pasted into one: rows of a sheet, not the text of that cell.
  if (paste) {
    tbody.addEventListener("paste", (e) => {
      const text = e.clipboardData?.getData("text/plain") || "";
      const rows = clipboardRows(text);
      if (!rows.some((row) => row.length > 1) && (rows.length < 2 || e.target.matches("textarea"))) return;
      e.preventDefault();
      paste.show(text, e.target.dataset?.col);
    });
  }
  const pasteButton = paste ? h("button", { title: "Adds rows copied from a sheet, after showing how they are read", onclick: () => paste.show() }, "Paste rows from Excel") : null;
  const wrap = h("div", {}, h("div", { class: "table-wrap" }, h("table", { class: "edit" }, h("thead", {}, head), tbody)), h("div", { class: "row", style: "margin-top:8px" }, add, pasteButton, opts.extra), paste);
  wrap.redraw = draw;
  wrap.redrawRow = redraw;
  return wrap;
}

// Enter goes to the same column of the next row (Shift+Enter: the one before), as in a
// spreadsheet; so do the arrows up and down, where they mean nothing in the cell itself (a list
// to choose from keeps them, and a text of several lines does until its first or last).
export function moveByKey(e) {
  const el = e.target;
  const col = el.dataset?.col;
  if (!col || e.isComposing || e.altKey || e.ctrlKey || e.metaKey) return;
  let step = 0;
  if (e.key === "Enter") step = e.shiftKey ? -1 : 1;
  else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !e.shiftKey && el.matches("input:not([type=checkbox]):not([list]), textarea")) {
    step = e.key === "ArrowDown" ? 1 : -1;
    if (el.matches("textarea") && (el.selectionStart !== el.selectionEnd || el.selectionStart !== (step > 0 ? el.value.length : 0))) return;
  }
  if (!step) return;
  e.preventDefault(); // Enter in a text of several lines too: a description is one paragraph
  const tr = el.closest("tr");
  const rows = [...tr.parentElement.children].filter((r) => (r === tr) || r.classList.contains("detail") === tr.classList.contains("detail"));
  // The next row that has the column: a heading between two items has none of theirs.
  let next = null;
  for (let i = rows.indexOf(tr) + step; rows[i] && !next; i += step) next = rows[i].querySelector(`[data-col="${CSS.escape(col)}"]`);
  if (!next) {
    // The last row: kept, not left. The browser says it changed, once: a change of our own would
    // come beside the one it makes when the cell is left.
    el.blur();
    el.focus();
    return;
  }
  next.focus();
  next.select?.();
}

// A set field in a few words.
function brief(row, c) {
  if (c.type === "checkbox") return "yes";
  const v = valueOf(row, c);
  const text = c.show ? c.show(v) : Array.isArray(v) ? v.join(", ") : fmt(v);
  return text.length > 90 ? `${text.slice(0, 88)}…` : text;
}

export function cell(row, c, draw, onChange) {
  if (c.type === "custom") return c.render(row, draw);
  const value = valueOf(row, c);
  const placeholder = (typeof c.placeholder === "function" ? c.placeholder(row) : c.placeholder) || null;
  if (c.type === "readonly") return h("span", { class: "prov" }, fmt(value) || placeholder);
  const missing = value === null || value === undefined || value === "";
  let el;
  if (c.type === "select") {
    el = choice(row, c, value, missing, placeholder, draw, onChange);
  } else if (c.type === "checkbox") {
    el = h("input", {
      type: "checkbox",
      checked: Boolean(value),
      style: "width:auto",
      onchange: (e) => update(row, c, Boolean(e.target.checked), draw, e.target, onChange),
    });
  } else {
    const textVal = c.show ? c.show(value) : Array.isArray(value) ? value.join(", ") : fmt(value);
    const long = c.type === "long";
    el = h(long ? "textarea" : "input", {
      ...(long ? { rows: 1 } : { value: textVal }),
      list: c.list || null,
      placeholder,
      title: c.key === "review_note" && textVal ? textVal : null,
      inputmode: c.type === "int" ? "numeric" : null,
      onchange: (e) => update(row, c, parse(c, e.target.value), draw, e.target, onChange),
    });
    if (long) {
      el.value = textVal;
      grow(el);
    }
  }
  el.dataset.col = nameOf(c);
  if (missing && isRequired(row, c)) el.classList.add("bad");
  return el;
}

// A choice. Options are values, [value, label] or [value, label, short], or { group, options }
// of them; the short form is what the closed cell shows, the labels what the open list does.
function choice(row, c, value, missing, placeholder, draw, onChange) {
  const el = h("select", { onchange: (e) => update(row, c, e.target.value || null, draw, e.target, onChange) });
  const all = [];
  const fill = (open) => {
    const now = el.childElementCount ? el.value || null : value;
    const given = typeof c.options === "function" ? c.options(row) : c.options;
    const option = (o) => {
      const [v, label, short] = Array.isArray(o) ? o : [o, o];
      all.push(String(v));
      return h("option", { value: v, title: short ? label : null, selected: String(v) === String(now) }, open ? label : short ?? label);
    };
    all.length = 0;
    setChildren(
      el,
      c.noBlank ? null : h("option", { value: "" }, placeholder || "—"),
      given.map((o) => (o?.group ? h("optgroup", { label: o.group }, o.options.map(option)) : option(o))),
    );
    if (blank(now)) el.value = "";
    else if (!all.includes(String(now))) el.append(h("option", { value: now, selected: true }, `${now} (unknown)`));
    const at = given.flatMap((o) => o?.group ? o.options : [o]).find((o) => Array.isArray(o) && String(o[0]) === String(now));
    if (at?.[2]) el.title = at[1];
  };
  fill(false);
  if (typeof c.options === "function") {
    // What can be chosen may have changed since the row was drawn; the list opens in full words.
    el.addEventListener("pointerdown", () => fill(true));
    el.addEventListener("keydown", (e) => (e.key === " " || (e.altKey && e.key.startsWith("Arrow"))) && fill(true));
    el.addEventListener("blur", () => fill(false));
    el.addEventListener("change", () => fill(false));
  }
  return el;
}

// A text of several lines as high as it is, up to the height its style allows.
export function grow(el) {
  if (CSS.supports("field-sizing", "content")) return;
  const fit = () => {
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 2}px`;
  };
  el.addEventListener("input", fit);
  requestAnimationFrame(fit);
}

/** What a person typed for a column, as its value; left as typed when it is not one. */
export function parse(c, raw) {
  const v = c.type === "long" ? raw.replace(/\s*[\r\n]+\s*/g, " ").trim() : raw.trim();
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

export function assign(row, c, value) {
  if (c.set) c.set(row, value);
  else if (value === null && c.dropEmpty) delete row[c.key];
  else row[c.key] = value;
}

function update(row, c, value, draw, el, onChange) {
  if (JSON.stringify(value) === JSON.stringify(valueOf(row, c) ?? null)) return; // nothing changed
  assign(row, c, value);
  el.classList.toggle("bad", value === null && isRequired(row, c));
  if (onChange) onChange();
  else changed();
  if (c.redraw) draw();
}

/** The first of W1, W2, ... that no row has: after a row is deleted, the count is a taken id. */
export function freeId(prefix, ...lists) {
  const taken = new Set(lists.flat().map((x) => String(x?.id)));
  let n = lists.flat().length + 1;
  while (taken.has(`${prefix}${n}`)) n++;
  return `${prefix}${n}`;
}

export const levelOptions = () => (state.model.levels || []).map((l) => [l.id, `${l.id} – ${l.name ?? ""}`, l.id]);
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

// The floor an entry is a copy of, by the id its source had there ("GF-STORE-5700x3000": GF); the
// whole id where it does not say a level.
function copyOf(id) {
  const levels = (state.model?.levels || []).map((l) => l.id).filter((level) => level && id.startsWith(`${level}-`));
  const of = levels.sort((a, b) => b.length - a.length)[0] || id;
  return h("span", { class: "copied", title: `Made by repeating a floor: a copy of ${id}` }, `copy of ${of}`);
}

// Where an entry came from (another floor's entry, where the floor was repeated), and what of it
// was changed by hand.
export function source(row) {
  const changedByHand = byHand(row);
  return h("span", { class: "prov source" }, fmt(row.provenance), row.copy_of ? copyOf(row.copy_of) : null, changedByHand.length
    ? h("span", { class: "by-hand", title: "Changed by hand: applying the drawing again keeps it" }, changedByHand.map(([k, now, read]) => h("span", {}, `${k.replace(/_mm$/, "").replaceAll("_", " ")} by hand: ${now ?? "none"} (${read === null ? "not read" : `read ${read}`})`)))
    : null);
}

export const noteCol = { label: "Review note", key: "review_note", type: "long", dropEmpty: true, width: 140, short: "Note", help: "What is still to be checked here: the lines measured from it stay NEEDS REVIEW until you clear this note" };
