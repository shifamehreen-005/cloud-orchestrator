// What this tab remembers across a reload: the names, types and links of pieces that may still
// be running. Never a key and never a message. sessionStorage ends with the tab.
import { LEFT, WAS_BUILT, safeConsoleUrl } from "./money.js";

const KEY = "pieces";
const TRYING = "trying"; // What a build was making when the page went away.
const FIELDS = ["id", "action", "label", "name", "console_url", "left"];

// A browser can block storage. Then the list lives only until a reload.
const tabStore = () => {
  try {
    return globalThis.sessionStorage;
  } catch {
    return undefined;
  }
};

export function save(pieces, store = tabStore(), key = KEY) {
  try {
    if (!pieces.length) store.removeItem(key);
    else store.setItem(key, JSON.stringify(pieces.map((p) => Object.fromEntries(FIELDS.map((f) => [f, String(p[f] ?? "")])))));
  } catch { /* nothing to do: see tabStore */ }
}

export function load(store = tabStore(), key = KEY) {
  try {
    const saved = JSON.parse(store.getItem(key));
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

/** The pieces of a build, from before its yes until we know how it ended. */
export const saveTrying = (pieces, store) => save(pieces.map((p) => ({ ...p, left: "unsure" })), store, TRYING);
export const loadTrying = (store) => load(store, TRYING);

/** What a reload leaves for the page after it: who it was. It names the page, and is not a secret. */
export function passOn(tab, store = tabStore()) {
  try {
    store.setItem("tab", tab);
  } catch { /* see tabStore */ }
}
/** Takes that name, so it is never there while the page is open and a copied tab gets a name of its own. */
export function takeOver(store = tabStore()) {
  try {
    const tab = store.getItem("tab");
    store.removeItem("tab");
    return /^[0-9a-f]{24}$/.test(tab) ? tab : "";
  } catch {
    return "";
  }
}
