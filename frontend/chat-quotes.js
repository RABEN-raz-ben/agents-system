import { el } from "./dom.js";
import { hitPassage, locatePassage, rememberPassage } from "./chat-passages.js";

function viewportBounds() {
  const view = window.visualViewport;
  const left = view?.offsetLeft ?? 0;
  const top = view?.offsetTop ?? 0;
  return {left, top, right:left + (view?.width ?? innerWidth), bottom:top + (view?.height ?? innerHeight)};
}

function visiblePart(rect, clip) {
  const area = {left:Math.max(rect.left, clip.left), right:Math.min(rect.right, clip.right),
    top:Math.max(rect.top, clip.top), bottom:Math.min(rect.bottom, clip.bottom)};
  return area.right > area.left && area.bottom > area.top ? area : null;
}

function placeBeside(popup, anchor, bounds, preferBelow) {
  const gap = 7;
  const {width, height} = popup.getBoundingClientRect();
  const center = (anchor.left + anchor.right - width) / 2;
  const below = anchor.bottom + gap;
  const above = anchor.top - gap - height;
  const useBelow = preferBelow ? below + height <= bounds.bottom || above < bounds.top
    : above < bounds.top && below + height <= bounds.bottom;
  popup.style.left = Math.max(bounds.left + 4, Math.min(center, bounds.right - width - 4)) + "px";
  popup.style.top = Math.max(bounds.top + 4, Math.min(useBelow ? below : above, bounds.bottom - height - 4)) + "px";
}

function caretAt(x, y) {
  const caret = document.caretPositionFromPoint?.(x, y);
  if (caret) return {node:caret.offsetNode, offset:caret.offset};
  const range = document.caretRangeFromPoint?.(x, y);
  return {node:range?.startContainer, offset:range?.startOffset};
}

// Some touch browsers deliver a stationary hold without selecting text. Only
// supply a word when the browser left the selection empty on release.
function touchWordSelection(scroller, signal) {
  let held;
  scroller.addEventListener("touchstart", event => {
    held = null;
    if (event.touches.length !== 1 || event.target.closest("a,button,input,textarea,.code-toolbar")) return;
    const answer = event.target.closest(".assistant-message .reply-markdown");
    if (answer && window.getSelection()?.isCollapsed) {
      const {clientX:x, clientY:y} = event.touches[0];
      held = {answer, x, y, start:event.timeStamp};
    }
  }, {passive:true, signal});
  scroller.addEventListener("touchmove", event => {
    const point = event.touches[0];
    if (held && Math.hypot(point.clientX - held.x, point.clientY - held.y) > 8) held = null;
  }, {passive:true, signal});
  scroller.addEventListener("touchcancel", () => { held = null; }, {passive:true, signal});
  scroller.addEventListener("touchend", event => {
    const press = held;
    held = null;
    const selection = window.getSelection();
    if (!press || event.touches.length || event.timeStamp - press.start < 550 ||
        !selection?.isCollapsed || !Intl.Segmenter) return;
    const {answer, x, y} = press;
    const {node, offset} = caretAt(x, y);
    if (node?.nodeType !== Node.TEXT_NODE || !node.length || !answer.contains(node)) return;
    const words = new Intl.Segmenter(document.documentElement.lang, {granularity:"word"}).segment(node.data);
    for (const index of [offset, offset - 1]) {
      const word = words.containing(index);
      if (!word?.isWordLike) continue;
      const range = document.createRange();
      range.setStart(node, word.index);
      range.setEnd(node, word.index + word.segment.length);
      if (![...range.getClientRects()].some(rect => x >= rect.left && x < rect.right && y >= rect.top && y < rect.bottom)) continue;
      selection.removeAllRanges();
      selection.addRange(range);
      event.preventDefault();
      break;
    }
  }, {passive:false, signal});
}

// Keep native selection, keyboard selection, and code copying available.
export function selectionReply(scroller, signal, t, attach, notify) {
  touchWordSelection(scroller, signal);
  const action = el("button", {type:"button", class:"chat-quote-action", hidden:true, "aria-haspopup":"dialog"},
    el("span", {"aria-hidden":"true"}, "↩"), t("Reply to selection", "תגובה לקטע"));
  document.body.append(action);
  let selected;
  function hide() {
    action.hidden = true;
    selected = null;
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
    const pane = visiblePart(scroller.getBoundingClientRect(), viewportBounds());
    const anchor = pane && visiblePart(range.getBoundingClientRect(), pane);
    if (!anchor) return hide();
    selected = {text, range:range.cloneRange(), answer};
    action.hidden = false;
    placeBeside(action, anchor, pane, matchMedia("(pointer: coarse)").matches);
  }
  action.addEventListener("pointerdown", event => event.preventDefault());
  action.addEventListener("click", () => {
    if (!selected) return;
    if (Array.from(selected.text).length > 4000) {
      notify(t("Select up to 4,000 characters to quote.", "אפשר לצטט עד 4,000 תווים. סמנו קטע קצר יותר."));
      return;
    }
    const {text, range, answer} = selected;
    hide();
    window.getSelection()?.removeAllRanges();
    attach(text, range, answer);
  });
  document.addEventListener("selectionchange", position, {signal});
  document.addEventListener("keydown", event => {
    if (action.hidden) return;
    if (event.key === "Escape") {
      hide();
    } else if (event.key === "Tab" && !event.shiftKey && document.activeElement !== action &&
        (document.activeElement === document.body || document.activeElement === scroller.closest("main") ||
          scroller.contains(document.activeElement))) {
      event.preventDefault();
      action.focus({preventScroll:true});
    }
  }, {signal});
  scroller.addEventListener("scroll", position, {capture:true, passive:true, signal});
  window.addEventListener("resize", position, {signal});
  window.visualViewport?.addEventListener("resize", position, {signal});
  window.visualViewport?.addEventListener("scroll", position, {signal});
  signal.addEventListener("abort", () => action.remove(), {once:true});
}

export function quotedPassage(text, t) {
  return el("blockquote", {class:"message-quote"},
    el("span", {class:"chat-quote-label"}, t("Quoting Relay", "ציטוט מתוך התשובה")),
    el("span", {class:"chat-quote-text", dir:"auto"}, text));
}

export function replyCards(replies, draft, t, notify, changed, signal, messages) {
  const list = el("div", {class:"chat-reply-list", role:"group",
    "aria-label":t("Replies to passages", "תגובות לקטעים")});
  const cards = new Map();
  const generalPlaceholder = draft.placeholder;
  const removeLabel = t("Remove", "הסרה");
  const editLabel = t("Edit", "עריכה");
  const title = t("Reply to selection", "תגובה לקטע");
  const excerpt = el("blockquote", {class:"chat-editor-excerpt", id:"chat-editor-excerpt", dir:"auto"});
  const comment = el("textarea", {class:"chat-quote-comment", dir:"auto", rows:2, maxlength:4000,
    placeholder:t("Your reply to this passage…", "התגובה שלך לקטע…"),
    "aria-label":t("Your reply to this passage", "התגובה שלך לקטע"), "aria-describedby":excerpt.id});
  const editor = el("section", {id:"chat-quote-editor", class:"chat-quote-editor", role:"dialog",
    "aria-label":title, hidden:true},
    el("h2", {}, title), excerpt, comment,
    el("div", {class:"chat-editor-actions"},
      el("button", {type:"button", class:"chat-editor-remove", onclick:() => remove(current)}, removeLabel),
      el("button", {type:"button", class:"primary", onclick:() => close(true)}, t("Done", "סיום"))));
  document.body.append(editor);
  let current = null;
  let clickedGlyph = null;
  let nextId = 0;

  function refreshMarks() {
    const parts = [];
    for (const [reply, card] of cards) {
      if (!reply.anchor) continue;
      const answer = messages.querySelector(`.assistant-message[data-message-id="${CSS.escape(reply.anchor.messageId)}"] .reply-markdown`);
      if (card.source?.answer !== answer) card.source = answer && locatePassage(answer, reply.anchor);
      if (card.source) parts.push(...card.source.parts);
    }
    if (parts.length && CSS.highlights && typeof Highlight === "function") {
      CSS.highlights.set("relay-draft-passages", new Highlight(...parts));
    } else {
      CSS.highlights?.delete("relay-draft-passages");
    }
  }
  function passageAt(event) {
    if (!cards.size || !event.target.closest(".reply-markdown") || event.target.closest(".code-toolbar")) return;
    const {clientX:x, clientY:y} = event;
    const {node, offset} = caretAt(x, y);
    // At an overlap prefer the more specific passage. Equal spans use the latest reply.
    let match;
    for (const [reply, card] of cards) {
      const glyph = hitPassage(card.source, node, offset, x, y);
      if (glyph && (!match || reply.anchor.text.length <= match.reply.anchor.text.length)) match = {reply, glyph};
    }
    return match;
  }
  messages.addEventListener("pointermove", event => {
    if (event.pointerType === "mouse" && !event.buttons)
      messages.classList.toggle("over-draft-passage", Boolean(passageAt(event)));
  }, {signal});
  messages.addEventListener("pointerleave", () => messages.classList.remove("over-draft-passage"), {signal});
  messages.addEventListener("click", event => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ||
        !window.getSelection()?.isCollapsed) return;
    const match = passageAt(event);
    if (match) {
      event.preventDefault();
      open(match.reply, match.glyph);
    }
  }, {signal});

  function close(restoreFocus = false) {
    if (!current) return;
    const card = cards.get(current);
    card?.edit.setAttribute("aria-expanded", "false");
    current = null;
    clickedGlyph = null;
    editor.hidden = true;
    CSS.highlights?.delete("relay-edited-passage");
    if (restoreFocus) (card?.edit ?? draft).focus({preventScroll:true});
  }
  function positionEditor() {
    if (!current) return;
    const card = cards.get(current);
    const bounds = viewportBounds();
    const source = card.source;
    const pane = source && visiblePart(source.scroller.getBoundingClientRect(), bounds);
    const passage = pane && source.range.commonAncestorContainer.isConnected &&
      visiblePart((clickedGlyph ?? source.range).getBoundingClientRect(), pane);
    const anchor = passage || visiblePart(card.edit.getBoundingClientRect(), bounds);
    if (!anchor) return close();
    editor.style.maxWidth = Math.max(1, (pane?.right ?? bounds.right) - (pane?.left ?? bounds.left) - 12) + "px";
    editor.style.maxHeight = Math.max(1, bounds.bottom - bounds.top - 12) + "px";
    placeBeside(editor, anchor, {...bounds, left:pane?.left ?? bounds.left, right:pane?.right ?? bounds.right}, true);
  }
  function open(reply, glyph = null) {
    close();
    current = reply;
    clickedGlyph = glyph;
    const card = cards.get(reply);
    card.edit.setAttribute("aria-expanded", "true");
    excerpt.textContent = reply.quote;
    comment.value = reply.comment;
    editor.hidden = false;
    if (card.source && CSS.highlights && typeof Highlight === "function") {
      const highlight = new Highlight(...card.source.parts);
      highlight.priority = 1;
      CSS.highlights.set("relay-edited-passage", highlight);
    }
    positionEditor();
    comment.focus({preventScroll:true});
    comment.setSelectionRange(comment.value.length, comment.value.length);
  }
  function remove(reply) {
    const index = replies.indexOf(reply);
    if (index < 0) return;
    if (current === reply) close();
    replies.splice(index, 1);
    render();
    changed();
    (cards.get(replies[index] ?? replies.at(-1))?.edit ?? draft).focus({preventScroll:true});
  }
  comment.addEventListener("input", () => {
    if (!current) return;
    current.comment = comment.value;
    cards.get(current).summary.textContent = comment.value;
    changed();
  });
  editor.addEventListener("keydown", event => {
    if (event.key === "Escape" && !event.isComposing) {
      event.preventDefault();
      close(true);
    }
  });
  function outside(event) {
    if (current && !editor.contains(event.target)) close();
  }
  document.addEventListener("pointerdown", outside, {signal});
  document.addEventListener("focusin", outside, {signal});
  document.addEventListener("scroll", positionEditor, {capture:true, passive:true, signal});
  window.addEventListener("resize", positionEditor, {signal});
  window.visualViewport?.addEventListener("resize", positionEditor, {signal});
  window.visualViewport?.addEventListener("scroll", positionEditor, {signal});
  signal.addEventListener("abort", () => {
    close();
    CSS.highlights?.delete("relay-draft-passages");
    editor.remove();
  }, {once:true});

  function makeCard(reply) {
    const quote = el("span", {class:"chat-quote-text", dir:"auto", id:"draft-excerpt-" + ++nextId}, reply.quote);
    const summary = el("span", {class:"chat-quote-summary", dir:"auto"}, reply.comment);
    const edit = el("button", {type:"button", class:"chat-quote-edit", "aria-label":editLabel,
      "aria-describedby":quote.id, "aria-expanded":"false", "aria-haspopup":"dialog",
      "aria-controls":editor.id, onclick:() => open(reply)},
      el("span", {class:"chat-quote-copy"}, quote, summary), el("span", {class:"chat-edit-label"}, editLabel));
    const removeButton = el("button", {type:"button", class:"chat-quote-remove", "aria-describedby":quote.id,
      onclick:() => remove(reply)}, removeLabel);
    return {node:el("div", {class:"chat-quote-preview"}, edit, removeButton), edit, summary};
  }
  function render() {
    for (const [reply, card] of cards) {
      if (replies.includes(reply)) continue;
      if (reply === current) close();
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
    refreshMarks();
  }
  function add(quote, range, answer) {
    const anchor = rememberPassage(answer, range);
    if (!anchor) return;
    const existing = replies.find(reply => reply.anchor?.messageId === anchor.messageId &&
      reply.anchor.start === anchor.start && reply.anchor.end === anchor.end);
    if (existing) return open(existing);
    if (replies.length >= 8) {
      notify(t("You can reply to up to 8 passages in one message.", "אפשר להגיב לעד 8 קטעים בהודעה אחת."));
      return;
    }
    const reply = {quote, comment:"", anchor};
    replies.push(reply);
    render();
    changed();
    list.scrollTop = list.scrollHeight;
    open(reply);
  }
  render();
  return {list, render, add, refreshMarks};
}
