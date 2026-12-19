// The drawing itself: the page, the shapes read on it and the tools that draw on it.

import { projectUrl } from "./api.js";
import { h, s } from "./dom.js";
import { shapeHit, SPACE_KINDS } from "./drawings.js";
import { state } from "./state.js";

export function viewer(ex, opts = {}) {
  const drawingId = opts.drawingId || state.drawingId;
  const lines = opts.lines ?? null;
  const onPick = opts.onPick || null;
  const onDrawn = opts.onDrawn || (() => {});
  const onOcr = opts.onOcr || null;
  const W = ex.width_pt;
  const H = ex.height_pt;
  const g = ex.geometry;
  const st = ex.structure;
  const isStruct = ex.kind === "structural";
  const rect = (b, cls, pad = 1.5, tip = null) => s("rect", { x: b[0] - pad, y: b[1] - pad, width: b[2] - b[0] + 2 * pad, height: b[3] - b[1] + 2 * pad, class: cls }, tip ? s("title", {}, tip) : null);
  const points = (ps) => ps.map((p) => p.join(",")).join(" ");
  const layers = {};
  if (g) {
    const kindClass = { not_room: " notroom", open: " opensky" };
    layers.spaces = s("g", {}, g.spaces.map((sp) => s("polygon", { points: points(sp.polygon), class: `ov-space${sp.name ? "" : " unnamed"}${kindClass[sp.kind] || ""}` }, s("title", {}, `${sp.name ?? "no label"} · ${sp.length_mm} × ${sp.breadth_mm} · ${sp.area_m2.toFixed(3)} m²${sp.kind && sp.kind !== "room" ? ` · ${SPACE_KINDS[sp.kind]}` : ""}`))));
    // A plan read turned (geometry.turn_deg): walls and openings are drawn by their outline.
    const shape = (x, cls, pad, tip) => (x.outline ? s("polygon", { points: points(x.outline), class: cls }, s("title", {}, tip)) : rect(x.bbox, cls, pad, tip));
    layers.walls = s("g", {}, g.walls.map((w) => shape(w, "ov-wall", 0, `${w.description} · ${w.length_mm} × ${w.thickness_mm}`)));
    layers.openings = s("g", {}, g.openings.map((o) => shape(o, o.tag ? "ov-opening" : "ov-opening untagged", 0.5, `${o.tag ?? "no tag"} · ${o.width_mm}`)));
    if (g.external?.length) layers.exterior = s("g", {}, g.external.map((x) => s("polyline", { points: points(x.ring), class: "ov-exterior" }, s("title", {}, `${x.kind === "outside" ? "outside faces" : `faces round ${x.around}`} · ${x.length_mm} mm along walls · ${x.openings.length} opening(s)`))));
    if (g.unexplained_gaps.length) layers.gaps = s("g", {}, g.unexplained_gaps.map((b) => rect(b, "ov-gap", 2, "gap in one wall face")));
    if (g.open_areas?.length) layers.open = s("g", {}, g.open_areas.map((b) => rect(b, "ov-open", 0, "open area: closed only by edge or boundary lines, not a room")));
  }
  if (st) {
    if (st.slabs?.length) {
      layers.slabs = s("g", {}, [
        ...st.slabs.map((sl) => rect(sl.bbox, sl.tag ? "ov-slab" : "ov-slab untagged", 0, `Slab ${sl.id} · ${sl.tag ?? "no mark"} · ${sl.length_mm} × ${sl.breadth_mm}`)),
        ...st.slabs.flatMap((sl) => (sl.openings || []).map((o) => rect(o.bbox, "ov-slab-opening", 0, `${o.description} · ${o.length_mm} × ${o.breadth_mm}`))),
      ]);
    }
    if (st.footings?.length) layers.footings = s("g", {}, st.footings.map((f) => rect(f.bbox, f.tag ? "ov-footing" : "ov-footing untagged", 0, `Footing ${f.id} · ${f.tag ?? "no mark"} · ${f.length_mm} × ${f.breadth_mm}`)));
    if (st.beams?.length) {
      layers.beams = s("g", {}, st.beams.map((b) => (b.centreline
        ? s("line", { x1: b.bbox[0], y1: b.bbox[1], x2: b.bbox[2], y2: b.bbox[3], class: b.tag ? "ov-beam-line" : "ov-beam-line untagged" }, s("title", {}, `Beam ${b.id} · ${b.tag ?? "no mark"} · L ${b.length_mm}`))
        : rect(b.bbox, b.tag ? "ov-beam" : "ov-beam untagged", 0, `Beam ${b.id} · ${b.tag ?? "no mark"} · ${b.length_mm} × ${b.width_mm}`))));
    }
    if (st.columns?.length) layers.columns = s("g", {}, st.columns.map((c) => rect(c.bbox, `ov-column${c.tag ? "" : " untagged"}${c.on_wall_layer ? " wall-col" : ""}`, 0, `Column ${c.id} · ${c.tag ?? "no mark"} · ${c.diameter_mm ? `${c.diameter_mm} dia` : `${c.width_mm} × ${c.depth_mm}`}`)));
  }
  if (ex.elevation) {
    const el = ex.elevation;
    if (el.steps?.length) layers["elevation bays"] = s("g", {}, el.steps.map((st) => rect(st.bbox, "ov-elev-bay", 0, `${st.description}: ${st.length_mm} × ${st.height_mm} mm`)));
    if (el.gables?.length) layers["elevation gables"] = s("g", {}, el.gables.map((gb) => s("polygon", { points: points(gb.polygon), class: "ov-elev-gable" }, s("title", {}, `${gb.description}: base ${gb.base_mm} × rise ${gb.height_mm} mm`))));
    if (el.datums?.length) layers.datums = s("g", {}, el.datums.map((d) => rect(d.bbox, "ov-elev-datum", 2, `${d.label}: ${d.height_mm} mm`)));
  }
  const drawnLines = s("g");
  if (lines) layers.boundaries = drawnLines;
  const showLines = () => drawnLines.replaceChildren(...lines.map((l, i) => s("line", { x1: l[0], y1: l[1], x2: l[2], y2: l[3], class: "ov-boundary" }, s("title", {}, `boundary line ${i + 1}`))));
  if (lines) showLines();
  if (ex.region) layers.region = s("g", {}, rect(ex.region, "ov-region", 0, "the plan region read"));
  if (ex.stroke_text?.length) layers["text as lines"] = s("g", {}, ex.stroke_text.map((t) => rect(t.bbox, t.text ? "ov-stroke" : "ov-stroke unread", 1, t.text ? `text drawn as lines, read by local OCR: ${t.text}` : "text drawn as lines, not read")));
  const allScheds = [...ex.schedules, ...(ex.structural_schedules || [])];
  if (allScheds.length) layers.schedule = s("g", {}, allScheds.map((sc) => rect(sc.bbox, "ov-schedule", 4)));
  if (ex.tags.length) layers.tags = s("g", {}, ex.tags.map((t) => rect(t.bbox, t.in_schedule ? "ov-tag" : "ov-tag unknown")));
  if (ex.rooms.length) layers.labels = s("g", {}, ex.rooms.map((r) => rect(r.bbox, r.name ? "ov-room" : "ov-room unnamed")));
  const chosen = s("g");
  const drawn = s("g");
  const hi = s("g");
  const measure = s("g");
  const svg = s(
    "svg",
    { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "xMidYMid meet" },
    drawingId ? s("image", { href: `${projectUrl(`/drawings/${encodeURIComponent(drawingId)}/page.png`)}`, x: 0, y: 0, width: W, height: H }) : null,
    Object.values(layers),
    chosen,
    drawn,
    hi,
    measure,
  );
  // A cropped drawing opens on its region; while editing, the view stays where it was.
  const home = () => {
    if (!ex.region) return { x: 0, y: 0, w: W, h: H };
    const [x0, y0, x1, y1] = ex.region;
    const pad = Math.max(10, (x1 - x0) * 0.05, (y1 - y0) * 0.05);
    return { x: x0 - pad, y: y0 - pad, w: x1 - x0 + 2 * pad, h: y1 - y0 + 2 * pad };
  };
  let vb = (drawingId && state.viewBoxes[drawingId]) || home();
  const setVb = () => {
    svg.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
    if (drawingId) state.viewBoxes[drawingId] = vb;
  };
  setVb();
  const toSvg = (e) => {
    const p = svg.createSVGPoint();
    p.x = e.clientX;
    p.y = e.clientY;
    return p.matrixTransform(svg.getScreenCTM().inverse());
  };

  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const p = toSvg(e);
    const k = e.deltaY < 0 ? 0.8 : 1.25;
    const w = Math.min(Math.max(vb.w * k, W / 200), W * 2);
    const f = w / vb.w;
    vb = { x: p.x - (p.x - vb.x) * f, y: p.y - (p.y - vb.y) * f, w, h: vb.h * f };
    setVb();
  }, { passive: false });

  // What is under a click: an opening, else a wall, else the smallest space, else an outline.
  const inBox = (b, p, pad) => p.x >= b[0] - pad && p.x <= b[2] + pad && p.y >= b[1] - pad && p.y <= b[3] + pad;
  const inPolygon = (poly, p) => {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi, yi] = poly[i];
      const [xj, yj] = poly[j];
      if (yi > p.y !== yj > p.y && p.x < ((xj - xi) * (p.y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  };
  const nearRing = (ring, p, pad) => ring.some(([x0, y0], i) => {
    const [x1, y1] = ring[(i + 1) % ring.length];
    return p.x >= Math.min(x0, x1) - pad && p.x <= Math.max(x0, x1) + pad && p.y >= Math.min(y0, y1) - pad && p.y <= Math.max(y0, y1) + pad;
  });
  const hitAt = (p) => {
    const pad = Math.max(1, vb.w / 400);
    const at = [p.x, p.y].map((v) => Math.round(v * 100) / 100);
    const dist = (b) => Math.hypot((b[0] + b[2]) / 2 - p.x, (b[1] + b[3]) / 2 - p.y);
    if (st) {
      const col = (st.columns || []).filter((c) => inBox(c.bbox, p, pad)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
      if (col) return shapeHit("column", col);
      const beam = (st.beams || []).filter((b) => inBox(b.bbox, p, Math.max(pad, 2.5))).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
      if (beam) return shapeHit("beam", beam);
      const foot = (st.footings || []).filter((f) => inBox(f.bbox, p, pad)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
      if (foot) return shapeHit("footing", foot);
      const slab = (st.slabs || []).filter((sl) => inBox(sl.bbox, p, 0)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
      if (slab) return shapeHit("slab", slab);
      return null;
    }
    if (ex.elevation) {
      const el = ex.elevation;
      const gb = (el.gables || []).filter((x) => inPolygon(x.polygon, p))[0];
      if (gb) return shapeHit("elev_gable", gb);
      const bay = (el.steps || []).filter((x) => inBox(x.bbox, p, pad))[0];
      if (bay) return shapeHit("elev_bay", bay);
      return null;
    }
    if (!g) return null;
    const op = g.openings.filter((o) => inBox(o.bbox, p, pad)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
    if (op) return shapeHit("opening", op);
    const wall = g.walls.filter((w) => inBox(w.bbox, p, 0)).sort((a, b) => dist(a.bbox) - dist(b.bbox))[0];
    if (wall) return shapeHit("wall", wall);
    const space = g.spaces.filter((sp) => inPolygon(sp.polygon, p)).sort((a, b) => a.area_m2 - b.area_m2)[0];
    if (space) return shapeHit("space", space, at);
    const outline = (g.external || []).find((x) => nearRing(x.ring, p, pad));
    return outline ? shapeHit("face", outline) : null;
  };

  let drag = null;
  let tool = null; // measure, boundary, crop and the draw tools: two clicks each
  let start = null;
  let measured = null;
  let cropped = null; // a region drawn with the crop tool, not yet read
  let onCrop = () => {};
  const readout = h("div", { class: "readout" }, onPick && (g || st) ? "Scroll to zoom, drag to pan, click a shape to select it (shift-click for more)." : "Scroll to zoom, drag to pan; hover a shape for its size.");
  const mm = (d) => (ex.scale.mm_per_pt ? `≈ ${Math.round(d * ex.scale.mm_per_pt)} mm` : "scale not set");
  const round = (v) => Math.round(v * 100) / 100;
  const drawTools = isStruct
    ? { "draw footing": "footing", "draw column": "column", "draw beam": "beam" }
    : { "draw wall": "wall", "draw opening": "opening", "draw room": "room" };
  svg.addEventListener("pointerdown", (e) => {
    if (tool === "crop" || tool === "ocr" || tool === "draw room" || tool === "draw footing" || tool === "draw column") {
      const p = toSvg(e);
      const cls = tool === "crop" || tool === "ocr" ? "ov-crop" : "ov-drawn";
      if (!start) {
        start = p;
        measure.replaceChildren(s("circle", { cx: p.x, cy: p.y, r: 2, class: cls }));
        readout.textContent = tool === "crop" ? "Now click the opposite corner of the plan." : tool === "ocr" ? "Now click the opposite corner of the text region." : "Now click the opposite corner.";
      } else {
        const box = [Math.min(start.x, p.x), Math.min(start.y, p.y), Math.max(start.x, p.x), Math.max(start.y, p.y)].map(round);
        measure.replaceChildren();
        start = null;
        if (tool === "crop") {
          cropped = box;
          measure.replaceChildren(rect(box, "ov-crop", 0));
          readout.textContent = "Region drawn. Read it under Plan region.";
          onCrop();
        } else if (tool === "ocr") {
          measure.replaceChildren(rect(box, "ov-crop", 0));
          readout.textContent = "Reading crop locally with OCR…";
          if (onOcr) onOcr(box);
        } else {
          drawn.replaceChildren(rect(box, "ov-drawn", 0));
          readout.textContent = `${drawTools[tool]} drawn (${mm(box[2] - box[0])} × ${mm(box[3] - box[1])}). Add it in the panel.`;
          onDrawn(drawTools[tool], box);
        }
      }
      return;
    }
    if (tool === "boundary" || tool === "draw wall" || tool === "draw opening" || tool === "draw beam") {
      const p = toSvg(e);
      const cls = tool === "boundary" ? "ov-boundary" : "ov-drawn";
      if (!start) {
        start = p;
        measure.replaceChildren(s("circle", { cx: p.x, cy: p.y, r: 2, class: cls }));
        readout.textContent = tool === "boundary" ? "Now click the other end of the open side." : "Now click the other end.";
      } else {
        const across = Math.abs(p.x - start.x) >= Math.abs(p.y - start.y);
        const line = (across ? [start.x, start.y, p.x, start.y] : [start.x, start.y, start.x, p.y]).map(round);
        measure.replaceChildren();
        start = null;
        const length = Math.abs(line[2] - line[0]) + Math.abs(line[3] - line[1]);
        if (tool === "boundary") {
          lines.push(line);
          showLines();
          onLines();
          readout.textContent = `Boundary line ${lines.length} drawn (${mm(length)}). Read again under Boundary lines to use it.`;
        } else {
          drawn.replaceChildren(s("line", { x1: line[0], y1: line[1], x2: line[2], y2: line[3], class: "ov-drawn" }));
          readout.textContent = `${drawTools[tool]} drawn (${mm(length)}). Add it in the panel.`;
          onDrawn(drawTools[tool], line);
        }
      }
      return;
    }
    if (tool === "measure") {
      const p = toSvg(e);
      if (!start) {
        start = p;
        measure.replaceChildren();
      } else {
        const d = Math.hypot(p.x - start.x, p.y - start.y);
        measured = d;
        measure.replaceChildren(s("line", { x1: start.x, y1: start.y, x2: p.x, y2: p.y, class: "ov-measure" }));
        readout.textContent = ex.scale.mm_per_pt
          ? `Distance ≈ ${Math.round(d * ex.scale.mm_per_pt)} mm at 1:${+ex.scale.ratio.toFixed(2)} (check against a dimension; a wrong scale can be set from this line under Scale).`
          : "Scale not calibrated: enter this line's real length under Scale to set it.";
        start = null;
      }
      return;
    }
    drag = { x: e.clientX, y: e.clientY, vb: { ...vb }, moved: false };
    svg.setPointerCapture(e.pointerId);
  });
  svg.addEventListener("pointermove", (e) => {
    if (!drag) return;
    if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 4) drag.moved = true;
    // With "meet", one screen pixel spans the larger of the two axis ratios.
    const ratio = Math.max(drag.vb.w / svg.clientWidth, drag.vb.h / svg.clientHeight);
    vb = { ...drag.vb, x: drag.vb.x - (e.clientX - drag.x) * ratio, y: drag.vb.y - (e.clientY - drag.y) * ratio };
    setVb();
  });
  svg.addEventListener("pointerup", (e) => {
    // A click that did not pan picks what is under it.
    if (drag && !drag.moved && onPick) onPick(hitAt(toSvg(e)), e.shiftKey || e.ctrlKey || e.metaKey);
    drag = null;
  });

  const toggles = Object.entries(layers).map(([name, layer]) =>
    h("label", {}, h("input", { type: "checkbox", checked: true, onchange: (e) => (layer.style.display = e.target.checked ? "" : "none") }), ` ${name}`),
  );
  const hints = {
    measure: "Click two points to measure.",
    boundary: "Click the two ends of an open side (a line clicked a little short of a wall is taken to it).",
    crop: "Click two opposite corners around one plan.",
    ocr: "Click two opposite corners around text, a room label, or a schedule crop to run local OCR.",
    "draw wall": "Click the two ends of the wall's centre line (an end a little short of a wall is taken to it).",
    "draw opening": "Click the two jambs of the opening, along its wall.",
    "draw room": "Click two opposite corners of the room.",
    "draw footing": "Click two opposite corners of the footing.",
    "draw column": "Click two opposite corners of the column.",
    "draw beam": "Click the two ends of the beam.",
  };
  const tools = {};
  const toolToggle = (name) => {
    tools[name] = h("input", { type: "checkbox", onchange: (e) => {
      tool = e.target.checked ? name : null;
      for (const [other, box] of Object.entries(tools)) if (other !== name) box.checked = false;
      start = null;
      measure.replaceChildren(...(cropped && tool === "crop" ? [rect(cropped, "ov-crop", 0)] : []));
      svg.classList.toggle("measuring", tool !== null);
      readout.textContent = hints[tool] || "Scroll to zoom, drag to pan.";
    } });
    return h("label", {}, tools[name], ` ${name}`);
  };
  const reset = h("button", { class: "small", onclick: () => { vb = home(); setVb(); hi.replaceChildren(); } }, "Fit");
  const whole = ex.region ? h("button", { class: "small", onclick: () => { vb = { x: 0, y: 0, w: W, h: H }; setVb(); } }, "Whole page") : null;

  let onLines = () => {};
  // Draw tools: on what was read (walls and rooms, or structure), or on a calibrated scan, where
  // everything is traced by hand. A vector page that read nothing would keep the shapes drawn
  // but never apply them (its wall layers need roles first).
  const canDraw = onPick && (g || st || (ex.is_raster && ex.scale.mm_per_pt && ex.kind !== "elevation"));
  const el = h(
    "div",
    { class: "viewer" },
    svg,
    h("div", { class: "toolbar" }, toggles, toolToggle("measure"), lines && g ? toolToggle("boundary") : null, toolToggle("crop"), onOcr ? toolToggle("ocr") : null, canDraw ? Object.keys(drawTools).map(toolToggle) : null, reset, whole),
    readout,
  );
  return {
    el,
    measured: () => measured,
    cropped: () => cropped,
    // The region panel offers to read a region when one is drawn.
    onCrop(fn) {
      onCrop = fn;
    },
    // The boundary panel redraws its list when a line is drawn, and the viewer when one goes.
    onLines(fn) {
      onLines = fn;
    },
    showLines,
    clearDrawn() {
      drawn.replaceChildren();
    },
    // The shapes picked: outlined on the drawing.
    select(hits) {
      chosen.replaceChildren(...hits.map((x) => (
        x.kind === "space"
          ? s("polygon", { points: points(x.shape.polygon), class: "ov-selected" })
          : x.kind === "face"
            ? s("polyline", { points: points(x.shape.ring), class: "ov-selected line" })
            : x.kind === "beam" && x.shape.centreline
              ? s("line", { x1: x.bbox[0], y1: x.bbox[1], x2: x.bbox[2], y2: x.bbox[3], class: "ov-selected line" })
              : rect(x.bbox, "ov-selected", 1)
      )));
    },
    highlight(boxes) {
      if (!boxes.length) return;
      hi.replaceChildren(...boxes.map((b) => rect(b, "ov-highlight", 4)));
      const x0 = Math.min(...boxes.map((b) => b[0]));
      const y0 = Math.min(...boxes.map((b) => b[1]));
      const x1 = Math.max(...boxes.map((b) => b[2]));
      const y1 = Math.max(...boxes.map((b) => b[3]));
      const pad = Math.max(40, (x1 - x0) * 0.25, (y1 - y0) * 0.25);
      vb = { x: x0 - pad, y: y0 - pad, w: x1 - x0 + 2 * pad, h: y1 - y0 + 2 * pad };
      setVb();
    },
  };
}
