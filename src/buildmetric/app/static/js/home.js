// Home: how it works, the sample data, projects and estimates.

import { allowed, api, signInRequired } from "./api.js";
import { field, h, panel } from "./dom.js";
import { toastError } from "./messages.js";
import { state } from "./state.js";

export async function viewHome() {
  const [projects, estimates, consultants] = await Promise.all([api("GET", "/api/projects"), api("GET", "/api/estimates"), api("GET", "/api/memory")]);
  const name = h("input", { placeholder: "e.g. Hostel block, Phase 2" });
  const building = h("input", { placeholder: "optional" });
  const create = async () => {
    try {
      const meta = await api("POST", "/api/projects", { name: name.value, building: building.value || null });
      location.hash = `#/p/${encodeURIComponent(meta.id)}/assistant`;
    } catch (e) {
      toastError(e.message);
    }
  };
  const empty = !projects.length && !estimates.length;
  return [
    howItWorks(empty),
    allowed("project.create")
      ? panel(
          "New project",
          h("p", { class: "hint" }, `Upload the floor plans (PDF exported from CAD, or DXF), check what was read, fill in what the drawing does not say, then run the takeoff.${signInRequired() ? " You and the owners can open the projects you create." : ""}`),
          h("p", { class: "hint", "data-kept": state.info?.kept || "" }, whereKept()),
          h("div", { class: "row" }, field("Name of work", name), field("Building", building), h("button", { class: "primary", onclick: create }, "Create")),
        )
      : null,
    samplePanel(),
    panel(
      "Projects",
      projects.length
        ? h("div", { class: "cards" }, projects.map((p) => h("div", { class: "card", onclick: () => (location.hash = `#/p/${encodeURIComponent(p.id)}/project`) }, h("strong", {}, p.name), h("div", { class: "when" }, `Updated ${new Date(p.updated).toLocaleString()} · ${p.drawings.length} drawing(s)`))))
        : h("p", { class: "muted", "data-empty": "projects" }, allowed("project.create")
          ? "No projects yet: name the work under New project to start one, or press Load sample project above to see one measured."
          : signInRequired() && !allowed("users") ? "No projects yet: an owner gives you the projects you may open." : "No projects yet."),
    ),
    allowed("estimate.create") ? newEstimatePanel(projects) : null,
    panel(
      "Estimates",
      estimates.length
        ? h("div", { class: "cards" }, estimates.map((e) => h("div", { class: "card", onclick: () => (location.hash = `#/e/${encodeURIComponent(e.id)}/blocks`) }, h("strong", {}, e.name), h("div", { class: "when" }, `Updated ${new Date(e.updated).toLocaleString()} · ${e.blocks} block(s)`))))
        : h("p", { class: "muted", "data-empty": "estimates" }, allowed("estimate.create")
          ? "No estimates yet: an estimate adds up projects as its blocks. Start one under New estimate, or press Load sample estimate to see three sample blocks priced."
          : "No estimates yet."),
    ),
    panel(
      "Consultant memory",
      h("p", { class: "hint" }, "What people remembered from checked projects of a design consultant (or a client): door and window types, room finishes and heights, level heights, BOQ items' calculators, layer roles and values of the general notes. On the next project of the same consultant it is proposed on the Prepare tab, by BuildMetric's own code: nothing is sent, and nothing changes until you accept it."),
      consultants.length
        ? h("div", { class: "cards" }, consultants.map((c) => h("div", { class: "card", "data-consultant": c.id, onclick: () => (location.hash = `#/memory/${encodeURIComponent(c.id)}`) }, h("strong", {}, c.name), h("div", { class: "when" }, c.broken ? "Cannot be read (edited by hand)" : `${c.conventions} convention(s) from ${c.projects} project(s)`))))
        : h("p", { class: "muted" }, "Nothing remembered yet: on a checked project's Prepare tab, open \"Remember from this project\"."),
    ),
  ];
}

// Where the projects are kept, and what of them leaves: said as it is on this server.
function whereKept() {
  const kept = state.info?.kept === "hosted"
    ? "Projects are kept in this server's database and file storage."
    : signInRequired()
      ? "Projects are kept on the computer that runs BuildMetric."
      : "Projects are kept on this computer.";
  return state.info?.ai_enabled
    ? `${kept} The AI is off for each project until ${signInRequired() ? "an owner allows" : "you allow"} it there; from then on, parts of its drawings, notes and BOQ descriptions are sent to Google's Gemini when someone presses an AI button, and at no other time.`
    : `${kept} The AI is turned off here: nothing is sent to it.`;
}

// The four steps of a takeoff, on the home page: shown open while there is nothing yet, folded
// away once there is.
const HOW_IT_WORKS = [
  ["Drawings", "Upload a floor plan (a PDF exported from CAD, a DXF or a DWG), check what was read (rooms, walls, doors and windows) and apply it to its level."],
  ["Model", "Fill in what the drawing does not say: the level heights, the room finishes, and the BOQ items with the calculator that measures each."],
  ["Takeoff and Check", "Run the takeoff: every quantity has its measurement lines and their source on the drawing. The Check tab lists what must be fixed and what to look at before issue."],
  ["Verify and export", "A reviewer verifies the lines and the engineer-in-charge confirms the rule set; until both are done, the Excel workbook prints as a DRAFT."],
];

function howItWorks(open) {
  const steps = h("ol", { class: "howto-steps" }, HOW_IT_WORKS.map(([title, text]) => h("li", {}, h("strong", {}, title), h("span", {}, text))));
  if (open) return h("section", { class: "panel howto", "data-howto": "open" }, h("h2", {}, "How it works"), steps);
  return h("details", { class: "panel howto", "data-howto": "folded" }, h("summary", {}, "How it works"), steps);
}

// The samples (synthetic data packaged with BuildMetric), made fresh on each click by the
// server: a project already read from its plan and completed, and a priced estimate of three
// blocks. Nothing in them is verified or confirmed for you.
function samplePanel() {
  const project = allowed("project.create");
  const estimate = allowed("estimate.create");
  if (!project && !estimate) return null;
  const status = h("span", { class: "muted", role: "status" });
  const buttons = [];
  const load = (path, open) => async () => {
    for (const b of buttons) b.disabled = true;
    status.textContent = "Making the sample…";
    try {
      location.hash = open(await api("POST", path));
    } catch (e) {
      status.textContent = e.message;
      for (const b of buttons) b.disabled = false;
    }
  };
  if (project) buttons.push(h("button", { onclick: load("/api/samples/project", (m) => `#/p/${encodeURIComponent(m.id)}/takeoff`) }, "Load sample project"));
  if (estimate) buttons.push(h("button", { onclick: load("/api/samples/estimate", (r) => `#/e/${encodeURIComponent(r.meta.id)}/blocks`) }, "Load sample estimate"));
  return panel(
    "Sample data",
    h("p", { class: "hint" }, "Synthetic demonstration data, new on each click. The sample project is a one-storey block whose floor plan is read and applied, with its heights, finishes and BOQ items: Takeoff, Check and Export Excel… work at once. The sample estimate adds up three sample blocks under a priced agreement. Nothing is verified or confirmed for you, and nothing is sent anywhere."),
    h("div", { class: "row" }, ...buttons, status),
  );
}

// An estimate starts with its name of work and its first block: one of the projects above.
function newEstimatePanel(projects) {
  const work = h("input", { placeholder: "the whole work, all blocks" });
  const project = h("select", {}, h("option", { value: "" }, "—"), projects.map((p) => h("option", { value: p.id }, p.name)));
  const id = h("input", { placeholder: "A, B, HOSTEL…", style: "min-width:90px;width:120px" });
  const blockName = h("input", { placeholder: "as the abstract names it" });
  project.addEventListener("change", () => {
    const p = projects.find((x) => x.id === project.value);
    if (p && !blockName.value.trim()) blockName.value = p.name;
  });
  const errors = h("ul", { class: "issues err" });
  const create = async () => {
    errors.replaceChildren();
    const body = {
      info: { name_of_work: work.value.trim() },
      blocks: [{ id: id.value.trim(), name: blockName.value.trim(), project: project.value || null }],
    };
    try {
      const r = await api("POST", "/api/estimates", body);
      location.hash = `#/e/${encodeURIComponent(r.meta.id)}/blocks`;
    } catch (e) {
      errors.replaceChildren(...(e.detail?.problems || [e.message]).map((p) => h("li", {}, p)));
    }
  };
  return panel(
    "New estimate",
    h("p", { class: "hint" }, "An estimate adds up several blocks (buildings) under one agreement. Each block is one of the projects above, measured on its own by its own takeoff; the estimate adds up the blocks' item totals by BOQ number. Every block must be measured by the same rules. Add more blocks in the estimate's Blocks tab."),
    projects.length
      ? h("div", { class: "row" }, field("Name of work", work), field("First block: project", project), field("Block id", id), field("Block name", blockName), h("button", { class: "primary", onclick: create }, "Start the estimate"))
      : h("p", { class: "muted" }, "Create the projects first: one for each block."),
    errors,
  );
}
