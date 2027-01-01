// Everything the site says and decides about money and clean-up. No page code here.

const CONSOLE = "https://console.cloud.google.com/";
const LIMITS = "https://cloud.google.com/free/docs/free-cloud-features#free-tier-usage-limits";

export const MONEY_NOTE = {
  title: "Real builds use your own money",
  // [bold part, the rest]
  lines: [
    ["Private to you:", " we build in your own Google Cloud, not ours."],
    ["Usually $0:", " a small test with photos, a list and messages."],
    ["Can cost more:", " servers and bigger databases, even when nobody uses them. A small Cloud SQL database starts at about $8 a month."],
    ["", "We'll tell you before we build anything that costs money."],
    ["When you're done, press Remove everything.", " It's on the last step."],
  ],
};

const SOON = " A Remove button for this page is coming soon.";
/** Only promise Remove everything once the server can do it. */
export const moneyLines = (canRemove) => (canRemove ? MONEY_NOTE.lines
  : [...MONEY_NOTE.lines.slice(0, -1), ["When you're done, delete what you built in Google Cloud.", ` The last step links to each piece.${SOON}`]]);

export const DONE_NOTE = {
  strong: "Done testing? Remove everything.",
  text: " These stay in your account and can cost money, even after you close this page.",
  sample: " This sample costs nothing, but real pieces stay in your account and can cost money, even after you close this page.",
};

/** `lost`: the button works, but not for these, because their chat is gone. */
export const doneNote = (canRemove, lost = false) => (lost ? { ...DONE_NOTE, strong: "Done testing? Delete these in Google Cloud.", text: `${DONE_NOTE.text} The chat that built them has ended, so our button can't remove them. Use the links.` }
  : canRemove ? DONE_NOTE : { ...DONE_NOTE, strong: "Done testing? Delete these in Google Cloud.", text: `${DONE_NOTE.text}${SOON}` });

export const WALLET_TITLE = "Your Google credit";
export const WALLET_QUESTION = "Where are you with Google Cloud?";
export const WALLETS = [
  {
    name: "New here",
    text: "New accounts can get $300 of credit for 90 days. Google asks for a card to sign up.",
    link: "See Google's offer",
    url: "https://cloud.google.com/free",
  },
  {
    name: "Credit used up",
    text: "If your trial ended, Google stops your projects, so nothing will build until you upgrade to a paid account. After that, small use within Google's monthly free limits still costs nothing, and anything above goes to your card.",
    link: "See the free limits",
    url: LIMITS,
  },
  {
    name: "Already paying",
    text: "Small use within Google's monthly free limits costs nothing. Anything above goes to your card.",
    link: "See the free limits",
    url: LIMITS,
  },
];

export const BUDGET = {
  link: "Set a budget alert",
  text: ". It emails you, but it doesn't stop the spending.",
  url: `${CONSOLE}billing/budgets`,
};

export const NO_BILLING = {
  text: "Billing is off for this project. Turn it on, or upgrade to a paid account if your free trial ended. Then try again.",
  link: "Open billing",
  url: `${CONSOLE}billing`,
};

export const cardLine = (wallet) => (wallet > 0 ? "Anything above the free limits goes to your card." : "");

/** The project check stopped because billing is off. */
export function isBillingBlock(snap, reply) {
  if (String(snap?.guard_status).toUpperCase() !== "BLOCK") return false;
  return snap.blocked?.code === "no_billing" || /billing is off for this project/i.test(reply || "");
}

export function safeConsoleUrl(url) {
  return typeof url === "string" && url.startsWith(CONSOLE) ? url : "";
}

/** Our guide for running it yourself. */
export const GUIDE = "https://github.com/shifamehreen-005/cloud-orchestrator/blob/main/docs/run-it-yourself.md";

/** Google's own pages: prices, help and the Google Cloud site. */
export function safeGoogleUrl(url) {
  return typeof url === "string" && (url.startsWith("https://cloud.google.com/") || url.split("#")[0] === GUIDE) ? url : safeConsoleUrl(url);
}

const COST_TEXT = {
  free: "usually $0 for a small test",
  low: "usually $0, more with heavy use",
  paid: "can cost money even when nobody uses it",
};

export function costText(piece) {
  if (piece?.removes) return "";
  const given = String(piece?.cost_text || "").trim();
  if (given && !/^free\.?$/i.test(given)) return given;
  return COST_TEXT[piece?.cost] || "cost not known, so check Google's pricing";
}

/** Paid pieces need the tick box. So does a piece whose cost we don't know, or that needs its own approval. */
const maySpend = (p) => !p.removes && p.cost !== "free" && p.cost !== "low";
export const ownApproval = (p) => Boolean(p.destructive || p.approval);
/** Every grant of access has its own tick, so the shared one leaves it out. */
const inSharedTick = (p) => ownApproval(p) && !p.grant;
export const needsTick = (pieces) => pieces.some((p) => maySpend(p) || inSharedTick(p));
/** What the tick agrees to, piece by piece. */
export const tickText = (pieces) => ["I agree.",
  ...pieces.filter(maySpend).map((p) => `${p.label} can cost money.`),
  ...pieces.filter(inSharedTick).map((p) => (p.approval ? `${p.approval.replace(/`/g, "")}.` : `${p.why || p.label}${p.name ? ` (${p.name})` : ""}.`))].join(" ");
/** `given` holds the ids of the grants that were ticked. */
export const mayBuild = (pieces, ticked, given = new Set()) => pieces.length > 0 && (ticked || !needsTick(pieces))
  && pieces.every((p) => !p.grant || given.has(p.id));

const wentAway = (r) => r.status === "deleted" || r.outcome === "removed" || r.outcome === "gone";
/** The pieces a delete took along, such as the databases on a server, by "action:name". */
const tookAlong = (results) => new Set(results.filter(wentAway).flatMap((r) => r.took || []));

const MADE = new Set(["created", "exists_owned", "updated"]);
// These act on something that already exists, so they are not pieces of their own.
const NOT_A_PIECE = /\.(delete|list|get|pull|publish|set|grant|update|access|cancel|stop|insert|seed|export|upload|promote|scale|rollback)/;

function deletedLast(service, name, progress) {
  let last = true;
  let at = -1;
  for (const e of progress || []) {
    if (e.kind !== "step_end" || String(e.action).split(".")[0] !== service) continue;
    if (String(e.message).split(" ").pop() === name && e.ts >= at) {
      at = e.ts;
      last = e.status === "deleted" || (e.status === "ok" && /\.delete_/.test(e.action));
    }
  }
  return last;
}

/** Pieces from this session that still exist. */
export function standingFrom(snap) {
  const results = Array.isArray(snap?.results) ? snap.results : [];
  const more = (r) => (r?.details ? { details: r.details } : {});
  const tell = (r) => r?.note || (r?.outcome === "asked" ? "Asked for, not finished yet." : "");
  if (Array.isArray(snap?.standing)) {
    return snap.standing.map((p) => {
      const r = results.find((x) => x.action === p.action && x.resource === p.name);
      return { ...p, tell: tell(r), ...more(r) };
    });
  }
  const service = (r) => String(r.action).split(".")[0];
  const deleted = new Set(results.filter(wentAway).map((r) => `${service(r)}:${r.resource}`));
  const took = tookAlong(results);
  return results
    .filter((r) => !took.has(`${r.action}:${r.resource}`))
    .filter((r) => MADE.has(r.status) && r.resource && !NOT_A_PIECE.test(r.action))
    .filter((r) => !deleted.has(`${service(r)}:${r.resource}`) || !deletedLast(service(r), r.resource, snap.progress))
    .map((r) => ({
      id: `${r.action}:${r.resource}`,
      action: r.action,
      label: r.label,
      name: r.resource,
      cost: r.cost,
      console_url: r.console_url,
      can_remove: true,
      tell: tell(r),
    }));
}

export const WAS_BUILT = "Was built. Check Google Cloud.";
export const sameName = (a, b) => a === b || a.endsWith(`/${b}`) || b.endsWith(`/${a}`);
const same = (a, b) => a.id === b.id || (Boolean(a.name && b.name) && sameName(a.name, b.name) && (!a.action || !b.action || a.action === b.action));

/**
 * The server's list, plus every piece this page knew and the server no longer mentions. After a
 * restart the server has forgotten, but Google hasn't. Only a delete takes a piece off the list.
 */
export function mergeStanding(known, snap) {
  const now = standingFrom(snap);
  const service = (action) => String(action).split(".")[0];
  const results = Array.isArray(snap?.results) ? snap.results : [];
  const deleted = results.filter((r) => wentAway(r) && r.resource);
  const took = tookAlong(results);
  // The server lists only what it made, so a piece that was there before this build is not ours.
  const before = Array.isArray(snap?.standing) ? results.filter((r) => ["exists_owned", "updated", "ok"].includes(r.status)) : [];
  const kept = known
    .filter((p) => !now.some((x) => same(x, p)))
    .filter((p) => p.can_remove === false || !before.some((r) => r.action === p.action && r.resource && sameName(r.resource, p.name)))
    .filter((p) => !deleted.some((r) => service(r.action) === service(p.action) && sameName(r.resource, p.name)))
    .filter((p) => !took.has(`${p.action}:${p.name}`))
    .map((p) => ({ ...p, can_remove: false, can_say_gone: false, note: p.note || WAS_BUILT }));
  return [...now, ...kept];
}

/** Pieces the live events call ready. They count from that moment, whatever happens to the server. */
export function readyPieces(pieces, states) {
  return pieces
    .filter((p, i) => ["ready", "built", "partly", "unsure"].includes(states[i]?.state) && p.name && !p.removes && !NOT_A_PIECE.test(p.action))
    .map((p) => {
      const { state } = states[pieces.indexOf(p)];
      return { id: `${p.action}:${p.name}`, action: p.action, label: p.label, name: p.name, cost: p.cost, console_url: p.console_url || CONSOLE, can_remove: true, left: LEFT[state] ? state : "" };
    });
}

/** Every piece a build may make, for when nobody hears how it ends. */
export const hoped = (pieces) => pieces.filter((p) => !p.removes && !NOT_A_PIECE.test(p.action))
  .map((p) => ({ id: `${p.action}:${p.name}`, action: p.action, label: p.label, name: p.name || "", console_url: p.console_url || CONSOLE }));

/** What is left after a clean-up. A piece leaves the list only when it is confirmed gone. */
export function afterCleanup(pieces, answer) {
  const results = new Map((answer?.results || []).map((r) => [String(r.id), r]));
  const listed = new Map((answer?.standing || []).map((p) => [String(p.id), p]));
  return pieces
    .filter((p) => results.get(String(p.id))?.status !== "gone" || listed.has(String(p.id)))
    .map((p) => {
      const r = results.get(String(p.id));
      const next = { ...p, ...listed.get(String(p.id)) };
      if (!r || r.status === "gone") return { ...next, note: "We couldn't confirm this one is gone." };
      next.note = r.message || (r.status === "by_hand" ? "Remove this one in Google Cloud." : "We couldn't remove this one.");
      next.details = r.details || "";
      next.outcome = r.outcome || "";
      if (r.warning) next.warning = r.warning;
      if (r.console_url) next.console_url = r.console_url;
      if (r.status === "by_hand") next.can_remove = false;
      return next;
    });
}

/** After "I checked, it's gone" for one piece. The server's answer is only about that one. */
export function afterChecked(pieces, answer) {
  const results = new Map((answer?.results || []).map((r) => [String(r.id), r]));
  return pieces
    .filter((p) => results.get(String(p.id))?.status !== "gone")
    .map((p) => {
      const r = results.get(String(p.id));
      return r ? { ...p, note: r.message || p.note, details: r.details || "", warning: r.warning || p.warning } : p;
    });
}

/** What to send with a clean-up. The server also looks whether the ones it can't remove are gone by now. */
export function cleanupIds(pieces, snap) {
  const known = new Set((snap?.standing || []).map((p) => String(p.id)));
  return pieces.filter((p) => p.can_remove !== false || known.has(String(p.id))).map((p) => p.id);
}

/** Pieces from another session that are on this computer's saved list. This page can't remove those. */
export function earlierText(snap) {
  const { command, earlier } = snap?.cleanup || {};
  return command && earlier > 0 ? `${plural(earlier, "piece")} from earlier ${earlier === 1 ? "is" : "are"} on this computer's saved list. To remove what this tool made, run this in your terminal. It asks before it deletes.` : "";
}

/** `command` is only there when the list is saved on this computer. */
export const keptText = (command) => (command ? "This list is saved on this computer too, so you can close the tab and remove the pieces another day."
  : "This list is kept in this tab only. Close the tab and the list is gone, but the pieces stay.");

/** What to say about the pieces a clean-up did not take away. */
export function leftoverText(left) {
  if (!left.length) return "";
  if (left.every((p) => p.outcome === "asked")) return `Google is still removing ${plural(left.length, "piece")}. Press Remove everything again in a few minutes to check.`;
  return `${plural(left.length, "piece")} ${left.length === 1 ? "is" : "are"} still there. The list says why.`;
}

/** What the list says about a piece whose step failed. It is there, or it may be. */
export const LEFT = { partly: "Partly set up", unsure: "Not sure, check Google Cloud" };

export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** `unsure`: how many of them may not be there at all. */
export function barText(n, unsure = 0) {
  if (!n) return "";
  return `${plural(n, "piece")} ${unsure ? "may still be" : n === 1 ? "is still" : "are still"} running in your Google Cloud.`;
}
