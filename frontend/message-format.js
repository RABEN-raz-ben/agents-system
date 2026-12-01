// Render model output as a small allowlist of DOM elements. Neither Markdown
// HTML nor the highlighter's HTML string enters the document.
import { el } from "./dom.js";
import { Lexer, highlighter } from "./vendor/message-grammar.js";

const names = {
  js: "JavaScript",
  javascript: "JavaScript",
  jsx: "JSX",
  ts: "TypeScript",
  typescript: "TypeScript",
  tsx: "TSX",
  py: "Python",
  python: "Python",
  cs: "C#",
  csharp: "C#",
  cpp: "C++",
  "c++": "C++",
  c: "C",
  css: "CSS",
  html: "HTML",
  xml: "XML",
  json: "JSON",
  sh: "Shell",
  bash: "Bash",
  yaml: "YAML",
  yml: "YAML",
  sql: "SQL",
  go: "Go",
  java: "Java",
  php: "PHP",
  kotlin: "Kotlin",
  ruby: "Ruby",
  rust: "Rust",
  swift: "Swift",
  diff: "Diff",
};
const inlineTags = { strong: "strong", em: "em", del: "del" };
const entityValues = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: "\u00a0",
};
function prose(text) {
  return text.replace(
    /&(amp|lt|gt|quot|apos|nbsp|#\d{1,7}|#x[\da-f]{1,6});/gi,
    (whole, key) => {
      if (Object.hasOwn(entityValues, key)) return entityValues[key];
      if (key[0] !== "#") return whole;
      const value =
        key[1].toLowerCase() === "x"
          ? parseInt(key.slice(2), 16)
          : Number(key.slice(1));
      return value > 0 && value <= 0x10ffff
        ? String.fromCodePoint(value)
        : whole;
    },
  );
}

// Isolate RTL names so adjacent assignment operators and array elements retain
// their source order. A DOM boundary leaves selected and copied bytes intact.
function codeText(value) {
  const rtl =
    /[\p{Script=Hebrew}\p{Script=Arabic}][\p{Script=Hebrew}\p{Script=Arabic}\p{M}\p{Nd}_]*(?:[ \t]+[\p{Script=Hebrew}\p{Script=Arabic}][\p{Script=Hebrew}\p{Script=Arabic}\p{M}\p{Nd}_]*)*/gu;
  let match = rtl.exec(value);
  if (!match) return value;
  const part = document.createDocumentFragment();
  let last = 0;
  while (match) {
    part.append(
      value.slice(last, match.index),
      el("bdi", { dir: "rtl" }, match[0]),
    );
    last = rtl.lastIndex;
    match = rtl.exec(value);
  }
  part.append(value.slice(last));
  return part;
}

function coloredSource(source, language) {
  if (!language || !highlighter.getLanguage(language) || source.length > 32000)
    return codeText(source);
  // This token tree belongs to the pinned highlight.js build. Validate that the
  // rendered text exactly equals the source before replacing plain text.
  const tree = highlighter.highlight(source, { language, ignoreIllegals: true })
    ._emitter.rootNode;
  function tokens(node) {
    if (typeof node === "string") return codeText(node);
    const span = node.scope
      ? el("span", { class: "syntax-" + node.scope.split(".")[0] })
      : document.createDocumentFragment();
    for (const child of node.children) span.append(tokens(child));
    return span;
  }
  const result = tokens(tree);
  return result.textContent === source ? result : codeText(source);
}

export async function copyText(source, owner) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(source);
      return true;
    } catch {
      /* Try the local selection API. */
    }
  }
  const field = el("textarea", {
    class: "copy-buffer",
    "aria-hidden": "true",
    tabindex: -1,
  });
  field.value = source;
  document.body.append(field);
  try {
    field.select();
    return document.execCommand("copy");
  } finally {
    field.remove();
    owner.focus({ preventScroll: true });
  }
}

function codeBlock(token, t) {
  const source = token.text;
  const label = (token.lang ?? "").trim().split(/\s+/, 1)[0].slice(0, 40);
  const language = label.toLowerCase();
  const name = Object.hasOwn(names, language)
    ? names[language]
    : label || t("Code", "קוד");
  const code = el("code", { dir: "ltr" });
  try {
    code.append(coloredSource(source, language));
  } catch {
    code.replaceChildren(codeText(source));
  }
  const copyLabel = t("Copy code", "העתקת קוד");
  const copyTextLabel = el("span", { "aria-live": "polite" }, copyLabel);
  let feedback;
  const copy = el(
    "button",
    {
      type: "button",
      class: "copy-code",
      onclick: async () => {
        clearTimeout(feedback);
        let success = false;
        try {
          success = await copyText(source, copy);
        } catch {
          /* Offer selection for manual copying. */
        }
        if (!success) {
          const selection = window.getSelection();
          const range = document.createRange();
          range.selectNodeContents(code);
          selection?.removeAllRanges();
          selection?.addRange(range);
        }
        copyTextLabel.textContent = success
          ? t("Copied", "הועתק")
          : t("Code selected", "הקוד סומן");
        copy.classList.toggle("did-copy", success);
        feedback = setTimeout(() => {
          copyTextLabel.textContent = copyLabel;
          copy.classList.remove("did-copy");
        }, 2200);
      },
    },
    el("i", { class: "copy-icon", "aria-hidden": "true" }),
    copyTextLabel,
  );
  return el(
    "div",
    { class: "code-block" },
    el(
      "div",
      { class: "code-toolbar", dir: "ltr" },
      el("span", { class: "code-language", dir: "auto" }, name),
      copy,
    ),
    el(
      "pre",
      { dir: "ltr", translate: "no", tabindex: 0, "aria-label": name },
      code,
    ),
  );
}

function renderTokens(tokens, t, depth = 0) {
  const output = document.createDocumentFragment();
  for (const token of tokens ?? []) {
    if (depth >= 36) {
      output.append(token.raw);
      continue;
    }
    const children = () => renderTokens(token.tokens, t, depth + 1);
    let node;
    switch (token.type) {
      case "space":
        continue;
      case "code":
        node = codeBlock(token, t);
        break;
      case "codespan":
        node = el(
          "code",
          { class: "inline-code", dir: "ltr", translate: "no" },
          token.text,
        );
        break;
      case "strong":
      case "em":
      case "del":
        node = el(inlineTags[token.type], {}, children());
        break;
      case "paragraph":
        node = el("p", { dir: "auto" }, children());
        break;
      case "heading":
        node = el(
          "h" + Math.min(6, token.depth + 1),
          { dir: "auto" },
          children(),
        );
        break;
      case "hr":
      case "br":
        node = el(token.type);
        break;
      case "blockquote":
        node = el("blockquote", { dir: "auto" }, children());
        break;
      case "list":
        node = el(
          token.ordered ? "ol" : "ul",
          token.ordered && token.start !== 1 ? { start: token.start } : {},
        );
        for (const item of token.items)
          node.append(
            el("li", { dir: "auto" }, renderTokens(item.tokens, t, depth + 1)),
          );
        break;
      case "table": {
        const row = (cells, tag) =>
          el(
            "tr",
            {},
            cells.map((cell) =>
              el(tag, { dir: "auto" }, renderTokens(cell.tokens, t, depth + 1)),
            ),
          );
        node = el(
          "div",
          { class: "reply-table" },
          el(
            "table",
            {},
            el("thead", {}, row(token.header, "th")),
            el(
              "tbody",
              {},
              token.rows.map((cells) => row(cells, "td")),
            ),
          ),
        );
        break;
      }
      case "link": {
        node = children();
        try {
          const url = new URL(prose(token.href));
          if (
            ["http:", "https:"].includes(url.protocol) &&
            !url.username &&
            !url.password
          )
            node = el(
              "a",
              {
                href: url.href,
                target: "_blank",
                rel: "noopener noreferrer",
                referrerpolicy: "no-referrer",
              },
              node,
            );
        } catch {
          /* Display the label of unsupported links. */
        }
        break;
      }
      case "image":
        node = token.text || token.raw;
        break;
      case "escape":
        node = token.text;
        break;
      case "text":
        node = token.tokens ? children() : prose(token.text);
        break;
      default:
        node = token.raw; // Includes raw HTML, displayed verbatim as text.
    }
    output.append(node);
  }
  return output;
}

export function renderAnswer(source, t) {
  const region = el("div", {
    class: "message-text reply-markdown",
    dir: "auto",
  });
  try {
    if (source.length <= 131072) {
      region.append(renderTokens(Lexer.lex(source, { gfm: true }), t));
      return region;
    }
  } catch {
    /* Preserve the original reply if formatting fails. */
  }
  region.classList.add("unformatted");
  region.textContent = source;
  return region;
}
