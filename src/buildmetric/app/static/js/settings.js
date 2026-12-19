// Settings and About.

import { api } from "./api.js";
import { field, h, panel } from "./dom.js";
import { render } from "./layout.js";
import { ask, toastError } from "./messages.js";
import { state } from "./state.js";

// The key's tier is the owner's statement: BuildMetric cannot see Google's billing.
const TIER_NOTE =
  "BuildMetric cannot see Google's billing, so it takes the owner's word for the tier. Declare paid only if the key's Google Cloud project has billing on: under the free tier's terms Google may use what is sent to improve its products and people may read it, so nothing of a project marked as holding a client's real data is sent on a free key. Paid allows a faster pace; the model stays the same.";

export async function viewSettings() {
  const r = await api("GET", "/api/settings");
  const ai = r.ai;
  const aiOff = ai.enabled === false;
  const here = ai.saved_here !== false; // on hosted stores the environment holds the settings
  const tierText = `${ai.tier === "paid" ? "paid" : "free"} (${ai.tier_source === "default" ? "the default" : `from ${ai.tier_source}`}), ${ai.requests_per_minute} request(s) a minute`;
  const tier = h("select", { disabled: aiOff || !here }, h("option", { value: "free" }, "Free (8 a minute)"), h("option", { value: "paid" }, "Paid: billing on"));
  tier.value = ai.tier === "paid" ? "paid" : "free";
  const pace = h("input", { type: "number", min: "1", max: "1000", step: "1", value: ai.tier === "paid" ? String(ai.requests_per_minute) : "", placeholder: "60", style: "width:90px", disabled: aiOff || !here || tier.value !== "paid" });
  tier.addEventListener("change", () => {
    pace.disabled = tier.value !== "paid";
  });
  const model = h("input", { value: ai.model, style: "width:220px", disabled: aiOff });
  const key = h("input", { type: "password", placeholder: ai.has_key ? "replace the stored key" : "paste the key", autocomplete: "off", style: "width:320px", disabled: aiOff });
  const status = h("span", { class: "muted" });
  const save = async () => {
    const body = { model: model.value.trim(), tier: tier.value };
    if (tier.value === "paid") body.requests_per_minute = pace.value.trim() === "" ? 0 : Number(pace.value);
    if (key.value.trim()) body.api_key = key.value.trim();
    try {
      const saved = await api("PUT", "/api/settings", body);
      if (state.info) state.info.ai_tier = saved.ai.tier;
      render();
    } catch (e) {
      toastError(e.message);
    }
  };
  const test = async () => {
    status.textContent = "Testing…";
    try {
      const t = await api("POST", "/api/settings/test");
      status.textContent = t.ok ? "The key works." : "The model answered, but not as expected.";
    } catch (e) {
      status.textContent = e.message;
    }
  };
  const clear = async () => {
    if (!(await ask("Remove the stored key?", { yes: "Remove", danger: true }))) return;
    await api("PUT", "/api/settings", { clear_key: true });
    render();
  };
  return panel(
    "Settings",
    h("h3", {}, "AI helper (optional)"),
    aiOff ? h("p", { class: "demo-note" }, "The AI helper is turned off on this server.") : null,
    h("p", { class: "hint" }, "The AI helper proposes the names, tags, schedule rows and heights it reads on the drawings, which calculator measures each BOQ item, which finishes each room type gets, and what each drawing layer holds. You accept or reject every proposal; quantities are never computed by AI."),
    h("p", { class: "hint" }, "Nothing of a project is sent until an owner allows AI for it on its Prepare tab; what is sent is listed there. Rates, amounts and priced sheets are never sent (the AI's check sends the quantities BuildMetric computed, to look for doubts in them). Use a key from Google AI Studio. With a free key, Google may use what is sent to improve its products, and people may read it."),
    h(
      "p",
      {},
      "Key: ",
      ai.has_key ? h("strong", {}, `set (${ai.key_hint}, from ${ai.key_source})`) : h("span", { class: "err" }, "not set"),
      " · Tier: ",
      h("strong", { id: "ai-tier" }, tierText),
    ),
    here
      ? h(
          "div",
          {},
          h("div", { class: "row" }, field("Gemini API key", key), field("Model", model), field("Tier of the key", tier), field("Requests a minute (paid)", pace), h("button", { class: "primary", onclick: save, disabled: aiOff }, "Save")),
          h("p", { class: "notes" }, TIER_NOTE),
          h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: test, disabled: aiOff || !ai.has_key }, "Test connection"), ai.key_source === "settings" ? h("button", { class: "danger", onclick: clear, disabled: aiOff }, "Remove key") : null, status),
          h("p", { class: "notes" }, `The key is stored in ${r.data_dir}\\settings.json on this computer (never in the project files you share). The GEMINI_API_KEY environment variable is used when no key is stored.`),
        )
      : h(
          "div",
          {},
          h("p", { class: "demo-note", id: "hosted-settings" }, ai.hosted_notice),
          h("p", { class: "notes" }, TIER_NOTE),
          h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: test, disabled: aiOff || !ai.has_key }, "Test connection"), status),
        ),
  );
}

// BuildMetric's notice and the licences of the packages it runs on (LICENSING.md).
export async function viewAbout() {
  const r = await api("GET", "/api/about");
  const rows = r.packages.map((p) =>
    h(
      "tr",
      {},
      h("td", {}, p.home ? h("a", { href: p.home, target: "_blank", rel: "noopener noreferrer" }, p.name) : p.name),
      h("td", {}, p.version),
      h("td", {}, p.licence),
      h("td", {}, p.built_in.map((b) => `${b.what}: ${b.licence}`).join("; ")),
      h("td", {}, p.note || ""),
      h("td", {}, h("a", { href: `/api/about/licences/${encodeURIComponent(p.name)}`, target: "_blank", rel: "noopener noreferrer" }, "Licence texts")),
    ),
  );
  return panel(
    "About BuildMetric",
    h("p", {}, `Version ${r.version}. ${r.notice}`),
    h("p", { class: "hint" }, r.licensing),
    r.source_url ? h("p", {}, "Source: ", h("a", { href: r.source_url, target: "_blank", rel: "noopener noreferrer" }, r.source_url)) : null,
    h("h3", {}, "Packages BuildMetric runs on"),
    h("div", { class: "table-wrap" }, h("table", { class: "edit about" }, h("thead", {}, h("tr", {}, ["Package", "Version", "Licence", "Built in", "Notes", ""].map((t) => h("th", {}, t)))), h("tbody", {}, rows))),
    h("h3", {}, "Programs BuildMetric can start but does not include"),
    h("ul", {}, r.external.map((e) => h("li", {}, `${e.program} (${e.licence}): ${e.use}`))),
  );
}
