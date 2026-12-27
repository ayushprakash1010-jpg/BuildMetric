// Consultant memory: conventions people remembered from checked projects of a design consultant
// (or a client), proposed on the next project by the server's own code. Nothing is sent to the
// AI, and nothing changes until a person accepts; everything shown comes from the server.

import { allowed, api, projectUrl } from "./api.js";
import { field, h, panel, setChildren, table } from "./dom.js";
import { projectHash } from "./estimates.js";
import { renderProblems, renderSeq } from "./layout.js";
import { ask, toast, toastError } from "./messages.js";
import { loadProject, route } from "./router.js";
import { saveFirst } from "./saving.js";
import { state } from "./state.js";

const MEMORY_KINDS = { layer_role: "Layer roles", opening_type: "Door and window types", room: "Room finishes and heights", level: "Level heights", boq_item: "BOQ items", notes: "General notes" };
const CANDIDATE_WORDS = { new: "not remembered", same: "remembered: the same", differs: "remembered otherwise", here: "remembered from here" };

/** The Prepare tab's memory panel: the project's consultant, what its memory proposes, and what
 * this project could teach. ``changed`` is told when the model or a drawing changed. */
export async function memoryPanel(box, seq, changed) {
  let view;
  let against = null; // the consultant the candidates are compared with (else the project's)
  let teachOpen = false;
  const mayEdit = allowed("project.edit");
  const load = async () => {
    view = await api("GET", projectUrl(`/memory${against ? `?consultant=${encodeURIComponent(against)}` : ""}`));
  };
  try {
    await load();
  } catch (e) {
    if (seq === renderSeq) setChildren(box, panel("Consultant memory", h("p", { class: "err" }, e.message)));
    return;
  }
  const notice = h("div");
  const act = async (method, path, body) => {
    try {
      await saveFirst();
      view = await api(method, projectUrl(path), body);
      return view;
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };
  const choose = async (mid) => {
    if (!(await act("PUT", "/memory/consultant", { consultant: mid }))) return;
    against = null;
    setChildren(notice);
    draw();
    changed();
  };
  const decide = async (recalls, accept) => {
    const r = await act("POST", "/memory/decide", { keys: recalls.map((x) => x.key), accept });
    if (!r) return;
    const d = r.done;
    if (accept) {
      if (d.model_changed || d.drawings.length) {
        await loadProject(state.pid);
        state.evidence = null;
        renderProblems();
      }
      const refused = Object.entries(d.refused);
      setChildren(
        notice,
        h(
          "p",
          { class: "notice" },
          `${d.accepted.length} accepted. `,
          d.model_changed ? "The model has them with a review note: their lines stay NEEDS REVIEW until you check each one on this project and clear its note. " : null,
          d.drawings.length ? "Layer roles are set on the drawing, and it was read again: apply it to its level again to bring what changed into the model. " : null,
        ),
        refused.length ? h("ul", { class: "issues" }, refused.map(([key, why]) => h("li", { class: "warn" }, `Not accepted: ${recalls.find((x) => x.key === key)?.text ?? key}: ${why}.`))) : null,
      );
    } else setChildren(notice);
    draw();
    changed();
  };
  const remember = async (keys, mid, name) => {
    const r = await act("POST", "/memory/remember", { keys, consultant: mid || null, name: mid ? null : name });
    if (!r) return;
    against = null;
    setChildren(notice, h("p", { class: "notice" }, `Remembered ${r.done.remembered} for ${r.done.name}${r.done.already ? ` (${r.done.already} remembered from here already)` : ""}.`));
    draw();
  };

  const consultantRow = () => {
    const c = view.consultant;
    const select = h("select", { "aria-label": "Consultant of this project" }, h("option", { value: "" }, "— none —"), view.consultants.map((x) => h("option", { value: x.id, selected: c?.id === x.id ? true : null }, `${x.name} (${x.conventions})`)));
    return h(
      "div",
      {},
      c
        ? h("p", {}, c.missing ? h("span", { class: "warn" }, "The consultant chosen is no longer in the memory (deleted): it proposes nothing. ") : h("span", {}, "Consultant: ", h("a", { href: `#/memory/${encodeURIComponent(c.id)}` }, h("strong", {}, c.name)), c.by ? h("span", { class: "notes" }, ` (chosen by ${c.by})`) : null, "."))
        : h("p", { class: "muted" }, "No consultant chosen for this project: memory proposes nothing until one is."),
      mayEdit && view.consultants.length ? h("div", { class: "row" }, field("Consultant of this project", select), h("button", { onclick: () => choose(select.value || null) }, "Use")) : null,
      !c && view.suggested.length
        ? h(
            "div",
            { class: "memory-suggested" },
            h("p", { class: "hint" }, "These consultants' drawings look like this project's. A person chooses; nothing is chosen for you."),
            h("ul", { class: "issues" }, view.suggested.map((x) => h("li", { "data-consultant": x.id }, h("strong", {}, x.name), `: ${x.why.join("; ")}. `, mayEdit ? h("button", { class: "small primary", onclick: () => choose(x.id) }, `Use ${x.name}`) : null))),
          )
        : null,
    );
  };

  const recallRow = (x) =>
    h(
      "tr",
      { "data-key": x.key },
      h("td", {}, h("strong", {}, x.text), h("ul", { class: "issues notes" }, x.reasons.map((r) => h("li", {}, r)))),
      h("td", { class: "notes" }, x.targets.join(", ")),
      h(
        "td",
        { class: "nowrap" },
        x.status === "rejected"
          ? h("span", { class: "muted" }, "rejected")
          : h("div", { class: "row" }, h("button", { class: "small primary", disabled: !mayEdit, onclick: () => decide([x], true) }, "Accept"), h("button", { class: "small", disabled: !mayEdit, onclick: () => decide([x], false) }, "Reject")),
      ),
    );

  const recallsPart = () => {
    if (!view.consultant || view.consultant.missing) return null;
    const open = view.recalls.filter((x) => x.status === "proposed");
    const rejected = view.recalls.filter((x) => x.status === "rejected");
    return h(
      "div",
      { class: "memory-recalls" },
      h("h3", {}, `Proposed from memory: ${open.length}`),
      open.length
        ? [
            Object.entries(MEMORY_KINDS).map(([kind, title]) => {
              const found = open.filter((x) => x.kind === kind);
              return found.length ? [h("h4", {}, title), h("div", { class: "table-wrap", style: "max-height:none" }, table(["Proposal", "Applies to", ""], found.map(recallRow)))] : null;
            }),
            open.length > 1 && mayEdit
              ? h(
                  "div",
                  { class: "row", style: "margin-top:8px" },
                  h(
                    "button",
                    {
                      onclick: async () => {
                        if ((await ask(`Accept ${open.length} proposal(s)? Each changed entry keeps a review note: its lines stay NEEDS REVIEW until you check it on this project.`, { yes: "Accept them" }))) decide(open, true);
                      },
                    },
                    `Accept all ${open.length}`,
                  ),
                )
              : null,
          ]
        : h("p", { class: "muted" }, "Nothing to propose: where memory has a value, this project has its own."),
      rejected.length ? h("details", {}, h("summary", {}, `Rejected (${rejected.length})`), h("div", { class: "table-wrap" }, table(["Proposal", "Applies to", ""], rejected.map(recallRow)))) : null,
    );
  };

  const teachPart = () => {
    const ticks = new Map();
    const chosen = view.against || view.consultant?.id || "";
    const target = h("select", { "aria-label": "Remember for" }, h("option", { value: "" }, "a new consultant…"), view.consultants.map((x) => h("option", { value: x.id, selected: chosen === x.id ? true : null }, x.name)));
    const name = h("input", { placeholder: "the new consultant's name", "aria-label": "New consultant's name" });
    name.hidden = Boolean(target.value);
    target.addEventListener("change", async () => {
      against = target.value || null;
      try {
        await load();
        teachOpen = true;
        draw();
      } catch (e) {
        toastError(e.message);
      }
    });
    const rows = view.candidates.map((c) => {
      const tick = h("input", { type: "checkbox", "aria-label": c.text, checked: c.status === "new" || c.status === "same" ? true : null, disabled: c.status === "here" || !mayEdit ? true : null });
      ticks.set(c.key, tick);
      return h(
        "tr",
        { "data-key": c.key },
        h("td", {}, tick),
        h("td", {}, c.text, h("div", { class: "notes" }, c.why)),
        h("td", { class: c.status === "differs" ? "warn" : "notes" }, CANDIDATE_WORDS[c.status], c.status === "differs" ? `: ${c.remembered}` : c.projects ? ` (${c.projects} project(s))` : ""),
      );
    });
    const send = () => {
      const keys = view.candidates.filter((c) => ticks.get(c.key).checked && !ticks.get(c.key).disabled).map((c) => c.key);
      if (!keys.length) return toast("Tick what to remember first.");
      if (!target.value && !name.value.trim()) return toast("Give the new consultant's name, or choose one.");
      remember(keys, target.value, name.value.trim());
    };
    return h(
      "details",
      { class: "memory-teach", open: teachOpen ? true : null, ontoggle: (e) => (teachOpen = e.target.open) },
      h("summary", {}, `Remember from this project (${view.candidates.length})`),
      h("p", { class: "hint" }, "What stands checked in this project: entries with no review note open (typed by hand, read from the drawing, or accepted and their note cleared), layer roles a person set, and values of the general notes a person accepted. Tick what this consultant always does: nothing is remembered until you press the button. Remembered again from a project, its new value takes the place of its old one."),
      view.candidates.length
        ? [
            h("div", { class: "table-wrap" }, table(["", "What", "In memory"], rows, { class: "memory-candidates" })),
            mayEdit ? h("div", { class: "row", style: "margin-top:8px" }, field("Remember for", target), name, h("button", { class: "primary", onclick: send }, "Remember ticked")) : null,
          ]
        : h("p", { class: "muted" }, "Nothing checked yet to remember."),
    );
  };

  const draw = () => {
    if (seq !== renderSeq) return;
    setChildren(
      box,
      panel(
        "Consultant memory",
        h("p", { class: "hint" }, "What people accepted on earlier projects of this project's design consultant (or client), proposed here by BuildMetric's own code: nothing is sent, and it works with the AI off. A proposal changes nothing until you accept it; then the entry keeps a review note, and its lines stay NEEDS REVIEW until you check it on this project. What memory proposes is not asked of the AI."),
        consultantRow(),
        notice,
        recallsPart(),
        teachPart(),
      ),
    );
  };
  draw();
}

export async function viewMemory() {
  if (!state.memoryId) {
    const list = await api("GET", "/api/memory");
    return panel(
      "Consultant memory",
      h("p", { class: "hint" }, "Each design consultant's (or client's) conventions, remembered by a person from checked projects. Choose a consultant on a project's Prepare tab to have its memory proposed there."),
      list.length
        ? table(["Consultant", "Conventions", "Projects"], list.map((c) => h("tr", {}, h("td", {}, h("a", { href: `#/memory/${encodeURIComponent(c.id)}` }, c.name)), h("td", { class: "num" }, c.broken ? "cannot be read" : c.conventions), h("td", { class: "num" }, c.broken && allowed("settings") ? h("button", { class: "danger", onclick: async () => {
          if (!(await ask(`Delete the record of ${c.name || c.id}? It cannot be read, so nothing of it can be kept.`, { yes: "Delete", danger: true }))) return;
          try {
            await api("DELETE", `/api/memory/${encodeURIComponent(c.id)}`);
          } catch (e) {
            toastError(e.message);
          }
          route();
        } }, "Delete") : c.projects ?? ""))), { num: ["Conventions", "Projects"] })
        : h("p", { class: "muted" }, "Nothing remembered yet."),
    );
  }
  const mid = state.memoryId;
  const seq = renderSeq;
  let c = await api("GET", `/api/memory/${encodeURIComponent(mid)}`);
  const owner = allowed("settings");
  const root = h("div");
  const notice = h("div");
  const act = async (method, path, body) => {
    try {
      return await api(method, `/api/memory/${encodeURIComponent(mid)}${path}`, body);
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };
  const forget = async (body, what) => {
    if (!(await ask(`Forget ${what}? Projects keep what they accepted from it, with its review notes.`, { yes: "Forget", danger: true }))) return;
    const r = await act("POST", "/forget", body);
    if (!r) return;
    c = r;
    setChildren(notice, h("p", { class: "notice" }, `${r.forgotten} convention(s) forgotten.`));
    draw();
  };
  const draw = () => {
    if (seq !== renderSeq) return;
    const ticks = new Map();
    const name = h("input", { value: c.name, "aria-label": "Consultant's name" });
    const projectLink = (src) => (src.project ? h("a", { href: projectHash(src.project, "prepare") }, src.name) : h("span", { class: "muted" }, src.name));
    const kinds = c.kinds.map((k) =>
      k.conventions.length
        ? [
            h("h3", {}, `${k.title} (${k.conventions.length})`),
            h(
              "div",
              { class: "table-wrap", style: "max-height:none" },
              table(
                [owner ? "" : null, "What", "Remembered", "Projects"].filter((x) => x !== null),
                k.conventions.map((conv) => {
                  const tick = h("input", { type: "checkbox", "aria-label": conv.label });
                  ticks.set(conv.key, tick);
                  return h(
                    "tr",
                    { "data-key": conv.key },
                    owner ? h("td", {}, tick) : null,
                    h("td", {}, conv.label),
                    h("td", {}, conv.variants.map((v) => h("div", {}, h("strong", {}, v.text), h("span", { class: "notes" }, " from ", v.sources.map((src, i) => [i ? ", " : "", projectLink(src)]))))),
                    h("td", { class: "num" }, conv.projects),
                  );
                }),
                { num: ["Projects"] },
              ),
            ),
          ]
        : null,
    );
    const total = Object.values(c.counts).reduce((a, b) => a + b, 0);
    setChildren(
      root,
      panel(
        c.name,
        h("p", { class: "notes" }, `Created ${new Date(c.created).toLocaleString()}${c.by ? ` by ${c.by}` : ""}. ${total} convention(s). Matched to new projects by ${c.layers} layer name(s)${c.prefixes.length ? ` and drawing numbers starting ${c.prefixes.join(", ")}` : ""}.`),
        c.projects.length ? h("p", {}, "Learnt from: ", c.projects.map((p, i) => [i ? ", " : "", h("a", { href: projectHash(p.id, "prepare") }, p.name)])) : null,
        owner
          ? h(
              "div",
              { class: "row" },
              field("Name", name),
              h("button", { onclick: async () => {
                const r = await act("PATCH", "", { name: name.value });
                if (r) {
                  c = r;
                  draw();
                }
              } }, "Rename"),
              c.projects.length
                ? (() => {
                    const which = h("select", { "aria-label": "Project to forget" }, c.projects.map((p) => h("option", { value: p.id }, p.name)));
                    return [field("Forget all a project gave", which), h("button", { onclick: () => forget({ project: which.value }, `everything remembered from ${which.selectedOptions[0]?.textContent}`) }, "Forget")];
                  })()
                : null,
              h("button", { class: "danger", onclick: async () => {
                if (!(await ask(`Delete ${c.name}'s memory? Projects keep what they accepted from it; it proposes nothing more.`, { yes: "Delete", danger: true }))) return;
                if (await act("DELETE", "")) location.hash = "#/memory";
              } }, "Delete this memory"),
            )
          : h("p", { class: "muted" }, "Only an owner can rename, forget or delete."),
        notice,
      ),
      panel(
        "Conventions",
        total ? kinds : h("p", { class: "muted" }, "Nothing remembered."),
        owner && total
          ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: () => {
              const keys = [...ticks].filter(([, t]) => t.checked).map(([key]) => key);
              if (!keys.length) return toast("Tick what to forget first.");
              forget({ keys }, `${keys.length} convention(s)`);
            } }, "Forget ticked"))
          : null,
      ),
      c.log.length ? panel(null, h("details", {}, h("summary", {}, "History"), h("ul", { class: "issues notes" }, c.log.map((line) => h("li", {}, `${new Date(line.at).toLocaleString()}${line.by ? `, ${line.by}` : ""}: ${line.what}`))))) : null,
    );
  };
  draw();
  return root;
}
