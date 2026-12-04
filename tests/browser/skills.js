async page => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(12000);
  const button = (name, target=page)=>target.getByRole("button",{name,exact:true});
  const field = (name,target=page)=>target.getByLabel(name,{exact:true});
  const pane = name=>page.getByRole("heading",{name,exact:true}).locator("..");
  const ensure = (ok,why)=>{if(!ok) throw Error(why);};
  const project = "skill-browser-a", other = "skill-browser-b", slug = "equipment-brief", title = "Equipment room brief";
  const route = "/api/projects/"+project+"/skills/project/"+slug;
  const request = (method,path,key,data)=>page.request.fetch(new URL(path,page.url()).href,
    {method,headers:{Authorization:"Bearer "+key},...(data?{data}:{})});
  async function signIn(key) {
    await field("Access key").fill(key); await button("Open workbench").click();
    await shell.project(project);
    await shell.navigate("Skills");
  }
  await page.evaluate(()=>localStorage.setItem("relay-language","en")); await page.reload();
  for(const id of [project,other]){
    ensure((await request("POST","/api/projects",FIXTURE_ADMIN_KEY,{id,title:id})).status()===201,"Could not seed disposable project");
  }
  ensure((await request("POST","/api/projects/"+project+"/conversations",FIXTURE_ADMIN_KEY,{title:"Equipment handoff"})).status()===201,
    "Could not seed disposable conversation");
  await signIn(FIXTURE_ADMIN_KEY);
  await button("New skill").click(); await field("Skill ID").fill(slug);
  const definition = field("Skill definition (JSON)");
  const v1 = JSON.parse(await definition.inputValue());
  v1.title=title;v1.triggers=["equipment room brief","תקציר חדר הציוד"];v1.description="Read the equipment project inventory summary";
  await definition.fill(JSON.stringify(v1)); await button("Save draft").click();
  const enable = async () => {await button("Enable version").click();await button("Confirm change").click();await button("Run skill").waitFor();};
  async function validateTest(){
    await button("Validate definition").click(); await button("Test version").click();
    await button("Enable version").waitFor();
  }
  await validateTest(); await enable();
  await field("Task or trigger").fill("equipment room brief");await button("Discover skills").click();
  await button(title,pane("Find an enabled skill")).click();
  await button("Run skill").click();
  const receiptPane = pane("Execution receipt");
  await receiptPane.waitFor();
  const receipt=JSON.parse(await receiptPane.locator("pre").textContent());
  ensure(receipt.scope==="project" && receipt.slug===slug && receipt.version===1 && receipt.steps[0].result.project===project &&
    receipt.receipt_id,"Skill receipt did not match the invoked project and revision");
  const denied = await request("POST",route.replace(project,other)+"/run",FIXTURE_OPERATOR_KEY,{version:1,inputs:{}});
  ensure(denied.status()===404,"Project-specific skill executed for another project");
  const state=await (await request("GET",route,FIXTURE_OPERATOR_KEY)).json();
  ensure((await request("POST",route+"/disable",FIXTURE_OPERATOR_KEY,{version:1,expected_generation:state.generation})).status()===403,
    "Operator changed a reviewed skill");
  ensure((await request("POST",route+"/run",FIXTURE_VIEWER_KEY,{version:1,inputs:{}})).status()===403,
    "Viewer executed a project skill");
  await button("Draft next version").click();
  await definition.fill(JSON.stringify({...v1,title:title+" v2",instructions:"Read the approved local project summary for this room."}));
  await button("Save draft").click();await validateTest();await enable();
  await button("Disable skill").click();await button("Confirm change").click();
  await page.waitForFunction(()=>!Array.from(document.querySelectorAll("button")).some(b=>b.textContent==="Run skill"));
  const disabled=await request("POST",route+"/run",FIXTURE_ADMIN_KEY,{version:2,inputs:{}});
  ensure(disabled.status()===409,"Disabled skill still executed");
  await page.getByRole("combobox",{name:/^Inspect version/}).selectOption("1");await button("Roll back to this version").click();
  await button("Confirm change").click();await button("Run skill").waitFor();
  await button("Run skill").click();await receiptPane.waitFor();
  ensure(JSON.parse(await receiptPane.locator("pre").textContent()).version===1,"Rollback did not restore the original version");
  await page.locator("summary").filter({hasText:/^Create a draft from a receipt$/}).click();
  await field("New skill ID").fill("equipment-derived");await button("Create derived draft").click();
  await page.locator("dd").filter({hasText:/^equipment-derived$/}).waitFor();
  await shell.navigate("Conversations");
  await shell.conversation("Equipment handoff");
  await page.getByRole("heading",{name:"Equipment handoff",exact:true}).waitFor();
  await shell.mode("skill");
  await field("Message Relay").fill("equipment room brief");await button("Send message").click();
  await page.locator(".run-status .badge").filter({hasText:"completed"}).waitFor();
  await shell.plan();
  const routed = pane("Skill execution");
  await routed.waitFor();ensure((await routed.innerText()).includes(slug),"Conversation failed to identify the selected skill");
  await shell.mode("engineering_consult");
  const picker = field("Engineering skill");
  await picker.selectOption("performance-engineering");
  const experiment = field("Run a bounded local benchmark");
  ensure(!await experiment.isChecked(), "Performance experiment must be explicitly requested");
  await experiment.check();
  await field("Message Relay").fill("What can we measure in this project?");
  await button("Send message").click();
  await page.locator(".run-status .badge").filter({hasText:"completed"}).nth(1).waitFor();
  await shell.plan();
  const consulted = pane("Engineering skills used");
  await consulted.waitFor();
  ensure((await consulted.innerText()).includes("performance-engineering · v1"), "Missing consultation revision");
  await consulted.getByText("Diagnostic evidence").click();
  const observations = JSON.parse(await consulted.locator("pre").textContent());
  ensure(observations.source === "project.insights" && observations.experiment.status === "measured" &&
    observations.experiment.samples.length > 1 && observations.experiment.samples.every(row => row.correct),
    "Missing measured project evidence or incorrect synthetic benchmark result");
  await shell.account("Sign out");await signIn(FIXTURE_OPERATOR_KEY);
  await button(title+" v2",pane("Skill catalog")).click();await page.getByRole("combobox",{name:/^Inspect version/}).selectOption("1");
  await button("Run skill").waitFor();ensure(!(await button("New skill").count()),"Operator saw administrator controls");
  await shell.account("עברית");await page.setViewportSize({width:390,height:844});
  await page.getByRole("heading",{name:"קטלוג מיומנויות"}).waitFor();
  ensure(await page.evaluate(()=>document.documentElement.dir==="rtl" && document.documentElement.scrollWidth<=innerWidth),
    "The Hebrew skills catalog overflows on mobile");
  return "RELAY_SKILL_BROWSER_PASS";
}
