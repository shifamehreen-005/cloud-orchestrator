// The Tests page. Everything it says comes from results.json.
import { h } from "./dom.js";

export async function mountInto(picks, result, summary) {
  const response = await fetch("/assets/results.json");
  if (!response.ok) throw new Error("results");
  const data = await response.json();
  const buttons = data.parts.map((part, i) => h("button", { type: "button", onclick: () => show(i) }, part.name));
  const show = (at) => {
    const part = data.parts[at];
    buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(i === at)));
    result.replaceChildren(
      h("div", { class: "head" }, h("h2", null, part.name), h("span", { class: /tests?$/.test(part.tag) ? "chip good" : "chip" }, part.tag)),
      h("h3", null, "How we tested it"), h("p", null, part.how),
      h("h3", null, "What happened"), h("p", null, part.what),
      h("h3", null, "Not proved yet"), h("p", null, part.gap),
    );
  };
  picks.replaceChildren(...buttons);
  summary.textContent = data.summary;
  show(0);
}

export function mount() {
  const get = (id) => document.getElementById(id);
  mountInto(get("picks"), get("result"), get("summary")).catch(() => {
    get("result")?.replaceChildren(h("p", null, "We couldn't load the results. Reload the page to try again."));
  });
}
