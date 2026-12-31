// What this tab remembers across a reload: the names, types and links of pieces that may still
// be running. Never a key and never a message. sessionStorage ends with the tab.
import { LEFT, WAS_BUILT, safeConsoleUrl } from "./money.js";

const KEY = "pieces";
const FIELDS = ["id", "action", "label", "name", "console_url", "left"];

// A browser can block storage. Then the list lives only until a reload.
const tabStore = () => {
  try {
    return globalThis.sessionStorage;
  } catch {
    return undefined;
  }
};

export function save(pieces, store = tabStore()) {
  try {
    if (!pieces.length) store.removeItem(KEY);
    else store.setItem(KEY, JSON.stringify(pieces.map((p) => Object.fromEntries(FIELDS.map((f) => [f, String(p[f] ?? "")])))));
  } catch { /* nothing to do: see tabStore */ }
}

export function load(store = tabStore()) {
  try {
    const saved = JSON.parse(store.getItem(KEY));
    return saved.filter((p) => p && typeof p.id === "string" && typeof p.name === "string").map((p) => ({
      ...Object.fromEntries(FIELDS.map((f) => [f, String(p[f] ?? "")])),
      console_url: safeConsoleUrl(p.console_url),
      can_remove: false,
      note: p.left === "unsure" ? LEFT.unsure : WAS_BUILT,
    }));
  } catch {
    return [];
  }
}
