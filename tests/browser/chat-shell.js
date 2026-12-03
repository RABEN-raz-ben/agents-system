async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const button = name => page.getByRole("button", {name, exact: true});
  const message = page.getByRole("textbox", {name: "הודעה ל־Relay", exact: true});
  const ensure = (ok, detail) => { if (!ok) throw Error(detail); };
  const posts = [];
  const errors = [];
  const modes = [];
  const strengths = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => {
    if (request.method() === "POST") {
      const path = new URL(request.url()).pathname;
      posts.push(path);
      if (path.endsWith("/messages")) {
        modes.push(request.postDataJSON().mode);
        strengths.push(request.postDataJSON().strength);
      }
    }
  });

  const dialog = page.getByRole("dialog", {name:"דוח שגיאה לקודקס"});
  const report = dialog.getByRole("textbox");
  const dismiss = () => dialog.getByRole("button", {name:"סגירה"}).click();
  const masked = await page.evaluate(async () => {
    const {requestContext} = await import("/error-report.js");
    return requestContext("projects/research/conversations/operations/runs/stream/stream?after=private#private", "GET").request;
  });
  ensure(masked === "GET /api/projects/{id}/conversations/{id}/runs/{id}/stream",
    "Route keywords used as identifiers must still be masked");
  const accessKey = page.getByLabel("מפתח גישה", {exact:true});
  await accessKey.fill("short");
  ensure(await accessKey.evaluate(node => node.validity.tooShort), "Sign-in accepted a short key");
  ensure(await accessKey.evaluate(node => node.maxLength) === FIXTURE_ROLE_KEY.length,
    "Sign-in length must accept the configured fixture keys");
  await accessKey.fill("invalid-fixture-key".padEnd(32, "x"));
  await button("כניסה לסביבת העבודה").click();
  await page.getByText("יש לבדוק את מפתח הגישה ולנסות שוב.", {exact:true}).waitFor();
  await dialog.waitFor();
  const loginReport = await report.inputValue();
  ensure(loginReport.includes("GET /api/session") && loginReport.includes("HTTP 401") &&
    loginReport.includes("Submit sign-in") && loginReport.includes("HTTP error response received") &&
    loginReport.includes("application/json") && loginReport.includes("Chrome ") &&
    !loginReport.includes("invalid-fixture-key") && !loginReport.includes(FIXTURE_ROLE_KEY) &&
    !loginReport.includes(new URL(page.url()).origin), "Incorrect sign-in report");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], {origin:new URL(page.url()).origin});
  await dialog.getByRole("button", {name:"העתקת הפרומפט"}).click();
  ensure(await page.evaluate(() => navigator.clipboard.readText()) === loginReport, "Clipboard lost the diagnostic prompt");
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
  ensure(await accessKey.evaluate(node => node === document.activeElement && node.getAttribute("aria-invalid") === "true"),
    "Access-key error did not identify and focus the field");
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await message.waitFor();
  ensure((await button("אפשרויות שיחה").innerText()).trim() === "אפשרויות שיחה · בינוני", "The composer should name the settings action and show the current depth");
  async function checkDepthDrag(slider, rtl) {
    const box = await slider.boundingBox();
    const x = fraction => box.x + box.width * (rtl ? 1 - fraction : fraction);
    const y = box.y + box.height / 2;
    await page.mouse.click(x(.25), y);
    ensure(await slider.inputValue() === "1", "Clicking the track should select the nearest depth");
    await page.mouse.move(x(.25), y);
    await page.mouse.down();
    await page.mouse.move(x(1), y, {steps:8});
    ensure(await slider.inputValue() === "4", "Dragging toward the high end should update depth before release");
    await page.mouse.move(x(0), y, {steps:8});
    ensure(await slider.inputValue() === "0", "Reversing the drag should reach the low end");
    const thumb = slider.locator("..").locator(".depth-thumb");
    await page.mouse.move(x(.58), y, {steps:6});
    const held = await thumb.boundingBox();
    ensure(Math.abs(held.x + held.width / 2 - x(.58)) < 2, "The thumb should follow the pointer between stops");
    await page.mouse.up();
    ensure(await slider.inputValue() === "2", "Release should retain the selected depth");
    await page.waitForFunction(center => {
      const rect = document.querySelector(".depth-thumb").getBoundingClientRect();
      return Math.abs(rect.x + rect.width / 2 - center) < 2;
    }, x(.5));
  }
  await button("אפשרויות שיחה").click();
  const hebrewDepth = page.getByRole("slider", {name:"רמת העמקה", exact:true});
  await checkDepthDrag(hebrewDepth, true);
  await hebrewDepth.press("Escape");
  const screenshot = FIXTURE_HOME_SCREENSHOT_PATH;
  const mobileHomeScreenshot = FIXTURE_HOME_MOBILE_SCREENSHOT_PATH;
  if (screenshot || mobileHomeScreenshot) {
    await page.emulateMedia({colorScheme: "light"});
    await page.evaluate(() => document.activeElement.blur());
    await page.mouse.move(0, 0);
    await page.setViewportSize({width: 1440, height: 900});
    if (screenshot) await page.screenshot({path: screenshot, animations: "disabled"});
    if (mobileHomeScreenshot) {
      await page.setViewportSize({width: 390, height: 844});
      await page.screenshot({path: mobileHomeScreenshot, animations: "disabled"});
      await page.setViewportSize({width: 1440, height: 900});
    }
  }
  const starter = button("תכנון משימה");
  await starter.focus();
  await starter.press("Enter");
  ensure((await message.inputValue()).trim() && await message.evaluate(node => document.activeElement === node),
    "A starter did not place a draft in the focused composer");
  ensure(!posts.some(path => path.endsWith("/conversations") || path.endsWith("/messages")),
    "Choosing a starter sent or persisted the prompt");
  const starterDraft = await message.inputValue();
  const toolsLauncher = page.locator(".top .tool-launch");
  const toolsDirectory = page.getByRole("dialog", {name: "כלי עבודה", exact: true});
  const closeTools = toolsDirectory.getByRole("button", {name: "סגירת כלי העבודה", exact: true});
  const railTools = page.locator("#relay-sidebar button").filter({hasText: /^כלי עבודה$/});
  ensure(!await railTools.count(), "The chat sidebar duplicated the header's work tools launcher");
  await toolsLauncher.press("Enter");
  await toolsDirectory.waitFor();
  ensure(await toolsDirectory.getByRole("button", {name: "סביבת עבודה", exact: true}).isVisible(),
    "Tool directory did not expose the workspace from the chat header");
  ensure(await toolsDirectory.locator(".work-tool-card").evaluateAll(cards => cards.every(card =>
    document.getElementById(card.getAttribute("aria-describedby"))?.textContent.trim())),
    "A work tool is missing its description");
  ensure(await closeTools.evaluate(node => node === document.activeElement),
    "Opening work tools did not focus the dialog");
  const toolSearch = toolsDirectory.getByRole("searchbox", {name:"חיפוש כלי", exact:true});
  await toolSearch.fill("סביבת עבודה");
  ensure(await toolsDirectory.getByRole("button", {name:"סביבת עבודה", exact:true}).isVisible() &&
    !(await toolsDirectory.getByRole("button", {name:"תפעול", exact:true}).isVisible()),
    "Searching work tools did not keep only matching tools available");
  await toolSearch.press("ArrowDown");
  ensure(await toolsDirectory.getByRole("button", {name:"סביבת עבודה", exact:true})
    .evaluate(node => node === document.activeElement), "ArrowDown did not focus the first matching tool");
  await toolSearch.fill("אין כלי תואם");
  ensure(await toolsDirectory.getByRole("status").isVisible() &&
    (await toolsDirectory.locator(".work-tool-card:visible").count()) === 0,
    "An empty tool search did not explain that there were no matches");
  await closeTools.focus();
  await page.keyboard.press("Escape");
  await toolsDirectory.waitFor({state: "hidden"});
  ensure(await toolsLauncher.evaluate(node => node === document.activeElement) && await message.inputValue() === starterDraft,
    "Closing work tools lost focus or changed the draft");
  await toolsLauncher.click();
  await toolSearch.fill("");
  await toolSearch.press("Enter");
  ensure(await toolsDirectory.isVisible(), "Submitting an empty tool search navigated unexpectedly");
  await toolSearch.fill("סביבת עבודה");
  await toolSearch.press("Enter");
  await page.locator('.shell[data-page="workspace"]').waitFor();
  const projectField = page.getByLabel("פרויקט", {exact:true});
  await projectField.fill("another-project");
  await projectField.press("Tab");
  ensure(await projectField.inputValue() === "another-project" && await page.locator(".shell").getAttribute("data-page") === "workspace",
    "Leaving the project field unexpectedly navigated");
  await button("חזרה לשיחה").click();
  await message.waitFor();
  ensure(await message.inputValue() === starterDraft, "Returning from tools lost the draft");
  await button("שיחה חדשה").click();
  ensure(!posts.some(path => path.endsWith("/conversations")), "New chat eagerly created a history entry");
  await button("הגדרות").click();
  const appearance = page.getByRole("combobox", {name: "מראה", exact: true});
  await appearance.selectOption("dark");
  ensure(await page.locator("html").getAttribute("data-theme") === "dark", "Dark selection was ignored");
  await page.reload();
  await page.getByLabel("מפתח גישה", {exact: true}).waitFor();
  ensure(await page.locator("html").getAttribute("data-theme") === "dark", "Manual theme was lost on reload");
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await button("הגדרות").click();
  await appearance.selectOption("light");
  ensure(await page.locator("html").getAttribute("data-theme") === "light", "Light selection was ignored");
  await appearance.selectOption("system");
  await page.emulateMedia({colorScheme: "dark"});
  await page.waitForFunction(() => document.documentElement.dataset.theme === "dark");
  await page.emulateMedia({colorScheme: "light"});
  await page.waitForFunction(() => document.documentElement.dataset.theme === "light");
  await button("הגדרות").click();

  await page.setViewportSize({width: 320, height: 568});
  await button("אפשרויות שיחה").click();
  ensure(await page.locator("#chat-options").evaluate(node => {
    const bounds = node.getBoundingClientRect();
    return bounds.left >= 0 && bounds.right <= innerWidth;
  }), "Composer options overflowed the smallest phone viewport");
  await page.keyboard.press("Escape");
  await page.setViewportSize({width: 390, height: 844});
  // Observe motion in both directions. The visual state changes before keyboard focus is handed back.
  await page.evaluate(() => {
    window.drawerMotions = [];
    const rail = document.getElementById("relay-sidebar");
    const observer = new MutationObserver(() => {
      for (const animation of rail.getAnimations()) {
        if (window.drawerMotions.includes(animation) || !animation.effect.getKeyframes().some(frame => frame.transform)) continue;
        window.drawerMotions.push(animation);
      }
    });
    observer.observe(rail, {attributes: true});
  });
  const opener = button("פתיחת סרגל הצד");
  await opener.focus();
  await opener.press("Enter");
  const drawer = page.getByRole("dialog", {name: "סרגל הצד", exact: true});
  await drawer.waitFor();
  ensure(await drawer.evaluate(node => node.contains(document.activeElement)), "Drawer did not receive keyboard focus");
  await page.keyboard.press("Shift+Tab");
  ensure(await drawer.evaluate(node => node.contains(document.activeElement)), "Backward tab escaped the drawer");
  await page.waitForFunction(() => window.drawerMotions.length === 1);
  ensure(!await railTools.count(), "The mobile drawer duplicated the header's work tools launcher");
  ensure(await drawer.evaluate(node => {
    const mark = node.querySelector(".brand .mark").getBoundingClientRect();
    const word = node.querySelector(".brand > span").getBoundingClientRect();
    return mark.left > word.right &&
      Math.abs((mark.top + mark.bottom) / 2 - (word.top + word.bottom) / 2) <= 1;
  }), "The logo and wordmark are misaligned in the RTL drawer");
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => window.drawerMotions.length === 2);
  await drawer.waitFor({state: "hidden"});
  ensure(await opener.evaluate(node => document.activeElement === node), "Escape lost the drawer opener focus");

  await toolsLauncher.click();
  await toolsDirectory.waitFor();
  ensure(await toolsDirectory.evaluate(node => {
    const {left, right, top, bottom} = node.getBoundingClientRect();
    return left >= 0 && top >= 0 && right <= innerWidth && bottom <= innerHeight && node.scrollWidth === node.clientWidth;
  }), "The tools directory overflows the mobile viewport");
  if (FIXTURE_WORK_TOOLS_SCREENSHOT_PATH) {
    await page.screenshot({path: FIXTURE_WORK_TOOLS_SCREENSHOT_PATH, animations: "disabled"});
  }
  await page.keyboard.press("Escape");
  await toolsDirectory.waitFor({state: "hidden"});
  ensure(await toolsLauncher.evaluate(node => document.activeElement === node),
    "Closing the mobile tools directory should return focus to the header launcher");

  await page.emulateMedia({reducedMotion: "reduce"});
  await opener.press("Enter");
  await drawer.waitFor();
  ensure(await drawer.evaluate(node => !node.getAnimations().length), "Reduced motion animated the drawer opening");
  await page.keyboard.press("Escape");
  await drawer.waitFor({state: "hidden"});
  ensure(await page.evaluate(() => window.drawerMotions.length === 2), "Reduced motion animated the drawer closing");
  await page.emulateMedia({reducedMotion: "no-preference"});

  await shell.account("English");
  const options = button("Chat options");
  await options.focus();
  await options.press("Enter");
  const strength = page.getByRole("slider", {name:"Depth level", exact:true});
  ensure(await strength.inputValue() === "2" && await strength.evaluate(node => node === document.activeElement),
    "Opening the menu should focus the default medium depth");
  await checkDepthDrag(strength, false);
  await strength.press("Home");
  for (const [index, label] of ["Quick", "Light", "Medium", "Deep", "High"].entries()) {
    if (index) await strength.press("ArrowRight");
    ensure(await strength.inputValue() === String(index) && await strength.getAttribute("aria-valuetext") === label,
      `Keyboard selection should announce depth ${label}`);
  }
  await strength.hover();
  await page.mouse.wheel(0, 100);
  await page.waitForFunction(() => document.querySelector(".depth-picker input").getAttribute("aria-valuetext") === "Deep");
  ensure((await options.innerText()).trim() === "Chat options · Deep", "Wheel selection did not update the composer");
  await strength.press("End");
  await page.getByText("Choose a specific mode", {exact:true}).click();
  const picker = page.getByRole("combobox", {name: "Execution mode", exact: true});
  await picker.focus();
  // Native select type-ahead commits the visible Direct response option on macOS and Linux.
  await picker.press("d");
  ensure(await options.getAttribute("aria-expanded") === "false", "Selecting a mode kept the menu open");
  await shell.account("עברית");
  const line = "מה אפשר לעשות כאן?";
  const prompt = line + "\nסכם בקצרה";
  await message.fill(line);
  await message.press("Shift+Enter");
  await message.pressSequentially("סכם בקצרה");
  ensure(await message.inputValue() === prompt && !posts.some(path => path.endsWith("/messages")),
    "Shift+Enter did not preserve a multiline draft");
  await page.route("**/conversations/*/messages", route => route.fulfill({
    status: 503, json: {detail: "Fixture temporarily unavailable"},
  }), {times: 1});
  let releaseCreation;
  const holdCreation = new Promise(resolve => { releaseCreation = resolve; });
  await page.route("**/projects/default/conversations", async route => {
    if (route.request().method() === "POST") await holdCreation;
    await route.continue();
  });
  const creating = page.waitForRequest(request => request.method() === "POST" && request.url().endsWith("/conversations"));
  await message.press("Enter");
  await creating;
  await message.press("Enter");
  releaseCreation();
  await page.getByText("Fixture temporarily unavailable", {exact: true}).waitFor();
  await dialog.waitFor();
  const sendReport = await report.inputValue();
  ensure(sendReport.includes("POST /api/projects/{id}/conversations/{id}/messages") && sendReport.includes("HTTP 503") &&
    sendReport.includes("Send chat message") && !sendReport.includes(prompt) && !sendReport.includes(FIXTURE_ROLE_KEY) &&
    !sendReport.includes("Fixture temporarily unavailable"), "Missing context or private text in the default report");
  await dialog.getByRole("checkbox").check();
  ensure((await report.inputValue()).includes("Fixture temporarily unavailable"), "Could not include the original error");
  await dismiss();
  ensure(await message.inputValue() === prompt, "First submission failure discarded the draft");
  ensure(posts.filter(path => path.endsWith("/conversations")).length === 1,
    "The first submission created more than one conversation");
  await page.waitForFunction(() => !document.querySelector(".chat-send").disabled);
  await message.press("Enter");
  // A streaming preview can appear while the composer is still busy. Continue
  // to the next turn only after this answer is committed to the transcript.
  const savedAnswers = page.locator(".assistant-message[data-message-id]");
  await savedAnswers.first().waitFor();
  const attempts = posts.filter(path => path.endsWith("/messages"));
  ensure(attempts.length === 2 && attempts[0] === attempts[1] &&
    posts.filter(path => path.endsWith("/conversations")).length === 1 &&
    await page.locator(".user-message").count() === 1, "Retry duplicated a conversation or message");
  ensure(modes.length === 2 && modes.every(mode => mode === "direct"), "Keyboard-selected mode did not reach both submissions");
  ensure(strengths.length === 2 && strengths.every(value => value === "strong"), "Retry lost its chosen strength");
  const details = page.locator("summary").filter({hasText: /^תוכנית ביצוע/});
  await details.waitFor();
  ensure(!await details.evaluate(node => node.parentElement.open), "Run details were open by default");
  await details.click();
  await page.getByText("גודל הצוות · 0 מתוך 4 תתי־סוכנים · חזק", {exact:true}).waitFor();
  await details.click();
  // A long user turn overflows the transcript. A reader at the end should follow the reply.
  const transcript = page.locator(".chat-scroll");
  await message.fill("פרט את השלבים. ".repeat(45));
  await message.press("Enter");
  const activity = page.locator('.run-status[data-active="true"]');
  await activity.waitFor();
  const activePlan = page.locator(".chat-run-details").nth(1);
  ensure(!await activePlan.evaluate(node => node.open), "Technical details opened without a request");
  ensure(await activity.evaluate(node => getComputedStyle(node, "::before").animationName !== "none"),
    "An active run did not show its working indicator");
  await page.emulateMedia({reducedMotion: "reduce"});
  ensure(await activity.evaluate(node => getComputedStyle(node, "::before").animationName === "none"),
    "Reduced motion left the active status pulsing");
  await savedAnswers.nth(1).waitFor();
  ensure(!await activePlan.evaluate(node => node.open), "Execution plan stayed open after the reply arrived");
  const panels = page.locator(".transcript > .chat-run");
  ensure(await panels.count() === 2 && await panels.evaluateAll(nodes => nodes.every(node =>
    node.nextElementSibling?.matches(".assistant-message") && node.previousElementSibling?.matches(".user-message"))),
  "Each completed turn should contain its own plan before the reply");
  await page.emulateMedia({reducedMotion: "no-preference"});
  ensure(await transcript.evaluate(node => node.scrollHeight > node.clientHeight &&
    node.scrollHeight - node.clientHeight - node.scrollTop <= 80), "Transcript did not follow the latest reply");

  // While a reader is inspecting older messages, an arriving reply must not jump to the bottom.
  await shell.mode("auto");
  await message.fill("סכם בקצרה.");
  // Hold the first run snapshot until the reader has scrolled. Under load the
  // response can otherwise render between the user-turn assertion and the scroll.
  let releaseSnapshot;
  const readerReady = new Promise(resolve => { releaseSnapshot = resolve; });
  await page.route("**/conversations/*/runs/*", async route => {
    await readerReady;
    await route.continue();
  }, {times:1});
  await message.press("Enter");
  try {
    await page.locator(".user-message").nth(2).waitFor();
    await transcript.evaluate(node => { node.scrollTop = 0; });
  } finally {
    releaseSnapshot();
  }
  await page.locator(".assistant-message").nth(2).waitFor();
  ensure(await transcript.evaluate(node => node.scrollTop < 80), "Incoming reply displaced the reader");
  ensure(modes.at(-1) === "auto" && strengths.at(-1) === "strong", "Automatic route lost its team cap");
  // Mock can stream a partial third answer before its final verification fails.
  const thirdRun = page.locator(".chat-run").nth(2);
  await thirdRun.locator('.run-status[data-active="false"]').waitFor({state:"attached"});
  if (await thirdRun.locator(".badge.failed").count()) {
    await dialog.waitFor();
    ensure((await report.inputValue()).includes("verification_failed"), "Missing final verification error");
    await dismiss();
  }
  await button("מעבר להודעה האחרונה").click();
  ensure(await transcript.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop <= 80),
    "Jump to latest did not reveal the newest reply");
  const usable = (direction) => message.evaluate((node, dir) => {
    const rect = node.getBoundingClientRect();
    return document.documentElement.dir === dir && document.documentElement.scrollWidth <= innerWidth &&
      rect.top >= 0 && rect.bottom <= innerHeight && rect.width >= 160;
  }, direction);
  ensure(await usable("rtl"), "Hebrew mobile composer overflowed or was outside the viewport");

  await shell.account("English");
  const englishMessage = page.getByRole("textbox", {name: "Message Relay", exact: true});
  await englishMessage.waitFor();
  ensure(await englishMessage.evaluate(node => document.documentElement.dir === "ltr" &&
    document.documentElement.scrollWidth <= innerWidth && node.getBoundingClientRect().bottom <= innerHeight),
    "English mobile composer overflowed or was outside the viewport");
  await shell.account("עברית");
  await page.locator('.chat-run').nth(2).locator('.run-status[data-active="false"]').waitFor({state:"attached"});
  // The server accepts the message but its response and the first transcript check are lost.
  // Retrying must recover the accepted turn without a second POST.
  const recoveryPrompt = "סיכום לאחר ניתוק";
  const sendCount = () => posts.filter(path => path.endsWith("/messages")).length;
  const beforeRecovery = sendCount();
  await page.route("**/conversations/*/messages", async route => {
    const accepted = await route.fetch();
    ensure(accepted.status() === 202, "The lost-response fixture did not accept the turn");
    await page.route(route.request().url().replace(/\/messages$/, ""),
      check => check.abort("failed"), {times:1});
    await route.abort("failed");
  }, {times:1});
  await message.fill(recoveryPrompt);
  await message.press("Enter");
  await dialog.waitFor();
  await page.waitForFunction(() => document.querySelector(".error-report textarea")?.value.match(/Network request/g)?.length >= 2);
  const lostReport = await report.inputValue();
  const lastObservation = lostReport.lastIndexOf("בקשות אחרונות בפעולה הזו");
  const trace = lostReport.slice(lastObservation);
  ensure(lastObservation >= 0 && trace.includes("No HTTP response observed") &&
    trace.indexOf("POST /api/projects/{id}/conversations/{id}/messages") >= 0 &&
    trace.indexOf("POST /api/projects/{id}/conversations/{id}/messages") <
      trace.indexOf("GET /api/projects/{id}/conversations/{id}") &&
    lostReport.includes("mode: auto") && !lostReport.includes(recoveryPrompt),
    "The lost send and failed read should share an ordered, private diagnostic trail");
  await dismiss();
  // The recovered Mock run can also reach its terminal verification failure while the draft is open.
  await page.addLocatorHandler(dialog, async () => {
    const run = await report.inputValue();
    ensure(run.includes("Conversation run failed · verification_failed") && run.includes("status: failed") &&
      run.includes("updated_at: ") && !run.includes(recoveryPrompt), "Unexpected recovery error");
    await dismiss();
  });
  await page.locator(".user-message").getByText(recoveryPrompt, {exact:true}).waitFor();
  ensure(await message.inputValue() === recoveryPrompt, "A matching message must not silently clear another writer's draft");
  await button("שימוש בהודעה הקיימת").click();
  await page.waitForFunction(() => !document.querySelector(".conversation-composer textarea").value);
  ensure(sendCount() === beforeRecovery + 1, "Retry sent an already accepted message twice");
  await shell.account("יציאה");
  await page.removeLocatorHandler(dialog);
  ensure(!errors.length, "Conversation shell raised errors: " + errors.join(" | "));
  await page.route("**/api/session", route => route.fulfill({contentType:"application/json", body:"{"}), {times:1});
  await accessKey.fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await dialog.waitFor();
  ensure((await report.inputValue()).includes("Reading JSON response · SyntaxError · HTTP 200"), "Missing JSON failure");
  await dismiss();

  await page.evaluate(() => { setTimeout(() => { throw new TypeError("private runtime fixture"); }); });
  await dialog.waitFor();
  ensure((await report.inputValue()).includes("JavaScript · TypeError") &&
    !(await report.inputValue()).includes("private runtime fixture"), "Incorrect runtime error report");
  await dismiss();
  await page.evaluate(() => { void Promise.reject(new RangeError("private rejection fixture")); });
  await dialog.waitFor();
  ensure((await report.inputValue()).includes("Unhandled promise rejection · RangeError"), "Missing rejected promise");
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {value:undefined, configurable:true});
    document.execCommand = () => false;
  });
  await dialog.getByRole("button", {name:"העתקת הפרומפט"}).click();
  await dialog.getByText("הפרומפט מסומן. אפשר להעתיק אותו ידנית.").waitFor();
  ensure(await report.evaluate(node => node.selectionStart === 0 && node.selectionEnd === node.value.length),
    "Manual copy fallback did not select the report");
  await dismiss();
  await page.evaluate(() => { void Promise.reject(new DOMException("Cancelled", "AbortError")); });
  await page.waitForFunction(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)))));
  ensure(!await dialog.isVisible(), "Expected cancellation opened an error report");
  return "RELAY_CHAT_SHELL_PASS";
}
