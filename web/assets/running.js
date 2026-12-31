// Real pieces from this tab's session that still exist, shared by every page. A reload keeps them.
import { load, save } from "./memory.js";

let pieces = load();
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
  watch: (fn) => watchers.add(fn),
};
