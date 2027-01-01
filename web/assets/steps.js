// What the build page works out from the server's snapshot and live events.

import { plainText } from "./format.js";
import { LEFT, sameName } from "./money.js";

export const STEP_NAMES = ["Connect", "Describe", "Check", "Build", "Your cloud"];
export const COLORS = ["#46b78c", "#ffd166", "#ff8a5b", "#7fa8ff", "#f2a5c8", "#c3a6f5", "#8fd8ea", "#c9d46a", "#d8b48f", "#c4ccdb"];

// Every word the server can read as a yes (agents/consent.py). A message made only of
// these, or of the plan's own step names, belongs on the plan's yes button.
const YES_WORDS = new Set("yes yep yeah yup ok okay sure go ahead do it proceed confirm confirmed agreed agree approve approved build create make set up them this that plan the all everything i we accept cost costs please now and then".split(" "));
const plainWords = (text) => String(text || "").toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f'’`*"“”]/g, "")
  .replace(/[,!;:]|\.+(?=\s|$)/g, " ").split(/\s+/).filter(Boolean);
export function isYes(text, pieces = []) {
  const said = plainWords(text);
  const names = new Set(pieces.flatMap((p) => [...plainWords(p.id), ...plainWords(p.action), ...plainWords(p.grant?.who)]));
  return said.length > 0 && said.every((word) => YES_WORDS.has(word) || names.has(word));
}

// [match, label, short word for the block, why, service]
const KINDS = [
  [/^storage\./, "A place for files", "files", "Holds the pictures and files people upload.", "Cloud Storage"],
  [/^firestore\./, "A list of records", "records", "Remembers each item and its details.", "Firestore"],
  [/^pubsub\..*subscription/, "A listener", "listener", "Holds each message until your app reads it.", "Pub/Sub"],
  [/^pubsub\./, "An alert", "alerts", "Passes a message along. Your app still has to send the email or text.", "Pub/Sub"],
  [/^iam\./, "An app account", "account", "Lets your app use the other pieces safely.", "IAM"],
  [/^secret/, "A safe for secrets", "secret", "Keeps a password out of your code.", "Secret Manager"],
  [/^monitoring\..*alert/, "A health warning", "warning", "Shows an alert in Google Cloud. It doesn't email you yet.", "Cloud Monitoring"],
  [/^monitoring\./, "A status page", "status", "Shows whether things are working.", "Cloud Monitoring"],
  [/^bigquery\./, "A data table", "data", "Stores data you want to ask questions about.", "BigQuery"],
  [/^compute\./, "A server", "server", "A computer that runs in the cloud.", "Compute Engine"],
  [/^cloud_sql\./, "A SQL database", "database", "Stores your data in linked tables.", "Cloud SQL"],
  [/^cloud_run\./, "A running app", "app", "Puts your app on the web.", "Cloud Run"],
  [/^artifacts\./, "A shelf for app builds", "builds", "Keeps the packaged versions of your app.", "Artifact Registry"],
  [/^logging\./, "A log keeper", "logs", "Saves a record of what happened.", "Cloud Logging"],
  [/^vpc\./, "A private network", "network", "Lets your pieces talk to each other.", "VPC"],
  [/^gke\./, "A cluster", "cluster", "Runs many containers together.", "Kubernetes Engine"],
  [/^vertex/, "An AI model", "AI", "Trains or runs a model.", "Vertex AI"],
  [/^dataflow\./, "A data pipeline", "pipeline", "Moves and changes data as it flows.", "Dataflow"],
  [/^dataproc\./, "A big data job", "job", "Works through a lot of data.", "Dataproc"],
  [/^cloud_deploy\./, "A release pipeline", "releases", "Rolls out new versions of your app.", "Cloud Deploy"],
];
// Actions that make something new. The rest change something that is already there.
const MAKES = /\.(create|deploy|launch|submit|train|batch|snapshot|build|helm)/;

// Taking something away has no cost, and nothing new lands in the cloud.
const REMOVES = /\.(delete|cancel)_/;
/** A failed step can leave something behind, unless the server is sure or it says that it changed nothing. */
export const partMayExist = (piece) => piece.state === "failed" && !piece.nothingMade && !/nothing was changed/i.test(piece.message || "");
/** The pieces that land as blocks, each with its place in the plan. */
export const landing = (pieces) => pieces.map((piece, at) => ({ piece, at })).filter(({ piece }) => !piece.removes);

export function describe(action = "") {
  const kind = KINDS.find(([re]) => re.test(action));
  if (!kind) return { label: "A piece of your cloud", short: "piece", why: "", service: "Google Cloud" };
  const [, label, short, why, service] = kind;
  if (MAKES.test(action)) return { label, short, why, service };
  const verb = action.split(".")[1]?.replace(/_/g, " ") || "change";
  return { label: verb[0].toUpperCase() + verb.slice(1), short, why: "Changes something you already have.", service };
}

const NAME_KEYS = [
  "bucket", "bucket_name", "topic", "subscription", "database", "database_id", "secret_id", "account_id",
  "instance", "service", "dataset", "table", "repository", "network", "sink", "cluster_name", "display_name", "name",
];

function nameOf(step) {
  // A subscription also names its topic, and it's the subscription we're making.
  const names = /subscription/.test(step.action) ? ["subscription", ...NAME_KEYS] : NAME_KEYS;
  const key = names.find((k) => step.params?.[k]);
  return key ? String(step.params[key]) : "";
}

const planSteps = (snap) => (Array.isArray(snap?.diagram?.plan?.steps) ? snap.diagram.plan.steps : []);
export const planKey = (snap) => (planSteps(snap).length ? JSON.stringify(snap.diagram.plan) : "");

/** What each piece needs first and its turn, as the server says. Without that nothing is made up. */
function placesOf(graph) {
  const order = Array.isArray(graph?.order) ? graph.order : [];
  const edges = Array.isArray(graph?.edges) ? graph.edges : [];
  return (id) => ({ needs: edges.filter((e) => e.target === id).map((e) => e.source), ...(order.includes(id) && { turn: order.indexOf(id) }) });
}

/** The pieces to show, from plan_steps, or from the plan itself when the server has no plan_steps. */
export function planPieces(snap) {
  const steps = planSteps(snap);
  const costs = new Map((snap?.diagram?.nodes || []).map((n) => n?.data || n || {}).map((n) => [n.id, n.cost]));
  const place = placesOf(snap?.plan_graph);
  if (Array.isArray(snap?.plan_steps)) {
    const pieces = snap.plan_steps.map((p) => {
      const step = steps.find((s) => s.id === p.id);
      const known = describe(step?.action);
      return {
        id: p.id,
        action: step?.action || "",
        name: p.name || "",
        label: p.label || known.label,
        short: step ? known.short : String(p.label || "piece").split(" ").pop(),
        why: p.why || known.why,
        service: known.service,
        cost: p.cost || "",
        cost_text: p.cost_text || "",
        destructive: Boolean(p.destructive),
        removes: Boolean(p.removes),
        facts: Array.isArray(p.facts) ? p.facts : [],
        approval: p.approval || "",
        console_url: p.console_url || "",
        secrets: Array.isArray(p.secrets) ? p.secrets : [],
        grant: p.grant || null,
        ...place(p.id),
      };
    });
    return pieces.sort((a, b) => (a.turn ?? 0) - (b.turn ?? 0)); // In the order they are built.
  }
  return steps.map((s) => ({ id: s.id, action: s.action, name: nameOf(s), ...describe(s.action), cost: costs.get(s.id) || "", cost_text: "", removes: REMOVES.test(s.action), facts: [], approval: "", ...place(s.id) }));
}

/** `outcome` is the server's word for a piece that is removed, was already gone, or was only asked for. */
function stateOf({ status, message, outcome, data }) {
  const became = outcome || data?.outcome;
  if (["removed", "gone", "asked", "partly", "unsure", "blocked"].includes(became)) return became;
  if (status === "failed" && /^blocked by /.test(data?.why || "")) return "blocked"; // It never ran.
  if (became === "not_saved") return "kept"; // It was already there, and the new password was dropped.
  if (status === "deleted") return "removed";
  if (["created", "exists_owned", "updated"].includes(status)) return "ready";
  if (status === "ok") return /dry run/i.test(message || "") ? "practice" : "ready";
  if (status === "needs_approval") return "approval";
  return "failed";
}

/**
 * The state of each piece: waiting, building, ready, practice, approval, failed,
 * blocked, skipped, unknown, removed, gone, asked, partly, unsure or kept. Pass `results` once the turn is over. After that, a piece
 * the server said nothing about is never called ready.
 */
export function stepStates(pieces, events, results) {
  const out = pieces.map(() => ({ state: "waiting", message: "" }));
  const find = (e, open) => {
    if (e.step_id) return pieces.findIndex((p) => p.id === e.step_id);
    const same = pieces.map((p, i) => i).filter((i) => pieces[i].action === e.action && open(out[i].state));
    return same.find((i) => pieces[i].name && String(e.message).includes(pieces[i].name)) ?? same[0] ?? -1;
  };
  const unfinished = (s) => s === "waiting" || s === "building";
  for (const e of events) {
    if (e.kind !== "step_start" && e.kind !== "step_end") continue;
    const i = find(e, unfinished);
    if (i < 0) continue;
    // A bare "ok" is also what a practice run sends, so wait for the results.
    const state = e.kind === "step_start" ? "building" : stateOf(e);
    out[i] = { state: e.status === "ok" && state !== "gone" ? "building" : state, message: "" };
  }
  if (!results) return out;

  const left = [...results];
  return out.map((now, i) => {
    const p = pieces[i];
    const at = left.findIndex((r) => r.action === p.action && (!r.resource || !p.name || sameName(r.resource, p.name)));
    if (at >= 0) {
      const [r] = left.splice(at, 1);
      return { state: stateOf(r), message: r.note ?? r.message ?? "", details: r.details || "", url: r.console_url || "", ...(r.nothing_made === true && { nothingMade: true }) };
    }
    if (now.state === "waiting") return { state: "skipped", message: "" };
    if (now.state === "building") return { state: "unknown", message: "" };
    return now;
  });
}

/** After losing the server: what was ready stays built, and nothing goes back to waiting. */
export function keepBuilt(before, now) {
  return now.map((next, i) => {
    const was = before[i]?.state;
    if (!["waiting", "skipped"].includes(next.state)) return next;
    if (was === "ready" || was === "built") return { state: "built", message: "" };
    if (["failed", "blocked", "removed", "gone", "asked", "kept", "partly", "unsure"].includes(was)) return before[i];
    return next.state === "waiting" ? { state: "unknown", message: "" } : next;
  });
}

const isPiece = (p, x) => x.action === p.action && Boolean(x.name && p.name) && sameName(x.name, p.name);

/** The state of each piece of the last plan on the last step: what the build said, or what the list says. "" for all when nothing is known. */
export function cloudStates(pieces, states, list) {
  const now = pieces.map((p, i) => {
    const there = list.find((x) => isPiece(p, x));
    if (LEFT[there?.left]) return there.left;
    return states[i]?.state || (there ? "ready" : "");
  });
  return now.some(Boolean) ? now.map((state) => state || "unfinished") : now;
}

/** How each piece of the last build ended, for a page that was opened again. [] when the plan on show was not built. */
export function endedStates(pieces, snap) {
  if (!pieces.length || !snap || snap.plan_id) return [];
  let run = [], now = [];
  for (const e of snap.progress || []) {
    if (e.kind === "plan") now = []; // Each plan starts a new part of the chat.
    if (e.kind !== "step_end") continue;
    now.push(e);
    run = now;
  }
  // Another plan can have the same step ids.
  const about = (p, e) => {
    const name = String(e.message || "").split(" ")[1];
    return (!e.action || e.action === p.action) && (!name || !p.name || /\.grant_/.test(p.action) || sameName(name, p.name));
  };
  if (!run.length || run.some((e) => !pieces.some((p) => p.id === e.step_id && about(p, e)))) return [];
  const results = snap.results || [];
  const deleted = results.filter((r) => r.status === "deleted" && r.resource);
  return stepStates(pieces, run, results).map((s, i) => {
    const p = pieces[i];
    const gone = s.state === "ready" && p.name && !(snap.standing || []).some((x) => isPiece(p, x))
      && deleted.some((r) => r.action.split(".")[0] === p.action.split(".")[0] && sameName(r.resource, p.name));
    return gone ? { state: "removed", message: "" } : s;
  });
}

/** After a clean-up: the pieces that were on the list and are not any more are removed. */
export function takenAway(pieces, states, before, after) {
  return pieces.map((p, i) => (before.some((x) => isPiece(p, x)) && !after.some((x) => isPiece(p, x)) ? { state: "removed", message: "" } : states[i] || { state: "", message: "" }));
}

/** The title while building. `unsure`: the turn broke off, so a piece may exist. */
export function buildTitle({ lost, stopped, unsure }) {
  if (lost) return "We lost touch with the server";
  if (unsure) return "We're not sure it started";
  return stopped !== null ? "It didn't start" : "Building it now";
}

/** The title of the last step: how many pieces are there, and the ones that didn't finish. */
export function cloudTitle(count, unfinished, practice, removed = 0, kept = 0) {
  if (kept) return "Your new password was not saved";
  if (count) return unfinished.length ? "Some of it is in your cloud" : "It's in your cloud";
  if (practice) return "That was a practice run";
  if (removed) return unfinished.length ? "Some of it is removed" : "It's removed";
  return unfinished.some((p) => ["unknown", "unsure"].includes(p.state)) ? "We're not sure what got built" : "Nothing new was built";
}

/** Where a finished turn leads: chat, plan or built. */
export function turnOutcome(snap, events, planBefore) {
  if (events.some((e) => e.kind === "step_end")) return "built";
  if (snap?.needs_clarification || !planPieces(snap).length) return "chat";
  if (planKey(snap) !== planBefore) return "plan";
  return events.some((e) => e.kind === "plan" && e.agent === "orchestrator") ? "plan" : "chat";
}

/** One short line for a live event, or null when it's only noise. */
export function progressLine(event, pieces = []) {
  const blob = event.agent === "guard" ? "guard" : ["worker", "gcloud"].includes(event.agent) ? "worker" : "planner";
  const message = String(event.message || "");
  const piece = pieces.find((p) => (event.step_id ? p.id === event.step_id : p.action && p.action === event.action));
  if (event.kind === "step_start") return { blob: "worker", text: `Building: ${piece?.label || "the next piece"}` };
  if (event.kind === "step_end") {
    const label = piece?.label || "One piece";
    const state = stateOf(event);
    if (event.status === "ok" && state !== "gone") return null;
    const said = { ready: " is ready", approval: " needs your yes", removed: ": removed", gone: ": was already gone", asked: ": asked for, not finished yet", partly: " is only partly set up", unsure: ": not sure it was made", kept: ": already there. Your new password was not saved", blocked: " was skipped, because one it needs didn't work" };
    return { blob: "worker", text: label + (said[state] || " didn't work") };
  }
  if (event.agent === "orchestrator") return null;
  if (event.kind === "phase") {
    if (/^start planner/.test(message)) return { blob, text: "Reading what you asked for" };
    if (/^start guard/.test(message)) return { blob, text: "Checking the names, the project and the cost" };
    if (/^start worker/.test(message)) return { blob, text: "Getting ready to build" };
    if (/^(start|end) /.test(message)) return null;
  }
  if (event.kind === "plan") return { blob, text: "The plan is drawn up" };
  if (event.kind === "question") return { blob, text: "Working out what to ask you" };
  if (event.kind !== "info" || !message || /^(tool |event stream|pass |warn |using )/i.test(message)) return null;
  return { blob, text: plainText(message).slice(0, 140) };
}

export const stillWorking = (lastNews, now) => now - lastNews >= 20000;

/** Blocks go in rows of two, then one, resting on the ground. `lift` raises the cloud. */
export function blockSpots(count) {
  const spots = [];
  let row = 0;
  while (spots.length < count) {
    const y = 230 - row * 62;
    const left = count - spots.length;
    if (row % 2 === 0 && left > 1) spots.push({ x: 164, y }, { x: 32, y });
    else spots.push({ x: 100, y });
    row += 1;
  }
  return { spots, lift: Math.max(0, row - 2) * 62 };
}
