// Turns the planner's small bit of Markdown into plain data. The page builds
// elements from it with textContent, so nothing in a reply can run as HTML.
import { safeGoogleUrl } from "./money.js";

const INLINE = /\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)|(https:\/\/(?:console\.)?cloud\.google\.com\/[^\s<>()"'`]*[^\s<>()"'`.,;:!?])/g;

/** Text without Markdown marks, for the places that show one plain line. */
export const plainText = (text) => String(text ?? "").replace(/^\s*#{1,6}\s+/gm, "").replace(/#{2,6}\s*|\*\*|`/g, "");
// Marks that were never closed, or sit where no heading can be.
const tidy = (text) => text.replace(/#{2,6}\s*|\*\*|`/g, "");

export function parseSpans(line) {
  const spans = [];
  const plain = (text) => { if (tidy(text)) spans.push({ text: tidy(text) }); };
  let at = 0;
  for (const m of line.matchAll(INLINE)) {
    if (m.index > at) plain(line.slice(at, m.index));
    if (m[1]) spans.push({ text: tidy(m[1]), bold: true });
    else if (m[2]) spans.push({ text: m[2], code: true });
    else if (m[5]) spans.push({ text: m[5], href: m[5] });
    else {
      const href = safeGoogleUrl(m[4]);
      spans.push(href ? { text: tidy(m[3]), href } : { text: tidy(m[3]) });
    }
    at = m.index + m[0].length;
  }
  if (at < line.length) plain(line.slice(at));
  return spans;
}

/** The chat says how to type a yes. On this page only the button sends one. */
export function pointToButton(reply, agreeText) {
  // In place, so the line about what was built stays last.
  return String(reply ?? "").split("\n\n")
    .map((part) => (agreeText && part.includes(`**${agreeText}**`) ? "Your plan hasn't changed. Press **See the plan** to build it." : part))
    .filter((part, i, all) => part !== all[i - 1])
    .join("\n\n");
}

/** In an old chat a whole plan or result would say again what the other steps show, and sound as if it were new. */
export function inShort(reply) {
  const text = String(reply ?? "");
  if (/^### Results/m.test(text)) return "That build is over. Your cloud shows how it ended.";
  return /^### Plan/m.test(text) ? "I made a plan. You can still ask me to change it." : text;
}

export function parseReply(text) {
  const blocks = [];
  const lines = String(text ?? "").split(/\r?\n/);
  const last = () => blocks[blocks.length - 1];
  const addTo = (type, key, value) => {
    if (last()?.type !== type) blocks.push({ type, [key]: [] });
    last()[key].push(value);
  };
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].trim();
    if (line.startsWith("```")) {
      const body = [];
      for (i += 1; i < lines.length && !lines[i].trim().startsWith("```"); i += 1) body.push(lines[i]);
      if (!/^```mermaid/i.test(line)) blocks.push({ type: "code", text: body.join("\n") });
      continue;
    }
    if (!line || /^Progress: /.test(line) || /^\|[\s|:-]+\|$/.test(line)) continue;
    const heading = line.match(/^(?:#\s+|#{2,6}\s*)(.*)$/);
    const numbered = line.match(/^\d+[.)]\s+(.*)$/);
    const bullet = line.match(/^[-*•]\s+(.*)$/);
    if (heading) blocks.push({ type: "heading", spans: parseSpans(heading[1]) });
    else if (numbered) addTo("ol", "items", parseSpans(numbered[1]));
    else if (bullet) addTo("ul", "items", parseSpans(bullet[1]));
    else if (/^\|.*\|$/.test(line)) addTo("table", "rows", line.slice(1, -1).split("|").map((c) => parseSpans(c.trim())));
    else blocks.push({ type: "text", spans: parseSpans(line) });
  }
  return blocks;
}
