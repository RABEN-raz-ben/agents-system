async (page) => {
  page.setDefaultTimeout(12000);
  const errors = [];
  const challenges = [];
  const acquisitions = [];
  const runs = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", req => {
    if (req.method() !== "POST" || !req.url().includes("/engineering/")) return;
    const body = req.postDataJSON();
    if (body.operation === "environment.acquire") {
      (req.url().endsWith("/approval") ? challenges : acquisitions).push(body);
    }
    if (body.operation === "environment.run") runs.push(body);
  });
  const ensure = (condition, message) => { if (!condition) throw Error(message); };
  const button = name => page.getByRole("button", { name, exact: true });
  const field = name => page.getByLabel(name, { exact: true });
  const text = value => page.getByText(value, { exact: true });
  const endpoint = path => new URL("/api/" + path, page.url()).href;
  const project = "dev-ui";
  const engineering = "projects/" + project + "/engineering/";
  const post = (key, route, data) => page.request.post(endpoint(route),
    { headers: { Authorization: "Bearer " + key }, data });
  const setup = async (id, files) => {
    ensure((await post(FIXTURE_ADMIN_KEY, "projects", { id, title: id })).ok(), "Unable to seed project");
    const body = { operation: "files.import", arguments: { files } };
    const route = "projects/" + id + "/engineering/";
    const reviewed = await post(FIXTURE_ADMIN_KEY, route + "approval", body);
    ensure(reviewed.ok(), "Fixture import review failed");
    ensure((await post(FIXTURE_ADMIN_KEY, route + "actions", { ...body, approval: (await reviewed.json()).approval })).ok(),
      "Fixture import failed");
  };
  async function signIn(key) {
    await field("Access key").fill(key);
    await button("Open workbench").click();
    await button("Conversations").click();
  }
  async function inspect(id) {
    await page.getByRole("combobox", { name: /^Saved projects/ }).selectOption(id);
    await page.locator("summary").filter({ hasText: /^Development environment$/ }).click();
    await button("Inspect environment").click();
  }
  await setup(project, FIXTURE_PROJECT_FILES);
  await setup("dev-unsupported", { "main.go": "package main\n", "go.mod": "module fixture\n" });
  await page.evaluate(() => localStorage.setItem("relay-language", "en"));
  await page.reload();

  await signIn(FIXTURE_OPERATOR_KEY);
  await inspect("dev-unsupported");
  await text("Unsupported").waitFor();
  ensure(!(await button("Build").count()), "Unsupported project offered a build");
  await inspect(project);
  await text("bottle-web").waitFor();
  await text(FIXTURE_DIGEST).waitFor();
  await text("Administrator approval is required for these dependencies.").waitFor();
  ensure(!(await button("Review dependency acquisition").count()), "Operator saw the administrator review action");
  ensure(!(await button("Build").count()), "Unapproved dependencies offered a build");
  const inventory = await post(FIXTURE_OPERATOR_KEY, engineering + "actions", { operation: "environment.inspect", arguments: {} });
  ensure(inventory.ok(), "Could not inspect the locked project");
  const { revision, lock_id } = await inventory.json();
  const unapproved = await post(FIXTURE_OPERATOR_KEY, engineering + "actions",
    { operation: "environment.run", arguments: { revision, lock_id, action: "build" } });
  ensure(unapproved.status() === 403, "Build did not require the project's dependency grant");
  const denied = await post(FIXTURE_OPERATOR_KEY, engineering + "approval",
    { operation: "environment.acquire", arguments: {} });
  ensure(denied.status() === 403, "Operator could issue a dependency approval");
  const viewer = await post(FIXTURE_VIEWER_KEY, engineering + "actions",
    { operation: "environment.inspect", arguments: {} });
  ensure(viewer.status() === 403, "Viewer read private project environment metadata");

  await button("Sign out").click();
  await signIn(FIXTURE_ADMIN_KEY);
  await inspect(project);
  await button("Review dependency acquisition").click();
  await button("Approve and acquire dependencies").waitFor();
  ensure(await text(FIXTURE_DIGEST).isVisible(), "Confirmation omitted the reviewed wheel digest");
  ensure(acquisitions.length === 0 && runs.length === 0, "Inspection or review transferred or executed the project");
  await button("Cancel review").click();
  await button("Review dependency acquisition").click();
  await button("Approve and acquire dependencies").click();
  await button("Build").waitFor();
  await text("Acquisition receipt").waitFor();
  ensure(challenges.length === 2 && acquisitions.length === 1, "Unconfirmed or duplicate acquisition");
  const used = acquisitions[0];
  const replay = await post(FIXTURE_ADMIN_KEY, engineering + "actions", used);
  ensure(replay.status() === 403 && (await replay.json()).code === "approval_required", "Single-use approval could be replayed");
  ensure(runs.length === 0, "Acquisition implicitly executed the project");
  await button("Build").click();
  await text("Run receipt").waitFor();
  await text("Passed").waitFor();
  ensure(await text("python -m compileall -q .").isVisible() && await text("node --check app.js").isVisible()
    && await text("dev-check-html index.html").isVisible(), "A registered build step was missing from the receipt");
  ensure(runs.length === 1 && Object.keys(runs[0].arguments).sort().join("|") === "action|lock_id|revision"
    && runs[0].arguments.action === "build" && runs[0].arguments.lock_id === used.arguments.lock_id
    && runs[0].arguments.revision === used.arguments.revision, "The run was not bound to the reviewed project");
  await button("Sign out").click();
  await signIn(FIXTURE_OPERATOR_KEY);
  await inspect(project);
  await button("Build").waitFor();
  ensure(!(await button("Approve and acquire dependencies").count()), "Operator received admin controls after approval");
  await button("עברית").click();
  await page.locator("summary").filter({ hasText: /^סביבת פיתוח$/ }).click();
  await button("בדיקת הסביבה").click();
  await button("בדיקה").click();
  await text("נכשל").waitFor();
  ensure(await text("python -m unittest discover").isVisible(), "Failed registered test step missing");
  const failureCount = page.locator("dt").filter({ hasText: /^כישלונות$/ }).locator("xpath=following-sibling::dd[1]");
  ensure(await failureCount.innerText() === "1", "Failed fixture test count missing from the receipt");
  ensure(errors.length === 0, "JavaScript errors in development controls: " + errors.join(" | "));
  return "RELAY_DEVELOPMENT_BROWSER_PASS";
};
