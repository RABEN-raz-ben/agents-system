async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const button = name => page.getByRole("button", {name, exact:true});
  const composer = page.getByRole("textbox", {name:"הודעה ל־Relay", exact:true});
  const prompt = "כתוב שלום בעברית";
  const preview = page.locator("[data-streaming-answer] .message-text");
  const verifyPreview = async () => {
    const heading = preview.getByRole("heading", {name:"שלום", level:4});
    await heading.waitFor();
    await preview.locator("li strong").filter({hasText:/^יתרון$/}).waitFor();
    if (!await heading.evaluate(node => getComputedStyle(node).direction === "rtl"))
      throw Error("Partial Hebrew output should read right to left");
  };
  const login = async () => {
    await page.getByLabel("מפתח גישה", {exact:true}).fill(FIXTURE_ROLE_KEY);
    await button("כניסה לסביבת העבודה").click();
    await composer.waitFor();
  };
  page.setDefaultTimeout(9000);
  await page.setViewportSize({width:390, height:844});
  await login();
  await shell.mode("direct");
  let streamFailures = 0;
  const interruptedStream = "**/runs/*/stream?*";
  await page.route(interruptedStream, route => {
    return ++streamFailures === 1
      ? route.fulfill({status:503, contentType:"text/plain", body:"private startup issue"})
      : route.fulfill({contentType:"text/event-stream", body:"data: private broken event\n\n"});
  }, {times:3});
  await composer.fill(prompt);
  const submitted = page.waitForResponse(response =>
    response.request().method() === "POST" && response.url().endsWith("/messages"));
  await composer.press("Enter");
  const first = await submitted;
  const conversationUrl = first.url().replace(/\/messages$/, "");
  const previousRun = conversationUrl + "/runs/" + (await first.json()).id;
  const dialog = page.getByRole("dialog", {name:"דוח שגיאה לקודקס"});
  await dialog.waitFor();
  await page.waitForFunction(() => document.querySelector(".error-report textarea")?.value.includes("Consecutive failures: 3"));
  const diagnostic = await dialog.getByRole("textbox").inputValue();
  const session = await page.request.get(new URL("/api/session", page.url()).href,
    {headers:{Authorization:"Bearer " + FIXTURE_ROLE_KEY}});
  const {report_build:build} = await session.json();
  if (!diagnostic.includes("https://github.com/RABEN-raz-ben/agents-system") ||
      !diagnostic.includes("backend/conversations.py") || !diagnostic.includes("TESTING.md") ||
      !diagnostic.includes("tests/browser/run.py --flow chat-streaming") ||
      !diagnostic.includes("Relay " + build.version) ||
      !(build.commit ? diagnostic.includes(build.commit) : diagnostic.includes("קומיט השרת אינו זמין בדוח הזה")) ||
      diagnostic.includes(prompt) || diagnostic.includes(FIXTURE_ROLE_KEY) ||
      diagnostic.includes(new URL(page.url()).origin))
    throw Error("The copied report is missing its standalone source and reproduction context or exposed local data");
  if (streamFailures !== 3 || !diagnostic.includes("GET /api/projects/{id}/conversations/{id}/runs/{id}/stream") ||
      !diagnostic.includes("HTTP 503") || !diagnostic.includes("SyntaxError · HTTP 200") ||
      !diagnostic.includes("Decoding an event as JSON") || !diagnostic.includes("text/event-stream") ||
      diagnostic.includes("private broken event") || diagnostic.includes(previousRun.split("/").at(-1)) ||
      diagnostic.includes("?after="))
    throw Error("The event stream report lost the failure stage, retry outcome, or privacy boundary");
  await dialog.getByRole("button", {name:"סגירה"}).click();
  await button("חיבור מחדש לעדכונים").click();
  await verifyPreview();
  await page.reload();
  await login();
  await shell.conversation(prompt);
  await verifyPreview();
  await preview.evaluate(node => { window.firstAnswerBubble = node.parentElement; });
  const finishAnswer = async () => {
    const released = await page.request.post(new URL("/fixture/release", page.url()).href,
      {headers:{Authorization:"Bearer " + FIXTURE_ROLE_KEY}});
    if (!released.ok()) throw Error("Fixture failed to release its second output chunk");
  };
  await finishAnswer();
  const final = page.locator(".assistant-message:not([data-streaming-answer]) .reply-markdown");
  await final.locator("strong").filter({hasText:/^עולם$/}).waitFor();
  if (await final.locator("li").innerText() !== "יתרון עם עולם" || await page.locator(".assistant-message").count() !== 1 ||
      !await final.evaluate(node => node.parentElement === window.firstAnswerBubble))
    throw Error("Completed answer must replace its partial content in the same bubble");

  // Reopen the finished turn. Let its final status read trigger a transcript refresh
  // only after the next submission has already requested its own transcript.
  let allowPreviousStatus, allowSubmitTranscript;
  const submitRead = new Promise(resolve => { allowPreviousStatus = resolve; });
  const overlappingRead = new Promise(resolve => { allowSubmitTranscript = resolve; });
  let previousStream = false;
  page.on("request", request => {
    if (request.url().startsWith(previousRun + "/stream?")) previousStream = true;
  });
  await page.route(previousRun, async route => {
    if (!previousStream) return route.continue();
    const response = await route.fetch();
    await submitRead;
    await route.fulfill({response});
  });
  const finalStatusRead = page.waitForRequest(request => previousStream && request.url() === previousRun);
  await shell.conversation(prompt);
  await finalStatusRead;

  let transcriptReads = 0;
  await page.route(conversationUrl, async route => {
    const order = ++transcriptReads;
    if (order > 2) return route.continue();
    if (order === 1) allowPreviousStatus();
    else allowSubmitTranscript();
    const response = await route.fetch();
    if (order === 1) await overlappingRead;
    // The winning snapshot reaches the UI after the submit handler has finished.
    else await page.waitForFunction(() => document.querySelector(".chat-sending")?.textContent === "");
    await route.fulfill({response});
  });
  await shell.mode("direct");
  await composer.fill("כתוב שוב");
  await composer.press("Enter");
  await verifyPreview();
  if (transcriptReads < 2) throw Error("The previous watcher and the follow-up must both refresh the conversation");
  await page.unroute(conversationUrl);
  await page.unroute(previousRun);
  await finishAnswer();
  await final.nth(1).locator("strong").filter({hasText:/^עולם$/}).waitFor();
  await composer.fill("כתוב פעם נוספת");
  await composer.press("Enter");
  await verifyPreview();
  await page.locator(".chat-compose-controls .danger").click();
  await page.getByText("התשובה נקטעה", {exact:true}).waitFor();
  await verifyPreview();
  return "RELAY_CHAT_STREAMING_PASS";
}
