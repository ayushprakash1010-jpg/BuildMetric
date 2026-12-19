// Messages and questions in the page.
// The browser's own alert(), confirm() and prompt() block the page; none is used. A message is a
// toast that goes by itself (an error stays longer and is also written to the console); a question
// is asked beside the button that asked it, and answered there.

import { h } from "./dom.js";

/** Saves at once and keeps a version in the history (imports, accepted suggestions...). */

/** A message that goes by itself. kind: "info", "warn" (the default) or "error". */
export function toast(message, kind = "warn") {
  const box = document.getElementById("toasts");
  const text = String(message ?? "");
  if (kind === "error") console.error(`BuildMetric: ${text}`);
  if (!box) return null;
  const item = h(
    "div",
    { class: `toast toast-${kind}`, role: kind === "error" ? "alert" : "status" },
    h("span", { class: "toast-text" }, text),
    h("button", { type: "button", class: "small toast-close", "aria-label": "Dismiss", onclick: () => item.remove() }, "×"),
  );
  box.append(item);
  while (box.children.length > 4) box.firstElementChild.remove();
  setTimeout(() => item.remove(), kind === "error" ? 20000 : 8000);
  return item;
}

export function toastError(message) {
  return toast(message, "error");
}

let asking = null; // the question open now: a new one answers it "no"

/** Asks beside the button that was pressed (or at the foot of the page) and resolves true or
 *  false; with ``input``, the text typed, or null. A new question, or Escape, answers "no". */
export function ask(message, { yes = "Yes", no = "Cancel", danger = false, input = null } = {}) {
  if (asking) asking(null);
  const active = document.activeElement;
  const anchor = active instanceof HTMLElement && active !== document.body && active.closest("#main, #copilot") ? active : null;
  return new Promise((resolve) => {
    const field = input
      ? h("input", { type: "text", class: "ask-input", value: input.value ?? "", placeholder: input.placeholder ?? "", "aria-label": input.label ?? "Answer" })
      : null;
    const done = (answer) => {
      if (asking === done) asking = null;
      box.remove();
      if (anchor?.isConnected) anchor.focus();
      resolve(field ? (answer === null || answer === false ? null : answer) : Boolean(answer));
    };
    const yesBtn = h("button", { type: "button", class: `small ask-yes ${danger ? "danger" : "primary"}`, onclick: () => done(field ? field.value : true) }, yes);
    const noBtn = h("button", { type: "button", class: "small ask-no", onclick: () => done(null) }, no);
    const box = h(
      "div",
      { class: "ask", role: "alertdialog", "aria-label": String(message).split("\n")[0] },
      h("p", { class: "ask-text" }, String(message)),
      field,
      h("div", { class: "row" }, yesBtn, noBtn),
    );
    box.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        done(null);
      } else if (e.key === "Enter" && e.target === field) {
        e.preventDefault();
        done(field.value);
      }
    });
    asking = done;
    const cell = anchor?.closest("td, th");
    if (cell) cell.append(box);
    else if (anchor) (anchor.closest(".row") || anchor).after(box);
    else document.getElementById("asks").append(box);
    (field || (danger ? noBtn : yesBtn)).focus();
  });
}
