// Read-only preview QA. Private addresses and role passwords arrive via stdin.
const { createRequire } = require("node:module");
const { realpathSync, readFileSync } = require("node:fs");
const path = require("node:path");

function ensure(condition, code) {
  if (!condition) {
    const error = new Error("Preview assertion failed");
    error.previewCode = code;
    throw error;
  }
}
async function login(page, role, password) {
  await page.locator('[name="role"]').selectOption(role);
  await page.locator('[name="password"]').fill(password);
  await page.locator('[data-action="login"]').click();
  await page.locator('#app[data-role="'+role+'"]').waitFor();
}
async function withPreview(input, exercise) {
  const url = new URL(input.url);
  ensure(url.protocol === "http:" && url.hostname === "127.0.0.1" && url.port && !url.search && !url.hash &&
    !url.username && !url.password && /^\/[A-Za-z0-9_-]{32,128}\/$/.test(url.pathname),"invalid_private_endpoint");
  const requireCli = createRequire(realpathSync(input.cli));
  const {chromium} = requireCli("playwright");
  const browser = await chromium.launch({executablePath:input.browser,headless:true,timeout:20000});
  try {
    const context = await browser.newContext({serviceWorkers:"block",acceptDownloads:false});
    await context.route("**/*",route=>{
      const target = new URL(route.request().url());
      return target.origin === url.origin && target.pathname.startsWith(url.pathname) ? route.continue() : route.abort();
    });
    const page=await context.newPage();
    page.setDefaultTimeout(10000);
    await page.goto(url.href,{waitUntil:"domcontentloaded"});
    return await exercise(page,input);
  } finally { await browser.close(); }
}
async function check(page, input) {
  await login(page,"reader",input.password);
  const expected = await page.evaluate(async()=>{
    const [spec,dash]=await Promise.all(["spec","dashboard"].map(async key=>{
      const response=await fetch("api/"+key);if(!response.ok) throw Error("private_api");
      return response.json();
    }));
    return {locale:spec.locale,title:spec.title,fields:spec.fields.map(field=>field.label),search:spec.search.length,
      filters:spec.filters.length,total:dash.total,groups:dash.groups};
  });
  ensure(await page.title()===expected.title,"incorrect_title");
  ensure(await page.locator('[data-action=create],[data-action=edit],[data-action=delete],input[type=password]').count()===0,
    "reader_write_controls");
  ensure((await page.locator('[name=search]').count()>0)===(expected.search>0) &&
    await page.locator('[data-filter]').count()===expected.filters,"incorrect_filters");
  ensure(Number(await page.locator('[data-total]').textContent())===expected.total,"incorrect_dashboard");
  if(expected.total){
    const columns=await page.locator("thead th").allTextContents();
    ensure(JSON.stringify(columns)===JSON.stringify(expected.fields),"incorrect_record_labels");
  }
  const groups=await page.locator('[data-group]').evaluateAll(nodes=>nodes.map(node=>[node.dataset.group,Number(node.textContent)]));
  ensure(expected.groups.every(g=>groups.some(([v,n])=>v===(g.value??"") && n===g.count)),"incorrect_groups");
  const widths=[390,1280];
  for(const width of widths){
    await page.setViewportSize({width,height:width===390?844:850});
    ensure(await page.evaluate(({lang,dir})=>document.documentElement.lang===lang && document.documentElement.dir===dir &&
      document.documentElement.scrollWidth<=innerWidth,{lang:expected.locale,dir:expected.locale==="he"?"rtl":"ltr"}),"viewport_failed");
    await page.screenshot({path:path.join(input.output,width===390?"mobile.png":"desktop.png"),animations:"disabled"});
  }
  await page.locator('[data-action=logout]').click();
  await page.locator('[data-action=login]').waitFor();
  return {verified:true,role:"reader",locale:expected.locale,widths};
}
async function main(exercise=check){
  try{
    const input=JSON.parse(readFileSync(0,"utf8"));
    const result=await withPreview(input,exercise);
    process.stdout.write(JSON.stringify(result)+"\n");
  }catch(error){
    process.stderr.write((error.previewCode || "preview_operation_failed")+"\n");
    process.exitCode=1;
  }
}
module.exports={ensure,login,main};
if(require.main===module) void main();
