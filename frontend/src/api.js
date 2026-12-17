import { apiFailureMessage } from "./apiErrors.js";

// Production (import.meta.env.PROD): same-origin unless VITE_API_URL is a real URL.
// Local: .env may set https://127.0.0.1:8000 / :8001. Render build uses VITE_API_URL=.
const configured = String(import.meta.env.VITE_API_URL ?? "").trim();
const isLocalhostApi = /^(https?:\/\/)?(127\.0\.0\.1|localhost)(:\d+)?$/i.test(
  configured.replace(/\/$/, ""),
);
// Local dev always uses the Vite server. A stale VITE_API_URL such as :8001 or :8011
// would bypass the proxy and fail in the browser.
export const API_URL = (
  import.meta.env.DEV || !configured || isLocalhostApi ? "" : configured
).replace(/\/$/, "");

export function apiUrl(path) {
  if (!API_URL) return path;
  return `${API_URL}${path}`;
}

export function storedAuthHeader() {
  try {
    const token = window.sessionStorage.getItem("hamster-auth");
    return token ? { Authorization: `Basic ${token}` } : {};
  } catch {
    return {};
  }
}

export async function api(path, { method = "GET", body, raw = false } = {}) {
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  const headers = { ...storedAuthHeader() };
  if (!(body === undefined || isForm || raw)) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(apiUrl(path), {
      method,
      credentials: "include",
      headers,
      body: body === undefined ? undefined : isForm || raw ? body : JSON.stringify(body),
    });
  } catch (exc) {
    const error = new Error(apiFailureMessage(0, ""));
    error.status = 0;
    error.uncertain = true;
    error.cause = exc;
    throw error;
  }
  const text = await response.text();
  let payload = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = null;
    }
  }
  if (!response.ok) {
    const detail = payload && typeof payload.detail === "string" ? payload.detail : "";
    const error = new Error(apiFailureMessage(response.status, detail));
    error.status = response.status;
    // Proxy timeouts and dropped connections can arrive after the server saved.
    error.uncertain =
      response.status === 502 ||
      response.status === 503 ||
      response.status === 504 ||
      !detail;
    throw error;
  }
  return payload;
}
