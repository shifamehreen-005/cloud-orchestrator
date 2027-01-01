import test from "node:test";
import assert from "node:assert/strict";
import { inShort, parseReply, parseSpans, plainText, pointToButton } from "../assets/format.js";

test("a question card becomes a heading, a line and a list", () => {
  assert.deepEqual(parseReply("### A few questions\n\nPlease answer:\n\n1. Which **region**?\n2. What name?"), [
    { type: "heading", spans: [{ text: "A few questions" }] },
    { type: "text", spans: [{ text: "Please answer:" }] },
    { type: "ol", items: [[{ text: "Which " }, { text: "region", bold: true }, { text: "?" }], [{ text: "What name?" }]] },
  ]);
});

test("diagrams and the old progress line are left out", () => {
  assert.deepEqual(parseReply("Progress: Planning ✓\n\n```mermaid\nflowchart LR\n```\nHi"), [{ type: "text", spans: [{ text: "Hi" }] }]);
});

test("HTML stays plain text", () => {
  assert.deepEqual(parseReply("<img src=x onerror=alert(1)>"), [{ type: "text", spans: [{ text: "<img src=x onerror=alert(1)>" }] }]);
});

test("only Google Cloud console links become links", () => {
  const url = "https://console.cloud.google.com/run";
  assert.deepEqual(parseReply(`[open](${url})`)[0].spans, [{ text: "open", href: url }]);
  assert.deepEqual(parseReply("[open](javascript:x)")[0].spans, [{ text: "open" }]);
});

test("an answer points to the yes button, not to typing yes", () => {
  const reply = "A bucket holds files.\n\nYour plan has not changed. Reply **yes** to build it.";
  assert.equal(pointToButton(reply, "yes"), "A bucket holds files.\n\nYour plan hasn't changed. Press **See the plan** to build it.");
  assert.equal(pointToButton(reply, ""), reply);
  assert.equal(pointToButton("Hi", "yes"), "Hi");
  // What was built stays the last line.
  const line = "Built in this chat: nothing yet.";
  assert.equal(pointToButton(`${reply}\n\n${line}`, "yes"), `A bucket holds files.\n\nYour plan hasn't changed. Press **See the plan** to build it.\n\n${line}`);
});

test("tables, code and command blocks are kept", () => {
  assert.deepEqual(parseReply("| Step | Cost |\n| --- | --- |\n| `a` | low |"), [
    { type: "table", rows: [[[{ text: "Step" }], [{ text: "Cost" }]], [[{ text: "a", code: true }], [{ text: "low" }]]] },
  ]);
  assert.deepEqual(parseReply("```\ngcloud x\n```"), [{ type: "code", text: "gcloud x" }]);
  assert.deepEqual(parseReply(null), []);
});

test("a price link in the cost line can be clicked", () => {
  const url = "https://cloud.google.com/compute/pricing";
  assert.deepEqual(parseSpans(`Cost: see [the price](${url}).`), [{ text: "Cost: see " }, { text: "the price", href: url }, { text: "." }]);
  assert.deepEqual(parseSpans("Turn it on at https://console.cloud.google.com/billing. Then try again."), [
    { text: "Turn it on at " },
    { text: "https://console.cloud.google.com/billing", href: "https://console.cloud.google.com/billing" },
    { text: ". Then try again." },
  ]);
});

test("no Markdown marks are left anywhere", () => {
  assert.equal(plainText("### Results\n**demo-photos** is `ready`"), "Results\ndemo-photos is ready");
  assert.equal(plainText("## **A"), "A");
  assert.equal(plainText(undefined), "");
  const messy = ["###No space", "- ### A heading in a list", "1. **open", "**a *b* c**", "| ### x | **y |", "text ### more **", "**`demo-x`** is here"];
  for (const line of messy) {
    const shown = JSON.stringify(parseReply(line));
    assert.doesNotMatch(shown, /##|\*\*|`/, line);
  }
  assert.equal(parseSpans("Pick #1 or C#")[0].text, "Pick #1 or C#");
});

test("in an old chat a plan or a result is one line, and words stay", () => {
  assert.match(inShort("### Plan\n\nReply **yes** to build it."), /^I made a plan/);
  assert.match(inShort("Done\n\n### Results (not finished)"), /^That build is over/);
  assert.equal(inShort("A bucket holds files."), "A bucket holds files.");
});

test("our own guide is the only other page a reply may link to", () => {
  const guide = "https://github.com/shifamehreen-005/cloud-orchestrator/blob/main/docs/run-it-yourself.md";
  assert.equal(parseReply(`[How](${guide}#connect-your-google-cloud)`)[0].spans[0].href, `${guide}#connect-your-google-cloud`);
  assert.equal(parseReply("[How](https://github.com/somebody/else)")[0].spans[0].href, undefined);
});
