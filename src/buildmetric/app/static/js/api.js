// API

import { route } from "./router.js";
import { state } from "./state.js";

export async function api(method, url, body, isForm = false) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else {
      opts.body = JSON.stringify(body);
      opts.headers["Content-Type"] = "application/json";
    }
  }
  const res = await fetch(url, opts);
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    if (res.status === 401 && state.session?.user && !url.startsWith("/api/auth/")) {
      // The session ended (signed out elsewhere, or idle too long): sign in again, then carry on.
      state.session = { auth: "required", user: null };
      setTimeout(route, 0);
    }
    const detail = data && typeof data === "object" ? data.detail ?? data : data;
    const message = typeof detail === "string" ? detail : detail?.message || (Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : res.statusText);
    const err = new Error(message);
    err.status = res.status;
    err.detail = detail;
    throw err;
  }
  return data;
}

export const projectUrl = (path = "") => `/api/projects/${encodeURIComponent(state.pid)}${path}`;

// Sign-in (M10e). With sign-in off the app is one person's and everything is allowed. With it
// on, the server says what the signed-in user's role may do (`can`) and the app shows only that;
// the server checks every request either way.
export const signInRequired = () => state.session?.auth === "required";
export const needsSignIn = () => signInRequired() && !state.session.user;
export const allowed = (action) => !signInRequired() || Boolean(state.session.user && state.session.can.includes(action));

// Estimates are saved the same way, but only when valid: the server checks the whole estimate
// and stores nothing it would refuse to measure; its problems are shown instead.
export const estimateUrl = (path = "") => `/api/estimates/${encodeURIComponent(state.eid)}${path}`;
