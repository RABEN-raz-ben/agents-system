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
  const sources = [
    {host: "atlas.example.org", url: "https://atlas.example.org/census", title: "מפקד הציפורים הארצי"},
    {host: "field.example.org", url: "https://field.example.org/observations", title: "יומן התצפיות בשמורה"},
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
  await answer.getByText(/נרשמו 17 מינים/).filter({visible:true}).first().waitFor();
  await disclosure.locator(".chat-source-retrieval").waitFor();
  for (const source of sources) {
    await answer.locator('.chat-citation[href="' + source.url + '"]').waitFor();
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
    const citation = '.chat-citation[href="https://sport.example.org/match"]';
    const match = page.locator(".assistant-message").filter({has: page.locator(citation)}).last();
    await match.locator(".reply-markdown > p").filter({hasText: "אימות הממצא בפרסום עצמאי נוסף"}).waitFor();
    const listing = match.locator(".chat-sources");
    const excerpt = listing.getByText(/ספגה שני שערים/).first();
    await listing.locator("summary").waitFor();
    ensure(!await excerpt.isVisible(), "The unverified match excerpt was expanded by default");
    await listing.locator("summary").click();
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
  await competitor.locator(".chat-sources summary").click();
  await competitor.getByText(/Claude Code/).filter({visible:true}).first().waitFor();
  await competitor.locator('.chat-citation[href="https://raw.githubusercontent.com/anthropics/claude-code/main/README.md"]').waitFor();
  await page.getByRole("button", {name:"שיחה חדשה", exact:true}).click();
  const ferryQuestion = "Check online for current ferry prices and travel times between Northport and Harbor Point.";
  await draft.fill(ferryQuestion);
  await draft.press("Enter");
  async function checkFerrySources() {
    const reply = page.locator(".assistant-message").last();
    const listing = reply.locator("details.chat-sources");
    await listing.locator("summary").waitFor();
    await reply.locator(".reply-markdown > p").filter({hasText: "I could not verify a complete answer from these sources."}).waitFor();
    const excerpts = listing.locator(".chat-source-evidence > blockquote");
    ensure(await excerpts.count() > 0, "The failed verification lost its source excerpts");
    ensure(!await excerpts.first().isVisible(), "Raw excerpts were visible before opening sources");
    await listing.locator("summary").click();
    await excerpts.first().waitFor();
    const cards = listing.locator("a.chat-source-card");
    ensure(await cards.count() === 6, "Research reply did not retain all six evidence cards");
    for (const number of [5, 6]) {
      const citation = reply.locator(".chat-citation").filter({hasText: new RegExp("^" + number + "$")});
      await citation.first().waitFor();
      const target = await citation.first().getAttribute("href");
      ensure(/^https:\/\/ferry-(west|east|north|south|island|river)\.example\/archive$/.test(target),
        "Late citation did not point to an approved fixture page");
      await listing.locator('.chat-source-card[href="' + target + '"]').waitFor();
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
