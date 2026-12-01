import { el } from "./dom.js";

// Native disclosure keeps draft fields mounted while the user inspects a list.
export function toolAction(label, ...content) {
  return el("details", { class: "tool-action" },
    el("summary", {}, label),
    ...content,
  );
}

export function toolOptions(label, ...fields) {
  return el("details", { class: "tool-options" },
    el("summary", {}, label),
    el("div", { class: "form" }, ...fields));
}
