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
  return "RELAY_CHAT_MARKDOWN_PASS";
}
