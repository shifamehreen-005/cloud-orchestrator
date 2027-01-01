import test from "node:test";
import assert from "node:assert/strict";
import { createBoxes, problem, strongPassword } from "../assets/secrets.js";

const PIECES = [
  { id: "s1", name: "demo-login", secrets: [{ field: "value", label: "Password or secret" }] },
  { id: "s2", name: "demo-photos", secrets: [] },
  { id: "s3", name: "demo-sql", secrets: [{ field: "root_password", label: "Main password" }] },
];

test("a made-up password is long, mixed and different every time", () => {
  const made = new Set();
  for (let i = 0; i < 300; i += 1) {
    const value = strongPassword();
    assert.match(value, /^[A-Za-z][A-Za-z0-9_-]{23}$/);
    for (const kind of [/[a-z]/, /[A-Z]/, /[0-9]/, /[_-]/]) assert.match(value, kind);
    made.add(value);
  }
  assert.equal(made.size, 300);
});

test("it comes from the browser's own secure numbers, and never from Math.random", () => {
  const real = Math.random;
  let asked = 0;
  Math.random = () => assert.fail("Math.random is not for passwords");
  try {
    strongPassword((array) => { asked += 1; return crypto.getRandomValues(array); });
  } finally {
    Math.random = real;
  }
  assert.ok(asked > 0);
});

test("every letter is as likely as the next", () => {
  const seen = new Map();
  for (let i = 0; i < 2000; i += 1) for (const letter of strongPassword().slice(1)) seen.set(letter, (seen.get(letter) || 0) + 1);
  const letters = [...seen].filter(([c]) => /[a-z]/i.test(c)).map(([, n]) => n);
  assert.ok(Math.max(...letters) < 1.4 * Math.min(...letters));
});

test("values are named by step and field, and only for this plan", () => {
  const boxes = createBoxes();
  boxes.set("s1", "value", "DummyPass-123");
  assert.equal(boxes.filled(PIECES), false);
  boxes.set("s3", "root_password", "DummyPass-456");
  boxes.set("s9", "value", "left over");
  assert.equal(boxes.filled(PIECES), true);
  assert.deepEqual(boxes.values(PIECES), { s1: { value: "DummyPass-123" }, s3: { root_password: "DummyPass-456" } });
});

test("clearing forgets everything and says if there was something", () => {
  const boxes = createBoxes();
  assert.equal(boxes.clear(), false);
  boxes.set("s1", "value", "DummyPass-123");
  assert.equal(boxes.clear(), true);
  assert.equal(boxes.get("s1", "value"), "");
  assert.equal(boxes.filled(PIECES), false);
  assert.doesNotMatch(JSON.stringify(boxes), /Dummy/);
});

test("blank is not a password, and a plan without secrets needs none", () => {
  const boxes = createBoxes();
  boxes.set("s1", "value", "   ");
  boxes.set("s3", "root_password", "x");
  assert.equal(boxes.filled(PIECES), false);
  assert.equal(boxes.filled([PIECES[1]]), true);
  assert.equal(boxes.values([PIECES[1]]), null);
});

const SQL = [{ id: "s3", secrets: [{ field: "root_password", label: "Main password", min_length: 8 }] }];

test("a password that is too short can't go with the yes", () => {
  const boxes = createBoxes();
  const type = (value) => { boxes.set("s3", "root_password", value); return [boxes.filled(SQL), problem(value, 8)]; };
  assert.deepEqual(type(""), [false, ""]); // Nothing typed yet is not a mistake.
  assert.deepEqual(type("short-7"), [false, "Use at least 8 characters."]);
  assert.deepEqual(type("long-en8"), [true, ""]);
  assert.deepEqual(type("\u{1F600}".repeat(4)), [false, "Use at least 8 characters."]); // Four characters, not eight.
  assert.deepEqual(type("DummyPass\t123"), [false, "It has a character that can't be used in a password."]);
  assert.equal(problem(strongPassword(), 8), "");
});

test("the page's own call uses crypto, so a password maker built on Math.random fails here", (t) => {
  t.mock.method(Math, "random", () => assert.fail("Math.random is not for passwords"));
  const real = crypto.getRandomValues.bind(crypto);
  let asked = 0;
  t.mock.method(crypto, "getRandomValues", (array) => { asked += array.length; return real(array); });
  const value = strongPassword();
  assert.ok(asked >= value.length, "every letter needs its own secure number");
  // The letters follow what crypto gave, and nothing else.
  crypto.getRandomValues.mock.mockImplementation((array) => array.fill(0));
  const letters = [0, 30, 50, 57];
  let i = 0;
  crypto.getRandomValues.mock.mockImplementation((array) => array.fill(letters[i++ % 4]));
  const first = strongPassword();
  i = 0;
  assert.equal(strongPassword(), first);
});

test("a new plan on screen empties the password boxes", async () => {
  const { readFile } = await import("node:fs/promises");
  const page = await readFile(new URL("../assets/build.js", import.meta.url), "utf8");
  const body = page.slice(page.indexOf("function showPlan("), page.indexOf("S.plan = snap;", page.indexOf("function showPlan(")));
  assert.match(body, /plan_id !== S\.plan\?\.plan_id[^]*emptyPasswords\(\);/);
});
