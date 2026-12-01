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
  await composer.fill(prompt);
  await composer.press("Enter");
  await verifyPreview();
  await page.reload();
  await login();
  await shell.conversation(prompt);
  await verifyPreview();
  await preview.evaluate(node => { window.firstAnswerBubble = node.parentElement; });
  const released = await page.request.post(new URL("/fixture/release", page.url()).href,
    {headers:{Authorization:"Bearer " + FIXTURE_ROLE_KEY}});
  if (!released.ok()) throw Error("Fixture failed to release its second output chunk");
  const final = page.locator(".assistant-message:not([data-streaming-answer]) .reply-markdown");
  await final.locator("strong").filter({hasText:/^עולם$/}).waitFor();
  if (await final.locator("li").innerText() !== "יתרון עם עולם" || await page.locator(".assistant-message").count() !== 1 ||
      !await final.evaluate(node => node.parentElement === window.firstAnswerBubble))
    throw Error("Completed answer must replace its partial content in the same bubble");
  await shell.mode("direct");
  await composer.fill("כתוב שוב");
  await composer.press("Enter");
  await verifyPreview();
  await page.locator(".chat-compose-controls .danger").click();
  await page.getByText("התשובה נקטעה", {exact:true}).waitFor();
  await verifyPreview();
  return "RELAY_CHAT_STREAMING_PASS";
}
