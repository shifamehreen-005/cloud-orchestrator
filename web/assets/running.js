// Real pieces from this tab's session that still exist, shared by every page.

let pieces = [];
let building = false;
const watchers = new Set();
const tell = () => watchers.forEach((fn) => fn());

export const running = {
  list: () => pieces,
  count: () => pieces.length,
  set(next) {
    pieces = next;
    tell();
  },
  /** True while a real build is under way. Leaving then deserves a warning too. */
  building: (on) => {
    if (on !== undefined) building = on;
    return building;
  },
  watch: (fn) => watchers.add(fn),
};
