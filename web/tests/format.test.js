import test from "node:test";
import assert from "node:assert/strict";
import { parseReply } from "../assets/format.js";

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

test("tables, code and command blocks are kept", () => {
  assert.deepEqual(parseReply("| Step | Cost |\n| --- | --- |\n| `a` | low |"), [
    { type: "table", rows: [[[{ text: "Step" }], [{ text: "Cost" }]], [[{ text: "a", code: true }], [{ text: "low" }]]] },
  ]);
  assert.deepEqual(parseReply("```\ngcloud x\n```"), [{ type: "code", text: "gcloud x" }]);
  assert.deepEqual(parseReply(null), []);
});
