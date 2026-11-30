export function el(tag, attrs = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (value !== false && value != null)
      element.setAttribute(name, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child != null && child !== false) element.append(child);
  }
  return element;
}
export const panel = (title, ...children) =>
  el("section", { class: "panel" }, el("h2", {}, title), ...children);
export const field = (label, element) => el("label", {}, label, element);
export const button = (label, fn, style = "") =>
  el("button", { type: "button", class: style, onclick: fn }, label);
export const actions = (...children) =>
  el("div", { class: "actions" }, children);
export const facts = (entries) =>
  el(
    "dl",
    { class: "facts" },
    entries.map(([k, v]) => [el("dt", {}, k), el("dd", {}, String(v ?? "—"))]),
  );
