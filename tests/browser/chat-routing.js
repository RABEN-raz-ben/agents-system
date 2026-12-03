async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(12000);
  const ensure = (ok, message) => { if (!ok) throw Error(message); };
  const base = new URL("/api/projects", page.url()).href;
  const project = "chat-routing";
  const headers = {Authorization: "Bearer " + FIXTURE_ROLE_KEY};
  async function setup(url, data) {
    const response = await page.request.post(url, {headers, data});
    ensure(response.ok(), "Research setup failed: " + response.status());
  }
  async function signIn() {
    await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
    await page.getByRole("button", {name: "כניסה לסביבת העבודה", exact: true}).click();
  }
  await setup(base, {id: project, title: "ניתוב שיחה"});
  await setup(base + "/" + project + "/integrations/chat-search/policy",
    {enabled:true, expanded_discovery:true, adaptive_research:true, secondary_search:true});
  await signIn();
  await shell.savedProject(project);
  const draft = page.getByRole("textbox", {name:"הודעה ל־Relay", exact:true});
  const newChat = page.getByRole("button", {name:"שיחה חדשה", exact:true});
  const retry = page.getByRole("button", {name:"שליחה שוב", exact:true});
  const reject = page.getByRole("button", {name:"דחיית הפעולה", exact:true});
  const latestReply = page.locator(".assistant-message").last();
  async function approvals() {
    const response = await page.request.get(base + "/" + project + "/integrations", {headers});
    ensure(response.ok(), "Could not read the project approvals");
    return (await response.json()).approvals.length;
  }
  async function sendMessage(text) {
    await draft.fill(text);
    await draft.press("Enter");
  }
  async function checkNoEvidence(text) {
    await latestReply.locator(".reply-markdown > p").filter({hasText:text}).waitFor();
    ensure(!await latestReply.locator(".chat-citation, .chat-sources").count(), "Unavailable evidence became a citation");
    ensure(!await retry.count() && !await page.locator(".run-error").isVisible() &&
      !await page.locator(".error-report[open]").count(), "Provider exhaustion appeared as a failed turn");
  }
  const previousApprovals = await approvals();
  await newChat.click();
  await sendMessage("מה קורה?");
  await latestReply.locator(".reply-markdown > p").first().waitFor();
  ensure(await approvals() === previousApprovals, "A casual Hebrew greeting created a research approval");
  await newChat.click();
  await sendMessage("תספר לי חדשות מהיום");
  await page.locator('.chat-web-activity[data-stage="search"]').filter({hasText:"html.duckduckgo.com"}).waitFor();
  await checkNoEvidence("לא הצלחתי לאמת");
  await setup(base + "/" + project + "/integrations/chat-search/policy", {enabled:true, expanded_discovery:false});
  await newChat.click();
  const repeated = "Search the web for stork migration";
  await sendMessage(repeated);
  await checkNoEvidence("I could not verify");
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation(repeated);
  await checkNoEvidence("I could not verify");
  await sendMessage(repeated);
  await page.getByText("en.wikipedia.org", {exact:false}).filter({visible:true}).first().waitFor();
  await reject.click();
  const report = page.getByRole("dialog", {name:"דוח שגיאה לקודקס"});
  await report.waitFor();
  const diagnostic = await report.getByRole("textbox").inputValue();
  ensure(diagnostic.includes("research_denied") && diagnostic.includes("Conversation run failed"),
    "The declined research action produced an unexpected error report");
  await report.getByRole("button", {name:"סגירה", exact:true}).click();
  await retry.waitFor();
  await draft.fill("מה קורה?");
  await page.getByRole("button", {name:"שליחת הודעה", exact:true}).click();
  await page.locator(".assistant-message").nth(1).locator(".reply-markdown > p").first().waitFor();
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation(repeated);
  await page.locator(".user-message").filter({hasText:"מה קורה?"}).waitFor();
  ensure(await page.locator(".user-message").filter({hasText:repeated}).count() === 1 && !await retry.count(),
    "Replacing a denied turn removed the completed question or restored the denied duplicate");
  await page.locator(".assistant-message").first().getByText(/I could not verify/).waitFor();
  ensure(errors.length === 0, errors.join(" | "));
  return "RELAY_CHAT_ROUTING_PASS";
};
