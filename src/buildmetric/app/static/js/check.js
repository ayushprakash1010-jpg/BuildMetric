// The check before issue: findings by BuildMetric's own checks (free, nothing sent) and, when a
// person asks, the AI's doubts. A finding changes nothing: it says where to look.

import { AI_OFF, aiBlocked, clientDataBlocked, RUN_WORDS } from "./ai.js";
import { allowed, api, projectUrl } from "./api.js";
import { askCopilot, copilot, renderCopilot } from "./copilot.js";
import { h, panel, s, setChildren, table } from "./dom.js";
import { renderSeq } from "./layout.js";
import { evidence, jumpButtons } from "./links.js";
import { ask, toast, toastError } from "./messages.js";
import { go, reloadProject, scrollWhenShown } from "./router.js";
import { refreshReadiness, saveFirst } from "./saving.js";

const CHECK_LEVELS = {
  block: ["Must be fixed", "s-ERROR", "Lines are left out of the totals, or the takeoff cannot run, until these are fixed. They cannot be set aside."],
  check: ["Check before issuing", "s-WARNING", "Look at each: fix it where it points, or set it aside with a note if it is right as it is."],
  info: ["For information", "s-INFO", "Nothing needs doing; worth a look before issuing."],
};
const DOUBT_WORDS = {
  checked: ["AI · checked", "s-CALCULATED", "The AI doubts it, and BuildMetric's own data (the item's words, the drawing's text) says the same."],
  read_once: ["AI · read once", "s-WARNING", "Only the AI doubts it; nothing BuildMetric holds confirms it."],
};

export async function viewCheck() {
  const seq = renderSeq;
  const head = h("div");
  const ai = h("div");
  const list = h("div");
  const root = h("div", {}, head, ai, list);
  let view = await api("GET", projectUrl("/check"));
  if (seq !== renderSeq) return;
  await evidence();
  let plan = null;
  let shown = "";
  let shownHead = "";
  let shownAi = "";

  const act = async (method, path, body) => {
    try {
      await saveFirst();
      view = await api(method, projectUrl(path), body);
      draw();
      refreshReadiness(); // the next-step guide counts what is set aside, as this tab does
      return view;
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };

  const drawHead = () => {
    const c = view.counts;
    const now = JSON.stringify([view.ready, c]);
    if (now === shownHead) return;
    shownHead = now;
    setChildren(head, panel(
      "Check before issue",
      h("p", { class: "hint" }, "BuildMetric's own checks run each time this tab opens: the takeoff's lines and issues, the drawings against the model, values that look like a slip of the keyboard, the BOQ's own words. They cost nothing and send nothing. The AI can also look at what only reading words and pictures can (below). A finding changes nothing: fix it where it points, or set it aside with a note."),
      h("p", {},
        view.ready ? h("span", { class: "badge s-CALCULATED" }, "Nothing must be fixed") : h("span", { class: "badge s-ERROR" }, `${c.block} must be fixed`),
        ` ${c.check} to check, ${c.info} for information${c.seen ? `, ${c.seen} set aside` : ""}. `,
        view.ready ? "Verify the lines and confirm the rule set before you issue the workbook." : "Lines are left out of the totals until these are fixed."),
      h("div", { class: "row" },
        h("button", { onclick: async () => { plan = null; shownAi = ""; await act("GET", "/check"); } }, "Check again"),
        h("button", { onclick: () => go("takeoff") }, "Takeoff and export")),
    ));
  };

  const drawAi = () => {
    const a = view.ai;
    const run = a.run;
    const now = JSON.stringify([
      a.enabled,
      Boolean(a.consent),
      a.live,
      a.requests_last_day,
      run?.id,
      run?.status,
      run?.message,
      run?.resume_at,
      run?.steps?.map((x) => [x.id, x.status, x.message, x.look]),
      plan,
    ]);
    if (now === shownAi) return;
    shownAi = now;
    if (!a.enabled) return setChildren(ai, panel("Check with AI", h("p", { class: "muted" }, AI_OFF)));
    if (!a.consent) return setChildren(ai, panel("Check with AI", aiBlocked() || h("p", { class: "muted" }, "AI is not allowed for this project. ", h("a", { onclick: () => go("prepare") }, "Allow it on the Prepare tab"), ".")));
    if (a.blocked) return setChildren(ai, panel("Check with AI", clientDataBlocked()));
    const may = allowed("project.ai");
    if (a.live) {
      const done = run.steps.filter((x) => !["todo", "running"].includes(x.status)).length;
      return setChildren(ai, panel(
        `AI check: ${RUN_WORDS[run.status].toLowerCase()}, ${done} of ${run.steps.length} step(s)`,
        run.message ? h("p", { class: "warn" }, run.message) : null,
        run.resume_at ? h("p", {}, `It goes on by itself after ${new Date(run.resume_at).toLocaleString()}, while BuildMetric runs.`) : h("p", { class: "hint" }, "You can close this page; the check goes on while BuildMetric runs. Its doubts appear below as they come."),
        h("progress", { max: run.steps.length, value: done, style: "width:100%" }),
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { onclick: () => act("POST", "/ai/stop"), disabled: !may }, "Stop"),
          run.status === "waiting" ? h("button", { onclick: () => act("POST", "/check/ai/resume"), disabled: !may }, "Try again now") : null),
      ));
    }
    const last = run
      ? h("p", { class: "notes" },
        `Last AI check: ${RUN_WORDS[run.status].toLowerCase()}, ${new Date(run.started).toLocaleString()}${run.by ? ` by ${run.by}` : ""}, model ${run.model}. `,
        run.message ? h("span", { class: "warn" }, run.message) : null,
        ["stopped", "failed", "queued", "running", "waiting"].includes(run.status) || run.steps.some((x) => x.status === "failed")
          ? h("button", { class: "small", onclick: () => act("POST", "/check/ai/resume"), disabled: !may }, "Go on with it")
          : null)
      : null;
    const start = async (e) => {
      e.target.disabled = true;
      if (!(await act("POST", "/check/ai"))) e.target.disabled = false;
      plan = null;
      shownAi = "";
    };
    const steps = (p) => h("div", { class: "table-wrap", style: "max-height:30vh" }, table(
      ["What is checked", "Questions", "What is sent"],
      p.steps.map((x) => h("tr", {},
        h("td", {}, x.title),
        h("td", { class: "num" }, x.questions),
        h("td", {}, x.sends || h("span", { class: "muted" }, x.message || "nothing"), x.look === "needed" ? h("div", {}, h("a", { onclick: () => go("prepare") }, "Look at the page on the Prepare tab")) : null))),
      { num: ["Questions"] },
    ));
    const body = plan
      ? [
        h("p", {}, `${plan.questions} question(s) to the AI at most; questions answered before (by preparing, or an earlier check) are not sent again. Sent for this project in the last 24 hours: ${a.requests_last_day}.`),
        h("p", { class: "hint" }, "Sent with the project's consent: the BOQ items' numbers, units, descriptions, calculators and the quantities and line statuses BuildMetric computed; the words of the general notes; parts of applied plans with the names and tags no text on them confirms. Never rates, amounts, or a page that shows prices."),
        plan.steps.length ? steps(plan) : null,
        h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: start, disabled: !may || !plan.questions }, "Check with AI")),
      ]
      : h("p", { class: "muted" }, "Looking at what there is to check… (nothing is sent)");
    setChildren(ai, panel("Check with AI", last, body));
    if (!plan) {
      const asked = view;
      api("GET", projectUrl("/check/plan")).then((r) => {
        plan = r;
        if (asked === view && seq === renderSeq) drawAi();
      }).catch((e) => setChildren(ai, panel("Check with AI", h("p", { class: "err" }, e.message))));
    }
  };

  const seen = async (findings, yes) => {
    let note = null;
    if (yes) {
      note = await ask(`Set aside ${findings.length} finding(s)? Why are they right as they are (optional)?`, { yes: "Set aside", input: { label: "Why they are right as they are", placeholder: "optional" } });
      if (note === null) return;
    }
    await act("PUT", "/check/seen", { keys: findings.map((f) => f.key), seen: yes, note });
  };

  const crop = (f) => {
    const size = view.pages[f.drawing];
    if (!size || !f.boxes.length) return null;
    const pad = f.boxes.length > 1 ? 10 : 25;
    const x0 = Math.max(0, Math.min(...f.boxes.map((b) => b[0])) - pad);
    const y0 = Math.max(0, Math.min(...f.boxes.map((b) => b[1])) - pad);
    const x1 = Math.min(size[0], Math.max(...f.boxes.map((b) => b[2])) + pad);
    const y1 = Math.min(size[1], Math.max(...f.boxes.map((b) => b[3])) + pad);
    return s(
      "svg",
      { class: "ai-crop", viewBox: `${x0} ${y0} ${x1 - x0} ${y1 - y0}`, role: "img", "aria-label": "Where on the drawing" },
      s("image", { href: projectUrl(`/drawings/${encodeURIComponent(f.drawing)}/page.png`), x: 0, y: 0, width: size[0], height: size[1] }),
      f.boxes.map((b) => s("rect", { class: "ov-highlight", x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1] })),
    );
  };
  const askCopilotFinding = (f) => {
    const about = f.items?.length ? ` (BOQ item(s) ${f.items.join(", ")})` : "";
    const reason = f.reasons?.length ? ` — ${f.reasons[0]}` : "";
    const q = `How should I resolve this check finding${about}: "${f.text}"${reason}?`;
    copilot.cid = null;
    copilot.open = true;
    copilot.notice = null;
    renderCopilot();
    if (!copilot.sending) askCopilot(q);
  };
  // A fix done by code on this click (the server checks it is still offered, then checks again).
  const fix = async (f, x) => {
    if (x.action === "open_ruleset") {
      go("project");
      scrollWhenShown("ruleset-panel");
      return;
    }
    try {
      await saveFirst();
      const r = await api("POST", projectUrl("/check/fix"), { key: f.key, action: x.action, value: x.value });
      await reloadProject();
      view = r;
      draw();
    } catch (e) {
      if (e.status === 409 && x.action === "apply_drawing" && f.drawing) {
        toast(`${e.message}\n\nOpening the drawing: apply it there.`);
        go("drawings", f.drawing);
      } else {
        toastError(e.message);
      }
    }
  };
  const fixButtons = (f) => (f.fixes || []).filter((x) => allowed(x.action === "open_ruleset" ? "project.confirm" : "project.edit")).map((x) =>
    h("button", { class: "small primary", "data-fix": x.action, title: x.action === "switch_calculator" ? "Its lines stay to be reviewed (a review note) until you clear it" : null, onclick: () => fix(f, x) }, x.label));
  const jumps = (f) => {
    const out = [...fixButtons(f), ...jumpButtons(f)];
    if (view.ai.enabled && view.ai.consent && allowed("project.ai") && f.severity !== "info") {
      out.push(h("button", { class: "small", title: "Ask Copilot how to resolve this finding (uses 1 AI request)", onclick: () => askCopilotFinding(f) }, "Ask Copilot"));
    }
    return out;
  };
  const source = (f) => {
    if (f.source !== "ai") return h("span", { class: "badge s-INFO", title: "Found by BuildMetric's own checks" }, "BuildMetric");
    const [label, cls, help] = DOUBT_WORDS[f.verdict] || DOUBT_WORDS.read_once;
    return h("span", { class: `badge ${cls}`, title: help }, label);
  };
  // A column of pictures only where a finding of the table has a place on a drawing.
  const findings = (found, setAside, attrs = {}) => {
    const pictures = found.some((f) => f.drawing && f.boxes.length && view.pages[f.drawing]);
    return table(pictures ? ["", "Finding", ""] : ["Finding", ""], found.map((f) => row(f, setAside, pictures)), attrs);
  };
  const row = (f, setAside, pictures) => h(
    "tr",
    { "data-key": f.key, "data-code": f.code },
    pictures ? h("td", { class: "ai-crop-cell" }, crop(f)) : null,
    h("td", {},
      source(f), " ", h("strong", {}, f.text),
      f.reasons.length ? h("ul", { class: "issues notes" }, f.reasons.map((r) => h("li", {}, r))) : null,
      f.seen ? h("div", { class: "notes" }, `Set aside${f.seen.by ? ` by ${f.seen.by}` : ""}, ${new Date(f.seen.at).toLocaleString()}${f.seen.note ? `: ${f.seen.note}` : "."}`) : null,
      f.stale ? h("div", { class: "warn" }, `No longer fits: ${f.stale}.`) : null),
    h("td", { class: "nowrap" }, h("div", { class: "row" },
      jumps(f),
      setAside && f.severity !== "block" && allowed("project.verify")
        ? h("button", { class: "small", onclick: () => seen([f], !f.seen) }, f.seen ? "Bring back" : "Set aside…")
        : null)),
  );

  const drawList = () => {
    const now = JSON.stringify([Boolean(view.ai.enabled), Boolean(view.ai.consent), view.findings.map((f) => [f.key, Boolean(f.seen)]), view.no_longer.map((f) => f.key), view.checked, view.not_checked]);
    if (now === shown) return;
    shown = now;
    const open = view.findings.filter((f) => !f.seen);
    const aside = view.findings.filter((f) => f.seen);
    const groups = Object.entries(CHECK_LEVELS).map(([level, [label, cls, help]]) => {
      const found = open.filter((f) => f.severity === level);
      if (!found.length) return null;
      const free = found.filter((f) => f.severity !== "block");
      return [
        h("h3", {}, h("span", { class: `badge ${cls}` }, label), ` ${found.length}`),
        h("p", { class: "hint" }, help),
        h("div", { class: "table-wrap", style: "max-height:none" }, findings(found, true, { class: "ai-proposals check-findings" })),
        level === "info" && free.length > 1 && allowed("project.verify")
          ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { onclick: () => seen(free, true) }, `Set aside all ${free.length}…`))
          : null,
      ];
    });
    setChildren(
      list,
      panel(`Findings: ${open.length}`, open.length ? groups : h("p", { class: "muted" }, "Nothing found by the checks below. That is not a verification: what was not checked is listed too.")),
      aside.length ? panel(null, h("details", {}, h("summary", {}, `Set aside (${aside.length})`), h("div", { class: "table-wrap" }, findings(aside, true, { class: "ai-proposals" })))) : null,
      view.no_longer.length ? panel(null, h("details", {}, h("summary", {}, `AI doubts that no longer fit (${view.no_longer.length})`), h("div", { class: "table-wrap" }, findings(view.no_longer, false, { class: "ai-proposals" })))) : null,
      panel("What was checked", h("ul", { class: "issues" }, view.checked.map((x) => h("li", {}, x)))),
      view.not_checked.length ? panel("What was not checked", h("ul", { class: "issues" }, view.not_checked.map((x) => h("li", { class: "warn" }, x)))) : null,
    );
  };

  const draw = () => {
    if (seq !== renderSeq) return;
    drawHead();
    drawAi();
    drawList();
  };
  draw();

  // While the AI's check goes on, it is asked for every two seconds, as long as this tab shows.
  const poll = async () => {
    if (seq !== renderSeq) return;
    if (view.ai.live) {
      try {
        const was = view.ai.live;
        view = await api("GET", projectUrl("/check"));
        if (seq !== renderSeq) return;
        if (was && !view.ai.live) { plan = null; shownAi = ""; }
        draw();
      } catch {
        // The next one may answer.
      }
    }
    setTimeout(poll, 2000);
  };
  setTimeout(poll, 1000);
  return root;
}
