import test from "node:test";
import assert from "node:assert/strict";
import {
  readyPieces,
  BUDGET, DONE_NOTE, MONEY_NOTE, NO_BILLING, doneNote, moneyLines, WALLETS, afterCleanup, barText, leftoverText, cardLine, costText,
  WAS_BUILT, cleanupIds, earlierText, isBillingBlock, keptText, mayBuild, mergeStanding, needsTick, safeConsoleUrl, safeGoogleUrl, standingFrom, tickText,
} from "../assets/money.js";

const LIMITS = "https://cloud.google.com/free/docs/free-cloud-features#free-tier-usage-limits";

test("the three account choices keep the owner's words", () => {
  assert.deepEqual(WALLETS.map((w) => w.name), ["New here", "Credit used up", "Already paying"]);
  assert.equal(WALLETS[0].text, "New accounts can get $300 of credit for 90 days. Google asks for a card to sign up.");
  assert.equal(WALLETS[1].text, "If your trial ended, Google stops your projects, so nothing will build until you upgrade to a paid account. After that, small use within Google's monthly free limits still costs nothing, and anything above goes to your card.");
  assert.equal(WALLETS[2].text, "Small use within Google's monthly free limits costs nothing. Anything above goes to your card.");
  assert.deepEqual(WALLETS.map((w) => w.url), ["https://cloud.google.com/free", LIMITS, LIMITS]);
  assert.deepEqual(WALLETS.map((w) => w.link), ["See Google's offer", "See the free limits", "See the free limits"]);
  assert.equal(BUDGET.url, "https://console.cloud.google.com/billing/budgets");
});

test("only people without credit see the card line", () => {
  assert.equal(cardLine(0), "");
  assert.equal(cardLine(1), "Anything above the free limits goes to your card.");
  assert.equal(cardLine(2), cardLine(1));
});

test("the paused-billing message is the owner's text", () => {
  assert.equal(NO_BILLING.text, "Google has paused billing on this project. If your free trial ended, upgrade to a paid account, then try again.");
  assert.equal(NO_BILLING.url, "https://console.cloud.google.com/billing");
  assert.equal(isBillingBlock({ guard_status: "BLOCK", blocked: { code: "no_billing" } }), true);
  assert.equal(isBillingBlock({ guard_status: "BLOCK", blocked: { code: "" } }), false);
  // After a yes the plan is gone, so only the reply says it.
  assert.equal(isBillingBlock({ guard_status: "BLOCK" }, "Google has paused billing on this project."), true);
  assert.equal(isBillingBlock({ guard_status: "BLOCK" }, "Google pausó la facturación de este proyecto."), true);
  assert.equal(isBillingBlock({ guard_status: "BLOCK" }, "No permission to read billing for project demo."), false);
  assert.equal(isBillingBlock({ guard_status: "PASS" }, "Billing is not enabled"), false);
});

test("the red note says who pays and how to stop", () => {
  assert.equal(MONEY_NOTE.title, "Real builds use your own money");
  assert.equal(MONEY_NOTE.lines.length, 5);
  assert.match(MONEY_NOTE.lines[4][0], /press Remove everything/);
});

test("a paid piece, or one with no known cost, needs the tick", () => {
  assert.equal(needsTick([{ cost: "free" }, { cost: "low" }]), false);
  assert.equal(needsTick([{ cost: "free" }, { cost: "paid" }]), true);
  assert.equal(needsTick([{ cost: "" }]), true);
  assert.equal(needsTick([{ cost: "free", destructive: true }]), true);
  assert.equal(mayBuild([{ cost: "paid" }], false), false);
  assert.equal(mayBuild([{ cost: "paid" }], true), true);
  assert.equal(mayBuild([{ cost: "low" }], false), true);
  assert.equal(mayBuild([], true), false);
});

test("the tick says what is agreed", () => {
  assert.equal(tickText([{ cost: "free", label: "Bucket" }, { cost: "paid", label: "Virtual machine" }]), "I agree. Virtual machine can cost money.");
  assert.equal(
    tickText([{ cost: "paid", label: "Virtual machine" }, { cost: "free", destructive: true, label: "Bucket", why: "Deletes the empty bucket", name: "demo-old" }]),
    "I agree. Virtual machine can cost money. Deletes the empty bucket (demo-old).",
  );
});

test("cost labels never promise that something is free", () => {
  for (const cost of ["free", "low", "paid", "", "odd"]) assert.doesNotMatch(costText({ cost }), /\bfree\b/i);
  assert.doesNotMatch(costText({ cost: "free", cost_text: "Free" }), /\bfree\b/i);
  assert.equal(costText({ cost: "paid", cost_text: "about $8 a month" }), "about $8 a month");
});

test("price links go to Google only", () => {
  assert.equal(safeGoogleUrl("https://cloud.google.com/sql/docs/mysql/pricing"), "https://cloud.google.com/sql/docs/mysql/pricing");
  for (const bad of ["https://cloud.google.com.evil.com/", "https://cloud.google.com@evil.com/", "http://cloud.google.com/", null]) assert.equal(safeGoogleUrl(bad), "");
});

test("only Google Cloud console links are used", () => {
  const good = "https://console.cloud.google.com/storage/browser/x?project=demo";
  assert.equal(safeConsoleUrl(good), good);
  for (const bad of [
    "javascript:alert(1)", "http://console.cloud.google.com/", "https://console.cloud.google.com.evil.com/",
    "https://console.cloud.google.com@evil.com/", "https://evil.com/https://console.cloud.google.com/", "", null, 5,
  ]) assert.equal(safeConsoleUrl(bad), "");
});

const made = (action, resource, status = "created") => ({ action, resource, status });

test("the server's own standing list wins when it is there", () => {
  assert.deepEqual(standingFrom({ standing: [], results: [made("storage.create_bucket", "a")] }), []);
  assert.equal(standingFrom({ standing: [{ id: "1", name: "a" }] })[0].id, "1");
});

test("without a standing list, only things really made count", () => {
  const names = (snap) => standingFrom(snap).map((p) => p.name);
  assert.deepEqual(names({ results: [
    made("storage.create_bucket", "a"),
    made("firestore.create_db", "b", "exists_owned"),
    made("pubsub.create_topic", "c", "failed"),
    made("pubsub.create_topic", "", "ok"),
    made("iam.grant_role", "someone", "updated"),
    made("compute.create_vm", "d", "needs_approval"),
  ] }), ["a", "b"]);
  assert.deepEqual(names(null), []);
});

test("something deleted drops off, unless it was made again later", () => {
  const results = [made("storage.create_bucket", "a"), made("storage.delete_bucket", "a", "deleted")];
  const end = (status, ts) => ({ kind: "step_end", action: "storage.x", status, message: `${status} a`, ts });
  assert.deepEqual(standingFrom({ results }), []);
  assert.deepEqual(standingFrom({ results, progress: [end("created", 1), end("deleted", 2)] }), []);
  assert.equal(standingFrom({ results, progress: [end("deleted", 1), end("created", 2)] }).length, 1);
});

const pieces = [{ id: "1", name: "a" }, { id: "2", name: "b" }, { id: "3", name: "c" }];

test("only a piece confirmed gone leaves the list", () => {
  const left = afterCleanup(pieces, { results: [
    { id: "1", status: "gone" },
    { id: "2", status: "failed", message: "It still has files in it." },
    { id: "3", status: "by_hand", console_url: "https://console.cloud.google.com/x" },
  ], standing: [] });
  assert.deepEqual(left.map((p) => p.id), ["2", "3"]);
  assert.equal(left[0].note, "It still has files in it.");
  assert.equal(left[1].console_url, "https://console.cloud.google.com/x");
  assert.equal(left[1].can_remove, false);
});

test("a piece with no result, or still listed by the server, stays", () => {
  assert.equal(afterCleanup(pieces, { results: [] }).length, 3);
  assert.equal(afterCleanup(pieces, {}).length, 3);
  const left = afterCleanup(pieces, { results: pieces.map((p) => ({ id: p.id, status: "gone" })), standing: [{ id: "2", name: "b" }] });
  assert.deepEqual(left.map((p) => p.id), ["2"]);
});

test("the bar counts what is still running", () => {
  assert.equal(barText(0), "");
  assert.equal(barText(1), "1 piece is still running in your Google Cloud.");
  assert.equal(barText(3), "3 pieces are still running in your Google Cloud.");
});

test("a delete has no cost, and a risky piece needs the tick", () => {
  const gone = { cost: "free", removes: true, destructive: true, why: "Deletes the bucket", name: "demo-old" };
  assert.equal(costText(gone), "");
  const open = { cost: "low", label: "Web service", why: "Runs your website", name: "demo-web", approval: "Anyone on the internet can open this (`demo-web`)" };
  assert.equal(needsTick([open]), true);
  assert.equal(mayBuild([open], false), false);
  assert.equal(mayBuild([open], true), true);
  assert.equal(tickText([open]), "I agree. Anyone on the internet can open this (demo-web).");
});

test("Remove everything is only promised when it exists", () => {
  assert.deepEqual(moneyLines(true), MONEY_NOTE.lines);
  const today = JSON.stringify([moneyLines(false), doneNote(false)]);
  assert.doesNotMatch(today, /Remove everything/);
  assert.match(today, /coming soon/);
  assert.deepEqual(doneNote(true), DONE_NOTE);
});

test("a piece that was already gone leaves the list, with everything inside it", () => {
  const card = (action, resource, status, extra = {}) => ({ action, resource, status, ...extra });
  const db = card("cloud_sql.create_database", "shop", "created");
  const known = standingFrom({ results: [card("storage.create_bucket", "a", "created"), db] });
  const gone = card("storage.delete_bucket", "a", "ok", { outcome: "gone" });
  const server = card("cloud_sql.delete_instance", "sql", "deleted", { outcome: "removed", took: ["cloud_sql.create_database:shop"] });
  const progress = [
    { kind: "step_end", action: "storage.create_bucket", message: "created a", status: "created", ts: 1 },
    { kind: "step_end", action: "storage.delete_bucket", message: "ok a", status: "ok", ts: 2 },
  ];
  const results = [gone, server, card("storage.create_bucket", "a", "created"), db];
  assert.deepEqual(standingFrom({ results, progress }), []);
  assert.deepEqual(mergeStanding(known, { results: [gone, server], progress }), []);
});

test("a piece on the list keeps what the user must know", () => {
  const results = [{ action: "compute.create_vm", resource: "vm", status: "created", note: "It has no public address." },
    { action: "vertex.train_custom", resource: "t", status: "created", outcome: "asked", note: "" }];
  const [vm, job] = standingFrom({ results });
  assert.equal(vm.tell, "It has no public address.");
  assert.equal(job.tell, "Asked for, not finished yet.");
  const [later] = mergeStanding([vm], { results: [] });
  assert.deepEqual([later.tell, later.note], ["It has no public address.", WAS_BUILT]);
});

test("each grant has its own tick, and the shared tick leaves it out", () => {
  const sam = { id: "s1", label: "Access", cost: "free", approval: "Gives sam", grant: { who: "sam@x.com", text: "Give `sam@x.com` permission to read" } };
  const vm = { id: "s2", label: "Server", cost: "paid" };
  assert.equal(needsTick([sam]), false);
  assert.equal(mayBuild([sam], true), false);
  assert.equal(mayBuild([sam], false, new Set(["s1"])), true);
  assert.equal(mayBuild([sam, vm], false, new Set(["s1"])), false);
  assert.equal(mayBuild([sam, vm], true, new Set(["s1"])), true);
  assert.equal(mayBuild([sam, { ...sam, id: "s3" }], true, new Set(["s1"])), false);
  assert.equal(tickText([sam, vm]), "I agree. Server can cost money.");
});

test("what is left is said truly: Google still busy, or by hand", () => {
  assert.equal(leftoverText([]), "");
  assert.equal(leftoverText([{ outcome: "asked" }]), "Google is still removing 1 piece. Press Remove everything again in a few minutes to check.");
  assert.equal(leftoverText([{ outcome: "asked" }, { outcome: "failed" }]), "2 pieces are still there. The list says why.");
  assert.equal(leftoverText([{ outcome: "left" }]), "1 piece is still there. The list says why.");
});

test("a piece remembers what became of it", () => {
  const [left] = afterCleanup([{ id: "1", name: "a" }], { results: [{ id: "1", status: "failed", outcome: "asked", message: "Soon." }], standing: [{ id: "1", name: "a", note: "" }] });
  assert.equal(left.outcome, "asked");
  assert.equal(left.note, "Soon.");
});

test("the server's list still shows what the user must know", () => {
  const card = { action: "compute.create_vm", resource: "vm", status: "created", note: "Connect with: x" };
  assert.equal(standingFrom({ standing: [{ id: "1", action: card.action, name: "vm" }], results: [card] })[0].tell, "Connect with: x");
});

test("a piece whose step failed still counts, and the words don't say more than we know", () => {
  assert.equal(barText(1), "1 piece is still running in your Google Cloud.");
  assert.equal(barText(2, 1), "2 pieces may still be running in your Google Cloud.");
  const piece = { id: "s1", action: "cloud_sql.create_instance", name: "demo-sql" };
  assert.deepEqual(readyPieces([piece], [{ state: "partly" }]).map((p) => [p.name, p.left]), [["demo-sql", "partly"]]);
  assert.deepEqual(readyPieces([piece], [{ state: "failed" }]), []);
});

test("a clean-up asks about every piece the server knows, and only those", () => {
  const list = [{ id: "1", can_remove: true }, { id: "2", can_remove: false }, { id: "old", can_remove: false }];
  assert.deepEqual(cleanupIds(list, { standing: [{ id: "1" }, { id: "2" }] }), ["1", "2"]);
  assert.deepEqual(cleanupIds([{ id: "a:b", can_remove: true }], null), ["a:b"]);
});

test("pieces of an earlier session come with the command that removes them", () => {
  const cleanup = { command: "python scripts/cleanup.py", earlier: 2 };
  assert.match(earlierText({ cleanup }), /2 pieces from earlier/);
  assert.match(earlierText({ cleanup: { ...cleanup, earlier: 1 } }), /1 piece from earlier/);
  for (const snap of [null, {}, { cleanup: { command: "", earlier: 2 } }, { cleanup: { ...cleanup, earlier: 0 } }]) assert.equal(earlierText(snap), "");
});

test("where the list is kept is said as it is", () => {
  assert.match(keptText("python scripts/cleanup.py"), /saved on this computer/);
  assert.match(keptText(""), /this tab only/);
});
