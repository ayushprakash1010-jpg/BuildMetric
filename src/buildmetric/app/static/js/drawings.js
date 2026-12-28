// Drawings: the list, and a drawing under review.

import { api, projectUrl } from "./api.js";
import { badge, datalist, field, fmt, h, natural, panel, table } from "./dom.js";
import {
  boundaryPanel, editsPanel, elevationProposalsPanel, geometryPanels, groupBy, kindPanel,
  layerPanel, regionPanel, revisionPanel, scalePanel, structuralGeometryPanels,
  structuralSchedulePanels,
} from "./drawing-panels.js";
import { render, renderProblems, renderSeq } from "./layout.js";
import { appliedLevels, entriesAt, evidence, linesFrom, showLines, showRow } from "./links.js";
import { ask, toast, toastError } from "./messages.js";
import { go, loadProject } from "./router.js";
import { saveFirst, takeModel, takeoffNow } from "./saving.js";
import { state } from "./state.js";
import { viewer } from "./viewer.js";

/** Applies a drawing to a model level. When the level has entries read from a drawing already, the server says what is replaced and what stays, and a person decides. Returns null on cancel/error. */
export async function applyDrawingToModel(drawingId, level, extra = {}) {
  const pid = state.pid;
  const send = async (replace) => {
    await saveFirst();
    const r = await api("POST", projectUrl(`/drawings/${encodeURIComponent(drawingId)}/apply`), {
      level,
      replace,
      ...extra,
    });
    if (!(await takeModel(r, pid))) return null;
    state.evidence = null;
    state.meta = (await api("GET", projectUrl())).meta;
    renderProblems();
    await evidence();
    return r;
  };
  try {
    return await send(false);
  } catch (e) {
    if (e.status === 409 && (await ask(`${e.message}\n\nApply it? The current model is kept in the history.`, { yes: "Apply", danger: true }))) {
      try {
        return await send(true);
      } catch (e2) {
        toastError(e2.message);
        return null;
      }
    }
    if (e.status !== 409) toastError(e.message);
    return null;
  }
}

/** Uploads a drawing and reads these of its pages; the project is then read again. The page it
 *  opens on, and which pages could not be read are said. */
export async function uploadDrawing(file, pages) {
  const form = new FormData();
  form.append("file", file);
  form.append("pages", pages.trim() || "1");
  const r = await api("POST", projectUrl("/drawings"), form, true);
  await loadProject(state.pid);
  if (r.failed?.length) toast(`Some pages were not read:\n${r.failed.join("\n")}`);
  return r.entry;
}

export async function viewDrawings() {
  const seq = renderSeq;
  const drawingId = state.drawingId;
  const drawings = state.meta.drawings;
  await evidence();
  if (seq !== renderSeq) return;
  const file = h("input", { type: "file", accept: "application/pdf,.pdf,.dxf,.dwg,image/png,image/jpeg,image/tiff,.png,.jpg,.jpeg,.tif,.tiff" });
  const pages = h("input", { value: "1", style: "width:90px", title: "A page number, a list such as 1,3-5, or all" });
  const status = h("span", { class: "muted" });
  const upload = async () => {
    if (!file.files.length) return toast("Choose a PDF, DXF, DWG or image first.");
    status.textContent = "Reading the drawing…";
    try {
      go("drawings", (await uploadDrawing(file.files[0], pages.value)).id);
    } catch (e) {
      status.textContent = "";
      toastError(e.message);
    }
  };
  const maxMb = state.info?.max_upload_mb;
  const demoText = state.session?.demo_banner || "";
  const list = panel(
    "Drawings",
    demoText ? h("p", { class: "demo-note" }, demoText) : null,
    h("p", { class: "hint" }, `Upload a vector PDF exported from CAD, a DXF, a DWG (when ODA File Converter or LibreDWG is installed), or a scanned PDF / PNG / JPEG / TIFF image for assisted measuring.${maxMb ? ` Max upload size: ${maxMb} MB.` : ""}`),
    h("div", { class: "row" }, field("PDF, DXF, DWG or image", file), field("Pages (1, 1-3, all)", pages), h("button", { class: "primary", onclick: upload }, "Upload and read"), status),
    drawings.length
      ? h("div", { class: "table-wrap", style: "margin-top:12px;max-height:30vh" }, table(
          ["File", "Page", "Title", "Schedule", "Tags", "Labels", "Rooms", "Walls", "Findings", "Applied to", ""],
          drawings.map((d) => h(
            "tr",
            { class: d.id === drawingId ? "sub" : null },
            h("td", {}, h("a", { onclick: () => go("drawings", d.id) }, d.filename), d.revision > 1 ? h("span", { class: "prov", title: `Revision ${d.revision}` }, ` rev ${d.revision}`) : null, d.format === "dxf" ? h("span", { class: "prov" }, " DXF") : d.format === "dwg" ? h("span", { class: "prov", title: d.converter || "DWG converted locally" }, " DWG") : (d.format === "raster" || d.raster) ? h("span", { class: "prov", title: "Scanned PDF or image (assisted mode)" }, " scan") : null, d.kind === "structural" ? h("span", { class: "prov" }, " structural") : d.kind === "elevation" ? h("span", { class: "prov" }, " elevation") : null, d.region ? h("span", { class: "prov", title: "One plan cropped out of the sheet" }, " region") : null),
            h("td", { class: "nowrap" }, d.page === undefined ? "" : `${d.page + 1} of ${d.pages}`),
            h("td", {}, fmt(d.title)),
            h("td", { class: "num" }, fmt(d.schedule_rows)),
            h("td", { class: "num" }, fmt(d.tags)),
            h("td", { class: "num" }, fmt(d.rooms)),
            h("td", { class: "num" }, d.kind === "structural" ? `${d.footings ?? 0}F/${d.columns ?? 0}C` : d.kind === "elevation" ? `${d.elevation_bays ?? 0} bay` : d.spaces ?? h("span", { class: "muted" }, "—")),
            h("td", { class: "num" }, d.kind === "structural" ? `${d.beams ?? 0}B/${d.slabs ?? 0}S` : d.kind === "elevation" ? `${d.elevation_gables ?? 0} gable` : d.walls ?? h("span", { class: "muted" }, "—")),
            h("td", { class: "num" }, fmt(d.issues)),
            h("td", {}, fmt(appliedLevels(d).join(", "))),
            h("td", {}, h("button", { class: "small danger", onclick: async () => {
              // The entries read from it (evidence lists those in the model only). The server
              // deletes such a drawing with confirm only: asked here, or refused.
              const given = Object.values(state.evidence || {}).filter((at) => at.drawing === d.id).length;
              const levels = appliedLevels(d).join(", ");
              const question = given
                ? `${given} entries of the model were read from it${levels ? ` (applied to ${levels})` : ""}. They stay and are measured as before, but nothing shows their place any more and they cannot be checked against the drawing: the Check tab lists them, and applying another drawing to the level asks to replace them. For a new issue of this drawing, upload a revision instead.`
                : "Nothing in the model was read from it.";
              if (!(await ask(`Delete ${d.filename} (page ${d.page + 1})? ${question}`, { yes: "Delete", danger: true }))) return;
              try {
                await api("DELETE", projectUrl(`/drawings/${d.id}${given ? "?confirm=true" : ""}`));
              } catch (e) {
                toastError(e.message);
                return;
              }
              await loadProject(state.pid);
              state.evidence = null;
              go("drawings");
            } }, "Delete")),
          )),
          { num: ["Schedule", "Tags", "Labels", "Rooms", "Walls", "Findings"] },
        ))
      : null,
  );
  if (!drawingId) return list;
  const r = await api("GET", projectUrl(`/drawings/${encodeURIComponent(drawingId)}`));
  if (seq !== renderSeq) return;
  return [list, drawingReview(r.entry, r.extraction)];
}

// A shape on the drawing picked for review or editing: what it is, its box, and the page point
// an edit of it applies to.
const centreOf = (b) => [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
export const SPACE_KINDS = { room: "room", not_room: "not a room", open: "open to the sky" };
export function shapeHit(kind, shape, at = null) {
  const point = at || (kind === "space" && shape.point) || centreOf(shape.bbox);
  return { kind, id: shape.id, bbox: shape.bbox, at: point.map((v) => Math.round(v * 100) / 100), shape };
}

function describeHit(x) {
  const sh = x.shape;
  if (x.kind === "space") return `Space ${sh.id} · ${sh.name ?? "no name"} · ${sh.length_mm} × ${sh.breadth_mm} · ${sh.area_m2.toFixed(3)} m²${sh.kind && sh.kind !== "room" ? ` · ${SPACE_KINDS[sh.kind]}` : ""}`;
  if (x.kind === "opening") return `Opening ${sh.id} · ${sh.tag ?? "no tag"} · ${sh.width_mm} wide in a ${sh.thickness_mm} wall`;
  if (x.kind === "wall") return `Wall ${sh.id} · ${sh.description} · ${sh.length_mm} × ${sh.thickness_mm}`;
  if (x.kind === "footing") return `Footing ${sh.id} · ${sh.tag ?? "no mark"} · ${sh.length_mm} × ${sh.breadth_mm}`;
  if (x.kind === "column") return `Column ${sh.id} · ${sh.tag ?? "no mark"} · ${sh.diameter_mm ? `${sh.diameter_mm} dia` : `${sh.width_mm} × ${sh.depth_mm}`}${sh.on_wall_layer ? " · found on wall layer" : ""}`;
  if (x.kind === "beam") return `Beam ${sh.id} · ${sh.tag ?? "no mark"} · L ${sh.length_mm}${sh.width_mm ? ` × ${sh.width_mm}${sh.depth_mm ? ` × ${sh.depth_mm}` : ""}` : sh.centreline ? " (single line)" : ""}`;
  if (x.kind === "slab") return `Slab ${sh.id} · ${sh.tag ?? "no mark"} · ${sh.length_mm} × ${sh.breadth_mm}${sh.thickness_mm ? ` · ${sh.thickness_mm} thk` : ""}${sh.openings?.length ? ` · ${sh.openings.length} opening(s)` : ""}${sh.rectangular === false ? " · non-rectangular" : ""}`;
  if (x.kind === "elev_bay") return `Elevation bay ${sh.id} · ${sh.description} · ${sh.length_mm} × ${sh.height_mm} mm`;
  if (x.kind === "elev_gable") return `Elevation gable ${sh.id} · ${sh.description} · base ${sh.base_mm} × rise ${sh.height_mm} mm`;
  return `External faces ${sh.id} · ${sh.kind === "outside" ? "round the building" : `round ${sh.around}`} · ${sh.length_mm} mm along walls · ${sh.openings.length} opening(s)`;
}

function drawingReview(entry, ex) {
  // Boundary lines (page points): the stored ones, plus any drawn since; read again to use them.
  const lines = (entry.boundaries || []).map((l) => [...l]);
  const g = ex.geometry;
  const st = ex.structure;
  const el = ex.elevation;
  const isStruct = ex.kind === "structural";
  const isElev = ex.kind === "elevation";
  const schedRows = ex.schedules.flatMap((sc) => sc.rows);
  const structScheds = ex.structural_schedules || [];
  const structMarks = [
    ...structScheds.flatMap((sc) => [...sc.footings, ...sc.columns, ...sc.beams, ...sc.slabs].map((r) => r.tag)),
    ...(state.model.footing_types || []).map((t) => t.tag),
    ...(state.model.column_types || []).map((t) => t.tag),
  ];
  const tagGroups = new Map([...groupBy(ex.tags, (t) => t.tag)].sort(([a], [b]) => natural(a, b)));
  const roomGroups = groupBy(ex.rooms, (r) => `${r.name ?? ""}|${r.length_mm}|${r.breadth_mm}`);
  const known = new Set(schedRows.map((r) => r.tag));
  const tb = ex.title_block || {};

  let picked = [];
  const selection = h("div");
  const pending = h("div");
  const ocrPanel = h("div");
  const runOcr = async (box, mode = "text") => {
    ocrPanel.replaceChildren(panel("Crop OCR proposals", h("p", { class: "muted" }, "Reading the selected crop locally with Tesseract…")));
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/ocr`), { box, mode });
      const modeSel = h("select", {}, [["text", "General text"], ["room", "Room label + size"], ["schedule", "Door/window rows"]].map(([v, lbl]) => h("option", { value: v, selected: v === mode }, lbl)));
      modeSel.value = mode;
      const rooms = r.proposals?.rooms || [];
      const schedRows = r.proposals?.schedule_rows || [];
      ocrPanel.replaceChildren(panel(
        "Crop OCR proposals",
        h("p", { class: r.low_confidence ? "warn-text" : "notes" }, `${r.engine}${r.min_confidence !== null ? ` · min conf ${r.min_confidence}%` : ""}${r.low_confidence ? " (verify carefully)" : ""}`),
        r.warnings?.length ? h("ul", { class: "issues" }, r.warnings.map((w) => h("li", {}, w))) : null,
        r.lines?.length
          ? h("div", { class: "table-wrap", style: "max-height:160px" }, table(["Recognized text", "Conf"], r.lines.map((ln) => h("tr", {}, h("td", {}, ln.text), h("td", { class: ln.low_confidence ? "err num" : "num" }, `${ln.confidence}%`)))))
          : h("p", { class: "muted" }, "No text recognized in this crop."),
        rooms.length ? h("div", { style: "margin-top:8px" }, h("strong", {}, "Proposed room labels:"), ...rooms.map((rm) => h("div", { class: "row", style: "margin-top:4px" }, h("span", {}, `${rm.name || "(unnamed)"} · ${rm.length_mm} × ${rm.breadth_mm} mm`), ex.scale.mm_per_pt ? h("button", { class: "small", onclick: () => drawPending("room", box, rm.name || "") }, "Draft room at crop box") : null))) : null,
        schedRows.length ? h("div", { style: "margin-top:8px" }, h("strong", {}, "Proposed schedule rows:"), h("ul", { class: "issues" }, schedRows.map((sr) => h("li", {}, `${sr.tag} (${sr.kind || "?"}) ${sr.width_mm} × ${sr.height_mm} mm`)))) : null,
        h("div", { class: "row", style: "margin-top:8px" }, field("Mode", modeSel), h("button", { class: "small", onclick: () => runOcr(box, modeSel.value) }, "Read crop again"), h("button", { class: "small", onclick: () => ocrPanel.replaceChildren() }, "Dismiss")),
      ));
    } catch (e) {
      ocrPanel.replaceChildren(panel("Crop OCR proposals", h("p", { class: "err" }, e.message), h("button", { class: "small", onclick: () => ocrPanel.replaceChildren() }, "Dismiss")));
    }
  };
  const view = viewer(ex, {
    drawingId: entry.id,
    lines,
    onPick: (hit, add) => {
      if (!add) picked = hit ? [hit] : [];
      else if (hit) picked = picked.some((x) => x.id === hit.id) ? picked.filter((x) => x.id !== hit.id) : [...picked, hit];
      view.select(picked);
      drawSelection();
    },
    onDrawn: (tool, shape) => drawPending(tool, shape),
    onOcr: (box) => runOcr(box),
  });
  const pick = (hit) => {
    picked = [hit];
    view.select(picked);
    view.highlight([hit.bbox]);
    drawSelection();
  };

  // Edits are stored with the drawing and the page read again with them.
  const addEdits = async (edits) => {
    try {
      for (const edit of edits) await api("POST", projectUrl(`/drawings/${entry.id}/edits`), edit);
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  const runTakeoff = async () => {
    try {
      await takeoffNow();
      drawSelection();
    } catch (e) {
      toastError(e.detail?.problems?.length ? `${e.message}:\n${e.detail.problems.slice(0, 8).join("\n")}` : e.message);
    }
  };

  // The bar groups of the members selected, in the Reinforcement tab.
  const barsOf = (ids) => {
    const bars = (state.model.bar_groups || []).filter((b) => b.member && ids.includes(b.member));
    if (!bars.length) return null;
    // The link is the mark (the id beside it): links named by member ids stay one per member.
    return h("p", {}, h("strong", {}, "Bars: "), bars.map((b) => [h("a", { onclick: () => showRow(b.id), title: `Open bar group ${b.id} in the Reinforcement tab` }, b.mark), h("span", { class: "prov" }, ` ${b.id}`), "  "]));
  };

  const linesBlock = (ids) => {
    if (!ids.length) return null;
    const found = linesFrom(ids);
    if (found === null) return h("div", { class: "row" }, h("span", { class: "muted" }, "Run the takeoff to see the measurement lines that use it."), h("button", { class: "small", onclick: runTakeoff }, "Run takeoff"));
    if (!found.length) return h("p", { class: "muted" }, "No measurement line uses it.");
    return h(
      "div",
      {},
      h("p", { class: "notes" }, `Measured in ${found.length} line(s); click one to open it in the takeoff.`),
      h("div", { class: "table-wrap", style: "max-height:220px" }, table(["Item", "Ref", "Description", "Qty"], found.slice(0, 60).map((f) => h(
        "tr",
        { class: "clickable", onclick: () => showLines([f]) },
        h("td", {}, f.item.code),
        h("td", { class: "nowrap" }, f.ln.id),
        h("td", {}, f.ln.description || f.ln.location),
        h("td", { class: "num" }, fmt(f.ln.quantity)),
      )), { num: ["Qty"] })),
      h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "small", onclick: () => showLines(found) }, "Show them all in the takeoff")),
    );
  };

  const actions = () => {
    const of = (kind) => picked.filter((x) => x.kind === kind);
    const spaces = of("space");
    const ops = of("opening");
    const walls = of("wall");
    const out = [];
    if (spaces.length) {
      const at = spaces.map((x) => x.at);
      const name = h("input", { value: spaces.length === 1 ? spaces[0].shape.name ?? "" : "", placeholder: "e.g. ELECTRICAL", style: "width:170px" });
      const named = () => (name.value.trim() ? addEdits([{ action: "name_space", at, name: name.value.trim() }]) : toast("Enter a name."));
      out.push(
        h("div", { class: "row" }, field(spaces.length > 1 ? `Name of the ${spaces.length} spaces` : "Room name", name), h("button", { class: "primary", onclick: named }, "Name")),
        h("div", { class: "row", style: "margin-top:6px" }, [["not_room", "Not a room (shaft, void)"], ["open", "Open to the sky (duct, light well)"], ["room", "A room"]]
          .filter(([kind]) => kind !== "room" || spaces.some((x) => x.shape.kind && x.shape.kind !== "room"))
          .map(([kind, label]) => h("button", { class: "small", onclick: () => addEdits([{ action: "space_kind", at, kind }]) }, label))),
      );
    }
    if (ops.length) {
      const at = ops.map((x) => x.at);
      const tags = [...new Set([...schedRows.map((r) => r.tag), ...(state.model.opening_types || []).map((x) => x.tag)])].filter(Boolean).sort(natural);
      const tag = h("input", { list: "dl-op-tags", placeholder: "e.g. D4P", style: "width:100px" });
      const like = h("select", {}, h("option", { value: "" }, "—"), tags.map((x) => h("option", { value: x, selected: ops[0].shape.tag === x }, x)));
      const tagged = () => (tag.value.trim() ? addEdits([{ action: "tag_opening", at, tag: tag.value.trim(), like: like.value || null }]) : toast("Enter a tag."));
      out.push(
        datalist("dl-op-tags", tags),
        h("div", { class: "row", style: "margin-top:8px" }, field(ops.length > 1 ? `Tag of the ${ops.length} openings` : "Tag", tag), field("A new tag takes the size of", like), h("button", { class: "primary", onclick: tagged }, "Set the tag")),
        h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "small danger", onclick: () => addEdits([{ action: "remove_opening", at }]) }, ops.length > 1 ? "Not openings (the spaces either side join)" : "Not an opening (the spaces either side join)")),
      );
    }
    if (walls.length) {
      out.push(h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "small danger", onclick: () => addEdits(walls.map((x) => ({ action: "remove_wall", box: x.bbox }))) }, walls.length > 1 ? "Not walls (rooms either side join)" : "Not a wall (the rooms either side join)")));
    }
    for (const elKind of ["footing", "column", "beam", "slab"]) {
      const subset = of(elKind);
      if (!subset.length) continue;
      const at = subset.map((x) => x.at);
      const tag = h("input", { list: "dl-struct-marks", placeholder: "e.g. F1 / C1 / FB1", style: "width:120px" });
      const tagged = () => (tag.value.trim() ? addEdits([{ action: "tag_structure", element: elKind, at, tag: tag.value.trim() }]) : toast("Enter a mark."));
      out.push(
        datalist("dl-struct-marks", structMarks),
        h("div", { class: "row", style: "margin-top:8px" }, field(subset.length > 1 ? `Mark for the ${subset.length} ${elKind}s` : `Mark (${elKind})`, tag), h("button", { class: "primary", onclick: tagged }, "Set the mark")),
        h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "small danger", onclick: () => addEdits([{ action: "remove_structure", element: elKind, at }]) }, `Remove ${subset.length > 1 ? `${elKind}s` : elKind} from reading`)),
      );
    }
    return out;
  };

  const drawSelection = () => {
    if (!picked.length) {
      const hintText = ex.is_raster
        ? (ex.scale.ratio
            ? "Scanned sheet calibrated: use Draw tools below (draw room, draw wall, draw opening / structural members) or Crop OCR on labels and schedules. Automatic scan takeoff is never performed."
            : "Scanned sheet: calibrate scale first using the measure tool + Scale panel, or enter 1:scale directly; then draw rooms/walls or use Crop OCR.")
        : st
          ? "Click a footing, column, beam or slab on the drawing (shift-click to add more) to see its model entries and measurement lines, or set its mark or remove a false positive. Draw missing elements with the structural draw tools."
          : g
            ? "Click a room, wall or opening on the drawing (shift-click to add more) to see its model entries and the measurement lines that use it, and to fix it: name a room, mark a duct open to the sky, give one opening another tag (a D4 that is a D4P), or remove what is not there. Draw what the reader missed with the draw tools under the drawing."
            : isStruct
              ? "No structural members were read yet. Set the scale and layer roles first."
              : isElev
                ? (el ? "Click a bay or gable on the elevation to inspect its dimensions, or review and apply proposals below." : "No elevation outline was read yet. Set the scale and layer roles first.")
                : "No walls were read, so there is nothing to select. Set the scale and the layer roles first.";
      selection.replaceChildren(panel("Select on the drawing", h("p", { class: "hint" }, hintText)));
      return;
    }
    const ids = [...new Set(picked.flatMap((x) => entriesAt(entry.id, [x.bbox])))];
    selection.replaceChildren(panel(
      picked.length > 1 ? `Selected (${picked.length})` : "Selected",
      h("ul", { class: "issues" }, picked.map((x) => h("li", {}, describeHit(x), x.shape.notes?.length ? h("div", { class: "notes" }, x.shape.notes.join(" ")) : null))),
      h("p", {}, h("strong", {}, "In the model: "), ids.length ? ids.map((id) => [h("a", { onclick: () => showRow(id), title: "Open its row" }, id), " "]) : h("span", { class: "muted" }, entry.level ? "no entry: apply the drawing again to add it." : "not applied to the model yet.")),
      barsOf(ids),
      linesBlock(ids),
      g || st ? actions() : null,
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "small", onclick: () => { picked = []; view.select([]); drawSelection(); } }, "Clear the selection")),
    ));
  };

  const drawPending = (tool, shape, presetName = "") => {
    if (!tool || !shape) return pending.replaceChildren();
    const k = ex.scale.mm_per_pt;
    const size = (a, b) => (k ? `≈ ${Math.round(a * k)}${b === undefined ? "" : ` × ${Math.round(b * k)}`} mm` : "");
    const cancel = h("button", { class: "small", onclick: () => { view.clearDrawn(); drawPending(null); } }, "Cancel");
    if (tool === "wall") {
      const thickness = h("input", { value: "115", list: "dl-thickness", inputmode: "numeric", style: "width:80px" });
      const add = () => {
        const mm = Number(thickness.value);
        if (!(Number.isInteger(mm) && mm >= 50 && mm <= 600)) return toast("The thickness is a whole number of mm, 50 to 600.");
        addEdits([{ action: "add_wall", a: shape.slice(0, 2), b: shape.slice(2), thickness_mm: mm }]);
      };
      pending.replaceChildren(panel("Add the wall drawn", h("p", { class: "hint" }, `Centre line ${size(Math.abs(shape[2] - shape[0]) + Math.abs(shape[3] - shape[1]))}; an end clicked a little short of a wall is taken to it. The rooms either side are read again.`), datalist("dl-thickness", ["75", "100", "115", "150", "230"]), h("div", { class: "row" }, field("Thickness (mm)", thickness), h("button", { class: "primary", onclick: add }, "Add this wall"), cancel)));
    } else if (tool === "opening") {
      const tags = [...new Set([...schedRows.map((r) => r.tag), ...(state.model.opening_types || []).map((x) => x.tag)])].filter(Boolean).sort(natural);
      const tag = h("input", { list: "dl-new-tags", placeholder: "e.g. D1", style: "width:90px" });
      const like = h("select", {}, h("option", { value: "" }, "—"), tags.map((x) => h("option", { value: x }, x)));
      const add = () => addEdits([{ action: "add_opening", a: shape.slice(0, 2), b: shape.slice(2), tag: tag.value.trim() || null, like: like.value || null }]);
      pending.replaceChildren(panel("Add the opening drawn", h("p", { class: "hint" }, `From jamb to jamb along its wall, ${size(Math.abs(shape[2] - shape[0]) + Math.abs(shape[3] - shape[1]))}. The rooms on either side are found from the drawing.`), datalist("dl-new-tags", tags), h("div", { class: "row" }, field("Tag", tag), field("A new tag takes the size of", like), h("button", { class: "primary", onclick: add }, "Add this opening"), cancel)));
    } else if (tool === "footing") {
      const tag = h("input", { list: "dl-new-ft", placeholder: "e.g. F1", style: "width:90px" });
      const add = () => addEdits([{ action: "add_footing", box: shape, tag: tag.value.trim() || null }]);
      pending.replaceChildren(panel("Add the footing drawn", h("p", { class: "hint" }, `Outline ${size(shape[2] - shape[0], shape[3] - shape[1])}.`), datalist("dl-new-ft", structMarks), h("div", { class: "row" }, field("Mark", tag), h("button", { class: "primary", onclick: add }, "Add this footing"), cancel)));
    } else if (tool === "column") {
      const tag = h("input", { list: "dl-new-col", placeholder: "e.g. C1", style: "width:90px" });
      const circ = h("input", { type: "checkbox" });
      const add = () => addEdits([{ action: "add_column", box: shape, tag: tag.value.trim() || null, circular: circ.checked }]);
      pending.replaceChildren(panel("Add the column drawn", h("p", { class: "hint" }, `Outline ${size(shape[2] - shape[0], shape[3] - shape[1])}.`), datalist("dl-new-col", structMarks), h("div", { class: "row" }, field("Mark", tag), h("label", {}, circ, " Circular"), h("button", { class: "primary", onclick: add }, "Add this column"), cancel)));
    } else if (tool === "beam") {
      const tag = h("input", { list: "dl-new-bm", placeholder: "e.g. FB1", style: "width:90px" });
      const w = h("input", { placeholder: "optional", inputmode: "numeric", style: "width:80px" });
      const add = () => {
        const rawW = w.value.trim();
        const widthMm = rawW ? Number(rawW) : null;
        if (rawW && !(Number.isInteger(widthMm) && widthMm >= 50 && widthMm <= 1200)) return toast("Width is 50 to 1200 mm.");
        addEdits([{ action: "add_beam", a: shape.slice(0, 2), b: shape.slice(2), width_mm: widthMm, tag: tag.value.trim() || null }]);
      };
      pending.replaceChildren(panel("Add the beam drawn", h("p", { class: "hint" }, `Span ${size(Math.abs(shape[2] - shape[0]) + Math.abs(shape[3] - shape[1]))}. Leave width blank for a single-line beam.`), datalist("dl-new-bm", structMarks), h("div", { class: "row" }, field("Mark", tag), field("Width (mm)", w), h("button", { class: "primary", onclick: add }, "Add this beam"), cancel)));
    } else {
      const name = h("input", { value: presetName, placeholder: "e.g. STORE", style: "width:150px" });
      const add = () => (name.value.trim() ? addEdits([{ action: "add_room", box: shape, name: name.value.trim() }]) : toast("Enter the room's name."));
      pending.replaceChildren(panel("Add the room drawn", h("p", { class: "hint" }, `A rectangle ${size(shape[2] - shape[0], shape[3] - shape[1])}. Use it where no closed space was found; where a wall is missing, draw the wall instead.`), h("div", { class: "row" }, field("Room name", name), h("button", { class: "primary", onclick: add }, "Add this room"), cancel)));
    }
  };

  const level = h("input", { list: "dl-levels", value: entry.level || tb.level || (state.model.levels?.[0]?.id ?? "GF"), style: "width:90px" });
  const isFramingWithCols = isStruct && st && ((st.beams?.length || st.slabs?.length) && st.columns?.length && !(st.footings || []).length);
  const colsLevelSelect = h(
    "select",
    {},
    [
      h("option", { value: "__auto__" }, "Auto (skip on upper framing plans)"),
      h("option", { value: "" }, "Skip columns from this drawing"),
      ...(state.model.levels || []).map((l) => h("option", { value: l.id }, `Also draft columns onto ${l.id}`)),
    ],
  );
  const notes = h("ul", { class: "issues" });
  const diffBox = h("div", { class: "notes", style: "margin-top:8px" });
  const refreshDiff = async (afterApply = false) => {
    try {
      const list = await api("GET", projectUrl("/baselines"));
      const latest = list.find((b) => !b.broken);
      if (!latest) return diffBox.replaceChildren();
      const openChanges = () => {
        state.changesBaseline = latest.id;
        go("changes");
      };
      if (afterApply && !state.problems.length) {
        try {
          const c = await api("GET", projectUrl(`/baselines/${encodeURIComponent(latest.id)}/changes`));
          const n = c.counts;
          return diffBox.replaceChildren(
            h(
              "div",
              { class: "row" },
              h("span", { class: n.verifications_lapsed ? "warn" : "notes" }, `Since '${latest.label}': ${n.added} added, ${n.removed} removed, ${n.changed} changed (${n.items_changed} item(s); ${n.verifications_lapsed} verification(s) lapsed).`),
              h("button", { class: "small", onclick: openChanges }, "Compare on Changes tab"),
            ),
          );
        } catch (_) {}
      }
      diffBox.replaceChildren(
        h("div", { class: "row" }, h("span", {}, `Baseline '${latest.label}' is saved.`), h("button", { class: "small", onclick: openChanges }, "Compare changes")),
      );
    } catch (_) {
      diffBox.replaceChildren();
    }
  };
  refreshDiff(false);
  const apply = async () => {
    const extra = isFramingWithCols && colsLevelSelect.value !== "__auto__" ? { columns_level: colsLevelSelect.value } : {};
    const r = await applyDrawingToModel(entry.id, level.value.trim(), extra);
    if (!r) return;
    notes.replaceChildren(...r.notes.map((n) => h("li", {}, n)));
    drawSelection();
    await refreshDiff(true);
  };
  const spaceName = (id) => g?.spaces.find((x) => x.id === id)?.name ?? id;

  const side = h(
    "div",
    { class: "side" },
    pending,
    ocrPanel,
    selection,
    kindPanel(entry, ex),
    isElev ? elevationProposalsPanel(entry, ex, view) : panel(
      "Use in the model",
      tb.title || tb.drawing_no ? h("p", { class: "notes" }, [tb.drawing_no && `Drawing ${tb.drawing_no}`, tb.title, tb.revision && `Rev ${tb.revision}`].filter(Boolean).join(" · ")) : null,
      ex.kind === "structural" ? h("p", { class: "hint" }, "Adds the footing, column, beam and slab schedules and the members drawn on this level (upper framing plans skip columns unless you pick a lower storey below; repeat columns across storeys from the Structure tab). What you set by hand is kept when reading again; schedule conflicts are marked NEEDS REVIEW.") : h("p", { class: "hint" }, g
        ? "Adds the schedule as opening types, each closed space as a room (identical rooms grouped), each wall for brickwork, each opening with its host wall and the rooms on either side, and the outlines of the external faces. Then set the finishes of the rooms and check the walls. Applying again after edits keeps what you set by hand on the entries read again."
        : "Adds the schedule as opening types, the room labels as rooms (identical rooms grouped) and one opening group per tag. No walls were read, so assign the rooms of each opening by hand."),
      appliedLevels(entry).length ? h("p", { class: "notes", id: "applied-to" }, `Applied to ${appliedLevels(entry).join(", ")}.${state.revisionNotice?.did === entry.id ? ` Revision uploaded: review findings and edits below, then apply again to update the model${appliedLevels(entry).length > 1 ? ", once for each level (the Check tab lists those not applied again yet)" : ""}.` : ""}`) : null,
      datalist("dl-levels", (state.model.levels || []).map((l) => l.id)),
      h("div", { class: "row" }, field(tb.level ? `Level (the title says ${tb.level})` : "Level", level), isFramingWithCols ? field("Framing-plan columns", colsLevelSelect) : null, h("button", { class: "primary", onclick: apply }, "Apply to model")),
      notes,
      diffBox,
    ),
    revisionPanel(entry),
    panel(
      `Findings (${ex.issues.length + (entry.dxf?.notes?.length || 0)})`,
      entry.dxf ? h("p", { class: "notes" }, `Converted from DXF (units: ${entry.dxf.units}), drawn at 1:${entry.dxf.ratio}. `, entry.dxf.notes.join(" ")) : null,
      ex.issues.length ? h("ul", { class: "issues" }, ex.issues.map((i) => h("li", {}, i))) : h("p", { class: "muted" }, "Nothing to report."),
    ),
    !isElev ? editsPanel(entry, ex, view) : null,
    scalePanel(entry, ex, view),
    regionPanel(entry, ex, view),
    g ? geometryPanels(g, view, spaceName, pick) : null,
    g ? boundaryPanel(entry, ex, view, lines) : null,
    isStruct && st ? structuralGeometryPanels(st, pick) : null,
    !isElev ? (isStruct ? structuralSchedulePanels(structScheds, view, entry.id) : panel(
      `Schedule (${schedRows.length})`,
      schedRows.length
        ? table(["Tag", "Kind", "W × H", "Sill", "Lintel", ""], schedRows.map((r) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([r.bbox]) },
            h("td", {}, r.tag),
            h("td", {}, fmt(r.kind) || h("span", { class: "err" }, "?")),
            h("td", { class: "nowrap" }, `${r.width_mm} × ${r.height_mm}`),
            h("td", { class: "num" }, r.sill_mm === null ? h("span", { class: "err" }, "?") : r.sill_mm),
            h("td", { class: "num" }, fmt(r.lintel_mm)),
            h("td", {}, r.needs_review ? badge("NEEDS_REVIEW") : null, r.notes.length ? h("div", { class: "notes" }, r.notes.join(" ")) : null),
          )))
        : h("p", { class: "muted" }, "No schedule found."),
    )) : null,
    !isStruct && !isElev ? panel(
      `Tags on the plan (${ex.tags.length})`,
      table(["Tag", "Count", "In schedule"], [...tagGroups].map(([tag, hits]) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight(hits.map((t) => t.bbox)) },
        h("td", {}, tag),
        h("td", { class: "num" }, hits.length),
        h("td", {}, known.has(tag) ? "yes" : h("span", { class: "err" }, "no")),
      ))),
    ) : null,
    !isStruct && !isElev ? panel(
      `Room labels (${ex.rooms.length})`,
      table(["Name", "L × B (mm)", "Count"], [...roomGroups].map(([, labels]) => h(
        "tr",
        { class: "clickable", onclick: () => view.highlight(labels.map((l) => l.bbox)) },
        h("td", {}, labels[0].name ?? h("span", { class: "err" }, "no name")),
        h("td", { class: "nowrap" }, `${labels[0].length_mm} × ${labels[0].breadth_mm}`),
        h("td", { class: "num" }, labels.length),
      ))),
    ) : null,
    layerPanel(entry, ex),
  );

  // Opened from a model row or a takeoff line: its shapes are selected and shown.
  if (state.pick && (g || st)) {
    const boxes = state.pick.flatMap((id) => state.evidence?.[id]?.boxes || []);
    const same = (a, b) => a.every((v, i) => Math.abs(v - b[i]) < 0.05);
    const shapes = [
      ...(g ? g.openings.map((o) => shapeHit("opening", o)) : []),
      ...(g ? g.walls.map((w) => shapeHit("wall", w)) : []),
      ...(g ? g.spaces.map((sp) => shapeHit("space", sp)) : []),
      ...(g?.external || []).map((x) => shapeHit("face", x)),
      ...(st?.footings || []).map((f) => shapeHit("footing", f)),
      ...(st?.columns || []).map((c) => shapeHit("column", c)),
      ...(st?.beams || []).map((b) => shapeHit("beam", b)),
      ...(st?.slabs || []).map((sl) => shapeHit("slab", sl)),
    ];
    picked = shapes.filter((x) => boxes.some((b) => same(b, x.bbox)));
    view.select(picked);
  }
  state.pick = null;
  drawSelection();
  if (state.focus) {
    const boxes = state.focus;
    state.focus = null;
    setTimeout(() => view.highlight(boxes), 0);
  }
  return h("div", { class: "viewer-layout" }, view.el, side);
}
