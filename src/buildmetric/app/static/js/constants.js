// What the app offers: calculators, units, tabs and the stages that group them, and the line forms.

export const ROOM_CALCULATORS = ["flooring", "skirting", "dado", "wall_plaster", "wall_paint", "ceiling_plaster", "ceiling_paint"];
export const CALCULATORS = [...ROOM_CALCULATORS, "external_plaster", "external_paint", "brickwork", "openings", "excavation", "footing_pcc", "footing_concrete", "footing_formwork", "column_concrete", "column_formwork", "beam_concrete", "beam_formwork", "slab_concrete", "slab_formwork", "lintel_concrete", "lintel_formwork", "stair_concrete", "stair_formwork", "landing_formwork", "edge_formwork", "extra_height_formwork", "reinforcement", "manual", "derived", "same_as", "not_measured"];
// A BOQ item nobody chose a calculator for yet: listed in the takeoff without a quantity, never 0.
export const isUnmapped = (item) => !item.calculator || item.calculator === "not_measured";
export const UNITS = ["Sqm", "Cum", "Rmt", "Nos", "Kg", "MT", "Quintal"];
export const KINDS = ["door", "window", "ventilator", "glazing", "opening"];
export const TABS = ["project", "drawings", "prepare", "levels", "rooms", "openings", "walls", "structure", "reinforcement", "boq", "takeoff", "check", "changes", "history"];

// A project's tabs in four stages, in the order of the work, and More (as index.html lists them).
// Every tab keeps its own #/p/<id>/<tab> address; a stage's link opens the tab of it last open.
export const STAGES = {
  drawings: ["drawings"],
  boq: ["boq", "prepare"],
  model: ["levels", "rooms", "openings", "walls", "structure", "reinforcement"],
  takeoff: ["takeoff", "check"],
  more: ["project", "changes", "history"],
};
export const stageOf = (tab) => Object.keys(STAGES).find((stage) => STAGES[stage].includes(tab)) || null;
export const ESTIMATE_TABS = ["blocks", "readiness", "agreement", "extra", "charges", "progress", "deviation", "materials", "abstract", "changes"];
export const ESTIMATE_TAB_LABELS = { blocks: "Blocks", readiness: "Readiness", agreement: "Agreement", extra: "Extra items", charges: "Charges", progress: "Progress", deviation: "Deviation", materials: "Materials", abstract: "Abstract", changes: "Changes" };

// How a line's quantity follows from its dimensions, for every form but Nos x L x B x H.
export const LINE_FORMS = {
  perimeter: "Nos × 2(L+B) × H",
  u_section: "Nos × L × (B+2H)",
  two_sides: "Nos × 2 × L × H",
  frustum: "Nos × (L+B) × H; L = A1+A2, B = √(A1·A2), H = h/3",
  circle_area: "Nos × π × L²/4 × H",
  circumference: "Nos × π × L × H",
};
