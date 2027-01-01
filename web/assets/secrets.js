// Passwords for the plan on screen. They live in this closure and in the boxes only: never in
// storage, a URL, the chat or the page's own data. They go out once, with the yes.

const LETTERS = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"; // No l, I or O: they look like 1 and 0.
const EVERY = `${LETTERS}23456789-_`;
const KINDS = [/[a-z]/, /[A-Z]/, /[0-9]/, /[-_]/];
const LENGTH = 24;

/** A strong password. It starts with a letter, so no command can take it for an option. */
export function strongPassword(random = (array) => crypto.getRandomValues(array)) {
  const pick = (from) => {
    // Numbers past the last full round are thrown away, so every letter is as likely as the next.
    const limit = 256 - (256 % from.length);
    for (;;) {
      const [n] = random(new Uint8Array(1));
      if (n < limit) return from[n % from.length];
    }
  };
  for (;;) {
    const made = pick(LETTERS) + Array.from({ length: LENGTH - 1 }, () => pick(EVERY)).join("");
    if (KINDS.every((kind) => kind.test(made))) return made;
  }
}

/** Every box a plan needs, as [step id, field, label, shortest length]. */
export const wanted = (pieces) => pieces.flatMap((p) => (p.secrets || []).map((x) => [p.id, x.field, x.label, x.min_length || 0]));

/** What is wrong with a password, or "". The server checks the same before anything is built. */
export function problem(value, shortest = 0) {
  if (!value || !shortest) return "";
  if (/\p{Cc}/u.test(value)) return "It has a character that can't be used in a password.";
  return [...value].length < shortest ? `Use at least ${shortest} characters.` : "";
}

export function createBoxes() {
  const values = new Map();
  const at = (step, field) => JSON.stringify([step, field]);
  const get = (step, field) => values.get(at(step, field)) || "";
  return {
    get,
    set(step, field, value) {
      values.set(at(step, field), String(value));
    },
    /** Forgets them all. True when there was one. */
    clear() {
      const had = [...values.values()].some(Boolean);
      values.clear();
      return had;
    },
    filled: (pieces) => wanted(pieces).every(([step, field, , shortest]) => get(step, field).trim() !== "" && !problem(get(step, field), shortest)),
    /** What goes with the yes, or null when this plan needs no password. */
    values(pieces) {
      const all = {};
      for (const [step, field] of wanted(pieces)) (all[step] ||= {})[field] = get(step, field);
      return Object.keys(all).length ? all : null;
    },
  };
}
