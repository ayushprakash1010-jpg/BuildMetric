// Extra lines and derived lines: the editors of the BOQ and Rooms tabs.

import { calculatorLabel, LINE_FORMS, ROOM_CALCULATORS } from "./constants.js";
import { field, h, panel, setChildren } from "./dom.js";
import { state } from "./state.js";
import { editTable, levelOptions } from "./tables.js";

// Extra measurement lines: what the drawing cannot give (column offsets, a ledge, an item measured
// by hand). Nos may be negative for a deduction; the engine computes every quantity.
function lineCols(withLevel) {
  const nos = {
    label: "Nos",
    key: "nos",
    num: true,
    required: true,
    width: 60,
    help: "Number (negative for a deduction, e.g. -2)",
    parse: (v) => (v === "" ? null : /^-?\d+(\.\d+)?$/.test(v) ? Number(v) : v),
  };
  const mm = (label, key) => ({ label, key, type: "int", num: true, dropEmpty: true, width: 70 });
  return [
    ...(withLevel ? [{ label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 }] : []),
    { label: "Description", key: "description", type: "long", required: true, width: 240 },
    nos,
    mm("L (mm)", "length_mm"),
    mm("B (mm)", "breadth_mm"),
    mm("H (mm)", "height_mm"),
    {
      label: "Form",
      key: "form",
      type: "select",
      options: Object.entries(LINE_FORMS),
      placeholder: "Nos × L × B × H",
      dropEmpty: true,
      width: 150,
      help: "How the quantity follows from L, B and H. A frustum (the sloped part of a footing) is L × B at the bottom, top L × B at the top, H high; a circle form takes the diameter as L.",
    },
    mm("Top L (mm)", "top_length_mm"),
    mm("Top B (mm)", "top_breadth_mm"),
    ...(withLevel ? [{ label: "Group", key: "group", dropEmpty: true, width: 100, help: "A group of the item's lines (e.g. Footings): the item shows a total for each group" }] : []),
    { label: "Note", key: "note", type: "long", dropEmpty: true, width: 130 },
  ];
}

// Lines whose L is the total of another item, or of one group of its lines (filling as the
// excavation less the concrete in it). The engine computes the quantity.
function derivedEditor(item, onChange) {
  item.derived = item.derived || [];
  const others = () => (state.model.boq_items || []).filter((i) => i !== item && i.code !== null).map((i) => [String(i.code), `${i.code} – ${(i.description ?? "").slice(0, 40)}`]);
  return editTable(item.derived, [
    { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
    { label: "Description", key: "description", type: "long", required: true, width: 220 },
    { label: "From item", key: "from_item", type: "select", options: others, required: true, width: 160 },
    { label: "From group", key: "from_group", dropEmpty: true, width: 100, help: "One group of that item's lines; empty for its whole total" },
    { label: "Factor", key: "factor", num: true, width: 60, help: "The line's Nos: -1 to deduct, 0.25 for a share", parse: (v) => (v === "" ? null : /^-?\d+(\.\d+)?$/.test(v) ? Number(v) : v) },
    { label: "Thickness (mm)", key: "thickness_mm", type: "int", num: true, dropEmpty: true, width: 70, help: "The line's B, only where it changes the unit: an item in Sqm into this item's Cum (a sub-base under the flooring), or one in Rmt into Sqm" },
    { label: "Group", key: "group", dropEmpty: true, width: 90 },
    { label: "Note", key: "note", type: "long", dropEmpty: true, width: 140 },
  ], {
    newRow: () => ({ level: state.model.levels?.[0]?.id ?? null, description: null, from_item: null, factor: 1 }),
    addLabel: "Add derived line",
    onChange,
    empty: "No derived lines for this item.",
  });
}

function linesEditor(owner, key, withLevel, empty, onChange) {
  owner[key] = owner[key] || [];
  return editTable(owner[key], lineCols(withLevel), {
    newRow: () => ({ ...(withLevel ? { level: state.model.levels?.[0]?.id ?? null } : {}), description: null, nos: 1 }),
    addLabel: "Add line",
    empty,
    onChange,
  });
}

export function syncPickerOptions(pick, list, labelOf) {
  const prev = pick.value;
  setChildren(pick, list.map((row, i) => h("option", { value: i }, labelOf(row, i))));
  if (prev !== "" && Number(prev) < list.length) pick.value = prev;
  else if (list.length) pick.value = "0";
}

/** ``onChange(item)``: a line of the item was added, changed or taken out. */
export function itemLinesPanel(onChange) {
  const box = h("div");
  const pick = h("select");
  let shownOwner;
  const draw = () => {
    const items = state.model.boq_items || [];
    const item = items[Number(pick.value)] || null;
    shownOwner = item;
    setChildren(
      box,
      ...(item
        ? [linesEditor(item, "extra_lines", true, "No extra lines for this item.", () => onChange?.(item)), h("h4", {}, "Derived lines"), derivedEditor(item, () => onChange?.(item))]
        : [h("p", { class: "muted" }, "Add a BOQ item first.")]),
    );
  };
  const refresh = () => {
    const items = state.model.boq_items || [];
    syncPickerOptions(pick, items, (it) => `${it.code ?? "?"} – ${(it.description ?? "").slice(0, 70)}${it.extra_lines?.length ? ` (${it.extra_lines.length})` : ""}`);
    const current = items[Number(pick.value)] || null;
    if (current !== shownOwner || !items.length) draw();
  };
  pick.addEventListener("change", draw);
  refresh();
  const root = panel(
    "Extra measurement lines",
    h("p", { class: "hint" }, "Lines added to an item as written. Quantity = Nos × each dimension given: L × B for Sqm, L × B × H for Cum, L alone for Rmt, none for Nos, unless the line's form says otherwise (2(L+B) × H for the sides of a column, a frustum for a sloped footing, ...). A manual item is measured only by these lines. Use a negative Nos for a deduction. Derived lines take another item's total as L: a derived item is measured only by them."),
    field("BOQ item", pick),
    box,
  );
  root.refresh = refresh;
  root.show = (item) => {
    refresh();
    pick.value = String((state.model.boq_items || []).indexOf(item));
    draw();
    root.scrollIntoView({ block: "start" });
    pick.focus({ preventScroll: true });
  };
  return root;
}

export function roomLinesPanel() {
  const box = h("div");
  const pick = h("select");
  const calc = h("select", {}, ROOM_CALCULATORS.map((c) => h("option", { value: c }, calculatorLabel(c))));
  let shownOwner;
  let shownCalc;
  const draw = () => {
    const rooms = state.model.rooms || [];
    const room = rooms[Number(pick.value)] || null;
    shownOwner = room;
    shownCalc = calc.value;
    if (!room) return setChildren(box, h("p", { class: "muted" }, "Add a room first."));
    room.extra_lines = room.extra_lines || {};
    const lines = room.extra_lines;
    const holder = { lines: lines[calc.value] || [] };
    const table = linesEditor(holder, "lines", false, `No extra ${calc.value.replace("_", " ")} lines for this room.`);
    // Keep the room's mapping tidy: an empty list is removed, a new one attached.
    table.addEventListener("change", () => sync(), true);
    table.addEventListener("click", () => setTimeout(sync), true);
    const sync = () => {
      if (holder.lines.length) lines[calc.value] = holder.lines;
      else delete lines[calc.value];
      if (!Object.keys(lines).length) delete room.extra_lines;
    };
    setChildren(box, table);
  };
  const refresh = () => {
    const rooms = state.model.rooms || [];
    syncPickerOptions(pick, rooms, (r) => `${r.id} – ${r.name ?? ""}`);
    const current = rooms[Number(pick.value)] || null;
    if (current !== shownOwner || calc.value !== shownCalc || !rooms.length) draw();
  };
  pick.addEventListener("change", draw);
  calc.addEventListener("change", draw);
  refresh();
  const root = panel(
    "Extra lines for a room",
    h("p", { class: "hint" }, "Added where that calculator measures the room, only if the room has a finish for it. Nos is the total for the whole row of rooms (it is not multiplied by Count). Quantity = Nos × each dimension given; use a negative Nos for a deduction."),
    h("div", { class: "row" }, field("Room", pick), field("Calculator", calc)),
    box,
  );
  root.refresh = refresh;
  return root;
}
