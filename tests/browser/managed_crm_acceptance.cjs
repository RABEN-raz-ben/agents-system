// Independent browser grading on the app produced by the real acceptance run.
const { createRequire } = require("module");
const { readFileSync, realpathSync } = require("fs");
const { dirname, join } = require("path");
const pinned = require("./package-lock.json").packages;

function installedPlaywright(cliPath) {
  const localRequire = createRequire(cliPath);
  const cli = JSON.parse(readFileSync(join(dirname(cliPath), "package.json"), "utf8"));
  const lock = pinned["node_modules/@playwright/cli"];
  if (Number(process.versions.node.split(".")[0]) < 20 || cli.name !== "@playwright/cli" ||
      cli.version !== lock.version || realpathSync(join(dirname(cliPath), lock.bin["playwright-cli"])) !== cliPath) {
    throw new Error("playwright-cli version");
  }
  for (const name of ["playwright", "playwright-core"]) {
    const metadata = JSON.parse(readFileSync(localRequire.resolve(name + "/package.json"), "utf8"));
    if (metadata.name !== name || metadata.version !== pinned["node_modules/" + name].version) {
      throw new Error("playwright library version");
    }
    localRequire.resolve(name);
  }
  return localRequire;
}

async function main(fixture) {
  let browser;
  try {
    const { chromium } = installedPlaywright(fixture.cli)("playwright");
    browser = await chromium.launch({ executablePath: fixture.chromium, headless: true });
  } catch {
    process.exitCode = 2;
    return;
  }
  try {
    const context = await browser.newContext({ serviceWorkers: "block", acceptDownloads: false });
    const origin = new URL(fixture.url).origin;
    await context.route("**/*", route => {
      const target = new URL(route.request().url());
      return target.origin === origin && target.href.startsWith(fixture.url) ? route.continue() : route.abort();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(7000);
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(fixture.url);
    await page.locator("[name=role]").selectOption("editor");
    await page.locator("[name=password]").fill(fixture.password);
    await page.locator("[data-action=login]").click();
    await page.locator('#app[data-role="editor"]').waitFor();
    if (await page.locator("html").getAttribute("lang") !== "he" ||
        await page.locator("html").evaluate(el => getComputedStyle(el).direction) !== "rtl") {
      throw new Error("rtl");
    }
    const row = page.locator('[data-record-id="' + fixture.id + '"]');
    await row.getByText(fixture.customer, { exact: true }).waitFor();
    await page.locator("[data-action=create]").click();
    const form = page.locator("[data-form=record]");
    for (const [key, value] of Object.entries(fixture.newRecord)) {
      const input = form.locator('[name="' + key + '"]');
      if (await input.evaluate(el => el.tagName) === "SELECT") await input.selectOption(value);
      else await input.fill(value);
    }
    await form.locator("[data-action=save]").click();
    const created = page.locator("[data-record-id]").filter({ hasText: fixture.newRecord.customer });
    await created.waitFor();
    const createdId = await created.getAttribute("data-record-id");
    if (!/^[1-9][0-9]*$/.test(createdId)) throw new Error("browser record id");
    const resource = new URL("api/records/" + createdId, fixture.url).href;
    async function persisted(details) {
      const response = await context.request.get(resource, { maxRedirects: 0 });
      if (!response.ok()) throw new Error("browser write missing from API");
      const row = await response.json();
      if (row.id !== Number(createdId) || row.customer !== fixture.newRecord.customer || row.details !== details) {
        throw new Error("browser write mismatch");
      }
    }
    await persisted(fixture.newRecord.details);
    await created.locator("[data-action=edit]").click();
    await form.locator('[name="details"]').fill("עדכון בדיקת דפדפן");
    await form.locator("[data-action=save]").click();
    await created.getByText("עדכון בדיקת דפדפן", { exact: true }).waitFor();
    await persisted("עדכון בדיקת דפדפן");
    await page.locator('[name="search"]').fill(fixture.newRecord.customer);
    await page.locator("[data-action=apply-filters]").click();
    await row.waitFor({ state: "hidden" });
    if (await created.count() !== 1) throw new Error("search");
    await created.locator("[data-action=delete]").click();
    await page.locator("[data-action=confirm-delete]").click();
    await created.waitFor({ state: "hidden" });
    if ((await context.request.get(resource, { maxRedirects: 0 })).status() !== 404) throw new Error("browser delete");
    await page.locator('[name="search"]').fill("");
    await page.locator('[data-filter="status"]').selectOption(fixture.status);
    if (fixture.priority) await page.locator('[data-filter="priority"]').selectOption(fixture.priority);
    await page.locator("[data-action=apply-filters]").click();
    await row.waitFor();
    if (await page.locator("[data-record-id]").count() !== 1 || (await page.locator("[data-total]").textContent()).trim() !== "2") {
      throw new Error("filters or dashboard");
    }
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 800 });
      if (!await row.isVisible() || !await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)) {
        throw new Error("responsive layout");
      }
      await page.screenshot({ path: fixture.screenshots[String(width)] });
    }
    console.log(JSON.stringify({ passed: true, widths: [1280, 390], browser: browser.version() }));
  } finally {
    await browser.close();
  }
}
if (process.argv[2] === "--check-installed") {
  try {
    installedPlaywright(process.argv[3]); // Resolve packages without loading their code.
  } catch {
    process.exitCode = 2;
  }
} else {
  main(JSON.parse(readFileSync(0, "utf8"))).catch(() => { process.exitCode = 1; });
}
