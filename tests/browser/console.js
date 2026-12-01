async (page) => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(9000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  const button = (name) => page.getByRole("button", { name, exact: true });
  const input = (name) => page.getByRole("textbox", { name, exact: true });
  const ensure = (ok, detail) => {
    if (!ok) throw Error(detail);
  };
  await page.route("**/api/session", async (route) => {
    const response = await route.fetch();
    const legacySession = await response.json();
    delete legacySession.features;
    await route.fulfill({ response, json: legacySession });
  });
  await input("מפתח גישה").fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await page.getByRole("heading", { name: "שולחן המשימות" }).waitFor();
  ensure((await button("שיחות").count()) === 0, "Legacy session advertised unsupported conversations");
  await shell.account("יציאה");
  await page.unroute("**/api/session");

  await input("מפתח גישה").fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await input("הודעה ל־Relay").waitFor();
  await shell.navigate("סביבת עבודה");
  await page.getByRole("heading", { name: "סביבת עבודה", exact: true }).waitFor();
  const project = page.getByLabel("פרויקט", {exact:true});
  await project.fill("wrong name");
  ensure(
    await project.evaluate((el) => el.validity.patternMismatch),
    "Project field accepted a space",
  );
  await project.fill("audit-lab");
  await project.press("Enter");

  await shell.navigate("מאגר הידע");
  await shell.details(/^פריט חדש במאגר$/);
  await input("כותרת").fill("בדיקת מעבדה");
  await input("תוכן").fill("מסמך בדיקה סינתטי לצוות.");
  await page
    .getByRole("combobox", { name: "הרשאת קריאה" })
    .selectOption("shared");
  await button("שמירה במאגר").click();
  await page.getByText("בדיקת מעבדה · משותף לצוות", { exact: true }).waitFor();
  // Add ten fixtures via the real authenticated endpoint, then page through the library in Chrome.
  for (let i = 0; i < 10; i++) {
    const response = await page.request.post(
      new URL("/api/projects/audit-lab/knowledge", page.url()).href,
      {
        headers: { Authorization: "Bearer " + FIXTURE_ROLE_KEY },
        data: { title: "עמוד " + i, content: "בדיקת דפדוף", scope: "private" },
      },
    );
    ensure(response.status() === 201, "Could not seed knowledge page");
  }
  await button("חיפוש").click();
  await button("פריטים נוספים").click();
  await page.getByText("בדיקת מעבדה · משותף לצוות", { exact: true }).waitFor();
  await button("פריטים קודמים").click();
  await button("פריטים נוספים").waitFor();

  await shell.navigate("שולחן המשימות");
  await shell.details(/^אפשרויות משימה$/);
  await page.getByRole("combobox", { name: "עוצמת ביצוע" }).selectOption("medium");
  await input("תוכן המשימה").fill("השווה מקורות ותכנן מימוש תוכנה.");
  await button("הפעלת משימה").click();
  const followup = input("שאלת המשך על התוצאה");
  await followup.waitFor();
  ensure(
    (await page.locator(".execution .agent-node").count()) === 3,
    "Expected research and software specialists plus the manager",
  );
  await followup.fill("טיוטת המשך");
  await Promise.all([
    page.waitForResponse(
      (r) => r.url().includes("/history?") && r.status() === 200,
    ),
    button("רענון").click(),
  ]);
  await page.waitForLoadState("networkidle");
  await page.getByText("ניהול היסטוריה", { exact: true }).waitFor();
  ensure(
    (await followup.inputValue()) === "טיוטת המשך",
    "Refresh discarded follow-up draft",
  );
  await button("שליחת שאלת המשך").click();
  await page.locator(".badge.running").first().waitFor();
  await button("ביטול משימה").click();
  await page.getByText("בוטלה", { exact: true }).first().waitFor();

  // Delay only the successful submission receipt while the operator selects another project.
  let release, arrived;
  const hold = new Promise((resolve) => {
    release = resolve;
  });
  const submitted = new Promise((resolve) => {
    arrived = resolve;
  });
  await page.route(
    "**/api/tasks",
    async (route) => {
      const response = await route.fetch();
      arrived();
      await hold;
      await route.fulfill({ response });
    },
    { times: 1 },
  );
  await input("תוכן המשימה").fill("משימה בפרויקט הקודם");
  await button("הפעלת משימה").click();
  await submitted;
  await project.fill("empty-project");
  await project.press("Enter");
  await page
    .getByText("אפשר להתחיל בתיאור העבודה בשדה המשימה החדשה.", { exact: true })
    .waitFor();
  const receipt = page.waitForResponse(
    (r) => r.url().endsWith("/api/tasks") && r.status() === 202,
  );
  release();
  await receipt;
  await button("רענון").click();
  await page.waitForLoadState("networkidle");
  ensure(
    (await page.locator(".execution").count()) === 0,
    "A task from the previous project appeared",
  );

  // The earlier knowledge save shows a timed success notice. Start the chat check after it clears.
  await page.locator("#notice").filter({hasText:/^נשמר$/}).waitFor({state:"hidden"});
  await shell.navigate("שיחות");
  await shell.projects();
  await shell.details(/^פרויקט חדש$/);
  await input("מזהה פרויקט").fill("conversation-lab");
  await input("שם הפרויקט").fill("פרויקט שיחות");
  await button("יצירת פרויקט").click();
  await page.locator(".header-project").filter({hasText: "conversation-lab"}).waitFor();
  const message = input("הודעה ל־Relay");
  await message.fill("1. סקור את משימות הפיתוח\n2. בדוק את סדר הביצוע");
  await shell.mode("workflow");
  const progressResponse = page.waitForResponse(
    (r) => /\/runs\/.*\/stream\?after=/.test(r.url()) && r.status() === 200,
  );
  await button("שליחת הודעה").click();
  const progressStream = await progressResponse;
  ensure(
    progressStream.headers()["content-type"].startsWith("text/event-stream"),
    "Live plan did not connect to the SSE endpoint",
  );
  await shell.plan();
  await page.getByRole("progressbar", { name: "התקדמות התוכנית" }).waitFor();
  await page.getByRole("list", { name: "שלבי התוכנית" }).waitFor();
  await page.getByText("גודל הצוות · 2 מתוך 2 תתי־סוכנים · בינוני", {exact:true}).waitFor();
  await page
    .getByText(
      "הסוכנים המומחים עובדים לפי סדר השלבים, ואז המנהל מסכם את הממצאים.",
      { exact: true },
    )
    .waitFor();
  await page
    .getByText("סכם את ממצאי הסוכנים המומחים וציין את מקורם.", { exact: true })
    .waitFor();
  await page
    .locator(".plan-steps")
    .getByText("סקור את משימות הפיתוח", { exact: true })
    .waitFor();
  await page
    .getByText(/תלוי בשלבים/)
    .first()
    .waitFor();
  const originalRun = new URL(progressStream.url()).pathname.split("/").at(-2);
  await button("עצירת הרצה").click();
  const resumed = page.waitForResponse(response => response.url().endsWith("/runs/" + originalRun + "/resume") &&
    response.request().method() === "POST" && response.ok());
  await button("המשך הרצה").click();
  ensure((await (await resumed).json()).id === originalRun, "Resume started a different run");
  await page.locator(".assistant-message").first().waitFor();
  ensure(
    (await page.locator(".user-message").count()) === 1,
    "Resume duplicated the original message",
  );
  await shell.plan();
  await page.getByText("אימות מדומה (Mock)", { exact: true }).waitFor();
  const evidence = page.locator(".plan-evidence");
  await evidence.locator("summary").click();
  await evidence.locator("pre").first().waitFor();
  ensure(
    (await evidence.locator("pre").count()) >= 2,
    "The run did not disclose recorded specialist findings",
  );
  await evidence.locator("summary").click();
  const notice = await page.locator("#notice").textContent();
  ensure(!notice, "Conversation UI reported an unexpected error: " + notice);
  const screenshot = FIXTURE_SCREENSHOT_PATH;
  if (screenshot) {
    await page.setViewportSize({ width: 1480, height: 1100 });
    await page.locator("summary").filter({hasText: /^תוכנית ביצוע/}).click();
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: screenshot, fullPage: true });
  }

  await message.fill('ועכשיו סכם לי את התוצאה. כלול בדיוק "RELAY-QA-31"');
  await shell.mode("direct");
  await button("שליחת הודעה").click();
  await page.locator(".assistant-message").nth(1).waitFor();
  await shell.plan();
  await shell.details(/^אימות התוצאה/, page.locator(".chat-run").last());
  await page
    .locator(".plan-criteria")
    .getByText("שמור על הטקסט המדויק: RELAY-QA-31", { exact: true })
    .waitFor();
  await shell.account("יציאה");
  await input("מפתח גישה").fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await shell.savedProject("conversation-lab");
  await shell.conversation("סקור את משימות הפיתוח");
  await page.locator(".assistant-message").nth(1).waitFor();
  ensure(
    (await page.locator(".user-message").count()) === 2,
    "Persisted conversation lost its turns",
  );
  await shell.navigate("תבניות עבודה");
  await shell.project("empty-project");
  await shell.details(/^תבנית חדשה$/);
  await input("שם").fill("בדיקה");
  await input("משימה לסוכן המנהל").fill("משימת מעבדה שמורה.");
  await button("שמירת תבנית").click();
  await page
    .locator("summary")
    .filter({ hasText: /^בדיקה$/ })
    .click();
  await button("הפעלת משימה").click();
  await page.getByText(/נשלחה לשולחן המשימות/).waitFor();
  await shell.navigate("תפעול");
  await page.getByRole("heading", { name: "מדדי התהליך" }).waitFor();
  await input("נתיב יחסי").fill("audit-proof.txt");
  await input("תוכן").fill("קובץ בדיקה זמני");
  await button("יצירה").click();
  await page.getByText("הקובץ נוצר", { exact: true }).waitFor();
  await button("בקשת מחיקה").click();
  await button("אישור מחיקה").waitFor();
  await shell.account("English");
  await page.getByRole("heading", { name: "Process measurements" }).waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  await shell.navigate("Task desk");
  ensure(
    await page.evaluate(
      () =>
        document.documentElement.dir === "ltr" &&
        document.documentElement.scrollWidth === window.innerWidth,
    ),
    "Mobile English layout overflow",
  );
  await shell.navigate("Conversations");
  await shell.savedProject("conversation-lab");
  await shell.conversation("סקור את משימות הפיתוח");
  await shell.plan();
  ensure(await page.locator(".chat-run").count() === 2, "A saved turn lost its execution plan");
  await page
    .getByText("Answer the current request.", { exact: true })
    .waitFor();
  ensure(
    await page.evaluate(
      () => document.documentElement.scrollWidth === window.innerWidth,
    ),
    "Mobile conversations layout overflow",
  );
  await shell.navigate("Operations");
  await shell.project("empty-project");
  await button("Approve deletion").waitFor();
  ensure(errors.length === 0, "Console errors: " + errors.join(" | "));
  return "RELAY_BROWSER_PASS";
};
