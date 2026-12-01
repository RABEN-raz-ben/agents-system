// Drafts retain text offsets within one saved answer. DOM Ranges belong only to
// the current rendering, so returning to a chat never points into a detached tree.
function textRuns(answer) {
  const walker = document.createTreeWalker(answer, NodeFilter.SHOW_TEXT);
  const runs = [];
  let offset = 0;
  let group = 0;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.parentElement.closest(".code-toolbar")) {
      group++;
      continue;
    }
    const end = offset + node.length;
    if (end > offset) runs.push({node, start:offset, end, group});
    offset = end;
  }
  return runs;
}

export function rememberPassage(answer, range) {
  const selected = textRuns(answer).filter(run => range.intersectsNode(run.node));
  if (!selected.length) return null;
  const first = selected[0], last = selected.at(-1);
  const start = first.start + (range.startContainer === first.node ? range.startOffset : 0);
  const end = last.node === range.endContainer ? last.start + range.endOffset : last.end;
  const text = selected.map(run => run.node.data).join("").slice(start - first.start, end - first.start);
  return {messageId:answer.closest(".message").dataset.messageId, start, end, text};
}

export function locatePassage(answer, anchor) {
  const runs = textRuns(answer).filter(run => run.start < anchor.end && run.end > anchor.start);
  const parts = [];
  let previousGroup;
  for (const run of runs) {
    if (run.group !== previousGroup) {
      const part = document.createRange();
      part.setStart(run.node, Math.max(0, anchor.start - run.start));
      parts.push(part);
      previousGroup = run.group;
    }
    parts.at(-1).setEnd(run.node, Math.min(run.node.length, anchor.end - run.start));
  }
  if (!parts.length || parts.map(part => part.toString()).join("") !== anchor.text) return null;
  const range = parts[0].cloneRange();
  range.setEnd(parts.at(-1).endContainer, parts.at(-1).endOffset);
  return {answer, range, parts, scroller:answer.closest(".chat-scroll")};
}

// A caret can snap to nearby text when clicking empty space. Confirm the
// pointer is inside the selected characters' painted line before activating.
export function hitPassage(source, node, offset, x, y) {
  if (!source || node?.nodeType !== Node.TEXT_NODE || !source.answer.contains(node)) return null;
  for (const part of source.parts) {
    if (!part.intersectsNode(node)) continue;
    const line = document.createRange();
    line.setStart(node, part.startContainer === node ? part.startOffset : 0);
    line.setEnd(node, part.endContainer === node ? part.endOffset : node.length);
    for (const index of [offset, offset - 1]) {
      if (index < line.startOffset || index >= line.endOffset) continue;
      const glyph = document.createRange();
      glyph.setStart(node, index);
      glyph.setEnd(node, index + 1);
      for (const rect of glyph.getClientRects()) {
        if (x >= rect.left && x < rect.right && y >= rect.top && y < rect.bottom) return glyph;
      }
    }
  }
  return null;
}
