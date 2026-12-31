// "I checked, it's gone": the button on a piece nobody was sure of.
import test from "node:test";
import assert from "node:assert/strict";
import { afterChecked, afterCleanup, mergeStanding } from "../assets/money.js";
import { createApi } from "../assets/api.js";
import { createKeys } from "../assets/keys.js";

const pieces = [{ id: "1", name: "a", note: "Still here" }, { id: "2", name: "b", note: "Not sure" }];

test("only the piece the user checked leaves the list, and the others keep their words", () => {
  assert.deepEqual(afterChecked(pieces, { results: [{ id: "2", status: "gone" }], standing: [{ id: "1" }] }), [pieces[0]]);
});

test("a piece Google still shows stays, and says so in red", () => {
  const left = afterChecked(pieces, { results: [{ id: "2", status: "failed", message: "I can still see it", warning: "It can cost money" }], standing: [{ id: "1" }, { id: "2" }] });
  assert.deepEqual(left.map((p) => [p.id, p.note, p.warning]), [["1", "Still here", undefined], ["2", "I can still see it", "It can cost money"]]);
  assert.deepEqual(afterChecked(pieces, {}), pieces);
});

test("a red line from a clean-up is shown", () => {
  const [left] = afterCleanup(pieces, { results: [{ id: "1", status: "gone" }, { id: "2", status: "failed", warning: "It can cost money" }], standing: [{ id: "2", warning: "" }] });
  assert.equal(left.warning, "It can cost money");
});

test("the word names one piece and the list it was on", async () => {
  const sent = [];
  const api = createApi(createKeys(), async (path, init) => {
    sent.push([path, JSON.parse(init.body)]);
    return new Response("{}", { status: 200 });
  });
  await api.checkedGone("2", "h1");
  assert.deepEqual(sent, [["/api/cleanup/checked", { id: "2", confirm: true, list_hash: "h1" }]]);
});

test("after a restart the server no longer knows the piece, so there is no button that can't work", () => {
  const [kept] = mergeStanding([{ id: "x", name: "demo-sql", action: "cloud_sql.create_instance", can_say_gone: true }], { standing: [], results: [] });
  assert.equal(kept.can_say_gone, false);
});
