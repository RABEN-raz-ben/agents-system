async (page) => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(10000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const button = (name, owner = page) => owner.getByRole("button", { name, exact: true });
  const field = (name, owner = page) => owner.getByLabel(name, { exact: true });
  const pane = (name) => page.locator(".panel").filter({ has: page.getByRole("heading", { name, exact: true }) });
  const endpoint = (path) => new URL(path, page.url()).href;
  const auth = { Authorization: "Bearer " + FIXTURE_ROLE_KEY };
  const project = "automation-audit";
  const base = "/api/projects/" + project + "/automations";
  const ensure = (condition, summary) => { if (!condition) throw Error(summary); };
  const get = async () => {
    const response = await page.request.get(endpoint(base), { headers: auth });
    ensure(response.ok(), `Could not inspect scheduled workflow state (${response.status()})`);
    return response.json();
  };
  const waitForRun = async (id, source) => {
    const stop = Date.now() + 23000;
    while (Date.now() < stop) {
      const info = await get();
      const run = info.runs.find((value) => value.schedule_id === id && value.source === source);
      if (run?.status === "completed") return run;
      if (run && ["failed", "expired", "skipped", "uncertain", "cancelled"].includes(run.status)) {
        throw Error("Workflow ended in state " + run.status);
      }
      await new Promise((resolve) => setTimeout(resolve, 750));
    }
    throw Error("Timed out waiting for the " + source + " run");
  };

  await shell.account("English");
  await field("Access key").fill(FIXTURE_ROLE_KEY);
  await button("Open workbench").click();
  const create = await page.request.post(endpoint("/api/projects"), {
    headers: auth, data: { id: project, title: "Scheduled workflow audit" },
  });
  ensure(create.status() === 201, "Could not create an isolated workflow project");
  await shell.project(project);
  await shell.navigate("Scheduled workflows");

  await pane("Background scheduler").getByText("Paused", { exact: true }).waitFor();
  await button("Enable scheduling").click();
  await button("Confirm global enable").click();
  await pane("Background scheduler").getByText("Active", { exact: true }).waitFor();

  await shell.details(/^New workflow$/);
  const composer = pane("Create a workflow");
  const triggerForm = composer.locator("form").first();
  await field("IANA time zone", triggerForm).fill("Asia/Jerusalem");
  const interpret = async (instruction, title) => {
    await shell.details(/^New workflow$/);
    await field("Schedule instruction", composer).fill(instruction);
    await button("Interpret schedule", composer).click();
    await field("Workflow title", composer).fill(title);
  };
  const review = async () => {
    await button("Review exact workflow", composer).click();
    await composer.getByRole("heading", { name: "Review schedule", exact: true }).waitFor();
    return composer.locator(".schedule-review");
  };
  const activate = async (title) => {
    await button("Activate reviewed workflow", composer).click();
    const card = page.locator(".schedule-item").filter({ hasText: title });
    await card.waitFor();
    await card.locator("summary").first().click();
    return card;
  };

  await interpret("Every morning inspect Relay host health", "Morning health draft");
  await composer.getByText("Steps and permissions", { exact: true }).click();
  await field("Run condition (optional JSON)", composer.locator(".schedule-step").nth(1)).fill(
    '{"step":"step_1","field":"healthy","equals":true}',
  );
  const firstReview = await review();
  ensure((await firstReview.innerText()).includes("08:00 · Asia/Jerusalem"), "Review lost the local time or IANA zone");
  ensure((await firstReview.innerText()).includes("Conditional"), "Review omitted the scoped condition");
  await field("Workflow title", composer).fill("Morning health audit");
  ensure(!(await button("Activate reviewed workflow", composer).count()), "An edited plan kept its stale approval");
  await review();
  const morning = await activate("Morning health audit");
  const morningID = await morning.getAttribute("data-schedule-id");
  await button("Run now", morning).click();
  await waitForRun(morningID, "manual");
  const runDetail = pane("Run details");
  await runDetail.locator(".schedule-row > .badge.completed").first().waitFor();
  const steps = runDetail.locator(".schedule-checkpoint");
  ensure(await steps.count() === 2, "The two-step state was not preserved");
  await steps.first().getByText("Execution receipt", { exact: true }).click();
  ensure((await steps.first().innerText()).includes("local-process-sample"), "The local health step did not have a real receipt");
  await steps.nth(1).getByText("Execution receipt", { exact: true }).click();
  ensure((await steps.nth(1).innerText()).includes(project), "The allowed conditional step lacked the scoped project result");
  await runDetail.getByText("Reuse this completed workflow",{exact:true}).click();
  await field("New workflow title",runDetail).fill("Reviewed health follow-up");
  await button("Prepare reusable workflow",runDetail).click();
  await field("Workflow title",runDetail).waitFor();
  ensure(!(await get()).items.some(value=>value.title==="Reviewed health follow-up"),"Draft unexpectedly created a schedule");
  await button("Review exact workflow",runDetail).click();
  const reused = runDetail.locator(".schedule-review");
  await reused.waitFor();
  ensure((await reused.innerText()).includes("Local service health") && (await reused.innerText()).includes("Project summary"),
    "The completed run did not preserve the reviewed workflow steps");
  await button("Activate reviewed workflow",reused).click();
  await page.locator(".schedule-item").filter({hasText:"Reviewed health follow-up"}).waitFor();
  const notice = pane("Notifications").locator(".schedule-notification").filter({ hasText: "Morning health audit" });
  await button("Mark read", notice).click();
  await notice.locator("xpath=self::*[not(contains(@class,'unread'))]").waitFor();

  await button("Pause workflow", morning).click();
  await morning.getByText("Paused", { exact: true }).waitFor();
  ensure(!(await button("Run now", morning).count()), "Paused workflow offered manual execution");
  await button("Resume workflow", morning).click();
  await button("Run now", morning).waitFor();

  await button("Pause all automation").click();
  await button("Confirm global pause").click();
  await pane("Background scheduler").getByText("Paused", { exact: true }).waitFor();
  ensure(await button("Run now", morning).isDisabled(), "Global switch did not gate workflow execution");
  await button("Enable scheduling").click();
  await button("Confirm global enable").click();
  await pane("Background scheduler").getByText("Active", { exact: true }).waitFor();

  await interpret("When event health.checked, summarize the project", "Signed service event");
  await review();
  const signed = await activate("Signed service event");
  const signedID = await signed.getAttribute("data-schedule-id");
  await button("Issue webhook key", signed).click();
  await button("Confirm webhook key issue", signed).click();
  const keyPanel = pane("Webhook signing key");
  const key = (await keyPanel.locator("dd").nth(2).innerText()).trim();
  const callback = (await keyPanel.locator("dd").first().innerText()).trim();
  const delivery = "browser-health-audit-1";
  const timestamp = String(Math.floor(Date.now() / 1000));
  const body = '{"event":"health.checked","summary":"Local monitoring fixture completed."}';
  const mac = await page.evaluate(async ({ key, text }) => {
    const encoder = new TextEncoder();
    const secret = await crypto.subtle.importKey("raw", encoder.encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    const digest = await crypto.subtle.sign("HMAC", secret, encoder.encode(text));
    return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  }, { key, text: ["v1", project, signedID, timestamp, delivery, body].join("\n") });
  await button("Hide key", keyPanel).click();
  const webhook = { headers: {
    "content-type": "application/json", "x-relay-timestamp": timestamp,
    "x-relay-delivery": delivery, "x-relay-signature": "sha256=" + mac,
  }, data: body };
  const [sent, duplicate] = await (async () => {
    const first = await page.request.post(endpoint(callback), webhook);
    return [first, await page.request.post(endpoint(callback), webhook)];
  })();
  ensure(sent.status() === 202 && duplicate.status() === 202, "Signed webhook unexpectedly rejected");
  ensure((await sent.json()).id === (await duplicate.json()).id, "Duplicate webhook created another run");
  await waitForRun(signedID, "event");
  ensure(!((await page.locator("body").innerText()).includes(key)), "Webhook key stayed visible after it was dismissed");

  await interpret("In 12 seconds, summarize the project", "Unattended project report");
  await review();
  const timed = await activate("Unattended project report");
  const timedID = await timed.getAttribute("data-schedule-id");
  await shell.navigate("Task desk");
  await waitForRun(timedID, "scheduled");
  await shell.navigate("Scheduled workflows");
  await pane("Run history").getByRole("button", { name: /Unattended project report/ }).waitFor();
  await interpret("Every Sunday, examine your recent failures and prepare an improvement", "Sunday lab experiment");
  const labReview = await review();
  await labReview.getByText("Queue a reviewed lab experiment", { exact: true }).waitFor();
  ensure((await labReview.innerText()).includes("Sunday"), "The lab review lost the requested weekly trigger");
  await page.setViewportSize({ width: 390, height: 844 });
  ensure(await page.evaluate(() => document.documentElement.dir === "ltr" &&
    document.documentElement.scrollWidth === window.innerWidth), "English mobile scheduler overflowed");
  await shell.account("עברית");
  await page.getByRole("heading", { name: "תהליכים בפרויקט", exact: true }).waitFor();
  ensure(await page.evaluate(() => document.documentElement.dir === "rtl" &&
    document.documentElement.scrollWidth === window.innerWidth), "Hebrew mobile scheduler overflowed");

  const screenshot = FIXTURE_AUTOMATION_SCREENSHOT_PATH;
  if (screenshot) {
    const hebrewRun = page.locator(".schedule-run").filter({ hasText: "Morning health audit" });
    await hebrewRun.click();
    await page.getByRole("heading", { name: "פרטי הרצה", exact: true }).waitFor();
    await page.setViewportSize({ width: 1280, height: 1100 });
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: screenshot, fullPage: true, style: "#notice { visibility: hidden; }" });
  }
  ensure(!errors.length, "Chrome reported an application error during the scheduler flow");
  return "RELAY_AUTOMATION_BROWSER_PASS";
}
