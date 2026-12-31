import test from "node:test";
import assert from "node:assert/strict";
import { IDLE_MS, createKeys } from "../assets/keys.js";

const KEY = "PLANTED-gemini-value";
const TOKEN = "PLANTED-token-value";

test("keys go out as headers and nowhere else", () => {
  const keys = createKeys(() => 0);
  keys.setGemini(` ${KEY} `);
  keys.setGcp(TOKEN);
  keys.setProject("demo");
  assert.deepEqual(keys.headers(), { "X-Gemini-Key": KEY, "X-Gcp-Token": TOKEN, "X-Gcp-Project": "demo" });
  assert.doesNotMatch(JSON.stringify(keys), /PLANTED/);
  assert.doesNotMatch(String(Object.values(keys)), /PLANTED/);
});

test("remove, disconnect and clear forget the value", () => {
  const keys = createKeys(() => 0);
  keys.setGemini(KEY);
  keys.setGcp(TOKEN);
  keys.setProject("demo");
  keys.dropGcp();
  assert.deepEqual(keys.headers(), { "X-Gemini-Key": KEY });
  keys.dropGemini();
  assert.deepEqual(keys.headers(), {});
  keys.setGemini(KEY);
  keys.clear();
  assert.equal(keys.hasGemini(), false);
});

test("keys are erased after 30 idle minutes, and use resets the clock", () => {
  let now = 0;
  const keys = createKeys(() => now);
  keys.setGemini(KEY);
  now = IDLE_MS - 1;
  assert.equal(keys.expireIfIdle(), false);
  keys.touch();
  now += IDLE_MS - 1;
  assert.equal(keys.hasGemini(), true);
  now += 1;
  assert.deepEqual(keys.headers(), {});
  assert.equal(keys.hasGemini(), false);
  assert.equal(IDLE_MS, 30 * 60 * 1000);
});

test("activity after the limit cannot bring an old key back", () => {
  let now = 0;
  const keys = createKeys(() => now);
  keys.setGemini(KEY);
  now = IDLE_MS + 5;
  keys.touch();
  assert.equal(keys.hasGemini(), false);
});

test("a key is taken out of any text shown", () => {
  const keys = createKeys(() => 0);
  keys.setGemini(KEY);
  keys.setGcp(TOKEN);
  assert.equal(keys.scrub(`bad ${KEY} and ${TOKEN}`), "bad *** and ***");
});

test("a value that cannot be a header is refused", () => {
  const keys = createKeys(() => 0);
  for (const bad of ["", "   ", "two words", "line\nbreak", "caf\u00e9"]) assert.equal(keys.setGemini(bad), false);
  assert.equal(keys.hasGemini(), false);
});

test("a key is spotted in a message, whoever it belongs to", () => {
  const keys = createKeys(() => 0);
  assert.equal(keys.isIn("a place for photos"), false);
  assert.equal(keys.isIn("AI" + "zaSy" + "Dummy0".repeat(5)), true);
  assert.equal(keys.isIn("gh" + "p_" + "Dummy0".repeat(6)), true);
  assert.equal(keys.isIn(`my ${KEY}`), false);
  keys.setGemini(KEY);
  keys.setGcp(TOKEN);
  assert.equal(keys.isIn(`my ${KEY}`), true);
  assert.equal(keys.isIn(`my ${TOKEN.slice(0, 8)} \n ${TOKEN.slice(8)}`), true);
  assert.equal(keys.isIn("a place for photos"), false);
});

test("being idle is known even when no key was submitted", () => {
  let now = 0;
  const keys = createKeys(() => now);
  assert.equal(keys.isIdle(), false);
  now = IDLE_MS;
  assert.equal(keys.isIdle(), true);
  keys.touch();
  assert.equal(keys.isIdle(), false);
});

test("a key that was broken up, or stuck to a word, is still a key", () => {
  const google = `${"AI"}zaSy${"Dummy0".repeat(5)}`;
  const amazon = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"; // The example from Amazon's own docs.
  for (const text of [`${google.slice(0, 12)} ${google.slice(12)}`, `${google.slice(0, 12)}\n${google.slice(12)}`, `${google.slice(0, 12)}\u200b${google.slice(12)}`, `mykey${google}`, `here ${amazon}`]) {
    assert.equal(createKeys().isIn(text), true, text);
  }
  assert.equal(createKeys().isIn("photos for my club, with 3 Lists And A Page"), false);
});
