// Walls and external faces.

import { wordList } from "./boq.js";
import { datalist, field, h, natural, panel, setChildren } from "./dom.js";
import { render } from "./layout.js";
import { evidence, evidenceButton, heightsLink, levelsFirst } from "./links.js";
import { changed } from "./saving.js";
import { state } from "./state.js";
import { editTable, finishKeys, freeId, levelOptions, noteCol, provCol } from "./tables.js";

// The grid line a wall read from the drawing lies on ("Grid no. - B/1 to 2"), if any.
function wallGridLine(w) {
  const on = /^Grid no\. - ([^/,]+)\//.exec(w.description || "");
  return on ? on[1].trim() : null;
}

function bulkWalls() {
  const m = state.model;
  const walls = m.walls;
  const opt = (value, text) => h("option", { value }, text);
  const level = h("select");
  const thickness = h("select");
  const grid = h("select");
  const height = h("input", { type: "number", min: 1, step: 1, placeholder: "empty: the level's", style: "width:140px" });
  const material = h("input", { placeholder: "unchanged", style: "width:100px" });
  const count = h("span", { class: "muted" });
  const problem = h("span", { class: "err" });
  const matching = () =>
    walls.filter(
      (w) =>
        (!level.value || w.level === level.value) &&
        (!thickness.value || String(w.thickness_mm) === thickness.value) &&
        (!grid.value || wallGridLine(w) === grid.value),
    );
  const update = () => (count.textContent = ` ${matching().length} of ${walls.length} wall(s) match.`);
  for (const c of [level, thickness, grid]) c.addEventListener("change", update);
  const apply = () => {
    const chosen = matching();
    const ht = height.value.trim();
    if (ht && !(Number.isInteger(Number(ht)) && Number(ht) > 0)) {
      problem.textContent = " The height is a whole number of mm.";
      return;
    }
    if (!chosen.length) return;
    for (const w of chosen) {
      if (ht) w.height_mm = Number(ht);
      else delete w.height_mm;
      if (material.value.trim()) w.material = material.value.trim();
    }
    changed();
    render();
  };
  const applyBtn = h("button", { onclick: apply }, "Apply");
  const refresh = () => {
    const sizes = [...new Set(walls.map((w) => w.thickness_mm).filter(Boolean))].sort((a, b) => a - b);
    const lines = [...new Set(walls.map(wallGridLine).filter(Boolean))].sort(natural);
    const fill = (sel, opts) => {
      const prev = sel.value;
      setChildren(sel, ...opts);
      if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
    };
    fill(level, [opt("", "every level"), ...(m.levels || []).map((l) => opt(l.id, `${l.id}${l.name ? " " + l.name : ""}`))]);
    fill(thickness, [opt("", "any thickness"), ...sizes.map((t) => opt(String(t), `${t} mm`))]);
    fill(grid, [opt("", "any grid line"), ...lines.map((g) => opt(g, `on grid line ${g}`))]);
    applyBtn.disabled = !walls.length;
    update();
  };
  refresh();
  const root = panel(
    "Set the height or material of many walls",
    h("p", { class: "hint" }, "Choose walls by level, thickness and grid line, then set their brick height (e.g. floor to beam bottom under a deeper beam, or 2100 for toilet partitions). An empty height clears it, so the level's brick height applies. Walls without a grid line in their description are matched by level and thickness only."),
    h("div", { class: "row" }, field("Level", level), field("Thickness", thickness), field("Grid line", grid), field("Height (mm)", height), field("Material", material), applyBtn, count, problem),
  );
  root.refresh = refresh;
  return root;
}

export async function viewWalls() {
  const m = state.model;
  m.walls = m.walls || [];
  await evidence();
  const bulk = bulkWalls();
  let facesRef = null;
  const faceShapes = faceShapesPanel(() => facesRef?.redraw?.());
  facesRef = facesPanel(() => faceShapes.refresh());
  return [bulk, panel(
    "Walls (brickwork)",
    h("p", { class: "hint" }, "Walls are measured by brickwork items selected by material and thickness. Walls read from the drawing are split at junctions; each junction square is counted once (at a corner in the horizontal wall, at a T junction in the wall running through), also where the walls were drawn as overlapping rectangles. Material is brick unless you say otherwise. A wall is as high as the level's brick height (", heightsLink(), ") unless Height says otherwise."),
    levelsFirst(),
    editTable(m.walls, [
      evidenceButton((w) => w.id),
      { label: "Id", key: "id", required: true, width: 90 },
      { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
      { label: "Description", key: "description", type: "long", required: true, width: 240 },
      { label: "Length (mm)", key: "length_mm", type: "int", required: true, num: true, width: 80 },
      { label: "Thickness (mm)", key: "thickness_mm", type: "int", required: true, num: true, width: 80 },
      { label: "Height (mm)", key: "height_mm", type: "int", num: true, width: 80, help: "Overrides the level's brick height" },
      { label: "Material", key: "material", placeholder: "brick", dropEmpty: true, width: 80 },
      { label: "Count", key: "count", type: "int", num: true, width: 50, placeholder: "1", dropEmpty: true },
      noteCol,
      provCol,
    ], {
      newRow: () => ({ id: freeId("W", m.walls), level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, thickness_mm: 230, material: "brick", count: 1 }),
      addLabel: "Add wall",
      // A wall's thickness is never taken for granted: rows without one wait for it.
      paste: { what: "walls", newRow: () => ({ id: freeId("W", m.walls), level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, thickness_mm: null, material: "brick", count: 1 }) },
      focus: (w) => w.id,
      onChange: () => bulk.refresh(),
    }),
  ), facesRef, faceShapes];
}

function faceShapeSummary(f) {
  const parts = [];
  if (f.steps?.length) parts.push(`${f.steps.length} step(s)`);
  if (f.gables?.length) parts.push(`${f.gables.length} gable(s)`);
  if (f.gable_only) parts.push("gable only");
  return parts.length ? parts.join(", ") : "rect";
}

function facesPanel(onFacesChange) {
  const m = state.model;
  m.external_faces = m.external_faces || [];
  const faces = m.external_faces;
  const finish = h("input", { list: "fin-external_plaster", placeholder: "finish key", style: "width:140px" });
  const paintFinish = h("input", { list: "fin-external_paint", placeholder: "paint key", style: "width:140px" });
  const setAll = () => {
    for (const f of faces) {
      if (finish.value.trim()) f.finish = finish.value.trim();
      else delete f.finish;
    }
    changed();
    render();
  };
  const setAllPaint = () => {
    for (const f of faces) {
      if (paintFinish.value.trim()) f.paint_finish = paintFinish.value.trim();
      else delete f.paint_finish;
    }
    changed();
    render();
  };
  const tableEl = editTable(faces, [
    evidenceButton((f) => f.id),
    { label: "Id", key: "id", required: true, width: 70 },
    { label: "Level", key: "level", type: "select", options: levelOptions, required: true, width: 64 },
    { label: "Description", key: "description", type: "long", required: true, width: 150 },
    { label: "Length (mm)", key: "length_mm", type: "int", required: true, num: true, width: 85 },
    { label: "Height (mm)", key: "height_mm", type: "int", num: true, dropEmpty: true, width: 80, help: "Uniform height (leave empty when using steps or gable_only; else overrides the level's external height)" },
    { label: "Count", key: "count", type: "int", num: true, dropEmpty: true, placeholder: "1", width: 50, help: "Identical outlines (e.g. 3 ducts alike)" },
    { label: "Finish", key: "finish", list: "fin-external_plaster", dropEmpty: true, width: 95, help: "Finish key of an external plaster BOQ item" },
    { label: "Paint finish", key: "paint_finish", list: "fin-external_paint", dropEmpty: true, width: 95, help: "Finish key of an external paint BOQ item" },
    {
      label: "Openings in it",
      key: "openings",
      type: "long",
      width: 170,
      help: "Opening entries (ids) in these faces, each with its whole count",
      parse: (v) => wordList(v) || [],
    },
    { label: "Shape", type: "readonly", get: faceShapeSummary, help: "Edit steps & gable peaks in the panel below" },
    noteCol,
    provCol,
  ], {
    newRow: () => ({ id: freeId("X", faces), level: m.levels?.[0]?.id ?? null, description: null, length_mm: null, openings: [] }),
    addLabel: "Add external face",
    focus: (f) => f.id,
    onChange: () => onFacesChange?.(),
    empty: "No external faces. Apply a drawing with walls, or add them by hand.",
    extra: h("span", { class: "row" }, field("Finish of every face (empty clears it)", finish), h("button", { onclick: setAll, disabled: !faces.length }, "Apply"), field("Paint finish (every face)", paintFinish), h("button", { onclick: setAllPaint, disabled: !faces.length }, "Set paint")),
  });
  const root = panel(
    "External faces",
    h("p", { class: "hint" }, "The outside faces of the walls along each outline: round the building, and round each courtyard, duct or light well (mark a duct open to the sky on the drawing). Read from the drawing as the purple outline; check them there with ◎. An external_plaster item measures faces by Finish and an external_paint item measures faces by Paint finish: rectangular height (the face's, else the level's external height) or horizontal steps, plus any gable peaks below, less the openings listed."),
    datalist("fin-external_plaster", finishKeys("external_plaster")),
    datalist("fin-external_paint", finishKeys("external_paint")),
    tableEl,
  );
  root.redraw = () => tableEl.redraw();
  return root;
}

function faceShapesPanel(onShapeChange) {
  const m = state.model;
  const root = h("section", { class: "panel" });
  let renderedFaceId = null;
  let renderedHasFaces = null;
  const fill = () => {
    const faces = m.external_faces || [];
    renderedHasFaces = Boolean(faces.length);
    if (!faces.length) {
      renderedFaceId = null;
      setChildren(root, h("h2", {}, "External face steps & gables"), h("p", { class: "muted" }, "Add an external face above to define horizontal height steps or triangular gable peaks."));
      return;
    }
    let active = faces.find((f) => f.id === state.selectedFaceId);
    if (!active) {
      active = faces.find((f) => (f.steps?.length || f.gables?.length || f.gable_only)) || faces[0];
      state.selectedFaceId = active.id;
    }
    renderedFaceId = active.id;
    active.steps = active.steps || [];
    active.gables = active.gables || [];
    const pick = h(
      "select",
      {
        class: "face-shape-select",
        "aria-label": "Select external face for steps and gables",
        onchange: (e) => {
          state.selectedFaceId = e.target.value;
          fill();
        },
      },
      faces.map((f) => h("option", { value: f.id, selected: f.id === active.id }, `${f.id} (${f.level}: ${f.description || "?"})`)),
    );
    pick.value = active.id;
    const gableOnly = h("input", {
      type: "checkbox",
      class: "gable-only-check",
      checked: Boolean(active.gable_only),
      onchange: (e) => {
        if (e.target.checked) {
          active.gable_only = true;
          delete active.height_mm;
          active.steps.length = 0;
          if (!active.gables.length) {
            active.gables.push({ description: "Gable", base_mm: active.length_mm || null, height_mm: null, count: 1 });
          }
        } else {
          delete active.gable_only;
        }
        changed();
        render();
      },
    });
    setChildren(
      root,
      h("h2", {}, "External face steps & gables"),
      h("p", { class: "hint" }, "Divide a stepped wall/parapet into horizontal bays with different heights (steps replace the face's uniform height; their lengths should sum to the face length), or add triangular gable peaks (0.5 × base × rise) above eaves."),
      h("div", { class: "row", style: "margin-bottom:8px" }, field("External face", pick), h("label", { class: "row", style: "gap:6px;margin-top:16px" }, gableOnly, "Gable only (no rectangular wall below)")),
      h("h3", {}, `Steps on ${active.id}`),
      editTable(active.steps, [
        { label: "Description", key: "description", required: true, width: 160 },
        { label: "Length (mm)", key: "length_mm", type: "int", required: true, num: true, width: 90 },
        { label: "Height (mm)", key: "height_mm", type: "int", required: true, num: true, width: 90 },
        { label: "Count", key: "count", type: "int", num: true, width: 55, placeholder: "1" },
        { label: "Openings in step", key: "openings", width: 180, parse: (v) => wordList(v) || [], help: "Openings wholly inside this step (optional)" },
      ], {
        newRow: () => {
          delete active.height_mm;
          delete active.gable_only;
          return { description: `Step ${active.steps.length + 1}`, length_mm: null, height_mm: null, count: 1, openings: [] };
        },
        addLabel: "Add step",
        onChange: () => onShapeChange?.(),
        empty: "No horizontal steps (uses the face's uniform height).",
      }),
      h("h3", {}, `Gables on ${active.id}`),
      editTable(active.gables, [
        { label: "Description", key: "description", required: true, width: 160 },
        { label: "Base (mm)", key: "base_mm", type: "int", required: true, num: true, width: 90 },
        { label: "Rise (mm)", key: "height_mm", type: "int", required: true, num: true, width: 90 },
        { label: "Count", key: "count", type: "int", num: true, width: 55, placeholder: "1" },
      ], {
        newRow: () => ({ description: `Gable ${active.gables.length + 1}`, base_mm: active.length_mm || null, height_mm: null, count: 1 }),
        addLabel: "Add gable",
        onChange: () => onShapeChange?.(),
        empty: "No gable triangles on this face.",
      }),
    );
  };
  fill();
  root.refresh = () => {
    const faces = m.external_faces || [];
    const hasFaces = Boolean(faces.length);
    const active = faces.find((f) => f.id === state.selectedFaceId);
    const pick = root.querySelector(".face-shape-select");
    if (hasFaces !== renderedHasFaces || !hasFaces || !active || active.id !== renderedFaceId || !pick) {
      fill();
      return;
    }
    setChildren(pick, faces.map((f) => h("option", { value: f.id, selected: f.id === active.id }, `${f.id} (${f.level}: ${f.description || "?"})`)));
    pick.value = active.id;
  };
  return root;
}
