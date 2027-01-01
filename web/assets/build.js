// The build page: Connect, Describe, Check, Build, Your cloud.
import { createApi, friendlyError } from "./api.js";
import { blob } from "./blobs.js";
import { h, out, s } from "./dom.js";
import { inShort, parseReply, parseSpans, plainText, pointToButton } from "./format.js";
import { colorsOf, graph } from "./graph.js";
import { KEY_WARNING } from "./keyshape.js";
import { keys } from "./keys.js";
import {
  BUDGET, GUIDE, MONEY_NOTE, NO_BILLING, WALLETS, WALLET_QUESTION, WALLET_TITLE,
  afterChecked, afterCleanup, cardLine, cleanupIds, costText, doneNote, earlierText, hoped, isBillingBlock, keptText, LEFT, leftoverText, mayBuild, mergeStanding, moneyLines, needsTick, ownApproval, readyPieces, safeConsoleUrl, sameName, tickText,
} from "./money.js";
import { running } from "./running.js";
import { IDEAS, SAMPLE_COST } from "./sample.js";
import { createBoxes, problem as passwordProblem, strongPassword, wanted } from "./secrets.js";
import {
  STEP_NAMES, blockSpots, buildTitle, cloudStates, cloudTitle, describe, endedStates, isYes, keepBuilt, landing, partMayExist, planKey, planPieces,
  progressLine, stepStates, stillWorking, takenAway, turnOutcome,
} from "./steps.js";

const CONNECT = 0, DESCRIBE = 1, CHECK = 2, BUILD = 3, CLOUD = 4;
const FREE_PAGE = "https://cloud.google.com/free";
const EXAMPLE_BLOCKS = ["photos", "records", "alerts"];
const api = createApi(keys);
const passwords = createBoxes(); // What is typed on the plan. Never put in S, which is shown and kept.

// Kept while the tab is open, so visiting another page and coming back loses nothing.
const fresh = () => ({
  step: CONNECT, far: CONNECT, chat: [], draft: IDEAS[0].text, snap: null, plan: null, pieces: [], states: [],
  busy: false, live: null, ticked: false, given: new Set(), stopped: null, codeOver: false, lost: false, unsure: false, asking: "",
  error: null, notice: "", cleared: 0, back: false,
});
let S = fresh();
let config = null; // null until the server answers
let wallet = 0;
let projects = null; // the list from Google, or null when the server has no list
let sample = null; // { idea, standing } while trying the sample
let events = [];
let since = 0;
let lastNews = 0;
let source = null;
let timer = 0;
let landed = new Set(); // The pieces whose landing was already shown.
let opening = null; // the one request that opens the chat
let login = null; // What this computer has, or null while we look. Only on your own computer.
let checking = ""; // "key" or "gcp" while Google looks at it

const needs = (what) => Boolean(config?.[what]);
/** True once the server can do this. Until then the page says "coming soon". */
const live = (feature) => config?.features?.[feature] === true;
const connected = () => config && (!needs("needs_key") || keys.hasGemini()) && (!needs("needs_gcp") || (keys.hasGcp() && keys.project()));
const projectName = () => keys.project() || S.snap?.project || config?.project || "";
const standing = () => (sample ? sample.standing : running.list());
const labelOf = (p) => p.label || describe(p.action || "").label;
const words = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"];
const pieceCount = (n) => `${words[n] || n} piece${n === 1 ? "" : "s"}`;

// ---- small parts ----

const button = (kind, text, onclick, disabled = false) => h("button", { type: "button", class: `btn ${kind}`, onclick, disabled }, text);
const toCloud = (url) => safeConsoleUrl(url) && out(safeConsoleUrl(url), "Open in Google Cloud");

function warnIcon() {
  return s("svg", { viewBox: "0 0 44 40", width: 44, height: 40, "aria-hidden": "true" },
    s("path", { d: "M22 4L41 36H3z", fill: "#c2321a", stroke: "#c2321a", "stroke-width": 5, "stroke-linejoin": "round" }),
    s("path", { d: "M22 14v11", stroke: "#fff", "stroke-width": 4, "stroke-linecap": "round" }),
    s("circle", { cx: 22, cy: 31.5, r: 2.5, fill: "#fff" }));
}
const redLine = (strong, text) => h("div", { class: "note line", role: "note" }, warnIcon(), h("p", null, strong && h("strong", null, strong), text));

function spans(list) {
  return list.map((x) => (x.href ? out(x.href, x.text) : x.bold ? h("strong", null, x.text) : x.code ? h("code", null, x.text) : x.text));
}
function replyParts(text) {
  return h("div", { class: "reply" }, parseReply(text).map((b) => {
    if (b.type === "heading") return h("h3", null, spans(b.spans));
    if (b.type === "ol" || b.type === "ul") return h(b.type, null, b.items.map((i) => h("li", null, spans(i))));
    if (b.type === "table") return h("table", null, b.rows.map((r, i) => h("tr", null, r.map((c) => h(i ? "td" : "th", null, spans(c))))));
    if (b.type === "code") return h("pre", null, b.text);
    return h("p", null, spans(b.spans));
  }));
}
/** What Google itself said, for who wants to know. */
const detailsOf = (text) => text && h("details", { class: "small said" }, h("summary", null, "Details"), h("div", null, text));
const errorBox = (at = "") => S.error && (S.error.at || "") === at && h("p", { class: "box bad", role: "alert" }, plainText(S.error.text), S.error.url && [" ", out(S.error.url, S.error.link)]);
const noticeBox = () => S.notice && h("p", { class: "box info", role: "status" }, plainText(S.notice));
const sampleTag = () => sample && h("p", { class: "sample" }, "Sample: made-up data, nothing real");

const liveText = () => (stillWorking(lastNews, Date.now()) ? `Still working. ${S.live.text}` : S.live.text);
const liveLine = () => S.busy && S.live && h("div", { class: "live", id: "live" }, blob(S.live.blob, 72, true), h("p", null, liveText()));

/** Read out by screen readers. The element stays put while the card is redrawn. */
function say(text) {
  const line = document.getElementById("say");
  if (line && line.textContent !== text) line.textContent = text;
}

// ---- drawing ----

function draw(focus = false) {
  const card = document.getElementById("card");
  if (!card) return;
  const steps = [drawConnect, drawDescribe, drawCheck, drawBuild, drawCloud];
  const typing = Object.values(boxes).find((box) => box === document.activeElement);
  card.replaceChildren(h("div", null, sampleTag(), steps[S.step]()));
  document.getElementById("rail").replaceChildren(...STEP_NAMES.map((name, i) => h("li", null, h("button", {
    type: "button",
    class: i < S.step ? "past" : "",
    "aria-current": i === S.step ? "step" : null,
    disabled: i !== S.step && (i > S.far || i === BUILD || S.busy || (i === CHECK && !S.pieces.length)),
    onclick: () => goTo(i),
  }, name))));
  drawBlocks();
  if (typing?.isConnected && !focus) typing.focus({ preventScroll: true }); // A check of the other box can end while you type.
  if (focus) {
    const title = card.querySelector("h1");
    title?.setAttribute("tabindex", "-1");
    title?.focus({ preventScroll: true });
    scrollTo(0, 0);
  }
}

const INK = { stroke: "#14213d", "stroke-width": 4 };
/** The cloud in a hard hat. */
const mascot = () => [
  s("path", { d: "M104 132c-26 0-44-17-44-38s17-36 37-37c8-23 29-37 55-37 29 0 52 18 58 43 24 0 42 15 42 35s-18 34-43 34z", fill: "#fff", ...INK }),
  s("path", { d: "M104 44c3-23 23-34 47-34s45 11 48 34z", fill: "#ffb703", ...INK }),
  s("path", { d: "M92 45h118", stroke: "#14213d", "stroke-width": 8, "stroke-linecap": "round" }),
  s("circle", { cx: 132, cy: 80, r: 5, fill: "#14213d" }), s("circle", { cx: 172, cy: 80, r: 5, fill: "#14213d" }),
  s("path", { d: "M142 94c6 7 14 7 20 0", fill: "none", ...INK, "stroke-linecap": "round" })];

/** The side of the page. Until there is a plan, dotted blocks wait on the ground. After that the plan is drawn on the card. */
function drawBlocks() {
  const blocks = landing(S.pieces); // A delete puts nothing new in the cloud.
  const label = (x, y, text, fill = "#14213d") => s("text", { x, y, "text-anchor": "middle", "font-family": "Figtree, sans-serif", "font-weight": 700, "font-size": 19, fill }, text);
  if (S.step >= CHECK) {
    const up = blocks.filter(({ at }) => ["ready", "built", "kept"].includes(S.states[at]?.state)).length;
    const there = standing().filter((p) => p.left !== "unsure").length;
    const note = S.step === CLOUD ? (there ? `${pieceCount(there)} in place.` : standing().length ? "Not sure what is in place." : "The site is clear.")
      : !blocks.length ? "This plan only removes things."
        : S.step === BUILD ? `${up} of ${blocks.length} in place` : "Dotted pieces are only a plan.";
    return document.getElementById("blocks").replaceChildren(s("svg", { viewBox: "16 0 280 142", role: "img", "aria-label": "A cloud in a hard hat" }, mascot()), h("p", null, note));
  }
  const shown = (S.pieces.length ? blocks.map((b) => b.piece.short) : EXAMPLE_BLOCKS).slice(0, 9);
  const { spots, lift } = blockSpots(shown.length);
  const art = s("svg", { viewBox: `0 ${-lift} 320 ${380 + lift}`, role: "img", "aria-label": "A cloud in a hard hat above your building site." },
    s("g", { transform: `translate(0 ${-lift})` }, mascot()),
    shown.map((text, i) => s("g", null,
      s("rect", { x: spots[i].x, y: spots[i].y, width: 124, height: 52, rx: 8, fill: "#fff", "stroke-dasharray": "7 6", ...INK }),
      label(spots[i].x + 62, spots[i].y + 33, text.length > 11 ? `${text.slice(0, 10)}…` : text))),
    s("rect", { x: 8, y: 292, width: 304, height: 58, rx: 8, fill: "#1d56db", ...INK }),
    label(160, 328, "your Google Cloud", "#fff"));
  document.getElementById("blocks").replaceChildren(art, h("p", null, S.pieces.length ? (blocks.length ? "Dotted blocks are only a plan." : "This plan only removes things.") : "Your blocks will land here."));
}

// ---- 1. Connect ----

function moneyNote() {
  return h("div", { class: "note", role: "note", "aria-label": "Money reminder" }, warnIcon(), h("div", null,
    h("h2", null, MONEY_NOTE.title),
    h("ul", null, moneyLines(live("cleanup")).map(([strong, text]) => h("li", null, strong && h("strong", null, strong), text)))));
}

function creditBox() {
  const now = WALLETS[wallet];
  return h("div", { class: "box credit" },
    h("h2", null, WALLET_TITLE),
    h("p", null, WALLET_QUESTION),
    h("div", { class: "toggles", role: "group", "aria-label": WALLET_QUESTION }, WALLETS.map((w, i) => h("button", {
      type: "button", id: `wallet-${i}`, "aria-pressed": String(i === wallet),
      onclick: (e) => { wallet = i; e.target.closest(".credit").replaceWith(creditBox()); document.getElementById(`wallet-${i}`)?.focus(); },
    }, w.name))),
    h("p", { "aria-live": "polite" }, now.text, " ", out(now.url, now.link)),
    h("p", null, out(BUDGET.url, BUDGET.link), BUDGET.text));
}

// The two boxes survive a redraw, so using one never wipes what was pasted in the other.
const boxes = {};
/** Erases keys that were typed but not submitted. True when there was one. */
function emptyBoxes() {
  const typed = Object.values(boxes).filter((box) => box.value);
  typed.forEach((box) => { box.value = ""; });
  return typed.length > 0;
}

function secretField(id, label, placeholder, action, use) {
  const input = boxes[id] ||= h("input", { id, type: "password", autocomplete: "off", spellcheck: "false", placeholder });
  const submit = () => {
    const value = input.value;
    input.value = "";
    use(value);
  };
  input.onkeydown = (e) => { if (e.key === "Enter") submit(); };
  return [h("label", { class: "name", for: id }, label), h("div", { class: "field" }, input, button("main", action, submit, S.busy))];
}

function drawConnect() {
  if (config && !needs("needs_key") && !needs("needs_gcp")) checkLogin();
  const wantsKey = needs("needs_key"), wantsGcp = needs("needs_gcp");
  const askKey = wantsKey && live("keys"), askGcp = wantsGcp && live("google");
  const soon = [wantsKey && !askKey && "your Gemini key", wantsGcp && !askGcp && "your Google Cloud"].filter(Boolean);
  const mine = config && !wantsKey && !wantsGcp; // On your own computer.
  const title = !config ? "Getting ready" : mine && !login ? "Checking this computer" : mine && !login.ready ? "One thing is missing" : soon.length ? "Connecting is coming soon" : askKey && askGcp ? "Connect your two accounts" : askKey || askGcp ? "Connect your account" : "You're ready to go";
  return [
    h("h1", null, title),
    config && (askKey || askGcp)
      ? h("p", null, "Your keys stay in this tab and disappear when you close it.")
      : mine && login?.ready && h("p", null, "Using the Google Cloud login on this computer", projectName() && [", in project ", h("strong", null, projectName())], "."),
    mine && login && !login.ready && loginBox(),
    soon.length > 0 && h("p", { class: "box info" }, h("strong", null, "Coming soon: "), `connecting ${soon.join(" and ")}. Until then, try a sample.`),
    moneyNote(),
    noticeBox(), errorBox(),
    !config && S.error && h("div", { class: "row" }, button("main", "Try again", retryConfig)),
    askKey && [h("h2", { class: "gap" }, "Gemini key"), checking === "key" ? checkingLine() : keys.hasGemini() ? added("Key added", "Remove", () => { keys.dropGemini(); S.far = CONNECT; draw(); }) : [
      h("p", null, "Gemini is the AI that reads your request. Its use is billed to your key. ", out("https://aistudio.google.com/apikey", "Get a key")),
      secretField("gemini-key", "Your Gemini key", "Paste your key", "Use this key", useKey),
      errorBox("key"),
    ]],
    askGcp && [h("h2", { class: "gap" }, "Google Cloud"), checking === "gcp" ? checkingLine() : keys.hasGcp() ? [
      added("Connected", "Disconnect", () => { keys.dropGcp(); projects = null; S.far = CONNECT; draw(); }), projectPicker(),
    ] : [
      h("ol", { class: "howto" },
        h("li", null, out("https://shell.cloud.google.com", "Open Cloud Shell"), " and sign in. It's a small command window from Google."),
        h("li", null, "Paste this and press Enter: ", h("code", null, "gcloud auth print-access-token")),
        h("li", null, "Copy the long code it shows, and paste it here.")),
      secretField("gcp-code", "Your temporary code", "Paste the code", "Connect", useCode),
      errorBox("gcp"),
      h("p", { class: "small soft", style: "margin-top: 12px" }, "The code lets this site act in your Google Cloud for up to about an hour. We ask before every build or delete."),
      h("p", { class: "small", style: "margin-top: 8px" }, out("https://console.cloud.google.com/freetrial", "New to Google Cloud? Set up an account first")),
    ]],
    creditBox(),
    h("div", { class: "row" },
      h("button", { type: "button", id: "next", class: "btn main", disabled: !connected() || S.busy, onclick: () => { sample && leaveSample(); goTo(next()); } }, NEXT[next()]),
      button("warm", "Try a sample instead", startSample, S.busy)),
  ];
}
const NEXT = { [CHECK]: "Next: go on with your plan", [CLOUD]: "Next: back to your pieces", [DESCRIBE]: "Next: describe it" };
const next = () => (planWaits() ? CHECK : !sample && S.back && running.count() ? CLOUD : DESCRIBE);

const checkingLine = () => h("p", { class: "added", role: "status", id: "checking" }, "Checking it with Google…");

/** What this computer still needs, and the one command that helps. */
function loginBox() {
  return h("div", { class: "box bad", id: "login" },
    h("p", null, h("strong", null, login.message)),
    login.command && h("p", { style: "margin-top: 8px" }, "Run this in a terminal, in the project's folder: ", h("code", null, login.command)),
    h("p", { style: "margin-top: 8px" }, out(GUIDE, "How to set it up"), ". You can look around with the sample until then."),
    h("div", { class: "row" }, button("main", "Check again", () => { login = null; draw(); })));
}
let looking = false;
async function checkLogin() {
  if (login || looking) return;
  looking = true;
  const answer = await api.login().catch(() => null);
  login = answer || { ready: false, message: "We couldn't check the login on this computer.", command: "" };
  looking = false;
  if (S.step === CONNECT && !S.busy) draw();
}
/** A build broke off because the code ran out, and its plan waits for a new yes. */
const planWaits = () => !sample && S.codeOver && Boolean(S.plan?.agree_text);
const added = (text, action, onclick) => h("p", { class: "added", role: "status" }, h("strong", null, text), button("link", action, onclick));

function projectPicker() {
  // Typing must not redraw the box, so only the Next button is updated.
  const pick = (value) => {
    keys.setProject(value);
    document.getElementById("next").disabled = !connected();
  };
  if (projects?.length) {
    return [h("label", { class: "name", for: "project" }, "Build in this project"),
      h("select", { id: "project", onchange: (e) => pick(e.target.value) }, projects.map((p) => h("option", { value: p.id, selected: p.id === keys.project() }, p.name && p.name !== p.id ? `${p.name} (${p.id})` : p.id)))];
  }
  return [h("label", { class: "name", for: "project" }, "Your project ID"),
    h("input", { id: "project", type: "text", autocomplete: "off", spellcheck: "false", placeholder: "my-first-project", value: keys.project(), oninput: (e) => pick(e.target.value) })];
}

const BOX = { key: "gemini-key", gcp: "gcp-code" };
/** Nobody looked at it, so nothing is wrong with it. */
const NOT_LOOKED = ["busy", "too_many", "full", "offline", "unknown"];

async function check(at, ok, wrong, ask, drop, value) {
  S.error = null;
  S.notice = "";
  if (!ok) {
    S.error = { at, text: wrong };
    return draw();
  }
  const keep = () => {
    drop();
    boxes[BOX[at]].value = value.trim(); // So nobody has to copy it again.
    S.error.text += " What you pasted is still in the box.";
  };
  S.busy = true;
  checking = at;
  draw();
  const slow = setTimeout(() => document.getElementById("checking")?.append(" Others are connecting too, so this can take a moment."), 4000);
  let answer = null;
  try {
    answer = await ask();
    if (answer && answer.ok === false) {
      const url = safeConsoleUrl(answer.url);
      S.error = { at, text: keys.scrub(answer.message) || wrong, ...(url && { url, link: answer.link }) };
      if (answer.not_checked) keep();
      else drop();
    }
  } catch (error) {
    S.error = { at, ...friendlyError(error.code, error.message) };
    if (NOT_LOOKED.includes(error.code)) keep();
    else drop();
  }
  clearTimeout(slow);
  checking = "";
  S.busy = false;
  draw();
  return answer;
}
const useKey = (value) => check("key", keys.setGemini(value), "That doesn't look like a Gemini key. Copy it again and paste it.", api.checkKey, keys.dropGemini, value);
async function useCode(value) {
  const answer = await check("gcp", keys.setGcp(value), "That doesn't look like the code. Copy all of it and paste it again.", api.checkGcp, keys.dropGcp, value);
  projects = Array.isArray(answer?.projects) ? answer.projects : null;
  if (projects?.length && keys.hasGcp()) {
    // The same project as before, when a new code replaces one that ran out.
    keys.setProject((projects.find((p) => p.id === S.snap?.project) || projects.find((p) => p.id === answer.project) || projects[0]).id);
    S.notice = keys.scrub(answer.message);
  }
  draw();
}

// ---- 2. Describe ----

function drawDescribe() {
  const talked = S.chat.length > 0;
  const box = h("textarea", { id: "ask", rows: talked ? 3 : 5, value: S.draft, readonly: Boolean(sample), disabled: S.busy, oninput: (e) => { S.draft = e.target.value; } });
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send(); });
  return [
    h("h1", null, "What are you making?"),
    talked && h("div", { class: "chat", role: "log" }, S.chat.map((m) => (m.me
      ? h("div", { class: "say me" }, m.text)
      : h("div", { class: "from" }, blob("planner", 56), h("div", { class: "say them" }, replyParts(m.text)))))),
    noticeBox(), errorBox(),
    h("label", { for: "ask", style: "display: block; margin-top: 12px" }, sample ? "The sample can't read new requests, so pick one of these."
      : talked ? "Answer, or say what to change." : "Say it like you'd tell a friend. Leave out passwords and private details."),
    box,
    (sample || !talked) && [
      h("p", { style: "margin-top: 20px; font-weight: 600" }, sample ? "Pick one" : "Or start from one of these"),
      h("div", { class: "ideas" }, IDEAS.map((idea) => h("button", {
        type: "button", disabled: S.busy, onclick: () => { S.draft = idea.text; if (sample) sample.idea = idea; draw(); document.getElementById("ask").focus(); },
      }, idea.name))),
    ],
    S.busy ? liveLine() : h("div", { class: "row", style: talked ? null : "margin-top: 0" },
      button("main", talked && !sample ? "Send" : "Make a plan", send),
      talked && S.pieces.length > 0 && button("", "See the plan", () => goTo(CHECK)),
      talked && !sample && button("link", "Start over", () => askStartOver())),
    S.asking === "over" && overBox(),
    h("p", { class: "small soft", style: "margin-top: 10px" }, "This only makes a plan. It won't build anything."),
  ];
}

function send() {
  if (S.busy) return;
  if (sample) return samplePlan();
  const text = S.draft.trim();
  if (!text) return document.getElementById("ask").focus();
  const limit = config?.limits?.message || 8000;
  if (text.length > limit) {
    S.notice = `That message is too long. Keep it under ${limit.toLocaleString("en-US")} characters.`;
    return draw();
  }
  if (keys.isIn(text)) {
    S.notice = KEY_WARNING;
    return draw();
  }
  // A yes builds the plan that is waiting. Only the button on the plan may send one.
  if (S.plan?.agree_text && isYes(text, S.pieces)) {
    S.notice = "To build it, use the yes button on the plan. To change it, say what to change.";
    return draw();
  }
  S.chat.push({ me: true, text });
  S.draft = "";
  turn(text, null);
}

// ---- 3. Check ----

function drawCheck() {
  const paid = S.pieces.some((p) => p.cost === "paid");
  const line = sample ? SAMPLE_COST : S.plan?.cost_line || "";
  const problem = sample ? null : planProblem(S.plan);
  const canAgree = sample || Boolean(S.plan?.agree_text);
  const n = S.pieces.length;
  const ready = () => mayBuild(S.pieces, S.ticked, S.given) && (Boolean(sample) || passwords.filled(S.pieces));
  const missing = h("p", { class: "small soft", role: "status", style: "margin-top: 12px" });
  const update = () => {
    yes.disabled = !ready();
    missing.textContent = !canAgree || ready() ? "" : mayBuild(S.pieces, S.ticked, S.given) ? "Fill in the password box to go on." : "Tick the box above to go on.";
  };
  const yes = button("main", S.pieces.some((p) => ownApproval(p) || p.grant) ? "Yes, go ahead" : n === 1 ? "Yes, build it" : `Yes, build these ${n}`, build, !ready());
  update();
  return [
    h("h1", null, problem ? "This plan can't be built yet" : "Here's the plan"),
    h("p", null, pieceCount(n), projectName() && !sample && [", in ", h("strong", null, projectName())], "."),
    noticeBox(), errorBox(),
    problem && h("p", { class: "box bad", role: "alert" }, h("strong", null, spans(parseSpans(problem.reason))), " ", spans(parseSpans(problem.next || "")), problem.url && out(problem.url, problem.link)),
    planGraph(),
    h("ul", { class: "plain pieces" }, S.pieces.map((p, i) => h("li", { class: "piece" },
      h("span", { "aria-hidden": "true", style: `background: ${colorsOf(S.pieces)[i]}` }),
      h("div", null, h("strong", null, p.label), h("div", { class: p.destructive ? "paid" : null }, plainText(p.why)),
        h("div", { class: "small soft" }, [p.service, p.name].filter(Boolean).join(" · "), costText(p) && [" · ", h("span", { class: p.cost === "paid" ? "paid" : "" }, costText(p))]),
        p.facts?.length > 0 && h("ul", { class: "small" }, p.facts.map((fact) => h("li", null, spans(parseSpans(fact)))))))),
    ),
    !sample && (S.plan?.notes || []).map((text) => h("p", { class: "box info" }, spans(parseSpans(text)))),
    canAgree && !sample && (S.plan?.warnings || []).map((text) => h("p", { class: "box bad", role: "alert" }, spans(parseSpans(text)))),
    line && (paid ? redLine("", spans(parseSpans(line))) : h("p", { class: "box" }, spans(parseSpans(line)), " ", out(FREE_PAGE, "See Google's free limits"))),
    canAgree && !sample && wanted(S.pieces).map((want) => passwordBox(want, update)),
    !canAgree && !problem && h("p", { class: "box info" }, "This plan isn't waiting for a yes any more. Ask for it again if you still want it."),
    canAgree && S.pieces.filter((p) => p.grant).map((p) => h("label", { class: "tick" },
      h("input", { type: "checkbox", checked: S.given.has(p.id), onchange: (e) => { S.given[e.target.checked ? "add" : "delete"](p.id); update(); } }), plainText(p.grant.text))),
    canAgree && needsTick(S.pieces) && h("label", { class: "tick" },
      h("input", { type: "checkbox", checked: S.ticked, onchange: (e) => { S.ticked = e.target.checked; update(); } }), plainText(tickText(S.pieces))),
    !sample && cardLine(wallet) && h("p", { class: "cardline" }, cardLine(wallet)),
    S.busy ? liveLine() : h("div", { class: "row" }, canAgree && yes, problem && button("main", "Check again", checkPlan), button(canAgree || problem ? "" : "main", "Change something", () => goTo(DESCRIBE))),
    missing,
    problem && !S.busy && h("p", { class: "small soft", style: "margin-top: 12px" }, "Fixed it? Check again looks at this same plan once more. Change something lets you ask for a different plan."),
  ];
}

/** The same plan, and the project check once more. */
async function checkPlan() {
  if (S.busy) return;
  S.error = null;
  S.notice = "";
  work("guard", "Checking this plan again");
  draw();
  try {
    const snap = await api.checkPlan();
    takeSnapshot(snap);
    showPlan(snap);
    S.notice = snap.blocked ? "We checked again, and it's still the same. A change in Google Cloud can take a few minutes." : "Fixed. This plan can be built now.";
  } catch (error) {
    fail(error);
  }
  rest();
  draw(true);
}

/** One box for one password. `changed` runs after every change. */
function passwordBox([step, field, label, shortest], changed) {
  const name = S.pieces.find((p) => p.id === step)?.name;
  const id = `secret-${step}-${field}`;
  const made = h("p", { class: "small", role: "status" });
  const wrong = h("p", { class: "small", role: "status" }, passwordProblem(passwords.get(step, field), shortest));
  const input = h("input", {
    id, type: "password", autocomplete: "off", autocapitalize: "off", spellcheck: "false", value: passwords.get(step, field),
    oninput: () => { made.replaceChildren(); passwords.set(step, field, input.value); wrong.textContent = passwordProblem(input.value, shortest); changed(); },
  });
  const look = button("", "Show", () => reveal(input.type === "password"));
  const reveal = (on) => {
    input.type = on ? "text" : "password";
    look.textContent = on ? "Hide" : "Show";
  };
  const make = () => {
    const value = strongPassword();
    input.value = value;
    passwords.set(step, field, value);
    wrong.textContent = "";
    reveal(true);
    const copy = button("link", "Copy", async () => {
      copy.textContent = await navigator.clipboard.writeText(input.value).then(() => "Copied", () => "Select it and copy it");
    });
    made.replaceChildren("Save it now. We don't keep it. ", copy);
    changed();
  };
  return h("div", { class: "box info secret" },
    h("label", { class: "name", for: id }, label, name && h("span", { class: "small soft" }, ` for ${name}`)),
    h("div", { class: "field" }, input, look), wrong,
    button("link", "Make a strong one for me", make), made);
}
/** Empties the password boxes, on the page too. True when one had something in it. */
function emptyPasswords() {
  document.querySelectorAll(".secret input").forEach((box) => { box.value = ""; });
  return passwords.clear();
}

function build() {
  if (S.busy || !(sample || passwords.filled(S.pieces)) || !mayBuild(S.pieces, S.ticked, S.given) || !(sample || S.plan?.agree_text)) return;
  S.stopped = null;
  S.states = S.pieces.map(() => ({ state: "waiting" }));
  landed = new Set();
  S.step = BUILD;
  if (sample) return sampleBuild();
  const secrets = passwords.values(S.pieces);
  emptyPasswords();
  running.expect(hoped(S.pieces)); // Before the yes is sent, so that a reload can't lose them.
  turn(S.plan.agree_text, S.plan, secrets);
}

// ---- 4. Build ----

const STATE_WORDS = {
  waiting: "Waiting", building: "Building…", ready: "Ready", built: "Was built. Check Google Cloud", practice: "Practice run, not built", approval: "Needs your yes",
  kept: "Already there. Your new password was not saved", removed: "Removed", gone: "Was already gone", asked: "Asked for, not finished yet", ...LEFT,
  failed: "Didn't work", blocked: "Skipped. One it needs didn't work", skipped: "Not started", unfinished: "Not finished", unknown: "Not sure. Check Google Cloud",
};

/** "After Files and An alert", for screen readers. */
function afterWords(piece) {
  const first = S.pieces.filter((p) => piece.needs?.includes(p.id)).map((p) => p.label);
  return first.length ? ` After ${first.join(" and ")}. ` : " Can be built first. ";
}
/** The plan as a drawing, and the same order as a list for screen readers. `states` has one word for each piece. */
function planGraph(states = null, line = true) {
  if (!S.pieces.length) return null;
  const up = (i) => ["ready", "built", "kept"].includes(states?.[i]);
  const fresh = (i) => S.step === BUILD && up(i) && !landed.has(i);
  const drawing = graph(S.pieces, states, fresh);
  S.pieces.forEach((_, i) => { if (up(i)) landed.add(i); });
  return [
    drawing,
    line && S.pieces.some((p) => p.needs?.length) && h("p", { class: "small soft dag-line" }, S.pieces.every((p) => p.removes) ? "Arrows show what goes first." : "Arrows show what gets built first."),
    h("ol", { class: `sr${S.step === BUILD ? " lines" : ""}`, "aria-label": "The order" }, S.pieces.map((piece, at) => h("li", { class: states?.[at] },
      h("strong", null, piece.label), piece.name && ` ${piece.name}.`, afterWords(piece), states && h("span", null, STATE_WORDS[states[at]]), S.states[at]?.message && states && ` ${plainText(S.states[at].message)}`))),
  ];
}

function drawBuild() {
  return [
    h("h1", null, buildTitle(S)),
    S.busy && !sample && h("p", null, config?.public ? "Keep this tab open. If you close it, we stop after the piece we're on." : "Keep this tab open. If you close it, some pieces may still get built."),
    (S.lost || S.unsure) && h("p", null, "Some pieces may still be getting built. Check again, or look in ", out("https://console.cloud.google.com/", "Google Cloud"), "."),
    errorBox(),
    S.stopped && h("div", { class: "box bad" }, replyParts(S.stopped)),
    planGraph(S.pieces.map((_, i) => S.states[i]?.state || "waiting")),
    liveLine(),
    !S.busy && h("div", { class: "row" },
      S.lost || S.unsure ? button("main", "Check again", recheck) : button("main", "Back to the plan", () => goTo(CHECK)),
      button("", "Change something", () => goTo(DESCRIBE))),
  ];
}

// ---- 5. Your cloud ----

function drawCloud() {
  const list = standing();
  const tried = S.pieces.map((p, i) => ({ ...p, ...S.states[i] })).filter((p) => ["failed", "blocked", "unknown", "approval", "skipped", "partly", "unsure"].includes(p.state));
  // These are on the list above, with why it stopped.
  const rows = tried.filter((p) => !LEFT[p.state] || !list.some((x) => x.action === p.action && x.name && p.name && sameName(x.name, p.name)));
  const there = list.filter((p) => p.left !== "unsure").length;
  const did = S.pieces.map((p, i) => ({ ...p, ...S.states[i] }));
  const removed = did.filter((p) => p.state === "removed" || p.state === "gone");
  const kept = did.filter((p) => p.state === "kept");
  // The pieces on the list above show their own note.
  const also = did.filter((p) => removed.includes(p) || (["asked", "ready", "kept"].includes(p.state) && !list.some((x) => x.action === p.action && x.name && p.name && sameName(x.name, p.name))));
  const practice = S.states.some((x) => x.state === "practice");
  const now = cloudStates(S.pieces, S.states, list);
  const picture = now.some(Boolean) && planGraph(now, false);
  if (S.cleared && !list.length) {
    return [h("h1", null, "All cleared away"),
      h("p", null, sample ? "In a real build, we'd check that every piece is gone." : S.cleared === 1 ? "We checked, and it's gone." : `We checked, and all ${S.cleared} pieces are gone.`),
      picture,
      h("div", { class: "row" }, button("main", sample ? "Build something real" : "Build something new", () => { if (sample) leaveSample(); goTo(connected() ? DESCRIBE : CONNECT); }))];
  }
  const removable = list.filter((p) => p.can_remove !== false);
  const unsure = tried.some((p) => p.state === "unknown");
  const canRemove = Boolean(sample) || live("cleanup");
  const away = !sample && !connected(); // Without a code nothing can be removed.
  const waiting = !sample && S.busy && running.cutOff();
  const doubts = tried.length ? tried : list.filter((p) => p.left === "unsure").map(() => ({ state: "unsure" }));
  const note = doneNote(canRemove, canRemove && !sample && list.length > 0 && !removable.length);
  const command = !sample && !config?.public ? S.snap?.cleanup?.command : "";
  const earlier = command ? earlierText(S.snap) : "";
  const text = sample ? "This is a sample, so nothing real was built."
    : practice ? "Practice mode is on, so nothing was built this time."
      : kept.length ? `It was already there, and it keeps its old password. ${list.length ? "Everything from this session is listed below." : "Nothing new was built."}`
      : !list.length ? (unsure ? "Look at the pieces below in Google Cloud." : "Nothing from this session is running.") : !there ? "Look at the pieces below in Google Cloud." : projectName() ? ["These are now in ", h("strong", null, projectName()), "."] : "These are now in your Google Cloud.";
  return [
    h("h1", null, waiting ? "Something was being built" : cloudTitle(there, doubts, practice, removed.length, kept.length)),
    h("p", null, waiting ? "The page was loaded again in the middle of a build. This list changes when we hear how it ended." : text),
    noticeBox(), errorBox(),
    picture,
    list.length > 0 && h("ul", { class: "plain lines" }, list.map((p) => h("li", null,
      h("div", null, h("strong", null, labelOf(p)), h("div", { class: "small soft" }, [p.name, LEFT[p.left] || "Still running"].filter(Boolean).join(" · ")), [p.tell, p.note].filter((text) => !waiting && text && text !== LEFT[p.left]).map((text) => h("div", { class: "small" }, plainText(text))), p.warning && h("div", { class: "small costs" }, plainText(p.warning)), detailsOf(p.details),
        !sample && !S.busy && p.can_say_gone && button("link", "I checked, it's gone", () => checkedGone(p))),
      !sample && toCloud(p.console_url)))),
    !sample && also.length > 0 && [h("h2", { class: "gap" }, "Also done"), h("ul", { class: "plain lines", id: "also", style: "margin-top: 8px" }, also.map((p) => h("li", null,
      h("div", null, h("strong", null, p.label), h("div", { class: "small soft" }, [p.name, STATE_WORDS[p.state]].filter(Boolean).join(" · ")), p.message && h("div", { class: "small" }, plainText(p.message))),
      !removed.includes(p) && toCloud(p.url))))],
    rows.length > 0 && [h("h2", { class: "gap" }, "Not finished"), h("ul", { class: "plain lines", style: "margin-top: 8px" }, rows.map((p) => h("li", { class: ["skipped", "blocked"].includes(p.state) ? "" : "failed" },
      h("div", null, h("strong", null, p.label), h("div", { class: "small" }, plainText(p.message) || STATE_WORDS[p.state]), partMayExist(p) && h("div", { class: "small" }, "Part of it may exist, so check Google Cloud."), detailsOf(p.details)),
      p.state !== "blocked" && toCloud(p.url))))],
    command && (earlier || (!canRemove && list.length > 0)) && h("div", { class: "box info" }, h("p", null, earlier || "To delete them all at once, run this in your terminal. It asks before it deletes."), h("p", { style: "margin-top: 10px" }, h("code", null, command))),
    S.busy ? liveLine() : S.asking === "remove" ? h("div", { class: "sure", role: "group", tabindex: "-1", "aria-label": "Confirm removal" },
      h("p", null, h("strong", null, removable.length === 1 ? "Remove this piece and everything in it?" : `Remove ${removable.length < list.length ? "these" : "all"} ${removable.length} pieces and everything in them?`), " You can't undo this."),
      h("div", { class: "row" }, button("red", "Yes, remove them", remove), button("white", "Keep them", () => { S.asking = ""; draw(); focusOn("#remove-all"); })))
      : [
        list.length > 0 && !sample && h("p", { class: "small soft", style: "margin-top: 14px" }, keptText(command)),
        list.length > 0 && redLine(note.strong, sample ? note.sample : note.text),
        list.length > 0 && away && canRemove && h("p", { class: "box info", id: "why-not" }, config?.public && !removable.length ? "Connect again to add more." : "Connect again to remove these."),
        h("div", { class: "row" },
          !sample && !connected() && button("main", "Connect again", () => { goTo(CONNECT); S.back = true; draw(); }),
          button(connected() || sample ? "main" : "", list.length ? "Add something else" : "Change something", () => goTo(connected() || sample ? DESCRIBE : CONNECT)),
          canRemove && !away && removable.length > 0 && h("button", { type: "button", id: "remove-all", class: "btn red", onclick: () => { S.asking = "remove"; S.agreed = S.snap?.standing_hash || ""; draw(); focusOn(".sure"); } }, "Remove everything"),
          !sample && button("link", "Start over", askStartOver)),
        S.asking === "over" && overBox(),
      ],
  ];
}

async function remove() {
  const before = standing();
  const ids = cleanupIds(before, S.snap);
  S.asking = "";
  S.error = null;
  S.notice = "";
  if (sample) {
    S.cleared = before.length;
    S.states = takenAway(S.pieces, S.states, before, []);
    sample.standing = [];
    return draw(true);
  }
  work("worker", "Removing your pieces");
  try {
    const answer = await api.cleanup(ids, S.agreed); // The list that was on screen when the question was asked.
    if (answer) {
      const left = afterCleanup(before, answer);
      running.set(left);
      S.states = takenAway(S.pieces, S.states, before, left);
      S.snap = { ...S.snap, standing: answer.standing, standing_hash: answer.standing_hash };
      S.cleared = before.length;
      S.notice = leftoverText(left);
      if (answer.code_problem) {
        codeOver();
        S.error = friendlyError(answer.code_problem);
      }
    } else {
      S.notice = "Nothing was removed. Use the links to delete each piece in Google Cloud.";
      running.set(before.map((p) => ({ ...p, can_remove: false })));
    }
  } catch (error) {
    fail(error);
    if (error.code === "offline") S.error = { text: "We lost touch with the server, so we can't tell what was removed. Check each piece in Google Cloud." };
    const now = await api.snapshot().catch(() => null);
    if (now) takeSnapshot(now);
  }
  rest();
  draw(true);
}

/** The user looked in Google Cloud and says this piece is not there. The server looks once more. */
async function checkedGone(piece) {
  const before = standing();
  S.asking = "";
  S.error = null;
  S.notice = "";
  work("worker", "Looking once more");
  draw();
  try {
    const answer = await api.checkedGone(piece.id, S.snap?.standing_hash || "");
    running.set(afterChecked(before, answer));
    S.snap = { ...S.snap, standing: answer.standing, standing_hash: answer.standing_hash };
    if (answer.results.some((r) => r.id === piece.id && r.status === "gone")) {
      S.notice = `${piece.name} is off the list.`;
      S.states = S.states.map((x, i) => (LEFT[x?.state] && S.pieces[i]?.action === piece.action && sameName(S.pieces[i].name || "", piece.name || "") ? { state: "gone" } : x));
    }
  } catch (error) {
    fail(error);
    const now = await api.snapshot().catch(() => null);
    if (now) takeSnapshot(now);
  }
  rest();
  draw(true);
}

// ---- starting over ----

function askStartOver() {
  if (!running.count()) return startOver();
  S.asking = "over";
  draw();
  focusOn(".sure");
}
const focusOn = (what) => document.querySelector(what)?.focus();
const overBox = () => h("div", { class: "sure", role: "group", tabindex: "-1", "aria-label": "Confirm starting over" },
  h("p", null, h("strong", null, `${pieceCount(running.count())} still running.`), " Starting over won't remove anything, and it can keep costing money."),
  h("div", { class: "row" }, button("white", live("cleanup") ? "Go back and remove them" : "Go back to them", () => { S.asking = ""; goTo(CLOUD); }), button("red", "Start over anyway", startOver)));

function newSession() {
  running.set(running.list().map((p) => ({ ...p, can_remove: false, note: "From an earlier session. Remove this one in Google Cloud." })));
  S = fresh();
  S.step = connected() ? DESCRIBE : CONNECT;
  S.far = running.count() ? CLOUD : S.step;
}
async function startOver() {
  try {
    const now = await api.reset();
    newSession();
    S.snap = now?.cleanup ? { cleanup: now.cleanup } : null; // The saved list outlives the session.
  } catch (error) {
    fail(error);
  }
  draw(true);
}

// ---- talking to the server ----

function work(who, text) {
  S.busy = true;
  S.live = { blob: who, text };
  lastNews = Date.now();
  clearInterval(timer);
  timer = setInterval(() => {
    keys.touch(); // waiting on a build is not being idle
    const line = document.querySelector("#live p");
    if (line && line.textContent !== liveText()) {
      line.textContent = liveText();
      say(liveText());
    }
  }, 1000);
}
function rest() {
  S.busy = false;
  S.live = null;
  clearInterval(timer);
}

function onEvent(event) {
  if (!event?.ts || event.ts <= since || !S.busy || sample) return;
  events.push(event);
  const line = progressLine(event, S.pieces);
  if (line) {
    say(line.text);
    S.live = line;
    lastNews = Date.now();
  }
  if (S.step === BUILD) {
    S.states = stepStates(S.pieces, events);
    const ready = readyPieces(S.pieces, S.states);
    if (ready.length) running.set(mergeStanding(running.list(), { standing: ready }));
    draw();
  } else if (line) {
    document.getElementById("live")?.replaceWith(liveLine());
  }
}
function listen() {
  if (source && source.readyState !== EventSource.CLOSED) return;
  source = new EventSource("/events");
  source.onmessage = (message) => {
    try {
      onEvent(JSON.parse(message.data));
    } catch { /* a broken event is skipped; the reply still arrives */ }
  };
}

function takeSnapshot(snap) {
  S.snap = snap;
  running.set(mergeStanding(running.list(), snap));
}

/** Puts this snapshot's plan on screen. The yes button approves this plan and no other. */
function showPlan(snap) {
  if (snap?.plan_id !== S.plan?.plan_id) {
    S.ticked = false;
    S.given = new Set();
    emptyPasswords();
  }
  const before = JSON.stringify(S.pieces.map((p) => [p.id, p.action, p.name]));
  S.plan = snap;
  S.pieces = planPieces(snap);
  // What an earlier build said is not about a new plan.
  if (snap?.plan_id || JSON.stringify(S.pieces.map((p) => [p.id, p.action, p.name])) !== before) S.states = [];
}

/** One message. `plan` is set for a yes: the plan on screen when the button was pressed. `secrets` are its passwords. */
async function turn(message, plan, secrets) {
  const building = Boolean(plan);
  if (!building) S.plan = null; // Asking for something takes back the plan that was waiting.
  const before = planKey(S.snap);
  since = Math.max(since, ...events.map((e) => e.ts), ...(S.snap?.progress || []).map((e) => e.ts || 0));
  events = [];
  S.error = null;
  S.notice = "";
  S.lost = false;
  S.unsure = false;
  running.building(building);
  work(building ? "guard" : "planner", building ? "Checking the plan once more" : "Reading what you asked for");
  draw(true);
  if (!building) document.getElementById("live")?.scrollIntoView({ block: "nearest" });
  await opening; // Two requests without a cookie would open two chats.
  listen();
  let snap = null;
  try {
    snap = await api.chat(message, plan, secrets);
    takeSnapshot(snap);
    if (!building) asServerSaw(snap);
  } catch (error) {
    fail(error);
    if (!building) {
      // Give the words back so they can be sent again.
      S.chat.pop();
      S.draft = message;
      const now = await api.snapshot().catch(() => null);
      if (now) {
        takeSnapshot(now);
        showPlan(now);
      }
    } else if (error.code === "offline" || error.code === "unknown") {
      S.lost = true;
      S.states = S.pieces.map((_, i) => (["ready", "failed", "blocked"].includes(S.states[i]?.state) ? S.states[i] : { state: "unknown" }));
    } else {
      S.stopped = "";
      const now = await api.snapshot().catch(() => null);
      if (now) {
        takeSnapshot(now);
        if (now.plan_id) showPlan(now); // The same plan waits again, under a new id.
      }
    }
  }
  running.building(S.lost);
  if (!S.lost) running.expect([]);
  rest();
  if (snap) land(snap, before, building);
  draw(S.step !== DESCRIBE);
  if (S.step === DESCRIBE) {
    document.getElementById("ask")?.focus();
    say(plainText(S.error?.text || S.chat[S.chat.length - 1]?.text));
  }
}

/** The code is over. The page forgets it and asks for a new one. */
function codeOver() {
  keys.dropGcp();
  projects = null;
  S.codeOver = true;
}

/** Our bubble shows what the server kept: *** where it threw a password away. */
function asServerSaw(snap) {
  const mine = S.chat[S.chat.length - 1];
  const kept = (snap.messages || []).filter((m) => m.role === "user").pop();
  if (mine?.me && kept) mine.text = String(kept.text);
}

function land(snap, before, building) {
  const mine = (snap.progress || []).filter((e) => e.ts > since);
  if (mine.length) events = mine;
  const reply = keys.scrub(snap.reply);
  S.codeOver = false;
  if (snap.code_problem) {
    codeOver();
    S.error = { text: "Your Google Cloud code ran out, so we stopped. What was built is listed here. Connect again with a new code to go on." };
  }
  if (snap.plan_changed) {
    showPlan(snap);
    S.states = [];
    S.notice = reply;
    S.step = S.pieces.length ? CHECK : DESCRIBE;
    return;
  }
  const outcome = turnOutcome(snap, events, before);
  if (!building || outcome === "built" || planPieces(snap).length) showPlan(snap);
  else S.plan = snap; // The yes is used up, but the page still says which pieces it was for.
  if (outcome === "built" || building) {
    const ran = events.some((e) => e.kind === "step_end");
    S.states = stepStates(S.pieces, events, ran ? snap.results : []);
    S.stopped = !ran ? reply : null;
    // It broke off before any piece was reported, so nobody knows if one was made.
    S.unsure = !ran && Boolean(snap.failed || events.some((e) => e.kind === "step_start"));
    if (S.unsure) S.states = S.pieces.map(() => ({ state: "unknown", message: "" }));
    if (isBillingBlock(snap, reply)) {
      S.stopped = "";
      S.error = NO_BILLING;
    }
    S.cleared = 0;
    S.step = ran ? CLOUD : BUILD;
    S.far = Math.max(S.far, running.count() || ran ? CLOUD : CHECK);
    if (S.step === CLOUD) {
      S.ticked = false;
      S.given = new Set();
    }
    return;
  }
  if (outcome === "plan") {
    S.chat.push({ text: "The plan is ready. You can still ask me to change it." });
    S.notice = snap.chat_note || "";
    S.step = CHECK;
    S.far = Math.max(S.far, CHECK);
  } else {
    S.chat.push({ text: pointToButton(reply, snap.agree_text) || "I didn't get an answer. Try saying it another way." });
  }
}

/** Why this plan can't be built, and what to do. Null when nothing is wrong. */
function planProblem(snap) {
  if (!snap?.blocked) return null;
  const { next = "", reason } = snap.blocked;
  return isBillingBlock(snap, snap.blocked.reason) ? { ...NO_BILLING, reason: NO_BILLING.text } : { ...snap.blocked, reason, next: next.replace(/(?:Then )?send your request again\.$/i, "Then check again.") };
}

async function recheck() {
  work("worker", "Checking what got built");
  draw();
  try {
    const snap = await api.snapshot();
    if (snap) {
      takeSnapshot(snap);
      const mine = (snap.progress || []).filter((e) => e.ts > since);
      S.states = keepBuilt(S.states, stepStates(S.pieces, mine, mine.some((e) => e.kind === "step_end") ? snap.results : undefined));
      if (running.count()) S.far = CLOUD;
      S.error = null;
      if (mine.some((e) => e.kind === "step_end")) {
        S.lost = false;
        S.unsure = false;
        running.building(false);
        if (!snap.busy) running.expect([]);
        S.step = CLOUD;
        S.far = CLOUD;
      }
    }
  } catch (error) {
    fail(error);
  }
  rest();
  draw(true);
}

function fail(error) {
  S.error = friendlyError(error.code, error.message);
  if (error.code === "bad_key") keys.dropGemini();
  if (error.code === "bad_token" || error.code === "expired_token") {
    codeOver();
  }
  if (["no_key", "bad_key", "no_token", "bad_token", "expired_token", "no_project"].includes(error.code) && config && !connected()) S.step = CONNECT;
  if (error.code === "session_gone") {
    const { error: shown } = S;
    newSession();
    S.error = shown;
  }
}

// ---- the sample ----

let parked = null;
function startSample() {
  if (S.busy) return;
  if (!sample) parked = S;
  sample = { idea: IDEAS[0], standing: [] };
  S = fresh();
  goTo(DESCRIBE);
}
function leaveSample() {
  clearTimeout(timer);
  sample = null;
  S = parked || fresh();
  parked = null;
  if (config) openChat().then(() => { if (!sample && S.step !== CONNECT) drawAround(); });
}
function samplePlan() {
  S.pieces = sample.idea.pieces;
  goTo(CHECK);
}
function sampleBuild() {
  let done = 0;
  const show = () => {
    S.states = S.pieces.map((_, i) => ({ state: i < done ? "ready" : i === done ? "building" : "waiting" }));
    work("worker", done < S.pieces.length ? `Building: ${S.pieces[done].label}` : "All done");
    draw(done === 0);
    clearInterval(timer);
    timer = setTimeout(() => {
      if (done < S.pieces.length) {
        done += 1;
        return show();
      }
      rest();
      sample.standing = S.pieces;
      S.cleared = 0;
      goTo(CLOUD);
    }, 850);
  };
  show();
}

// ---- moving around ----

function goTo(step) {
  if (step === CONNECT && sample) leaveSample();
  if (step !== CONNECT) emptyBoxes();
  emptyPasswords();
  S.step = step;
  S.far = Math.max(S.far, step);
  S.asking = "";
  S.error = null;
  S.notice = "";
  if (step !== CONNECT) S.back = false;
  if (step === DESCRIBE && !sample && S.chat.length === 0 && !S.draft) S.draft = IDEAS[0].text;
  draw(true);
}

// Keys go on tab close, page unload and after 30 idle minutes, whichever page is open.
addEventListener("pagehide", () => {
  if (config?.public || keys.hasGemini() || keys.hasGcp()) api.end();
  keys.clear();
  emptyBoxes();
  emptyPasswords();
});
addEventListener("pageshow", (event) => { if (event.persisted) draw(); });
for (const kind of ["pointerdown", "keydown"]) addEventListener(kind, () => { idleCheck(); keys.touch(); }, { capture: true, passive: true });
function idleCheck() {
  const typed = keys.isIdle() && emptyBoxes();
  const emptied = keys.isIdle() && emptyPasswords();
  if (!keys.expireIfIdle() && !typed) {
    if (emptied) {
      S.notice = "The password box was emptied after 30 minutes. Type it again.";
      draw();
    }
    return;
  }
  projects = null;
  S.far = CONNECT;
  if (!sample) S.step = CONNECT;
  S.notice = "Your keys were erased after 30 minutes without use. Paste them again to carry on.";
  draw();
}
setInterval(idleCheck, 30000);
document.addEventListener("visibilitychange", idleCheck);

async function retryConfig() {
  S.error = null;
  draw();
  await load();
  draw(true);
}

async function load() {
  if (config) return;
  try {
    config = (await api.config()) || {};
  } catch (error) {
    S.error = friendlyError(error.code, error.message);
    return;
  }
  if (!sample) await openChat(); // The sample sends nothing.
}

/** The server's chat for this browser: a new one, or the one it already has. */
function openChat() {
  opening ||= api.start().catch(() => null).then((snap) => {
    if (snap) firstAnswer(snap);
    else opening = null;
  });
  return opening;
}

/** It can be late. It fills the visitor's own chat, never the sample, and only while that chat is unused. */
function firstAnswer(snap) {
  const shown = S;
  if (sample) S = parked;
  if (!S.snap && !S.busy && !S.chat.length) {
    if (snap.busy && !sample) follow(snap);
    else adopt(snap);
  }
  S = shown;
}

/** Reloaded in the middle of a turn: there is no plan to show until the server is done. */
async function follow(first) {
  since = Math.max(0, ...(first.progress || []).map((e) => e.ts || 0));
  if (running.cutOff()) S.step = S.far = CLOUD;
  else if (connected()) S.step = DESCRIBE;
  const mine = S;
  work(running.cutOff() ? "worker" : "planner", running.cutOff() ? "Waiting to hear how the build ended" : "Still working on your last request");
  draw();
  listen();
  let snap = first;
  while (snap?.busy && S === mine) {
    await new Promise((done) => setTimeout(done, 1000));
    snap = await api.snapshot().catch(() => null);
  }
  if (S !== mine) return;
  rest();
  if (snap) adopt(snap);
  else S.error = friendlyError("offline");
  draw();
}

/** Fills a freshly opened page with what the server knows. */
function adopt(snap) {
  takeSnapshot(snap);
  running.settle(snap.empty ? null : snap.standing || []);
  showPlan(snap);
  S.states = endedStates(S.pieces, snap);
  if (running.count() || S.states.length) S.far = CLOUD;
  if (!snap.empty && S.pieces.length) S.far = Math.max(S.far, CHECK);
  S.chat = (snap.messages || []).filter((m) => !(m.role === "user" && isYes(m.text, S.pieces)))
    .map((m) => ({ me: m.role === "user", text: m.role === "user" ? String(m.text) : inShort(m.text) }));
  if (S.chat.length && S.draft === IDEAS[0].text) S.draft = ""; // Words the visitor typed stay.
}

/** Draws again without taking the cursor out of the message box. */
function drawAround() {
  const box = document.activeElement?.id === "ask" ? document.activeElement : null;
  draw();
  if (!box) return;
  const now = document.getElementById("ask");
  now?.focus({ preventScroll: true });
  now?.setSelectionRange(box.selectionStart, box.selectionEnd);
}

export function mount() {
  const want = location.hash;
  if (want) history.replaceState(null, "", location.pathname);
  if (want === "#sample") startSample();
  else if (sample) leaveSample(); // Every other way in leads to the real builder.
  if (!sample && running.cutOff()) S.step = S.far = CLOUD;
  draw();
  load().then(() => {
    if (want === "#cloud" && running.count() && !S.busy) {
      if (sample) leaveSample();
      goTo(CLOUD);
    } else if (!sample || S.step === CONNECT) drawAround();
  });
  return () => { emptyBoxes(); emptyPasswords(); }; // Runs when the visitor goes to another page.
}
