import { el } from "./dom.js";
import { renderAnswer } from "./message-format.js";

// The transcript supplies citation identities from the completed research receipt.
// Neither a link nor an [S1] marker in ordinary model output establishes a source.
function sourceLinks(records) {
  const sources = new Map();
  for (const record of records ?? []) {
    try {
      const url = new URL(record.url);
      if (!/^S[1-8]$/.test(record.id) || url.protocol !== "https:" || url.username || url.password) continue;
      sources.set(record.id, {...record, url, number: record.id.slice(1)});
    } catch {
      // Old or incomplete records retain their original Markdown representation.
    }
  }
  return sources;
}

function linkAttrs(source) {
  return {href: source.url.href, target: "_blank", rel: "noopener noreferrer", referrerpolicy: "no-referrer"};
}

function sourceDisclosure(sources, t) {
  const hosts = [...new Set(sources.map(source => source.url.hostname))];
  const label = sources.length === 1 ? t("1 source", "מקור אחד") : t(`${sources.length} sources`, `${sources.length} מקורות`);
  return el("details", {class: "chat-sources"},
    el("summary", {}, el("span", {class: "chat-source-icon", "aria-hidden": "true"}),
      el("span", {}, label), el("span", {class: "chat-source-origins"},
        el("bdi", {dir: "ltr"}, hosts[0]), hosts.length > 1 ? el("bdi", {dir: "ltr"}, "+" + (hosts.length - 1)) : null)),
    el("ol", {class: "chat-source-list", "aria-label": t("Sources", "מקורות")},
      sources.map(source => el("li", {}, el("a", {...linkAttrs(source), class: "chat-source-card"},
        el("span", {class: "chat-source-number", "aria-hidden": "true"}, source.number),
        el("span", {class: "chat-source-description"},
          el("bdi", {class: "chat-source-domain", dir: "ltr"}, source.url.hostname),
          el("strong", {dir: "auto"}, source.title || source.url.hostname),
          source.excerpt ? el("span", {class: "chat-source-excerpt", dir: "auto"}, source.excerpt) : null))))));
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
      const label = [t(`Source ${source.number}`, `מקור ${source.number}`), source.title, source.url.hostname]
        .filter(Boolean).join(" · ");
      paragraph.append(" ", el("a", {...linkAttrs(source), class: "chat-citation", "aria-label": label, title: label}, source.number));
    }
  }
  const result = document.createDocumentFragment();
  result.append(body, sourceDisclosure([...sources.values()], t));
  return result;
}
