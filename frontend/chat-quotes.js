import { el } from "./dom.js";

const quoteLimit = 4000;

// Keep the browser's selection and copy behavior. Only an explicit reply action
// moves text into the draft.
export function selectionReply(scroller, signal, t, attach, notify) {
  const action = el("button", { type: "button", class: "chat-quote-action", hidden: true },
    el("span", { "aria-hidden": "true" }, "↩"), t("Reply to selection", "תגובה לקטע"));
  document.body.append(action);
  let selected = "";

  function hide() {
    action.hidden = true;
    selected = "";
  }
  function position() {
    const selection = window.getSelection();
    if (!selection || selection.rangeCount !== 1 || selection.isCollapsed) {
      if (document.activeElement !== action) hide();
      return;
    }
    const range = selection.getRangeAt(0);
    const ancestor = range.commonAncestorContainer;
    const element = ancestor.nodeType === Node.ELEMENT_NODE ? ancestor : ancestor.parentElement;
    const answer = element?.closest(".assistant-message .reply-markdown");
    if (!answer || !scroller.contains(answer) || element.closest(".code-toolbar")) return hide();
    const text = selection.toString();
    if (!text.trim()) return hide();

    const bounds = range.getBoundingClientRect();
    const pane = scroller.getBoundingClientRect();
    const viewport = window.visualViewport;
    const top = Math.max(pane.top, viewport?.offsetTop ?? 0);
    const bottom = Math.min(pane.bottom, viewport ? viewport.offsetTop + viewport.height : innerHeight);
    const left = Math.max(pane.left, viewport?.offsetLeft ?? 0);
    const right = Math.min(pane.right, viewport ? viewport.offsetLeft + viewport.width : innerWidth);
    if (bounds.bottom <= top || bounds.top >= bottom || bounds.right <= left || bounds.left >= right) return hide();
    selected = text;
    action.hidden = false;
    const { width, height } = action.getBoundingClientRect();
    const x = (Math.max(left, bounds.left) + Math.min(right, bounds.right) - width) / 2;
    const above = bounds.top - height - 6;
    const below = bounds.bottom + 6;
    const preferBelow = matchMedia("(pointer: coarse)").matches;
    const y = (preferBelow && below + height <= bottom) || above < top ? below : above;
    action.style.left = Math.max(left + 4, Math.min(x, right - width - 4)) + "px";
    action.style.top = Math.max(top, Math.min(y, bottom - height)) + "px";
  }
  action.addEventListener("pointerdown", event => event.preventDefault());
  action.addEventListener("click", () => {
    if (!selected) return;
    if (Array.from(selected).length > quoteLimit) {
      notify(t("Select up to 4,000 characters to quote.", "אפשר לצטט עד 4,000 תווים. סמנו קטע קצר יותר."));
      return;
    }
    const quote = selected;
    hide();
    window.getSelection()?.removeAllRanges();
    attach(quote);
  });
  document.addEventListener("selectionchange", position, { signal });
  document.addEventListener("keydown", event => {
    if (action.hidden) return;
    if (event.key === "Escape") {
      hide();
    } else if (event.key === "Tab" && !event.shiftKey && document.activeElement !== action &&
        (document.activeElement === document.body || scroller.contains(document.activeElement))) {
      event.preventDefault();
      action.focus({ preventScroll: true });
    }
  }, { signal });
  scroller.addEventListener("scroll", position, { capture: true, passive: true, signal });
  window.addEventListener("resize", position, { signal });
  window.visualViewport?.addEventListener("resize", position, { signal });
  window.visualViewport?.addEventListener("scroll", position, { signal });
  signal.addEventListener("abort", () => action.remove(), { once: true });
}

export function quotedPassage(text, t) {
  return el("blockquote", { class: "message-quote" },
    el("span", { class: "chat-quote-label" }, t("Quoting Relay", "ציטוט מתוך התשובה")),
    el("span", { class: "chat-quote-text", dir: "auto" }, text));
}

export function replyCards(replies, draft, t, notify, changed) {
  const list = el("div", {class:"chat-reply-list", role:"group",
    "aria-label":t("Replies to passages", "תגובות לקטעים")});
  const cards = new Map();
  const generalPlaceholder = draft.placeholder;
  let nextId = 0;

  function makeCard(reply) {
    const passage = quotedPassage(reply.quote, t);
    passage.id = "reply-passage-" + ++nextId;
    const comment = el("textarea", {class:"chat-quote-comment", dir:"auto", rows:1, maxlength:4000,
      placeholder:t("Your reply to this passage…", "התגובה שלך לקטע…"),
      "aria-label":t("Your reply to this passage", "התגובה שלך לקטע"),
      "aria-describedby":passage.id});
    comment.value = reply.comment;
    comment.addEventListener("input", () => {
      reply.comment = comment.value;
      changed();
    });
    const removeLabel = t("Remove this passage", "הסרת הקטע");
    const remove = el("button", {type:"button", class:"chat-quote-remove", title:removeLabel,
      "aria-label":removeLabel, "aria-describedby":passage.id, onclick:() => {
        const index = replies.indexOf(reply);
        replies.splice(index, 1);
        render();
        changed();
        (cards.get(replies[index] ?? replies.at(-1))?.comment ?? draft).focus({preventScroll:true});
      }}, "×");
    return {node:el("div", {class:"chat-quote-preview"}, passage, remove, comment), comment};
  }

  function render() {
    for (const [reply, card] of cards) {
      if (replies.includes(reply)) continue;
      card.node.remove();
      cards.delete(reply);
    }
    for (const reply of replies) {
      if (cards.has(reply)) continue;
      const card = makeCard(reply);
      cards.set(reply, card);
      list.append(card.node);
    }
    list.hidden = !replies.length;
    draft.required = !replies.length;
    draft.placeholder = replies.length ? t("General message (optional)", "הודעה כללית (לא חובה)") : generalPlaceholder;
  }

  function add(quote) {
    if (replies.length >= 8) {
      notify(t("You can reply to up to 8 passages in one message.", "אפשר להגיב לעד 8 קטעים בהודעה אחת."));
      return;
    }
    const reply = {quote, comment:""};
    replies.push(reply);
    render();
    changed();
    const {comment} = cards.get(reply);
    comment.focus({preventScroll:true});
    list.scrollTop = list.scrollHeight;
  }
  render();
  return {list, render, add};
}
