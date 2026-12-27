// Estimates of several blocks: each block is a project, measured by its own takeoff (with its
// own verified lines); the server adds up the blocks' item totals. Nothing is computed here.

import { AI_OFF, RUN_WORDS } from "./ai.js";
import { amountsPanel } from "./amounts.js";
import { allowed, api, estimateUrl } from "./api.js";
import { badge, field, fmt, h, panel, setChildren, table } from "./dom.js";
import { estimateErrorBox, savedEstimate } from "./estimate-forms.js";
import { exportProfileQuery, profilePicker } from "./export.js";
import { activityTable } from "./history.js";
import { renderSeq } from "./layout.js";
import { ask, toast, toastError } from "./messages.js";
import { estimateChanged, estimateNow } from "./saving.js";
import { state } from "./state.js";

export const projectHash = (pid, tab = "project") => `#/p/${encodeURIComponent(pid)}/${tab}`;

// Readiness of an estimate's blocks: AI allowed, drawings, the check by code, the consultant and
// what its memory proposes, the AI runs. Runs for every block go one after another on the one
// worker (8 requests a minute in all), and a question asked for one block is not sent again for
// another. Proposals are decided on each block's own Prepare tab.
export async function viewReadiness() {
  const seq = renderSeq;
  let view = await api("GET", estimateUrl("/ai"));
  if (seq !== renderSeq) return;
  const root = h("div");
  const notice = h("div");
  const planBox = h("div");
  const may = allowed("estimate.edit");
  const act = async (method, path, body) => {
    try {
      if (!(await savedEstimate())) return null;
      view = await api(method, estimateUrl(path), body);
      draw();
      return view;
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };
  const start = async (purpose) => {
    setChildren(planBox);
    const r = await act("POST", `/ai/${purpose}`);
    if (!r) return;
    const skipped = Object.entries(r.skipped);
    setChildren(
      notice,
      h("p", { class: "notice" }, r.started.length ? `Started for block(s) ${r.started.join(", ")}: one after another, at most 8 requests a minute in all. A question already answered for another block is answered from that, not sent again. Decide each block's proposals on its Prepare tab.` : "Nothing started."),
      skipped.length ? h("ul", { class: "issues" }, skipped.map(([b, why]) => h("li", { class: "warn" }, `Block ${b}: ${why.replace(/\.$/, "")}.`))) : null,
    );
    poll();
  };
  const showPlan = async (purpose) => {
    setChildren(planBox, h("p", { class: "muted" }, "Looking at the drawings… (nothing is sent)"));
    try {
      const plan = await api("GET", estimateUrl(`/ai/plan?purpose=${purpose}`));
      setChildren(
        planBox,
        h("p", {}, `${plan.questions} question(s) at most for every block together (${purpose === "check" ? "checking" : "preparing"}). Questions answered before, for this block or another, are not sent again.`),
        table(["Block", "Questions", "Steps"], plan.blocks.map((b) => h("tr", {}, h("td", {}, b.id), h("td", { class: "num" }, b.questions), h("td", { class: "notes" }, b.steps.map((x) => x.title).join("; ") || "nothing to ask"))), { num: ["Questions"] }),
      );
    } catch (e) {
      setChildren(planBox, h("p", { class: "err" }, e.message));
    }
  };
  const live = () => view.blocks.some((b) => b.busy);
  const runCell = (b, run, tab) => {
    if (!run) return h("td", { class: "muted" }, "not run");
    const status = run.status === "interrupted" ? "Interrupted" : RUN_WORDS[run.status] || run.status;
    return h(
      "td",
      {},
      h("a", { href: projectHash(b.project, tab) }, status),
      h("div", { class: "notes" }, `${run.done} of ${run.steps} step(s)${run.failed ? `, ${run.failed} failed` : ""}`),
      tab === "prepare" && run.undecided ? h("div", { class: "warn" }, `${run.undecided} to decide`) : null,
      tab === "check" && run.doubts ? h("div", { class: "notes" }, `${run.doubts} doubt(s)`) : null,
      run.message ? h("div", { class: "notes" }, run.message) : null,
    );
  };
  const row = (b) => {
    if (b.missing) return h("tr", { "data-block": b.id }, h("td", {}, b.id), h("td", { class: "err", colspan: 9 }, b.why));
    const counts = b.check.counts;
    return h(
      "tr",
      { "data-block": b.id },
      h("td", {}, b.id),
      h("td", {}, h("a", { href: projectHash(b.project) }, b.name)),
      h("td", {}, b.consent ? h("span", { class: "badge s-CALCULATED" }, "Allowed") : h("a", { href: projectHash(b.project, "prepare"), title: "An owner allows AI on the project's Prepare tab" }, "not allowed")),
      h("td", { class: "notes" }, `${b.drawings.read} read, ${b.drawings.applied} applied of ${b.drawings.total}`),
      h("td", {}, h("a", { href: projectHash(b.project, "check") }, b.check.ready ? "ready" : `${counts.block} to fix`), h("div", { class: "notes" }, `${counts.check} to look at`)),
      h("td", {}, b.consultant ? h("a", { href: `#/memory/${encodeURIComponent(b.consultant.id)}` }, b.consultant.name || "deleted") : h("span", { class: "muted" }, "none")),
      h("td", { class: "num" }, b.recalls ? h("a", { href: projectHash(b.project, "prepare") }, b.recalls) : "0"),
      runCell(b, b.prepare, "prepare"),
      runCell(b, b.check_run, "check"),
      h("td", { class: "num" }, b.requests_last_day),
    );
  };
  let shownReadiness = "";
  const draw = () => {
    if (seq !== renderSeq) return;
    const now = JSON.stringify([view.enabled, view.requests_last_day, view.model, view.estimate, view.blocks, view.consultants]);
    if (now === shownReadiness) return;
    shownReadiness = now;
    const off = !view.enabled;
    const choice = h("select", { "aria-label": "Consultant for every block" }, h("option", { value: "" }, "— none —"), view.consultants.map((c) => h("option", { value: c.id }, c.name)));
    const est = view.estimate;
    setChildren(
      root,
      panel(
        "Readiness of the blocks",
        h("p", { class: "hint" }, "Each block is its own project. An owner allows AI for each project on its Prepare tab, and each block's proposals are decided there. Started here, the blocks' runs go one after another (at most 8 requests a minute in all, the free tier); a question already answered for one block is not sent again for another, and when the day's free requests are used up every run waits. Rates, amounts and the agreement are never sent."),
        off ? h("p", { class: "demo-note" }, AI_OFF) : null,
        est.measured
          ? h("p", {}, "The estimate measures: ", Object.keys(est.issues).length ? Object.entries(est.issues).map(([k, n], i) => [i ? ", " : "", `${n} ${k.toLowerCase()}`]) : "no issues", ". ", h("a", { href: `#/e/${encodeURIComponent(state.eid)}/abstract` }, "Abstract"))
          : h("p", { class: "warn" }, `The estimate cannot be measured yet: block(s) ${est.blocks.join(", ") || "?"} not complete.`),
        h("div", { class: "table-wrap" }, table(["Block", "Project", "AI", "Drawings", "Check by code", "Consultant", "Memory", "Prepare", "AI check", "Requests (24 h)"], view.blocks.map(row), { num: ["Memory", "Requests (24 h)"], class: "readiness" })),
        h("p", { class: "notes" }, `Requests sent for these blocks in the last 24 hours: ${view.requests_last_day}. Model: ${view.model}.`),
        h(
          "div",
          { class: "row", style: "margin-top:8px" },
          h("button", { class: "primary", disabled: off || !may || live(), onclick: () => start("prepare") }, "Prepare every block"),
          h("button", { disabled: off || !may || live(), onclick: () => start("check") }, "Check every block with AI"),
          live() ? h("button", { disabled: !may, onclick: () => act("POST", "/ai/stop") }, "Stop") : null,
          h("button", { class: "small", onclick: () => showPlan("prepare") }, "What would Prepare ask?"),
          h("button", { class: "small", onclick: () => showPlan("check") }, "What would the check ask?"),
        ),
        planBox,
        notice,
      ),
      may && view.consultants.length
        ? panel(
            "One consultant for every block",
            h("p", { class: "hint" }, "Chooses the consultant whose memory proposes to every block's project. Nothing else changes: what it proposes waits on each block's Prepare tab."),
            h("div", { class: "row" }, field("Consultant", choice), h("button", { onclick: () => act("PUT", "/consultant", { consultant: choice.value || null }) }, "Use for every block")),
          )
        : null,
    );
  };
  // While a run goes on, the runs' states are asked for every three seconds (nothing is measured
  // for that); once they end, the whole view again.
  let polling = false;
  const poll = async () => {
    if (polling) return;
    polling = true;
    while (seq === renderSeq && live()) {
      await new Promise((r) => setTimeout(r, 3000));
      if (seq !== renderSeq) break;
      try {
        const now = await api("GET", estimateUrl("/ai?light=true"));
        const runs = Object.fromEntries(now.blocks.map((b) => [b.id, b]));
        view = { ...view, requests_last_day: now.requests_last_day, blocks: view.blocks.map((b) => (runs[b.id] ? { ...b, ...runs[b.id] } : b)) };
        if (!live()) view = await api("GET", estimateUrl("/ai"));
        draw();
      } catch {
        // the next one may answer
      }
    }
    polling = false;
  };
  draw();
  poll();
  return root;
}

export async function viewBlocks() {
  const draft = state.estimateDraft;
  draft.info = draft.info || {};
  const projects = await api("GET", "/api/projects");
  const projectName = (pid) => projects.find((p) => p.id === pid)?.name;
  const [errors, showErrors] = estimateErrorBox();
  const info = (key, label, required = false) => {
    const input = h("input", {
      value: fmt(draft.info[key]),
      onchange: (e) => {
        draft.info[key] = e.target.value.trim() || null;
        input.classList.toggle("bad", required && !draft.info[key]);
        estimateChanged();
      },
    });
    return field(label, input);
  };

  // The server's word on each block (project found, model complete, rule set), by project.
  const stateOf = (block) => state.estimate.blocks.find((b) => b.project === block.project && b.id === block.id) || state.estimate.blocks.find((b) => b.project === block.project);
  const tbody = h("tbody");
  const infoCells = [];
  const fillInfo = (block, cells) => {
    const found = stateOf(block);
    const prefix = state.estimate.sheets[block.id];
    cells.sheets.replaceChildren(prefix ? `${prefix} Measurement, ${prefix} Abstract…` : h("span", { class: "muted" }, "after saving"));
    cells.project.replaceChildren(
      found?.missing
        ? h("span", { class: "err" }, `${block.project}: not found`)
        : h("a", { href: projectHash(block.project) }, found?.project_name || projectName(block.project) || block.project),
    );
    cells.model.replaceChildren(
      !found
        ? h("span", { class: "muted" }, "after saving")
        : found.problems.length
          ? h("details", {}, h("summary", { class: "err" }, `${found.problems.length} not finished`), h("ul", { class: "issues" }, found.problems.map((p) => h("li", {}, p))), found.missing ? null : h("a", { href: projectHash(block.project) }, "Open the project"))
          : h("span", {}, badge("CALCULATED"), " complete"),
    );
    // (replaceChildren would write an array as text: the parts go in one span)
    cells.rules.replaceChildren(found?.ruleset ? h("span", {}, found.ruleset.ref, " ", badge(found.ruleset.status === "CONFIRMED" ? "CALCULATED" : "NEEDS_REVIEW"), h("span", { class: "prov" }, ` ${found.ruleset.status}`)) : "");
  };
  const draw = () => {
    infoCells.length = 0;
    tbody.replaceChildren(
      ...draft.blocks.map((block, i) => {
        const cells = { sheets: h("td", { class: "notes" }), project: h("td"), model: h("td"), rules: h("td", { class: "nowrap" }) };
        infoCells.push([block, cells]);
        fillInfo(block, cells);
        const text = (key, width) =>
          h("input", {
            value: fmt(block[key]),
            style: `min-width:${width}px`,
            onchange: (e) => {
              block[key] = e.target.value.trim();
              if (key === "id") e.target.closest("tr").dataset.block = block.id;
              estimateChanged();
            },
          });
        const move = (to) => () => {
          draft.blocks.splice(to, 0, ...draft.blocks.splice(i, 1));
          draw();
          estimateChanged();
        };
        return h(
          "tr",
          { "data-block": block.id },
          h("td", {}, text("id", 90)),
          h("td", {}, text("name", 180)),
          cells.project,
          cells.model,
          cells.rules,
          cells.sheets,
          h(
            "td",
            { class: "nowrap" },
            h("button", { class: "small", title: "Move up", disabled: i === 0, onclick: move(i - 1) }, "↑"),
            " ",
            h("button", { class: "small", title: "Move down", disabled: i === draft.blocks.length - 1, onclick: move(i + 1) }, "↓"),
            " ",
            h("button", {
              class: "small danger",
              title: "Remove the block from the estimate (its project is kept)",
              onclick: async () => {
                if (!(await ask(`Remove block ${block.id} from the estimate? Its project is kept.`, { yes: "Remove", danger: true }))) return;
                draft.blocks.splice(i, 1);
                draw();
                estimateChanged();
              },
            }, "Remove"),
          ),
        );
      }),
    );
    drawAdd();
  };

  const addRow = h("div", { class: "row", style: "margin-top:10px" });
  const drawAdd = () => {
    const used = new Set(draft.blocks.map((b) => b.project));
    const free = projects.filter((p) => !used.has(p.id));
    const project = h("select", {}, h("option", { value: "" }, "—"), free.map((p) => h("option", { value: p.id }, p.name)));
    const id = h("input", { placeholder: "A, B, HOSTEL…", style: "min-width:90px;width:120px" });
    const name = h("input", { placeholder: "as the abstract names it" });
    project.addEventListener("change", () => {
      const p = free.find((x) => x.id === project.value);
      if (p && !name.value.trim()) name.value = p.name;
    });
    const add = () => {
      if (!project.value) return toast("Choose the project of the block.");
      draft.blocks.push({ id: id.value.trim(), name: name.value.trim(), project: project.value });
      draw();
      estimateChanged();
    };
    addRow.replaceChildren(
      ...(free.length
        ? [field("Project", project), field("Block id", id), field("Block name", name), h("button", { onclick: add }, "Add block")]
        : [h("span", { class: "muted" }, "Every project is a block of this estimate. Create another project on the home page to add a block.")]),
    );
  };

  // After each save: the server's word on the blocks, the sheet prefixes and any problems.
  state.afterSave = () => {
    for (const [block, cells] of infoCells) fillInfo(block, cells);
    showErrors();
    document.getElementById("project-name").textContent = `Estimate: ${state.estimate.meta.name}`;
  };
  draw();
  const audit = await api("GET", estimateUrl("/audit"));
  return [
    panel(
      "Estimate",
      h("p", { class: "hint" }, "The work as a whole. The agreement, the extra items and the charges belong to the estimate, never to a block: see their tabs."),
      h("div", { class: "row" }, info("name_of_work", "Name of work", true), info("client", "Client"), info("agency", "Agency"), info("agreement_no", "Agreement no.")),
    ),
    panel(
      "Blocks",
      h("p", { class: "hint" }, "Each block is one of the app's projects, measured by its own takeoff with its own rule set and verified lines. A block's id begins the names of its sheets in the workbook (cut to 16 characters; Excel ignores case, so ids must differ in more than case). The Abstract tab adds the blocks up."),
      errors,
      h("div", { class: "table-wrap" }, h("table", { class: "edit blocks" }, h("thead", {}, h("tr", {}, ["Block id", "Name", "Project", "Model", "Rule set", "Sheets", ""].map((t) => h("th", {}, t)))), tbody)),
      addRow,
    ),
    panel(
      "Activity",
      activityTable(audit, "40vh"),
    ),
  ];
}

export async function viewEstimateAbstract() {
  const out = h("div");
  const failed = h("p", { class: "err" });
  const run = async () => {
    if (!(await savedEstimate())) {
      const message = "Your last changes to the estimate are not saved.";
      out.replaceChildren(estimateBlocked({ message, detail: { problems: state.estimateErrors } }));
      return;
    }
    out.replaceChildren(h("p", { class: "muted" }, "Running…"));
    try {
      out.replaceChildren(...estimateResultView(await estimateNow()));
    } catch (e) {
      out.replaceChildren(estimateBlocked(e));
    }
  };
  const download = async () => {
    failed.textContent = "";
    if (!(await savedEstimate())) return;
    const res = await fetch(estimateUrl(`/export.xlsx${exportProfileQuery()}`));
    if (!res.ok) {
      let detail = "";
      try {
        const body = await res.json();
        detail = typeof body.detail === "string" ? body.detail : body.detail?.message || "";
      } catch (_) {}
      failed.textContent = detail || "Run the estimate first and fix the problems it lists.";
      return;
    }
    const blob = await res.blob();
    const name = /filename="?([^"]+)"?/.exec(res.headers.get("Content-Disposition") || "")?.[1] || "estimate.xlsx";
    const a = h("a", { href: URL.createObjectURL(blob), download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  };
  if (state.estimateResult) out.append(...estimateResultView(state.estimateResult));
  else run();
  return [
    panel(
      "Estimate",
      h("p", { class: "hint" }, "Each block is measured from its project by the takeoff engine, with the lines its reviewers verified; the estimate adds up the blocks' item totals, each rounded as its rule set says. With an agreement or extra items, the server prices them and applies the charges; every amount shown is the server's. A block's total opens that block's takeoff."),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: run }, "Run estimate"), profilePicker(), h("button", { onclick: download }, "Export Excel")),
      failed,
    ),
    out,
  ];
}

export function estimateBlocked(e) {
  const blocks = e.detail?.blocks;
  if (!blocks) return panel("The estimate cannot run yet", h("p", { class: "err" }, e.message), (e.detail?.problems || []).length ? h("ul", { class: "issues" }, e.detail.problems.map((p) => h("li", {}, p))) : null);
  return panel(
    "The estimate cannot run yet",
    h("p", { class: "err" }, e.message),
    Object.entries(blocks).map(([id, why]) => h(
      "div",
      { class: "blocked", "data-block": id },
      h("h3", {}, `Block ${id}: ${why.message}`, " ", why.project && why.message !== "project not found" ? h("a", { href: projectHash(why.project) }, "Open the project") : null),
      h("ul", { class: "issues" }, why.problems.map((p) => h("li", {}, p))),
    )),
  );
}

function estimateResultView(r) {
  const unconfirmed = r.blocks.filter((b) => b.ruleset.status !== "CONFIRMED");
  const openTakeoff = (block, code) => {
    state.openItems.add(code);
    location.hash = projectHash(block.project, "takeoff");
  };
  const marked = new Set(["NEEDS_REVIEW", "MISSING_INFO", "UNSUPPORTED", "VERIFIED"]);
  const rows = r.items.map((item, i) => h(
    "tr",
    { "data-item": item.code },
    h("td", {}, String(i + 1)),
    h("td", {}, item.code),
    h("td", {}, item.description),
    h("td", {}, item.unit),
    ...r.blocks.map((b) => {
      const value = item.block_totals[b.id];
      const status = item.block_status[b.id];
      return h("td", { class: "num", "data-block": b.id }, value === undefined
        ? ""
        : [h("a", { title: `Open block ${b.id}'s takeoff of item ${item.code}`, onclick: () => openTakeoff(b, item.code) }, value ?? "not measured"), marked.has(status) ? [" ", badge(status)] : null]);
    }),
    h("td", { class: "num total" }, item.total ?? h("span", { class: "err" }, Object.values(item.block_totals).some((v) => v !== null) ? "UNITS DIFFER" : "not measured")),
    h("td", {}, badge(item.status)),
  ));
  const issues = ["ERROR", "WARNING", "INFO"].flatMap((sev) => r.issues.filter((i) => i.severity === sev));
  return [
    r.amounts ? amountsPanel(r.amounts) : null,
    panel(
      "Abstract of all blocks",
      h("p", { class: "notes" }, `${r.name_of_work} · engine ${r.engine_version}`),
      unconfirmed.length
        ? h("p", { class: "warn" }, `Not confirmed: the rule set of block(s) ${unconfirmed.map((b) => b.id).join(", ")} is ${[...new Set(unconfirmed.map((b) => b.ruleset.status))].join(", ")}. An engineer has not confirmed the measurement conventions; the workbook says so on every sheet.`)
        : h("p", { class: "notes" }, "Every block's rule set is CONFIRMED."),
      h("div", { class: "table-wrap" }, table(
        ["SL No.", "BOQ no.", "Description", "Unit", ...r.blocks.map((b) => (b.name === b.id ? b.id : `${b.name} (${b.id})`)), "Total", "Status"],
        rows,
        { class: "estimate-abstract", num: [...r.blocks.map((b) => (b.name === b.id ? b.id : `${b.name} (${b.id})`)), "Total"] },
      )),
    ),
    panel(
      "Blocks",
      table(
        ["Block", "Name / building", "Rule set", "BOQ items", "Lines", "Verified", "Needs review", "Missing info", "Verifications lapsed"],
        r.blocks.map((b) => h(
          "tr",
          { "data-block": b.id },
          h("td", {}, h("a", { href: projectHash(b.project), title: "Open the block's project" }, b.id)),
          h("td", {}, `${b.name} / ${b.building}`),
          h("td", { class: "nowrap" }, b.ruleset.ref, " ", badge(b.ruleset.status === "CONFIRMED" ? "CALCULATED" : "NEEDS_REVIEW"), h("span", { class: "prov" }, ` ${b.ruleset.status}`)),
          ...[b.items, b.lines, b.verified, b.needs_review, b.missing_info].map((v) => h("td", { class: "num" }, String(v))),
          h("td", { class: b.verifications_lapsed ? "num err" : "num" }, b.verifications_lapsed === null ? "" : String(b.verifications_lapsed)),
        )),
        { class: "estimate-blocks", num: ["BOQ items", "Lines", "Verified", "Needs review", "Missing info", "Verifications lapsed"] },
      ),
      r.blocks.some((b) => b.verifications_lapsed)
        ? h("p", { class: "err" }, "Some earlier verifications no longer hold: those lines changed since they were checked, or have a note that was not there then. Check them again in the block's Takeoff tab.")
        : null,
    ),
    panel(
      `Issues (${r.issues.length})`,
      issues.length
        ? table(["Block", "", "Code", "Message"], issues.map((i) => h("tr", {}, h("td", {}, i.block ?? "Estimate"), h("td", {}, badge(i.severity)), h("td", {}, i.code), h("td", {}, i.message))), { class: "estimate-issues" })
        : h("p", { class: "muted" }, "No issues."),
    ),
  ].filter(Boolean);
}
