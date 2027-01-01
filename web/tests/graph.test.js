import test from "node:test";
import assert from "node:assert/strict";
import { colorsOf, costMark, layout } from "../assets/graph.js";
import { cloudStates, endedStates, planPieces, stepStates, takenAway } from "../assets/steps.js";
import { IDEAS } from "../assets/sample.js";

const piece = (id, needs = [], extra = {}) => ({ id, needs, label: id, service: id, ...extra });

/** The straight parts of a line, as [x1, y1, x2, y2] with the small end first. */
const parts = (line) => line.points.slice(1).map(([x, y], i) => {
  const [px, py] = line.points[i];
  return [Math.min(x, px), Math.min(y, py), Math.max(x, px), Math.max(y, py)];
});
const inside = ([x1, y1, x2, y2], n, w, h) => x1 < n.x + w - 1 && x2 > n.x + 1 && y1 < n.y + h - 1 && y2 > n.y + 1;

function check(pieces) {
  const map = layout(pieces);
  const at = new Map(map.nodes.map((n) => [n.id, n]));
  assert.equal(map.nodes.length, pieces.length);
  assert.equal(map.lines.length, pieces.reduce((sum, p) => sum + p.needs.length, 0));
  assert.ok(map.width <= 656, "fits the card");
  assert.equal(new Set(map.nodes.map((n) => `${n.x},${n.y}`)).size, pieces.length);
  let clear = true;
  for (const line of map.lines) {
    assert.ok(at.get(line.from).y < at.get(line.to).y, "arrows go down");
    for (const part of parts(line)) {
      for (const n of map.nodes) assert.ok(!inside(part, n, map.nodeWidth, map.nodeHeight), `${line.from}-${line.to} crosses ${n.id}`);
      for (const other of map.lines) {
        if (other === line || other.from === line.from || other.to === line.to) continue;
        for (const p of parts(other)) {
          const lies = (a, b, c, d) => part[a] === part[c] && p[a] === p[c] && part[a] === p[a] && Math.min(part[d], p[d]) - Math.max(part[b], p[b]) > 1;
          if (lies(0, 1, 2, 3) || lies(1, 0, 3, 2)) clear = false;
        }
      }
    }
  }
  return clear;
}

test("one piece, side by side pieces and a chain all fit", () => {
  assert.ok(check([piece("a")]));
  assert.ok(check([piece("a"), piece("b"), piece("c", ["a", "b"])]));
  assert.ok(check([..."abcdefghijkl"].map((id) => piece(id))));
  assert.ok(check([..."abcdefghijkl"].map((id, i, all) => piece(id, i ? [all[i - 1]] : []))));
  assert.deepEqual(layout([]).nodes, []);
});

test("no arrow runs through a piece, and two arrows never look like one", () => {
  let seed = 7;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  let unclear = 0;
  for (let round = 0; round < 400; round += 1) {
    const ids = [..."abcdefghijkl"].slice(0, 2 + Math.floor(random() * 11));
    if (!check(ids.map((id, i) => piece(id, ids.slice(0, i).filter(() => random() < 0.18))))) unclear += 1;
  }
  assert.equal(unclear, 0);
});

test("a piece sits under the middle of what it needs", () => {
  const { nodes } = layout([piece("a"), piece("b"), piece("c"), piece("d", ["a", "b", "c"])]);
  assert.equal(nodes[3].x, nodes[1].x);
});

test("each service has one colour", () => {
  const colors = colorsOf([{ service: "Pub/Sub" }, { service: "Firestore" }, { service: "Pub/Sub" }]);
  assert.equal(colors[0], colors[2]);
  assert.notEqual(colors[0], colors[1]);
});

test("the cost mark is short and never says free for what it does not know", () => {
  assert.equal(costMark({ cost: "free" }), "usually $0");
  assert.equal(costMark({ cost: "low" }), "usually $0");
  assert.equal(costMark({ cost: "paid" }), "can cost money");
  assert.equal(costMark({ cost: "" }), "cost not known");
  assert.equal(costMark({ removes: true }), "gets removed");
});

test("the needs and the order come from the server and are never guessed", () => {
  const snap = {
    plan_steps: [{ id: "s1", label: "Page" }, { id: "s2", label: "Files" }],
    plan_graph: { order: ["s2", "s1"], edges: [{ source: "s2", target: "s1" }] },
    diagram: { plan: { steps: [{ id: "s1", action: "x.y", depends_on: [] }, { id: "s2", action: "x.y", depends_on: ["s1"] }] } },
  };
  const pieces = planPieces(snap);
  assert.deepEqual(pieces.map((p) => [p.id, p.needs]), [["s2", []], ["s1", ["s2"]]]);
  assert.deepEqual(planPieces({ ...snap, plan_graph: undefined }).map((p) => [p.id, p.needs]), [["s1", []], ["s2", []]]);
});

test("the sample is a graph with at least two arrows", () => {
  assert.ok(IDEAS[0].pieces.flatMap((p) => p.needs || []).length >= 2);
  for (const idea of IDEAS) for (const need of idea.pieces.flatMap((p) => p.needs || [])) assert.ok(idea.pieces.some((p) => p.id === need));
});

test("a piece that never ran because another failed is blocked, live and at the end", () => {
  const pieces = [piece("s1", [], { action: "pubsub.create_topic", name: "t" }), piece("s2", ["s1"], { action: "pubsub.create_subscription", name: "s" })];
  const live = [
    { kind: "step_end", step_id: "s1", status: "failed", data: { why: "no permission" } },
    { kind: "step_end", step_id: "s2", status: "failed", data: { why: "blocked by dependency 's1' (failed)" } },
  ];
  assert.deepEqual(stepStates(pieces, live).map((s) => s.state), ["failed", "blocked"]);
  const results = [{ action: "pubsub.create_topic", resource: "t", status: "failed", note: "No permission" }, { action: "pubsub.create_subscription", resource: "", status: "failed", outcome: "blocked", note: "" }];
  assert.deepEqual(stepStates(pieces, [], results).map((s) => [s.state, s.message]), [["failed", "No permission"], ["blocked", ""]]);
});

test("the last step shows what is there now", () => {
  const pieces = [piece("s1", [], { action: "a.create", name: "one" }), piece("s2", [], { action: "b.create", name: "two" })];
  const list = [{ action: "a.create", name: "one", left: "" }];
  assert.deepEqual(cloudStates(pieces, [{ state: "ready" }, { state: "failed" }], list), ["ready", "failed"]);
  assert.deepEqual(cloudStates(pieces, [], list), ["ready", "unfinished"]);
  assert.deepEqual(cloudStates(pieces, [], [{ ...list[0], left: "unsure" }]), ["unsure", "unfinished"]);
});

test("a piece that was cleaned up fades, and one that was never there does not", () => {
  const pieces = [piece("s1", [], { action: "a.create", name: "one" }), piece("s2", [], { action: "b.create", name: "two" })];
  const before = [{ action: "a.create", name: "one" }];
  const now = takenAway(pieces, [{ state: "ready" }, { state: "failed", message: "x" }], before, []);
  assert.deepEqual(now.map((s) => s.state), ["removed", "failed"]);
  assert.equal(takenAway(pieces, [{ state: "ready" }], before, before)[0].state, "ready");
});

test("pieces that belong together stay together, and the ones on their own fill the rest", () => {
  const pieces = [
    piece("photos"), piece("thumbs"), piece("topic"), piece("items"), piece("account"), piece("access", ["photos", "account"]), piece("login"),
    piece("sql"), piece("orders", ["sql"]), piece("status", ["photos", "topic"]), piece("listener", ["topic"]), piece("images"),
  ];
  const { nodes } = layout(pieces);
  const levels = [...new Set(nodes.map((n) => n.y))].sort((a, b) => a - b);
  const level = Object.fromEntries(nodes.map((n) => [n.id, levels.indexOf(n.y)]));
  for (const p of pieces) for (const need of p.needs) assert.equal(level[p.id] - level[need], 1, `${need} > ${p.id}`);
  assert.equal(levels.length, 4);
});

test("after a reload the server's answer says how each piece ended", () => {
  const pieces = [["s1", "a.create"], ["s2", "b.create"], ["s3", "c.create"], ["s4", "d.create"]].map(([id, action]) => piece(id, [], { action, name: `n-${id}` }));
  const end = (step_id, status, ts, outcome = "") => ({ kind: "step_end", step_id, status, outcome, ts });
  const snap = {
    plan_id: "",
    progress: [end("s1", "failed", 1), { kind: "plan", agent: "orchestrator", ts: 2 }, end("s1", "created", 3), end("s2", "failed", 4), end("s3", "failed", 5, "blocked"), end("s4", "created", 6)],
    results: [{ action: "a.create", resource: "n-s1", status: "created" }, { action: "b.create", resource: "n-s2", status: "failed", note: "Name taken." }, { action: "d.delete", resource: "n-s4", status: "deleted" }],
  };
  const now = endedStates(pieces, snap);
  assert.deepEqual(now.map((s) => s.state), ["ready", "failed", "blocked", "removed"]);
  assert.equal(now[1].message, "Name taken.");
  assert.deepEqual(endedStates(pieces, { ...snap, plan_id: "x" }), []);
  assert.deepEqual(endedStates(pieces, { ...snap, progress: [] }), []);
});

test("a piece nobody knows about is not finished, never a silent box", () => {
  const pieces = [piece("s1", [], { action: "a.create", name: "one" }), piece("s2", [], { action: "b.create", name: "two" })];
  assert.deepEqual(cloudStates(pieces, [], [{ action: "a.create", name: "one" }]), ["ready", "unfinished"]);
  assert.deepEqual(cloudStates(pieces, [], []), ["", ""]);
});
