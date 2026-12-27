// A finished floor repeated on other levels (a typical floor): what goes where is shown first.

import { allowed, api, projectUrl } from "./api.js";
import { field, h, panel, setChildren } from "./dom.js";
import { render } from "./layout.js";
import { counted, onLevel, tally } from "./levels.js";
import { ask, toast, toastError } from "./messages.js";
import { saveFirst, takeModel } from "./saving.js";
import { state } from "./state.js";

const PARTS = [
  ["floor", "Rooms, openings, walls and outside faces"],
  ["frame", "Columns, beams, slabs, stairs and their bars"],
  ["lines", "Lines typed for BOQ items on the floor"],
];

const LETTERS = ["GF", "FF", "SF", "TF"];
const ORDINALS = ["Ground", "First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Tenth", "Eleventh", "Twelfth", "Thirteenth", "Fourteenth", "Fifteenth", "Sixteenth", "Seventeenth", "Eighteenth", "Nineteenth", "Twentieth"];

// The floor after another one, as an id and a name to start from: GF, FF, SF; 1F, 2F, 3F; L1, L2.
function floorAfter(id, taken) {
  const used = new Set([...taken].map((x) => String(x ?? "").toLowerCase()));
  const digits = [...used].some((x) => /^\d+f$/.test(x));
  const numbered = String(id ?? "").match(/^(.*?)(\d+)(\D*)$/);
  let n = LETTERS.indexOf(String(id).toUpperCase());
  const floors = n >= 0 || /^\d+f$/i.test(id);
  if (n < 0) n = numbered ? Number(numbered[2]) : 0;
  for (;;) {
    n += 1;
    let next = `${numbered ? numbered[1] : "L"}${n}${numbered ? numbered[3] : ""}`;
    if (floors) next = digits || n >= LETTERS.length ? `${n}F` : LETTERS[n];
    if (!used.has(next.toLowerCase())) return { id: next, name: floors && ORDINALS[n] ? `${ORDINALS[n]} Floor` : next };
  }
}

/** The panel; ``refresh`` when the levels, or what is on them, changed. Null for who may not edit. */
export function repeatFloorPanel() {
  if (!allowed("project.edit")) return Object.assign(h("div"), { refresh: () => {} });
  const m = state.model;
  const from = h("select", { "data-repeat": "from", onchange: () => refresh() });
  const [here, added, shown] = [h("div", { class: "row" }), h("div"), h("div", { class: "repeat-look" })];
  const others = h("div", { class: "row", role: "group", "aria-label": "On these levels" }, "On these levels:", here);
  const [on, parts] = [new Set(), new Set(PARTS.map(([key]) => key))];
  let fresh = [];

  const entriesOn = (id) => tally(onLevel(id));
  const tick = (set, key, label) => h("label", {}, h("input", {
    type: "checkbox",
    "data-id": key,
    checked: set.has(key),
    onchange: (e) => { (e.target.checked ? set.add(key) : set.delete(key)); forget(); },
  }), ` ${label}`);
  // What was shown is of other choices: it has to be looked at again.
  const forget = () => setChildren(shown);

  function drawAdded() {
    const typed = (floor, key, label, width) => h("input", {
      value: floor[key], "data-new": key, "aria-label": label, style: `width: ${width}px`,
      oninput: (e) => { floor[key] = e.target.value; forget(); },
    });
    setChildren(
      added,
      fresh.map((floor) => h("div", { class: "row new-floor" },
        "New level", typed(floor, "id", "Id of the new level", 90), typed(floor, "name", "Name of the new level", 180),
        h("button", { type: "button", class: "small", title: "Not this one", onclick: () => { fresh = fresh.filter((x) => x !== floor); drawAdded(); forget(); } }, "×"))),
    );
  }

  function addFloor() {
    const last = fresh.at(-1)?.id || from.value;
    fresh.push(floorAfter(last, [...m.levels.map((l) => l.id), ...fresh.map((x) => x.id)]));
    drawAdded();
    forget();
  }

  function refresh() {
    const full = m.levels.filter((l) => l.id && entriesOn(l.id));
    const was = from.value;
    setChildren(from, full.map((l) => h("option", { value: l.id }, `${l.id} (${counted(entriesOn(l.id), ["entry", "entries"])})`)));
    // The first floor with rooms or walls to start from, not a foundation.
    const floor = full.find((l) => onLevel(l.id).rooms?.length || onLevel(l.id).walls?.length) || full.at(-1);
    if (full.some((l) => l.id === was)) from.value = was;
    else if (floor) from.value = floor.id;
    const there = m.levels.filter((l) => l.id && l.id !== from.value);
    for (const id of [...on]) if (!there.some((l) => l.id === id)) on.delete(id);
    others.hidden = !there.length;
    setChildren(here, there.map((l) => tick(on, l.id, `${l.id} (${entriesOn(l.id) ? counted(entriesOn(l.id), ["entry", "entries"]) : "empty"})`)));
    root.hidden = !full.length;
    forget();
  }

  const body = () => ({
    level: from.value,
    targets: [...m.levels.filter((l) => on.has(l.id)).map((l) => ({ id: l.id })), ...fresh.map((x) => ({ id: x.id.trim(), name: x.name.trim() || null }))],
    parts: PARTS.map(([key]) => key).filter((key) => parts.has(key)),
  });

  async function look(e) {
    const [pid, wanted, button] = [state.pid, body(), e.currentTarget];
    if (!wanted.targets.length) return toast("Tick a level, or add a new one, to repeat the floor on.");
    if (!wanted.parts.length) return toast("Tick what of the floor is copied.");
    button.disabled = true;
    try {
      await saveFirst();
      const found = await api("POST", projectUrl("/levels/repeat"), wanted);
      if (state.pid === pid) drawLook(wanted, found);
    } catch (err) {
      forget();
      toastError(err.message);
    } finally {
      button.disabled = false;
    }
  }

  function drawLook(wanted, found) {
    const names = found.targets.map((t) => t.id).join(", ");
    const chosen = new Set(found.items.filter((i) => i.add).map((i) => i.code));
    const go = h("button", { type: "button", class: "primary", onclick: () => repeat(wanted, found, names, chosen, go) }, `Repeat ${found.level} on ${names}`);
    setChildren(
      shown,
      h("h4", {}, `Copied to each: ${found.copied}`),
      h("ul", { class: "issues" },
        found.targets.map((t) => h("li", {}, h("strong", {}, t.id), t.new ? ` ${t.name}: a new level, with the heights of ${found.level}.` : t.entries ? ` is not empty: ${t.there}. They give way to the copies.` : " is empty.")),
        found.notes.map((note) => h("li", {}, note))),
      found.items.length
        ? h("div", {}, h("p", { class: "hint" }, `These BOQ items measure only some levels, ${found.level} among them. Ticked, they measure the copies too:`),
          found.items.map((i) => h("div", {}, h("label", {}, h("input", { type: "checkbox", "data-item": i.code, checked: chosen.has(i.code), onchange: (e) => (e.target.checked ? chosen.add(i.code) : chosen.delete(i.code)) }), ` ${i.code} ${i.description || ""} (${i.levels.join(", ")})${i.why ? `: ${i.why}` : ""}`))))
        : null,
      h("div", { class: "row" }, go),
    );
  }

  async function repeat(wanted, found, names, chosen, button) {
    const pid = state.pid;
    const full = found.targets.filter((t) => t.entries);
    const question = `${full.map((t) => `${t.id} is not empty: ${t.there}.`).join(" ")} Repeating ${found.level} there takes them away, with everything set on them. Undo last change brings them back.`;
    if (full.length && !(await ask(question, { yes: "Replace them", danger: true }))) return;
    button.disabled = true;
    try {
      await saveFirst();
      const items = found.items.length ? { items: [...chosen] } : {};
      const r = await api("POST", projectUrl("/levels/repeat"), { ...wanted, ...items, replace: full.length > 0, apply: true, version: state.version });
      if (!(await takeModel(r, pid))) return;
      state.evidence = null;
      render();
      toast(`${found.level} is repeated on ${names}. Check each floor against its own drawings: nothing copied is verified. Undo last change takes it back.`, "info");
    } catch (err) {
      button.disabled = false;
      toastError(err.message);
    }
  }

  const root = panel(
    "Repeat a floor",
    h("p", { class: "hint" }, "For floors alike: enter and finish one, then copy it. Every floor gets rooms, walls and lines of its own, with their sizes and finishes, so one room of one floor can still be changed alone. The plan it was read from counts as applied to the copies too: when it is revised, the Check tab names each floor to apply it to again."),
    h("div", { class: "row" }, field("Floor to repeat", from)),
    others,
    added,
    h("div", { class: "row" }, h("button", { type: "button", class: "small", onclick: addFloor }, "Add a new level")),
    h("div", { class: "row" }, "Copy:", PARTS.map(([key, label]) => tick(parts, key, label))),
    h("div", { class: "row" }, h("button", { type: "button", onclick: look }, "Show what is copied")),
    shown,
  );
  root.classList.add("repeat-floor");
  root.refresh = refresh;
  refresh();
  if (m.levels.length === 1) addFloor();
  return root;
}
