// Project settings and the rule set.

import { allowed, api, projectUrl } from "./api.js";
import { field, fmt, h, panel, setChildren, table } from "./dom.js";
import { render } from "./layout.js";
import { ask, toastError } from "./messages.js";
import { changed, flush, modelChanged } from "./saving.js";
import { state } from "./state.js";
import { editTable, noteCol } from "./tables.js";

export function viewProject() {
  const m = state.model;
  m.project = m.project || {};
  m.levels = m.levels || [];
  const info = (key, label) =>
    field(label, h("input", { value: fmt(m.project[key]), onchange: (e) => { m.project[key] = e.target.value.trim() || null; changed(); } }));
  const rules = h(
    "select",
    { onchange: (e) => { m.ruleset = e.target.value; changed(); } },
    state.info.rulesets.map((r) => h("option", { value: r, selected: r === m.ruleset }, r)),
  );
  const upload = h("input", { type: "file", accept: ".yaml,.yml" });
  upload.addEventListener("change", async () => {
    if (!upload.files.length || !(await ask("Replace the whole model with this file? The current model is kept in the history.", { yes: "Replace the model", danger: true }))) return;
    const form = new FormData();
    form.append("file", upload.files[0]);
    try {
      await flush();
      const r = await api("POST", projectUrl("/model.yaml"), form, true);
      state.model = r.model;
      state.problems = r.problems;
      state.evidence = null;
      modelChanged();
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
      "Levels",
      h("p", { class: "hint" }, "Plaster height is the default wall-finish height (floor to slab soffit); brick height is floor to beam bottom; external height is the height of the outside faces measured with the level (floor to floor; for the top level, to the top of the parapet). Rooms, walls and external faces can override them."),
      editTable(m.levels, [
        { label: "Id", key: "id", required: true, width: 70 },
        { label: "Name", key: "name", required: true, width: 160 },
        { label: "Plaster height (mm)", key: "plaster_height_mm", type: "int", num: true },
        { label: "Brick height (mm)", key: "brick_height_mm", type: "int", num: true },
        { label: "External height (mm)", key: "external_height_mm", type: "int", num: true, dropEmpty: true },
        { label: "Storey height (mm)", key: "storey_height_mm", type: "int", num: true, dropEmpty: true, help: "Floor-to-floor height for columns (overridden per column if set)" },
        noteCol,
      ], { newRow: () => ({ id: `L${m.levels.length + 1}`, name: "", plaster_height_mm: null, brick_height_mm: null }), addLabel: "Add level" }),
    ),
    panel(
      "Model file",
      h("p", { class: "hint" }, "The model is a YAML file you can keep, version and edit by hand. Earlier versions are in the History tab."),
      h("div", { class: "row" }, h("a", { class: "button", href: projectUrl("/model.yaml") }, "Download model.yaml"), field("Replace from file", upload)),
    ),
  ];
}

function rulesetPanel() {
  const title = () => h("h2", {}, "Measurement rules");
  const box = h("section", { class: "panel", id: "ruleset-panel" }, title(), h("p", { class: "muted" }, "Loading…"));
  const act = async (method, path, body, isForm = false) => {
    try {
      await flush();
      show(await api(method, projectUrl(path), body, isForm));
      modelChanged(); // the lines' statuses and the rule set of the takeoff shown are not these
    } catch (e) {
      toastError(e.message);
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
              h("button", { class: "primary", onclick: () => act("POST", "/ruleset/confirm", { confirmed_by: by.value.trim(), confirmed_on: on.value, checked: checked.checked }) }, "Confirm rule set"),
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
