async (page) => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(12000);
  const errors = [];
  const approvals = [];
  let submitted;
  page.on("pageerror", e => errors.push(e.message));
  page.on("request", req => {
    if (req.method() !== "POST") return;
    if (req.url().endsWith("/engineering/approval")) approvals.push(req.postDataJSON().operation);
    if (req.url().endsWith("/messages")) submitted = req.postDataJSON();
  });
  const field = name => page.getByLabel(name, { exact: true });
  const button = name => page.getByRole("button", { name, exact: true });
  const heading = name => page.getByRole("heading", { name, exact: true });
  const ensure = (value, message) => { if (!value) throw Error(message); };
  const source = async (path) => {
    const res = await page.request.post(new URL("/api/projects/invoice/engineering/actions", page.url()).href, {
      headers: { Authorization: "Bearer " + FIXTURE_OPERATOR_KEY },
      data: { operation: "files.read", arguments: { path } },
    });
    ensure(res.ok(), "Source read failed");
    return res.json();
  };
  async function signIn(key) {
    await field("Access key").fill(key);
    await button("Open workbench").click();
    await field("Message Relay").waitFor();
    await shell.savedProject("invoice");
    await shell.conversation("Invoice work");
    await heading("Invoice work").waitFor();
  }

  await page.evaluate(() => localStorage.setItem("relay-language", "en"));
  await page.reload();
  await signIn(FIXTURE_OPERATOR_KEY);
  const original = await source("invoice.py");
  await shell.mode("repository");
  await page.locator("summary").filter({ hasText: /^Project instructions$/ }).click();
  await button("Load instructions").click();
  await field("AGENTS.md").fill("Keep the existing protected invoice tests.");
  await button("Save project instructions").click();
  await page.getByText("Project instructions saved.", { exact: true }).waitFor();
  ensure((await source("AGENTS.md")).content === "Keep the existing protected invoice tests.", "Instructions were not persisted");
  await field("Permitted paths (optional, one per line)").fill("invoice.py\npricing.py");
  await field("Message Relay").fill(FIXTURE_REPAIR);
  await button("Send message").click();
  await button("Review candidate").waitFor();
  await shell.plan();
  await heading("Repository progress").waitFor();
  await button("Review candidate diff").waitFor();
  ensure(submitted?.mode === "repository" && submitted.editable_paths.join("|") === "invoice.py|pricing.py",
    "The request lost its operator-selected scope");
  await heading("Test receipts").waitFor();
  await page.locator("summary").filter({ hasText: /^Action receipts/ }).click();
  ensure((await page.getByText("· Failed", { exact: false }).count()) > 0, "Original test failure missing from action receipts");
  await button("Review candidate diff").click();
  await page.getByText("Verified", { exact: true }).waitFor();
  ensure(!(await button("Approve adoption").count()), "Operator saw the administrative adoption control");
  ensure((await source("invoice.py")).sha256 === original.sha256, "Submission or review changed the primary source");

  await shell.account("Sign out");
  await signIn(FIXTURE_ROLE_KEY);
  await shell.plan();
  await button("Review candidate diff").click();
  await button("Approve adoption").waitFor();
  const diff = await page.locator("pre.report").filter({ hasText: "invoice.py" }).last().innerText();
  ensure(diff.includes("invoice.py") && diff.includes("pricing.py"), "Review did not show both changed paths");
  ensure(approvals.length === 0, "Review alone issued an approval");
  await button("Approve adoption").click();
  await page.getByText("Adopted", { exact: true }).waitFor();
  ensure((await source("invoice.py")).sha256 !== original.sha256, "Administrative adoption did not change the source");
  await shell.account("עברית");
  await shell.plan();
  await button("בדיקת השינויים המוצעים").click();
  await button("אישור החזרה לגרסה הקודמת").click();
  await page.getByText("הגרסה שוחזרה", { exact: true }).waitFor();
  ensure((await source("invoice.py")).sha256 === original.sha256, "Rollback did not restore the original");
  ensure(approvals.join("|") === "repository.adopt|repository.rollback", "Wrong administrative approval sequence");

  await shell.account("English");
  await shell.mode("repository");
  await field("Permitted paths (optional, one per line)").fill("pricing.py");
  await field("Message Relay").fill(FIXTURE_REPAIR + " Only edit the selected module.");
  await button("Send message").click();
  await page.locator(".run-error").filter({ hasText: /scope/i }).waitFor();
  await page.getByRole("dialog", {name:"Error report for Codex"}).getByRole("button", {name:"Close"}).click();
  await shell.plan();
  await heading("Remaining tasks").waitFor();
  ensure(!(await page.locator(".chat-run").last().getByRole("button", {name: "Review candidate diff"}).count()),
    "Failed task exposed candidate adoption");
  ensure((await source("invoice.py")).sha256 === original.sha256, "Failed scope-limited run changed primary source");
  await shell.savedProject("catalog-demo");
  await shell.navigate("Project tools");
  await shell.details(/^Pinned Git repository$/);
  await field("Registered repository name").fill("sample");
  await field("Git commit SHA").fill(FIXTURE_COMMIT);
  await button("Review repository attachment").click();
  const panel = page.locator("details").filter({ has: field("Git commit SHA") }).last();
  await panel.getByText(/"source": "sample"/).waitFor();
  await button("Confirm reviewed Git action").click();
  await panel.getByText(/"files": 27/).waitFor();
  const listing = page.waitForResponse(res => res.url().endsWith("/engineering/actions")
    && res.request().postDataJSON()?.operation === "checkout.list");
  await button("Browse pinned commit").click();
  const listed = await listing;
  ensure(listed.ok() && (await listed.json()).files.length === 24, "Unable to page through the Git catalog " + listed.status());
  await field("Git file").locator("option").first().waitFor({state: "attached"});
  await button("Next Git page").click();
  await field("Git file").locator('option[value="note-25.txt"]').waitFor({state: "attached"});
  await field("Search Git files").fill("def total");
  await button("Browse pinned commit").click();
  await field("Git file").locator('option[value="example.py"]').waitFor({state: "attached"});
  await button("Read Git file").click();
  await panel.getByText(/return 67/).waitFor();
  await field("Working files (one path per line)").fill("example.py");
  await button("Review working files").click();
  await panel.getByText(/"paths":/).waitFor();
  await button("Confirm reviewed Git action").click();
  await panel.getByText(/"active_files": 1/).waitFor();
  await shell.navigate("Workspace");
  await shell.navigate("Project tools");
  await shell.details(/^Pinned Git repository$/);
  ensure((await field("Git commit SHA").inputValue()) === FIXTURE_COMMIT, "Pinned commit did not survive navigation");
  ensure(errors.length === 0, "Script error in repository controls: " + errors.join(" | "));
  return "RELAY_REPOSITORY_BROWSER_PASS";
};
