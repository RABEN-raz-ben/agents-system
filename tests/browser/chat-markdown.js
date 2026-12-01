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
  await page.route(url, async route => {
    const response = await route.fetch();
    const thread = await response.json();
    const reply = thread.messages.find(turn => turn.role === "assistant");
    ensure(reply, "The saved fixture conversation had no reply");
    reply.content = answer;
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
  const copy = block.getByRole("button", {name: "העתקת קוד", exact: true});
  const screenshot = FIXTURE_CODE_SCREENSHOT_PATH;
  if (screenshot) {
    const projectMenu = page.locator(".chat-project-menu[open] > summary");
    if (await projectMenu.isVisible()) await projectMenu.click();
    await page.screenshot({path: screenshot});
  }
  await page.setViewportSize({width: 390, height: 844});
  await checkTokenOrder();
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
  answer = formatted;
  await reopen();
  const action = button("תגובה לקטע");
  const preview = page.locator(".chat-quote-preview");
  const followUp = "אשמח לדוגמה קצרה שאפשר להריץ.";
  const firstComment = "מה קורה אם הרשימה ריקה?";
  const secondComment = "איך קיבלת את המספר הזה?";
  const extraLine = "אפשר להראות את החישוב?";
  const comments = preview.locator(".chat-quote-comment");
  const quotedTexts = preview.locator(".chat-quote-text");
  await message.fill(followUp);
  await body.locator("strong").first().dblclick();
  await action.waitFor();
  await page.keyboard.press("Escape");
  await action.waitFor({state: "hidden"});
  ensure(!await preview.count() && await message.inputValue() === followUp, "Escape attached or changed the draft");
  await body.locator("strong").first().dblclick();
  await action.waitFor();
  await page.keyboard.press("Tab");
  ensure(await action.evaluate(node => node === document.activeElement), "Tab skipped the selection action");
  await page.keyboard.press("Enter");
  ensure((await quotedTexts.first().textContent()).trim() === "sum" && await message.inputValue() === followUp &&
    await comments.first().evaluate(node => node === document.activeElement), "Quote did not focus its own response field");
  await comments.first().fill(firstComment);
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
  const paragraph = body.locator("p").last();
  await paragraph.scrollIntoViewIfNeeded();
  const selected = await paragraph.evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    return selection.toString();
  });
  await action.click();
  ensure(selected.includes("הסכום הוא 27") && await quotedTexts.nth(2).textContent() === selected &&
    await comments.nth(2).evaluate(node => node === document.activeElement), "New quote replaced another comment");
  await comments.nth(2).fill(secondComment);
  await comments.nth(2).press("End");
  await comments.nth(2).press("Enter");
  await comments.nth(2).pressSequentially(extraLine);
  await preview.nth(1).locator(".chat-quote-remove").click();
  const pairs = [
    {quote: await quotedTexts.first().textContent(), comment: firstComment},
    {quote: selected, comment: secondComment + "\n" + extraLine},
  ];
  async function checkDraft() {
    ensure(await preview.count() === 2 && await message.inputValue() === followUp,
      "The shared message or a quote disappeared");
    for (const [index, pair] of pairs.entries()) {
      ensure(await quotedTexts.nth(index).textContent() === pair.quote && await comments.nth(index).inputValue() === pair.comment,
        "The excerpt and its response were disconnected");
    }
  }
  await checkDraft();
  const quoteScreenshot = FIXTURE_QUOTE_SCREENSHOT_PATH;
  if (quoteScreenshot) {
    await page.setViewportSize({width: 1440, height: 1000});
    await message.focus();
    await page.screenshot({path: quoteScreenshot});
  }
  await button("שיחה חדשה").click();
  ensure(!await preview.count(), "Attachments crossed into the new chat");
  await shell.conversation(question);
  await comments.first().waitFor();
  await checkDraft();

  const sendRequest = () => page.waitForRequest(req => req.url() === url + "/messages" && req.method() === "POST");
  const sentQuotes = page.locator(".user-message .message-quote");
  await page.route(url + "/messages", route => route.fulfill({
    status: 503, json: {detail: "Quote retry fixture"},
  }), {times: 1});
  await message.press("Enter");
  await page.getByText("Quote retry fixture", {exact: true}).waitFor();
  await checkDraft();
  await page.waitForFunction(() => !document.querySelector(".chat-send").disabled);
  const sending = sendRequest();
  await message.press("Enter");
  const payload = (await sending).postDataJSON();
  ensure(payload.prompt === followUp && payload.replies?.length === pairs.length && pairs.every((pair, i) =>
    payload.replies[i].quote === pair.quote && payload.replies[i].comment === pair.comment),
    "Submission changed a quote, its comment, or the shared message");
  await sentQuotes.nth(1).waitFor();
  await page.locator(".assistant-message").nth(1).waitFor();
  await page.unroute(url);
  await button("שיחה חדשה").click();
  await shell.conversation(question);
  await sentQuotes.nth(1).waitFor();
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
  const word = "מחשבים";
  const reply = body.first().locator("p").first();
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
  const device = await page.context().newCDPSession(page);
  await device.send("Emulation.setTouchEmulationEnabled", {enabled: true, maxTouchPoints: 5});
  await device.send("Input.synthesizeTapGesture", {...position, duration: 700, gestureSourceType: "touch"});
  await action.waitFor();
  const excerpt = await page.evaluate(() => getSelection().toString());
  ensure(excerpt.trim() === word, "Unexpected mobile word selection: " + excerpt);
  const box = await action.boundingBox();
  ensure(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= 390 && box.y + box.height <= 844,
    "The mobile selection action is outside the viewport: " + JSON.stringify(box));
  await device.send("Input.dispatchTouchEvent", {
    type: "touchStart", touchPoints: [{x: box.x + box.width / 2, y: box.y + box.height / 2}],
  });
  await device.send("Input.dispatchTouchEvent", {type: "touchEnd", touchPoints: []});
  await preview.getByText(excerpt, {exact: true}).waitFor();
  await device.send("Emulation.setTouchEmulationEnabled", {enabled: false});
  await device.detach();
  const singleComment = "למה הכוונה במילה הזאת?";
  await comments.first().fill(singleComment);
  ensure(await message.inputValue() === "", "A comment filled the optional general message");
  const sendingCommentOnly = sendRequest();
  await button("שליחת הודעה").click();
  const commentOnly = (await sendingCommentOnly).postDataJSON();
  ensure(commentOnly.prompt === "" && commentOnly.replies?.length === 1 && commentOnly.replies[0].quote === excerpt &&
    commentOnly.replies[0].comment === singleComment, "A quote comment required a separate general message");
  await sentComments.filter({hasText: singleComment}).waitFor();
  await page.locator(".assistant-message").nth(2).waitFor();
  ensure(await page.locator(".user-message").count() === 3 && !await preview.count(), "Comment-only submission duplicated a turn");
  await reply.scrollIntoViewIfNeeded();
  await reply.evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    getSelection().removeAllRanges();
    getSelection().addRange(range);
  });
  await action.click();
  await message.fill("תוכל לקצר את הקטע הזה?");
  const sendingGeneralOnly = sendRequest();
  await message.press("Enter");
  const generalOnly = (await sendingGeneralOnly).postDataJSON();
  ensure(generalOnly.prompt && generalOnly.replies[0].quote && !generalOnly.replies[0].comment,
    "A general reply could not reference a quote with no individual comment");
  await sentQuotes.nth(3).waitFor();
  return "RELAY_CHAT_MARKDOWN_PASS";
}
