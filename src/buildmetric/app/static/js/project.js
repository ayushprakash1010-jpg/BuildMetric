// Project settings and the rule set; the levels and their heights.

import { allowed, api, projectUrl } from "./api.js";
import { field, fmt, h, panel, setChildren, table } from "./dom.js";
import { render } from "./layout.js";
import { ask, toastError } from "./messages.js";
import { changed, modelChanged, saveFirst, takeModel } from "./saving.js";
import { state } from "./state.js";
import { editTable, freeId, noteCol } from "./tables.js";

export function viewProject() {
  const m = state.model;
  m.project = m.project || {};
  const info = (key, label) =>
    field(label, h("input", { value: fmt(m.project[key]), onchange: (e) => { m.project[key] = e.target.value.trim() || null; changed(); } }));
  const rules = h(
    "select",
    { onchange: (e) => { m.ruleset = e.target.value; changed(); } },
    state.info.rulesets.map((r) => h("option", { value: r, selected: r === m.ruleset }, r)),
  );
  const upload = h("input", { type: "file", accept: ".yaml,.yml" });
  upload.addEventListener("change", async () => {
    const pid = state.pid;
    if (!upload.files.length || !(await ask("Replace the whole model with this file? The current model is kept in the history.", { yes: "Replace the model", danger: true }))) return;
    const form = new FormData();
    form.append("file", upload.files[0]);
    try {
      await saveFirst();
      const r = await api("POST", projectUrl("/model.yaml"), form, true);
      if (!(await takeModel(r, pid))) return;
      state.evidence = null;
      render();
    } catch (e) {
      toastError(e.message);
    }
  });
  return [
    panel(
      "Project",
      h("div", { class: "row" }, info("name_of_work", "Name of work"), info("building", "Building"), info("client", "Client"), info("agency", "Agency"), info("agreement_no", "Agreement no.")),
      h("div", { class: "row", style: "margin-top:12px" }, field("Measurement rule set", rules)),
      h("p", { class: "hint" }, "The rule set holds the measurement conventions (deductions, sills, rounding). See Measurement rules below to read and confirm them."),
    ),
    rulesetPanel(),
    panel(
      "Model file",
      h("p", { class: "hint" }, "The model is a YAML file you can keep, version and edit by hand. Earlier versions are in the History tab."),
      h("div", { class: "row" }, h("a", { class: "button", href: projectUrl("/model.yaml") }, "Download model.yaml"), field("Replace from file", upload)),
    ),
  ];
}

export function viewLevels() {
  const m = state.model;
  m.levels = m.levels || [];
  return panel(
    "Levels",
    h("p", { class: "hint" }, "Each floor (and the foundation) of the building, with the heights everything on it is measured by unless its own row says otherwise. Every room, wall, opening and column belongs to one level: applying a drawing adds its level here, without the heights a plan does not show."),
    editTable(m.levels, [
      { label: "Id", key: "id", required: true, width: 70 },
      { label: "Name", key: "name", required: true, width: 160 },
      { label: "Plaster height (mm)", key: "plaster_height_mm", type: "int", num: true, help: "Of the walls plastered and painted inside: floor to slab soffit" },
      { label: "Brick height (mm)", key: "brick_height_mm", type: "int", num: true, help: "Of the brickwork: floor to beam bottom" },
      { label: "External height (mm)", key: "external_height_mm", type: "int", num: true, dropEmpty: true, help: "Of the outside faces: floor to floor; for the top level, to the top of the parapet" },
      { label: "Storey height (mm)", key: "storey_height_mm", type: "int", num: true, dropEmpty: true, help: "Of the columns: floor to floor (a column's own height overrides it)" },
      noteCol,
    ], { newRow: () => ({ id: freeId("L", m.levels), name: null, plaster_height_mm: null, brick_height_mm: null }), addLabel: "Add level", focus: (l) => l.id, empty: "No level yet: add one for each floor (for example GF, Ground floor), or apply a floor plan to a level on the Drawings tab." }),
    h("ul", { class: "hint heights" },
      h("li", {}, h("strong", {}, "Plaster height"), ": the walls plastered and painted inside, floor to slab soffit. A room can have its own."),
      h("li", {}, h("strong", {}, "Brick height"), ": the brickwork, floor to beam bottom. A wall can have its own."),
      h("li", {}, h("strong", {}, "External height"), ": the outside faces, floor to floor; for the top level, to the top of the parapet. A face can have its own."),
      h("li", {}, h("strong", {}, "Storey height"), ": the columns, floor to floor. A column can have its own.")),
  );
}

function rulesetPanel() {
  const title = () => h("h2", {}, "Measurement rules");
  const box = h("section", { class: "panel", id: "ruleset-panel" }, title(), h("p", { class: "muted" }, "Loading…"));
  const act = async (method, path, body, isForm = false) => {
    try {
      await saveFirst();
      show(await api(method, projectUrl(path), body, isForm));
      modelChanged(); // the lines' statuses and the rule set of the takeoff shown are not these
    } catch (e) {
      toastError(e.message);
      if (e.status === 409) api("GET", projectUrl("/ruleset")).then(show, () => {}); // as they are now
    }
  };
  const show = (r) => {
    const confirmed = r.status === "CONFIRMED";
    const by = h("input", { placeholder: "Name, designation", style: "width:220px", value: state.session?.user?.name || "" });
    const on = h("input", { type: "date", value: new Date().toISOString().slice(0, 10) });
    const checked = h("input", { type: "checkbox" });
    const upload = h("input", { type: "file", accept: ".yaml,.yml" });
    upload.addEventListener("change", () => {
      if (!upload.files.length) return;
      const form = new FormData();
      form.append("file", upload.files[0]);
      act("POST", "/ruleset.yaml", form, true);
    });
    const rows = r.rules.map((x) => h(
      "tr",
      {},
      h("td", { class: "nowrap" }, x.ref),
      h("td", {}, x.value),
      h("td", { class: "notes" }, x.citation || h("span", { class: "err" }, "no citation")),
    ));
    setChildren(
      box,
      title(),
      h(
        "p",
        { class: confirmed ? "notes" : "warn" },
        confirmed
          ? `${r.ref}: CONFIRMED by ${r.confirmed_by} on ${r.confirmed_on}.`
          : `${r.ref}: ${r.status}. No engineer has confirmed these conventions; the workbook marks every rule NEEDS REVIEW until one does.`,
        r.based_on
          ? ` This project's own rule set, edited from ${r.based_on}.`
          : r.own
            ? " This project has its own copy of the packaged preset."
            : " The packaged preset is used.",
      ),
      r.problems.length ? h("ul", { class: "issues" }, r.problems.map((x) => h("li", {}, x))) : null,
      h("details", {}, h("summary", {}, `The ${r.rules.length} rules and their sources`), h("div", { class: "table-wrap" }, table(["Rule", "Value", "Source / justification"], rows))),
      !allowed("project.confirm")
        ? h("p", { class: "hint" }, "An owner or a reviewer confirms the rule set.")
        : confirmed
        ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: async () => (await ask("Withdraw the confirmation? The rules stay as they are.", { yes: "Withdraw", danger: true })) && act("POST", "/ruleset/withdraw") }, "Withdraw confirmation"))
        : h(
            "div",
            {},
            h("p", { class: "hint" }, "The engineer-in-charge checks every rule above against the agreement and records it here. To change a rule, download the file, edit the value and its source, give the rule set its own id (for example india_pwd_default_block_c: the workbook then never names the packaged preset for rules that differ from it) and upload it; an uploaded rule set starts unconfirmed."),
            h(
              "div",
              { class: "row" },
              field("Confirmed by", by),
              field("On", on),
              h("label", {}, checked, " Every rule was checked against the agreement"),
              h("button", { class: "primary", onclick: () => act("POST", "/ruleset/confirm", { confirmed_by: by.value.trim(), confirmed_on: on.value, checked: checked.checked, version: r.version }) }, "Confirm rule set"),
            ),
          ),
      h(
        "div",
        { class: "row", style: "margin-top:10px" },
        h("a", { class: "button", href: projectUrl("/ruleset.yaml") }, "Download rule set"),
        field("Upload edited rule set", upload),
        r.own ? h("button", { class: "danger", onclick: async () => (await ask("Go back to the packaged preset? This project's copy and its confirmation are dropped.", { yes: "Go back", danger: true })) && act("DELETE", "/ruleset") }, "Back to the packaged preset") : null,
      ),
    );
  };
  api("GET", projectUrl("/ruleset")).then(show, (e) => box.replaceChildren(title(), h("p", { class: "err" }, e.message)));
  return box;
}
