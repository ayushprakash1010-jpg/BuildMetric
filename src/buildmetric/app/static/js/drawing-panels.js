// The panels beside a drawing: its kind, revisions, edits, schedules, geometry, scale and layers.

import { aiBlocked } from "./ai.js";
import { api, projectUrl } from "./api.js";
import { badge, field, fmt, h, natural, panel, setChildren, table } from "./dom.js";
import { shapeHit, SPACE_KINDS } from "./drawings.js";
import { render, renderProblems } from "./layout.js";
import { entriesAt, evidence, showRow } from "./links.js";
import { toast, toastError } from "./messages.js";
import { go, loadProject } from "./router.js";
import { saveFirst, takeModel } from "./saving.js";
import { state } from "./state.js";

// Architectural, structural, or elevation: what the reader looks for.
export function kindPanel(entry, ex) {
  const kind = h("select", {}, [
    ["architectural", "Architectural plan (rooms, walls, openings)"],
    ["structural", "Structural drawing (footings, columns, beams, slabs)"],
    ["elevation", "Elevation drawing (heights, steps, gables — proposals only)"],
  ].map(([v, label]) => h("option", { value: v, selected: v === ex.kind }, label)));
  kind.value = ex.kind;
  const reread = async () => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { kind: kind.value });
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  const differs = ex.suggested_kind && ex.suggested_kind !== ex.kind;
  return panel(
    "Kind of drawing",
    differs ? h("p", { class: "warn-text" }, `This looks like a ${ex.suggested_kind} drawing (from its layers, schedules and title).`) : null,
    h("div", { class: "row" }, kind, h("button", { onclick: reread }, "Read as this kind")),
  );
}

export function elevationProposalsPanel(entry, ex, view) {
  const el = ex.elevation;
  const tb = ex.title_block || {};
  const levels = state.model.levels || [];
  const faces = state.model.external_faces || [];
  if (!el) {
    return panel(
      "Elevation proposals",
      h("p", { class: "muted" }, "No elevation geometry read yet. Set the drawing scale and layer roles below."),
    );
  }
  const levelSel = h(
    "select",
    { class: "elev-level-select" },
    levels.map((l) => h("option", { value: l.id, selected: l.id === (entry.level || tb.level || levels[0]?.id) }, `${l.id} – ${l.name}`)),
  );
  levelSel.value = entry.level || tb.level || levels[0]?.id || "GF";

  const targetSel = h("select", { class: "elev-target-face" });
  const descInput = h("input", { value: tb.title || `${entry.filename} elevation`, style: "width:200px" });
  const lenInput = h("input", { type: "number", value: el.total_length_mm ?? "", style: "width:100px" });

  const refreshTargets = () => {
    const lv = levelSel.value;
    const prev = targetSel.value;
    const matching = faces.filter((f) => f.level === lv);
    targetSel.replaceChildren(
      h("option", { value: "" }, "Create new external face"),
      ...matching.map((f) => h("option", { value: f.id }, `${f.id} — ${f.description || "?"} (${f.length_mm} mm)`)),
    );
    if (prev && matching.some((f) => f.id === prev)) targetSel.value = prev;
    else if (matching.length === 1) targetSel.value = matching[0].id;
    onTargetChange();
  };
  const onTargetChange = () => {
    const f = faces.find((x) => x.id === targetSel.value);
    if (f) {
      descInput.value = f.description || "";
      lenInput.value = f.length_mm ?? "";
    }
  };
  targetSel.addEventListener("change", onTargetChange);
  levelSel.addEventListener("change", refreshTargets);
  refreshTargets();

  const applyStepsBox = el.steps.length ? h("input", { type: "checkbox", checked: !el.uniform_height_mm || el.steps.length === 1, class: "elev-apply-body" }) : null;
  const uniHeightInput = el.steps.length === 1 ? h("input", { type: "number", value: el.steps[0].height_mm, style: "width:95px" }) : null;
  const stepDrafts = el.steps.map((st) => ({
    bbox: st.bbox,
    description: h("input", { value: st.description, style: "width:130px" }),
    length: h("input", { type: "number", value: st.length_mm, style: "width:80px" }),
    height: h("input", { type: "number", value: st.height_mm, style: "width:80px" }),
  }));
  const gableDrafts = el.gables.map((g) => ({
    bbox: g.bbox,
    checked: h("input", { type: "checkbox", checked: !g.needs_review }),
    description: h("input", { value: g.description, style: "width:130px" }),
    base: h("input", { type: "number", value: g.base_mm, style: "width:80px" }),
    rise: h("input", { type: "number", value: g.height_mm, style: "width:80px" }),
    eave: g.eave_height_mm,
    needsReview: g.needs_review,
  }));
  const gableOnlyBox = el.gables.length ? h("input", { type: "checkbox", class: "elev-gable-only" }) : null;
  const suggestedLvlHt = el.uniform_height_mm ?? el.datums[el.datums.length - 1]?.height_mm ?? "";
  const lvlHtCheck = h("input", { type: "checkbox", class: "elev-set-level" });
  const lvlHtInput = h("input", { type: "number", value: suggestedLvlHt, style: "width:95px" });
  const statusList = h("ul", { class: "issues" });
  const wallsLink = h("div", { style: "margin-top:6px" });

  const applySelected = async () => {
    statusList.replaceChildren();
    wallsLink.replaceChildren();
    const lv = levelSel.value;
    const isStepped = el.steps.length > 1;
    const useBody = applyStepsBox?.checked && !(gableOnlyBox?.checked);
    const body = {
      level: lv,
      target_face_id: targetSel.value || null,
      description: descInput.value.trim() || null,
      length_mm: Number(lenInput.value) || null,
      height_mm: useBody && !isStepped ? Number(uniHeightInput.value) || null : null,
      steps: useBody && isStepped
        ? stepDrafts.map((s) => ({
            description: s.description.value.trim() || "Step",
            length_mm: Number(s.length.value),
            height_mm: Number(s.height.value),
            count: 1,
          }))
        : [],
      gables: gableDrafts
        .filter((g) => g.checked.checked)
        .map((g) => ({
          description: g.description.value.trim() || "Gable",
          base_mm: Number(g.base.value),
          height_mm: Number(g.rise.value),
          count: 1,
        })),
      gable_only: Boolean(gableOnlyBox?.checked),
      set_level_external_height_mm: lvlHtCheck.checked ? (Number(lvlHtInput.value) || null) : null,
      evidence_boxes: [
        ...(useBody ? el.steps.map((s) => s.bbox) : []),
        ...gableDrafts.filter((g) => g.checked.checked).map((g) => g.bbox),
      ],
    };
    const pid = state.pid;
    try {
      await saveFirst();
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/elevation/apply`), body);
      if (!(await takeModel(r, pid))) return;
      state.evidence = null;
      renderProblems();
      await evidence();
      state.meta = (await api("GET", projectUrl())).meta;
      statusList.replaceChildren(...r.notes.map((n) => h("li", {}, n)));
      wallsLink.replaceChildren(h("button", { class: "small", onclick: () => go("walls") }, "Review in Walls tab"));
    } catch (e) {
      toastError(e.message);
    }
  };

  return panel(
    "Elevation proposals (review before applying)",
    h("p", { class: "hint" }, "Nothing is changed in the model automatically. Check proposed heights, steps and gable triangles against the elevation drawing, then click Apply selected proposals."),
    el.datums.length
      ? [
          h("h3", {}, `Datum labels (${el.datums.length})`),
          table(["Label", "Height (mm)", "Scaled (mm)", ""], el.datums.map((d) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([d.bbox]) },
            h("td", {}, d.label),
            h("td", { class: "num" }, d.height_mm),
            h("td", { class: "num" }, d.scaled_height_mm ?? "—"),
            h("td", {}, d.needs_review ? badge("NEEDS_REVIEW") : null, d.notes.length ? h("span", { class: "notes" }, ` ${d.notes.join(" ")}`) : null),
          )), { num: ["Height (mm)", "Scaled (mm)"] }),
        ]
      : null,
    h("h3", {}, "Target external face"),
    h("div", { class: "row" }, field("Level", levelSel), field("Target", targetSel)),
    h("div", { class: "row", style: "margin-top:6px" }, field("Description", descInput), field("Length (mm)", lenInput)),
    el.steps.length === 1
      ? h("div", { class: "row", style: "margin-top:8px" }, h("label", { class: "row", style: "gap:6px" }, applyStepsBox, "Apply uniform height (mm):"), uniHeightInput)
      : el.steps.length > 1
        ? [
            h("div", { class: "row", style: "margin-top:8px" }, h("label", { class: "row", style: "gap:6px" }, applyStepsBox, `Apply stepped wall bays (${el.steps.length}):`)),
            table(["Bay", "Length (mm)", "Height (mm)"], stepDrafts.map((s) => h(
              "tr",
              { class: "clickable", onclick: () => view.highlight([s.bbox]) },
              h("td", {}, s.description),
              h("td", { class: "num" }, s.length),
              h("td", { class: "num" }, s.height),
            ))),
          ]
        : h("p", { class: "muted" }, "No stepped or uniform wall outline detected."),
    gableDrafts.length
      ? [
          h("h3", {}, `Proposed gable peaks (${gableDrafts.length})`),
          table(["", "Description", "Base (mm)", "Rise (mm)", ""], gableDrafts.map((g) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([g.bbox]) },
            h("td", {}, g.checked),
            h("td", {}, g.description),
            h("td", { class: "num" }, g.base),
            h("td", { class: "num" }, g.rise),
            h("td", {}, g.needsReview ? badge("NEEDS_REVIEW") : null),
          ))),
          h("label", { class: "row", style: "gap:6px;margin-top:4px" }, gableOnlyBox, "Gable only (no rectangular wall body below)"),
        ]
      : null,
    h("div", { class: "row", style: "margin-top:8px" }, h("label", { class: "row", style: "gap:6px" }, lvlHtCheck, "Also set level external height (mm):"), lvlHtInput),
    h("div", { class: "row", style: "margin-top:10px" }, h("button", { class: "primary", onclick: applySelected }, "Apply selected proposals")),
    statusList,
    wallsLink,
  );
}

export function revisionPanel(entry) {
  const file = h("input", { type: "file", accept: "application/pdf,.pdf,.dxf,.dwg,image/png,image/jpeg,image/tiff,.png,.jpg,.jpeg,.tif,.tiff" });
  const note = h("input", { placeholder: "e.g. Rev 2, shifted corridor wall", style: "width:220px" });
  const status = h("span", { class: "muted" });
  const upload = async () => {
    if (!file.files.length) return toast("Choose a revised PDF, DXF, DWG or image first.");
    const form = new FormData();
    form.append("file", file.files[0]);
    if (note.value.trim()) form.append("note", note.value.trim());
    status.textContent = "Reading the revised drawing…";
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/revision`), form, true);
      state.revisionNotice = { did: entry.id, carried: r.carried };
      await loadProject(state.pid);
      state.evidence = null;
      await evidence();
      render();
    } catch (e) {
      status.textContent = "";
      toastError(e.message);
    }
  };
  const notice = state.revisionNotice?.did === entry.id ? state.revisionNotice.carried : null;
  const past = [...(entry.revisions || [])].reverse();
  const rev = entry.revision || 1;
  return panel(
    `Revision (${rev})`,
    h("p", { class: "hint" }, "Upload a revised PDF or DXF of this drawing. The current file is kept in revision history; layer roles, scale, region, boundaries, edits and level are carried over, and any edit that no longer matches is pointed out."),
    entry.rev_note ? h("p", { class: "notes" }, `Current note: ${entry.rev_note}`) : null,
    notice
      ? h(
          "div",
          { class: "revision-summary", style: "margin-bottom:8px" },
          h("p", { class: "notes" }, `Carried over: ${notice.kind}, scale (${notice.scale}), ${notice.profile_layers} layer override(s), ${notice.boundaries} boundary line(s), ${notice.edits_applied} of ${notice.edits_total} edit(s)${notice.levels.length ? `, level ${notice.levels.join(", ")}` : ""}.`),
          notice.region_dropped ? h("p", { class: "warn-text" }, "Plan region was cleared because it fell outside the revised sheet size.") : null,
          notice.ai_rows_dropped ? h("p", { class: "warn-text" }, `${notice.ai_rows_dropped} schedule row(s) transcribed by AI were not carried to this revision: its schedule may differ. Prepare again (Prepare tab) to read them.`) : null,
          notice.lost_edits.length
            ? h(
                "div",
                {},
                h("p", { class: "err" }, `${notice.lost_edits.length} edit(s) no longer apply on this revision:`),
                h("ul", { class: "issues" }, notice.lost_edits.map((e) => h("li", {}, `${e.id}: ${e.text} (${e.found} of ${e.of}${e.note ? ` — ${e.note}` : ""})`))),
              )
            : null,
        )
      : null,
    h("div", { class: "row" }, field("Revised PDF, DXF, DWG or image", file), field("Revision note", note), h("button", { onclick: upload }, "Upload revision"), status),
    past.length
      ? h(
          "details",
          { style: "margin-top:8px" },
          h("summary", {}, `Earlier revisions (${past.length})`),
          h(
            "div",
            { class: "table-wrap", style: "margin-top:6px" },
            table(
              ["Rev", "File", "Archived", "Note", ""],
              past.map((r) => h(
                "tr",
                {},
                h("td", {}, `Rev ${r.revision}`),
                h("td", {}, r.filename),
                h("td", { class: "nowrap" }, new Date(r.archived_at).toLocaleString()),
                h("td", { class: "notes" }, r.note || ""),
                h("td", {}, h("a", { class: "button small", href: projectUrl(`/drawings/${entry.id}/revisions/${r.revision}/file`), target: "_blank" }, "Download")),
              )),
            ),
          ),
        )
      : null,
  );
}

export function editsPanel(entry, ex, view) {
  const edits = entry.edits || [];
  const results = new Map((ex.edit_results || []).map((r) => [r.id, r]));
  const lost = (ex.edit_results || []).filter((r) => r.found < r.of);
  const g = ex.geometry;
  const st = ex.structure;
  const shapes = [
    ...(g ? [...g.spaces, ...g.walls, ...g.openings] : []),
    ...(st ? [...st.footings, ...st.columns, ...st.beams, ...st.slabs] : []),
  ];
  const boxOf = (id) => shapes.find((x) => x.id === id)?.bbox;
  const remove = async (id) => {
    try {
      await api("DELETE", projectUrl(`/drawings/${entry.id}/edits/${encodeURIComponent(id)}`));
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  return panel(
    `Edits on the drawing (${edits.length})`,
    h("p", { class: "hint" }, "Changes made on the drawing: rooms named, spaces marked as not rooms or open to the sky, openings tagged, removed or added, walls removed or drawn, rooms drawn. They are kept with the drawing and applied every time it is read (also with other layer roles or another scale), until removed. Apply the drawing to the model again to use them."),
    lost.length ? h("p", { class: "err" }, `${lost.length} edit(s) found nothing at some places on this reading (${lost.map((r) => r.id).join(", ")}). Remove edits that no longer belong to the drawing.`) : null,
    edits.length
      ? table(["Edit", "What", "Found", ""], edits.map((e) => {
          const r = results.get(e.id);
          const boxes = (r?.targets || []).map(boxOf).filter(Boolean);
          return h(
            "tr",
            { class: boxes.length ? "clickable" : null, onclick: () => boxes.length && view.highlight(boxes) },
            h("td", {}, e.id),
            h("td", {}, r?.text || e.action.replace("_", " ")),
            h("td", { class: !r || r.found < r.of ? "err" : null }, r ? `${r.found} of ${r.of}${r.note ? ` (${r.note})` : ""}` : "not applied"),
            h("td", {}, h("button", { class: "small", onclick: (ev) => { ev.stopPropagation(); remove(e.id); } }, "Remove")),
          );
        }))
      : h("p", { class: "muted" }, "No edits."),
  );
}

export function structuralGeometryPanels(st, pick) {
  const rowList = (title, items, fmtSize, elKind) =>
    panel(
      `${title} (${items.length})`,
      items.length
        ? table(["Mark", "Size (mm)", "Notes"], items.map((m) => h(
            "tr",
            { class: "clickable", onclick: () => pick(shapeHit(elKind, m)) },
            h("td", {}, m.tag ?? h("span", { class: "err" }, "none")),
            h("td", { class: "nowrap" }, fmtSize(m)),
            h("td", { class: "notes" }, (m.notes || []).join(" ")),
          )))
        : h("p", { class: "muted" }, "None read."),
    );
  return [
    rowList("Footings found", st.footings || [], (f) => `${f.length_mm} × ${f.breadth_mm}`, "footing"),
    rowList("Columns found", st.columns || [], (c) => (c.diameter_mm ? `${c.diameter_mm} dia` : `${c.width_mm} × ${c.depth_mm}`), "column"),
    rowList("Beams found", st.beams || [], (b) => `L ${b.length_mm}${b.width_mm ? ` · ${b.width_mm}` : ""}${b.depth_mm ? ` × ${b.depth_mm}` : ""}`, "beam"),
    rowList("Slabs found", st.slabs || [], (sl) => `${sl.length_mm} × ${sl.breadth_mm}${sl.thickness_mm ? ` · ${sl.thickness_mm}` : ""}`, "slab"),
  ];
}

export function structuralSchedulePanels(schedules, view, drawingId) {
  if (!schedules.length) return panel("Structural schedules (0)", h("p", { class: "muted" }, "No structural schedule found."));
  // The reinforcement read from a row: each callout as written, and the bar groups drafted from
  // it (their evidence is the callout's box).
  const barsCell = (r) => h("td", { class: "notes" }, (r.reinforcement || []).map((c) => {
    const drafted = entriesAt(drawingId, [c.bbox]).filter((id) => (state.model.bar_groups || []).some((b) => b.id === id));
    return h("div", { class: "nowrap" }, h("span", { title: c.text }, c.spec), drafted.map((id) => [" ", h("a", { title: "Open the bar group in the Reinforcement tab", onclick: (e) => { e.stopPropagation(); showRow(id); } }, id)]));
  }));
  return schedules.map((sc) => {
    const body = sc.kind === "footing"
      ? table(["Mark", "L × B", "d (D)", "Notes", "Bars"], sc.footings.map((r) => h(
          "tr",
          { class: "clickable", onclick: () => view.highlight([r.bbox]) },
          h("td", {}, r.tag),
          h("td", { class: "nowrap" }, `${r.length_mm ?? "?"} × ${r.breadth_mm ?? "?"}`),
          h("td", {}, r.total_depth_mm ? `${r.depth_mm ?? "?"} (${r.total_depth_mm})` : fmt(r.depth_mm)),
          h("td", { class: "notes" }, r.notes.join(" ")),
          barsCell(r),
        )))
      : sc.kind === "column"
        ? table(["Mark", "Size", "Levels", "Notes", "Bars"], sc.columns.map((r) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([r.bbox]) },
            h("td", {}, r.tag),
            h("td", { class: "nowrap" }, r.diameter_mm ? `${r.diameter_mm} dia` : `${r.width_mm ?? "?"} × ${r.depth_mm ?? "?"}`),
            h("td", {}, fmt(r.levels)),
            h("td", { class: "notes" }, r.notes.join(" ")),
            barsCell(r),
          )))
        : sc.kind === "beam"
          ? table(["Mark", "b × D", "Slab", "Ground", "Bars"], sc.beams.map((r) => h(
              "tr",
              { class: "clickable", onclick: () => view.highlight([r.bbox]) },
              h("td", {}, r.tag),
              h("td", { class: "nowrap" }, `${r.width_mm ?? "?"} × ${r.depth_mm ?? "?"}`),
              h("td", { class: "num" }, fmt(r.slab_thickness_mm)),
              h("td", {}, r.on_ground ? "yes" : ""),
              barsCell(r),
            )))
          : table(["Mark", "Thickness", "Notes", "Bars"], sc.slabs.map((r) => h(
              "tr",
              { class: "clickable", onclick: () => view.highlight([r.bbox]) },
              h("td", {}, r.tag),
              h("td", { class: "num" }, fmt(r.thickness_mm)),
              h("td", { class: "notes" }, r.notes.join(" ")),
              barsCell(r),
            )));
    const count = sc.footings.length + sc.columns.length + sc.beams.length + sc.slabs.length;
    return panel(`${sc.heading} (${count})`, body);
  });
}

export function geometryPanels(g, view, spaceName, pick) {
  const spaces = [...g.spaces].sort((a, b) => natural(a.name ?? "~", b.name ?? "~"));
  const external = g.external || [];
  return [
    panel(
      `Rooms found (${g.spaces.length})`,
      table(["Name", "L × B (mm)", "Area m²", ""], spaces.map((sp) => h(
        "tr",
        { class: "clickable", onclick: () => pick(shapeHit("space", sp)) },
        h("td", {}, sp.name ?? h("span", { class: "err" }, "no label"), sp.kind && sp.kind !== "room" ? h("span", { class: "prov" }, ` ${SPACE_KINDS[sp.kind]}`) : null),
        h("td", { class: "nowrap" }, `${sp.length_mm} × ${sp.breadth_mm}`),
        h("td", { class: "num" }, sp.area_m2.toFixed(3)),
        h("td", { class: "notes" }, sp.notes.join(" ")),
      )), { num: ["Area m²"] }),
    ),
    panel(
      `External faces found (${external.length})`,
      h("p", { class: "hint" }, "The outside faces of the walls, from the outline of the plan: round the building, and round each courtyard, cut-out and space marked open to the sky (a duct, a light well). Measured along the walls; stretches along edge or boundary lines (no wall) are left out. Shown as the purple outline (layer “exterior”)."),
      external.length
        ? table(["Outline", "Along walls (mm)", "Openings", ""], external.map((x) => h(
            "tr",
            { class: "clickable", onclick: () => pick(shapeHit("face", x)) },
            h("td", {}, x.kind === "outside" ? "Round the building" : `Round ${x.around}`),
            h("td", { class: "num" }, x.length_mm),
            h("td", { class: "num" }, x.openings.length),
            h("td", { class: "notes" }, x.notes.join(" ")),
          )), { num: ["Along walls (mm)", "Openings"] })
        : h("p", { class: "muted" }, "No outline found."),
    ),
    panel(
      `Walls found (${g.walls.length})`,
      h("div", { class: "table-wrap", style: "max-height:260px" }, table(["Wall", "Length", "Thk", "Openings"], g.walls.map((w) => h(
        "tr",
        { class: "clickable", onclick: () => pick(shapeHit("wall", w)) },
        h("td", {}, w.description),
        h("td", { class: "num" }, w.length_mm),
        h("td", { class: "num" }, w.thickness_mm),
        h("td", { class: "num" }, w.openings.length || ""),
      )), { num: ["Length", "Thk", "Openings"] })),
    ),
    panel(
      `Openings found (${g.openings.length})`,
      h("div", { class: "table-wrap", style: "max-height:260px" }, table(["Tag", "Width", "Between", ""], [...g.openings].sort((a, b) => natural(a.tag ?? "~", b.tag ?? "~")).map((o) => h(
        "tr",
        { class: "clickable", onclick: () => pick(shapeHit("opening", o)) },
        h("td", {}, o.tag ?? h("span", { class: "err" }, "no tag")),
        h("td", { class: "num" }, o.width_mm),
        h("td", {}, o.spaces.map(spaceName).join(" ↔ ") || h("span", { class: "err" }, "?")),
        h("td", { class: "notes" }, o.notes.join(" ")),
      )), { num: ["Width"] })),
    ),
  ];
}

export function scalePanel(entry, ex, view) {
  const sc = ex.scale;
  const choice = entry.scale?.source || "auto";
  const set = async (scale) => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { scale });
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  const typed = h("input", { placeholder: "100", inputmode: "decimal", style: "width:80px" });
  const known = h("input", { placeholder: "mm", inputmode: "decimal", style: "width:90px" });
  const fromTyped = () => {
    const ratio = Number(typed.value.replace(/^\s*1\s*:\s*/, ""));
    if (!(ratio > 0)) return toast("Enter the scale, e.g. 100 for 1:100.");
    set({ source: "ratio", ratio });
  };
  const fromLine = () => {
    const d = view.measured();
    if (!d) return toast("Tick “measure” under the drawing and click the two ends of a dimension line first.");
    const mm = Number(known.value);
    if (!(mm > 0)) return toast("Enter the real length of the measured line, in mm.");
    set({ source: "points", paper_pt: d, real_mm: mm });
  };
  const from = { dimensions: "read from the dimension text", units: "from the units the DXF states", manual: "set by hand" }[sc.source];
  return panel(
    "Scale",
    h(
      "p",
      { class: sc.ratio ? "notes" : "err" },
      sc.ratio ? `1:${+sc.ratio.toFixed(2)}, ${from}. ` : "Not calibrated. ",
      sc.note,
      sc.stated.length ? ` Stated on the sheet: ${sc.stated.join(", ")}.` : "",
    ),
    h("p", { class: "hint" }, "Walls, rooms and openings are read at this scale. If it is wrong, set it here and the page is read again. The dimension text is still checked against it."),
    h("div", { class: "row" }, field("Scale 1 :", typed), h("button", { class: "small", onclick: fromTyped }, "Use this scale")),
    h("div", { class: "row" }, field("Measured line is", known), h("button", { class: "small", onclick: fromLine }, "Set from the measured line")),
    h(
      "div",
      { class: "row", style: "margin-top:6px" },
      entry.known_ratio && choice !== "dimensions" ? h("button", { class: "small", onclick: () => set({ source: "dimensions" }) }, "Use the dimension text, not the DXF units") : null,
      choice !== "auto" ? h("button", { class: "small", onclick: () => set({ source: "auto" }) }, entry.known_ratio ? "Back to the DXF units" : "Back to the dimension text") : null,
    ),
  );
}

export function regionPanel(entry, ex, view) {
  const k = ex.scale.mm_per_pt;
  const size = (b) => (k ? ` (≈ ${Math.round((b[2] - b[0]) * k)} × ${Math.round((b[3] - b[1]) * k)} mm)` : "");
  const status = h("div");
  const read = async (region) => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { region });
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  const draw = () => {
    const drawn = view.cropped();
    setChildren(
      status,
      h("p", { class: "notes" }, ex.region ? `Reading a region of the page${size(ex.region)}; the schedule and title block come from the whole page.` : "Reading the whole page."),
      drawn ? h("p", { class: "warn" }, `New region drawn${size(drawn)}: read it to use it.`) : null,
      h(
        "div",
        { class: "row" },
        drawn ? h("button", { class: "primary", onclick: () => read(drawn) }, "Read this region") : null,
        ex.region ? h("button", { class: "small", onclick: () => read([]) }, "Read the whole page") : null,
        h("button", { class: "small", onclick: copy }, "Copy this drawing for another plan"),
      ),
    );
  };
  const copy = async () => {
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/copy`));
      await loadProject(state.pid);
      go("drawings", r.entry.id);
    } catch (e) {
      toastError(e.message);
    }
  };
  view.onCrop(draw);
  draw();
  return panel(
    "Plan region",
    h("p", { class: "hint" }, "A sheet with several plans: tick “crop” under the drawing and click two opposite corners around one plan (with its dimensions), then read that region. Tags, room labels, the scale and the walls are read inside it; the door/window schedule and the title block are read from the whole sheet, wherever they are. Boundary lines are dropped when the region changes. For the next plan on the sheet, copy this drawing and crop the copy to it."),
    status,
  );
}

export function boundaryPanel(entry, ex, view, lines) {
  const k = ex.scale.mm_per_pt;
  const stored = JSON.stringify(entry.boundaries || []);
  const list = h("div");
  const draw = () => {
    const changed = JSON.stringify(lines) !== stored;
    setChildren(
      list,
      lines.length
        ? table(["Line", "Length", ""], lines.map((l, i) => h(
            "tr",
            { class: "clickable", onclick: () => view.highlight([[Math.min(l[0], l[2]), Math.min(l[1], l[3]), Math.max(l[0], l[2]), Math.max(l[1], l[3])]]) },
            h("td", {}, `${i + 1}`),
            h("td", { class: "num" }, k ? `≈ ${Math.round((Math.abs(l[2] - l[0]) + Math.abs(l[3] - l[1])) * k)} mm` : ""),
            h("td", {}, h("button", { class: "small", onclick: (e) => { e.stopPropagation(); lines.splice(i, 1); view.showLines(); draw(); } }, "Remove")),
          )), { num: ["Length"] })
        : h("p", { class: "muted" }, "No boundary lines."),
      changed ? h("p", { class: "warn" }, "Changed: read again to use these lines.") : null,
    );
  };
  view.onLines(draw);
  draw();
  const reread = async () => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { boundaries: lines });
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  return panel(
    "Boundary lines",
    h("p", { class: "hint" }, "Where a space has no wall on one side (a corridor open to a courtyard, an entrance with no door), nothing on the drawing closes it. Tick “boundary” under the drawing and click the two ends of the open side; a line clicked a little short of a wall is taken to the wall (up to 600 mm). Read again: the space is found, open on that side, and no wall finish is measured along it. The line is kept with this drawing."),
    list,
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: reread }, "Read again with these boundaries")),
  );
}

export function layerPanel(entry, ex) {
  const roles = state.info.layer_roles;
  const chosen = { ...ex.layer_profile };
  const marks = {};
  const rows = h("tbody");
  const draw = () => rows.replaceChildren(...Object.keys(chosen).sort().map((layer) => h(
    "tr",
    {},
    h("td", {}, layer),
    h("td", {}, h("select", { onchange: (e) => { chosen[layer] = e.target.value; marks[layer] = "changed"; draw(); } }, roles.map((r) => h("option", { value: r, selected: r === chosen[layer] }, r)))),
    h("td", { class: "prov" }, marks[layer] || ""),
  )));
  draw();
  const reread = async () => {
    try {
      await api("POST", projectUrl(`/drawings/${entry.id}/read`), { profile: chosen });
      await loadProject(state.pid);
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  const suggest = async (e) => {
    e.target.disabled = true;
    try {
      const r = await api("POST", projectUrl(`/drawings/${entry.id}/ai/layers`));
      for (const sug of r.suggestions) {
        if (sug.role !== chosen[sug.layer]) {
          chosen[sug.layer] = sug.role;
          marks[sug.layer] = "AI suggestion";
        }
      }
      draw();
      if (!r.suggestions.length) toast("No suggestions came back.");
    } catch (err) {
      toastError(err.message);
    } finally {
      e.target.disabled = false;
    }
  };
  return h(
    "details",
    { class: "panel", open: !ex.geometry && Object.keys(chosen).length ? true : null },
    h("summary", {}, `Layers (${Object.keys(chosen).length}): what each holds`),
    h("p", { class: "hint" }, "Walls and rooms are read from the layers marked wall (and column). Lines on layers marked edge (the outline of a cut-out, courtyard or void) close a space without being a wall: that side of the space is open, so no wall finish is measured on it. Roles are guessed from the layer names; correct them and read again. AI suggestions send the layer names only."),
    ex.unlayered && Object.keys(chosen).length ? h("p", { class: "notes" }, "This PDF has no CAD layers. The “(no layer)” groups were made by the reader from how the lines are drawn: wall faces are heavy lines in parallel pairs, door swings open arcs, windows thin lines in wall gaps, and dashed, thin and unpaired heavy lines are set aside. Give a group another role if it is wrong.") : null,
    Object.keys(chosen).length
      ? h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Layer"), h("th", {}, "Role"), h("th"))), rows)
      : h("p", { class: "muted" }, ex.unlayered ? "The PDF has no layers. Set the scale: the reader then sorts its lines by pen, dash pattern and shape into groups that can be given roles here. Or export it from CAD with layers." : "The PDF has no layers: export it from CAD with layers (PDF/A off, layers on)."),
    h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: reread }, "Read again with these roles"), h("button", { onclick: suggest, disabled: Boolean(aiBlocked()), title: aiBlocked()?.textContent ?? null }, "Suggest roles (AI)")),
  );
}

export function groupBy(list, key) {
  const map = new Map();
  for (const item of list) {
    const k = key(item);
    if (!map.has(k)) map.set(k, []);
    map.get(k).push(item);
  }
  return map;
}
