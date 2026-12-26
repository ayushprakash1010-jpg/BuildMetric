// DOM helpers

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  setAttrs(el, attrs);
  appendAll(el, children);
  return el;
}

export function s(tag, attrs, ...children) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  setAttrs(el, attrs);
  appendAll(el, children);
  return el;
}

function setAttrs(el, attrs) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.setAttribute("class", v);
    else el.setAttribute(k, v === true ? "" : v);
  }
}

export function appendAll(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export function setChildren(el, ...children) {
  el.replaceChildren();
  appendAll(el, children);
}

export function badge(status) {
  return h("span", { class: `badge s-${status}` }, String(status).replace("_", " "));
}

export function panel(title, ...children) {
  return h("section", { class: "panel" }, title ? h("h2", {}, title) : null, ...children);
}

export function field(label, input) {
  return h("label", { class: "field" }, label, input);
}

export function datalist(id, values) {
  return h("datalist", { id }, [...new Set(values.filter(Boolean))].sort().map((v) => h("option", { value: v })));
}

export function fmt(v) {
  return v === null || v === undefined ? "" : String(v);
}

export function table(head, rows, opts = {}) {
  return h(
    "table",
    { class: opts.class || null },
    h("thead", {}, h("tr", {}, head.map((t) => h("th", { class: (opts.num || []).includes(t) ? "num" : null }, t)))),
    h("tbody", {}, rows),
    opts.foot?.length ? h("tfoot", {}, opts.foot) : null,
  );
}

export const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });
export const pct = (x) => `${Math.round(x * 100)}%`;
