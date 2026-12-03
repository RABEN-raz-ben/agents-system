async (page) => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(10000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const button = (name) => page.getByRole("button", { name, exact: true });
  const input = (name) => page.getByRole("textbox", { name, exact: true });
  const heading = (name) => page.getByRole("heading", { name, exact: true });
  const apiCard = page.locator('[data-integration="fixture-api"]');
  const webCard = page.locator('[data-integration="fixture-web"]');
  const summary = (pattern) => page.locator(".integration-approval summary").filter({ hasText: pattern });
  const ensure = (ok, detail) => {
    if (!ok) throw Error(detail);
  };
  const narrow = async (direction) => ensure(
    await page.evaluate((dir) =>
      document.documentElement.dir === dir && document.documentElement.scrollWidth === window.innerWidth, direction),
    "Mobile integration overflow or wrong reading direction",
  );

  await shell.account("English");
  await page.getByLabel("Access key", { exact: true }).fill(FIXTURE_ROLE_KEY);
  await button("Open workbench").click();
  await page.setViewportSize({ width: 390, height: 844 });
  await shell.project("integration-lab");
  await shell.navigate("Integrations");
  await button("Open Conversations").click();
  await shell.projects();
  await shell.details(/^New project$/);
  await input("Project name").fill("Integration lab");
  await button("Create project").click();
  const savedProject = page.getByRole("group", { name: "Saved projects", exact: true })
    .getByRole("button", { name: "Integration lab", exact: true });
  await savedProject.and(page.locator('[data-project="integration-lab"][aria-current="true"]')).waitFor();
  await shell.navigate("Integrations");
  await heading("Project integrations").waitFor();
  await shell.details(/^Install an integration$/);
  const provider = page.getByRole("combobox", { name: "Provider", exact: true });
  const config = input("Provider configuration");
  const operation = {
    origin: "https://example.com", auth: "bearer",
    operations: { ping: { method: "GET", path: "/status", effect: "read", format: "text", inputs: { region: "string" } } },
  };
  await provider.selectOption("http");
  await input("Integration ID").fill("fixture-api");
  await config.fill(JSON.stringify(operation));
  await button("Install disabled").click();
  await apiCard.getByText("Disabled", { exact: true }).waitFor();
  await apiCard.locator("summary").filter({ hasText: /^Configuration$/ }).click();
  operation.operations.ping.path = "/health";
  await apiCard.getByRole("textbox", { name: "Edit configuration" }).fill(JSON.stringify(operation));
  await apiCard.getByRole("button", { name: "Save configuration" }).click();
  await apiCard.locator(".facts dd").filter({ hasText: /^2$/ }).waitFor();
  await apiCard.locator("summary").filter({ hasText: /^Credential$/ }).click();
  await apiCard.getByLabel("New secret").fill(FIXTURE_OLD_SECRET);
  await apiCard.getByRole("button", { name: "Store credential" }).click();
  await apiCard.getByText("Stored", { exact: true }).waitFor();
  await apiCard.locator("summary").filter({ hasText: /^Credential$/ }).click();
  const password = apiCard.getByLabel("New secret");
  ensure((await password.inputValue()) === "", "Credential form reloaded the stored value");
  await password.fill(FIXTURE_NEW_SECRET);
  const rotated = page.waitForResponse((response) => response.url().endsWith("/fixture-api/credential"));
  await apiCard.getByRole("button", { name: "Rotate credential" }).click();
  ensure((await rotated).ok(), "Could not rotate fixture credential");
  await apiCard.locator(".facts dd").filter({ hasText: /^4$/ }).waitFor();
  await apiCard.getByRole("button", { name: "Enable", exact: true }).click();
  await apiCard.getByText("Enabled", { exact: true }).waitFor();
  await narrow("ltr");

  const args = input("Action arguments");
  await args.fill('{"region":"south"}');
  await button("Request review").click();
  await summary(/ping · Pending/).waitFor();
  const approval = (pattern) => page.locator(".integration-approval").filter({
    has: page.locator("summary").filter({ hasText: pattern }),
  });
  const pending = approval(/ping · Pending/);
  await pending.getByText("Exact request arguments").waitFor();
  ensure((await pending.innerText()).includes('"region": "south"'), "Review lost exact request arguments");
  await pending.locator("dd").filter({ hasText: /example\.com/ }).waitFor();
  await pending.getByText("Approval expires", { exact: true }).waitFor();
  await button("Reject action").click();
  await summary(/ping · Denied/).waitFor();

  await args.fill('{"region":"north"}');
  await button("Request review").click();
  await button("Approve and run").click();
  await summary(/ping · Completed/).waitFor();
  await page.getByText(/Fixture response <b>plain text<\/b>/).waitFor();
  const renderedReceipt = await approval(/ping · Completed/).innerText();
  ensure(!renderedReceipt.includes(FIXTURE_NEW_SECRET) && !renderedReceipt.includes(FIXTURE_OLD_SECRET),
    "A stored credential appeared in the rendered receipt");
  ensure((await page.locator(".integration-approval pre b").count()) === 0, "Upstream markup was interpreted as HTML");

  await apiCard.getByRole("button", { name: "Disable", exact: true }).click();
  await apiCard.getByText("Disabled", { exact: true }).waitFor();
  await page.getByText("No enabled capabilities in this project.").waitFor();
  await shell.details(/^Install an integration$/);
  await provider.selectOption("web");
  await input("Integration ID").fill("fixture-web");
  await config.fill(JSON.stringify({ search_provider: "wikimedia", allowed_hosts: ["en.wikipedia.org"] }));
  await button("Install disabled").click();
  await webCard.getByRole("button", { name: "Enable", exact: true }).click();
  await webCard.getByText("Enabled", { exact: true }).waitFor();

  await shell.account("Sign out");
  await page.getByLabel("Access key", { exact: true }).fill(FIXTURE_OPERATOR_KEY);
  await button("Open workbench").click();
  await shell.project("integration-lab");
  await shell.navigate("Integrations");
  await webCard.waitFor();
  ensure((await button("Install disabled").count()) === 0 && (await button("Remove integration").count()) === 0,
    "Operator saw administrative controls");
  await shell.navigate("Research");
  await shell.details(/^Start research$/);
  await input("Research question").fill("What did the brown bird census count?");
  await shell.details(/^Source settings$/);
  await page.getByRole("combobox", { name: "Maximum cited sources", exact: true }).selectOption("1");
  const requestSent = page.waitForResponse(response =>
    response.url().endsWith("/research") && response.request().method() === "POST");
  await button("Request research").click();
  const submitted = await requestSent;
  ensure(submitted.ok() && submitted.request().postDataJSON().limit === 1,
    "The selected citation limit did not reach the research API");
  await page.getByText("An administrator must review this request.").waitFor();
  ensure((await button("Approve and run").count()) === 0, "Operator saw approval control");
  await narrow("ltr");

  await shell.account("Sign out");
  await page.getByLabel("Access key", { exact: true }).fill(FIXTURE_ROLE_KEY);
  await button("Open workbench").click();
  await shell.project("integration-lab");
  await shell.navigate("Research");
  await button("Approve and run").click();
  await summary(/research.run · Completed/).waitFor();
  await page.getByText("Saved to the project library", { exact: false }).waitFor();
  const citation = page.getByRole("link", { name: "Relay fixture source", exact: true });
  await citation.waitFor();
  ensure((await citation.getAttribute("href")) === "https://en.wikipedia.org/wiki/Relay_fixture", "Cited source URL changed");
  ensure((await page.locator(".integration-report").innerText()).includes("exactly 17 brown birds"), "Report lost exact evidence");
  await shell.account("עברית");
  await heading("דוחות ואישורים").waitFor();
  await summary(/research.run · הושלם/).click();
  await page.getByRole("link", { name: "Relay fixture source", exact: true }).waitFor();
  await narrow("rtl");
  const screenshot = FIXTURE_INTEGRATION_SCREENSHOT_PATH;
  if (screenshot) {
    await page.setViewportSize({ width: 1280, height: 1000 });
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: screenshot, fullPage: true, style: "#notice { visibility: hidden; }" });
  }
  await shell.account("English");
  await shell.navigate("Integrations");
  const remove = apiCard.getByRole("button", { name: "Remove integration", exact: true });
  const confirm = apiCard.getByRole("button", { name: "Confirm removal", exact: true });
  await remove.click();
  await apiCard.getByRole("button", { name: "Cancel removal", exact: true }).click();
  await confirm.waitFor({ state: "hidden" });
  await apiCard.waitFor();
  await remove.click();
  await confirm.click();
  await apiCard.waitFor({ state: "detached" });
  await shell.details(/^Install an integration$/);
  const gitCard = page.locator('[data-integration="fixture-git"]');
  await provider.selectOption("github");
  await input("Integration ID").fill("fixture-git");
  await config.fill(JSON.stringify({ repository: "relay-fixture/samples", write: true, checkout_source: "invoice" }));
  await button("Install disabled").click();
  await gitCard.locator("summary").filter({ hasText: /^Credential$/ }).click();
  await gitCard.getByLabel("New secret").fill(FIXTURE_NEW_SECRET);
  await gitCard.getByRole("button", { name: "Store credential" }).click();
  await gitCard.getByText("Stored", { exact: true }).waitFor();
  await gitCard.getByRole("button", { name: "Enable", exact: true }).click();
  await gitCard.getByText("Enabled", { exact: true }).waitFor();
  const delivery = page.locator("details").filter({ has: page.locator("summary", { hasText: /^Deliver adopted code to GitHub/ }) }).last();
  await delivery.locator("summary").click();
  for (const [label, value] of [["Checkout commit", "b".repeat(40)], ["Adopted candidate ID", "d".repeat(32)],
    ["Verified base revision", "0".repeat(64)], ["Verified candidate revision", "1".repeat(64)],
    ["New branch under relay/", "invoice-fix"]]) {
    await input(label).fill(value);
  }
  const denied = page.waitForResponse((r) => r.url().endsWith("/prepare-delivery") && r.request().method() === "POST");
  await button("Review branch delivery").click();
  ensure((await denied).status() === 403, "A project without a checkout broker prepared a code transfer");
  await page.getByRole("dialog", { name: "Error report for Codex" }).getByRole("button", { name: "Close", exact: true }).click();
  ensure((await page.locator(".integration-approval summary").filter({hasText: /delivery.publish/}).count()) === 0,
    "Unverified work reached an approval");
  await delivery.locator("summary").click();
  const prepare = button("Prepare draft for review");
  await page.locator("summary").filter({ hasText: /Prepare a draft pull request/ }).click();
  ensure(await prepare.isDisabled(), "Unreviewed GitHub inputs allowed draft preparation");
  const baseSha = "1a".repeat(20), headSha = "2b".repeat(20);
  for (const [label, data, cap] of [
    ["Inspect a GitHub issue", { number: 8 }, "issue.inspect"],
    ["Inspect a GitHub branch", { name: "main" }, "branch.inspect"],
    ["Inspect a GitHub branch", { name: "relay/sample" }, "branch.inspect"],
    ["Review exact GitHub changes", { base: baseSha, head: headSha }, "compare.inspect"],
  ]) {
    await page.getByRole("combobox", { name: "Capability", exact: true }).selectOption({ label: "fixture-git · " + label });
    await args.fill(JSON.stringify(data));
    await button("Request review").click();
    const card = approval(new RegExp(cap + " · Pending"));
    await card.getByRole("button", { name: "Approve and run" }).click();
    await card.waitFor({ state: "detached" });
  }
  await shell.account("Sign out");
  await page.getByLabel("Access key", { exact: true }).fill(FIXTURE_OPERATOR_KEY);
  await button("Open workbench").click();
  await shell.project("integration-lab");
  await shell.navigate("Integrations");
  await page.locator("summary").filter({ hasText: /Prepare a draft pull request/ }).click();
  await prepare.click();
  const draft = approval(/pull.create_pinned · Pending/);
  const body = await draft.innerText();
  ensure([baseSha, headSha, "Retain sample totals", "src/totals.py", "(+4, -1)"].every((text) => body.includes(text)),
    "Prepared draft lost its reviewed issue, branch identities or file changes");
  ensure((await draft.getByRole("button", { name: "Approve and run" }).count()) === 0, "Operator saw draft dispatch control");
  await shell.account("Sign out");
  await page.getByLabel("Access key", { exact: true }).fill(FIXTURE_ROLE_KEY);
  await button("Open workbench").click();
  await shell.project("integration-lab");
  await shell.navigate("Integrations");
  await draft.locator("summary").click();
  const send = draft.getByRole("button", { name: "Approve and run", exact: true });
  const risk = draft.getByRole("checkbox", { name: "I authorize one branch-based draft with this risk." });
  ensure(await send.isDisabled() && !(await risk.isChecked()), "Fresh branch-based dispatch consent was missing");
  await risk.check();
  ensure(await send.isEnabled(), "Explicit branch-risk consent was ignored");
  await risk.uncheck();
  ensure(await send.isDisabled(), "Withdrawing consent left publication enabled");
  ensure(errors.length === 0, "New console pages raised errors: " + errors.join(" | "));
  return "RELAY_INTEGRATIONS_BROWSER_PASS";
};
