import test from "node:test";
import assert from "node:assert/strict";
import { load, loadTrying, passOn, save, saveTrying, takeOver } from "../assets/memory.js";
import { WAS_BUILT, hoped, mergeStanding, readyPieces } from "../assets/money.js";
import { keepBuilt } from "../assets/steps.js";

const URL = "https://console.cloud.google.com/storage/browser/demo-photos";
const photos = { id: "storage.create_bucket:demo-photos", action: "storage.create_bucket", name: "demo-photos", console_url: URL };
const store = () => {
  const data = new Map();
  return { data, getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, String(v)), removeItem: (k) => data.delete(k) };
};

test("only names, types and links are remembered", () => {
  const box = store();
  save([{ ...photos, label: "A place for photos", note: "PLANTED note", message: "PLANTED words", why: "PLANTED" }], box);
  const saved = [...box.data.values()].join();
  assert.doesNotMatch(saved, /PLANTED/);
  assert.deepEqual(Object.keys(JSON.parse(saved)[0]).sort(), ["action", "console_url", "id", "label", "left", "name"]);
  const [back] = load(box);
  assert.equal(back.name, "demo-photos");
  assert.equal(back.can_remove, false); // Until the server says it knows this piece.
  assert.equal(back.note, WAS_BUILT);
});

test("an empty list leaves nothing behind", () => {
  const box = store();
  save([photos], box);
  save([], box);
  assert.equal(box.data.size, 0);
});

test("a broken, foreign or missing store is ignored", () => {
  const box = store();
  for (const bad of ["{", "5", "null", '[5, null, {"name": 7}]']) {
    box.setItem("pieces", bad);
    assert.deepEqual(load(box), []);
  }
  box.setItem("pieces", JSON.stringify([{ ...photos, console_url: "javascript:alert(1)" }]));
  assert.equal(load(box)[0].console_url, "");
  const blocked = { getItem() { throw new Error("no"); }, setItem() { throw new Error("no"); }, removeItem() { throw new Error("no"); } };
  assert.deepEqual(load(blocked), []);
  save([photos], blocked);
});

test("a server that forgot everything takes nothing off the list", () => {
  const left = mergeStanding([photos], { results: [] });
  assert.deepEqual(left.map((p) => [p.name, p.note, p.can_remove]), [["demo-photos", WAS_BUILT, false]]);
  assert.equal(mergeStanding([photos], { standing: [] }).length, 1);
  assert.equal(mergeStanding([{ ...photos, note: "From an earlier session." }], null)[0].note, "From an earlier session.");
});

test("what the server lists replaces what the page knew, without doubles", () => {
  const snap = { results: [{ action: "storage.create_bucket", resource: "demo-photos", status: "created", console_url: URL }] };
  const now = mergeStanding([{ ...photos, note: WAS_BUILT, can_remove: false }], snap);
  assert.equal(now.length, 1);
  assert.equal(now[0].can_remove, true);
  assert.equal(now[0].note, undefined);
  const long = { results: [{ action: "pubsub.create_topic", resource: "projects/p/topics/found", status: "created" }] };
  assert.equal(mergeStanding([{ id: "x", action: "pubsub.create_topic", name: "found" }], long).length, 1);
});

test("a piece the server says was deleted leaves the list", () => {
  const snap = { results: [{ action: "storage.delete_bucket", resource: "demo-photos", status: "deleted" }] };
  assert.deepEqual(mergeStanding([photos], snap), []);
});

test("pieces reported ready count before the build is over", () => {
  const pieces = [
    { id: "s1", action: "storage.create_bucket", name: "demo-photos", label: "A place" },
    { id: "s2", action: "pubsub.create_topic", name: "demo-found" },
    { id: "s3", action: "storage.delete_bucket", name: "demo-old", removes: true },
    { id: "s4", action: "iam.grant_role", name: "someone" },
  ];
  const states = [{ state: "ready" }, { state: "building" }, { state: "ready" }, { state: "ready" }];
  assert.deepEqual(readyPieces(pieces, states).map((p) => p.id), ["storage.create_bucket:demo-photos"]);
});

test("a ready piece never goes back to waiting", () => {
  const was = ["ready", "built", "failed", "building", "waiting"].map((state) => ({ state }));
  const now = was.map(() => ({ state: "waiting", message: "" }));
  assert.deepEqual(keepBuilt(was, now).map((s) => s.state), ["built", "built", "failed", "unknown", "unknown"]);
  assert.deepEqual(keepBuilt(was, was.map(() => ({ state: "ready" }))).map((s) => s.state), Array(5).fill("ready"));
  assert.deepEqual(keepBuilt([{ state: "waiting" }], [{ state: "skipped" }]).map((s) => s.state), ["skipped"]);
});

test("something you already had is never counted as built here", () => {
  const ready = { ...photos, can_remove: true, note: "" };
  const card = { action: photos.action, resource: photos.name, status: "exists_owned" };
  assert.deepEqual(mergeStanding([ready], { standing: [], results: [card] }), []);
  // One we remember from before a restart is ours, whatever the server finds now.
  assert.equal(mergeStanding([{ ...photos, can_remove: false }], { standing: [], results: [card] }).length, 1);
  assert.equal(mergeStanding([ready], { standing: [], results: [{ ...card, status: "created" }] }).length, 1);
});

test("a build that is under way is remembered by name only, apart from the list", () => {
  const box = store();
  const plan = [
    { action: "storage.create_bucket", label: "Files", name: "demo-photos", console_url: URL, why: "PLANTED", secrets: ["PLANTED"] },
    { action: "storage.delete_bucket", label: "Files", name: "demo-old", removes: true },
    { action: "iam.grant_resource_role", label: "Access", name: "bucket:demo-photos" },
  ];
  saveTrying(hoped(plan), box);
  assert.doesNotMatch([...box.data.values()].join(), /PLANTED/);
  assert.deepEqual(load(box), []);
  const [only, ...more] = loadTrying(box);
  assert.deepEqual([only.name, only.left, only.console_url, only.can_remove, more.length], ["demo-photos", "unsure", URL, false, 0]);
  saveTrying([], box);
  assert.equal(box.data.size, 0);
});

test("a page that is loaded again has the same name once, and nothing stays behind", () => {
  const box = store();
  passOn("0123456789abcdef01234567", box);
  assert.equal(takeOver(box), "0123456789abcdef01234567");
  assert.equal(takeOver(box), "");
  box.setItem("tab", "made up");
  assert.equal(takeOver(box), "");
});
