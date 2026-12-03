async page => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(12000);
  const button = name => page.getByRole("button",{name,exact:true});
  const heading = name => page.getByRole("heading",{name,exact:true});
  const ensure = (condition,message) => { if (!condition) throw Error(message); };
  const url = new URL("/api/lab/dynamic",page.url()).href;
  ensure((await page.request.get(url)).status()===401,"Anonymous evaluation access");
  const calls = [];
  page.on("request",request=>{if(new URL(request.url()).pathname==="/api/lab/dynamic") calls.push(request.method());});
  await page.evaluate(()=>localStorage.setItem("relay-language","en"));
  await page.reload();
  await page.getByLabel("Access key",{exact:true}).fill(FIXTURE_ADMIN_KEY);
  await button("Open workbench").click();
  await shell.navigate("Workspace");
  await button("Open laboratory dashboard").click();
  const dynamic = heading("Dynamic evaluation").locator("..");
  await dynamic.locator("details[data-dynamic-run] > summary").click();
  await dynamic.getByText("Failures and blockers",{exact:false}).click();
  const evidence = await dynamic.innerText();
  ensure(evidence.includes("Evaluator controls") && evidence.includes("20/20")
    && evidence.includes("OCI sandbox required"),"Dynamic projection lost scored or blocked outcomes");
  const proposal = dynamic.locator("details[data-strategy-proposal]");
  await proposal.locator(":scope > summary").click();
  ensure((await proposal.innerText()).includes("Awaiting an experiment.")
    && !(await proposal.innerText()).includes("Synthetic private candidate hypothesis"),"Candidate summary scope changed");
  await dynamic.getByText("Operator run command",{exact:true}).click();
  await dynamic.getByLabel("Profile",{exact:true}).selectOption("deep");
  ensure((await dynamic.innerText()).includes("dynamic --profile deep"),"Profile run command did not update");
  await dynamic.getByRole("button",{name:"Run now",exact:true}).click();
  await dynamic.getByText("Queued for the lab worker.",{exact:true}).waitFor();
  await shell.account("עברית");
  await heading("הערכה דינמית").waitFor();
  await page.setViewportSize({width:390,height:844});
  const run = heading("הערכה דינמית").locator("..").locator("details[data-dynamic-run]");
  await run.locator(":scope > summary").click();
  await heading("הערכה דינמית").locator("..").locator("details[data-strategy-proposal] > summary").click();
  ensure(await page.evaluate(()=>document.documentElement.dir==="rtl" && document.documentElement.scrollWidth<=innerWidth),
    "Expanded Hebrew evaluation overflows on mobile");
  if (FIXTURE_DYNAMIC_SCREENSHOT) {
    await page.setViewportSize({width:390,height:1480});
    await page.evaluate(()=>document.activeElement?.blur());
    await heading("הערכה דינמית").locator("..").screenshot({path:FIXTURE_DYNAMIC_SCREENSHOT,animations:"disabled",style:".skip-link{visibility:hidden}"});
  }
  ensure(calls.length && calls.every(method=>method==="GET"),"Unexpected evaluation dashboard mutation");
  for (const key of [FIXTURE_OPERATOR_KEY,FIXTURE_VIEWER_KEY]){
    const response=await page.request.get(url,{headers:{Authorization:"Bearer "+key}});
    ensure(response.status()===403,"Dynamic evaluation API role denial missing");
  }
  return "RELAY_DYNAMIC_EVALUATION_BROWSER_PASS";
}
