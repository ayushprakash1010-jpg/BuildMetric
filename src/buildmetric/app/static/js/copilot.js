// Copilot (AI, Phase 4): questions about the open project in plain words, answered from
// BuildMetric's own data, in a drawer that stays open across the tabs. The server looks up what a
// question names, asks the AI once or twice and checks the answer (cites, figures); a list the AI
// wants shown is run by the server and shown as BuildMetric's rows; a change it proposes changes
// nothing until a person applies it here. Answers are text, never inserted as HTML.

import { AI_OFF, clientDataBlocked } from "./ai.js";
import { allowed, api, needsSignIn, projectUrl } from "./api.js";
import { appendAll, h, table } from "./dom.js";
import { render } from "./layout.js";
import { openItem, showLines, showRow } from "./links.js";
import { toast, toastError } from "./messages.js";
import { go, loadProject } from "./router.js";
import { flush, saveFirst, takeoffNow } from "./saving.js";
import { state } from "./state.js";

export const copilot = { pid: null, open: false, view: null, cid: null, timer: null, notice: null, sending: false, draft: "", seen: "" };
const CITE_WORDS = { line: "", item: "Item ", entry: "", level: "Level ", drawing: "Drawing ", shape: "", finding: "", rule: "Rule " };
const CHANGE_WORDS = { proposed: "Proposed", applied: "Applied", dismissed: "Dismissed", refused: "Not applied" };

export function renderCopilot() {
  const button = document.getElementById("copilot-toggle");
  const box = document.getElementById("copilot");
  const here = Boolean(state.pid) && !needsSignIn();
  if (copilot.pid !== state.pid) {
    clearTimeout(copilot.timer);
    Object.assign(copilot, { pid: state.pid, view: null, cid: null, notice: null, draft: "", seen: "" });
    if (copilot.open && here) loadCopilot();
  }
  const open = copilot.open && here;
  box.hidden = !open;
  button.hidden = !here || open; // the drawer has its own close button
  document.body.classList.toggle("with-copilot", open);
  button.setAttribute("aria-expanded", String(open));
  placeCopilot();
}

// The drawer starts below the top bar, which wraps to two lines on a narrow window.
export function placeCopilot() {
  const bar = document.querySelector(".topbar");
  if (bar) document.documentElement.style.setProperty("--topbar-height", `${bar.offsetHeight}px`);
}

export function toggleCopilot() {
  copilot.open = !copilot.open;
  renderCopilot();
  if (copilot.open) loadCopilot();
}

async function loadCopilot(cid = copilot.cid) {
  const pid = state.pid;
  if (!pid) return;
  try {
    const view = await api("GET", projectUrl(cid ? `/copilot/${encodeURIComponent(cid)}` : "/copilot"));
    if (pid !== state.pid) return;
    copilot.view = view;
    copilot.cid = view.conversation?.id ?? null;
  } catch (e) {
    if (pid !== state.pid) return;
    if (cid && e.status === 404) return loadCopilot(null);
    copilot.notice = h("p", { class: "err" }, e.message);
  }
  drawCopilot();
  pollCopilot();
}

// While a question of this conversation is being answered, it is asked for every 1.5 seconds.
function pollCopilot() {
  clearTimeout(copilot.timer);
  const turns = copilot.view?.conversation?.turns || [];
  if (!copilot.open || !turns.some((t) => t.status === "asking")) return;
  const pid = state.pid;
  copilot.timer = setTimeout(() => {
    if (copilot.open && pid === state.pid) loadCopilot();
  }, 1500);
}

export async function askCopilot(question) {
  copilot.sending = true;
  drawCopilot();
  try {
    await saveFirst();
    copilot.view = await api("POST", projectUrl("/copilot"), { question, conversation: copilot.cid });
    copilot.cid = copilot.view.conversation.id;
    copilot.notice = null;
    copilot.draft = "";
  } catch (e) {
    copilot.notice = h("p", { class: "err" }, e.message);
  }
  copilot.sending = false;
  drawCopilot();
  pollCopilot();
}

async function decideCopilot(changes, apply) {
  try {
    await saveFirst();
    const r = await api("POST", projectUrl(`/copilot/${encodeURIComponent(copilot.cid)}/decide`), { keys: changes.map((c) => c.key), apply });
    copilot.view = r;
    const d = r.done;
    const refused = Object.entries(d.refused);
    const drawing = (did) => state.meta.drawings.find((x) => x.id === did);
    copilot.notice = h(
      "div",
      {},
      h("p", { class: "notice" },
        apply ? `${d.applied.length} applied. ` : `${changes.length} dismissed. `,
        d.model_changed ? "The model has them with a review note: their lines stay NEEDS REVIEW until you clear it. " : null,
        d.drawings.length ? ["Names and tags are on the drawing now: apply it to its level again to bring them into the model (",
          d.drawings.map((did, i) => [i ? "; " : "", h("a", { onclick: () => go("drawings", did) }, drawing(did)?.filename ?? did)]), "). "] : null),
      refused.length ? h("ul", { class: "issues" }, refused.map(([key, why]) => h("li", { class: "warn" }, `${changes.find((c) => c.key === key)?.text ?? key}: ${why}.`))) : null,
    );
    if (d.model_changed || d.drawings.length) {
      await loadProject(state.pid); // the takeoff shown is dropped (modelChanged)
      state.evidence = null;
      render(); // the page shows the project as it is now
    }
  } catch (e) {
    copilot.notice = h("p", { class: "err" }, e.message);
  }
  drawCopilot();
}

/** Opens what an answer points to: a takeoff line, an item, an entry's row, a drawing. */
async function openRef(r) {
  await flush();
  if (r.kind === "line") return openLine(r.ref);
  if (r.kind === "item") return openItem(r.ref);
  if (r.kind === "level") return go("levels");
  if (r.kind === "rule") return go("project");
  if (r.kind === "drawing") return go("drawings", r.ref);
  if (r.kind === "shape") return go("drawings", r.drawing);
  if (r.kind === "finding") return go("check");
  return showRow(r.ref);
}

async function openLine(ref) {
  let result = state.result;
  if (!result) {
    try {
      result = await takeoffNow();
    } catch (e) {
      return toastError(e.message);
    }
  }
  const found = result.items.flatMap((item) => item.lines.filter((ln) => ln.id === ref).map((ln) => ({ item, ln })));
  if (!found.length) return toast(`${ref} is not in the takeoff now.`);
  showLines(found);
}

function refButton(r) {
  const title = { line: "Open the line in the Takeoff tab", item: "Open the item's lines", drawing: "Open the drawing", shape: "Open the drawing it is on", finding: "Open the Check tab", level: "Open the Project tab", rule: "Open the Project tab" }[r.kind] || "Open its row";
  return h("button", { class: "small", type: "button", title, onclick: () => openRef(r) }, `${CITE_WORDS[r.kind] ?? ""}${r.ref}`);
}

function copilotTable(found) {
  const t = found.table;
  if (!t) return null;
  const rows = t.rows.map((cells, i) => {
    const opens = t.opens?.[i];
    return h("tr", opens ? { class: "clickable", title: "Open it", onclick: () => openRef(opens) } : {}, cells.map((c) => h("td", {}, c)));
  });
  return h("div", { class: "cp-table table-wrap" }, table(t.columns, rows), t.more ? h("p", { class: "cp-meta" }, `${t.more} more row(s) not shown.`) : null);
}

// A change over a filter: the entries BuildMetric found for it (by code), each as it is now and as
// it would be, and those it leaves as they are. Applied in one decision, or not at all.
function bulkPreview(c) {
  const left = c.skipped || [];
  return h("div", { class: "cp-bulk", "data-bulk": c.key },
    h("p", { class: "cp-meta" }, `BuildMetric found ${c.matched.length} by the filter; ${c.entries.length} would change, each with a review note. Applied together, or not at all: if any of them changes first, it is refused.`),
    h("ul", { class: "cp-entries" }, c.entries.map((e) => h("li", {}, h("a", { onclick: () => showRow(e.target) }, e.target), ` ${e.text.replace(/^[^:]*: /, "")}`))),
    left.length ? h("details", {}, h("summary", { class: "cp-meta" }, `Left as they are (${left.length})`), h("ul", { class: "issues" }, left.map((x) => h("li", {}, `${x.text}: ${x.why}.`)))) : null);
}

function drawTurn(conversation, turn) {
  const mayEdit = allowed("project.edit");
  const when = turn.at ? new Date(turn.at).toLocaleString() : "";
  const parts = [h("p", { class: "cp-q" }, turn.question), h("p", { class: "cp-meta" }, `${turn.by ? `${turn.by}, ` : ""}${when}`)];
  if (turn.status === "asking") parts.push(h("p", { class: "muted" }, "Answering… BuildMetric looks up what you named, then asks the AI once or twice."));
  if (turn.status === "failed" || turn.status === "interrupted") parts.push(h("p", { class: "warn" }, turn.message || "Not answered."));
  if (turn.status === "answered") {
    parts.push(h("p", { class: "cp-a" }, turn.answer || h("span", { class: "muted" }, "(no answer)")));
    // The answer may say a change is proposed: what BuildMetric did not take is said beside it.
    const refused = turn.set_aside.filter((x) => x.change);
    if (refused.length) {
      parts.push(h("div", { class: "warn", "data-not-proposed": "" },
        turn.changes.length ? `${refused.length} more change(s) the AI asked for are not proposed: BuildMetric did not take them.` : "Whatever the answer says, no change is proposed: BuildMetric did not take what the AI asked for.",
        h("ul", { class: "issues" }, refused.map((x) => h("li", {}, `${x.text}: ${x.why}.`)))));
    }
    if (turn.unsure) parts.push(h("p", { class: "cp-meta" }, `Not in BuildMetric's data: ${turn.unsure}`));
    if (turn.figures.length) parts.push(h("p", { class: "warn", "data-figures": "" }, `Figures not in BuildMetric's data (the AI's own, not computed by BuildMetric): ${turn.figures.join(", ")}. Check them before you rely on them.`));
    if (turn.cites.length) parts.push(h("div", { class: "cp-cites" }, turn.cites.map(refButton)));
    if (turn.cites_dropped.length) parts.push(h("p", { class: "cp-meta" }, `Cited but not in what BuildMetric sent, so left out: ${turn.cites_dropped.join(", ")}.`));
    for (const found of turn.shown) {
      parts.push(h("h4", {}, `${found.title} (BuildMetric's rows)`), found.error ? h("p", { class: "warn" }, `Not found: ${found.error}`) : copilotTable(found));
    }
    const proposed = turn.changes.filter((c) => c.status === "proposed");
    for (const c of turn.changes) {
      parts.push(h("div", { class: `cp-change ${c.status}`, "data-change": c.key },
        h("div", {}, h("strong", {}, c.text)),
        c.why ? h("div", { class: "cp-meta" }, c.why) : null,
        c.warnings.map((w) => h("div", { class: "warn" }, w)),
        c.op === "set_where" ? bulkPreview(c) : null,
        h("div", { class: "row" },
          h("span", { class: "cp-meta" }, CHANGE_WORDS[c.status], c.decided?.by ? ` by ${c.decided.by}` : "", c.decided?.why ? `: ${c.decided.why}` : ""),
          c.status === "proposed" && mayEdit ? [
            h("button", { class: "small primary", type: "button", onclick: () => decideCopilot([c], true) }, c.op === "set_where" ? `Apply to all ${c.entries.length}` : "Apply"),
            h("button", { class: "small", type: "button", onclick: () => decideCopilot([c], false) }, "Dismiss"),
          ] : null)));
    }
    if (proposed.length > 1 && mayEdit) parts.push(h("div", { class: "row" }, h("button", { type: "button", onclick: () => decideCopilot(proposed, true) }, `Apply all ${proposed.length}`)));
    if (turn.changes.length && !mayEdit) parts.push(h("p", { class: "cp-meta" }, "Your role cannot change the project: someone who may edit it applies these."));
    const aside = turn.set_aside.filter((x) => !x.change);
    if (aside.length) {
      parts.push(h("details", {}, h("summary", { class: "cp-meta" }, `Set aside by BuildMetric (${aside.length})`),
        h("ul", { class: "issues" }, aside.map((x) => h("li", {}, `${x.text}: ${x.why}.`)))));
    }
    const chars = turn.sent.reduce((n, x) => n + x.chars, 0);
    parts.push(h("details", { class: "cp-sent" },
      h("summary", { class: "cp-meta" }, turn.requests ? `Sent: ${chars.toLocaleString()} characters · ${turn.requests} request(s)` : "Answered from an earlier answer: nothing sent"),
      h("ul", { class: "issues cp-meta" }, turn.sent.map((x) => h("li", {}, `${x.what}${x.chars ? ` (${x.chars.toLocaleString()} characters)` : ""}`)),
        turn.looked.filter((f) => f.error).map((f) => h("li", {}, `${f.title}: ${f.error}`)))));
  }
  return h("div", { class: "cp-turn", "data-turn": turn.id }, parts);
}

function drawCopilot() {
  const box = document.getElementById("copilot");
  if (box.hidden) return;
  const view = copilot.view;
  const conversation = view?.conversation;
  const select = h("select", { "aria-label": "Conversation", onchange: (e) => {
    copilot.cid = e.target.value || null;
    copilot.notice = null;
    if (copilot.cid) loadCopilot(copilot.cid);
    else {
      copilot.view = { ...copilot.view, conversation: null };
      drawCopilot();
    }
  } },
  h("option", { value: "" }, "New conversation"),
  (view?.conversations || []).map((c) => h(
    "option",
    { value: c.id, title: `${c.title} (${c.questions})`, selected: c.id === copilot.cid ? true : null },
    `${c.title.length > 48 ? `${c.title.slice(0, 45)}…` : c.title} (${c.questions})`,
  )));
  const head = h("header", {}, h("h2", {}, "Copilot"), select, h("button", { class: "small", type: "button", title: "Close", onclick: toggleCopilot }, "×"));
  const turns = h("div", { class: "cp-turns" });
  const ai = view?.ai;
  let blocked = null;
  if (!view) blocked = h("p", { class: "muted" }, "Loading…");
  else if (!ai.enabled) blocked = h("p", { class: "muted" }, AI_OFF);
  else if (!ai.consent) blocked = h("p", { class: "muted" }, "AI is not allowed for this project. ", h("a", { onclick: () => go("prepare") }, "An owner allows it on the Prepare tab"), ".");
  else if (ai.blocked) blocked = clientDataBlocked();
  else if (!allowed("project.ai")) blocked = h("p", { class: "muted" }, "Your role cannot ask the AI helper; you can read the conversations.");
  appendAll(turns, [
    conversation ? null : h("div", {},
      h("p", { class: "hint" }, "Ask about this project in plain words: why a line needs review, which rooms have no skirting, how an item was measured, why an opening was not deducted. You can ask for a change too (set the plaster height to 3000 on GF, name space S5 STORE): it is proposed, and changes nothing until someone who may edit the project applies it."),
      h("p", { class: "hint" }, "Answers come from BuildMetric's own data; every quantity is BuildMetric's. Lists are shown as BuildMetric's rows, and figures the AI wrote that are not in the data are pointed out.")),
    conversation ? conversation.turns.map((t) => drawTurn(conversation, t)) : null,
    copilot.notice,
  ]);
  const asking = Boolean(view?.asking);
  const text = h("textarea", { id: "copilot-question", placeholder: "Ask about this project…", maxlength: 1000, disabled: Boolean(blocked) || copilot.sending ? true : null, oninput: (e) => { copilot.draft = e.target.value; } });
  text.value = copilot.draft;
  const submit = (e) => {
    e.preventDefault();
    const question = text.value.trim();
    if (question && !copilot.sending) askCopilot(question);
  };
  text.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) submit(e);
  });
  const full = (conversation?.turns.length ?? 0) >= 40;
  const form = h("form", { onsubmit: submit },
    blocked,
    full ? h("p", { class: "cp-meta" }, "This conversation is full: start a new one.") : null,
    text,
    h("div", { class: "row" },
      h("button", { class: "primary", type: "submit", disabled: Boolean(blocked) || copilot.sending || asking || full ? true : null }, asking ? "Answering…" : "Ask"),
      h("span", { class: "cp-meta" }, "Ctrl+Enter")),
    ai ? h("p", { class: "cp-meta" },
      `Sent to ${ai.model} with this project's consent: an overview of the project and what the question names (model entries, the takeoff's lines and quantities, the rule set, the check's findings, drawings as read). Never rates, amounts or pictures. ${ai.requests_last_day} request(s) for this project in the last 24 hours.`) : null);
  const before = box.querySelector(".cp-turns")?.scrollTop ?? 0;
  box.replaceChildren(head, turns, form);
  // A new turn or answer scrolls the conversation to its end; otherwise it stays where it was.
  const now = JSON.stringify(conversation ? [conversation.id, conversation.turns.map((t) => t.status)] : null);
  turns.scrollTop = now !== copilot.seen ? turns.scrollHeight : before;
  copilot.seen = now;
}
