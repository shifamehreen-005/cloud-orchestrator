// Real pieces from this tab's session that still exist, shared by every page. A reload keeps them.
import { load, loadTrying, save, saveTrying } from "./memory.js";

const trying = loadTrying(); // The page was loaded again in the middle of a build, and nobody knows yet how it ended.
const known = load();
let pieces = [...known, ...trying.filter((p) => !known.some((k) => k.id === p.id || (p.name && k.action === p.action && k.name === p.name)))];
let open = trying.length > 0;
let building = false;
const watchers = new Set();
const tell = () => watchers.forEach((fn) => fn());

export const running = {
  list: () => pieces,
  count: () => pieces.length,
  set(next) {
    pieces = next;
    save(pieces);
    tell();
  },
  /** True while a real build is under way. Leaving then deserves a warning too. */
  building: (on) => {
    if (on !== undefined) building = on;
    return building;
  },
  /** The names a build may make, saved before its yes is sent. [] once we know how it ended. */
  expect: (next) => saveTrying(next),
  /** A build was cut off by a reload, and the server has not said yet how it ended. */
  cutOff: () => open,
  /** `standing` is the server's own list after that build, or null when the server knows nothing about it. */
  settle(standing) {
    if (!open) return;
    open = false;
    saveTrying([]);
    const doubt = new Set(trying.map((p) => p.id));
    running.set(standing ? pieces.filter((p) => !doubt.has(p.id) || p.left !== "unsure" || standing.some((x) => x.id === p.id)) : pieces);
  },
  watch: (fn) => watchers.add(fn),
};
