const assert = require("node:assert/strict");
const { readFileSync, realpathSync } = require("node:fs");
const { createRequire } = require("node:module");
const path = require("node:path");

const origin = "http://127.0.0.1:8780";

async function openProfile(chromium, input, name) {
  const context = await chromium.launchPersistentContext(path.resolve(name), {
    executablePath: input.browser,
    headless: true,
    serviceWorkers: "block",
    // Unintercepted browser traffic must never reach the owner's Relay.
    args: ["--proxy-server=http://127.0.0.1:1", "--proxy-bypass-list=<-loopback>"],
  });
  await context.route("**/*", async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    const headers = await request.allHeaders();
    // The real app checks Host, Origin, Fetch Metadata and its actual TCP peer.
    // Only the transport destination changes in this fixture.
    const response = await context.request.fetch(`http://127.0.0.1:${input.port}${url.pathname}${url.search}`, {
      method: request.method(), headers: {...headers, host: url.host},
      data: request.postDataBuffer() ?? undefined, maxRedirects: 0,
    });
    await route.fulfill({response});
  });
  return context;
}

async function closeProfile(context) {
  // Complete any in-flight workbench fetches before closing the API request context.
  await context.unrouteAll({behavior: "wait"});
  await context.close();
}

async function check(input) {
  assert(Number.isInteger(input.port) && input.port > 0 && input.port < 65536 && input.port !== 8780);
  const {chromium} = createRequire(realpathSync(input.cli))("playwright");
  let context, stage;
  try {
    stage = "pair_profile";
    context = await openProfile(chromium, input, "paired");
    let page = await context.newPage();
    await page.goto(origin + "/#relay-pair=" + input.code);
    await page.locator("#mac-quick-login").waitFor();
    assert.equal(page.url(), origin + "/");
    const exportable = await page.evaluate(async () => {
      const db = await new Promise((resolve, reject) => {
        const request = indexedDB.open("relay-mac-login");
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      try {
        return await new Promise((resolve, reject) => {
          const request = db.transaction("credentials").objectStore("credentials").get("mac");
          request.onsuccess = () => resolve(request.result.key.extractable);
          request.onerror = () => reject(request.error);
        });
      } finally {
        db.close();
      }
    });
    assert.equal(exportable, false);
    await closeProfile(context);
    context = null;

    stage = "signin_after_reopening";
    context = await openProfile(chromium, input, "paired");
    page = await context.newPage();
    await page.goto(origin);
    stage = "retry_after_network_failure";
    await page.route(origin + "/api/session", route => route.abort("connectionfailed"), {times: 1});
    await page.locator("#mac-quick-login").click();
    await page.locator("#login-error").waitFor();
    assert.equal(await page.locator("#access-key").inputValue(), "");
    await page.getByRole("dialog").waitFor();
    await page.keyboard.press("Escape");
    stage = "signin_after_reopening";
    const [sessionReply] = await Promise.all([
      page.waitForResponse(origin + "/api/session"), page.locator("#mac-quick-login").click(),
    ]);
    assert.equal((await sessionReply.json()).role, "operator");
    await page.locator("#workspace-content").waitFor();

    stage = "forget_profile";
    await page.reload();
    await page.locator("#mac-forget-login").click();
    await page.locator("#mac-quick-login").waitFor({state: "hidden"});
    await page.reload();
    await page.locator("#access-key").waitFor();
    assert.equal(await page.locator("#mac-quick-login").isVisible(), false);
    stage = "redact_expired_proof";
    await page.evaluate(async () => {
      const {reportError} = await import("/error-report.js");
      reportError(new Error("stale mac.1234567890." + "a".repeat(64)), "Interface action");
    });
    const report = page.getByRole("dialog");
    await report.getByRole("checkbox").check();
    const expanded = await report.locator("textarea").inputValue();
    assert(expanded.includes("stale [redacted]") && !expanded.includes("mac.1234567890."));
    await closeProfile(context);
    context = null;

    stage = "fresh_profile";
    context = await openProfile(chromium, input, "fresh");
    page = await context.newPage();
    await page.goto(origin);
    await page.locator("#access-key").waitFor();
    assert.equal(await page.locator("#mac-quick-login").isVisible(), false);

    stage = "reject_used_pairing_code";
    // A fresh document processes the previously consumed URL fragment.
    await page.goto("about:blank");
    const [rejected] = await Promise.all([
      page.waitForResponse(origin + "/mac-login/pair"), page.goto(origin + "/#relay-pair=" + input.code),
    ]);
    assert([401, 403].includes(rejected.status()));
    assert.equal(await page.locator("#mac-quick-login").isVisible(), false);

    stage = "manual_viewer_signin";
    await page.locator("#access-key").fill(input.viewer);
    const [viewerReply] = await Promise.all([
      page.waitForResponse(origin + "/api/session"), page.locator("form button.primary[type=submit]").click(),
    ]);
    assert.equal((await viewerReply.json()).role, "viewer");
    await page.locator("#workspace-content").waitFor();
  } catch (error) {
    // Error details and browser traces can contain the temporary code or bearer.
    throw new Error(stage, {cause: error});
  } finally {
    if (context) await closeProfile(context);
  }
}

check(JSON.parse(readFileSync(0, "utf8"))).then(() => console.log('{"verified":true}')).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
