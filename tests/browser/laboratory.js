async page => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(12000);
  const fixture = FIXTURE_LAB_RUNS;
  const button = (name,owner=page)=>owner.getByRole("button",{name,exact:true});
  const heading = name=>page.getByRole("heading",{name,exact:true});
  const panel = name=>heading(name).locator("..");
  const ensure = (x,msg)=>{if(!x) throw Error(msg);};
  const calls = [];
  page.on("request",request=>{if(new URL(request.url()).pathname==="/api/lab/dashboard") calls.push(request.method());});
  await page.evaluate(()=>localStorage.setItem("relay-language","en"));await page.reload();
  async function signIn(key){
    await page.getByLabel("Access key",{exact:true}).fill(key);await button("Open workbench").click();
    await shell.navigate("Workspace");
  }
  await signIn(FIXTURE_ADMIN_KEY);
  await button("Open laboratory dashboard").click();
  const pending=panel("Pending proposals"),history=panel("Experiment history"),learning=panel("Learning records");
  await pending.waitFor();
  ensure(await pending.locator("article").count()===1,"Only the routing candidate should qualify");
  const routing = fixture.candidates.find(c=>c.kind==="routing"), workflow = fixture.candidates.find(c=>c.kind==="workflow");
  ensure((await pending.innerText()).includes(routing.id) && !(await pending.innerText()).includes(workflow.id) &&
    (await pending.innerText()).includes(routing.candidate+"/"+routing.cohort),"Qualified proposal or score mismatch");
  await button("Inspect experiment",pending).first().click();
  const inspected=history.locator('details[open][data-experiment="'+fixture.run+'"]');
  await inspected.getByText("Completed stages",{exact:true}).waitFor();
  const rejectedWorkflow = inspected.locator("section.note").filter({hasText:workflow.id});
  ensure((await inspected.innerText()).includes("Request review") && (await rejectedWorkflow.innerText()).includes("Workflow · Regression") &&
    workflow.regressions>0,"A failed workflow control did not veto review or its comparison was hidden");
  const filter = history.getByRole("combobox");
  await filter.selectOption("failure");
  await history.locator('details[data-experiment="'+fixture.failed+'"] summary').click();
  ensure((await history.innerText()).includes("Observe") && await history.locator("details").count()===1,"Failure filter or last stage incorrect");
  await filter.selectOption("rejected");
  await history.locator('details[data-experiment="'+fixture.rejected+'"] summary').click();
  ensure((await history.innerText()).includes("Routing · Regression"),"Rejected candidate hidden");
  ensure(await learning.locator("article").count()===2,"Missing learning record");
  await button("Inspect experiment",learning).first().click();
  ensure(await history.locator("details[open]").count()===1,"Learning did not open its source run");
  const studies = panel("Model and software studies");
  async function inspectStudy(id){
    const row = studies.locator('details[data-study="'+id+'"]');
    await row.locator("summary").click();return row;
  }
  const model = await inspectStudy(fixture.model);
  ensure((await model.innerText()).includes("Model policy study · Blocked") && (await model.innerText()).includes("Local inventory preflight")
    && (await model.innerText()).includes("Installed local model unavailable") &&
    (await model.locator("dt").filter({hasText:"Recorded model calls"}).locator("+ dd").innerText())==="0",
    "Actual unavailable preflight was missing or mislabeled");
  const software = await inspectStudy(fixture.software);
  ensure((await software.innerText()).includes("Simulated fixture") && !(await software.innerText()).includes("Pending review")
    && Number(await software.locator("dt").filter({hasText:"Recorded model calls"}).locator("+ dd").innerText())>0,
    "Software fixture evidence was mislabeled");
  const missing = await inspectStudy(fixture.missing_runtime);
  ensure((await missing.innerText()).includes("Software improvement · Blocked") && (await missing.innerText()).includes("Sandbox unavailable"),
    "Blocked software attempt omitted");
  await shell.account("עברית");await heading("היסטוריית ניסויים").waitFor();
  await page.setViewportSize({width:390,height:844});
  ensure(await page.evaluate(()=>document.documentElement.dir==="rtl" && document.documentElement.scrollWidth<=innerWidth),
    "Hebrew laboratory overflows on mobile");
  await shell.account("English");await heading("Experiment history").waitFor();
  ensure(calls.length && calls.every(method=>method==="GET"),"Unexpected dashboard mutation");
  for(const key of [FIXTURE_OPERATOR_KEY,FIXTURE_VIEWER_KEY]){
    const count = calls.length;
    await shell.account("Sign out");await signIn(key);
    await panel("Recent project work").getByRole("heading", {name:"Tasks", exact:true}).waitFor();
    ensure(!await button("Laboratory").count() && !await button("Open laboratory dashboard").count() && calls.length===count,
      "Non-administrator queried the lab dashboard");
    const response=await page.request.get(new URL("/api/lab/dashboard",page.url()).href,{headers:{Authorization:"Bearer "+key}});
    ensure(response.status()===403,"Dashboard API role denial missing");
  }
  return "RELAY_LAB_DASHBOARD_BROWSER_PASS";
}
