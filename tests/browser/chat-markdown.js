async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const ensure = (ok, message) => { if (!ok) throw Error(message); };
  const button = name => page.getByRole("button", {name, exact: true});
  const question = "איך מחשבים את סכום המספרים ברשימה ב־Python?";
  const python = [
    "def total(מספרים):", "    return sum(מספרים)", "",
    "מספרים = [4, 8, 15]", 'print("הסכום:", total(מספרים))',
  ].join("\n");
  const introduction = "אפשר להשתמש בפונקציה **sum** של Python.";
  const formatted = [
    introduction, "", "1. מגדירים רשימה של מספרים.", "2. מעבירים את הרשימה לפונקציה `sum()`.",
    "", "```python", python, "```", "", "בדוגמה הזאת הסכום הוא **27**.",
  ].join("\n");

  await page.setViewportSize({width: 1440, height: 900});
  await page.emulateMedia({colorScheme: "light", reducedMotion: "reduce"});
  const created = await page.request.post(new URL("/api/projects", page.url()).href, {
    headers: {Authorization: "Bearer " + FIXTURE_ROLE_KEY}, data: {id: "code-example", title: "דוגמאות קוד"},
  });
  ensure(created.status() === 201, "Could not prepare the disposable code project");
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await shell.savedProject("code-example");
  const message = page.getByRole("textbox", {name: "הודעה ל־Relay", exact: true});
  await message.fill(question);
  await shell.mode("direct");
  await message.press("Enter");
  await page.locator(".assistant-message").waitFor();
  const room = await page.locator("button[data-conversation]").filter({hasText: question}).getAttribute("data-conversation");
  const url = new URL("/api/projects/code-example/conversations/" + room, page.url()).href;

  // Only the saved answer is replaced. Loading the thread and rendering, highlighting and copying use the normal UI.
  let answer = formatted;
  let earlierCopy = false;
  await page.route(url, async route => {
    const response = await route.fetch();
    const thread = await response.json();
    const reply = thread.messages.find(turn => turn.role === "assistant");
    ensure(reply, "The saved fixture conversation had no reply");
    reply.content = answer;
    if (earlierCopy) thread.messages.unshift({...reply, id:0, run_id:null});
    await route.fulfill({response, json: thread});
  });
  async function reopen() {
    await button("שיחה חדשה").click();
    await shell.conversation(question);
    await page.locator(".assistant-message .reply-markdown").waitFor();
  }
  await reopen();
  const body = page.locator(".assistant-message .reply-markdown");
  ensure(await body.locator("ol > li").count() === 2, "The ordered steps were not rendered as a list");
  ensure(await body.locator("strong").filter({hasText: /^27$/}).isVisible(), "The emphasized answer lost its weight");
  ensure(await body.locator("li code").innerText() === "sum()", "The inline code changed");
  const block = body.locator(".code-block").first();
  const code = block.locator("pre > code");
  ensure(await code.evaluate(node => getComputedStyle(node).direction === "ltr"), "A Python block inherited RTL direction");
  ensure(await code.locator('[class*="syntax-"]').count() > 0, "Python code was not highlighted");
  ensure((await code.textContent()).trimEnd() === python, "Highlighting changed the Python source");
  for (const theme of ["dark", "light"]) {
    await page.emulateMedia({colorScheme: theme});
    await page.waitForFunction(expected => document.documentElement.dataset.theme === expected, theme);
    const {colors, minimum} = await code.evaluate(node => {
      const luminance = rgb => {
        const linear = rgb.match(/[\d.]+/g).slice(0, 3).map(value => {
          const channel = Number(value) / 255;
          return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
        });
        return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2];
      };
      const background = luminance(getComputedStyle(node.closest(".code-block")).backgroundColor);
      const colors = new Set([node, ...node.querySelectorAll('[class*="syntax-"]')].map(
        element => getComputedStyle(element).color));
      const contrast = [...colors].map(color => {
        const foreground = luminance(color);
        return (Math.max(foreground, background) + .05) / (Math.min(foreground, background) + .05);
      });
      return {colors: colors.size, minimum: Math.min(...contrast)};
    });
    ensure(colors >= 3 && minimum >= 4.5,
      `Unusable Python colors in ${theme}: ${colors} colors with minimum contrast ${minimum.toFixed(2)}`);
  }
  // A left-to-right code block with a Hebrew identifier must keep operators and numbers in source order.
  async function checkTokenOrder() {
    const positions = await code.evaluate(node => {
      const source = node.textContent;
      const start = source.indexOf("מספרים = [");
      const texts = [];
      const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      for (let child = walker.nextNode(); child; child = walker.nextNode()) texts.push(child);
      function x(word) {
        let offset = source.indexOf(word, start);
        for (const text of texts) {
          if (offset < text.length) {
            const range = document.createRange();
            range.setStart(text, offset);
            range.setEnd(text, Math.min(text.length, offset + word.length));
            return range.getBoundingClientRect().left;
          }
          offset -= text.length;
        }
      }
      return ["מספרים", "=", "4", "15"].map(x);
    });
    ensure(positions.every((position, i) => Number.isFinite(position) && (!i || positions[i - 1] < position)),
      "Mixed-direction Python tokens were reordered: " + positions.join(", "));
  }
  await checkTokenOrder();
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], {origin: new URL(page.url()).origin});
  const sent = page.locator(".user-message").filter({hasText: question}).first();
  const sentActions = sent.locator(".message-actions");
  ensure(await sentActions.evaluate(node => node.getBoundingClientRect().top >=
    node.previousElementSibling.getBoundingClientRect().bottom), "Message actions still overlay the user bubble");
  await sent.hover();
  await sent.getByRole("button", {name:"העתקת הודעה"}).press("Enter");
  ensure(await page.evaluate(() => navigator.clipboard.readText()) === question, "Sent message copy changed the text");

  const copy = block.getByRole("button", {name: "העתקת קוד", exact: true});
  const screenshot = FIXTURE_CODE_SCREENSHOT_PATH;
  if (screenshot) {
    const projectMenu = page.locator(".chat-project-menu[open] > summary");
    if (await projectMenu.isVisible()) await projectMenu.click();
    await page.screenshot({path: screenshot});
  }
  await page.setViewportSize({width: 390, height: 844});
  await checkTokenOrder();
  const touch = await page.context().newCDPSession(page);
  await touch.send("Emulation.setTouchEmulationEnabled", {enabled:true, maxTouchPoints:5});
  const sentToggle = sent.getByRole("button", {name:"פעולות להודעה"});
  const sentCopy = sent.getByRole("button", {name:"העתקת הודעה"});
  await sentToggle.waitFor();
  ensure(!await sentCopy.isVisible(), "The phone copy action starts expanded");
  await sentToggle.click();
  await sentCopy.waitFor();
  await sentCopy.press("Escape");
  ensure(!await sentCopy.isVisible() && await sentToggle.evaluate(node => node === document.activeElement),
    "Closing message actions did not restore focus");
  await sentToggle.click();
  await message.click();
  ensure(!await sentCopy.isVisible(), "Tapping outside did not hide message actions");
  await touch.send("Emulation.setTouchEmulationEnabled", {enabled:false});
  await touch.detach();
  const mobileScreenshot = FIXTURE_MOBILE_SCREENSHOT_PATH;
  if (mobileScreenshot) {
    await block.scrollIntoViewIfNeeded();
    await page.screenshot({path: mobileScreenshot});
  }
  await page.setViewportSize({width: 1440, height: 900});
  await copy.click();
  await block.getByRole("button", {name: "הועתק", exact: true}).waitFor();
  ensure(await page.evaluate(() => navigator.clipboard.readText()) === python, "Copy did not retain the complete source");

  const raw = '<button id="chat-markdown-literal">טקסט</button>';
  const plain = "unknown(3) <value> & text; ".repeat(9).trimEnd();
  answer = raw + "\n\n```fixture-unknown\n" + plain + "\n```";
  await reopen();
  ensure(!(await body.locator("#chat-markdown-literal").count()) && (await body.innerText()).includes(raw),
    "Markup was interpreted as HTML");
  const unknown = body.locator("pre > code");
  ensure((await unknown.textContent()).trimEnd() === plain && !await unknown.locator('[class*="syntax-"]').count(),
    "An unknown code language did not stay plain text");
  await page.setViewportSize({width: 390, height: 844});
  ensure(await unknown.locator("..").evaluate(pre =>
    document.documentElement.scrollWidth <= innerWidth && pre.scrollWidth > pre.clientWidth &&
    ["auto", "scroll"].includes(getComputedStyle(pre).overflowX)),
    "A long code line overflowed the mobile page or became inaccessible");

  // The native selection crosses rendered emphasis. Only the selected words belong in the quote.
  await page.setViewportSize({width: 1440, height: 900});
  answer = formatted.replace(introduction, "הפונקציה **sum** מחברת מספרים. בדוגמה נשתמש שוב ב־**sum**.");
  await reopen();
  const action = button("תגובה לקטע");
  const preview = page.locator(".chat-quote-preview");
  const followUp = "אשמח לדוגמה קצרה שאפשר להריץ.";
  const firstComment = "מה קורה אם הרשימה ריקה?";
  const secondComment = "איך קיבלת את המספר הזה?";
  const extraLine = "אפשר להראות את החישוב?";
  const editor = page.locator(".chat-quote-editor[role=dialog]");
  const comment = editor.locator(".chat-quote-comment");
  const done = editor.getByRole("button", {name:"סיום", exact:true});
  const summaries = preview.locator(".chat-quote-summary");
  const quotedTexts = preview.locator(".chat-quote-text");
  const occurrences = body.last().locator("strong").filter({hasText:/^sum$/});
  const firstWord = occurrences.nth(1);
  async function markCount(drafts, active = 0) {
    await page.waitForFunction(([drafts, active]) =>
      (CSS.highlights.get("relay-draft-passages")?.size ?? 0) === drafts &&
      (CSS.highlights.get("relay-edited-passage")?.size ?? 0) === active, [drafts, active]);
  }
  const isMarked = locator => locator.evaluate(node =>
    [...(CSS.highlights.get("relay-draft-passages") ?? [])].some(range => range.intersectsNode(node)));
  async function waitForSelection(step) {
    try {
      await action.waitFor({timeout:4000});
    } catch (error) {
      throw Error(step + " failed to offer the reply action. Selected text: " +
        JSON.stringify(await page.evaluate(() => getSelection().toString())) + ". " + error.message);
    }
  }
  await message.fill(followUp);
  await firstWord.dblclick();
  await waitForSelection("Double-click before Escape");
  await page.keyboard.press("Escape");
  await action.waitFor({state: "hidden"});
  ensure(!await preview.count() && await message.inputValue() === followUp, "Escape attached or changed the draft");
  await firstWord.dblclick();
  await waitForSelection("Double-click before Tab");
  await page.keyboard.press("Tab");
  ensure(await action.evaluate(node => node === document.activeElement), "Tab skipped the selection action");
  await page.keyboard.press("Enter");
  await editor.waitFor();
  const wordBounds = await firstWord.boundingBox();
  const editorBounds = await editor.boundingBox();
  const gap = Math.max(0, editorBounds.y - wordBounds.y - wordBounds.height, wordBounds.y - editorBounds.y - editorBounds.height);
  ensure(gap <= 32 && editorBounds.x <= wordBounds.x + wordBounds.width && editorBounds.x + editorBounds.width >= wordBounds.x,
    "Reply editor did not open beside the selected word");
  ensure((await quotedTexts.first().textContent()).trim() === "sum" && await message.inputValue() === followUp &&
    await comment.evaluate(node => node === document.activeElement), "Quote did not focus its own response field");
  await comment.fill("נוסח זמני");
  await page.keyboard.press("Escape");
  await editor.waitFor({state:"hidden"});
  await markCount(1);
  ensure(await isMarked(firstWord) && !await isMarked(occurrences.first()), "A repeated word was marked at the wrong occurrence");
  ensure(await summaries.first().textContent() === "נוסח זמני", "Escape lost the unfinished response");
  await occurrences.first().click();
  ensure(!await editor.isVisible(), "Clicking another occurrence opened a draft reply");
  await firstWord.click();
  await markCount(1, 1);
  ensure(await comment.inputValue() === "נוסח זמני", "Edit opened an empty response");
  await comment.fill(firstComment);
  await message.click();
  await editor.waitFor({state:"hidden"});
  ensure(await summaries.first().textContent() === firstComment, "Clicking outside discarded an edit");
  const markedWord = await firstWord.boundingBox();
  await page.mouse.move(markedWord.x + 1, markedWord.y + markedWord.height / 2);
  await page.mouse.down();
  await page.mouse.move(markedWord.x + markedWord.width - 1, markedWord.y + markedWord.height / 2, {steps:8});
  await page.mouse.up();
  await waitForSelection("Native drag over a highlighted word");
  ensure(!await editor.isVisible() && (await page.evaluate(() => getSelection().toString())).trim() === "sum",
    "Dragging through an existing mark intercepted native text selection");
  await message.click();
  await body.evaluate(node => {
    const range = document.createRange();
    range.setStartBefore(node.querySelector("ol"));
    range.setEndAfter(node.querySelector("pre"));
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  });
  await action.click();
  const excerptWithCode = await quotedTexts.nth(1).textContent();
  ensure(excerptWithCode.includes("מגדירים רשימה") && excerptWithCode.includes(python) &&
    !excerptWithCode.includes("Python") && !excerptWithCode.includes("העתקת קוד"),
    "The cross-block excerpt changed code or included toolbar controls: " + excerptWithCode);
  await done.click();
  async function selectContents(locator) {
    await locator.scrollIntoViewIfNeeded();
    return locator.evaluate(node => {
      const range = document.createRange();
      range.selectNodeContents(node);
      const selection = getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      return selection.toString();
    });
  }
  const selected = await selectContents(body.locator("p").last());
  await action.click();
  ensure(selected.includes("הסכום הוא 27") && await quotedTexts.nth(2).textContent() === selected &&
    await comment.evaluate(node => node === document.activeElement), "New quote replaced another comment");
  await comment.fill(secondComment);
  await comment.press("End");
  await comment.press("Enter");
  await comment.pressSequentially(extraLine);
  await done.click();
  await editor.waitFor({state:"hidden"});
  await preview.nth(1).locator(".chat-quote-remove").click();
  await markCount(2);
  ensure(await isMarked(firstWord) && await isMarked(body.locator("p").last()) && !await isMarked(code),
    "Removing the code passage changed the remaining marks");
  const pairs = [
    {quote: await quotedTexts.first().textContent(), comment: firstComment},
    {quote: selected, comment: secondComment + "\n" + extraLine},
  ];
  async function checkDraft() {
    await markCount(2);
    ensure(await preview.count() === 2 && await message.inputValue() === followUp,
      "The shared message or a quote disappeared");
    for (const [index, pair] of pairs.entries()) {
      ensure(await quotedTexts.nth(index).textContent() === pair.quote && await summaries.nth(index).textContent() === pair.comment,
        "The excerpt and its response were disconnected");
    }
  }
  await checkDraft();
  const quoteScreenshot = FIXTURE_QUOTE_SCREENSHOT_PATH;
  if (quoteScreenshot) {
    await page.setViewportSize({width: 1440, height: 1000});
  }
  // Reopen at the selected passage and navigate with the editor open.
  await body.locator("strong").last().click();
  ensure(await comment.inputValue() === pairs[1].comment, "Edit reopened the wrong passage");
  await markCount(2, 1);
  if (quoteScreenshot) {
    await page.screenshot({path: quoteScreenshot});
  }
  await button("שיחה חדשה").click();
  ensure(!await preview.count() && !await editor.isVisible(), "Attachments or editor crossed into the new chat");
  await markCount(0);
  earlierCopy = true;
  await shell.conversation(question);
  await preview.first().waitFor();
  await checkDraft();
  ensure(await body.count() === 2 && !await isMarked(body.first()) && !await isMarked(occurrences.first()) &&
    await isMarked(firstWord), "Reopening the chat moved a mark to another answer or occurrence");
  await firstWord.click();
  ensure(await comment.inputValue() === firstComment, "Restored source mark no longer opened the matching reply");
  await done.click();
  earlierCopy = false;

  const sendRequest = () => page.waitForRequest(req => req.url() === url + "/messages" && req.method() === "POST");
  const sentQuotes = page.locator(".user-message .message-quote");
  await page.route(url + "/messages", route => route.fulfill({
    status: 503, json: {detail: "Quote retry fixture"},
  }), {times: 1});
  await message.press("Enter");
  await page.getByText("Quote retry fixture", {exact: true}).waitFor();
  await page.getByRole("dialog", {name:"דוח שגיאה לקודקס"}).getByRole("button", {name:"סגירה"}).click();
  await checkDraft();
  await page.waitForFunction(() => !document.querySelector(".chat-send").disabled);
  const sending = sendRequest();
  await message.press("Enter");
  const payload = (await sending).postDataJSON();
  ensure(payload.prompt === followUp && payload.replies?.length === pairs.length && pairs.every((pair, i) =>
    payload.replies[i].quote === pair.quote && payload.replies[i].comment === pair.comment),
    "Submission changed a quote, its comment, or the shared message");
  await sentQuotes.nth(1).waitFor();
  await markCount(0);
  await page.unroute(url);
  await button("שיחה חדשה").click();
  await shell.conversation(question);
  await sentQuotes.nth(1).waitFor();
  await page.locator(".assistant-message").nth(1).waitFor();
  const sentComments = page.locator(".user-message .message-quote-comment");
  for (const [index, pair] of pairs.entries()) {
    ensure((await sentQuotes.nth(index).innerText()).includes(pair.quote.trim()) &&
      await sentComments.nth(index).textContent() === pair.comment, "The saved transcript lost a quoted response");
  }
  ensure(await message.inputValue() === "" && !await preview.count(), "Accepted submission left draft text or comments");

  // The original saved Mock answer supplies the excerpt for a touch-only selection.
  await page.setViewportSize({width: 390, height: 844});
  await page.locator(".user-message .message-text").first().dblclick();
  ensure(!await action.isVisible(), "A user turn offered an assistant reply action");
  await message.click();
  const word = "מחשבים";
  const reply = body.first().locator("p").first();
  const device = await page.context().newCDPSession(page);
  await device.send("Emulation.setTouchEmulationEnabled", {enabled: true, maxTouchPoints: 5});
  async function touchAt(point, hold = 0) {
    await device.send("Input.dispatchTouchEvent", {type:"touchStart", touchPoints:[point]});
    if (hold) await new Promise(resolve => setTimeout(resolve, hold));
    await device.send("Input.dispatchTouchEvent", {type:"touchEnd", touchPoints:[]});
  }
  await reply.scrollIntoViewIfNeeded();
  const position = await reply.evaluate((node, word) => {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      const start = text.textContent.indexOf(word);
      if (start < 0) continue;
      const range = document.createRange();
      range.setStart(text, start);
      range.setEnd(text, start + word.length);
      const rect = range.getBoundingClientRect();
      return {x: rect.x + rect.width / 2, y: rect.y + rect.height / 2};
    }
  }, word);
  ensure(position, "The saved Mock reply did not contain the fixture word");
  ensure(await reply.evaluate((node, p) => node.contains(document.elementFromPoint(p.x,p.y)), position),
    "Touch test point no longer belongs to the intended answer: " + JSON.stringify(position));
  await touchAt(position, 700);
  await waitForSelection("Native long-press on mobile");
  const excerpt = await page.evaluate(() => getSelection().toString());
  ensure(excerpt.trim() === word, "Unexpected mobile word selection: " + excerpt);
  const box = await action.boundingBox();
  ensure(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= 390 && box.y + box.height <= 844,
    "The mobile selection action is outside the viewport: " + JSON.stringify(box));
  await touchAt({x:box.x + box.width / 2, y:box.y + box.height / 2});
  await preview.getByText(excerpt, {exact: true}).waitFor();
  for (const height of [844, 480]) {
    await page.setViewportSize({width:390, height});
    await page.waitForFunction(h => {
      const dialog = document.querySelector(".chat-quote-editor");
      const rect = dialog?.getBoundingClientRect();
      return rect?.width > 0 && rect.x >= 0 && rect.y >= 0 && rect.right <= 390 && rect.bottom <= h;
    }, height);
  }
  await page.setViewportSize({width:390, height:844});
  const singleComment = "למה הכוונה במילה הזאת?";
  await comment.fill(singleComment);
  await done.click();
  await markCount(1);
  await reply.scrollIntoViewIfNeeded();
  const tap = await page.evaluate(() => {
    const [range] = CSS.highlights.get("relay-draft-passages");
    const rect = range.getBoundingClientRect();
    return {x:rect.x + rect.width / 2, y:rect.y + rect.height / 2};
  });
  await touchAt(tap);
  await editor.waitFor();
  ensure(await comment.inputValue() === singleComment, "Tapping a marked word reopened the wrong mobile reply");
  await done.click();
  await device.send("Emulation.setTouchEmulationEnabled", {enabled: false});
  await device.detach();
  ensure(await message.inputValue() === "", "A comment filled the optional general message");
  const sendingCommentOnly = sendRequest();
  await button("שליחת הודעה").click();
  const commentOnly = (await sendingCommentOnly).postDataJSON();
  ensure(commentOnly.prompt === "" && commentOnly.replies?.length === 1 && commentOnly.replies[0].quote === excerpt &&
    commentOnly.replies[0].comment === singleComment, "A quote comment required a separate general message");
  await sentComments.filter({hasText: singleComment}).waitFor();
  await page.locator(".assistant-message").nth(2).waitFor();
  ensure(await page.locator(".user-message").count() === 3 && !await preview.count(), "Comment-only submission duplicated a turn");
  await selectContents(reply);
  await action.click();
  const removeFromEditor = editor.getByRole("button", {name:"הסרה", exact:true});
  await removeFromEditor.click();
  await editor.waitFor({state:"hidden"});
  await markCount(0);
  ensure(!await preview.count(), "Removing from the editor left the attachment in the composer");
  await selectContents(reply);
  await action.click();
  await done.click();
  await message.fill("תוכל לקצר את הקטע הזה?");
  // A streamed assistant bubble can appear before the previous run releases
  // the composer. Enter submits only when the send button is enabled.
  await page.waitForFunction(() => !document.querySelector(".chat-send").disabled);
  const sendingGeneralOnly = sendRequest();
  await message.press("Enter");
  const generalOnly = (await sendingGeneralOnly).postDataJSON();
  ensure(generalOnly.prompt && generalOnly.replies[0].quote && !generalOnly.replies[0].comment,
    "A general reply could not reference a quote with no individual comment");
  await sentQuotes.nth(3).waitFor();
  return "RELAY_CHAT_MARKDOWN_PASS";
}
