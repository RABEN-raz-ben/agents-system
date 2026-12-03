async (page) => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(10000);
  const errors = [];
  const labRequests = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("request", (request) => {
    if (request.url().endsWith("/api/lab/reviews")) labRequests.push(request.url());
  });
  const ensure = (condition, detail) => {
    if (!condition) throw Error(detail);
  };
  const button = (name, owner = page) => owner.getByRole("button", { name, exact: true });
  const field = (name) => page.getByLabel(name, { exact: true });
  const heading = (name, owner = page) => owner.getByRole("heading", { name, exact: true });
  const pane = (name) => page.locator("section.panel").filter({ has: heading(name) });
  const fact = (owner, label) => owner.locator("dt").filter({ hasText: new RegExp("^" + label + "$") })
    .locator("xpath=following-sibling::dd[1]");
  const endpoint = (path) => new URL("/api/" + path, page.url()).href;
  const request = async (method, path, data, expected) => {
    const result = await page.request.fetch(endpoint(path), {
      method, data, headers: { Authorization: "Bearer " + FIXTURE_ROLE_KEY },
    });
    ensure(expected === undefined ? result.ok() : result.status() === expected,
      `${method} ${path} returned ${result.status()} · ${await result.text()}`);
    return result.json();
  };
  const live = async () => {
    await page.getByText("מתזמן זמין", { exact: true }).waitFor();
    await page.locator(".workspace-grid:not([aria-busy])").waitFor();
  };
  async function selectProject(project, label, title) {
    await field(label).fill(project);
    await field(label).press("Enter");
    await heading(title).waitFor();
    await page.locator(".workspace-grid:not([aria-busy])").waitFor();
  }

  const primary = "workspace-primary", sibling = "workspace-sibling";
  const first = "בדיקת התאמה לפרויקט";
  const conversation = "ראיות לפרויקט הנבחר";
  for (const [id, title] of [[primary, "פרויקט ראשי"], [sibling, "פרויקט נוסף"]]) {
    await request("POST", "projects", { id, title }, 201);
    const base = `projects/${id}/files`;
    const path = id + ".txt";
    await request("POST", base, { path, content: "Fixture file" }, 201);
    await request("POST", base + "/deletion-requests", { path }, 201);
  }
  await request("POST", `projects/${primary}/conversations`, { title: conversation }, 201);
  await request("POST", `projects/${sibling}/conversations`, { title: "שיחה מפרויקט אחר" }, 201);
  const task = await request("POST", "tasks", { project: primary, prompt: first }, 202);
  await request("POST", "tasks", { project: primary, prompt: "מסלול בדיקה נוסף" }, 202);
  const integration = `projects/${primary}/integrations`;
  await request("POST", integration, { id: "workspace-source", kind: "http", config: {
    origin: "https://example.com", auth: "none", operations: {
      ping: { method: "GET", path: "/health", effect: "read", format: "text", inputs: {} },
    },
  } }, 201);
  await request("POST", integration + "/workspace-source/state", { enabled: true });
  await request("POST", integration + "/actions", { integration: "workspace-source", capability: "ping", arguments: {} }, 202);
  const schedule = `projects/${primary}/automations`;
  const definition = {
    title: "Workspace check", trigger: { kind: "once", at: new Date(Date.now() + 86400000).toISOString() },
    steps: [{ id: "health", action: "host.health", arguments: {} }],
  };
  const reviewed = await request("POST", schedule + "/review", definition);
  await request("POST", schedule, { definition, approval: reviewed.approval }, 201);
  for (let attempt = 0; attempt < 60; attempt++) {
    const detail = await request("GET", "tasks/" + task.id);
    if (detail.status === "completed") break;
    if (attempt === 59) throw Error("The Mock seed task did not complete");
    await new Promise((resolve) => setTimeout(resolve, 150));
  }

  await field("מפתח גישה").fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await shell.navigate("סביבת עבודה");
  await heading("סביבת עבודה").waitFor();
  await selectProject(primary, "פרויקט", "פרויקט ראשי");
  await live();
  const work = pane("פעילות אחרונה בפרויקט");
  const inbox = pane("תיבת אישורים");
  const lab = pane("בדיקת הצעות שיפור");
  ensure(Number((await fact(work, "טוקנים שתועדו במשימות האלה").innerText()).replaceAll(",", "")) > 0,
    "Workspace did not show usage from actual task records");
  ensure(parseInt(await fact(work, "משך משימה ממוצע שתועד").innerText(), 10) > 0
    && (await fact(work, "עלות מדווחת של המשימות האלה").innerText()).includes("0.00"),
  "Workspace lost recorded elapsed time or zero reported cost");
  ensure((await fact(inbox, "בקשות למחיקת קבצים").innerText()) === "1"
    && (await fact(inbox, "בקשות אינטגרציה").innerText()) === "1", "Pending approval counts were incorrect");
  ensure((await fact(pane("עבודה מתוזמנת"), "תהליכים פעילים").innerText()) === "1", "Reviewed workflow was absent");
  ensure((await fact(lab, "גרסת בסיס").innerText()) === "4/9"
    && (await fact(lab, "גרסה מועמדת").innerText()) === "9/9", "Lab projection scores changed in presentation");
  ensure(labRequests.length > 0, "Administrator lab projection request was not observed");
  ensure(!(await page.getByText("שיחה מפרויקט אחר", { exact: true }).count()), "Sibling conversation crossed project scope");

  const screenshot = FIXTURE_WORKSPACE_SCREENSHOT_PATH;
  if (screenshot) {
    await page.setViewportSize({ width: 1450, height: 1100 });
    await page.screenshot({ path: screenshot, fullPage: true, animations: "disabled" });
  }
  await work.getByRole("button", { name: new RegExp("^" + first) }).click();
  await heading("שולחן המשימות").waitFor();
  await page.getByRole("textbox", { name: "שאלת המשך על התוצאה" }).waitFor();
  ensure((await page.locator('.item[aria-pressed="true"]').innerText()).includes(first), "Workspace opened the wrong task");
  await shell.navigate("סביבת עבודה");
  await work.getByRole("button", { name: new RegExp("^" + conversation) }).click();
  await heading(conversation).waitFor();
  const draft = field("הודעה ל־Relay");
  await draft.fill("טיוטה שמורה לפני מעבר");
  await shell.navigate("סביבת עבודה");
  await work.getByRole("button", { name: new RegExp("^" + conversation) }).click();
  ensure((await draft.inputValue()) === "טיוטה שמורה לפני מעבר", "Opening a saved conversation cleared its draft");

  await shell.navigate("סביבת עבודה");
  await button("בדיקת אישורי קבצים").click();
  await button("אישור מחיקה").waitFor();
  await shell.navigate("סביבת עבודה");
  await button("בדיקת אישורי אינטגרציה").click();
  await page.locator(".integration-approval summary").filter({ hasText: "ping" }).waitFor();
  await shell.navigate("סביבת עבודה");
  await shell.account("English");
  await page.setViewportSize({ width: 390, height: 844 });
  await selectProject(sibling, "Project", "פרויקט נוסף");
  const fits = (dir) => page.evaluate((expected) => document.documentElement.dir === expected
    && document.documentElement.scrollWidth === window.innerWidth, dir);
  ensure(await fits("ltr"), "Workspace overflowed in English mobile layout");
  ensure((await fact(pane("Approval inbox"), "Integration requests").innerText()) === "0",
    "Integration approval crossed project scope");
  await shell.account("עברית");
  await heading("סביבת עבודה").waitFor();
  ensure(await fits("rtl"), "Workspace overflowed in Hebrew mobile layout");

  const adminCalls = labRequests.length;
  for (const [key, canWrite] of [[FIXTURE_OPERATOR_KEY, true], [FIXTURE_VIEWER_KEY, false]]) {
    await shell.account("יציאה");
    await field("מפתח גישה").fill(key);
    await button("כניסה לסביבת העבודה").click();
    if (canWrite) await shell.navigate("סביבת עבודה");
    await live();
    ensure(!(await heading("בדיקת הצעות שיפור").count()), "Non-admin saw lab review controls");
    ensure(Boolean(await heading("תיבת אישורים").count()) === canWrite, "Workspace approval scope was incorrect by role");
  }
  ensure(labRequests.length === adminCalls, "A non-admin session requested the lab review feed");
  ensure(errors.length === 0, "Script errors: " + errors.join(" | "));
  return "RELAY_WORKSPACE_BROWSER_PASS";
};
