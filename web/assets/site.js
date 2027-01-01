// Runs on every page. Moving between our own pages swaps the content without a
// reload, so keys and the "still running" count survive while the tab stays open.
import { createApi } from "./api.js";
import { placeBlobs } from "./blobs.js";
import { h } from "./dom.js";
import { keys } from "./keys.js";
import { barText, mergeStanding } from "./money.js";
import { running } from "./running.js";

const PAGES = { "/": "about", "/build": "build", "/tech": "tech", "/tests": "tests", "/sources": "sources" };
const SCRIPTS = { build: "./build.js", tech: "./tech.js", tests: "./tests.js" };
let leave = null;
let trip = 0;
let features = null; // what the server can do today

function drawBar() {
  let bar = document.getElementById("bar");
  if (!running.count()) {
    bar?.remove();
    return;
  }
  if (!bar) {
    bar = h("div", { id: "bar", role: "status" });
    document.body.prepend(bar);
  }
  bar.replaceChildren(h("div", { class: "wrap" }, barText(running.count(), running.list().filter((p) => p.left === "unsure").length), h("a", { href: "/build#cloud" }, features?.cleanup ? "See or remove them" : "See them")));
}

/** The pages say "coming soon" until the server says the feature is there. */
async function dropSoon() {
  features ||= (await createApi(keys).config().catch(() => null))?.features;
  for (const note of document.querySelectorAll("[data-soon]")) note.hidden = note.dataset.soon.split(" ").every((name) => features?.[name] === true);
  drawBar();
}

async function start() {
  const mine = trip;
  placeBlobs();
  drawBar();
  dropSoon();
  const script = SCRIPTS[document.body.dataset.page];
  if (!script) return;
  const page = await import(script);
  if (mine === trip) leave = page.mount() || null;
}

async function go(url, push) {
  trip += 1;
  const mine = trip;
  try {
    const response = await fetch(url.pathname);
    if (!response.ok) throw new Error("page");
    const next = new DOMParser().parseFromString(await response.text(), "text/html");
    if (mine !== trip) return;
    leave?.();
    leave = null;
    if (push) history.pushState(null, "", url.pathname + url.hash);
    document.title = next.title;
    document.body.dataset.page = next.body.dataset.page;
    document.body.replaceChildren(...next.body.childNodes);
    scrollTo(0, 0);
    await start();
    const title = document.querySelector("h1");
    title?.setAttribute("tabindex", "-1");
    title?.focus({ preventScroll: true });
  } catch {
    location.assign(url);
  }
}

document.addEventListener("click", (event) => {
  const link = event.target.closest?.("a[href]");
  if (!link || link.target || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const url = new URL(link.href);
  if (url.origin !== location.origin || !PAGES[url.pathname]) return;
  event.preventDefault();
  go(url, true);
});
addEventListener("popstate", () => go(new URL(location.href), false));

addEventListener("beforeunload", (event) => {
  if (running.count() || running.building()) event.preventDefault();
});

running.watch(drawBar);
start();
// The tab remembers names only, so ask the server what it knows about them.
createApi(keys).snapshot().then((snap) => { if (snap) running.set(mergeStanding(running.list(), snap)); }).catch(() => {});
