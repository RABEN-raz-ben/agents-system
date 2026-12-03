async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(12000);
  const ensure = (ok, message) => { if (!ok) throw Error(message); };
  const base = new URL("/api/projects", page.url()).href;
  const project = "chat-research";
  const headers = {Authorization: "Bearer " + FIXTURE_ROLE_KEY};
  async function setup(url, data, method = "POST") {
    const response = await page.request.fetch(url, {method, headers, data});
    ensure(response.ok(), "Research setup failed: " + response.status());
  }
  async function signIn() {
    await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
    await page.getByRole("button", {name: "כניסה לסביבת העבודה", exact: true}).click();
  }
  const sourceLink = (url) => 'a.chat-source-card[href="' + url + '"]';
  const sourceRow = (listing, url) => listing.locator(".chat-source-list > li").filter({has: page.locator(sourceLink(url))});
  async function openPreview(listing, url) {
    const row = sourceRow(listing, url);
    await row.locator(".chat-source-preview-toggle").click();
    const preview = row.locator(".chat-source-preview");
    await preview.waitFor();
    return preview;
  }
  const sources = [
    {host: "atlas.example.org", url: "https://atlas.example.org/census", title: "מפקד הציפורים הארצי", passage: "נרשמו 17 מינים"},
    {host: "field.example.org", url: "https://field.example.org/observations", title: "יומן התצפיות בשמורה", passage: "בשלוש נקודות תצפית"},
  ];
  await setup(base, {id: project, title: "תצפיות טבע"});
  await page.emulateMedia({colorScheme:"light", reducedMotion:"reduce"});
  await signIn();
  await shell.savedProject(project);
  await shell.navigate("אינטגרציות");
  const policy = page.getByRole("checkbox", {name:"חיפוש אוטומטי כשצריך", exact:true});
  const links = page.getByRole("checkbox", {name:"מעקב אחרי קישורים מתוצאות החיפוש", exact:true});
  const adaptive = page.getByRole("checkbox", {name:"עומק מחקר לפי השאלה", exact:true});
  await policy.waitFor();
  ensure(!await policy.isChecked(), "A new project consented to automatic search without operator action");
  const updated = page.waitForResponse(reply => reply.url().endsWith("/integrations/chat-search/policy") && reply.request().method() === "POST");
  await policy.check();
  ensure((await updated).ok(), "Automatic search permission was not saved");
  await links.waitFor();
  ensure(await adaptive.isChecked(), "Automatic search did not save the displayed adaptive research scope");
  ensure(await links.isChecked(), "Automatic search did not save the displayed link scope");
  await page.getByRole("button", {name:"חזרה לשיחה", exact:true}).click();
  const prompt = "מהן התוצאות העדכניות של מפקד הציפורים?";
  const draft = page.getByRole("textbox", {name: "הודעה ל־Relay", exact: true});
  await page.setViewportSize({width:390, height:844});
  await draft.fill(prompt);
  await draft.press("Enter");
  const activity = page.locator(".chat-web-activity");
  const followUp = "שאלת המשך בטיוטה";
  await draft.fill(followUp);
  for (const [stage, host] of [["search", "html.duckduckgo.com"], ...sources.map(source => ["fetch", source.host])]) {
    await page.locator('.chat-web-activity[data-stage="' + stage + '"]').filter({hasText: host}).waitFor();
    const fits = await activity.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth);
    ensure(fits, "Live activity exceeded the mobile viewport at " + host);
    ensure(await draft.evaluate(el => document.activeElement === el) && await draft.inputValue() === followUp,
      "Activity moved composer focus or changed the draft at " + host);
  }
  const answer = page.locator(".assistant-message").last();
  await answer.locator(".reply-markdown > p").first().waitFor();
  await activity.waitFor({state:"hidden"});
  const disclosure = answer.locator("details.chat-sources");
  const summary = disclosure.locator("summary");
  await summary.waitFor();
  ensure(!await disclosure.evaluate(el => el.open), "Sources expanded automatically");
  ensure(!await disclosure.locator(".chat-source-retrieval").isVisible(), "Retrieval metadata appeared outside the closed sources");
  await summary.focus();
  await summary.press("Enter");
  await disclosure.locator(".chat-source-retrieval").waitFor();
  for (const source of sources) {
    await answer.locator('.chat-citation[href="' + source.url + '"]').waitFor({state:"attached"});
    const card = disclosure.locator(sourceLink(source.url));
    await card.waitFor();
    ensure((await card.innerText()).includes(source.host) && (await card.innerText()).includes(source.title),
      "Expanded source lost its destination or title");
    const preview = sourceRow(disclosure, source.url).locator(".chat-source-preview");
    await preview.waitFor({state:"attached"});
    ensure(!await preview.isVisible() && !(await card.innerText()).includes(source.passage),
      "Opening the source listing displayed an excerpt in a link row");
  }
  ensure(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Expanded mobile sources overflowed");

  await page.setViewportSize({width:1280, height:920});
  const atlas = disclosure.locator(sourceLink(sources[0].url));
  const atlasPreview = sourceRow(disclosure, sources[0].url).locator(".chat-source-preview");
  const fieldPreview = sourceRow(disclosure, sources[1].url).locator(".chat-source-preview");
  await atlas.hover();
  await atlasPreview.getByText(sources[0].passage, {exact:false}).waitFor();
  ensure(!await fieldPreview.isVisible() && !(await atlasPreview.innerText()).includes(sources[1].passage),
    "Hover displayed another source's excerpt");
  await summary.hover();
  await atlasPreview.waitFor({state:"hidden"});
  await summary.press("Tab");
  ensure(await atlas.evaluate(node => document.activeElement === node), "The source link was skipped in the tab order");
  await atlasPreview.waitFor();
  ensure(!await fieldPreview.isVisible(), "Keyboard focus displayed previews for multiple sources");

  const context = page.context();
  const landing = "Synthetic source document";
  await context.route(sources[0].url, route => route.fulfill({contentType:"text/plain", body: landing}));
  const [popup] = await Promise.all([page.waitForEvent("popup"), atlas.click()]);
  await popup.waitForURL(sources[0].url);
  await popup.getByText(landing, {exact:true}).waitFor();
  await popup.close();
  await context.unroute(sources[0].url);
  ensure(page.url().startsWith(new URL(base).origin), "Opening a source navigated the chat tab");
  await summary.hover();
  await summary.focus();
  await atlasPreview.waitFor({state:"hidden"});

  await page.setViewportSize({width:390, height:844});
  const device = await context.newCDPSession(page);
  await device.send("Emulation.setTouchEmulationEnabled", {enabled:true, maxTouchPoints:5});
  ensure(await page.evaluate(() => matchMedia("(pointer: coarse)").matches), "The preview touch check ran with a fine pointer");
  const touchToggle = sourceRow(disclosure, sources[1].url).locator(".chat-source-preview-toggle");
  async function tapPreviewControl() {
    await touchToggle.scrollIntoViewIfNeeded();
    const box = await touchToggle.boundingBox();
    await device.send("Input.dispatchTouchEvent", {type:"touchStart", touchPoints:[{x:box.x + box.width / 2, y:box.y + box.height / 2}]});
    await device.send("Input.dispatchTouchEvent", {type:"touchEnd", touchPoints:[]});
  }
  ensure((await touchToggle.getAttribute("aria-label")).includes("תצוגה מקדימה"), "The touch preview toggle had no Hebrew action label");
  await tapPreviewControl();
  await fieldPreview.getByText(sources[1].passage, {exact:false}).waitFor();
  ensure(await touchToggle.getAttribute("aria-expanded") === "true" && !await atlasPreview.isVisible(),
    "The touch control did not open only its own preview");
  ensure(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "The touch preview overflowed the mobile viewport");
  await tapPreviewControl();
  await fieldPreview.waitFor({state:"hidden"});
  ensure(await touchToggle.getAttribute("aria-expanded") === "false", "Closing the touch preview did not update its state");
  await device.send("Emulation.setTouchEmulationEnabled", {enabled:false});
  await device.detach();

  await summary.focus();
  await summary.press("Space");
  ensure(!await disclosure.evaluate(el => el.open), "Space did not collapse the sources");
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation(prompt);
  await summary.waitFor();
  ensure(!await disclosure.evaluate(el => el.open), "Restored source disclosure opened on its own");
  await summary.click();
  await disclosure.locator(sourceLink(sources[1].url)).waitFor();
  ensure(!await fieldPreview.isVisible(), "A restored source list started with an open preview");
  const screenshot = FIXTURE_SOURCES_SCREENSHOT;
  if (screenshot) {
    await page.setViewportSize({width: 1280, height: 920});
    await openPreview(disclosure, sources[0].url);
    await summary.scrollIntoViewIfNeeded();
    await page.locator(":focus").evaluate(el => el.blur());
    await page.screenshot({path: screenshot, animations:"disabled", style:"#notice {visibility:hidden}"});
  }
  await page.setViewportSize({width:1280, height:920});
  await page.locator("#relay-sidebar").waitFor({state:"visible"});
  await shell.navigate("אינטגרציות");
  ensure(await policy.isChecked(), "Project search permission disappeared after reload");
  ensure(await links.isChecked(), "Link following permission disappeared after reload");
  ensure(await adaptive.isChecked(), "Adaptive research permission disappeared after reload");
  const revoked = page.waitForResponse(reply => reply.url().endsWith("/integrations/chat-search/policy") && reply.request().method() === "POST");
  await links.uncheck();
  ensure((await revoked).ok(), "Independent link scope revocation failed");
  const saved = await page.request.get(base + "/" + project + "/integrations", {headers});
  const flags = (await saved.json()).features;
  ensure(flags.automatic_chat_search && flags.expanded_discovery && flags.adaptive_research && !flags.follow_links,
    "Revoking link following changed other search permissions");
  await page.getByRole("button", {name:"חזרה לשיחה", exact:true}).click();
  await page.getByRole("button", {name:"שיחה חדשה", exact:true}).click();
  await draft.fill("כמה גולים ברצלונה קיבלה במשחק האחרון?");
  await draft.press("Enter");
  async function checkFallbackMatch() {
    const url = "https://sport.example.org/match";
    const citation = '.chat-citation[href="' + url + '"]';
    const match = page.locator(".assistant-message").filter({has: page.locator(citation)}).last();
    await match.locator(".reply-markdown > p").filter({hasText: "אימות הממצא בפרסום עצמאי נוסף"}).waitFor();
    const listing = match.locator(".chat-sources");
    await listing.locator("summary").waitFor();
    await listing.locator("summary").click();
    const preview = sourceRow(listing, url).locator(".chat-source-preview");
    ensure(!await preview.isVisible(), "The unverified match excerpt was expanded by default");
    await openPreview(listing, url);
    const excerpt = preview.getByText(/ספגה שני שערים/).first();
    await excerpt.waitFor();
    ensure((await excerpt.innerText()).includes("30 בנובמבר") && (await excerpt.innerText()).includes("סביליה"),
      "The available match excerpt lost its date or opponent");
    await listing.locator(citation).waitFor();
  }
  await checkFallbackMatch();
  await page.getByRole("button", {name:"שיחה חדשה", exact:true}).click();
  await draft.fill("תמצא מתחרים לאפליקציה קודקס");
  await draft.press("Enter");
  const competitor = page.locator(".assistant-message").last();
  await competitor.locator(".reply-markdown > p").first().waitFor();
  const competitors = competitor.locator(".chat-sources");
  await competitors.locator("summary").click();
  const claudeURL = "https://raw.githubusercontent.com/anthropics/claude-code/main/README.md";
  const claudePreview = await openPreview(competitors, claudeURL);
  await claudePreview.getByText(/Claude Code/).first().waitFor();
  await competitor.locator('.chat-citation[href="' + claudeURL + '"]').waitFor();
  await page.getByRole("button", {name:"שיחה חדשה", exact:true}).click();
  const ferryQuestion = "Check online for current ferry prices and travel times between Northport and Harbor Point.";
  await draft.fill(ferryQuestion);
  await draft.press("Enter");
  async function checkFerrySources() {
    const reply = page.locator(".assistant-message").last();
    const listing = reply.locator("details.chat-sources");
    await listing.locator("summary").waitFor();
    await reply.locator(".reply-markdown > p").filter({hasText: "I could not verify a complete answer from these sources."}).waitFor();
    await listing.locator("summary").click();
    const cards = listing.locator("a.chat-source-card");
    const previews = listing.locator(".chat-source-preview");
    ensure(await cards.count() === 6 && await previews.count() === 6, "Research reply did not retain all six source links and excerpts");
    ensure(!await previews.filter({visible:true}).count(), "Opening the source list showed raw ferry excerpts");
    for (const number of [5, 6]) {
      const citation = reply.locator(".chat-citation").filter({hasText: new RegExp("^" + number + "$")});
      await citation.first().waitFor({state:"attached"});
      const target = await citation.first().getAttribute("href");
      const terminal = /^https:\/\/ferry-(west|east|north|south|island|river)\.example\/archive$/.exec(target)?.[1];
      ensure(terminal, "Late citation did not point to an approved fixture page");
      const preview = await openPreview(listing, target);
      ensure((await preview.innerText()).toLowerCase().includes("the " + terminal + " ferry terminal"),
        "The ferry preview lost the excerpt for its linked source");
      await citation.first().waitFor();
    }
  }
  await checkFerrySources();
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation("Check online for current ferry prices");
  await checkFerrySources();
  await setup(base + "/" + project + "/integrations/chat-search/policy", {enabled:true, expanded_discovery:false});
  await page.getByRole("button", {name:"שיחה חדשה", exact:true}).click();
  const repeated = "Search the web for stork migration";
  await draft.fill(repeated);
  await draft.press("Enter");
  const failure = page.locator(".run-error").filter({hasText:"DuckDuckGo"});
  const retry = page.getByRole("button", {name:"שליחה שוב", exact:true});
  const failedBubbles = page.locator(".user-message").filter({hasText:repeated});
  await failure.waitFor();
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation(repeated);
  await retry.click();
  await page.getByText("en.wikipedia.org", {exact:false}).filter({visible:true}).first().waitFor();
  await failure.waitFor({state:"hidden"});
  ensure(!await page.locator(".error-report[open]").count(), "Unavailable search blocked the retry");
  ensure(await failedBubbles.count() === 1 && !await retry.count(), "Retry duplicated the prompt or left a retry action");

  await shell.conversation(prompt);
  await draft.fill(repeated);
  await draft.press("Enter");
  await retry.waitFor();
  const replacement = "כמה גולים ברצלונה קיבלה במשחק האחרון?";
  await draft.fill(replacement);
  await draft.press("Enter");
  await checkFallbackMatch();
  await page.reload();
  await signIn();
  await shell.savedProject(project);
  await shell.conversation(prompt);
  await page.locator(".user-message").filter({hasText:replacement}).waitFor();
  ensure(!await failedBubbles.count() && !await retry.count(), "A superseded failed turn returned after reload");
  await page.locator(".assistant-message").first().locator(".chat-sources summary").waitFor();
  await page.emulateMedia({colorScheme:"dark", reducedMotion:"reduce"});
  await shell.account("English");
  await page.locator(".assistant-message").first().locator("summary").getByText(/2 sources/i).waitFor();
  ensure(await page.locator("html").getAttribute("data-theme") === "dark", "Dark appearance was not applied");
  ensure(errors.length === 0, errors.join(" | "));
  return "RELAY_CHAT_RESEARCH_PASS";
};
