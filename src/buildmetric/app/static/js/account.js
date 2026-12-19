// Sign-in, account and users (M10e)

import { allowed, api, signInRequired } from "./api.js";
import { field, h, panel, table } from "./dom.js";
import { render } from "./layout.js";
import { toastError } from "./messages.js";
import { leaveEstimate, route } from "./router.js";
import { flush } from "./saving.js";
import { state } from "./state.js";

function renderDemoBanner() {
  const el = document.getElementById("demo-banner");
  if (!el) return;
  const text = state.session?.demo_banner || "";
  el.hidden = !text;
  el.textContent = text;
}

export function renderAccount() {
  renderDemoBanner();
  const user = state.session?.user;
  const badge = document.getElementById("user-badge");
  badge.hidden = !user;
  badge.textContent = user ? `${user.name} · ${user.role}` : "";
  badge.title = user ? `Signed in as ${user.login}` : "";
  document.getElementById("users-link").hidden = !(user && allowed("users"));
  document.getElementById("settings-link").hidden = !allowed("settings");
  document.getElementById("account-link").hidden = !user;
  document.getElementById("signout-link").hidden = !user;
}

export function viewLogin() {
  const login = h("input", { name: "login", autocomplete: "username", autocapitalize: "none", spellcheck: "false" });
  const password = h("input", { name: "password", type: "password", autocomplete: "current-password" });
  const failed = h("p", { class: "err", role: "alert" });
  const submit = async (e) => {
    e.preventDefault();
    failed.textContent = "";
    try {
      const r = await api("POST", "/api/auth/login", { login: login.value.trim(), password: password.value });
      if (state.lastLogin !== r.user.login) {
        // Another person: nothing of what the last one had open is kept.
        Object.assign(state, { dirty: false, estimateDirty: false, pid: null, meta: null, model: null, problems: [], result: null, evidence: null, eid: null, estimate: null, estimateDraft: null, estimateResult: null });
        state.selected.clear();
        state.openItems.clear();
      }
      Object.assign(state, { session: r, lastLogin: r.user.login, info: null, profiles: null });
      await route();
    } catch (err) {
      password.value = "";
      failed.textContent = err.message;
    }
  };
  setTimeout(() => login.focus(), 0);
  return panel(
    "Sign in",
    h("form", { class: "signin", onsubmit: submit }, field("Login", login), field("Password", password), h("button", { class: "primary", type: "submit" }, "Sign in")),
    failed,
    h("p", { class: "hint" }, "An owner of this BuildMetric gives you your login. ", h("a", { href: "#/about" }, "About BuildMetric and its licences")),
  );
}

export async function signOut(e) {
  e.preventDefault();
  await flush();
  await leaveEstimate();
  try {
    await api("POST", "/api/auth/logout");
  } catch (err) {
    return toastError(err.message);
  }
  Object.assign(state, { session: { auth: "required", user: null, demo_banner: state.session?.demo_banner || "" }, dirty: false, pid: null, meta: null, model: null, problems: [], result: null, evidence: null, info: null, profiles: null });
  state.selected.clear();
  state.openItems.clear();
  if (location.hash.replace(/^#\/?/, "") === "") route();
  else location.hash = "#/";
}

export function viewAccount() {
  const user = state.session?.user;
  if (!signInRequired() || !user) {
    return panel("Your account", h("p", { class: "muted" }, "Sign-in is turned off on this server, so there are no user accounts here. ", h("a", { href: "#/" }, "Back to Home")));
  }
  const current = h("input", { type: "password", autocomplete: "current-password" });
  const next = h("input", { type: "password", autocomplete: "new-password" });
  const again = h("input", { type: "password", autocomplete: "new-password" });
  const status = h("p", { class: "err" });
  const change = async () => {
    status.className = "err";
    if (next.value !== again.value) {
      status.textContent = "The two new passwords differ.";
      return;
    }
    try {
      await api("POST", "/api/auth/password", { current: current.value, new: next.value });
      for (const input of [current, next, again]) input.value = "";
      status.className = "hint";
      status.textContent = "Password changed. You were signed out on every other computer.";
    } catch (err) {
      status.textContent = err.message;
    }
  };
  return panel(
    "Your account",
    h("p", {}, `${user.name} (login ${user.login}), ${user.role}.`),
    h("h3", {}, "Change your password"),
    h("p", { class: "hint" }, "At least 10 characters: a few words that do not go together make a good one. Changing it signs you out on every other computer."),
    h("div", { class: "row" }, field("Current password", current), field("New password", next), field("New password again", again), h("button", { class: "primary", onclick: change }, "Change password")),
    status,
  );
}

const ROLES = { owner: "everything: every project and estimate, users and settings", estimator: "creates and measures the projects and estimates given; does not verify lines or confirm rule sets", reviewer: "opens the projects and estimates given; verifies lines and confirms rule sets; changes nothing else" };

export async function viewUsers() {
  if (!signInRequired()) {
    return panel("Users", h("p", { class: "muted" }, "Sign-in is turned off on this server, so there are no user accounts to manage. ", h("a", { href: "#/" }, "Back to Home")));
  }
  const [r, activity] = await Promise.all([api("GET", "/api/users"), api("GET", "/api/users/activity?limit=100")]);
  const failed = h("div", { class: "err" });
  const act = async (method, url, body) => {
    failed.replaceChildren();
    try {
      await api(method, url, body);
      render();
    } catch (err) {
      failed.replaceChildren(err.message, h("ul", { class: "issues" }, (err.detail?.problems || []).map((p) => h("li", {}, p))));
    }
  };
  const userUrl = (u, path = "") => `/api/users/${encodeURIComponent(u.login)}${path}`;
  const roleSelect = (value, attrs = {}) => h("select", attrs, Object.keys(ROLES).map((x) => h("option", { value: x, selected: x === value }, x)));
  const estimateName = Object.fromEntries(r.estimates.map((e) => [e.id, e.name]));
  const rows = r.users.map((u) => {
    const projects = new Set(u.projects);
    const estimates = new Set(u.estimates);
    const box = (set, id, label) => h("label", {}, h("input", { type: "checkbox", "data-id": id, checked: set.has(id), onchange: (e) => (e.target.checked ? set.add(id) : set.delete(id)) }), ` ${label}`);
    const password = h("input", { type: "password", placeholder: "new password", autocomplete: "new-password", style: "width:150px" });
    const access = u.role === "owner"
      ? h("span", { class: "muted" }, "every project and estimate")
      : h(
          "details",
          {},
          h("summary", {}, `${u.projects.length} project(s), ${u.estimates.length} estimate(s)`),
          h(
            "div",
            { class: "access" },
            h("strong", {}, "Projects"),
            r.projects.length ? r.projects.map((p) => box(projects, p.id, p.name)) : h("span", { class: "muted" }, "none yet"),
            h("strong", {}, "Estimates (and the projects of all their blocks)"),
            r.estimates.length ? r.estimates.map((e) => box(estimates, e.id, e.name)) : h("span", { class: "muted" }, "none yet"),
            h("div", {}, h("button", { class: "small", onclick: () => act("PUT", userUrl(u, "/access"), { projects: [...projects], estimates: [...estimates] }) }, "Save access")),
          ),
        );
    return h(
      "tr",
      { "data-login": u.login, class: u.active ? null : "muted" },
      h("td", {}, u.login),
      h("td", {}, u.name),
      h("td", {}, roleSelect(u.role, { onchange: (e) => act("PATCH", userUrl(u), { role: e.target.value }) })),
      h("td", {}, u.active ? "active" : "disabled"),
      h("td", { class: "nowrap" }, u.last_sign_in ? new Date(u.last_sign_in).toLocaleString() : "never"),
      h("td", {}, access, u.incomplete.length ? h("div", { class: "warn" }, `Cannot open ${u.incomplete.map((id) => estimateName[id] || id).join(", ")}: give the projects of every block too.`) : null),
      h(
        "td",
        { class: "nowrap" },
        password,
        " ",
        h("button", { class: "small", onclick: () => password.value && act("PATCH", userUrl(u), { password: password.value }) }, "Set password"),
        " ",
        h("button", { class: "small", onclick: () => act("PATCH", userUrl(u), { active: !u.active }) }, u.active ? "Disable" : "Enable"),
      ),
    );
  });
  const login = h("input", { name: "new-login", placeholder: "e.g. asha", autocomplete: "off", style: "width:120px" });
  const name = h("input", { name: "new-name", placeholder: "as shown in the app", style: "width:180px" });
  const role = roleSelect("estimator", { name: "new-role" });
  const password = h("input", { name: "new-password", type: "password", autocomplete: "new-password", style: "width:160px" });
  const add = () => act("POST", "/api/users", { login: login.value.trim(), name: name.value.trim() || login.value.trim(), role: role.value, password: password.value });
  const detail = (a) => Object.entries(a).filter(([k]) => !["time", "event", "login", "by"].includes(k)).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`).join("; ");
  return [
    panel(
      "Users",
      h("p", { class: "hint" }, "Owners open every project and estimate. Everyone else opens only what is ticked here; an estimate opens only with the projects of all its blocks."),
      h("ul", {}, Object.entries(ROLES).map(([k, v]) => h("li", {}, h("strong", {}, k), `: ${v}`))),
      failed,
      h("div", { class: "table-wrap" }, table(["Login", "Name", "Role", "State", "Last signed in", "May open", ""], rows)),
    ),
    panel(
      "Add a user",
      h("div", { class: "row" }, field("Login", login), field("Name", name), field("Role", role), field("Password", password), h("button", { class: "primary", onclick: add }, "Add user")),
      h("p", { class: "hint" }, "Give the password to them in person; they change it under Account. Others using BuildMetric over a network brings in PyMuPDF's GNU AGPL v3: read LICENSING.md first."),
    ),
    panel(
      "Sign-ins and changes",
      h("div", { class: "table-wrap", style: "max-height:40vh" }, table(["When", "What", "Who", "By", "Details"], activity.map((a) => h("tr", {}, h("td", { class: "nowrap" }, new Date(a.time).toLocaleString()), h("td", {}, a.event), h("td", {}, a.login || ""), h("td", {}, a.by || ""), h("td", { class: "notes" }, detail(a)))))),
    ),
  ];
}
