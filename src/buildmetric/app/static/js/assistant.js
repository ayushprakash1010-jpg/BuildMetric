// The Assistant: one page that takes a project from its drawings and BOQ to the Excel. The server
// says where it stands, what one click can do next and what only a person can say (GET /assistant):
// this shows one of those at a time. Every button here is a route another tab has too; nothing is
// done without a click, and nothing is kept as progress: the project itself is.

import { aiBlocked, RUN_WORDS } from "./ai.js";
import { allowed, api, projectUrl } from "./api.js";
import { datalist, field, h, panel, setChildren } from "./dom.js";
import { applyDrawingToModel, uploadDrawing } from "./drawings.js";
import { copilotButton, fixButtons, placePicture } from "./findings.js";
import { renderSeq } from "./layout.js";
import { evidence, jumpButtons, showOnDrawing } from "./links.js";
import { ask, toast, toastError } from "./messages.js";
import { whatIsSent } from "./prepare.js";
import { aiFinishes } from "./rooms.js";
import { go, reloadProject } from "./router.js";
import { saveFirst, saveWithReason } from "./saving.js";
import { state } from "./state.js";

// What a person put off on this page, while it stays open: nothing of it is stored.
const later = { pid: null, cards: new Set(), steps: new Set() };

function putOff() {
  if (later.pid !== state.pid) Object.assign(later, { pid: state.pid, cards: new Set(), steps: new Set() });
  return later;
}

// Where each step of the strip is worked on by hand.
const STEP_TABS = { files: "drawings", read: "prepare", decide: "prepare", needs: "check", confirm: "takeoff", excel: "takeoff" };
const stepKey = (a) => `apply:${a.drawing}:${a.level}`;
const keyOf = (collection) => (collection === "boq_items" ? "code" : collection.endsWith("_types") ? "tag" : "id");
const entry = (collection, id) => (state.model[collection] || []).find((e) => String(e[keyOf(collection)]) === String(id));

export async function viewAssistant() {
  const seq = renderSeq;
  const off = putOff();
  const head = h("div");
  const said = h("div", { "aria-live": "polite" });
  const run = h("div");
  const work = h("div", { id: "assistant-work" });
  const rest = h("div");
  let view = await api("GET", projectUrl("/assistant"));
  if (seq !== renderSeq) return;
  await evidence();
  let asked = 0;
  let chosen = null; // a card opened from the list of what is left
  let shown = "";

  const refresh = async () => {
    const mine = ++asked;
    try {
      const r = await api("GET", projectUrl("/assistant"));
      if (seq !== renderSeq || mine !== asked) return;
      view = r;
      await evidence();
      if (seq === renderSeq && mine === asked) draw();
    } catch (e) {
      if (seq === renderSeq) toastError(e.message);
    }
  };

  // What a click does, then the project looked at again. ``busy``: what the page says meanwhile
  // (nothing else can be pressed); null for what asks a question of its own.
  const doing = async (busy, act) => {
    if (busy) {
      setChildren(said, h("p", { class: "muted", role: "status" }, busy));
      work.inert = true;
    }
    let told = null;
    try {
      await saveFirst();
      told = await act();
    } catch (e) {
      toastError(e.message);
    }
    if (seq !== renderSeq) return;
    await refresh();
    if (seq !== renderSeq) return;
    work.inert = false;
    setChildren(said, told);
  };

  // -- the strip, and what there is ---------------------------------------------------------------

  const drawHead = () => setChildren(head, panel(
    "Assistant",
    h("p", { class: "hint" }, "BuildMetric reads the drawings and the BOQ, fills in what it can, and asks you for the rest, one thing at a time, up to the Excel. The AI only suggests: nothing goes into the model without your click, and only you verify."),
    h("ol", { class: "assist-steps" }, view.stages.map((x) => h(
      "li",
      { class: `step-${x.state}`, "data-step": x.id, "aria-current": x.state === "now" ? "step" : null },
      h("a", { onclick: () => go(STEP_TABS[x.id]) }, h("strong", {}, x.title), h("span", { class: "notes" }, x.text || "\u00a0")),
    ))),
    view.filled.length ? h("p", { class: "notes assist-filled" }, `So far: ${view.filled.join(" · ")}.`) : null,
  ));

  // -- the AI at work -------------------------------------------------------------------------------

  const drawRun = () => {
    const { busy, run: r } = view.ai;
    if (!busy || !r) return setChildren(run);
    const done = r.steps.filter((x) => !["todo", "running"].includes(x.status)).length;
    const now = r.steps.find((x) => x.status === "running");
    const what = busy === "check" ? "The AI is checking the project" : "The AI is reading the project";
    const again = busy === "check" ? "/check/ai/resume" : "/ai/resume";
    setChildren(run, h("section", { class: "panel assist-run", "data-run": busy },
      h("h2", {}, `${what}: ${done} of ${r.steps.length} step(s)`),
      r.status !== "running" ? h("p", { class: "notes" }, `${RUN_WORDS[r.status]}.`) : null,
      r.message ? h("p", { class: "warn" }, r.message) : null,
      r.resume_at ? h("p", {}, `It goes on by itself after ${new Date(r.resume_at).toLocaleString()}, while BuildMetric runs.`) : null,
      h("progress", { max: r.steps.length, value: done, "aria-label": "Steps done" }),
      now ? h("p", { class: "notes" }, now.title) : null,
      h("div", { class: "row" },
        h("button", { disabled: !allowed("project.ai"), onclick: () => doing("Stopping…", () => api("POST", projectUrl("/ai/stop"))) }, "Stop"),
        r.status === "waiting" ? h("button", { disabled: !allowed("project.ai"), onclick: () => doing("Asking again…", () => api("POST", projectUrl(again))) }, "Try again now") : null,
        h("span", { class: "muted" }, "You can close this page meanwhile."))));
  };

  // -- what one click does next ---------------------------------------------------------------------

  const nextNow = () => {
    const n = view.next;
    if (!n) return null;
    const apply = n.apply.filter((a) => !off.steps.has(stepKey(a)));
    const prepare = off.steps.has("prepare") ? null : n.prepare;
    const check = off.steps.has("check") ? null : n.check;
    if (!apply.length && !prepare && !check) return null;
    return { apply, prepare, check, hold: Boolean(apply.length || prepare) };
  };

  const start = (n) => doing(n.apply.length ? "Putting the drawings into the model…" : "Starting…", async () => {
    const refused = [];
    for (const a of n.apply) {
      try {
        await api("POST", projectUrl(`/drawings/${encodeURIComponent(a.drawing)}/apply`), { level: a.level, again: a.again });
      } catch (e) {
        if (e.status !== 409) throw e;
        off.steps.add(stepKey(a)); // a person decides: on the drawing's own page
        refused.push([a, e.message]);
      }
    }
    if (n.apply.length) await reloadProject();
    if (n.prepare) await api("POST", projectUrl("/ai/prepare"));
    else if (n.check) await api("POST", projectUrl("/check/ai"));
    return refused.map(([a, why]) => h("p", { class: "warn" }, `${a.title} was not applied: ${why} `, h("button", { class: "small", onclick: () => go("drawings", a.drawing) }, "Open the drawing")));
  });

  const sends = (asks) => h("details", {}, h("summary", {}, "What is sent"),
    h("ul", { class: "issues" }, asks.sends.map((x) => h("li", {}, x))),
    h("p", { class: "notes" }, `Never rates or amounts. Sent for this project in the last 24 hours: ${view.ai.requests_last_day} request(s).`));

  const nextPanel = (n) => {
    const again = n.apply.length > 0 && n.apply.every((a) => a.again);
    const withAi = n.prepare || n.check;
    const may = (!n.apply.length || allowed("project.edit")) && (!withAi || allowed("project.ai"));
    const title = n.prepare ? "Read the project" : n.apply.length ? (again ? "Put your answers into the model" : "Put the drawings into the model") : "Have the AI look it over";
    const label = n.prepare ? "Read the project" : n.apply.length ? "Put it into the model" : "Check with AI";
    return h("section", { class: "panel assist-card", "data-kind": "next" },
      h("h2", {}, title),
      h("ul", { class: "issues" },
        n.apply.map((a) => h("li", {}, a.again
          ? `${a.title} goes into ${a.level} again, with what you accepted and named on it. Values you typed are kept.`
          : `${a.title} goes into the model as level ${a.level}${a.new_level ? " (the level is added)" : ""}: its rooms, walls, doors and windows.`)),
        n.prepare ? h("li", {}, `The AI reads what BuildMetric could not by itself: ${n.prepare.questions} question(s) at most. You accept or reject each suggestion after.`, sends(n.prepare)) : null,
        n.check ? h("li", {}, `The AI looks for what does not fit together: ${n.check.questions} question(s) at most. It only points; it changes nothing.`, sends(n.check)) : null),
      h("div", { class: "row" },
        h("button", { class: "primary", disabled: !may, onclick: () => start(n) }, label),
        withAi ? h("button", { onclick: () => { off.steps.add(n.prepare ? "prepare" : "check"); draw(); } }, "Go on without the AI") : null,
        n.apply.length && !withAi ? h("button", { onclick: () => { n.apply.forEach((a) => off.steps.add(stepKey(a))); draw(); } }, "Not now") : null),
      may ? null : h("p", { class: "muted" }, "Your role cannot do this."));
  };

  // Asked once a project has something to read, and never again after "without the AI".
  const consentWanted = () => view.ai.enabled && !view.ai.consent && !off.steps.has("ai") && Boolean(state.meta.drawings.length || (state.model.boq_items || []).length);
  const consentPanel = () => h("section", { class: "panel assist-card", "data-kind": "consent" },
    h("h2", {}, "May the AI help with this project?"),
    h("p", {}, "It reads what BuildMetric cannot by itself: names and tags that are hard to read, schedules, the general notes, and which rule measures each BOQ item. It suggests; you decide."),
    whatIsSent(),
    h("p", { class: "notes" }, "A client's real drawings or BOQ? ", h("a", { onclick: () => go("prepare") }, "Say so on the Prepare tab first"), ": nothing of it is then sent on a free key."),
    h("div", { class: "row" },
      h("button", { class: "primary", disabled: !allowed("project.ai_consent"), onclick: () => doing("Allowing…", async () => {
        const r = await api("PUT", projectUrl("/ai/consent"), { allowed: true });
        state.meta.ai = r.consent || undefined;
      }) }, "Allow AI for this project"),
      h("button", { onclick: () => { off.steps.add("ai"); draw(); } }, "Go on without the AI")),
    allowed("project.ai_consent") ? null : h("p", { class: "muted" }, "Only an owner can allow it."));

  // -- the cards ------------------------------------------------------------------------------------

  const decide = (proposals, accept) => doing(accept ? "Accepting…" : "Noting it…", async () => {
    const r = await api("POST", projectUrl("/ai/decide"), { keys: proposals.map((p) => p.key), accept });
    if (!accept) return null;
    await reloadProject();
    const d = r.done;
    return [
      d.hints?.length ? h("ul", { class: "issues" }, d.hints.map((x) => h("li", {}, x))) : null,
      d.refused.length ? h("ul", { class: "issues" }, d.refused.map((x) => h("li", { class: "warn" }, `Not accepted: ${x.text}: ${x.why}.`))) : null,
    ];
  });
  const mayDecide = () => allowed("project.ai");
  const picture = (drawing, boxes, pad) => placePicture(drawing, boxes, view.pages[drawing], pad);
  const onDrawing = (drawing, boxes) => (drawing && boxes.length
    ? h("button", { class: "small", onclick: () => { state.focus = boxes; go("drawings", drawing); } }, "Show on drawing")
    : null);
  const reasons = (list) => (list.length ? h("ul", { class: "issues notes" }, list.map((x) => h("li", {}, x))) : null);
  const more = (c, what) => (c.more ? h("p", { class: "muted" }, `And ${c.more} more ${what}: they come after these.`) : null);

  const proposals = (c, buttons) => h("div", { class: "assist-list" }, c.proposals.map((p) => h(
    "div",
    { class: "assist-row", "data-key": p.key },
    p.kind === "sheet" ? null : picture(p.drawing, p.boxes),
    h("div", { class: "grow" }, h("strong", {}, p.text), reasons(p.reasons)),
    h("div", { class: "row" }, buttons(p), onDrawing(p.drawing, p.boxes)))));

  const edit = (c, body, busy = "Reading the drawing again…") => doing(busy, async () => {
    await api("POST", projectUrl(`/drawings/${encodeURIComponent(c.drawing)}/edits`), body);
  });

  const typed = (input, save) => {
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") save();
    });
    return input;
  };

  const saveValues = async (fields) => {
    const given = fields.map(([a, input]) => [a, input.value.trim()]).filter(([, v]) => v);
    if (!given.length) return toast("Fill in at least one.");
    const mm = given.filter(([a]) => a.kind === "mm");
    const wrong = mm.filter(([, v]) => !/^[1-9]\d{0,5}$/.test(v));
    if (wrong.length) return toast(`A size is whole millimetres, such as 3000: ${wrong.map(([a, v]) => `${a.label}: ${v}`).join("; ")}`);
    const odd = mm.filter(([a, v]) => a.usual && (Number(v) < a.usual[0] || Number(v) > a.usual[1]));
    if (odd.length && !(await ask(`${odd.map(([a, v]) => `${a.label}: ${v} mm (usual: ${a.usual[0]} to ${a.usual[1]} mm)`).join("\n")}\n\nIs that right?`, { yes: "Yes, save it" }))) return;
    await doing("Saving…", async () => {
      for (const [a, v] of given) {
        const e = entry(a.collection, a.id);
        if (e) e[a.field] = a.kind === "mm" ? Number(v) : v;
      }
      if (!(await saveWithReason("values given in the Assistant"))) throw new Error("The values are not saved yet: see the top of the page.");
    });
  };

  const setAside = async (found) => {
    const note = await ask(`Set aside ${found.length} finding(s)? Why are they right as they are (optional)?`, { yes: "Set aside", input: { label: "Why they are right as they are", placeholder: "optional" } });
    if (note === null) return;
    await doing("Setting aside…", () => api("PUT", projectUrl("/check/seen"), { keys: found.map((f) => f.key), seen: true, note }).then(() => null));
  };

  // Of each kind: what the card shows, and its buttons.
  const KINDS = {
    accept_all: (c) => [
      proposals(c, (p) => [
        h("button", { class: "small", disabled: !mayDecide(), onclick: () => decide([p], true) }, "Accept"),
        h("button", { class: "small", disabled: !mayDecide(), onclick: () => decide([p], false) }, "Reject")]),
      [h("button", { class: "primary", disabled: !mayDecide(), onclick: () => decide(c.proposals, true) }, `Accept all ${c.proposals.length}`)],
    ],
    proposal: (c) => [
      [picture(c.drawing, c.boxes), reasons(c.reasons)],
      [
        h("button", { class: "primary", disabled: !mayDecide(), onclick: () => decide(c.proposals, true) }, "Accept"),
        h("button", { disabled: !mayDecide(), onclick: () => decide(c.proposals, false) }, "Reject"),
        onDrawing(c.drawing, c.boxes)],
    ],
    advice: (c) => [
      proposals(c, () => null),
      [h("button", { class: "primary", disabled: !mayDecide(), onclick: () => decide(c.proposals, false) }, "I have seen them")],
    ],
    apply: (c) => {
      const level = h("input", { list: "dl-assist-levels", value: c.items[0] || "", placeholder: "e.g. GF", "aria-label": "Level" });
      const put = async () => {
        const to = level.value.trim();
        if (!to) return toast("Say which level it shows, such as GF.");
        await doing(null, async () => { await applyDrawingToModel(c.drawing, to); });
      };
      return [
        [reasons(c.reasons), datalist("dl-assist-levels", (state.model.levels || []).map((l) => l.id)), field("Level (floor)", typed(level, put))],
        [
          h("button", { class: "primary", disabled: !allowed("project.edit"), onclick: put }, "Put it into the model"),
          h("button", { onclick: () => go("drawings", c.drawing) }, "Look at the drawing")],
      ];
    },
    look: (c) => [
      reasons(c.reasons),
      [
        h("button", { class: "primary", onclick: () => go("drawings", c.drawing) }, "Look at it"),
        h("button", { disabled: !mayDecide(), onclick: async () => {
          if (!(await ask("You looked at the whole page, and it shows no rates or amounts? It may then be sent to the AI service.", { yes: "It shows no prices" }))) return;
          await doing("Noting it…", async () => { await api("PUT", projectUrl(`/ai/scans/${encodeURIComponent(c.drawing)}`), { looked: true }); });
        } }, "It shows no prices: allow it")],
    ],
    name_space: (c) => {
      const name = h("input", { list: "dl-assist-names", maxlength: 80, "aria-label": "Room name", placeholder: "e.g. TOILET" });
      const save = () => (name.value.trim() ? edit(c, { action: "name_space", at: [c.at], name: name.value.trim() }) : toast("Type the room's name."));
      const kind = (k, label, title) => h("button", { disabled: !allowed("project.edit"), title, onclick: () => edit(c, { action: "space_kind", at: [c.at], kind: k }) }, label);
      return [
        [picture(c.drawing, c.boxes, 60), reasons(c.reasons), datalist("dl-assist-names", (state.model.rooms || []).map((r) => r.name)), field("Room name", typed(name, save))],
        [
          h("button", { class: "primary", disabled: !allowed("project.edit"), onclick: save }, "Name it"),
          kind("not_room", "Not a room", "A shaft or a void between walls, inside the building"),
          kind("open", "Open to the sky", "A duct or light well: its walls are outside walls"),
          onDrawing(c.drawing, c.boxes)],
      ];
    },
    tag_opening: (c) => {
      const types = (state.model.opening_types || []).filter((t) => t.tag);
      const tag = h("input", { list: "dl-assist-tags", maxlength: 20, "aria-label": "Door or window tag", placeholder: "e.g. D1" });
      const size = (t) => [t.kind, t.width_mm && t.height_mm ? `${t.width_mm} x ${t.height_mm} mm` : null].filter(Boolean).join(", ");
      const save = () => (tag.value.trim() ? edit(c, { action: "tag_opening", at: [c.at], tag: tag.value.trim() }) : toast("Type its tag, such as D1."));
      return [
        [
          picture(c.drawing, c.boxes, 60),
          reasons(c.reasons),
          h("datalist", { id: "dl-assist-tags" }, types.map((t) => h("option", { value: t.tag }, size(t)))),
          types.length ? h("p", { class: "notes" }, `Known: ${types.map((t) => `${t.tag}${size(t) ? ` (${size(t)})` : ""}`).join("; ")}.`) : null,
          field("Tag", typed(tag, save))],
        [
          h("button", { class: "primary", disabled: !allowed("project.edit"), onclick: save }, "Tag it"),
          h("button", { disabled: !allowed("project.edit"), title: "A gap read by mistake", onclick: () => edit(c, { action: "remove_opening", at: [c.at] }) }, "Not an opening"),
          onDrawing(c.drawing, c.boxes)],
      ];
    },
    values: (c) => {
      const fields = c.asks.map((a) => [a, a.kind === "choice"
        ? h("select", { "aria-label": a.label }, h("option", { value: "" }, "–"), a.options.map((o) => h("option", { value: o }, o)))
        : h("input", { "aria-label": a.label, inputmode: a.kind === "mm" ? "numeric" : null, placeholder: a.kind === "mm" ? "mm" : null, maxlength: a.kind === "mm" ? 6 : 60, value: a.suggested || "" })]);
      const save = () => saveValues(fields);
      // One size for many rooms (a skirting height) is typed once; each can still be changed.
      const alike = fields.length > 1 && c.asks.every((a) => a.kind === "mm" && a.field === c.asks[0].field);
      const all = alike ? h("input", { "aria-label": "The same for all", inputmode: "numeric", placeholder: "mm", maxlength: 6, oninput: (e) => fields.forEach(([, input]) => { input.value = e.target.value; }) }) : null;
      return [
        [reasons(c.reasons), all ? h("div", { class: "assist-values" }, h("label", {}, h("strong", {}, "The same for all"), h("span", {}, all, " mm"))) : null, h("div", { class: "assist-values" }, fields.map(([a, input]) => h("label", { "data-field": `${a.id}.${a.field}` }, h("span", {}, a.label), h("span", {}, a.kind === "choice" ? input : typed(input, save), a.kind === "mm" ? " mm" : null)))), more(c, "to fill in")],
        [
          h("button", { class: "primary", disabled: !allowed("project.edit"), onclick: save }, "Save"),
          h("button", { onclick: () => go(c.tab) }, "Open the tab")],
      ];
    },
    finishes: (c) => [
      view.ai.enabled && !aiBlocked() ? aiFinishes({ title: "Let the AI suggest them from the rooms' names", onApplied: refresh }) : null,
      [h("button", { class: aiBlocked() ? "primary" : null, onclick: () => go(c.tab) }, "Choose them on the Rooms tab")],
    ],
    findings: (c) => {
      const free = c.aside ? c.findings : [];
      return [
        [
          c.findings.length === 1 && c.findings[0].text === c.title ? null : h("div", { class: "assist-list" }, c.findings.map((f) => finding(f, c))),
          c.findings.length === 1 && c.findings[0].text === c.title ? finding(c.findings[0], c, false) : null,
          more(c, "like these")],
        [free.length && allowed("project.verify") ? h("button", { onclick: () => setAside(free) }, free.length > 1 ? `They are right as they are: set all ${free.length} aside…` : "It is right as it is: set it aside…") : null],
      ];
    },
    notes: (c) => {
      const ticks = c.notes.map((n) => [n, h("input", { type: "checkbox", "aria-label": `Checked: ${n.id}` })]);
      const clear = () => {
        const done = ticks.filter(([, box]) => box.checked).map(([n]) => n);
        if (!done.length) return toast("Tick the ones you have checked first.");
        doing("Saving…", async () => {
          for (const n of done) {
            const e = entry(n.collection, n.id);
            if (e) delete e.review_note;
          }
          if (!(await saveWithReason(`${done.length} review note(s) cleared in the Assistant`))) throw new Error("Not saved yet: see the top of the page.");
        });
      };
      return [
        [
          h("div", { class: "assist-list" }, ticks.map(([n, box]) => h("div", { class: "assist-row", "data-note": n.id },
            h("label", { class: "assist-tick" }, box),
            picture(n.drawing, n.boxes),
            h("div", { class: "grow" }, h("strong", {}, n.id), " ", h("span", { class: "notes" }, n.text)),
            n.boxes.length ? h("button", { class: "small", onclick: () => showOnDrawing(n.id) }, "Show on drawing") : null))),
          more(c, "to check")],
        [h("button", { class: "primary", disabled: !allowed("project.edit"), onclick: clear }, "I checked the ticked ones: clear their notes")],
      ];
    },
    goto: (c) => (c.tab === "drawings" && !c.drawing ? upload() : [
      null,
      [h("button", { class: "primary", onclick: () => go(c.tab, c.drawing) }, c.drawing ? "Open the drawing" : `Open ${document.querySelector(`#subtabs a[data-tab="${c.tab}"]`)?.textContent || c.tab}`)],
    ]),
  };

  const finding = (f, c, titled = true) => {
    const jumps = c.tab === "boq" ? [h("button", { class: "small", onclick: () => go("boq") }, "Open BOQ items")] : jumpButtons(f);
    return h("div", { class: "assist-row", "data-code": f.code, "data-key": f.key },
      picture(f.drawing, f.boxes),
      h("div", { class: "grow" }, titled ? h("strong", {}, f.text) : null, reasons(f.reasons)),
      h("div", { class: "row" },
        fixButtons(f, () => refresh()),
        jumps,
        !aiBlocked() && allowed("project.ai") && f.severity !== "info" ? copilotButton(f) : null));
  };

  const upload = () => {
    const file = h("input", { type: "file", accept: "application/pdf,.pdf,.dxf,.dwg,image/png,image/jpeg,image/tiff,.png,.jpg,.jpeg,.tif,.tiff" });
    const pages = h("input", { value: "1", style: "width:90px", title: "A page number, a list such as 1,3-5, or all" });
    return [
      h("div", { class: "row" }, field("PDF, DXF, DWG or image", file), field("Pages (1, 1-3, all)", pages)),
      [
        h("button", { class: "primary", disabled: !allowed("project.edit"), onclick: () => {
          if (!file.files.length) return toast("Choose a drawing first.");
          doing("Reading the drawing…", async () => { await uploadDrawing(file.files[0], pages.value); });
        } }, "Upload and read"),
        h("button", { onclick: () => go("levels") }, "No drawings: enter it by hand")],
    ];
  };

  const cardPanel = (c, at, of) => {
    const [body, actions] = KINDS[c.kind](c);
    return h("section", { class: "panel assist-card", "data-kind": c.kind, "data-key": c.key },
      h("p", { class: "assist-count muted" }, `${at} of ${of} left`),
      h("h2", {}, c.title),
      c.text ? h("p", {}, c.text) : null,
      body,
      h("div", { class: "row assist-actions" }, actions, h("button", { class: "linklike", onclick: () => { off.cards.add(c.key); chosen = null; draw(); } }, "Skip for now")));
  };

  const donePanel = (put) => {
    const r = view.ready;
    const c = r.counts;
    const title = r.issue_ready ? "Ready to issue" : put ? "That is all, but for what you skipped" : c.lines ? "Nothing more to ask" : "Nothing to measure yet";
    return h("section", { class: "panel assist-card", "data-kind": "done" },
      h("h2", {}, title),
      c.lines ? h("p", {}, `${c.VERIFIED || 0} of ${c.lines} measurement line(s) are verified by a reviewer. The Excel says of every line whether it is.`) : null,
      put ? h("p", { class: "warn" }, `${put} thing(s) skipped. A line without a quantity is marked MISSING INFO in the Excel, and left out of its totals.`) : null,
      h("div", { class: "row assist-actions" },
        c.lines ? h("button", { class: "primary", onclick: toExcel }, "Get the Excel…") : null,
        put ? h("button", { onclick: () => { off.cards.clear(); off.steps.clear(); draw(); } }, "Go through the skipped ones") : null,
        view.ai.checked && !aiBlocked() ? h("button", { onclick: () => go("check") }, "Check with AI again") : null));
  };
  const toExcel = () => {
    state.openExport = true;
    go("takeoff");
  };

  // -- the page -------------------------------------------------------------------------------------

  const open = () => view.cards.filter((c) => !off.cards.has(c.key));

  const drawWork = () => {
    const cards = open();
    const reading = view.ai.busy === "prepare" && view.ai.run?.status !== "waiting";
    const next = nextNow();
    const first = cards.find((c) => c.key === chosen) || cards.find((c) => c.before_next);
    const files = cards.find((c) => c.kind === "goto" && ["drawings", "boq"].includes(c.tab) && !c.drawing);
    const show = [];
    if (reading) {
      // What it is reading now may answer the cards.
    } else if (first) {
      show.push(["card", first]);
    } else if (files) {
      show.push(["card", files]); // everything there is to read first, then one run reads it all
    } else if (consentWanted()) {
      show.push(["consent"]);
    } else if (next?.hold) {
      show.push(["next", next]);
    } else {
      if (next) show.push(["next", next]);
      show.push(cards.length ? ["card", cards[0]] : ["done", view.cards.length]);
    }
    // Drawn again only when it asks something else: a person may be typing in it.
    const now = JSON.stringify([show, cards.length, view.ready.counts, view.pages, Boolean(view.ai.consent)]);
    if (now === shown) return;
    shown = now;
    setChildren(work, show.map(([what, x]) => {
      if (what === "card") return cardPanel(x, cards.indexOf(x) + 1, cards.length);
      if (what === "next") return nextPanel(x);
      return what === "consent" ? consentPanel() : donePanel(x);
    }));
  };

  const drawRest = () => {
    const cards = open();
    const put = view.cards.length - cards.length;
    const list = (title, items) => (items.length ? h("details", {}, h("summary", {}, `${title} (${items.length})`), h("ul", { class: "issues" }, items.map((x) => h("li", {}, x)))) : null);
    if (!cards.length && !put && !view.waiting.length && !view.unread.length) return setChildren(rest);
    setChildren(rest, panel(
      null,
      list("Everything left", cards.map((c) => [`${c.title} `, h("button", { class: "small", onclick: () => { chosen = c.key; draw(); work.scrollIntoView({ block: "nearest" }); } }, "Do this now")])),
      list("Comes after", view.waiting),
      list("What the AI could not read", view.unread),
      h("div", { class: "row", style: "margin-top:8px" },
        put ? h("button", { class: "small", onclick: () => { off.cards.clear(); draw(); } }, `Bring back ${put} skipped`) : null,
        view.ready.counts.lines ? h("button", { class: "small", onclick: toExcel }, "Get the Excel as it is now…") : null),
    ));
  };

  const draw = () => {
    if (seq !== renderSeq) return;
    drawHead();
    drawRun();
    drawWork();
    drawRest();
  };
  draw();

  // What another part of the page saves (accepted finishes) counts at once.
  state.afterSave = refresh;

  // While the AI works, its progress is asked for as long as this page shows.
  const poll = async () => {
    if (seq !== renderSeq) return;
    const busy = view.ai.busy;
    if (busy === "prepare") {
      try {
        const r = await api("GET", projectUrl("/ai"));
        if (seq !== renderSeq) return;
        const waits = r.run?.status === "waiting";
        if (!r.live || waits !== (view.ai.run?.status === "waiting")) await refresh();
        else {
          view.ai.run = r.run;
          drawRun();
        }
      } catch {
        // The next one may answer.
      }
    } else if (busy === "check") {
      await refresh();
    }
    setTimeout(poll, busy === "check" ? 4000 : 2000);
  };
  setTimeout(poll, 1000);
  return h("div", { class: "assistant" }, head, run, said, work, rest);
}
