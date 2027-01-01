import test from "node:test";
import assert from "node:assert/strict";
import { createApi, friendlyError } from "../assets/api.js";
import { createKeys } from "../assets/keys.js";
import { NO_BILLING } from "../assets/money.js";

const KEY = "PLANTED-gemini-value";
const reply = (status, body) => ({ ok: status < 400, status, json: async () => { if (body === undefined) throw new Error("x"); return body; } });

function setup(...answers) {
  const calls = [];
  const keys = createKeys(() => 0);
  keys.setGemini(KEY);
  const api = createApi(keys, async (url, init) => { calls.push({ url, init }); const a = answers.shift(); if (a instanceof Error) throw a; return a; });
  return { api, calls, keys };
}

test("the key travels in a header, never in the URL or body", async () => {
  const { api, calls } = setup(reply(200, { reply: "hi" }));
  await api.chat("hello");
  assert.equal(calls[0].init.headers["X-Gemini-Key"], KEY);
  assert.doesNotMatch(calls[0].url + calls[0].init.body, /PLANTED/);
});

test("a missing route is null, not a crash", async () => {
  const { api } = setup(reply(404, { detail: "Not Found" }), reply(404), reply(405));
  assert.equal(await api.config(), null);
  assert.equal(await api.checkKey(), null);
  assert.equal(await api.cleanup(["1"]), null);
});

test("errors become plain words with no key in them", async () => {
  const { api } = setup(reply(401, { error: { code: "bad_key", message: `Key ${KEY} is wrong.` } }), new Error(`net ${KEY}`), reply(500));
  await assert.rejects(api.chat("x"), (e) => e.code === "bad_key" && !/PLANTED/.test(e.message));
  await assert.rejects(api.chat("x"), (e) => e.code === "offline" && !/PLANTED/.test(e.message));
  await assert.rejects(api.chat("x"), (e) => e.message.length > 10);
});

test("a server saying session_gone with 404 is an error, not a missing route", async () => {
  const { api } = setup(reply(404, { error: { code: "session_gone", message: "Gone." } }));
  await assert.rejects(api.cleanup(["1"]), { code: "session_gone" });
});

test("cleanup sends confirm and the mark of the list on screen", async () => {
  const { api, calls } = setup(reply(200, { results: [] }));
  await api.cleanup(["1", "2"], "abc");
  assert.deepEqual(JSON.parse(calls[0].init.body), { ids: ["1", "2"], confirm: true, list_hash: "abc" });
});

test("switched-off billing uses the agreed's words and link", () => {
  assert.deepEqual(friendlyError("no_billing", "whatever"), NO_BILLING);
  assert.equal(friendlyError("odd", "Server words.").text, "Server words.");
});

test("ending the session survives the tab closing", () => {
  const { api, calls } = setup(reply(200, {}));
  api.end();
  assert.equal(calls[0].url, "/api/session/end");
  assert.equal(calls[0].init.keepalive, true);
});

test("each page names itself, so closing one does not end the chat of the others", async () => {
  const { api, calls } = setup(reply(200, {}), reply(200, {}));
  await api.start();
  api.end();
  const [first, last] = calls.map((call) => call.init.headers["X-Tab"]);
  assert.match(first, /^[\w-]{16,40}$/);
  assert.equal(last, first);
  globalThis.sessionStorage?.removeItem?.("tab"); // Only a reload hands its name on.
  const other = (await import("../assets/api.js?another-page")).createApi(createKeys(() => 0), async (url, init) => { calls.push({ url, init }); return reply(200, {}); });
  await other.start();
  assert.notEqual(calls[2].init.headers["X-Tab"], first);
  assert.equal(calls[1].init.headers["X-Gemini-Key"], undefined); // Leaving needs no key.
});

test("the yes says which plan it is for, in fields of its own", async () => {
  const { api, calls } = setup(reply(200, {}), reply(200, {}));
  await api.chat("yes", { plan_id: "abc", plan_hash: "123", agree_text: "yes" });
  assert.deepEqual(JSON.parse(calls[0].init.body), { message: "yes", plan_id: "abc", plan_hash: "123" });
  await api.chat("a place for photos");
  assert.deepEqual(JSON.parse(calls[1].init.body), { message: "a place for photos" });
});

test("a message with a key in it is never sent", async () => {
  const { api, calls } = setup();
  for (const text of [`use ${KEY}`, `use ${KEY.slice(0, 9)}\n${KEY.slice(9)}`, "AI" + "zaSy" + "Dummy0".repeat(5), "ya" + "29." + "a0Dummy-".repeat(4)]) {
    await assert.rejects(api.chat(text), (e) => e.code === "key_in_message" && e.message === "That looks like a key. Keys go on the Connect step.");
  }
  assert.equal(calls.length, 0);
});

test("passwords go in their own field, next to the plan they are for, and only with a yes", async () => {
  const sent = [];
  const api = createApi(createKeys(), async (path, init) => {
    sent.push([path, JSON.parse(init.body)]);
    return new Response("{}", { status: 200 });
  });
  const plan = { plan_id: "p1", plan_hash: "h1" };
  await api.chat("yes", plan, { s1: { value: "DummyPass-123" } });
  await api.chat("hello", null, { s1: { value: "DummyPass-123" } });
  assert.deepEqual(sent, [
    ["/api/chat", { message: "yes", plan_id: "p1", plan_hash: "h1", secrets: { s1: { value: "DummyPass-123" } } }],
    ["/api/chat", { message: "hello" }],
  ]);
});
