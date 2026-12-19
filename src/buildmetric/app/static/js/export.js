// Excel downloads: the template picker and the file.

import { h } from "./dom.js";
import { state } from "./state.js";

export function exportProfileQuery(prefix = "?") {
  return state.profileId ? `${prefix}profile=${encodeURIComponent(state.profileId)}` : "";
}

export function profilePicker() {
  const list = state.profiles || [];
  if (list.length <= 1) return null;
  const sel = h(
    "select",
    {
      class: "profile-select",
      "aria-label": "Workbook template profile",
      title: "Choose workbook layout / template profile for Excel export",
      onchange: (e) => {
        state.profileId = e.target.value;
      },
    },
    list.map((p) => {
      const val = p.id === "buildmetric_pwd_default" ? "" : p.id;
      const label = p.status === "CONFIRMED" ? p.name : `${p.name} (draft template)`;
      return h("option", { value: val, selected: (state.profileId || "") === val }, label);
    }),
  );
  sel.value = state.profileId || "";
  return h("label", { class: "row", style: "gap:6px" }, h("span", { class: "muted" }, "Template:"), sel);
}

// A file from the server (a workbook), or why not in `failed`.
export async function downloadFrom(url, fallback, failed) {
  failed.textContent = "";
  const res = await fetch(url);
  if (!res.ok) {
    let detail = "";
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : body.detail?.message || "";
    } catch (_) {}
    failed.textContent = detail || "The workbook cannot be written yet: run the takeoff and fix the problems it lists.";
    return;
  }
  const blob = await res.blob();
  const name = /filename="?([^"]+)"?/.exec(res.headers.get("Content-Disposition") || "")?.[1] || fallback;
  const a = h("a", { href: URL.createObjectURL(blob), download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}
