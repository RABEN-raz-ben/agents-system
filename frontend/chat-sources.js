import { el } from "./dom.js";
import { renderAnswer } from "./message-format.js";

let previewId = 0;

// The transcript supplies citation identities from the completed research receipt.
// Neither a link nor an [S1] marker in ordinary model output establishes a source.
function sourceLinks(records) {
  const sources = new Map();
  for (const record of records ?? []) {
    try {
      const url = new URL(record.url);
      if (!/^S[1-8]$/.test(record.id) || url.protocol !== "https:" || url.username || url.password) continue;
      sources.set(record.id, {...record, url, number: record.id.slice(1), quotes: []});
    } catch {
      // Old or incomplete records retain their original Markdown representation.
    }
  }
  return sources;
}

function linkAttrs(source) {
  return {href: source.url.href, target: "_blank", rel: "noopener noreferrer", referrerpolicy: "no-referrer"};
}

function sourceLabel(source, t) {
  return [t(`Source ${source.number}`, `מקור ${source.number}`), source.title, source.url.hostname]
    .filter(Boolean).join(" · ");
}

function sourceCard(source, t) {
  const host = source.url.hostname;
  const hasTitle = source.title && source.title !== host;
  const link = el("a", {...linkAttrs(source), class: "chat-source-card", "aria-label": sourceLabel(source, t)},
    el("span", {class: "chat-source-number", "aria-hidden": "true"}, source.number),
    el("span", {class: "chat-source-description"},
      el("strong", {dir: hasTitle ? "auto" : "ltr"}, hasTitle ? source.title : host),
      hasTitle ? el("bdi", {class: "chat-source-domain", dir: "ltr"}, host) : null),
    el("span", {class: "chat-source-outbound", "aria-hidden": "true"}));
  if (!source.quotes.length && !source.excerpt) return el("li", {}, link);

  const preview = el("div", {class: "chat-source-preview", id: `chat-source-preview-${++previewId}`},
    source.quotes.length ? source.quotes : el("p", {dir: "auto"}, source.excerpt));
  const label = t(`Preview source ${source.number}`, `תצוגה מקדימה למקור ${source.number}`);
  const toggle = el("button", {type: "button", class: "chat-source-preview-toggle",
    title: label, "aria-label": `${label} · ${source.url.hostname}`, "aria-expanded": false, "aria-controls": preview.id,
    onclick: () => {
      const open = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", String(!open));
    }});
  return el("li", {}, link, toggle, preview);
}

function sourceDisclosure(sources, unassigned, retrieval, t) {
  const hosts = [...new Set(sources.map(source => source.url.hostname))];
  const label = sources.length === 1 ? t("1 source", "מקור אחד") : t(`${sources.length} sources`, `${sources.length} מקורות`);
  return el("details", {class: "chat-sources", dir: document.documentElement.dir || "ltr"},
    el("summary", {}, el("span", {class: "chat-source-icon", "aria-hidden": "true"}),
      el("span", {class: "chat-source-heading"},
        el("strong", {}, label),
        el("span", {class: "chat-source-origins"},
          el("bdi", {dir: "ltr"}, hosts[0]), hosts.length > 1 ? el("bdi", {dir: "ltr"}, "+" + (hosts.length - 1)) : null))),
    el("ol", {class: "chat-source-list", "aria-label": t("Sources", "מקורות")},
      sources.map(source => sourceCard(source, t))),
    unassigned.length ? el("details", {class: "chat-source-unassigned"},
      el("summary", {}, t("Additional excerpts", "קטעים נוספים")), unassigned) : null,
    retrieval);
}

export function renderChatAnswer(content, records, t) {
  const body = renderAnswer(content, t);
  if (!records?.length) return body;
  const sources = sourceLinks(records);
  const list = body.lastElementChild;
  const heading = list?.previousElementSibling;
  // Replace only the generated footer whose links match the stored receipt, in order.
  if (sources.size !== records.length || list?.tagName !== "UL" ||
      !["מקורות", "Sources"].includes(heading?.textContent) || list.children.length !== sources.size ||
      !records.every((source, i) => list.children[i].querySelector("a")?.href === sources.get(source.id)?.url.href)) return body;
  const retrieval = heading.previousElementSibling;
  heading.remove();
  list.remove();
  for (const paragraph of body.querySelectorAll("p")) {
    paragraph.normalize();
    const tail = paragraph.lastChild;
    const match = tail?.nodeType === Node.TEXT_NODE && /(?: \[S[1-8]\])+$/.exec(tail.data);
    if (!match) continue;
    const cited = [...match[0].matchAll(/S[1-8]/g)].map(([id]) => sources.get(id));
    if (cited.some(source => !source)) continue;
    tail.deleteData(match.index, match[0].length);
    for (const source of cited) {
      const label = sourceLabel(source, t);
      paragraph.append(" ", el("a", {...linkAttrs(source), class: "chat-citation",
        "data-source-id": source.id, "aria-label": label, title: label}, source.number));
    }
  }
  // With a matched research receipt, top-level quotes are generated source
  // excerpts. Keep the answer, including supported findings and caveats, visible.
  const unassigned = [];
  for (const quote of [...body.children].filter(node => node.tagName === "BLOCKQUOTE")) {
    const ids = new Set([...quote.querySelectorAll(".chat-citation")].map(link => link.dataset.sourceId));
    quote.remove();
    if (!ids.size) unassigned.push(quote);
    for (const id of ids) sources.get(id).quotes.push(ids.size === 1 ? quote : quote.cloneNode(true));
  }
  const excerptLabel = [...body.children].find(node =>
    node.tagName === "P" && ["קטעים מהמקורות", "Source excerpts"].includes(node.textContent));
  excerptLabel?.remove();
  const retrievalNote = retrieval?.tagName === "P" &&
    /^(?:המקורות נבדקו לאחרונה ב־|Most recent source retrieval: )\d{4}-\d{2}-\d{2} \(UTC\)\.$/.test(retrieval.textContent)
      ? retrieval : null;
  if (retrievalNote) retrievalNote.classList.add("chat-source-retrieval");
  body.append(sourceDisclosure([...sources.values()], unassigned, retrievalNote, t));
  return body;
}
