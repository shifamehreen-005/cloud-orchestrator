// The visitor's keys. They live in this closure only: never in storage, a cookie,
// a URL, the page or an error message. Closing or reloading the tab forgets them.

import { looksLikeKey } from "./keyshape.js";

export const IDLE_MS = 30 * 60 * 1000;

export function createKeys(now = Date.now) {
  let gemini = "";
  let gcp = "";
  let project = "";
  let last = now();

  const clean = (value) => {
    const text = String(value ?? "").trim();
    return /^[\x21-\x7e]+$/.test(text) ? text : "";
  };
  const clear = () => {
    gemini = "";
    gcp = "";
    project = "";
  };
  /** Erases the keys if they have gone unused too long. True when it erased something. */
  const expireIfIdle = () => {
    if (now() - last < IDLE_MS || !(gemini || gcp)) return false;
    clear();
    return true;
  };

  return {
    clear,
    isIdle: () => now() - last >= IDLE_MS,
    expireIfIdle,
    touch() {
      expireIfIdle();
      last = now();
    },
    setGemini(value) {
      gemini = clean(value);
      last = now();
      return Boolean(gemini);
    },
    setGcp(value) {
      gcp = clean(value);
      last = now();
      return Boolean(gcp);
    },
    setProject(value) {
      project = clean(value);
      return Boolean(project);
    },
    dropGemini() {
      gemini = "";
    },
    dropGcp() {
      gcp = "";
      project = "";
    },
    hasGemini: () => Boolean(gemini),
    hasGcp: () => Boolean(gcp),
    project: () => project,
    headers() {
      expireIfIdle();
      const out = {};
      if (gemini) out["X-Gemini-Key"] = gemini;
      if (gcp) out["X-Gcp-Token"] = gcp;
      if (project) out["X-Gcp-Project"] = project;
      return out;
    },
    /** True when a message has one of these keys, or anything shaped like a key, in it. */
    isIn(text) {
      const joined = String(text ?? "").replace(/[\s\p{Cf}]/gu, "");
      return looksLikeKey(text) || [gemini, gcp].some((secret) => secret.length >= 8 && joined.includes(secret));
    },
    /** Takes any key out of text before it is shown. */
    scrub(text) {
      let out = String(text ?? "");
      for (const secret of [gemini, gcp]) if (secret) out = out.split(secret).join("***");
      return out;
    },
  };
}

export const keys = createKeys();
