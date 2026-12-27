// Prepare (AI): what the AI may read of this project, the run in the background, and its
// proposals for a person to accept or reject. Everything shown here comes from the server.

import { AI_OFF, RUN_WORDS, STEP_WORDS, VERDICTS } from "./ai.js";
import { allowed, api, projectUrl } from "./api.js";
import { ROOM_CALCULATORS } from "./constants.js";
import { datalist, h, panel, s, setChildren, table } from "./dom.js";
import { applyDrawingToModel } from "./drawings.js";
import { renderProblems, renderSeq } from "./layout.js";
import { appliedLevels } from "./links.js";
import { memoryPanel } from "./memory.js";
import { ask, toastError } from "./messages.js";
import { aiFinishes } from "./rooms.js";
import { go, loadProject } from "./router.js";
import { saveFirst } from "./saving.js";
import { state } from "./state.js";

export async function viewPrepare() {
  const seq = renderSeq;
  const head = h("div");
  const work = h("div");
  const notice = h("div");
  const finishesBox = h("div");
  const review = h("div");
  const remembered = h("div");
  const root = h("div", {}, head, remembered, work, notice, finishesBox, review);
  let view = await api("GET", projectUrl("/ai"));
  if (seq !== renderSeq) return;
  let finishesKey = "";
  const refreshFinishes = () => {
    const rooms = state.model?.rooms || [];
    const mapped = (state.model?.boq_items || []).filter((i) => ROOM_CALCULATORS.includes(i.calculator) && i.finish);
    const needFinishes = view.enabled && view.consent && mapped.length > 0
      && rooms.some((r) => mapped.some((i) => !r.finishes?.[i.calculator]));
    const next = needFinishes ? `${Boolean(view.consent)}:${rooms.length}:${mapped.map((i) => `${i.code}=${i.finish}`).join(",")}` : "";
    if (next === finishesKey) return;
    finishesKey = next;
    if (!needFinishes) return setChildren(finishesBox);
    setChildren(
      finishesBox,
      aiFinishes({
        title: "Room finishes (AI)",
        onApplied: async (n) => {
          view = await api("GET", projectUrl("/ai"));
          if (seq !== renderSeq) return;
          finishesKey = "";
          refreshFinishes();
          drawHead();
          drawWork();
          drawReview();
          if (n) setChildren(notice, h("p", { class: "notice" }, `Assigned finishes to ${n} room group(s) with review notes.`));
        },
      }),
    );
  };
  // The consultant memory works with the AI off: code proposes, nothing is sent.
  memoryPanel(remembered, seq, () => {
    plan = null; // what memory proposes is not asked of the AI
    shownWork = "";
    refreshFinishes();
    if (!view.live) drawWork();
  });
  let plan = null;
  let shown = "";
  let shownWork = "";
  const pendingApply = new Set();
  let accepting = 0;

  const act = async (method, path, body) => {
    try {
      await saveFirst();
      view = await api(method, projectUrl(path), body);
      draw();
      return view;
    } catch (e) {
      toastError(e.message);
      return null;
    }
  };

  const markClientData = async (yes, box) => {
    if (yes && view.tier !== "paid" && !(await ask("Mark this project as holding a client's real data? On the free-tier key nothing of it is sent, and a run that is going on stops.", { yes: "Mark it" }))) {
      box.checked = false;
      return;
    }
    if (await act("PUT", "/ai/client-data", { client_data: yes })) {
      state.meta.client_data = view.client_data || undefined;
      plan = null;
      shownWork = "";
      draw();
    } else {
      box.checked = !yes;
    }
  };

  const consent = async (yes) => {
    if (!yes && !(await ask("Withdraw AI for this project? A run that is going on stops. What was accepted stays.", { yes: "Withdraw", danger: true }))) return;
    if (await act("PUT", "/ai/consent", { allowed: yes })) {
      state.meta.ai = view.consent || undefined;
      plan = null;
      shownWork = "";
      draw();
    }
  };

  // applyAgain: each drawing the accepted names and tags went onto is applied again to the level it
  // is applied to (its own earlier entries replaced, never another drawing's); one the server
  // leaves to a person (409) goes to the inline row below.
  // Until its answer is in the notice, the row there is of the answer before it and is about to be
  // replaced: it cannot be pressed, or what it says of an apply would be lost with it.
  const decide = async (proposals, accept, applyAgain = false) => {
    if (accept) accepting += 1;
    notice.inert = accepting > 0;
    try {
      await decideNow(proposals, accept, applyAgain);
    } finally {
      if (accept) accepting -= 1;
      notice.inert = accepting > 0;
    }
  };

  const decideNow = async (proposals, accept, applyAgain) => {
    const r = await act("POST", "/ai/decide", { keys: proposals.map((p) => p.key), accept });
    if (!r || !accept) return;
    const d = r.done;
    const appliedNow = [];
    const notAgain = [];
    if (applyAgain) {
      for (const did of d.drawings) {
        const done = [];
        const levels = levelsOf(did);
        for (const level of levels) {
          try {
            await api("POST", projectUrl(`/drawings/${encodeURIComponent(did)}/apply`), { level, again: true });
            done.push(level);
          } catch (e) {
            if (e.status !== 409) toastError(e.message);
            notAgain.push(e.message);
          }
        }
        if (done.length) appliedNow.push([did, done.join(", "), done.length === levels.length]);
      }
    }
    if (!(await loadProject(state.pid))) return; // the project was left meanwhile
    state.evidence = null;
    renderProblems();
    plan = null; // what is left to ask has changed
    shownWork = "";
    drawWork();
    refreshFinishes();
    const name = (did) => state.meta.drawings.find((x) => x.id === did);
    const link = (did) => h("a", { onclick: () => go("drawings", did) }, `${name(did)?.filename ?? did}, page ${(name(did)?.page ?? 0) + 1}`);
    for (const did of d.drawings) {
      if (name(did)?.kind !== "elevation") pendingApply.add(did);
    }
    for (const [did, , all] of appliedNow) if (all) pendingApply.delete(did);
    const applyDrawings = [...pendingApply].filter((did) => name(did));
    const applyRows = applyDrawings.length
      ? h(
        "div",
        { class: "apply-inline" },
        datalist("dl-prepare-levels", (state.model.levels || []).map((l) => l.id)),
        applyDrawings.map((did) => {
          const entry = name(did);
          const lvl = h("input", {
            list: "dl-prepare-levels",
            style: "width:90px",
            "aria-label": `Level for ${entry?.filename ?? did}`,
            value: entry?.applied?.level || entry?.level || state.model.levels?.[0]?.id || "GF",
          });
          const status = h("span", { class: "notes" });
          const btn = h("button", {
            class: "small primary",
            disabled: !allowed("project.edit"),
            onclick: async () => {
              const target = lvl.value.trim() || "GF";
              btn.disabled = true;
              const applied = await applyDrawingToModel(did, target);
              btn.disabled = !allowed("project.edit");
              if (!applied) return;
              pendingApply.delete(did);
              status.textContent = `Applied to ${target} (${applied.notes.length} note(s)).`;
              view = await api("GET", projectUrl("/ai"));
              if (seq !== renderSeq) return;
              plan = null;
              shownWork = "";
              drawWork();
              drawReview();
              refreshFinishes();
            },
          }, "Apply to level");
          return h("div", { class: "row" }, h("span", {}, `${entry?.filename ?? did} → level:`), lvl, btn, status);
        }),
      )
      : null;
    setChildren(
      notice,
      h(
        "p",
        { class: "notice" },
        `${d.accepted.length} accepted. `,
        d.model_changed ? "The model has them with a review note; their lines stay NEEDS REVIEW until you clear the note. " : null,
        appliedNow.length ? ["Applied again: ", appliedNow.map(([did, level], i) => [i ? "; " : "", link(did), ` to ${level}`]), ". "] : null,
        d.drawings.length > appliedNow.length ? ["Names, tags, marks and schedule rows are on the drawing now: open it and apply it to its level (again) to bring them into the model: ", d.drawings.filter((did) => !appliedNow.some(([x]) => x === did)).map((did, i) => [i ? "; " : "", link(did)]), ". "] : null,
        notAgain.length ? h("span", { class: "warn" }, `Not applied in one click: ${notAgain.join("; ")}. `) : null,
        d.added.length ? ["Pages added: ", d.added.map((did, i) => [i ? "; " : "", link(did)]), ". Prepare again to read them. "] : null,
      ),
      applyRows,
      d.hints?.length ? h("ul", { class: "issues" }, d.hints.map((x) => h("li", {}, x))) : null,
      d.refused.length ? h("ul", { class: "issues" }, d.refused.map((x) => h("li", { class: "warn" }, `Not accepted: ${x.text}: ${x.why}.`))) : null,
    );
  };

  const drawHead = () => {
    const may = allowed("project.ai_consent");
    const off = !view.enabled;
    const on = Boolean(view.consent);
    setChildren(head, panel(
      "Prepare with AI",
      h("p", { class: "hint" }, "Upload the drawings (Drawings tab) and the BOQ (BOQ items tab), then press Prepare. The AI proposes what BuildMetric could not read by itself: room names, door and window tags and schedule rows, structural schedule rows with their bars, the marks of footings, columns, beams and slabs, heights from the notes and the calculator of each BOQ item. You accept or reject every proposal; quantities, bar lengths and weights are never computed by AI."),
      off ? h("p", { class: "demo-note" }, AI_OFF) : null,
      h(
        "details",
        { open: on ? null : true },
        h("summary", {}, "What is sent, and to whom"),
        h("ul", { class: "issues" },
          h("li", {}, "Sent to Google's Gemini service: pictures of parts of the plans and schedules and of other pages of the same file (title blocks and any names printed there included), the words of the general notes, and the BOQ items' numbers, units and descriptions."),
          h("li", {}, "When you check with AI (Check tab), also: each BOQ item's calculator, finish and selectors with the quantities and line statuses BuildMetric computed for it, and the names and tags held for parts of applied plans."),
          h("li", {}, "Never sent: rates, amounts, an agreement's quantities, or a page whose text shows a rate, price, cost or amount (a heading or a sum of money). Sums of money inside a description or a question are blanked. Preparing sends no quantities at all."),
          h("li", {}, "A page without text of its own (a scan) cannot be checked for prices by BuildMetric: it is sent only after a person looks at it and confirms below that it shows no rates or amounts (again for each new revision). If Tesseract is installed on this computer, the scan is also read here first and not sent if its text looks priced. Other pages of a file that are not in the project are never sent as scans."),
          h("li", {}, h("strong", {}, "With a free Gemini key, Google may use what is sent to improve its products, and people may read it."), " Allow AI only for drawings you may share in that way: ask the design consultant or the owner first."),
        ),
      ),
      h(
        "p",
        {},
        on
          ? [h("span", { class: "badge s-CALCULATED" }, "Allowed"), ` for this project since ${new Date(view.consent.at).toLocaleString()}${view.consent.by ? `, by ${view.consent.by}` : ""}. `]
          : [h("span", { class: "badge s-INFO" }, "Off"), " AI is off for this project: nothing of it is sent. "],
      ),
      may
        ? h("button", { class: on ? "danger" : "primary", disabled: off && !on, onclick: () => consent(!on) }, on ? "Withdraw" : "Allow AI for this project")
        : h("p", { class: "muted" }, "Only an owner can change this."),
      h(
        "div",
        { class: "client-data", style: "margin-top:12px" },
        h("label", {}, h("input", { type: "checkbox", id: "ai-client-data", checked: Boolean(view.client_data), disabled: !may, onchange: (e) => markClientData(e.target.checked, e.target) }), " This project holds a client's real data (the drawings or BOQ of a real job)"),
        h("p", { class: "notes" },
          "An owner's statement. Marked, nothing of the project is sent while the AI key is declared free tier (Settings), whose terms let Google use what is sent and people read it; on a key declared paid (billing on) it is sent as before. BuildMetric cannot see Google's billing: the tier is the owner's word. ",
          `The AI key is declared ${view.tier === "paid" ? "paid" : "free"} tier`,
          view.client_data ? `; this project was marked ${new Date(view.client_data.at).toLocaleString()}${view.client_data.by ? ` by ${view.client_data.by}` : ""}.` : "."),
        view.blocked ? h("p", { class: "err", id: "ai-blocked" }, `${view.blocked}.`) : null,
      ),
    ));
  };

  // A page with something on it that BuildMetric cannot read (a scan, text drawn as lines, a picture)
  // is sent only once a person looked at it for prices (and again for each revision).
  const looked = async (did, yes) => {
    try {
      await saveFirst();
      await api("PUT", projectUrl(`/ai/scans/${encodeURIComponent(did)}`), { looked: yes });
      if (!(await loadProject(state.pid))) return;
      plan = null;
      shownWork = "";
      drawWork();
    } catch (e) {
      toastError(e.message);
    }
  };
  const lookCell = (x) => {
    if (x.look === "needed") {
      return h("div", { class: "row" },
        h("button", { class: "small", onclick: () => go("drawings", x.drawing) }, "Look at it"),
        h("button", { class: "small primary", disabled: !allowed("project.ai"), onclick: async () => {
          if ((await ask("You looked at the whole page, and it shows no rates or amounts? It may then be sent to the AI service.", { yes: "It shows no prices" }))) looked(x.drawing, true);
        } }, "It shows no prices: allow it"));
    }
    if (x.look === "done") {
      const d = state.meta.drawings.find((e) => e.id === x.drawing);
      const who = d?.ai_scan?.by ? ` by ${d.ai_scan.by}` : "";
      return h("div", { class: "notes" }, `The page was looked at for prices${who}. `, h("a", { onclick: () => looked(x.drawing, false) }, "Take back"));
    }
    return null;
  };
  const stepTable = (steps, withStatus) => h("div", { class: "table-wrap", style: "max-height:40vh" }, table(
    withStatus ? ["Step", "Questions", "Status"] : ["What is read", "Questions", "What is sent"],
    steps.map((x) => h(
      "tr",
      {},
      h("td", {}, x.title),
      h("td", { class: "num" }, x.questions),
      withStatus
        ? h("td", { class: x.status === "failed" ? "err" : null }, x.status === "running" ? h("strong", {}, STEP_WORDS[x.status]) : STEP_WORDS[x.status], x.message ? h("div", { class: "notes" }, x.message) : null)
        : h("td", {}, x.sends || h("span", { class: "muted" }, x.message || "nothing"), lookCell(x)),
    )),
    { num: ["Questions"] },
  ));

  const drawWork = () => {
    const run = view.run;
    const now = JSON.stringify([
      Boolean(view.consent),
      Boolean(view.enabled),
      view.live,
      view.requests_last_day,
      run?.id,
      run?.status,
      run?.message,
      run?.resume_at,
      run?.steps?.map((x) => [x.id, x.status, x.message, x.look]),
      plan,
    ]);
    if (now === shownWork) return;
    shownWork = now;
    const may = allowed("project.ai") && view.enabled && view.consent;
    if (view.live) {
      const done = run.steps.filter((x) => !["todo", "running"].includes(x.status)).length;
      setChildren(work, panel(
        `${RUN_WORDS[run.status]}: ${done} of ${run.steps.length} step(s)`,
        run.message ? h("p", { class: "warn" }, run.message) : null,
        run.resume_at ? h("p", {}, `It goes on by itself after ${new Date(run.resume_at).toLocaleString()}, while BuildMetric runs. What was read is kept.`) : h("p", { class: "hint" }, "You can close this page; the run goes on while BuildMetric runs."),
        h("progress", { max: run.steps.length, value: done, style: "width:100%" }),
        stepTable(run.steps, true),
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { onclick: () => act("POST", "/ai/stop"), disabled: !allowed("project.ai") }, "Stop"),
          run.status === "waiting" ? h("button", { onclick: () => act("POST", "/ai/resume"), disabled: !may }, "Try again now") : null),
      ));
      return;
    }
    const cut = run && ["queued", "running", "waiting"].includes(run.status);
    const open = run && (cut || run.status === "stopped" || run.status === "failed" || run.steps.some((x) => x.status === "failed"));
    const last = run
      ? panel(
        cut ? "The last run was interrupted" : `Last run: ${RUN_WORDS[run.status].toLowerCase()}`,
        cut ? h("p", { class: "warn" }, "BuildMetric was closed while it ran. What was read is kept.") : null,
        run.message ? h("p", { class: "warn" }, run.message) : null,
        h("p", { class: "notes" }, `${new Date(run.started).toLocaleString()}${run.by ? ` by ${run.by}` : ""}, model ${run.model}`),
        h("details", { open: run.steps.some((x) => x.status === "failed") ? true : null }, h("summary", {}, `${run.steps.length} step(s)`), stepTable(run.steps, true)),
        open ? h("button", { style: "margin-top:8px", onclick: () => act("POST", "/ai/resume"), disabled: !may }, "Go on with it") : null,
      )
      : null;
    const go_ = h("div");
    setChildren(work, view.consent && view.enabled ? go_ : null, last);
    if (!view.consent || !view.enabled) return;
    if (view.blocked) return setChildren(go_, panel("Read the project", h("p", { class: "muted" }, "Nothing of this project is sent while it is marked as holding client data on a free-tier key (above).")));
    const start = async (e) => {
      e.target.disabled = true;
      setChildren(notice);
      if (!(await act("POST", "/ai/prepare"))) e.target.disabled = false;
      plan = null;
      shownWork = "";
    };
    const drawPlan = () => setChildren(go_, panel(
      "Read the project",
      plan.steps.length
        ? [
          h("p", {}, `${plan.questions} question(s) to the AI at most. Questions answered before are not sent again; the rest go out at most 8 a minute. Sent for this project in the last 24 hours: ${view.requests_last_day}.`),
          stepTable(plan.steps, false),
          h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "primary", onclick: start, disabled: !may }, "Prepare project")),
        ]
        : h("p", { class: "muted" }, "Nothing for the AI to read: upload drawings, or a BOQ, first. What the consultant memory proposes is not asked."),
    ));
    if (plan) return drawPlan();
    setChildren(go_, panel("Read the project", h("p", { class: "muted" }, "Looking at the drawings… (nothing is sent)")));
    const asked = view;
    api("GET", projectUrl("/ai/plan"))
      .then((r) => {
        plan = r;
        if (asked === view) drawPlan();
      })
      .catch((e) => setChildren(go_, panel("Read the project", h("p", { class: "err" }, e.message))));
  };

  const crop = (p) => {
    const size = view.run.pages[p.drawing];
    if (!size || !p.boxes.length || p.kind === "sheet") return null;
    const pad = p.boxes.length > 1 ? 10 : 25;
    const x0 = Math.max(0, Math.min(...p.boxes.map((b) => b[0])) - pad);
    const y0 = Math.max(0, Math.min(...p.boxes.map((b) => b[1])) - pad);
    const x1 = Math.min(size[0], Math.max(...p.boxes.map((b) => b[2])) + pad);
    const y1 = Math.min(size[1], Math.max(...p.boxes.map((b) => b[3])) + pad);
    return s(
      "svg",
      { class: "ai-crop", viewBox: `${x0} ${y0} ${x1 - x0} ${y1 - y0}`, role: "img", "aria-label": "Where on the drawing" },
      s("image", { href: projectUrl(`/drawings/${encodeURIComponent(p.drawing)}/page.png`), x: 0, y: 0, width: size[0], height: size[1] }),
      p.boxes.map((b) => s("rect", { class: "ov-highlight", x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1] })),
    );
  };
  const where = (p) => {
    const d = state.meta.drawings.find((x) => x.id === p.drawing);
    return d && p.boxes.length && !p.stale
      ? h("button", { class: "small", onclick: () => {
        state.focus = p.boxes;
        go("drawings", p.drawing);
      } }, "Show on drawing")
      : null;
  };
  // Proposals that become edits on a drawing, and the levels that drawing is applied to (if any).
  const ON_DRAWING = new Set(["space_name", "opening_tag", "structure_tag", "structure_row"]);
  const levelsOf = (did) => {
    const e = state.meta.drawings.find((x) => x.id === did);
    return e && e.kind !== "elevation" ? appliedLevels(e) : [];
  };
  const againLevel = (p) => (ON_DRAWING.has(p.kind) && p.drawing ? levelsOf(p.drawing).join(", ") : "");
  const row = (p) => h(
    "tr",
    { "data-key": p.key },
    h("td", { class: "ai-crop-cell" }, p.stale ? null : crop(p)),
    h("td", {}, h("strong", {}, p.text), p.reasons.length ? h("ul", { class: "issues notes" }, p.reasons.map((r) => h("li", {}, r))) : null, p.stale ? h("div", { class: "warn" }, `No longer fits: ${p.stale}.`) : null),
    h("td", { class: "nowrap" },
      p.decision === "accepted"
        ? h("span", { class: "muted" }, "accepted")
        : h("div", { class: "row" },
          p.value && !p.stale ? h("button", { class: "small primary", disabled: !allowed("project.ai"), onclick: () => decide([p], true) }, "Accept") : null,
          p.value && !p.stale && againLevel(p) ? h("button", { class: "small", "data-again": againLevel(p), disabled: !allowed("project.ai") || !allowed("project.edit"), title: "Accept, then apply the drawing again to each level it is applied to (values set by hand are kept)", onclick: () => decide([p], true, true) }, `Accept and apply to ${againLevel(p)}`) : null,
          p.decision ? h("span", { class: "muted" }, p.value ? "rejected" : "seen") : h("button", { class: "small", disabled: !allowed("project.ai"), onclick: () => decide([p], false) }, p.value ? "Reject" : "Seen"),
          where(p))),
  );

  const drawReview = () => {
    const run = view.run;
    // Drawn again only when something changed: a person may be reading it while the run goes on.
    const now = JSON.stringify([run?.id, run?.proposals.map((p) => [p.key, p.decision, p.stale]), run?.steps.map((x) => x.unread), Boolean(view.consent)]);
    if (now === shown) return;
    shown = now;
    if (!run) return setChildren(review);
    const open = run.proposals.filter((p) => !p.decision && !p.stale);
    const rest = run.proposals.filter((p) => p.decision || p.stale);
    const groups = Object.entries(VERDICTS).map(([verdict, [label, cls, help]]) => {
      const found = open.filter((p) => p.verdict === verdict);
      const usable = found.filter((p) => p.value);
      if (!found.length) return null;
      return [
        h("h3", {}, h("span", { class: `badge ${cls}` }, label), ` ${found.length}`),
        h("p", { class: "hint" }, help),
        h("div", { class: "table-wrap", style: "max-height:none" }, table(["", "Proposal", ""], found.map(row), { class: "ai-proposals" })),
        // Conflicts are decided one at a time.
        verdict !== "conflict" && usable.length > 1
          ? h("div", { class: "row", style: "margin-top:8px" }, h("button", { disabled: !allowed("project.ai"), onclick: async () => {
            if ((await ask(`Accept ${usable.length} proposal(s)? Their lines stay NEEDS REVIEW until you clear each note.`, { yes: "Accept them" }))) decide(usable, true);
          } }, `Accept all ${usable.length} "${label.toLowerCase()}"`),
          usable.some(againLevel) && allowed("project.edit")
            ? h("button", { disabled: !allowed("project.ai"), onclick: async () => {
              if ((await ask(`Accept ${usable.length} proposal(s) and apply their drawings again to their levels? Their lines stay NEEDS REVIEW until you clear each note.`, { yes: "Accept and apply" }))) decide(usable, true, true);
            } }, `Accept all and apply`)
            : null)
          : null,
      ];
    });
    const unread = run.steps.flatMap((x) => x.unread.map((u) => h("li", {}, `${x.title}: ${u}`)));
    const failed = run.steps.filter((x) => x.status === "failed").map((x) => h("li", { class: "err" }, `${x.title}: not read. ${x.message}`));
    setChildren(
      review,
      panel(
        `Review: ${open.length} to decide`,
        h("p", { class: "hint" }, "Conflict, Read once and Checked are decided by BuildMetric's own checks, not by the AI. Accepted values keep a review note, and their lines stay NEEDS REVIEW until you clear it."),
        open.length ? groups : h("p", { class: "muted" }, run.proposals.length ? "Every proposal is decided." : "No proposals."),
      ),
      unread.length || failed.length ? panel("Not read: enter these by hand", h("ul", { class: "issues" }, failed, unread)) : null,
      rest.length ? panel(null, h("details", {}, h("summary", {}, `Decided, or no longer fitting (${rest.length})`), h("div", { class: "table-wrap" }, table(["", "Proposal", ""], rest.map(row), { class: "ai-proposals" })))) : null,
    );
  };

  const draw = () => {
    if (seq !== renderSeq) return;
    drawHead();
    drawWork();
    refreshFinishes();
    drawReview();
  };
  draw();

  // While the run goes on, its progress is asked for every two seconds, as long as this tab shows.
  const poll = async () => {
    if (seq !== renderSeq) return;
    if (view.live) {
      try {
        const was = view.live;
        view = await api("GET", projectUrl("/ai"));
        if (seq !== renderSeq) return;
        if (was && !view.live) {
          plan = null;
          shownWork = "";
          drawHead();
        }
        drawWork();
        drawReview();
      } catch {
        // The next one may answer.
      }
    }
    setTimeout(poll, 2000);
  };
  setTimeout(poll, 1000);
  return root;
}
