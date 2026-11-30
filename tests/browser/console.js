async (page) => {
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
  await input("מפתח גישה").fill(FIXTURE_ROLE_KEY);
  await button("כניסה לסביבת העבודה").click();
  await page.getByRole("heading", { name: "שולחן המשימות" }).waitFor();
  const project = input("פרויקט");
  await project.fill("wrong name");
  ensure(
    await project.evaluate((el) => el.validity.patternMismatch),
    "Project field accepted a space",
  );
  await project.fill("audit-lab");
  await project.press("Tab");

  await button("מאגר הידע").click();
  await input("כותרת").fill("בדיקת מעבדה");
  await input("תוכן").fill("מסמך בדיקה סינתטי לצוות.");
  await page
    .getByRole("combobox", { name: "הרשאת קריאה" })
    .selectOption("shared");
  await button("שמירה במאגר").click();
  await page.getByText("בדיקת מעבדה · shared", { exact: true }).waitFor();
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
  await page.getByText("בדיקת מעבדה · shared", { exact: true }).waitFor();
  await button("פריטים קודמים").click();
  await button("פריטים נוספים").waitFor();

  await button("שולחן המשימות").click();
  await input("תוכן המשימה").fill("השווה מקורות ותכנן מימוש תוכנה.");
  await button("הפעלת משימה").click();
  const followup = input("שאלת המשך על התוצאה");
  await followup.waitFor();
  ensure(
    (await page.locator(".execution .agent-node").count()) === 4,
    "Expected four executed agent nodes",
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
  await project.press("Tab");
  await page
    .getByText("עדיין אין משימות בפרויקט הזה.", { exact: true })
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

  await button("אוטומציות").click();
  await input("שם").fill("בדיקה");
  await input("משימה לסוכן המנהל").fill("משימת מעבדה שמורה.");
  await button("שמירת תבנית").click();
  await page.locator("summary").filter({ hasText: /^בדיקה$/ }).click();
  await button("הפעלת משימה").click();
  await page.getByText(/נשלחה לשולחן המשימות/).waitFor();
  await button("תפעול").click();
  await page.getByRole("heading", { name: "מדדי התהליך" }).waitFor();
  await input("נתיב יחסי").fill("audit-proof.txt");
  await input("תוכן").fill("קובץ בדיקה זמני");
  await button("יצירה").click();
  await page.getByText("הקובץ נוצר", { exact: true }).waitFor();
  await button("בקשת מחיקה").click();
  await button("אישור מחיקה").waitFor();
  await button("English").click();
  await page.getByRole("heading", { name: "Process measurements" }).waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  await button("Task desk").click();
  ensure(
    await page.evaluate(
      () =>
        document.documentElement.dir === "ltr" &&
        document.documentElement.scrollWidth === window.innerWidth,
    ),
    "Mobile English layout overflow",
  );
  await button("Operations").click();
  await button("Approve deletion").waitFor();
  ensure(errors.length === 0, "Console errors: " + errors.join(" | "));
  return "RELAY_BROWSER_PASS";
};
