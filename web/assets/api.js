// Calls to our own server. A route the server doesn't have yet answers null.
import { KEY_WARNING } from "./keyshape.js";
import { passOn, takeOver } from "./memory.js";
import { NO_BILLING } from "./money.js";

const WORDS = {
  no_key: "Add your Gemini key first.",
  bad_key: "That Gemini key didn't work. Check it and paste it again.",
  no_quota: "Your Gemini key has run out of uses for now. Try again later, or use another key.",
  no_token: "Connect your Google Cloud first.",
  bad_token: "That Google Cloud code didn't work. Get a new one and paste it again.",
  expired_token: "Your Google Cloud code has run out. Get a new one and paste it again.",
  no_project: "Pick a Google Cloud project first.",
  busy: "Something is already running. Wait for it to finish, then try again.",
  key_in_message: KEY_WARNING,
  too_long: "That message is too long. Make it shorter and send it again.",
  session_gone: "This session has ended. Start again.",
  offline: "We couldn't reach the server. Check your connection, then try again.",
};
const UNKNOWN = "Something went wrong on our side. Try again in a moment.";

/** Words, and sometimes a link, for an error code. */
export function friendlyError(code, message = "") {
  if (code === "no_billing") return NO_BILLING;
  return { text: message || WORDS[code] || UNKNOWN };
}

function apiError(code, message) {
  return Object.assign(new Error(message), { code });
}

const newTab = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), (n) => n.toString(16).padStart(2, "0")).join("");
// Names this page. After a reload it is the same page, so it finds its chat again.
const here = takeOver() || newTab();

export function createApi(keys, fetcher = (...args) => fetch(...args), tab = here) {
  async function call(path, { method = "GET", body, optional = false } = {}) {
    const init = { method, headers: { "X-Tab": tab, ...keys.headers() }, cache: "no-store" };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetcher(path, init);
    } catch {
      throw apiError("offline", WORDS.offline);
    }
    const data = await response.json().catch(() => null);
    if (response.ok && data) return data;
    const code = String(data?.error?.code || "");
    if (!code && optional && [404, 405, 501].includes(response.status)) return null;
    throw apiError(code || "unknown", keys.scrub(friendlyError(code, data?.error?.message).text));
  }

  return {
    config: () => call("/api/config", { optional: true }),
    snapshot: () => call("/api/snapshot", { optional: true }),
    /** Opens this browser's chat, or goes on with it. Only the build page asks, and only once. */
    start: () => call("/api/session/start", { method: "POST", optional: true }),
    /**
     * `plan` is the plan on screen, and only a yes sends it. The server refuses a yes for any other plan.
     * `secrets` are the passwords for that plan, by step and field. They are never part of the message.
     */
    async chat(message, plan, secrets) {
      if (keys.isIn(message)) throw apiError("key_in_message", KEY_WARNING);
      const which = plan ? { plan_id: plan.plan_id, plan_hash: plan.plan_hash, ...(secrets ? { secrets } : {}) } : {};
      return call("/api/chat", { method: "POST", body: { message, ...which } });
    },
    /** The project check once more, for the plan that is blocked. Nothing is planned or built. */
    checkPlan: () => call("/api/plan/check", { method: "POST" }),
    /** Whether this computer has a Google login and Gemini. Never asked online. */
    login: () => call("/api/login/check", { method: "POST", optional: true }),
    reset: () => call("/api/session/reset", { method: "POST" }),
    checkKey: () => call("/api/key/check", { method: "POST", optional: true }),
    checkGcp: () => call("/api/gcp/check", { method: "POST", optional: true }),
    /** The yes to remove names the pieces and the list they were on. The server refuses it for any other list. */
    cleanup: (ids, listHash) => call("/api/cleanup", { method: "POST", body: { ids, confirm: true, list_hash: listHash }, optional: true }),
    /** The user looked in Google Cloud: this piece nobody was sure of is not there. Deletes nothing. */
    checkedGone: (id, listHash) => call("/api/cleanup/checked", { method: "POST", body: { id, confirm: true, list_hash: listHash } }),
    /** Sent as the tab closes, so nobody waits for the answer. The chat goes on in the visitor's other tabs. */
    end() {
      passOn(tab);
      Promise.resolve(fetcher("/api/session/end", { method: "POST", headers: { "X-Tab": tab }, keepalive: true })).catch(() => {});
    },
  };
}
