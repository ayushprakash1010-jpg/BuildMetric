// The fields of the estimate's tabs: figures kept as text, notices and lists of rows.

import { UNITS } from "./constants.js";
import { field, fmt, h, panel, setChildren } from "./dom.js";
import { estimateBlocked } from "./estimates.js";
import { render } from "./layout.js";
import { ask, toast } from "./messages.js";
import { estimateChanged, estimateNow, saveEstimate, takeEstimate } from "./saving.js";
import { state } from "./state.js";
import { grow } from "./tables.js";

export const DECIMAL_TEXT = /^[+-]?(\d+(\.\d*)?|\.\d+)$/;
export const missing = (v) => v === undefined || v === null || v === "";

// The server's problems with the estimate as edited; nothing is stored until they are fixed.
export function estimateErrorBox() {
  const box = h("div");
  const show = () =>
    setChildren(
      box,
      state.estimateErrors.length
        ? h("div", { class: "panel-errors" }, h("p", { class: "err" }, "Not saved: the estimate has these problems. Fix them and it is saved."), h("ul", { class: "issues err" }, state.estimateErrors.map((p) => h("li", {}, p))))
        : null,
    );
  show();
  return [box, show];
}

// A message left for the next view of the estimate (what an import or a copy did), shown once.
export function estimateNotice() {
  const text = state.estimateNotice;
  state.estimateNotice = null;
  return text ? h("p", { class: "notice" }, text) : null;
}

// A figure as typed: commas and spaces dropped, nothing else changed. Empty: the key is removed
// (missing, never 0).
export const figureText = (value) => value.trim().replace(/[,\s]/g, "");

export function figureInput(obj, key, { required = false, title = null } = {}) {
  const input = h("input", { value: fmt(obj[key]), inputmode: "decimal", title, "data-col": key });
  const mark = () => input.classList.toggle("bad", missing(obj[key]) ? required : !DECIMAL_TEXT.test(String(obj[key])));
  input.addEventListener("change", () => {
    const v = figureText(input.value);
    if (v) obj[key] = v;
    else delete obj[key];
    input.value = fmt(obj[key]);
    mark();
    estimateChanged();
  });
  mark();
  return input;
}

/** A text; ``long``: one that may need several lines (a description), shown whole. */
export function textInput(obj, key, { required = false, keepEmpty = false, width = null, title = null, long = false } = {}) {
  const input = h(long ? "textarea" : "input", { ...(long ? { rows: 1 } : { value: fmt(obj[key]) }), style: width ? `min-width:${width}px` : null, title, "data-col": key });
  if (long) {
    input.value = fmt(obj[key]);
    grow(input);
  }
  const mark = () => input.classList.toggle("bad", required && missing(obj[key] && String(obj[key]).trim()));
  input.addEventListener("change", () => {
    const v = input.value.replace(/\s*[\r\n]+\s*/g, " ").trim();
    if (v || keepEmpty) obj[key] = v;
    else delete obj[key];
    mark();
    estimateChanged();
  });
  mark();
  return input;
}

export function unitSelect(obj) {
  const select = h("select", { style: "min-width:100px" }, h("option", { value: "" }, "—"), UNITS.map((u) => h("option", { value: u, selected: obj.unit === u }, u)));
  const mark = () => select.classList.toggle("bad", !obj.unit);
  select.addEventListener("change", () => {
    if (select.value) obj.unit = select.value;
    else delete obj.unit;
    mark();
    estimateChanged();
  });
  mark();
  return select;
}

// Move up, move down and remove, for a row of an ordered list of the estimate.
export function listButtons(list, i, redraw, what) {
  const move = (to) => () => {
    list.splice(to, 0, ...list.splice(i, 1));
    redraw();
    estimateChanged();
  };
  return h(
    "td",
    { class: "nowrap" },
    h("button", { class: "small", title: "Move up", disabled: i === 0, onclick: move(i - 1) }, "↑"),
    " ",
    h("button", { class: "small", title: "Move down", disabled: i === list.length - 1, onclick: move(i + 1) }, "↓"),
    " ",
    h("button", {
      class: "small danger",
      title: `Remove ${what}`,
      onclick: async () => {
        if (!(await ask(`Remove ${what}?`, { yes: "Remove", danger: true }))) return;
        list.splice(i, 1);
        redraw();
        estimateChanged();
      },
    }, "Remove"),
  );
}

// A form that adds one entry to a list: plain inputs (nothing saved until "Add"), the required
// ones checked for presence only.
export function addForm(fields, button, onAdd) {
  const values = {};
  const inputs = fields.map(([key, label, kind, opts = {}]) => {
    let input;
    if (kind === "unit") input = h("select", {}, h("option", { value: "" }, "—"), UNITS.map((u) => h("option", { value: u }, u)));
    else if (kind === "base") input = h("select", {}, h("option", { value: "total" }, "the items' total"), h("option", { value: "running" }, "the running total"));
    else input = h("input", { inputmode: kind === "figure" ? "decimal" : null, placeholder: opts.placeholder || null, style: opts.width ? `min-width:${opts.width}px` : null });
    values[key] = () => (kind === "figure" ? figureText(input.value) : input.value.trim());
    return [key, label, kind, opts, input];
  });
  const add = () => {
    const entry = {};
    for (const [key, label, , opts, input] of inputs) {
      const v = values[key]();
      if (!v && opts.required) {
        input.classList.add("bad");
        input.focus();
        return toast(`Give the ${label.toLowerCase()}.`);
      }
      if (v) entry[key] = v;
    }
    const refused = onAdd(entry);
    if (refused) return toast(refused);
    for (const [, , kind, , input] of inputs) {
      input.classList.remove("bad");
      if (kind !== "base") input.value = "";
    }
    estimateChanged();
  };
  return h("div", { class: "row add-form" }, inputs.map(([, label, , , input]) => field(label, input)), h("button", { onclick: add }, button));
}

// Before the server changes the stored estimate (an import, a copy): the draft saved first, so no
// edit is lost, and refused while the estimate has problems.
export async function savedEstimate() {
  const saved = await saveEstimate();
  if (!saved) toast(state.conflict ? "Your last changes are not saved: choose above which version to keep first." : "Fix the estimate's problems first: they are listed on this page.");
  return saved;
}

/** The statement a tab shows of the whole estimate (``part`` of its takeoff), which the server makes
 *  from the estimate as saved. Once the estimate is changed it is taken away, and that is said: it
 *  would stand beside figures it was not made from. */
export function statement({ title, part, draw, first, none }) {
  const out = h("div");
  let shown = false;
  const say = (text) => {
    shown = false;
    out.replaceChildren(panel(title, h("p", { class: "muted" }, text)));
  };
  const show = (otherwise) => {
    const made = state.estimateResult?.[part];
    if (!made) return say(otherwise);
    shown = true;
    out.replaceChildren(draw(made));
  };
  const changed = "The estimate was changed after this statement was made: run it again.";
  const run = async () => {
    if (!(await savedEstimate())) return;
    shown = false;
    out.replaceChildren(h("p", { class: "muted" }, "Running…"));
    try {
      await estimateNow();
      show(state.estimateResult ? none : changed);
    } catch (e) {
      out.replaceChildren(estimateBlocked(e));
    }
  };
  show(first);
  return { out, run, afterSave: () => shown && !state.estimateResult && say(changed) };
}

export function replaceEstimate(view, notice) {
  takeEstimate(view);
  state.estimateNotice = notice;
  render();
}

export function optIntInput(obj, key, title = null) {
  const input = h("input", { value: fmt(obj[key]), inputmode: "numeric", style: "max-width:72px", title });
  const mark = () => {
    const v = obj[key];
    input.classList.toggle("bad", v !== undefined && (!Number.isInteger(Number(v)) || Number(v) < 0 || Number(v) > 6));
  };
  input.addEventListener("change", () => {
    const raw = input.value.trim();
    if (!raw) delete obj[key];
    else if (/^\d+$/.test(raw)) obj[key] = Number.parseInt(raw, 10);
    else obj[key] = raw;
    input.value = fmt(obj[key]);
    mark();
    estimateChanged();
  });
  mark();
  return input;
}
