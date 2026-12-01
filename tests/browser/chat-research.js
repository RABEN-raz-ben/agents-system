async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const base = new URL("/api/projects", page.url()).href;
  const project = "chat-research";
  const integrations = base + "/" + project + "/integrations";
  const headers = {Authorization: "Bearer " + FIXTURE_ROLE_KEY};
  async function setup(url, data) {
    const response = await page.request.post(url, {headers, data});
    if (!response.ok()) throw Error("Research setup failed: " + response.status());
  }
  await setup(base, {id: project, title: "Chat research"});
  await setup(integrations, {id: "public-web", kind: "web",
    config: {search_provider: "wikimedia", allowed_hosts: ["en.wikipedia.org"]}});
  await setup(integrations + "/public-web/state", {enabled: true});
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await page.getByRole("button", {name: "כניסה לסביבת העבודה", exact: true}).click();
  await shell.savedProject(project);
  const prompt = "מהן התוצאות העדכניות של מפקד הציפורים?";
  const draft = page.getByRole("textbox", {name: "הודעה ל־Relay", exact: true});
  await draft.fill(prompt);
  await draft.press("Enter");
  const review = page.locator(".integration-approval");
  await review.getByText("ארגומנטים מדויקים לבקשה").waitFor();
  if (!(await review.innerText()).includes(prompt)) throw Error("Missing search query in chat review");
  await review.getByRole("button", {name: "אישור והפעלה"}).click();
  const answer = page.locator(".assistant-message").last();
  await answer.getByText(/exactly 17 brown birds/).first().waitFor();
  await answer.locator('a[href="https://en.wikipedia.org/wiki/Relay_fixture"]').waitFor();
  await review.getByRole("button", {name: "אישור והפעלה"}).waitFor({state: "detached"});
  if (errors.length) throw Error(errors.join(" | "));
  return "RELAY_CHAT_RESEARCH_PASS";
};
