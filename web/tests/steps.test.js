import test from "node:test";
import assert from "node:assert/strict";
import {
  blockSpots, buildTitle, cloudTitle, describe, isYes, keepBuilt, landing, partMayExist, planPieces, progressLine, stepStates, stillWorking, turnOutcome,
} from "../assets/steps.js";
import { IDEAS, SAMPLE_COST } from "../assets/sample.js";

const plan = { steps: [
  { id: "s1", action: "storage.create_bucket", params: { bucket: "dorm-photos" } },
  { id: "s2", action: "pubsub.create_topic", params: { topic: "dorm-found" } },
] };
const snap = (extra = {}) => ({ diagram: { plan, nodes: [{ data: { id: "s1", cost: "free" } }] }, results: [], ...extra });
const states = (...args) => stepStates(...args).map((s) => s.state);

test("pieces come from plan_steps when the server sends them", () => {
  const [p] = planPieces(snap({ plan_steps: [{ id: "s1", label: "Photo shelf", name: "dorm-photos", why: "Keeps photos.", cost: "low", cost_text: "pennies" }] }));
  assert.equal(p.label, "Photo shelf");
  assert.equal(p.service, "Cloud Storage");
  assert.equal(p.cost_text, "pennies");
  assert.equal(p.destructive, false);
  assert.equal(planPieces(snap({ plan_steps: [{ id: "s1", destructive: true }] }))[0].destructive, true);
  // The server says no plan is on show, even if an old one is still in the diagram.
  assert.deepEqual(planPieces(snap({ plan_steps: [] })), []);
});

test("pieces fall back to the plan, in plain words", () => {
  const pieces = planPieces(snap());
  assert.deepEqual(pieces.map((p) => p.name), ["dorm-photos", "dorm-found"]);
  assert.equal(pieces[0].cost, "free");
  assert.equal(pieces[1].cost, "");
  assert.doesNotMatch(pieces[0].label, /storage\./);
  assert.deepEqual(planPieces({}), []);
  assert.deepEqual(planPieces(null), []);
});

test("the page shows what is being checked, and that it still goes on", () => {
  for (const [agent, blob, message] of [["planner", "planner", "Working out your plan"], ["guard", "guard", "Checking your budget (8 s)"], ["worker", "worker", "Still working on it: Database (12 s)"]]) {
    assert.deepEqual(progressLine({ kind: "info", agent, message, ts: 1 }), { blob, text: message });
  }
});

test("a step is ready only when the server says it was made", () => {
  const pieces = planPieces(snap());
  assert.deepEqual(states(pieces, []), ["waiting", "waiting"]);
  assert.deepEqual(states(pieces, [{ kind: "step_start", step_id: "s1", ts: 1 }]), ["building", "waiting"]);
  assert.deepEqual(states(pieces, [
    { kind: "step_start", step_id: "s1", ts: 1 },
    { kind: "step_end", step_id: "s1", status: "created", ts: 2 },
    { kind: "step_end", action: "pubsub.create_topic", message: "failed dorm-found", status: "failed", ts: 3 },
  ]), ["ready", "failed"]);
});

test("a practice run never counts as built", () => {
  const pieces = planPieces(snap());
  const events = [{ kind: "step_end", action: "storage.create_bucket", status: "ok", message: "ok", ts: 1 }];
  assert.deepEqual(states(pieces, events), ["building", "waiting"]);
  const dry = (action) => ({ action, status: "ok", message: "dry run: not executed", resource: "" });
  assert.deepEqual(states(pieces, events, [dry("storage.create_bucket"), dry("pubsub.create_topic")]), ["practice", "practice"]);
});

test("when the turn is over, silence is not success", () => {
  const pieces = planPieces(snap());
  const events = [{ kind: "step_start", step_id: "s1", ts: 1 }];
  assert.deepEqual(states(pieces, events, []), ["unknown", "skipped"]);
  assert.deepEqual(states(pieces, events, [{ action: "storage.create_bucket", resource: "other", status: "created" }]), ["unknown", "skipped"]);
  const [first] = stepStates(pieces, events, [{ action: "storage.create_bucket", resource: "dorm-photos", status: "failed", message: "Name taken." }]);
  assert.equal(first.state, "failed");
  assert.equal(first.message, "Name taken.");
});

test("each reply leads to the right step", () => {
  const plain = [{ kind: "plan", agent: "orchestrator", ts: 2 }];
  assert.equal(turnOutcome(snap({ needs_clarification: true }), plain, ""), "chat");
  assert.equal(turnOutcome(snap(), plain, ""), "plan");
  assert.equal(turnOutcome(snap(), [], JSON.stringify(plan)), "chat");
  assert.equal(turnOutcome(snap(), [], ""), "plan");
  assert.equal(turnOutcome({}, plain, ""), "chat");
  assert.equal(turnOutcome(snap(), [...plain, { kind: "step_end", ts: 3 }], ""), "built");
});

test("a bare yes is kept for the button on the plan", () => {
  for (const text of ["yes", " Yes, build it", "go ahead", "build it now", "yes, I accept the cost"]) assert.equal(isYes(text), true, text);
  assert.equal(isYes("yes, I accept the cost and I approve s1", planPieces(snap())), true);
  assert.equal(isYes("I approve storage.create_bucket", planPieces(snap())), true);
  for (const text of ["ok make it bigger", "yes, in us-central1", "make it smaller", "yesterday I found a coat", "add an alert", "no", ""]) assert.equal(isYes(text), false);
});

test("an alert piece never promises an email", () => {
  const honest = /pass(es)? a message along.* Your app still has to send the email or text\.$/i;
  assert.match(planPieces(snap())[1].why, honest);
  for (const p of IDEAS.flatMap((i) => i.pieces).filter((x) => x.action.startsWith("pubsub."))) assert.match(p.why, honest);
  assert.match(SAMPLE_COST, /usually \$0/);
  assert.match(SAMPLE_COST, /remove everything so you don't keep paying\.$/);
});

test("progress is said in plain words, with the right blob", () => {
  assert.deepEqual(progressLine({ kind: "phase", agent: "planner", message: "start planner" }), { blob: "planner", text: "Reading what you asked for" });
  assert.equal(progressLine({ kind: "phase", agent: "guard", message: "start guard" }).blob, "guard");
  assert.equal(progressLine({ kind: "info", agent: "planner", message: "tool visualize_tool_plan done" }), null);
  assert.equal(progressLine({ kind: "phase", agent: "orchestrator", message: "Planning" }), null);
  const pieces = planPieces(snap());
  assert.match(progressLine({ kind: "step_start", agent: "worker", step_id: "s1" }, pieces).text, /^Building: /);
  assert.match(progressLine({ kind: "step_end", agent: "gcloud", step_id: "s1", status: "failed" }, pieces).text, /didn't work/);
  assert.equal(progressLine({ kind: "info", agent: "worker", message: "Turning on Pub/Sub" }).text, "Turning on Pub/Sub");
});

test("a quiet 20 seconds is mentioned", () => {
  assert.equal(stillWorking(1000, 20999), false);
  assert.equal(stillWorking(1000, 21000), true);
});

test("blocks stack two and one, like the design", () => {
  assert.deepEqual(blockSpots(3).spots, [{ x: 164, y: 230 }, { x: 32, y: 230 }, { x: 100, y: 168 }]);
  assert.equal(blockSpots(3).lift, 0);
  assert.equal(blockSpots(5).lift, 62);
  const { spots } = blockSpots(7);
  assert.equal(new Set(spots.map((s) => `${s.x},${s.y}`)).size, 7);
});

test("the server's facts reach the page, and a delete lands no block", () => {
  const pieces = planPieces(snap({ plan_steps: [
    { id: "s1", removes: true, facts: ["Also deletes everything inside it."] },
    { id: "s2", approval: "Anyone on the internet can open this" },
  ] }));
  assert.deepEqual(pieces[0].facts, ["Also deletes everything inside it."]);
  assert.equal(pieces[1].approval, "Anyone on the internet can open this");
  assert.deepEqual(landing(pieces).map((b) => [b.piece.id, b.at]), [["s2", 1]]);
  assert.match(describe("monitoring.create_alert").why, /It doesn't email you yet\.$/);
});

test("the title says when we can't be sure", () => {
  assert.equal(buildTitle({ lost: false, stopped: null, unsure: false }), "Building it now");
  assert.equal(buildTitle({ lost: true, stopped: null, unsure: false }), "We lost touch with the server");
  assert.equal(buildTitle({ lost: false, stopped: "x", unsure: false }), "It didn't start");
  assert.equal(buildTitle({ lost: false, stopped: "x", unsure: true }), "We're not sure it started");
  assert.equal(cloudTitle(2, [], false), "It's in your cloud");
  assert.equal(cloudTitle(1, [{ state: "failed" }], false), "Some of it is in your cloud");
  assert.equal(cloudTitle(0, [], true), "That was a practice run");
  assert.equal(cloudTitle(0, [{ state: "failed" }], false), "Nothing new was built");
  assert.equal(cloudTitle(0, [{ state: "failed" }, { state: "unknown" }], false), "We're not sure what got built");
});

test("after a delete the page says removed, not ready", () => {
  const pieces = [{ id: "s1", action: "storage.delete_bucket", name: "a", label: "Delete files", removes: true }];
  const end = { kind: "step_end", agent: "gcloud", step_id: "s1", action: "storage.delete_bucket", status: "deleted", message: "deleted a", ts: 1 };
  assert.deepEqual(states(pieces, [end]), ["removed"]);
  assert.equal(progressLine(end, pieces).text, "Delete files: removed");
  const done = (extra) => [{ action: "storage.delete_bucket", resource: "a", status: "deleted", outcome: "removed", ...extra }];
  assert.deepEqual(states(pieces, [end], done()), ["removed"]);
  assert.deepEqual(states(pieces, [end], done({ status: "ok", outcome: "gone" })), ["gone"]);
  assert.deepEqual(keepBuilt([{ state: "removed" }], [{ state: "waiting", message: "" }]).map((s) => s.state), ["removed"]);
  assert.equal(cloudTitle(0, [], false, 1), "It's removed");
  assert.equal(cloudTitle(0, [{ state: "failed" }], false, 1), "Some of it is removed");
  assert.equal(cloudTitle(2, [], false, 1), "It's in your cloud");
});

test("something only asked for is not called ready", () => {
  const pieces = [{ id: "s1", action: "vertex.train_custom", name: "t", label: "A model" }];
  const end = { kind: "step_end", agent: "gcloud", step_id: "s1", action: "vertex.train_custom", status: "created", message: "created t", data: { outcome: "asked" }, ts: 1 };
  assert.deepEqual(states(pieces, [end]), ["asked"]);
  assert.equal(progressLine(end, pieces).text, "A model: asked for, not finished yet");
  assert.deepEqual(states(pieces, [end], [{ action: "vertex.train_custom", resource: "t", status: "created", outcome: "asked" }]), ["asked"]);
});

test("what the user must know comes along, whatever the state", () => {
  const pieces = planPieces(snap());
  const [first] = stepStates(pieces, [], [{ action: "storage.create_bucket", resource: "dorm-photos", status: "exists_owned", message: "The bucket already exists. I could not check: its location.", note: "I could not check: its location." }]);
  assert.deepEqual([first.state, first.message], ["ready", "I could not check: its location."]);
  const [quiet] = stepStates(pieces, [], [{ action: "storage.create_bucket", resource: "dorm-photos", status: "created", message: "created in eu", note: "" }]);
  assert.equal(quiet.message, "");
});

test("a yes that names a person belongs on the plan too", () => {
  const pieces = planPieces({ plan_steps: [{ id: "s1", label: "Access", grant: { who: "sam@x.com", text: "Give sam" } }] });
  assert.equal(pieces[0].grant.who, "sam@x.com");
  assert.equal(isYes("Yes, I approve sam@x.com.", pieces), true);
  assert.equal(isYes("let sam@x.com in", pieces), false);
});

test("a password that was not saved is never called ready", () => {
  const pieces = [{ id: "s1", action: "secret_manager.create_secret", name: "demo-login", label: "Secret" }];
  const end = { kind: "step_end", step_id: "s1", status: "exists_owned", outcome: "not_saved", agent: "gcloud", message: "exists_owned demo-login" };
  const [state] = stepStates(pieces, [end], [{ action: pieces[0].action, resource: "demo-login", status: "exists_owned", outcome: "not_saved", note: "Your new password was not saved." }]);
  assert.equal(state.state, "kept");
  assert.equal(progressLine(end, pieces).text, "Secret: already there. Your new password was not saved");
  assert.equal(cloudTitle(1, [], false, 0, 1), "Your new password was not saved");
  assert.equal(keepBuilt([{ state: "kept" }], [{ state: "waiting" }])[0].state, "kept");
});

test("a step that failed after the piece was made is not just a failure", () => {
  const pieces = [{ id: "s1", action: "cloud_sql.create_instance", name: "demo-sql" }];
  for (const outcome of ["partly", "unsure"]) {
    const results = [{ action: pieces[0].action, resource: "demo-sql", status: "failed", outcome }];
    assert.equal(stepStates(pieces, [], results)[0].state, outcome);
    assert.equal(stepStates(pieces, [{ kind: "step_end", step_id: "s1", status: "failed", outcome }])[0].state, outcome);
  }
  assert.equal(cloudTitle(1, [{ state: "partly" }]), "Some of it is in your cloud");
  assert.equal(cloudTitle(0, [{ state: "unsure" }]), "We're not sure what got built");
});

test("a step that changed nothing never says that a part may exist", () => {
  assert.equal(partMayExist({ state: "failed", message: "This service is already there. Nothing was changed. Use another name." }), false);
  assert.equal(partMayExist({ state: "failed", message: "Already there. Nothing was changed." }), false);
  assert.equal(partMayExist({ state: "failed", message: "permission denied" }), true);
  const failed = { action: "storage.create_bucket", resource: "dorm-photos", status: "failed", note: "Not allowed." };
  const after = (more) => stepStates(planPieces(snap()), [], [{ ...failed, ...more }])[0];
  assert.equal(partMayExist(after({ nothing_made: true })), false); // Google clearly said no.
  assert.equal(partMayExist(after({ nothing_made: false })), true);
  assert.equal(partMayExist(after({})), true);
  assert.equal(partMayExist({ state: "failed" }), true);
  assert.equal(partMayExist({ state: "skipped", message: "" }), false);
});
