// Openings.

import { KINDS } from "./constants.js";
import { datalist, h, panel } from "./dom.js";
import { evidence, evidenceButton, levelsFirst } from "./links.js";
import { state } from "./state.js";
import { editTable, finishKeys, freeId, levelOptions, noteCol, provCol } from "./tables.js";

export async function viewOpenings() {
  const m = state.model;
  m.opening_types = m.opening_types || [];
  m.openings = m.openings || [];
  await evidence();
  // A closed cell shows a room by its name, where one room of the level has it, else by its id.
  const roomsOn = (op) => {
    const rooms = (m.rooms || []).filter((r) => r.level === op.level);
    return rooms.map((r) => [r.id, `${r.id} (${r.name ?? "?"})`, r.name && rooms.filter((x) => x.name === r.name).length === 1 ? r.name : r.id]);
  };
  const wallsOn = (op) => (m.walls || []).filter((w) => w.level === op.level).map((w) => [w.id, `${w.id} – ${w.description ?? ""}`, w.id]);
  const spaceCol = (i) => ({
    label: `Room ${i + 1}`,
    type: "select",
    options: roomsOn,
    width: 204,
    get: (op) => op.spaces?.[i] ?? null,
    set: (op, v) => {
      const spaces = [op.spaces?.[0] ?? null, op.spaces?.[1] ?? null];
      spaces[i] = v;
      op.spaces = spaces.filter(Boolean);
    },
  });
  const typeInfo = (op) => {
    const t = m.opening_types.find((x) => x.tag === op.type);
    return t ? `${t.kind ?? "?"} ${t.width_mm}×${t.height_mm}` : "not in schedule";
  };
  return [
    panel(
      "Opening types (schedule)",
      h("p", { class: "hint" }, "Sizes in mm. Sill is the height of the opening's bottom above floor level (0 for doors)."),
      editTable(m.opening_types, [
        evidenceButton((t) => t.tag),
        { label: "Tag", key: "tag", required: true, width: 60 },
        { label: "Kind", key: "kind", type: "select", options: KINDS, required: true, width: 100 },
        { label: "Width", key: "width_mm", type: "int", required: true, num: true, width: 70 },
        { label: "Height", key: "height_mm", type: "int", required: true, num: true, width: 70 },
        { label: "Sill", key: "sill_mm", type: "int", required: true, num: true, width: 70 },
        { label: "Leaves", key: "leaves", type: "int", num: true, dropEmpty: true, width: 50, placeholder: "1", help: "Shutter leaves (2 for a double door); counted by door/window items set to count leaves" },
        noteCol,
        provCol,
      ], { newRow: () => ({ tag: null, kind: null, width_mm: null, height_mm: null, sill_mm: null }), addLabel: "Add type", paste: { what: "opening types" }, focus: (x) => x.tag }),
    ),
    panel(
      "Openings",
      h("p", { class: "hint" }, "Count openings of one type that connect the same rooms. Room 1 and Room 2 are the rooms on either side (one room for an external wall). Wall thickness (More) is needed for door sills and jambs when no host wall is given. Split a row to assign different rooms."),
      levelsFirst(),
      datalist("fin-floor-op", finishKeys("flooring")),
      editTable(m.openings, [
        evidenceButton((o) => o.id),
        { label: "Id", key: "id", required: true, width: 100 },
        { label: "Type", key: "type", type: "select", options: () => m.opening_types.map((t) => t.tag), required: true, redraw: true, width: 72 },
        { label: "Size", type: "readonly", get: typeInfo },
        { label: "Level", key: "level", type: "select", options: levelOptions, required: true, redraw: true, width: 64 },
        { label: "Count", key: "count", type: "int", required: true, num: true, width: 50 },
        spaceCol(0),
        spaceCol(1),
        { label: "Host wall", key: "wall", type: "select", options: wallsOn, width: 104, help: "The wall it is in: its thickness is the sill's and the jambs'" },
        { label: "Sill finish", key: "sill_finish", list: "fin-floor-op", width: 90, help: "Floor finish that gets the door-sill strip when the two rooms differ" },
        { label: "Wall thk (mm)", short: "Wall", key: "wall_thickness_mm", type: "int", detail: true, placeholder: "the host wall's", width: 130, help: "Of the wall it is in, when no host wall is given" },
        { ...noteCol, detail: true, width: 380 },
        provCol,
      ], {
        newRow: () => ({ id: freeId("O", m.openings), type: null, level: m.levels?.[0]?.id ?? null, count: 1, spaces: [] }),
        addLabel: "Add opening",
        focus: (o) => o.id,
        extra: h("span", { class: "muted" }, "Tip: to split a group, add a row with the same type and reduce the first row's count."),
      }),
    ),
  ];
}
