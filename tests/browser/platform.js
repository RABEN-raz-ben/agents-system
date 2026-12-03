async (page) => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(10000);
  const errors = [], viewerRequests = [];
  let viewer = false;
  page.on("pageerror", e => errors.push(e.message));
  page.on("request", req => { if (viewer && /\/api\/(?:lab\/reviews|projects(?:\?|$)|projects\/[^/]+\/(?:insights|engineering|conversations|skills|memory|integrations))/.test(req.url())) viewerRequests.push(req.method()); });
  const ensure = (pass, message) => { if (!pass) throw Error(message); };
  const field = (name, scope = page) => scope.getByLabel(name, { exact: true });
  const button = (name, scope = page) => scope.getByRole("button", { name, exact: true });
  const heading = name => page.getByRole("heading", { name, exact: true });
  const choice = primary => field("Saved projects").selectOption(primary);
  const api = (method, path, data, key = FIXTURE_OPERATOR_KEY) => page.request.fetch(new URL("/api/" + path, page.url()).href, {
    method, data, headers: { Authorization: "Bearer " + key },
  });
  const primary = "platform-main", sibling = "platform-other";
  for (const [id, title, content] of [[primary, "North workshop", "First project source"], [sibling, "South workshop", "Second project source"]]) {
    ensure((await api("POST", "projects", { id, title })).status() === 201, "Project setup failed");
    ensure((await api("POST", "projects/" + id + "/engineering/actions", {
      operation: "files.write", arguments: { path: "project.txt", content, expected_sha256: null },
    })).ok(), "Scoped source setup failed");
  }
  await page.setViewportSize({ width: 1360, height: 900 });
  await shell.account("English");
  await field("Access key").fill(FIXTURE_OPERATOR_KEY);
  await button("Open workbench").click();
  await shell.navigate("Workspace");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await skip.focus();
  await page.keyboard.press("Enter");
  ensure(await page.locator("main").evaluate(node => node === document.activeElement), "Skip link did not move keyboard focus");
  await choice(primary);
  await heading("North workshop").waitFor();
  const goal = field("What is your goal?");
  const introduction = "קוראים לי רז";
  await goal.fill(introduction);
  await field("Goal execution mode").selectOption("direct");
  await choice(sibling);
  await heading("South workshop").waitFor();
  ensure(!(await goal.inputValue()), "A private draft escaped its project");
  await choice(primary);
  await heading("North workshop").waitFor();
  ensure(await goal.inputValue() === introduction, "Goal draft did not survive project navigation");
  await button("Start goal").click();
  await page.locator(".assistant-message").first().waitFor();
  const msg = page.locator(".user-message").first();
  await msg.hover();
  await button("Save to memory", msg).click();
  const saved = button("Saved to project memory", msg);
  await saved.waitFor();
  ensure(await saved.isDisabled(), "Saved message could be submitted again");
  const memory = (await (await api("GET", "projects/" + primary + "/memory/export")).json()).items;
  ensure(memory.length === 1 && memory[0].source.kind === "conversation" && memory[0].model_context === true &&
    memory[0].content === introduction && memory[0].title.trim(), "Quick save lost message content, provenance, context or title");
  ensure((await (await api("GET", "projects/" + sibling + "/memory/export")).json()).items.length === 0, "Memory crossed projects");

  await page.reload();
  await field("Access key").fill(FIXTURE_OPERATOR_KEY);
  await button("Open workbench").click();
  await shell.savedProject(primary);
  await shell.conversation(introduction);
  await saved.waitFor();
  await page.setViewportSize({width:390, height:844});
  ensure(await saved.isDisabled() && await page.evaluate(() => document.documentElement.scrollWidth === innerWidth),
    "Mobile chat lost saved state or overflowed after refresh");
  await page.setViewportSize({width:1360, height:900});
  await page.locator("#relay-sidebar").waitFor({state:"visible"});

  await shell.navigate("Workspace");
  await heading("Project analytics").waitFor();
  const analytics = page.locator(".panel").filter({ has: heading("Project analytics") });
  await analytics.locator("summary").filter({ hasText: "Conversation runs · 1" }).click();
  const conversation = analytics.locator("details[open]");
  ensure(await conversation.locator("dt").filter({ hasText: /^Completed$/ }).locator("xpath=following-sibling::dd[1]").innerText() === "1",
    "Completed goal was missing from scoped analytics");
  await button("Back to chat").click();
  await button("New chat").click();
  await field("Message Relay").fill("איך קוראים לי?");
  await button("Send message").click();
  await page.locator(".assistant-message").waitFor();
  await shell.plan();
  const sources = page.locator(".memory-sources");
  await sources.locator("summary").click();
  ensure((await sources.innerText()).includes("memory:" + memory[0].id + "@1"),
    "The name question in a new chat did not retrieve the saved message");
  await shell.navigate("Workspace");
  await button("Browse source files").click();
  await heading("Managed source files").waitFor();
  await button("List source files").click();
  await button("Read selected file").click();
  await page.getByText("First project source", { exact: true }).waitFor();
  await field("Terminal check").selectOption({label: "node --version"});
  await button("Run selected check").click();
  await page.getByText("Scripted Node version for platform QA", { exact: true }).waitFor();
  await button("Prepare source ZIP").click();
  const download = page.getByRole("link", { name: "Download source ZIP" });
  await download.waitFor();
  const href = await download.getAttribute("href");
  ensure(new URL(href).hostname === "127.0.0.1" && new URL(href).origin !== new URL(page.url()).origin, "Export escaped the private broker origin");
  const packet = await page.request.get(href);
  ensure(packet.ok() && (await packet.body()).readUInt32LE(0) === 0x04034b50, "Broker did not serve a ZIP");
  await field("Project").fill(sibling);
  await field("Project").press("Enter");
  await button("List source files").click();
  await button("Read selected file").click();
  await page.getByText("Second project source", { exact: true }).waitFor();
  ensure(await download.count() === 0 && !await page.getByText("First project source", { exact: true }).count(), "Prior source or artifact crossed project boundary");
  await shell.navigate("Workspace");
  await button("Manage application previews").click();
  await page.locator("details[open] > summary").filter({ hasText: "Managed application" }).waitFor();
  await shell.navigate("Workspace");
  await button("Inspect model settings").click();
  await heading("Model configuration").waitFor();
  ensure(await heading("Model configuration").evaluate(node => node === document.activeElement), "Model shortcut failed to focus its destination");
  await shell.navigate("Workspace");
  await goal.fill("There is no reviewed fixture skill with this trigger");
  await field("Goal execution mode").selectOption("skill");
  await button("Start goal").click();
  await button("Open saved conversation").waitFor();
  await page.getByRole("dialog", {name:"Error report for Codex"}).getByRole("button", {name:"Close"}).click();
  ensure(await button("Start goal").isDisabled(), "An ambiguous submit could be repeated automatically");
  await button("Open saved conversation").click();
  await field("Message Relay").waitFor();
  ensure(await page.locator(".user-message").count() === 0, "Rejected goal created a transcript message");
  ensure(await field("Message Relay").inputValue() === "There is no reviewed fixture skill with this trigger", "Recovering a rejected goal dropped its message");
  const threads = await (await api("GET", "projects/" + sibling + "/conversations")).json();
  ensure(threads.length === 1, "Recovery created duplicate conversations");
  await shell.navigate("Workspace");
  // Hold only the normal API's accepted response while the user switches projects.
  let release, entered;
  const pause = new Promise(resolve => { release = resolve; });
  const accepted = new Promise(resolve => { entered = resolve; });
  const messageRoute = "**/api/projects/" + sibling + "/conversations/*/messages";
  await page.route(messageRoute, async route => {
    const response = await route.fetch();
    entered();
    await pause;
    await route.fulfill({ response });
  }, { times: 1 });
  await goal.fill("Check the delivery date in South");
  await field("Goal execution mode").selectOption("direct");
  await button("Start goal").click();
  await accepted;
  await choice(primary);
  await heading("North workshop").waitFor();
  const delivered = page.waitForResponse(response => response.url().includes("/" + sibling + "/conversations/") && response.status() === 202);
  release();
  await delivered;
  ensure(!(await goal.inputValue()) && !(await button("Open saved conversation").isVisible()), "Late response changed the active project");
  await choice(sibling);
  await heading("South workshop").waitFor();
  await button("Open saved conversation").click();
  await page.locator(".user-message .message-text").filter({ hasText: /^Check the delivery date in South$/ }).waitFor();
  await page.locator(".assistant-message").waitFor();
  ensure(await page.locator(".user-message").count() === 1, "Recovering an accepted goal sent it twice");
  await shell.navigate("Workspace");
  for (const width of [1360, 375]) {
    await page.setViewportSize({ width, height: width < 800 ? 812 : 900 });
    for (const [toggle, direction] of [["עברית", "rtl"], ["English", "ltr"]]) {
      await shell.account(toggle);
      const destination = direction === "rtl" ? "מה המטרה שלך?" : "What is your goal?";
      await field(destination).waitFor();
      ensure(await page.evaluate(dir => document.documentElement.dir === dir && document.documentElement.scrollWidth === window.innerWidth, direction),
        "Workspace overflowed at " + width + " " + direction);
    }
  }
  await shell.account("Sign out");
  viewer = true;
  await field("Access key").fill(FIXTURE_VIEWER_KEY);
  await button("Open workbench").click();
  await page.getByText("Scheduler ready", { exact: true }).waitFor();
  ensure(!(await goal.count()) && !(await heading("Project analytics").count()) && !(await button("Project tools").count()), "Viewer saw a protected workspace capability");
  ensure((await api("GET", "projects/" + primary + "/insights", undefined, FIXTURE_VIEWER_KEY)).status() === 403, "Insights authorization was bypassed");
  ensure((await api("POST", "projects/" + primary + "/engineering/actions", { operation:"files.list", arguments:{} }, FIXTURE_VIEWER_KEY)).status() === 403, "Engineering authorization was bypassed");
  ensure(!viewerRequests.length, "Viewer workspace requested protected project data");
  ensure(!errors.length, "Browser script error: " + errors.join(" | "));
  return "RELAY_PLATFORM_BROWSER_PASS";
};
