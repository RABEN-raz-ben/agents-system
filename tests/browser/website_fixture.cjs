// Operate only on the reviewed public fixture passed through its private loopback preview.
const fs = require("node:fs");
const path = require("node:path");
const {createRequire} = require("node:module");
const job = JSON.parse(fs.readFileSync(0,"utf8"));
async function main() {
  const req = createRequire(job.cli);
  const lock = require("./package-lock.json").packages;
  const cli = JSON.parse(fs.readFileSync(path.join(path.dirname(job.cli),"package.json"),"utf8"));
  if (cli.name !== "@playwright/cli" || cli.version !== lock["node_modules/@playwright/cli"].version) throw Error();
  for (const lib of ["playwright","playwright-core"]) {
    if (req(lib+"/package.json").version !== lock["node_modules/"+lib].version) throw Error();
  }
  const origin = new URL(job.url).origin;
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)) throw Error();
  const browser = await req("playwright").chromium.launch({executablePath:job.browser,headless:true});
  try {
    const views = [];
    let screenshot;
    for (const width of job.check.viewports) {
      const ctx = await browser.newContext({viewport:{width,height:800},acceptDownloads:false,serviceWorkers:"block"});
      await ctx.route("**/*",route=>new URL(route.request().url()).origin===origin ? route.continue():route.abort());
      const page = await ctx.newPage();
      const response = await page.goto(job.url);
      const frame = page.frameLocator("iframe[sandbox='allow-scripts']");
      const checks = [{type:"http_status",passed:response.status()===200}];
      for (const action of job.check.actions) {
        const node = frame.locator(action.selector);
        if (action.type==="click") await node.click({timeout:3500});
        else if (action.type==="fill") await node.fill(action.text,{timeout:3500});
        else if (action.type==="expect_text") {
          if (!(await node.isVisible()) || !(await node.innerText()).includes(action.text)) throw Error();
        } else throw Error();
        checks.push({type:action.type,passed:true});
      }
      const actual = await frame.locator("html").evaluate(el=>el.scrollWidth);
      checks.push({type:"responsive",passed:actual<=width});
      views.push({width,height:800,document_width:actual,status:response.status(),checks});
      if (width===1280) screenshot=(await page.screenshot()).toString("base64");
      await ctx.close();
    }
    process.stdout.write(JSON.stringify({viewports:views,screenshot,chromium:browser.version(),cli:cli.version,node:process.versions.node}));
  } finally { await browser.close(); }
}
main().catch(()=>{process.stderr.write("site_browser_fixture_failed");process.exitCode=1;});
