async (page) => {
  const shell = (BROWSER_SHELL)(page);
  const ensure = (ok, message) => { if (!ok) throw Error(message); };
  const button = name => page.getByRole("button", {name, exact: true});
  const title = "מה הטמפרטורה באשדוד?";
  const criteria = [
    "The retrieved temperature is from a reliable weather source.",
    "The temperature is in Celsius.",
    "The location is specified as Ashdod.",
    "The data is up-to-date (within the last hour).",
  ].map((description, index) => ({id: "criterion-" + index, description,
    status: "unverified", detail: "This criterion still needs review."}));
  const step = {id: "weather", agent: "data_analyst", assigned_role: "בודק תצפיות חוף",
    objective: "Retrieve the current temperature in Ashdod.", dependencies: [], capabilities: []};
  const completed = {id: "a".repeat(32), status: "completed", strategy: "specialist", strength:"medium",
    steps: {weather: {checkpoint: {}}}, plan: {nodes: [step], acceptance_criteria: criteria,
      rationale: "The goal is to find the current temperature in Ashdod. This requires data retrieval from a reliable weather source."},
    result: {verification: {status: "needs_review", criteria}}};
  const failed = {id: "b".repeat(32), status: "failed", strategy: "workflow",
    steps: completed.steps, plan: {acceptance_criteria: [], nodes: [step, {
      id: "source", agent: "research", objective: "בדיקת מועד העדכון מול המקור",
      capabilities: [], dependencies: [step.id],
    }]}, error: {message: "The source was unavailable."}};
  const reason = "The available source did not provide an observation time.";
  const reviewed = {...completed, id: "c".repeat(32), result: {verification: {status: "needs_review", criteria: [
    {...criteria[3], status: "failed", detail: reason}, criteria[0],
  ]}}};
  const assignment = {reason: "Recover a missing observation independently.",
    success: "Identify the time attached to the fallback observation.", max_output_tokens: 240};
  const dynamic = {id: "d".repeat(32), status: "completed", mode: "dynamic",
    steps: {
      "step-1": {attempts: 2, checkpoint: {workflow_outcome: "failed"}},
      "repair-1": {attempts: 1, checkpoint: {}},
      "step-2": {attempts: 1, checkpoint: {}},
      "step-3": {attempts: 1, checkpoint: {workflow_outcome: "skipped"}},
      synthesis: {attempts: 1, checkpoint: {}},
    },
    plan: {version: 2, mode: "dynamic", revision: 1, strategy: {max_parallel: 2},
      rationale: "Keep the coverage requirement for the observation time.", acceptance_criteria: [],
      nodes: [
        {...step, id: "step-1", purpose: "contribution", assignment,
          objective: "Check when the coastal station last reported."},
        {...step, id: "repair-1", assigned_role: "Observation fallback analyst", purpose: "repair",
          objective: "Find the observation time in the sensor log.", dependencies: ["step-1"],
          assignment, trigger: {dependency: "step-1", outcome: "failure"}},
        {...step, id: "step-2", assigned_role: "בודק השוואת טמפרטורות", purpose: "contribution", assignment,
          objective: "Compare the readings from two independent stations."},
        {...step, id: "step-3", assigned_role: "Archived readings analyst", purpose: "repair", assignment,
          objective: "Consult archived temperatures if the comparison fails.", dependencies: ["step-2"],
          trigger: {dependency: "step-2", outcome: "failure"}},
        {id: "synthesis", agent: "manager", objective: "Synthesize the supported workflow evidence.",
          capabilities: [], dependencies: ["step-1", "repair-1", "step-2", "step-3"]},
      ]},
    usage: {calls: 4, total_tokens: 1350},
  };
  const messages = [
    {id: 1, role: "user", run_id: completed.id, content: title},
    {id: 2, role: "assistant", run_id: completed.id, content: "עדיין נדרש אימות של מקור הנתונים ומועד העדכון."},
  ];
  const runs = [completed];
  // Seed a saved conversation, then replay deterministic run responses through its normal UI.
  const endpoint = new URL("/api/projects/default/conversations", page.url()).href;
  const response = await page.request.post(endpoint, {headers: {Authorization: "Bearer " + FIXTURE_ROLE_KEY}, data: {title}});
  ensure(response.status() === 201, "Could not create the saved plan fixture");
  const room = await response.json();
  const path = endpoint + "/" + room.id;
  await page.route(path, route => route.fulfill({json: {...room, next_cursor: null, messages, runs}}));
  let releaseStream;
  const holdStream = new Promise(resolve => { releaseStream = resolve; });
  for (const run of [completed, reviewed, failed, dynamic]) {
    const runPath = path + "/runs/" + run.id;
    await page.route(runPath, route => route.fulfill({json: run}));
    const event = run === failed ? {id: 1, kind: "node.failed", detail: {node_id: "source"}}
      : {id: 1, kind: "node.completed", detail: {node_id: "weather"}};
    const events = run === dynamic ? [
      {id: 1, kind: "run.replanned", detail: {revision: 1, node_id: "step-1", reason: "A required contribution failed."}},
      {id: 2, kind: "model.call", detail: {node_id: "repair-1", model: "fixture-model", input_tokens: 40, output_tokens: 32}},
    ] : [event];
    await page.route(runPath + "/stream?*", async route => {
      if (run === completed) await holdStream;
      await route.fulfill({contentType: "text/event-stream",
        body: events.map(item => "data: " + JSON.stringify(item) + "\n\n").join("")});
    });
  }
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.setDefaultTimeout(7000);
  await page.setViewportSize({width: 1440, height: 1000});
  await page.emulateMedia({colorScheme: "light", reducedMotion: "reduce"});
  await page.getByLabel("מפתח גישה", {exact: true}).fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await shell.savedProject("default");
  await shell.conversation(title);

  const panelFor = run => page.locator('.chat-run[data-run-id="' + run.id + '"]');
  const plan = panelFor(completed).locator(".chat-run-details");
  const summary = plan.locator(":scope > summary");
  const checks = plan.locator("details.plan-criteria");
  const checksSummary = checks.locator(":scope > summary");
  const checkRows = checks.locator(".plan-check-list > li");
  const isOpen = locator => locator.evaluate(node => node.open);
  async function keyboardOpen(locator, control) {
    await control.focus();
    await control.press("Enter");
    ensure(await isOpen(locator), "Keyboard did not expand the disclosure");
  }
  async function fits(target = plan) {
    const issue = await target.evaluate(node => {
      if (document.documentElement.scrollWidth > innerWidth || node.scrollWidth > node.clientWidth + 1) return "plan width";
      for (const item of node.querySelectorAll("summary, li, p, select, small")) {
        const rect = item.getBoundingClientRect();
        if (item.checkVisibility() && rect.width && (rect.left < -1 || rect.right > innerWidth + 1)) return item.tagName;
      }
      return "";
    });
    ensure(!issue, "Execution plan extends beyond the viewport: " + issue);
  }
  await summary.waitFor();
  ensure(await panelFor(completed).evaluate(node => node.nextElementSibling?.classList.contains("assistant-message") &&
    node.previousElementSibling?.classList.contains("user-message")), "Saved plan did not appear within its turn");
  ensure(!await isOpen(plan), "Plan should be collapsed on opening a conversation");
  await summary.getByText("4 תנאים לבדיקה", {exact: true}).waitFor();
  await summary.locator(".run-status .badge.completed").waitFor();
  ensure(await page.locator(".chat-run .run-status .badge.completed:visible").count() === 1 &&
    !await page.locator(".chat-run-row .run-status:visible").count(),
    "Completed status should only appear in the plan summary");
  await keyboardOpen(plan, summary);
  await plan.locator('.plan-steps > li[data-state="completed"]').getByText("הושלם", {exact: true}).waitFor();
  await plan.locator(".plan-step-heading").getByText(step.assigned_role, {exact:true}).waitFor();
  await plan.getByText("גודל הצוות · 1 מתוך 2 תתי־סוכנים · בינוני", {exact:true}).waitFor();
  ensure(!await plan.getByRole("progressbar").count(), "Single-step plan had a redundant progress bar");
  await checksSummary.getByText("4 תנאים ממתינים לבדיקה", {exact: true}).waitFor();
  ensure(!await isOpen(checks), "Verification should initially show its summary");
  await keyboardOpen(checks, checksSummary);
  const refreshed = page.waitForResponse(response => response.url() === path && response.ok());
  releaseStream();
  await refreshed;
  ensure(await isOpen(checks) && await checksSummary.evaluate(node => node === document.activeElement),
    "Live refresh closed verification or displaced keyboard focus");
  ensure(await checkRows.count() === criteria.length &&
    !await checkRows.getByText("לא אומת", {exact: true}).count() &&
    !await checks.getByText(/עדיין דורש(?:ים|ת)? בדיקה/).count(),
    "Shared unverified state should be summarized once for all four criteria");
  for (const line of [completed.plan.rationale, step.objective, ...criteria.map(item => item.description)]) {
    ensure(await plan.getByText(line, {exact: true}).evaluate(node => getComputedStyle(node).direction === "ltr"),
      "English plan text inherited Hebrew direction: " + line);
  }
  await fits();
  await page.locator(".user-message").scrollIntoViewIfNeeded();
  const screenshot = FIXTURE_PLAN_SCREENSHOT;
  if (screenshot) {
    await plan.locator(".plan-mode").click();
    await page.screenshot({path: screenshot, animations: "disabled"});
  }
  await page.setViewportSize({width: 390, height: 844});
  for (const theme of ["dark", "light"]) {
    await page.emulateMedia({colorScheme: theme});
    await page.waitForFunction(value => document.documentElement.dataset.theme === value, theme);
    await fits();
  }
  await checksSummary.press("Space");
  ensure(!await isOpen(checks), "Space did not collapse verification");
  const mobileScreenshot = FIXTURE_MOBILE_PLAN_SCREENSHOT;
  if (mobileScreenshot) {
    await summary.click();
    await page.locator(".assistant-message").scrollIntoViewIfNeeded();
    await page.screenshot({path: mobileScreenshot});
  }
  runs.push(reviewed, dynamic, failed);
  messages.push(
    {id: 3, role: "user", run_id: reviewed.id, content: "Can you check its observation time?"},
    {id: 4, role: "assistant", run_id: reviewed.id, content: reason},
    {id: 5, role: "user", run_id: dynamic.id, content: "Check the fallback observation as a separate step."},
    {id: 6, role: "assistant", run_id: dynamic.id, content: "The fallback source recorded an observation time."},
    {id: 7, role: "user", run_id: failed.id, content: "Try retrieving a newer observation."},
  );
  await shell.account("English");
  const reportDialog = page.getByRole("dialog", {name:"Error report for Codex"});
  await reportDialog.waitFor();
  ensure((await reportDialog.getByRole("textbox").inputValue()).includes("Conversation run failed"), "Missing run failure report");
  await reportDialog.getByRole("button", {name:"Close"}).click();
  await shell.conversation(title);
  await panelFor(failed).waitFor();
  for (const run of runs) {
    const turn = await panelFor(run).evaluate(node => [
      node.previousElementSibling?.textContent, node.nextElementSibling?.textContent,
    ]);
    const messagesInTurn = messages.filter(message => message.run_id === run.id);
    ensure(messagesInTurn.every((message, index) => turn[index]?.includes(message.content)),
      "A saved plan was attached to another turn");
  }
  const failedPlan = panelFor(failed).locator(".chat-run-details");
  await keyboardOpen(failedPlan, failedPlan.locator(":scope > summary"));
  await failedPlan.locator('.plan-steps > li[data-state="failed"]').getByText("Failed", {exact: true}).waitFor();
  const count = failedPlan.getByRole("progressbar", {name: "Plan completion"});
  ensure(await count.getAttribute("aria-valuenow") === "1" && await count.getAttribute("aria-valuemax") === "2",
    "Failed second step incorrectly counted as completed");
  await failedPlan.getByText(/Depends on steps.*1/).waitFor();
  ensure(await failedPlan.getByText(failed.plan.nodes[1].objective, {exact: true}).evaluate(node =>
    getComputedStyle(node).direction === "rtl"), "Hebrew objective inherited English layout direction");
  await fits(failedPlan);
  const dynamicPlan = panelFor(dynamic).locator(".chat-run-details");
  await keyboardOpen(dynamicPlan, dynamicPlan.locator(":scope > summary"));
  await dynamicPlan.getByText("Adaptive workflow", {exact: true}).waitFor();
  await dynamicPlan.getByText("Revision 2 · A required contribution failed.", {exact: true}).waitFor();
  await dynamicPlan.getByText("Parallel limit 2 · Model calls 4 · Tokens 1350", {exact: true}).waitFor();
  const dynamicNodes = dynamicPlan.locator(".plan-steps > li");
  await dynamicNodes.nth(0).getByText("Failed", {exact: true}).waitFor();
  await dynamicNodes.nth(3).getByText("Skipped", {exact: true}).waitFor();
  const recovery = dynamicNodes.nth(1).locator("details.plan-assignment");
  await dynamicNodes.nth(1).locator(".plan-step-heading strong")
    .filter({hasText: "Observation fallback analyst"}).waitFor();
  await keyboardOpen(recovery, recovery.getByText("Recovery", {exact: true}));
  await recovery.getByText(assignment.reason, {exact: true}).waitFor();
  await recovery.getByText("Runs if step fails 1", {exact: true}).waitFor();
  await recovery.getByText("Models · fixture-model", {exact: true}).waitFor();
  await fits(dynamicPlan);
  const reviewedPlan = panelFor(reviewed).locator(".chat-run-details");
  await keyboardOpen(reviewedPlan, reviewedPlan.locator(":scope > summary"));
  const reviewedChecks = reviewedPlan.locator("details.plan-criteria");
  const reviewedSummary = reviewedChecks.locator(":scope > summary");
  await reviewedSummary.getByText("1 failed check · 1 criterion awaiting review", {exact: true}).waitFor();
  await keyboardOpen(reviewedChecks, reviewedSummary);
  const reviewRows = reviewedChecks.locator(".plan-check-list > li");
  const failedCheck = reviewRows.filter({hasText: criteria[3].description});
  await failedCheck.getByText("Failed", {exact: true}).waitFor();
  await failedCheck.getByText(reason, {exact: true}).waitFor();
  await reviewRows.filter({hasText: criteria[0].description}).getByText("Unverified", {exact: true}).waitFor();
  await keyboardOpen(plan, summary);
  await checksSummary.getByText("4 criteria awaiting review", {exact: true}).waitFor();
  ensure(await plan.locator(".plan-steps > li").count() === 1, "Run switch retained the failed workflow");
  await keyboardOpen(checks, checksSummary);
  await fits();
  await shell.account("עברית");
  if (FIXTURE_ADAPTIVE_PLAN_SCREENSHOT) {
    await page.setViewportSize({width: 820, height: 1080});
    await shell.conversation(title);
    const toggle = dynamicPlan.locator(":scope > summary");
    if (!await isOpen(dynamicPlan)) await keyboardOpen(dynamicPlan, toggle);
    await dynamicPlan.getByText("תהליך אדפטיבי", {exact: true}).waitFor();
    const summary = recovery.getByText("התאוששות", {exact: true});
    if (!await isOpen(recovery)) await keyboardOpen(recovery, summary);
    await dynamicPlan.locator(".plan-mode").click();
    await dynamicPlan.screenshot({path: FIXTURE_ADAPTIVE_PLAN_SCREENSHOT, animations: "disabled"});
  }
  await shell.account("יציאה");
  ensure(!errors.length, "Execution plan raised JavaScript errors: " + errors.join(" | "));
  return "RELAY_PLAN_BROWSER_PASS";
}
