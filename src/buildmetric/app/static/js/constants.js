// What the app offers: calculators, units, tabs and the stages that group them, and the line forms.

export const ROOM_CALCULATORS = ["flooring", "skirting", "dado", "wall_plaster", "wall_paint", "ceiling_plaster", "ceiling_paint"];
// Every calculator as a person chooses one, in groups, by the name the model file, the workbook and
// the API give it.
const CALCULATOR_GROUPS = {
  "Rooms": { flooring: "Flooring", skirting: "Skirting", dado: "Dado (wall tiles)", wall_plaster: "Wall plaster", wall_paint: "Wall paint", ceiling_plaster: "Ceiling plaster", ceiling_paint: "Ceiling paint" },
  "Outside faces": { external_plaster: "External plaster", external_paint: "External paint" },
  "Walls and openings": { brickwork: "Brickwork", openings: "Doors and windows" },
  "Footings": { excavation: "Excavation", footing_pcc: "Footing PCC bed", footing_concrete: "Footing concrete", footing_formwork: "Footing formwork" },
  "Frame": { column_concrete: "Column concrete", column_formwork: "Column formwork", beam_concrete: "Beam concrete", beam_formwork: "Beam formwork", slab_concrete: "Slab concrete", slab_formwork: "Slab formwork", lintel_concrete: "Lintel concrete", lintel_formwork: "Lintel formwork" },
  "Stairs, edges and height": { stair_concrete: "Stair concrete", stair_formwork: "Stair formwork", landing_formwork: "Landing formwork", edge_formwork: "Edge formwork", extra_height_formwork: "Extra-height formwork" },
  "Steel": { reinforcement: "Reinforcement" },
  "Other": { manual: "Typed lines (manual)", derived: "From other items", same_as: "Same as an item", not_measured: "Not measured yet" },
};
export const calculatorLabel = (c) => Object.values(CALCULATOR_GROUPS).map((g) => g[c]).find(Boolean) || String(c ?? "").replaceAll("_", " ");
export const calculatorOptions = Object.entries(CALCULATOR_GROUPS).map(([group, of]) => ({ group, options: Object.entries(of) }));
// Those that measure what opts in by a finish key: rooms and external faces.
export const FINISH_CALCULATORS = [...ROOM_CALCULATORS, "external_plaster", "external_paint"];
// Those whose Tags choose by type: door and window, footing or column types.
export const TAGGED_CALCULATORS = ["openings", "excavation", "footing_pcc", "footing_concrete", "footing_formwork", "column_concrete", "column_formwork", "lintel_concrete", "lintel_formwork"];
// A BOQ item nobody chose a calculator for yet: listed in the takeoff without a quantity, never 0.
export const isUnmapped = (item) => !item.calculator || item.calculator === "not_measured";
export const UNITS = ["Sqm", "Cum", "Rmt", "Nos", "Kg", "MT", "Quintal",
  "Set", "Pair", "Point", "Lot", "Job", "LS", "Litre", "Hour", "Day", "kWp", "1000 Nos"];
export const KINDS = ["door", "window", "ventilator", "glazing", "opening"];
export const TABS = ["assistant", "project", "drawings", "prepare", "levels", "rooms", "openings", "walls", "structure", "reinforcement", "boq", "takeoff", "check", "changes", "history"];

// The Assistant, then a project's tabs in four stages, in the order of the work, and More (as index.html lists them).
// Every tab keeps its own #/p/<id>/<tab> address; a stage's link opens the tab of it last open.
export const STAGES = {
  assistant: ["assistant"],
  drawings: ["drawings"],
  boq: ["boq", "prepare"],
  model: ["levels", "rooms", "openings", "walls", "structure", "reinforcement"],
  takeoff: ["takeoff", "check"],
  more: ["project", "changes", "history"],
};
export const stageOf = (tab) => Object.keys(STAGES).find((stage) => STAGES[stage].includes(tab)) || null;
export const ESTIMATE_TABS = ["blocks", "readiness", "agreement", "extra", "charges", "progress", "bill", "deviation", "materials", "abstract", "changes"];
export const ESTIMATE_TAB_LABELS = { blocks: "Blocks", readiness: "Readiness", agreement: "Agreement", extra: "Extra items", charges: "Charges", progress: "Progress", bill: "RA bill", deviation: "Deviation", materials: "Materials", abstract: "Abstract", changes: "Changes" };

// The lists whose entries stand on a level, and what one of them, and several, are called (the same
// as model/floors.py).
export const ON_LEVEL = {
  rooms: ["room", "rooms"],
  openings: ["opening", "openings"],
  walls: ["wall", "walls"],
  external_faces: ["outside face", "outside faces"],
  beams: ["ceiling beam", "ceiling beams"],
  footings: ["footing", "footings"],
  columns: ["column", "columns"],
  frame_beams: ["beam", "beams"],
  slabs: ["slab", "slabs"],
  staircases: ["staircase", "staircases"],
  extra_height_areas: ["extra-height area", "extra-height areas"],
  bar_groups: ["bar group", "bar groups"],
};

// How a line's quantity follows from its dimensions, for every form but Nos x L x B x H.
export const LINE_FORMS = {
  perimeter: "Nos × 2(L+B) × H",
  u_section: "Nos × L × (B+2H)",
  two_sides: "Nos × 2 × L × H",
  frustum: "Nos × (L+B) × H; L = A1+A2, B = √(A1·A2), H = h/3",
  circle_area: "Nos × π × L²/4 × H",
  circumference: "Nos × π × L × H",
};
