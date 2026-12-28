// What the Check tab, Prepare and the Assistant share: the place of something cut out of its
// drawing, and the buttons of a finding of the check before issue.

import { allowed, api, projectUrl } from "./api.js";
import { askCopilot, copilot, renderCopilot } from "./copilot.js";
import { h, s } from "./dom.js";
import { toast, toastError } from "./messages.js";
import { go, reloadProject, scrollWhenShown } from "./router.js";
import { saveFirst } from "./saving.js";

/** The part of a drawing's page with these boxes, each outlined; null where there is none.
 *  ``size``: the page's, in points; ``pad``: what is shown around them. */
export function placePicture(drawing, boxes, size, pad = boxes.length > 1 ? 10 : 25) {
  if (!drawing || !size || !boxes.length) return null;
  const x0 = Math.max(0, Math.min(...boxes.map((b) => b[0])) - pad);
  const y0 = Math.max(0, Math.min(...boxes.map((b) => b[1])) - pad);
  const x1 = Math.min(size[0], Math.max(...boxes.map((b) => b[2])) + pad);
  const y1 = Math.min(size[1], Math.max(...boxes.map((b) => b[3])) + pad);
  return s(
    "svg",
    { class: "ai-crop", viewBox: `${x0} ${y0} ${x1 - x0} ${y1 - y0}`, role: "img", "aria-label": "Where on the drawing" },
    s("image", { href: projectUrl(`/drawings/${encodeURIComponent(drawing)}/page.png`), x: 0, y: 0, width: size[0], height: size[1] }),
    boxes.map((b) => s("rect", { class: "ov-highlight", x: b[0], y: b[1], width: b[2] - b[0], height: b[3] - b[1] })),
  );
}

// A fix done by code on this click (the server checks it is still offered, then checks again).
// The check as it is then, or null when nothing was done.
async function fix(f, x) {
  if (x.action === "open_ruleset") {
    go("project");
    scrollWhenShown("ruleset-panel");
    return null;
  }
  try {
    await saveFirst();
    const r = await api("POST", projectUrl("/check/fix"), { key: f.key, action: x.action, value: x.value });
    await reloadProject();
    return r;
  } catch (e) {
    if (e.status === 409 && x.action === "apply_drawing" && f.drawing) {
      toast(`${e.message}\n\nOpening the drawing: apply it there.`);
      go("drawings", f.drawing);
    } else {
      toastError(e.message);
    }
    return null;
  }
}

/** The fixes a finding offers to who may do them; ``fixed`` is given the check after one. */
export function fixButtons(f, fixed) {
  return (f.fixes || []).filter((x) => allowed(x.action === "open_ruleset" ? "project.confirm" : "project.edit")).map((x) =>
    h("button", {
      class: "small primary",
      "data-fix": x.action,
      title: x.action === "switch_calculator" ? "Its lines stay to be reviewed (a review note) until you clear it" : null,
      onclick: async () => {
        const r = await fix(f, x);
        if (r) fixed(r);
      },
    }, x.label));
}

/** Asks the Copilot how to resolve a finding (one AI request). */
export function copilotButton(f) {
  const ask = () => {
    const about = f.items?.length ? ` (BOQ item(s) ${f.items.join(", ")})` : "";
    const reason = f.reasons?.length ? ` — ${f.reasons[0]}` : "";
    copilot.cid = null;
    copilot.open = true;
    copilot.notice = null;
    renderCopilot();
    if (!copilot.sending) askCopilot(`How should I resolve this check finding${about}: "${f.text}"${reason}?`);
  };
  return h("button", { class: "small", title: "Ask Copilot how to resolve this finding (uses 1 AI request)", onclick: ask }, "Ask Copilot");
}
