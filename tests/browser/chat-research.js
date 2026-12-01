async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(12000);
  const ensure = (ok, message) => { if (!ok) throw Error(message); };
  const base = new URL("/api/projects", page.url()).href;
  const project = "chat-research";
  const integrations = base + "/" + project + "/integrations";
  const headers = {Authorization: "Bearer " + FIXTURE_ROLE_KEY};
  async function setup(url, data, method = "POST") {
    const response = await page.request.fetch(url, {method, headers, data});
    ensure(response.ok(), "Research setup failed: " + response.status());
  }
  async function signIn() {
    await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
    await page.getByRole("button", {name: "כניסה לסביבת העבודה", exact: true}).click();
  }
  const sources = [
    {host: "atlas.example.org", url: "https://atlas.example.org/census", title: "מפקד הציפורים הארצי"},
    {host: "field.example.org", url: "https://field.example.org/observations", title: "יומן התצפיות בשמורה"},
  ];
  await setup(base, {id: project, title: "תצפיות טבע"});
  await setup(integrations, {id: "public-web", kind: "web",
    config: {search_provider: "brave", allowed_hosts: sources.map(source => source.host)}});
  await setup(integrations + "/public-web/credential", {secret: "synthetic-browser-search-credential"}, "PUT");
  await setup(integrations + "/public-web/state", {enabled: true});
  await page.emulateMedia({colorScheme:"light", reducedMotion:"reduce"});
  await signIn();
  await shell.savedProject(project);
  const prompt = "מהן התוצאות העדכניות של מפקד הציפורים?";
  const draft = page.getByRole("textbox", {name: "הודעה ל־Relay", exact: true});
  await draft.fill(prompt);
  await draft.press("Enter");
  const review = page.locator(".integration-approval");
  await review.getByText("ארגומנטים מדויקים לבקשה").waitFor();
  ensure((await review.innerText()).includes(prompt), "Missing search query in chat review");
  const activity = page.locator(".chat-web-activity");
  ensure(!(await activity.isVisible()), "Browser announced work before the administrator approved");
  await page.setViewportSize({width:390, height:844});
  await review.getByRole("button", {name: "אישור והפעלה"}).click();
  const followUp = "שאלת המשך בטיוטה";
  await draft.fill(followUp);
  for (const [stage, host] of [["search", "api.search.brave.com"], ...sources.map(source => ["fetch", source.host])]) {
    await page.locator('.chat-web-activity[data-stage="' + stage + '"]').filter({hasText: host}).waitFor();
    const fits = await activity.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth);
    ensure(fits, "Live activity exceeded the mobile viewport at " + host);
    ensure(await draft.evaluate(el => document.activeElement === el) && await draft.inputValue() === followUp,
      "Activity moved composer focus or changed the draft at " + host);
  }
  const answer = page.locator(".assistant-message").last();
  await answer.getByText(/נרשמו 17 מינים/).first().waitFor();
  await activity.waitFor({state:"hidden"});
  const disclosure = answer.locator("details.chat-sources");
  const summary = disclosure.locator("summary");
  await summary.waitFor();
  ensure(!await disclosure.evaluate(el => el.open), "Sources expanded automatically");
  for (const source of sources) await answer.locator('.chat-citation[href="' + source.url + '"]').waitFor();
  await summary.focus();
  await summary.press("Enter");
  for (const source of sources) {
    const card = disclosure.locator('.chat-source-card[href="' + source.url + '"]');
    await card.waitFor();
    ensure((await card.innerText()).includes(source.host) && (await card.innerText()).includes(source.title),
      "Expanded source lost its destination or title");
  }
  ensure(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Expanded mobile sources overflowed");
  await summary.press("Space");
  ensure(!await disclosure.evaluate(el => el.open), "Space did not collapse the sources");
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation(prompt);
  await summary.waitFor();
  ensure(!await disclosure.evaluate(el => el.open), "Restored source disclosure opened on its own");
  await summary.click();
  await disclosure.locator('.chat-source-card[href="' + sources[1].url + '"]').waitFor();
  const screenshot = FIXTURE_SOURCES_SCREENSHOT;
  if (screenshot) {
    await page.setViewportSize({width: 1280, height: 920});
    await summary.scrollIntoViewIfNeeded();
    await summary.evaluate(el => el.blur());
    await page.screenshot({path: screenshot, animations:"disabled", style:"#notice {visibility:hidden}"});
  }
  await page.emulateMedia({colorScheme:"dark", reducedMotion:"reduce"});
  await shell.account("English");
  await summary.getByText(/2 sources/i).waitFor();
  ensure(await page.locator("html").getAttribute("data-theme") === "dark", "Dark appearance was not applied");
  ensure(errors.length === 0, errors.join(" | "));
  return "RELAY_CHAT_RESEARCH_PASS";
};
