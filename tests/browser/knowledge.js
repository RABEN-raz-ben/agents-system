async (page) => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(10000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const button = (name, owner = page) => owner.getByRole("button", { name, exact: true });
  const field = (name, owner = page) => owner.getByLabel(name, { exact: true });
  const choice = (name, owner = page) => owner.getByRole("combobox", { name, exact: true });
  const header = () => ({ Authorization: "Bearer " + FIXTURE_ROLE_KEY });
  const endpoint = (path) => new URL("/api/" + path, page.url()).href;
  const ensure = (condition, message) => {
    if (!condition) throw Error(message);
  };
  await shell.account("English");
  await field("Access key").fill(FIXTURE_ROLE_KEY);
  await button("Open workbench").click();
  const response = await page.request.post(endpoint("projects"), {
    headers: header(), data: { id: "knowledge-audit", title: "Memory audit" },
  });
  ensure(response.status() === 201, "Could not create project for memory browser flow");
  await shell.project("knowledge-audit");
  await shell.navigate("Knowledge");
  const loaded = page.waitForResponse((reply) => reply.url().includes("/knowledge-audit/memory?"));
  await button("Project memory").click();
  ensure((await loaded).ok(), "Project memory list request failed");
  await page.getByRole("heading", { name: "Project memory records" }).waitFor();

  await shell.details(/^New memory$/);
  const entry = page.locator(".panel").filter({ has: page.getByRole("heading", { name: "Record memory", exact: true }) });
  const detail = page.locator(".memory-detail");
  const results = page.locator(".memory-results");
  const result = (title) => results.getByRole("button", { name: new RegExp("^" + title) });
  const saveRecord = async (title, content, key) => {
    await choice("Category", entry).selectOption("decision");
    await field("Memory title", entry).fill(title);
    await field("Memory text", entry).fill(content);
    await field("Topic key (optional)", entry).fill(key);
    await field("Allow use in model context", entry).check();
    await button("Add memory", entry).click();
    await detail.getByRole("heading", { name: title }).waitFor();
  };
  await saveRecord("Database architecture", "SQLite remains the source of truth for the bilingual inventory.", "database");
  ensure((await detail.innerText()).includes("Manual entry"), "Memory lost its source provenance");
  ensure(!(await detail.innerText()).split("\n").includes("null"), "Empty revision history was rendered as text");
  const decisionId = await result("Database architecture").getAttribute("data-memory-id");
  await saveRecord("Competing database choice", "A competing proposal records PostgreSQL for this inventory.", "database");
  await result("Database architecture").getByText("Conflict", { exact: true }).waitFor();
  await detail.getByText("Another active memory uses the same topic key with different content.").waitFor();
  await button("Edit memory", detail).click();
  await choice("Status", detail).selectOption("stale");
  await button("Save revision", detail).click();
  await detail.getByText("Revision history · 1", { exact: true }).waitFor();
  ensure(!(await result("Competing database choice").count()), "Stale memory remained in active results");
  ensure(!(await result("Database architecture").getByText("Conflict", { exact: true }).count()),
    "The active conflict persisted after marking the alternative stale");

  await choice("Category", entry).selectOption("preference");
  await field("Memory title", entry).fill("כתיבה בעברית");
  await field("Memory text", entry).fill("התשובות על המלאי צריכות להיות בעברית מדויקת.");
  const approval = field("Approve this as a standing preference", entry);
  ensure(!(await approval.evaluate((input) => input.checkValidity())), "Preference approval was optional in the browser");
  await approval.check();
  await button("Add memory", entry).click();
  await detail.getByRole("heading", { name: "כתיבה בעברית" }).waitFor();
  await detail.getByText("Approved by user", { exact: true }).waitFor();

  await shell.details(/^Import a source$/);
  const importing = page.locator(".panel").filter({ has: page.getByRole("heading", { name: "Import and index", exact: true }) });
  await field("Document or project file", importing).setInputFiles({
    name: "inventory-context.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# Inventory notes\n\nThe warehouse has numbered location markers. תיעוד מלאי."),
  });
  await button("Ingest document", importing).click();
  await importing.getByText("Document stored as an untrusted source.", { exact: true }).waitFor();
  await field("Search query").fill("warehouse location markers");
  await shell.details(/^Search filters$/);
  await choice("Trust filter").selectOption("untrusted");
  await button("Search memory").click();
  const imported = result("inventory-context|Inventory notes");
  await imported.getByText("Untrusted source", { exact: true }).waitFor();
  await imported.click();
  await detail.getByText("Uploaded file", { exact: true }).waitFor();
  ensure((await detail.innerText()).includes("warehouse has numbered location markers"), "Document content changed during ingestion");
  await button("Edit memory", detail).click();
  ensure(await field("Memory text", detail).evaluate((input) => input.readOnly),
    "The browser permitted edits to the original uploaded text");
  await button("Cancel edit", detail).click();
  await button("Record a memory from this source", detail).click();
  await choice("Category", detail).selectOption("pattern");
  await field("Memory title", detail).fill("Marker lookup pattern");
  await field("Memory text", detail).fill("Read a numbered marker to locate an inventory shelf.");
  await button("Add memory", detail).click();
  await detail.getByRole("heading", { name: "Marker lookup pattern" }).waitFor();
  await detail.getByText("Reviewed project memory", { exact: true }).waitFor();
  await detail.getByText("Source revision", { exact: true }).waitFor();

  const archive = page.waitForEvent("download");
  await button("Export memory JSON").click();
  ensure((await archive).suggestedFilename() === "knowledge-audit-memory.json", "Unexpected memory export filename");
  const outside = await page.request.get(endpoint("projects/default/memory/" + decisionId), { headers: header() });
  ensure(outside.status() === 404, "A memory appeared through the wrong project URL");

  await shell.navigate("Conversations");

  await field("Message Relay").fill("According to project memory, which database architecture is the source of truth for the bilingual inventory?");
  await shell.mode("direct");
  await button("Send message").click();
  await page.locator(".assistant-message").last().waitFor();
  await shell.plan();
  const sources = page.locator(".memory-sources");
  await sources.locator("summary").click();
  await sources.getByText("Database architecture", { exact: true }).waitFor();
  ensure((await sources.innerText()).includes("memory:" + decisionId + "@1"),
    "Conversation did not surface the exact project memory reference");
  await shell.navigate("Knowledge");
  await button("Project memory").click();

  await page.setViewportSize({ width: 390, height: 844 });
  ensure(await page.evaluate(() => document.documentElement.dir === "ltr" &&
    document.documentElement.scrollWidth === window.innerWidth), "English mobile dashboard overflowed");
  await shell.account("עברית");
  await button("זיכרון הפרויקט").click();
  await page.getByRole("heading", { name: "רשומות זיכרון בפרויקט" }).waitFor();
  await result("Database architecture").click();
  await detail.getByText("רשומה ידנית", { exact: true }).waitFor();
  ensure(await page.evaluate(() => document.documentElement.dir === "rtl" &&
    document.documentElement.scrollWidth === window.innerWidth), "Hebrew mobile dashboard overflowed");
  const screenshot = FIXTURE_MEMORY_SCREENSHOT_PATH;
  if (screenshot) {
    await page.setViewportSize({ width: 1280, height: 1100 });
    await page.evaluate(() => {
      document.querySelector("#notice").textContent = "";
      window.scrollTo(0, 0);
    });
    await page.screenshot({ path: screenshot, fullPage: true });
  }

  await button("מחיקת זיכרון", detail).click();
  await button("שמירת הרשומה", detail).click();
  await detail.getByRole("heading", { name: "Database architecture" }).waitFor();
  await button("מחיקת זיכרון", detail).click();
  await button("אישור מחיקה", detail).click();
  await result("Database architecture").waitFor({ state: "detached" });
  const deleted = await page.request.get(endpoint("projects/knowledge-audit/memory/" + decisionId), { headers: header() });
  ensure(deleted.status() === 404, "Deleted memory was still accessible");
  ensure(errors.length === 0, "Memory page raised errors: " + errors.join(" | "));
  return "RELAY_MEMORY_BROWSER_PASS";
};
