import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../assets/style.css", import.meta.url), "utf8");
const light = (hex) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a, b) => {
  const [hi, lo] = [light(a), light(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

test("the focus ring stands out on every background, at least 3 to 1", () => {
  const ring = css.match(/^:focus-visible \{ outline: 3px solid (#\w{6})/m)[1];
  for (const back of ["#ffffff", "#dcecff", "#fff0c9", "#ffe0d3", "#eef1f6", "#ffe4dc"]) assert.ok(contrast(ring, back) >= 3, back);
  const onDark = css.match(/^\.keys :focus-visible \{ outline-color: (#\w{6})/m)[1];
  assert.ok(contrast(onDark, "#14213d") >= 3);
});
